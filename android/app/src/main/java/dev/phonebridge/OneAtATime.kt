package dev.phonebridge

/**
 * Starts one item at a time: the next begins when the running one calls `finished`. One that can't even be started
 * (it throws) is passed over. For NsdManager ([Mdns]), which refuses a listener that is still in use and, on older
 * Android, a second resolve while one is running. Safe from any thread.
 */
class OneAtATime<T>(private val start: (item: T, finished: () -> Unit) -> Unit) {
    private val waiting = ArrayDeque<T>()
    private var busy = false

    fun add(item: T) {
        synchronized(this) {
            waiting.addLast(item)
            if (busy) return
            busy = true
        }
        next()
    }

    private fun next() {
        while (true) {
            val item = synchronized(this) {
                if (waiting.isEmpty()) {
                    busy = false
                    return
                }
                waiting.removeFirst()
            }
            if (runCatching { start(item) { next() } }.isSuccess) return
        }
    }
}
