import dev.phonebridge.PinningTrustManager
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocket

// args: host, then pairs of (port, pin). Prints one line per pair: "OK" or "REFUSED <exception>".
fun main(args: Array<String>) {
    for (i in 1 until args.size step 2) {
        val ctx = SSLContext.getInstance("TLS")
        ctx.init(null, arrayOf(PinningTrustManager(args[i + 1].removePrefix("pin:"))), null)
        val result = runCatching {
            (ctx.socketFactory.createSocket(args[0], args[i].toInt()) as SSLSocket).use {
                it.soTimeout = 10_000
                it.startHandshake()
                check(it.inputStream.read() == 'y'.code) { "no data" }
            }
        }
        println(result.fold({ "OK" }, { "REFUSED ${it.javaClass.simpleName}" }))
    }
    val m = PinningTrustManager("00".repeat(32))
    println("EMPTYCHAIN " + runCatching { m.checkServerTrusted(emptyArray(), "x") }.exceptionOrNull()?.javaClass?.simpleName)
    println("NULLCHAIN " + runCatching { m.checkServerTrusted(null, "x") }.exceptionOrNull()?.javaClass?.simpleName)
    println("CLIENT " + runCatching { m.checkClientTrusted(null, "x") }.exceptionOrNull()?.javaClass?.simpleName)
}
