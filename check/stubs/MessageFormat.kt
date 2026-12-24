package android.icu.text

/** Only made with a Context, which the checks never pass. */
class MessageFormat(pattern: String, locale: java.util.Locale) { fun format(args: Array<*>): String = args.joinToString() }
