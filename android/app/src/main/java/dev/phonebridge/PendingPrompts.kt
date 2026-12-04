package dev.phonebridge

import java.util.concurrent.CompletableFuture

/** The questions waiting for the owner's Allow or Deny, shown both as a notification and inside the app. Kept free of
 *  Android classes so it is tested on a JVM. A question is answered only before its deadline, and never by default. */
class PendingPrompts(private val clock: () -> Long) {
    class Prompt(val key: String, val feature: String, val detail: String, val deadline: Long) {
        val answer = CompletableFuture<Boolean>()
    }

    private val waiting = LinkedHashMap<String, Prompt>()

    /** The question under [key], asking it if it isn't open. Asking again doesn't move the deadline. */
    @Synchronized fun open(key: String, feature: String, detail: String, ttlMillis: Long): Prompt =
        waiting.getOrPut(key) { Prompt(key, feature, detail, clock() + ttlMillis) }

    /** What can still be answered, oldest first. */
    @Synchronized fun live(): List<Prompt> = waiting.values.filter { !it.answer.isDone && it.deadline > clock() }

    @Synchronized fun isOpen(key: String) = key in waiting

    /** False if the question is gone or its time is up: a late tap allows nothing. */
    @Synchronized fun answer(key: String, allow: Boolean): Boolean {
        val p = waiting[key] ?: return false
        if (p.deadline <= clock()) return false
        return p.answer.complete(allow)
    }

    @Synchronized fun close(p: Prompt) { if (waiting[p.key] === p) waiting.remove(p.key) }

    /** Ends the questions about [feature] (all of them if null) without an answer. */
    @Synchronized fun cancel(feature: String? = null) {
        val gone = waiting.values.filter { feature == null || it.feature == feature }
        gone.forEach { waiting.remove(it.key); it.answer.cancel(false) }
    }
}
