package dev.phonebridge

import java.io.IOException
import java.util.concurrent.CompletableFuture
import java.util.concurrent.ConcurrentHashMap

/**
 * The file offers this phone made that the PC hasn't answered yet, by transfer id. [L] is the link an offer went out
 * on: the PC answers over that one only.
 */
class PendingOffers<L : Any, A> {
    private class Offer<L, A>(val link: L, val answer: CompletableFuture<A> = CompletableFuture<A>())

    private val waiting = ConcurrentHashMap<String, Offer<L, A>>()

    /** Registers an offer about to go out on [link]; the result completes with the first answer. */
    fun open(id: String, link: L): CompletableFuture<A> = Offer<L, A>(link).also { waiting[id] = it }.answer

    fun answer(id: String, answer: A) {
        waiting[id]?.answer?.complete(answer)
    }

    fun close(id: String) {
        waiting.remove(id)
    }

    /** [link] is gone: nothing more arrives on it, so its unanswered offers are answered with [lost] now. */
    fun linkLost(link: L, lost: () -> A) {
        for (offer in waiting.values) if (offer.link === link) offer.answer.complete(lost())
    }
}

/**
 * Notices a write that doesn't return: the PC is gone, or stopped reading, and TCP would take many minutes to give up.
 * Only the time spent inside a write counts, not the time it takes to read the file being sent. The owner asks
 * [expired] now and then and, once it says true, closes the connection, which ends the write.
 */
class StallWatch(private val limitMs: Long, private val now: () -> Long) {
    private var writingSince: Long? = null
    private var stalled = false

    fun <T> write(block: () -> T): T {
        synchronized(this) { writingSince = now() }
        try {
            return block()
        } catch (e: Exception) {
            if (synchronized(this) { stalled }) throw IOException("the PC stopped receiving the file", e)
            throw e
        } finally {
            synchronized(this) { writingSince = null }
        }
    }

    /** True once, when the write under way has taken [limitMs] or longer. */
    @Synchronized fun expired(): Boolean {
        val since = writingSince ?: return false
        if (stalled || now() - since < limitMs) return false
        stalled = true
        return true
    }
}
