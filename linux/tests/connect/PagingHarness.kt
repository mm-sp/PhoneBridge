// Pages a conversation as Sms.thread does, with the real Android MmsWindow.kt on a JVM (test_android_connect.py).
import dev.phonebridge.MmsWindow

/** Which picture messages each page shows, newest page first: "page0|page1|..." */
fun pages(texts: List<Long>, pictures: List<Long>, limit: Int): String {
    val newestFirst = texts.sortedDescending()
    val out = mutableListOf<String>()
    var offset = 0
    while (true) {
        val page = newestFirst.drop(offset).take(limit)
        val window = MmsWindow.of(offset, page.size, newestFirst.size, page.lastOrNull(), newestFirst.getOrNull(offset - 1))
        out.add(pictures.filter { window != null && it >= window.first && it < window.second }.sorted().joinToString(","))
        offset += page.size
        if (page.isEmpty() || offset >= newestFirst.size) return out.joinToString("|")
    }
}

fun main() {
    val texts = listOf(100L, 200L, 300L, 400L, 500L, 600L)
    // before the first text, between and inside the pages, at a text's own time, after the newest
    val pictures = listOf(50L, 150L, 250L, 300L, 350L, 450L, 500L, 550L, 700L)
    println("TWO " + pages(texts, pictures, 2))
    println("ALL " + pages(texts, pictures, 20))
    println("EXACT " + pages(texts, pictures, 6))
    println("ONLY_PICTURES " + pages(emptyList(), pictures, 2))
    println("BEYOND " + (MmsWindow.of(6, 0, 6, null, 100L) == null))
}
