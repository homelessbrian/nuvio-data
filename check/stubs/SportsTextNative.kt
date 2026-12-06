package com.nuvio.tv.livetv.sports

/**
 * The app's SportsTextNative (Java + C, guide text filtering in native code); here it's never
 * available, so Sports uses its plain-Kotlin path, which gives the same results.
 */
internal object SportsTextNative {
    fun available(): Boolean = false
    fun completedBatches(): Long = 0L
    interface Kernel : AutoCloseable {
        fun filter(packed: CharArray, used: Int, offsets: IntArray, titleLengths: IntArray, descriptionLengths: IntArray, rows: Int): Batch?
        override fun close()
    }
    class Batch(val rows: IntArray, val titles: Array<String>, val descriptions: Array<String>)
    fun open(terms: Array<String>): Kernel? = null
}
