package dev.phonebridge

import java.util.concurrent.CompletableFuture

/** The questions waiting for the owner's Allow or Deny, shown both as a notification and inside the app. Kept free of
 *  Android classes so it is tested on a JVM. A question is answered only before its deadline, and never by default. */
class PendingPrompts(private val clock: () -> Long) {
    class Prompt(val key: String, val feature: String, val detail: String, val deadline: Long) {
        val answer = CompletableFuture<Boolean>()
    }

    private val waiting = LinkedHashMap<String, Prompt>()
    /** Permission -> until when it is not asked about again, after a Deny or no answer. Outlives connections, so
     *  reconnecting doesn't buy another prompt. */
    private val quiet = HashMap<String, Long>()

    /** The question under [key], asking it if it isn't open. Asking again doesn't move the deadline. */
    @Synchronized fun open(key: String, feature: String, detail: String, ttlMillis: Long): Prompt? {
        waiting[key]?.let { return it }
        if (clock() < (quiet[feature] ?: 0L) || waiting.size >= MAX_OPEN) return null
        return Prompt(key, feature, detail, clock() + ttlMillis).also { waiting[key] = it }
    }

    /** What can still be answered, oldest first. */
    @Synchronized fun live(): List<Prompt> = waiting.values.filter { !it.answer.isDone && it.deadline > clock() }

    @Synchronized fun isOpen(key: String) = key in waiting

    /** False if the question is gone or its time is up: a late tap allows nothing. */
    @Synchronized fun answer(key: String, allow: Boolean): Boolean {
        val p = waiting[key] ?: return false
        if (p.deadline <= clock()) return false
        return p.answer.complete(allow)
    }

    @Synchronized fun close(p: Prompt) {
        if (waiting[p.key] !== p) return   // already cancelled: that is not a refusal
        waiting.remove(p.key)
        val allowed = p.answer.isDone && p.answer.getNow(false)
        if (!allowed) quiet[p.feature] = clock() + QUIET_MILLIS
    }

    /** Ends the questions about [feature] (all of them if null) without an answer. */
    @Synchronized fun cancel(feature: String? = null) {
        if (feature != null) quiet.remove(feature)   // the owner changed the setting: ask afresh
        val gone = waiting.values.filter { feature == null || it.feature == feature }
        gone.forEach { waiting.remove(it.key); it.answer.cancel(false) }
    }

    companion object {
        const val MAX_OPEN = 5
        const val QUIET_MILLIS = 30_000L
    }
}
