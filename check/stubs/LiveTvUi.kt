package com.nuvio.tv.livetv.ui

/** A copy of the app's backupQuality (LiveTvViewModel.kt, an Android file): a channel name's quality tag. */
internal fun backupQuality(name: String, matchers: Any? = null): String? {
    val n = name.lowercase()
    fun has(re: String) = Regex(re).containsMatchIn(n)
    return when {
        has("""\b(4k|uhd|2160p?)\b""") -> "4K"
        has("""\b(fhd|1080[pi]?)\b""") -> "FHD"
        has("""\b(hd|720p?)\b""") || n.contains("ᴴᴰ") -> "HD"
        has("""\bsd\b""") -> "SD"
        else -> null
    }
}
