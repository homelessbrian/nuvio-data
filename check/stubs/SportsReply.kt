package com.nuvio.tv.livetv.sports

import org.json.JSONArray
import org.json.JSONObject

/**
 * The app's SportsReply (a reply kept in small pieces, to save memory on a TV); here just its text.
 * The reading itself is the app's own: SportsFeeds and the others get the same JSON tree.
 */
internal class SportsReply private constructor(private val text: String) {
    val fingerprint: Long get() = text.hashCode().toLong()
    fun read(skim: JsonSkim): JSONObject = JSONObject(text)
    fun readList(skim: JsonSkim): JSONArray = JSONArray(text)
    fun splitLine(): Pair<String, SportsReply> {
        val end = text.indexOf('\n')
        return if (end < 0) "" to this else text.substring(0, end) to SportsReply(text.substring(end + 1))
    }
    fun saveTo(file: java.io.File, head: String = "") = file.writeText(head + text)
    override fun toString(): String = text

    companion object {
        fun of(text: String) = SportsReply(text)
        fun of(file: java.io.File) = SportsReply(file.readText())
        fun of(body: okhttp3.ResponseBody) = SportsReply(body.string())
    }
}

/** The app leaves out what it never reads; here everything is read. */
internal class JsonSkim private constructor() {
    companion object {
        val SCOREBOARD = JsonSkim()
        val SCHEDULE = SCOREBOARD
        val GAME_ODDS = SCOREBOARD
        val TEAMS = SCOREBOARD
        val STANDINGS = SCOREBOARD
        val SAVED_GAMES = SCOREBOARD
        val SUMMARY = SCOREBOARD
        val SUMMARY_WITH_VIDEOS = SCOREBOARD
    }
}
