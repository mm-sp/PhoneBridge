import dev.phonebridge.FilePolicy
import java.io.File

fun check(label: String, ok: Boolean) = println((if (ok) "  ok   " else "  FAIL ") + label)

fun main(args: Array<String>) {
    val root = File(args[0]).canonicalFile
    val inbox = File(root, "Download/PhoneBridge").apply { mkdirs() }
    File(inbox, "sub").mkdirs()
    File(inbox, ".secret").mkdirs()
    File(root, "DCIM").mkdirs()
    File(root, "Download/PhoneBridge-other").mkdirs()

    for (p in listOf("", "/", "/DCIM", "/Download/a.txt")) check("hidden: '$p' may be asked for", FilePolicy.requestAllowed(p))
    for (p in listOf("/.ssh", "/DCIM/.thumbnails/x", ".hidden", "/a/../b", "/./a"))
        check("hidden: '$p' is refused", !FilePolicy.requestAllowed(p))
    val base = root.path
    check("hidden: a link that resolves into a hidden folder is refused", !FilePolicy.within(base, "$base/.private/f"))
    check("hidden: outside storage is refused", !FilePolicy.within(base, "${base}x/f") && !FilePolicy.within(base, "/etc"))

    val n = FilePolicy::safeName
    check("name: paths and traversal are stripped", n("../../etc/passwd") == "passwd" && n("a/..") == "__" && n("/") == "file")
    check("name: never hidden, never empty", n(".nomedia") == "_nomedia" && n("") == "file" && n("..") == "__")
    check("name: control and direction characters can't disguise it",
        n("invoice\u202Efdp.exe") == "invoice_fdp.exe" && n("a\nb\u0000c\u2066d\u200Be") == "a_b_c_d_e")
    check("name: joiners and ordinary Unicode are kept", n("é-\u0928\u200D\u092E.jpg") == "é-\u0928\u200D\u092E.jpg")
    val long = n("é".repeat(400) + ".jpg")
    check("name: long names are cut to fit, keeping the ending", long.toByteArray().size <= 200 && long.endsWith(".jpg"))
    check("name: a cut never splits a character", n("\uD83D\uDE00".repeat(100)).let { it.toByteArray().size <= 200 && !it.last().isHighSurrogate() })
    check("upload: a whole number is a size", FilePolicy.offeredSize(0) == 0L && FilePolicy.offeredSize(5_000_000_000L) == 5_000_000_000L)
    for (bad in listOf<Any?>(null, "5", 5.5, true, -1, -7L, emptyList<Int>()))
        check("upload: $bad is not a size", FilePolicy.offeredSize(bad) == -1L)
    fun to(f: File?) = FilePolicy.uploadDir(inbox, f).path
    check("upload: no folder asked means the inbox", to(null) == inbox.path)
    check("upload: a folder inside the inbox is used", to(File(inbox, "sub")) == File(inbox, "sub").path)
    for (bad in listOf(File(root, "DCIM"), root, File(root, "Download"), File(root, "Download/PhoneBridge-other"),
                       File(inbox, ".secret"), File(inbox, "../../DCIM"), File(inbox, "missing")))
        check("upload: ${bad.path.removePrefix(base)} goes to the inbox instead", to(bad) == inbox.path)
}
