package com.nuvio.tv.livetv.data

/** The app's ForkService (sends data requests to our own Worker); here just a stand-in. */
internal object ForkService {
    val dataInterceptor: Any = Any()
    val hasKey: Boolean get() = true
}
