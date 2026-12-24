#!/usr/bin/env python3
"""
Which of the app's Live TV source files a check needs, worked out from the code itself.

    python3 scripts/kt_files.py <app livetv folder> <stand-in folder>... -- <starting files>...

Prints the starting files plus every plain Kotlin file of the app (no Android, Compose, Hilt or
BuildConfig) that declares a name they use, and the files those use in turn. A name a stand-in
already declares is never looked for in the app (the stand-in is used instead).

Texts (R.string.…) need no stand-in: a file with every text the picked files name is made and
printed with them.

So when the app's Sports code moves a helper into a new file, the checks pick it up by themselves;
only Android-side code (the guide database, the player, settings screens) still needs a stand-in.
"""
import os
import re
import sys
import tempfile

ANDROID = re.compile(r"^import (android|androidx|dagger|javax\.inject|coil)\b|@Composable|@Inject|\bR\.string\b|\bBuildConfig\b", re.M)
# Mostly plain Kotlin: the little Android they name has a stand-in in check/stubs.
PLAIN_ENOUGH = {"SportsMatchIncidents.kt", "SportsStandings.kt"}
RES = re.compile(r"\bR\.(string|plurals|drawable)\.(\w+)")
DECL = re.compile(
    r"^(?:(?:internal|public|data|enum|sealed|abstract|open|inline|value|annotation|const|operator|infix|suspend|tailrec)\s+)*"
    r"(?:class|object|interface|typealias|fun|val|var)\s+(?:<[^>]*>\s*)?(?:[\w.<>?, ]+\.)?(\w+)",
    re.M,
)
WORD = re.compile(r"\b[A-Za-z_]\w*\b")
PACKAGE = re.compile(r"^package\s+([\w.]+)", re.M)
IMPORT = re.compile(r"^import\s+([\w.]+)(\.\*)?(?:\s+as\s+(\w+))?", re.M)
# Comments and strings in one pass, so a "//" inside a web address isn't taken for a comment.
NOISE = re.compile(r'"""(?:.|\n)*?"""|"(?:\\.|[^"\\\n])*"|//[^\n]*|/\*.*?\*/', re.S)


def text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def declared(src):
    # Top-level only (no indentation), and not private to its file.
    return {m.group(1) for m in DECL.finditer(src)}


def used(src):
    return set(WORD.findall(NOISE.sub(" ", src)))


def package(src):
    m = PACKAGE.search(src)
    return m.group(1) if m else ""


def visible(src):
    """The packages whose names a file sees without a dot (its own and its star imports), and its single imports."""
    pkgs, names = {package(src)}, {}
    for m in IMPORT.finditer(src):
        if m.group(2):
            pkgs.add(m.group(1))
        else:
            full = m.group(1)
            names[m.group(3) or full.rsplit(".", 1)[-1]] = full
    return pkgs, names


def resources(files):
    """A made-up R class (com.nuvio.tv.R) with every resource [files] name."""
    kinds = {}
    for path in files:
        for m in RES.finditer(text(path)):
            kinds.setdefault(m.group(1), set()).add(m.group(2))
    out = ["package com.nuvio.tv", "", "object R {"]
    for kind in sorted(kinds):
        out.append("    object %s {" % kind)
        out += ["        const val %s = %d" % (n, i) for i, n in enumerate(sorted(kinds[kind]), 1)]
        out.append("    }")
    out.append("}")
    path = os.path.join(tempfile.mkdtemp(prefix="kt-files-"), "AppResources.kt")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    return path


def main(argv):
    if "--" not in argv:
        sys.exit(__doc__)
    cut = argv.index("--")
    folders, starts = argv[:cut], argv[cut + 1:]
    app, stubs = folders[0], folders[1:]

    stubbed = set()
    for folder in stubs:
        for name in sorted(os.listdir(folder)):
            if name.endswith(".kt"):
                stubbed |= declared(text(os.path.join(folder, name)))

    # Every plain app file, and who declares what in which package (a name declared twice in one
    # package is left alone).
    owner, twice = {}, set()
    for root, _, names in os.walk(app):
        for name in sorted(names):
            path = os.path.join(root, name)
            if not name.endswith(".kt"):
                continue
            src = text(path)
            if name not in PLAIN_ENOUGH and ANDROID.search(src):
                continue
            pkg = package(src)
            for n in declared(src):
                key = pkg + "." + n
                if key in owner and owner[key] != path:
                    twice.add(key)
                owner.setdefault(key, path)
    for key in twice:
        owner.pop(key, None)

    chosen = list(dict.fromkeys(os.path.normpath(s) for s in starts))
    seen = set(chosen)
    i = 0
    while i < len(chosen):
        src = text(chosen[i])
        pkgs, names = visible(src)
        for n in used(src):
            if n in stubbed:
                continue
            path = owner.get(names[n]) if n in names else next((owner[p + "." + n] for p in pkgs if p + "." + n in owner), None)
            if path and os.path.normpath(path) not in seen:
                seen.add(os.path.normpath(path))
                chosen.append(os.path.normpath(path))
        i += 1
    chosen.append(resources(chosen))
    print("\n".join(chosen))


if __name__ == "__main__":
    main(sys.argv[1:])
