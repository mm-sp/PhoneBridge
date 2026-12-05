package dev.phonebridge

/**
 * The PC takes no frame over 8 MiB (PROTOCOL.md section 1c; linux/phonebridge/crypto.py MAX_FRAME_BYTES) and drops the
 * link over one that is, so the phone must never send one. No Android classes: also run on a plain JVM by the tests.
 */
object FrameLimit {
    /** The most one message may take before it is sealed (the frame adds a nonce and a tag). */
    const val MAX_MESSAGE_BYTES = 8 * 1024 * 1024 - 64

    /** Room for the pictures (base64 characters) in one list: the rest of the message is for everything else. */
    const val PREVIEW_CHARS = 5 * 1024 * 1024

    /** The PC's request that a message of [type] answers, "" if the PC isn't waiting with a loading bar for it. */
    fun requestFor(type: String): String = when (type) {
        "sms.thread_list" -> "sms.list_threads"
        "sms.thread_messages" -> "sms.get_thread"
        "calls.history" -> "calls.history_request"
        "contacts.list" -> "contacts.list_request"
        "photos.list_result" -> "photos.list"
        "files.list_result" -> "files.list"
        "apps.list" -> "apps.list_request"
        else -> ""
    }
}

/** A message that was not sent because the PC would not take it. */
class MessageTooLarge(val type: String, bytes: Int) : java.io.IOException(
    "The phone couldn't send this: it is too large for one message (${bytes / (1024 * 1024)} MB, the limit is 8 MB)")

/** Gives out the pictures of one list until their room is used up: those asked for first (the newest) get theirs. */
class PreviewBudget(private var left: Int = FrameLimit.PREVIEW_CHARS) {
    /** [preview]'s picture if there is still room for it, else "" (without making any more of them). */
    fun take(preview: () -> String): String {
        if (left <= 0) return ""
        val picture = preview()
        if (picture.length > left) {
            left = 0
            return ""
        }
        left -= picture.length
        return picture
    }
}

/** [text] in pieces of at most [max] UTF-16 units, never splitting one character (such as an emoji) between two. */
fun typedPieces(text: String, max: Int = 1000): List<String> {
    val out = ArrayList<String>()
    var start = 0
    while (start < text.length) {
        var end = minOf(start + max, text.length)
        if (end < text.length && end - start > 1 && text[end - 1].isHighSurrogate()) end--
        out.add(text.substring(start, end))
        start = end
    }
    return out
}
