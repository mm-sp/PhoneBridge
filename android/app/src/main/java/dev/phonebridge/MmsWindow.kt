package dev.phonebridge

/**
 * A conversation is paged by its texts; its picture messages (a separate table) go with the page whose time they fall in.
 * The pages' windows must meet: a window runs from its page's oldest text up to the oldest text of the page before it
 * (the newer one), so a picture message sent between the two pages belongs to exactly one of them.
 */
object MmsWindow {
    /**
     * [from, until) in milliseconds for the page of [onPage] texts that starts [offset] back from the newest of [total],
     * or null if the page takes none. [oldestOnPage] is the time of its last text; [oldestOfNewer] that of the text just
     * before the page (position [offset] - 1).
     */
    fun of(offset: Int, onPage: Int, total: Int, oldestOnPage: Long?, oldestOfNewer: Long?): Pair<Long, Long>? {
        val until = when {
            offset == 0 -> Long.MAX_VALUE
            onPage > 0 && oldestOfNewer != null -> oldestOfNewer
            else -> return null   // beyond the last text: the oldest page reached back to the beginning already
        }
        // The oldest page also takes whatever is older than the first text.
        val from = if (oldestOnPage != null && offset + onPage < total) oldestOnPage else 0L
        return from to until
    }
}
