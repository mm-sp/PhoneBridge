package dev.phonebridge

/**
 * What a picture file's EXIF orientation (1..8) asks of the stored pixels to show them as the picture was taken:
 * turn [degrees] clockwise, then flip left to right if [mirror].
 */
data class ExifTurn(val degrees: Int, val mirror: Boolean) {
    companion object {
        /** Null: shown as stored (also for a missing or unknown value). */
        fun of(orientation: Int): ExifTurn? = when (orientation) {
            2 -> ExifTurn(0, true)
            3 -> ExifTurn(180, false)
            4 -> ExifTurn(180, true)
            5 -> ExifTurn(90, true)
            6 -> ExifTurn(90, false)
            7 -> ExifTurn(270, true)
            8 -> ExifTurn(270, false)
            else -> null
        }
    }
}
