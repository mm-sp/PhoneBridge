import dev.phonebridge.RotationRule

fun main() {
    // trusted, previous, done, new, counter, signed-by
    fun run(label: String, trusted: String, previous: String, done: Int, new: String, counter: Int, signer: String) =
        println(label + " " + RotationRule.decide(trusted, previous, done, new, counter) { it == signer })
    run("next", "A", "", 0, "B", 1, "A")
    run("replay", "C", "B", 2, "B", 1, "A")
    run("skipped", "A", "", 0, "B", 2, "A")
    run("forged", "A", "", 0, "B", 1, "X")
    run("repeat", "B", "A", 1, "B", 1, "A")
    run("oldkey", "B", "A", 1, "C", 2, "A")
}
