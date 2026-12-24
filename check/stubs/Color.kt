package android.graphics
object Color { fun parseColor(hex: String): Int = java.lang.Long.decode(hex).toInt() or (0xFF shl 24) }
