package dev.phonebridge

import java.io.File

/** What the PC may reach in the phone's storage. Plain JVM code so it can be tested without a device. */
object FilePolicy {
    /** A path the PC asks for: no hidden name and no `.` or `..` step anywhere in it. */
    fun requestAllowed(rel: String): Boolean = rel.split('/').none { it.startsWith(".") }

    /** [canonical] is [base] or below it, through no hidden name (also not by way of a link). Both canonical. */
    fun within(base: String, canonical: String): Boolean =
        canonical == base || (canonical.startsWith("$base/") && requestAllowed(canonical.substring(base.length + 1)))

    private const val DISGUISES = "\u061c\u200b\u200e\u200f\u2028\u2029\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff"
    private const val MAX_NAME_BYTES = 200   // room for the " (n)" added when the name is taken

    /** The name a file from the PC is saved under: no path, no control or direction characters (which can make
     *  "fdp.exe" read as "exe.pdf"), not hidden, and short enough for the file system. */
    fun safeName(offered: String): String {
        var name = offered.substringAfterLast('/').map { if (it.isISOControl() || it in DISGUISES) '_' else it }
            .joinToString("")
        val hidden = name.length - name.trimStart('.').length
        name = "_".repeat(hidden) + name.substring(hidden)
        if (name.isEmpty()) return "file"
        if (name.toByteArray().size <= MAX_NAME_BYTES) return name
        val dot = name.lastIndexOf('.')
        val ext = if (dot > 0 && name.substring(dot).toByteArray().size <= 20) name.substring(dot) else ""
        var stem = name.dropLast(ext.length)
        while ((stem + ext).toByteArray().size > MAX_NAME_BYTES) {
            stem = stem.dropLast(if (stem.last().isLowSurrogate()) 2 else 1)
        }
        return stem + ext
    }

    /** The size a file.offer states, or -1 unless it is a whole number: "5", 5.5 and true are not sizes. */
    fun offeredSize(value: Any?): Long = when (value) {
        is Int -> value.toLong()
        is Long -> value
        else -> -1L
    }.coerceAtLeast(-1L)

    /** Where a file from the PC is saved: the folder it asked for only if that is inside the inbox, else the inbox. */
    fun uploadDir(inbox: File, requested: File?): File {
        val dir = requested?.canonicalFile ?: return inbox
        return if (within(inbox.canonicalPath, dir.path) && dir.isDirectory) dir else inbox
    }
}
