"""1.0.0: the dashboard is SiteWatch, and the name it had before is gone - from every file name and from every
file in the repository, in any spelling (with or without a space, a hyphen, a dot or an underscore, any capitals)
and in its two-letter short form (environment names, browser keys, the ticket code, the metrics' prefix).

The words this test looks for are kept rot13-encoded, so that this file passes its own check."""

import codecs
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "wheels", "vm", "images", "data", "sites", "dev-secrets", "site"}
BINARY = {".png", ".ico", ".whl", ".zip", ".gz", ".tar", ".exe", ".db"}


def _w(text: str) -> str:
    return codecs.decode(text, "rot13")


OLD = re.compile(_w("theh"), re.I)                                        # every spelling has this part
_S = f"(?:{_w('at')}|{_w('AT')}|{_w('At')})"
SHORT = [
    re.compile(rf"(?<![A-Za-z0-9]){_S}(?=[_=-]|cell|Report|Version|Site|read|walk)"),   # the prefix
    re.compile(rf"(?<![A-Za-z0-9]){_S}(?=[A-Z])"),                          # joined to a word: a class name
    re.compile(rf"\\[nrt0]{_S}(?=[_=-])"),                                 # the same right after \n in a string
    re.compile(rf"(?<![\\A-Za-z0-9_]){_S}(?![A-Za-z0-9_-])"),               # on its own (the ticket code, a network)
]


def _files() -> list[Path]:
    try:
        out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                             capture_output=True, check=True, timeout=30).stdout.decode("utf-8")
        found = [ROOT / p for p in out.split("\0") if p]
        if found:
            return [p for p in found if p.is_file()]
    except (OSError, subprocess.SubprocessError):
        pass
    return [p for p in ROOT.rglob("*") if p.is_file() and not (set(p.relative_to(ROOT).parts[:-1]) & SKIP_DIRS)]


def test_no_file_name_carries_the_old_name():
    bad = [str(p.relative_to(ROOT)) for p in _files()
           if OLD.search(str(p.relative_to(ROOT))) or any(rx.search(str(p.relative_to(ROOT))) for rx in SHORT)]
    assert not bad, f"file names with the old name: {bad}"


def test_no_file_carries_the_old_name():
    bad = []
    for p in _files():
        rel = p.relative_to(ROOT).as_posix()
        data = p.read_bytes()
        if p.suffix.lower() in BINARY:
            if OLD.search(data.decode("latin-1")):
                bad.append(rel)
            continue
        text = data.decode("utf-8", errors="replace")
        for i, line in enumerate(text.splitlines(), 1):
            if OLD.search(line) or any(rx.search(line) for rx in SHORT):
                bad.append(f"{rel}:{i}")
    assert not bad, f"the old name is still in: {bad[:40]}"


def test_the_check_itself_finds_each_spelling():
    for text in (_w("Argjbex Theh"), _w("argjbex-theh"), _w("ArgjbexTheh"), _w("ARGJBEX_THEH"), _w("argjbex.theh")):
        assert OLD.search(text), text
    for text in (_w("AT_CBEG=8080"), _w("at_gurzr"), _w("at-pryy.fu"), _w("at=nop"), _w("argjbexf: [at]"),
                 _w("\"atErcbeg\""), "x\\n" + _w("AT_GNT"), _w("pynff _AtSvyr(")):
        assert any(rx.search(text) for rx in SHORT), text
    for text in ("ping_rtt_ms", "png", "long-range", "\\ngrpc-status", "string", "SW_PORT", "sw_theme"):
        assert not any(rx.search(text) for rx in SHORT) and not OLD.search(text), text
