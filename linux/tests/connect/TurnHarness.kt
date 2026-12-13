// Runs the app's real ExifTurn.kt on the JVM (test_android_connect.py).
import dev.phonebridge.ExifTurn

fun main() {
    for (orientation in 0..9) {
        val turn = ExifTurn.of(orientation)
        println("O$orientation ${turn?.let { "${it.degrees} ${it.mirror}" } ?: "-"}")
    }
}
