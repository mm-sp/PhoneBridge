package dev.phonebridge

/** How the clip on the phone's clipboard goes to the PC, if at all. */
object ClipRoute {
    enum class Kind { SKIP, IMAGE, TEXT }

    /**
     * [label], [mimeTypes] and [hasUri] describe the clip. A picture is only ever sent as a picture: read as text, an image
     * clip is nothing but its content:// address, which would replace the PC's clipboard.
     */
    fun of(label: CharSequence?, syncedLabel: String, mimeTypes: List<String>, hasUri: Boolean): Kind = when {
        label?.toString() == syncedLabel -> Kind.SKIP   // the PC put it there: never sent back
        hasUri && mimeTypes.any { it.startsWith("image/") } -> Kind.IMAGE
        else -> Kind.TEXT
    }
}
