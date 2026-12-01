// Runs the app's real TransferWatch.kt on the JVM (test_android_connect.py).
import dev.phonebridge.PendingOffers
import dev.phonebridge.StallWatch
import java.io.IOException
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

fun main() {
    val offers = PendingOffers<Any, String>()
    val old = Any()
    val new = Any()
    val a = offers.open("a", old)
    val b = offers.open("b", old)
    val c = offers.open("c", new)
    offers.answer("a", "accept")
    offers.answer("a", "reject")
    offers.answer("nobody", "accept")
    println("ANSWERED ${a.getNow("-")}")
    offers.linkLost(old) { "lost" }
    println("LOST ${a.getNow("-")} ${b.getNow("-")} ${c.getNow("-")}")
    offers.close("c")
    offers.answer("c", "late")
    offers.linkLost(new) { "lost" }
    println("CLOSED ${c.getNow("-")}")

    var clock = 0L
    val watch = StallWatch(100) { clock }
    println("IDLE ${watch.expired()}")
    clock = 1000   // reading the file takes as long as it takes: only a write is timed
    println("READING ${watch.expired()}")
    val results = ArrayList<Boolean>()
    watch.write { clock += 99; results.add(watch.expired()) }
    clock += 500
    results.add(watch.expired())
    watch.write { clock += 99; results.add(watch.expired()) }   // each write gets the whole time
    println("MOVING ${results.joinToString(",")}")
    println("OWN_FAILURE ${runCatching { watch.write { throw IOException("reset") } }.exceptionOrNull()?.message}")
    val stalled = runCatching {
        watch.write {
            clock += 100
            println("STALLED ${watch.expired()} ${watch.expired()}")
            throw IOException("Socket closed")   // what closing the connection does to the write under way
        }
    }.exceptionOrNull()
    println("REASON ${stalled?.javaClass?.simpleName} ${stalled?.message}")

    // As the app uses it: another thread asks while the write is blocked, and ends it.
    val live = StallWatch(50) { System.nanoTime() / 1_000_000 }
    val closed = CountDownLatch(1)
    val closer = thread {
        while (!live.expired()) Thread.sleep(5)
        closed.countDown()
    }
    val ended = runCatching {
        live.write { if (closed.await(10, TimeUnit.SECONDS)) throw IOException("Socket closed") }
    }.exceptionOrNull()
    closer.join(1000)
    println("THREADS ${ended?.message}")
}
