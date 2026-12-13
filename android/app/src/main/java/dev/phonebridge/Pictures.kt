package dev.phonebridge

import android.graphics.Bitmap
import android.graphics.Matrix
import android.media.ExifInterface
import java.io.InputStream

object Pictures {
    /**
     * [bmp], decoded from the picture [open] reads, the way the picture was taken. Cameras often store a photo sideways
     * and note that in the file; BitmapFactory ignores the note and compressing the bitmap again drops it, so it has to
     * be applied to the pixels. Only JPEG: Android's decoder turns HEIF pictures itself. Returns [bmp] itself when there
     * is nothing to do (or the note can't be read); otherwise a new bitmap, with [bmp] recycled.
     */
    fun upright(bmp: Bitmap, open: () -> InputStream?): Bitmap {
        val turn = runCatching {
            if (open()?.use { it.read() == 0xFF && it.read() == 0xD8 } != true) null
            else open()?.use { ExifTurn.of(ExifInterface(it).getAttributeInt(ExifInterface.TAG_ORIENTATION, 1)) }
        }.getOrNull() ?: return bmp
        val matrix = Matrix().apply {
            postRotate(turn.degrees.toFloat())
            if (turn.mirror) postScale(-1f, 1f)
        }
        val turned = Bitmap.createBitmap(bmp, 0, 0, bmp.width, bmp.height, matrix, true)
        if (turned !== bmp) bmp.recycle()
        return turned
    }
}
