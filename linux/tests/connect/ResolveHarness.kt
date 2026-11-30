// Exercises the real Android OneAtATime.kt on a JVM (test_android_connect.py checks the output).
import dev.phonebridge.OneAtATime

fun main() {
    val log = mutableListOf<String>()
    val open = HashMap<String, () -> Unit>()
    val queue = OneAtATime<String> { item, finished ->
        if (item.startsWith("bad")) throw IllegalArgumentException("listener already in use")
        log.add(item)
        open[item] = finished
    }
    fun seen() = log.joinToString(",")

    queue.add("a"); queue.add("b"); queue.add("c")
    println("FIRST ${seen()}")
    open.getValue("a")()
    println("NEXT ${seen()}")
    open.getValue("b")(); open.getValue("c")()
    println("DRAINED ${seen()}")
    queue.add("d")
    println("IDLE_AGAIN ${seen()}")
    queue.add("bad1"); queue.add("bad2"); queue.add("e")
    open.getValue("d")()
    println("PASSED_OVER ${seen()}")
    open.getValue("e")()
    queue.add("bad3"); queue.add("f")
    println("AFTER_FAILURE ${seen()}")

    // Answers that arrive at once (inside start) must not lose or double an item.
    val quick = mutableListOf<Int>()
    val immediate = OneAtATime<Int> { item, finished -> quick.add(item); finished() }
    repeat(5) { immediate.add(it) }
    println("IMMEDIATE ${quick.joinToString(",")}")
}
