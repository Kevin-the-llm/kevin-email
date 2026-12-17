package io.github.kevin_the_llm.kevinmail

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.BitmapShader
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Shader
import android.graphics.Typeface

/**
 * The round picture on a new-mail notification: the sender's brand logo
 * (a PNG home made from a verified BIMI mark), or their first letter on a
 * colour picked from the letter, like Gmail.
 */
object Pictures {
    private const val SIZE = 192
    private const val MAX_LOGO_BYTES = 256 * 1024
    private const val MAX_LOGO_PIXELS = 512

    // Kevin Email's teal first, then calm colours that hold white text.
    private val COLOURS = intArrayOf(
        0xFF17616B.toInt(), 0xFFB5401F.toInt(), 0xFF5B4B8A.toInt(),
        0xFF2E7D32.toInt(), 0xFF8D5B00.toInt(), 0xFF1565C0.toInt(),
    )

    /** The logo as a bitmap, or null if it is not a small, sane PNG. */
    fun decodeLogo(bytes: ByteArray): Bitmap? {
        if (bytes.isEmpty() || bytes.size > MAX_LOGO_BYTES) return null
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
        if (bounds.outMimeType != "image/png") return null
        if (bounds.outWidth !in 1..MAX_LOGO_PIXELS || bounds.outHeight !in 1..MAX_LOGO_PIXELS) return null
        return BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
    }

    /** The bitmap scaled to SIZE and cut to a circle. */
    fun circle(source: Bitmap): Bitmap {
        val scaled = Bitmap.createScaledBitmap(source, SIZE, SIZE, true)
        val out = Bitmap.createBitmap(SIZE, SIZE, Bitmap.Config.ARGB_8888)
        val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = BitmapShader(scaled, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP)
        }
        Canvas(out).drawCircle(SIZE / 2f, SIZE / 2f, SIZE / 2f, paint)
        return out
    }

    /** One letter, white and bold, in a coloured circle. */
    fun letter(letter: String): Bitmap {
        val out = Bitmap.createBitmap(SIZE, SIZE, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(out)
        val background = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = colourFor(letter) }
        canvas.drawCircle(SIZE / 2f, SIZE / 2f, SIZE / 2f, background)
        val text = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = 0xFFFFFFFF.toInt()
            textSize = SIZE * 0.5f
            textAlign = Paint.Align.CENTER
            typeface = Typeface.DEFAULT_BOLD
        }
        // Centre on the letter's middle, not its baseline.
        val middle = SIZE / 2f - (text.descent() + text.ascent()) / 2f
        canvas.drawText(letter, SIZE / 2f, middle, text)
        return out
    }

    /** The same letter always gets the same colour. */
    private fun colourFor(letter: String): Int {
        val index = Math.floorMod(letter.hashCode(), COLOURS.size)
        return COLOURS[index]
    }
}
