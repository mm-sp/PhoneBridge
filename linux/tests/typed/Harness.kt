
import dev.phonebridge.typedPieces

fun check(label: String, ok: Boolean) = println((if (ok) "  ok   " else "  FAIL ") + label)

fun main() {
    val smile = "\uD83D\uDE00"
    val text = "a".repeat(999) + smile + "b".repeat(1500)
    val pieces = typedPieces(text)
    check("nothing is lost or reordered", pieces.joinToString("") == text)
    check("no piece is over 1000", pieces.all { it.length <= 1000 })
    check("an emoji on the boundary stays whole", pieces[0].length == 999 && pieces[1].startsWith(smile))
    check("a text of only emoji splits between them", typedPieces(smile.repeat(7), 5).all { it.length == 4 || it.length == 2 })
    check("empty text sends nothing", typedPieces("").isEmpty())
}
