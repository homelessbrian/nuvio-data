package android.content

/** Stand-ins for the parts of Android's Context the Sports files name. No texts or bundled files here. */
class Locales { operator fun get(i: Int): java.util.Locale? = java.util.Locale.US }
class Configuration { val locales = Locales() }
class Resources { val configuration = Configuration() }
class Assets { fun open(name: String): java.io.InputStream = throw java.io.FileNotFoundException(name) }
open class Context {
    val filesDir: java.io.File = java.io.File("/tmp/sportsstub")
    val assets = Assets()
    val resources = Resources()
    fun getString(id: Int, vararg args: Any?): String = ""
}
