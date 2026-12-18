"""Settings and secrets.

Secrets come from the environment (development) or from the server's secrets.env, which
install.sh writes with hidden input (mode 600) and compose mounts read-only at
/run/sitewatch/. Code asks for them BY NAME with secret(); every value handed out is
remembered and masked out of logs, errors and API answers.

secrets.env is plain KEY=VALUE, one per line, read by this module (never by compose), so
`$` and quotes in a value need no escaping. The file is re-read when it changes.
"""

from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

_SECRETS: set[str] = set()
# 1.7.2: a login's user name is not masked (a user name that is also a word in device names starred that word
# everywhere in the logs) - unless it is an email address (it can be a person's) or also a password / key / token
_USER_NAME = re.compile(r"(^|_)(USER|USERNAME|USER_NAME|LOGIN)$", re.IGNORECASE)
_KEY = re.compile(r"^[A-Z][A-Z0-9_]*$")
DEFAULT_SECRETS_FILE = "/run/sitewatch/secrets.env"
# Webhook URLs carry their key in the query string (sig=...); never show those.
_URL_SECRET = re.compile(r"(?i)\b(sig|code|key)=[\w%\-.~]{12,}")


class _SecretsFile:
    def __init__(self):
        self.lock = threading.Lock()
        self.path: str | None = None
        self.mtime: float | None = None
        self.values: dict[str, str] = {}
        self.skipped: list[dict] = []       # 1.5.0: the lines that were left out, and why (never a value)
        self.error = ""

    def get(self, name: str) -> str | None:
        path = os.environ.get("SITEWATCH_SECRETS") or (DEFAULT_SECRETS_FILE if os.name != "nt" else "")
        if not path:
            return None
        with self.lock:
            try:
                mtime = os.stat(path).st_mtime
            except OSError:
                self.path, self.mtime, self.values, self.skipped, self.error = path, None, {}, [], "missing"
                return None
            if path != self.path or mtime != self.mtime:
                skipped: list[dict] = []
                self.values = load_secrets_file(Path(path), skipped)
                self.skipped = skipped
                self.error = "unreadable" if skipped and skipped[0].get("kind") == "unreadable" else ""
                self.path, self.mtime = path, mtime
            return self.values.get(name)


_FILE = _SecretsFile()


def _shown_name(key: str) -> bool:
    """1.5.0: a skipped line's name is shown only when a person clearly typed it ("Estop AUTH": words with a space) -
    a pasted key or token never has a space, so a secret that lost its name is never shown."""
    words = key.split()
    return len(words) > 1 and len(key) <= 32 and all(len(w) <= 12 for w in words)


def load_secrets_file(path: Path, skipped: list | None = None) -> dict[str, str]:
    """KEY=VALUE lines; '#' comments and blank lines skipped. The value is everything after the
    first '=', with matching outer quotes removed (for hand edits). Bad lines are ignored.
    A byte-order mark (Notepad) is skipped. 1.5.0: `skipped` gets each line left out - its number and
    why (a name that isn't capitals, digits and _; no '='; nothing after '='; a name given twice) - never a value."""
    out: dict[str, str] = {}
    note = skipped.append if skipped is not None else (lambda _x: None)
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        note({"line": 0, "kind": "unreadable", "why": "UTF-16" if isinstance(e, UnicodeDecodeError) else ""})
        return out
    first: dict[str, int] = {}
    for n, line in enumerate(text.splitlines(), 1):
        line = line.rstrip("\r")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if "=" not in line:
            note({"line": n, "kind": "no_equals"})
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not _KEY.match(key):
            guess = re.sub(r"[^A-Z0-9]+", "_", key.upper()).strip("_")
            note({"line": n, "kind": "name", "name": key if _shown_name(key) else None,
                  "guess": guess if _KEY.match(guess) else None})
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if not value:
            note({"line": n, "kind": "empty", "name": key})
            continue
        if key in first:
            note({"line": n, "kind": "repeat", "name": key, "first": first[key]})
        first[key] = n
        out[key] = value
        register_secret(value, key)
    return out


def secrets_file_report() -> dict:
    """1.5.0: for Admin → Secrets: was secrets.env read, how many names it gave, the lines left out (names only when
    clearly typed by a person, never a value)."""
    _FILE.get("")                                   # read it again if it changed
    with _FILE.lock:
        return {"path": bool(_FILE.path), "error": _FILE.error, "names": len(_FILE.values),
                "skipped": [dict(x) for x in _FILE.skipped if x.get("kind") != "unreadable"]}


def secret(name: str) -> str | None:
    value = os.environ.get(name) or _FILE.get(name)
    if value:
        register_secret(value, name)
    return value or None


def register_secret(value: str, name: str | None = None) -> None:
    """Mask `value` wherever text is masked. `name`: the secret's name - a user name (1.7.2) is not masked."""
    if not value or len(value) < 3:
        return
    if name and _USER_NAME.search(name) and "@" not in value:
        return
    _SECRETS.add(value)


def mask(text: str | None) -> str | None:
    if not text:
        return text
    for s in sorted(_SECRETS, key=len, reverse=True):
        text = text.replace(s, "*****")
    text = _URL_SECRET.sub(lambda m: m.group(1) + "=*****", text)
    return re.sub(r"(?i)(password|passwd|community|token|api[_-]?key)=\S+", r"\1=*****", text)


def default_data_dir() -> Path:
    if os.environ.get("SITEWATCH_DATA"):
        return Path(os.environ["SITEWATCH_DATA"])
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SiteWatch"
    return Path("/data")


@dataclass
class Settings:
    inventory: Path
    rules: Path | None = None
    data_dir: Path = field(default_factory=default_data_dir)
    mode: str = "sim"                 # sim | live
    vm_url: str | None = None         # VictoriaMetrics; None = in-memory store
    host: str = "127.0.0.1"
    port: int = 8080
    history_days: int = 30
    fresh: bool = False               # sim: throw away stored history and rebuild it
    deploy: str = "dev"               # dev (this PC) | docker (site server, install.sh) | compose (git checkout)
    public_url: str = ""              # the dashboard address people open (report links)
    dev_admin_password: str | None = None   # run.py dev / compose: one-time password, never stored
