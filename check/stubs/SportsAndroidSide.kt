package com.nuvio.tv.livetv.sports

/** Android-side Sports classes (Hilt services); here only the values other Sports files read. */
internal class SportsAddonSource {
    companion object { const val SOURCE_ID = "addon:sports" }
}

internal class SportsRepository {
    companion object {
        const val LEAGUE_BACK_DAYS = 45
        const val SEASON_MONTHS = 12
    }
}
