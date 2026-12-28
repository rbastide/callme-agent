"""Surveille des pages web. Quand l'une change, enregistre la nouveauté et t'appelle.

Au premier passage, il mémorise seulement l'état des pages (pas d'appel).
Il passe aussi les deux appels quotidiens, avec la revue d'actualité (voir revue.py).
"""

import difflib
import hashlib
import json
import os
import re
import threading
import time
import urllib.request
from datetime import datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path

from common import DATA_DIR, PARIS, USER_AGENT, add_news, add_revue, load_pending, log, place_call, should_call
from revue import UNAVAILABLE, build_revue

WATCH_URLS = os.getenv("WATCH_URLS", "").split()
INTERVAL_MIN = float(os.getenv("WATCH_INTERVAL_MIN", "30"))
SNAPSHOT_DIR = DATA_DIR / "snapshots"

# Appels quotidiens, à l'heure de Paris. Ils ignorent QUIET_HOURS.
DAILY_CALLS = os.getenv("DAILY_CALLS", "7:45 20:00").split()
DAILY_FILE = DATA_DIR / "daily.json"
PREPARATION = timedelta(minutes=10)  # la revue est préparée avant l'appel
MAX_WAIT = timedelta(minutes=5)  # si elle n'est pas prête, on appelle quand même
CATCH_UP = timedelta(minutes=10)  # redémarrage juste après l'heure : l'appel est rattrapé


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


def daily_slots(now: datetime) -> list[datetime]:
    """Heures des appels quotidiens du jour (heure d'été comprise)."""
    slots = []
    for value in DAILY_CALLS:
        try:
            hour, minute = (int(x) for x in value.split(":"))
            slots.append(datetime(now.year, now.month, now.day, hour, minute, tzinfo=PARIS))
        except ValueError:
            log(f"DAILY_CALLS invalide : {value!r} (format attendu : 7:45 20:00)")
    return slots


class DailyCalls:
    """Prépare la revue dans un fil séparé, puis passe l'appel à l'heure dite, revue prête ou non."""

    def __init__(self) -> None:
        self._last_done = ""
        self._preparing: datetime | None = None
        self._revue: dict | None = None
        try:
            self._last_done = json.loads(DAILY_FILE.read_text(encoding="utf-8"))["last_done"]
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def current_slot(self, now: datetime) -> datetime | None:
        """Appel quotidien en préparation ou à passer maintenant."""
        for slot in daily_slots(now):
            if slot - PREPARATION <= now < slot + CATCH_UP and slot.isoformat() != self._last_done:
                return slot
        return None

    def _prepare(self, slot: datetime) -> None:
        revue = build_revue()
        if self._preparing == slot:
            self._revue = revue

    def run(self, slot: datetime, now: datetime) -> None:
        if self._preparing != slot:
            log(f"Préparation de la revue pour l'appel de {slot:%H:%M}")
            self._preparing, self._revue = slot, None
            threading.Thread(target=self._prepare, args=(slot,), daemon=True).start()
        if now < slot or (self._revue is None and now < slot + MAX_WAIT):
            return
        # Noté avant l'appel : un redémarrage ne doit pas te faire appeler deux fois
        self._last_done = slot.isoformat()
        try:
            DAILY_FILE.write_text(json.dumps({"last_done": self._last_done}), encoding="utf-8")
            add_revue(self._revue or UNAVAILABLE)
        except OSError as exc:
            log(f"Écriture impossible dans {DATA_DIR} : {exc}")
        log(f"Appel quotidien de {slot:%H:%M}")
        place_call()


def main() -> None:
    if not WATCH_URLS:
        log("WATCH_URLS est vide : aucune page surveillée.")
    log(f"Surveillance de {len(WATCH_URLS)} page(s) toutes les {INTERVAL_MIN:g} min")
    log(f"Appels quotidiens (heure de Paris) : {', '.join(DAILY_CALLS) or 'aucun'}")
    daily = DailyCalls()
    next_check = 0.0
    while True:
        now = datetime.now(PARIS)
        if slot := daily.current_slot(now):
            # Les autres nouveautés attendent : elles seront annoncées dans le même appel
            daily.run(slot, now)
            time.sleep(5)
            continue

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
