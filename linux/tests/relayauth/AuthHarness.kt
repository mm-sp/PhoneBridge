import dev.phonebridge.RelayAuth

fun main() {
    val key = ByteArray(32) { it.toByte() }
    println(RelayAuth.room(key))
    print(RelayAuth.line(key, "phone", "00112233445566778899aabbccddeeff"))
}
