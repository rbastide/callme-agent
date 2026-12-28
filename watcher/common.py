"""Outils partagés : file d'attente des nouveautés, heures silencieuses, lancement de l'appel."""

import base64
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

DATA_DIR = Path(os.getenv("DATA_DIR", "/data"))
PENDING_FILE = DATA_DIR / "pending.json"

ARI_URL = "http://127.0.0.1:8088/ari"
ARI_USER = "agent"
ARI_PASSWORD = os.getenv("ARI_PASSWORD", "")
MY_SIP_USER = os.getenv("MY_SIP_USER", "")
BOT_SIP_USER = os.getenv("BOT_SIP_USER", "")
# Nom affiché sur l'iPhone quand l'agent appelle
AGENT_NAME = os.getenv("AGENT_NAME", "Agent IA")

QUIET_HOURS = os.getenv("QUIET_HOURS", "").strip()
MIN_MINUTES_BETWEEN_CALLS = float(os.getenv("MIN_MINUTES_BETWEEN_CALLS", "15"))
MAX_CALL_ATTEMPTS = int(os.getenv("MAX_CALL_ATTEMPTS", "2"))
MAX_DETAILS_CHARS = 4000
USER_AGENT = "Mozilla/5.0 (X11; Linux aarch64) AgentIA-watcher/1.0"
# Les appels quotidiens sont à l'heure de Paris, quel que soit le fuseau de la machine
PARIS = ZoneInfo("Europe/Paris")


def log(msg: str) -> None:
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def _write_json_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def load_pending() -> dict | None:
    if not PENDING_FILE.exists():
        return None
    try:
        return json.loads(PENDING_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _add_item(item: dict, pending: dict | None) -> dict:
    now = datetime.now().isoformat(timespec="seconds")
    pending = pending or {
        "id": f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}",
        "created_at": now,
        "items": [],
        "attempts": 0,
        "last_attempt_at": None,
    }
    pending["items"].append({**item, "detected_at": now})
    pending["updated_at"] = now
    # Nouvelle info : on autorise de nouveau les essais d'appel
    pending["attempts"] = 0
    _write_json_atomic(PENDING_FILE, pending)
    return pending


def add_news(title: str, details: str, source: str) -> dict:
    """Ajoute une nouveauté à la file. Plusieurs nouveautés non annoncées sont regroupées en un seul appel."""
    return _add_item({"title": title, "details": details[:MAX_DETAILS_CHARS], "source": source}, load_pending())


def add_revue(revue: dict) -> dict:
    """Ajoute la revue d'actualité à la file. Elle remplace une revue précédente que tu n'as pas entendue."""
    pending = load_pending()
    if pending:
        pending["items"] = [i for i in pending["items"] if i.get("kind") != "revue"]
    return _add_item(
        {"kind": "revue", "title": "Revue d'actualité", "details": revue["texte"], "infos": revue["infos"],
         "source": "revue d'actualité"},
        pending,
    )


def in_quiet_hours(now: datetime | None = None) -> bool:
    """QUIET_HOURS="22-8" : silence de 22 h à 8 h."""
    if not QUIET_HOURS:
        return False
    try:
        start, end = (int(x) for x in QUIET_HOURS.split("-"))
    except ValueError:
        log(f"QUIET_HOURS invalide : {QUIET_HOURS!r} (format attendu : 22-8)")
        return False
    hour = (now or datetime.now()).hour
    if start == end:
        return False
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def should_call(pending: dict | None) -> bool:
    if not pending or not pending.get("items"):
        return False
    if pending.get("attempts", 0) >= MAX_CALL_ATTEMPTS:
        return False
    if in_quiet_hours():
        return False
    last = pending.get("last_attempt_at")
    if last and datetime.now() - datetime.fromisoformat(last) < timedelta(minutes=MIN_MINUTES_BETWEEN_CALLS):
        return False
    return True


def place_call() -> bool:
    """Demande à Asterisk (ARI) d'appeler ton compte Linphone. Quand tu décroches, le bot est branché."""
    if not (ARI_PASSWORD and MY_SIP_USER):
        log("ARI_PASSWORD ou MY_SIP_USER manquant dans .env")
        return False

    pending = load_pending()
    if pending:
        pending["attempts"] = pending.get("attempts", 0) + 1
        pending["last_attempt_at"] = datetime.now().isoformat(timespec="seconds")
        _write_json_atomic(PENDING_FILE, pending)

    params = urllib.parse.urlencode(
        {
            "endpoint": f"PJSIP/linphone/sip:{MY_SIP_USER}@sip.linphone.org",
            "context": "bot-call",
            "extension": "s",
            "priority": "1",
            "callerId": f'"{AGENT_NAME}" <{BOT_SIP_USER}>',
            "timeout": "45",  # secondes de sonnerie
        }
    )
    req = urllib.request.Request(f"{ARI_URL}/channels?{params}", method="POST", data=b"")
    token = base64.b64encode(f"{ARI_USER}:{ARI_PASSWORD}".encode()).decode()
    req.add_header("Authorization", f"Basic {token}")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            channel = json.loads(resp.read() or b"{}")
            log(f"Appel lancé (canal {channel.get('id', '?')})")
            return True
    except urllib.error.HTTPError as exc:
        log(f"ARI a refusé l'appel : HTTP {exc.code} {exc.read().decode(errors='replace')[:300]}")
    except (urllib.error.URLError, TimeoutError) as exc:
        log(f"Asterisk injoignable sur {ARI_URL} : {exc}")
    return False
