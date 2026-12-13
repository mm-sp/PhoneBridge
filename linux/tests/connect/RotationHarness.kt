// Runs the app's real PendingRotation.kt on the JVM (test_android_connect.py).
import dev.phonebridge.PendingRotation

fun main() {
    val pending = PendingRotation<String>()
    var made = 0
    val create = { made += 1; "key$made" }
    val first = Any()
    val second = Any()
    val installed = ArrayList<String>()
    fun ack(key: String) = pending.acknowledged({ it == key }) { installed.add(it) }

    println("FIRST ${pending.offer("pc", first, create)}")
    println("AGAIN ${pending.offer("pc", first, create)}")
    println("NEW_LINK ${pending.offer("pc", second, create)}")
    ack("other")
    println("WRONG_ACK ${installed.size} ${pending.offer("pc", Any(), create)}")
    ack("key1")
    ack("key1")
    println("ACKED ${installed.joinToString(",")}")
    println("NEXT ${pending.offer("pc", second, create)}")
    println("OTHER_PC ${pending.offer("pc2", second, create)}")
    // A key that could not be stored keeps waiting, so the PC's repeated acknowledgement can still install it.
    runCatching { pending.acknowledged({ true }) { error("the keystore failed") } }
    installed.clear()
    ack("key3")
    println("AFTER_FAILURE ${installed.joinToString(",")}")
}
