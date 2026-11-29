import dev.phonebridge.SmsOutcome

fun main() {
    val one = SmsOutcome(1)
    println("ONE ${one.part(true)} ${one.part(true)} ${one.giveUp()}")
    val three = SmsOutcome(3)
    println("ALL ${three.part(true)} ${three.part(true)} ${three.part(true)}")
    val broken = SmsOutcome(3)
    println("FAILED ${broken.part(true)} ${broken.part(false)} ${broken.part(false)} ${broken.part(true)}")
    val silent = SmsOutcome(2)
    println("SILENT ${silent.part(true)} ${silent.giveUp()} ${silent.part(true)} ${silent.giveUp()}")
    println("REASONS ${SmsOutcome.reason(4)}|${SmsOutcome.reason(2)}|${SmsOutcome.reason(1)}")
}
