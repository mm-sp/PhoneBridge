package dev.phonebridge

import java.io.File

/** What the PC may reach in the phone's storage. Plain JVM code so it can be tested without a device. */
object FilePolicy {
    /** A path the PC asks for: no hidden name and no `.` or `..` step anywhere in it. */
    fun requestAllowed(rel: String): Boolean = rel.split('/').none { it.startsWith(".") }

    /** [canonical] is [base] or below it, through no hidden name (also not by way of a link). Both canonical. */
    fun within(base: String, canonical: String): Boolean =
        canonical == base || (canonical.startsWith("$base/") && requestAllowed(canonical.substring(base.length + 1)))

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
