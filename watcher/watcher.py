"""Surveille des pages web. Quand l'une change, enregistre la nouveauté et t'appelle.

Au premier passage, il mémorise seulement l'état des pages (pas d'appel).
"""

import difflib
import hashlib
import os
import re
import time
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

from common import DATA_DIR, add_news, load_pending, log, place_call, should_call

WATCH_URLS = os.getenv("WATCH_URLS", "").split()
INTERVAL_MIN = float(os.getenv("WATCH_INTERVAL_MIN", "30"))
SNAPSHOT_DIR = DATA_DIR / "snapshots"
USER_AGENT = "Mozilla/5.0 (X11; Linux aarch64) AgentIA-watcher/1.0"


class _TextExtractor(HTMLParser):
    """Récupère le texte visible d'une page HTML (sans scripts ni styles)."""

    SKIP = {"script", "style", "noscript", "svg", "head"}

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self.lines: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip_depth += 1

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip_depth:
            self._skip_depth -= 1

    def handle_data(self, data):
        if not self._skip_depth:
            text = re.sub(r"\s+", " ", data).strip()
            if text:
                self.lines.append(text)


def fetch_text(url: str) -> list[str]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        charset = resp.headers.get_content_charset() or "utf-8"
        body = resp.read().decode(charset, errors="replace")
    if "<html" not in body[:2000].lower():
        return [line.strip() for line in body.splitlines() if line.strip()]
    parser = _TextExtractor()
    parser.feed(body)
    return parser.lines


def snapshot_path(url: str) -> Path:
    return SNAPSHOT_DIR / (hashlib.sha1(url.encode()).hexdigest()[:16] + ".txt")


def check_url(url: str) -> None:
    try:
        lines = fetch_text(url)
    except Exception as exc:  # réseau, HTTP 4xx/5xx, etc. : on réessaiera au prochain tour
        log(f"Échec de lecture {url} : {exc}")
        return

    path = snapshot_path(url)
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text("\n".join(lines), encoding="utf-8")
        log(f"Premier passage, état mémorisé : {url}")
        return

    old = path.read_text(encoding="utf-8").splitlines()
    if old == lines:
        return

    diff = list(difflib.unified_diff(old, lines, lineterm="", n=0))
    added = [d[1:] for d in diff if d.startswith("+") and not d.startswith("+++")]
    removed = [d[1:] for d in diff if d.startswith("-") and not d.startswith("---")]
    path.write_text("\n".join(lines), encoding="utf-8")

    details = ""
    if added:
        details += "Ajouté :\n" + "\n".join(added[:80]) + "\n"
    if removed:
        details += "Retiré :\n" + "\n".join(removed[:40]) + "\n"
    log(f"Changement détecté sur {url} (+{len(added)} / -{len(removed)} lignes)")
    add_news(title=f"Changement sur {url}", details=details, source=url)


def main() -> None:
    if not WATCH_URLS:
        log("WATCH_URLS est vide : je ne surveille rien, mais je gère les appels déclenchés à la main.")
    log(f"Surveillance de {len(WATCH_URLS)} page(s) toutes les {INTERVAL_MIN:g} min")
    next_check = 0.0
    while True:
        if time.time() >= next_check:
            for url in WATCH_URLS:
                check_url(url)
            next_check = time.time() + INTERVAL_MIN * 60

        # Vérifié chaque minute : relance après les heures silencieuses, 2e essai si appel manqué, etc.
        if should_call(load_pending()):
            place_call()
        time.sleep(60)


if __name__ == "__main__":
    main()
