#!/usr/bin/env bash
# Génère la config Asterisk (asterisk/etc) à partir de .env et des modèles.
# À relancer à chaque modification de .env, puis : docker compose restart asterisk
set -euo pipefail
cd "$(dirname "$0")"

if [[ ! -f .env ]]; then
  echo "Fichier .env manquant : cp .env.example .env puis remplis-le." >&2
  exit 1
fi

# Lecture de .env sans l'exécuter (un mot de passe contenant $ ou ` ne doit rien casser)
while IFS= read -r line || [[ -n "$line" ]]; do
  [[ "$line" =~ ^[[:space:]]*([A-Z_][A-Z0-9_]*)=(.*)$ ]] || continue
  key="${BASH_REMATCH[1]}"
  value="${BASH_REMATCH[2]}"
  if [[ "$value" =~ ^\'(.*)\'$ || "$value" =~ ^\"(.*)\"$ ]]; then
    value="${BASH_REMATCH[1]}"
  fi
  export "$key=$value"
done < .env

missing=0
for v in PUBLIC_IP LOCAL_NET BOT_SIP_USER BOT_SIP_PASSWORD MY_SIP_USER GOOGLE_API_KEY ARI_PASSWORD; do
  if [[ -z "${!v:-}" ]]; then
    echo "Variable manquante dans .env : $v" >&2
    missing=1
  fi
done
[[ $missing -eq 0 ]] || exit 1

# Les identifiants Linphone s'écrivent SANS le domaine (remi-agent, pas remi-agent@sip.linphone.org)
for v in BOT_SIP_USER MY_SIP_USER; do
  if [[ "${!v}" == *@* || "${!v}" == sip:* ]]; then
    echo "$v doit contenir seulement l'identifiant, sans 'sip:' ni '@sip.linphone.org'." >&2
    echo "  Actuellement : $v=${!v}" >&2
    echo "  Attendu      : $v=$(echo "${!v}" | sed -e 's/^sip://' -e 's/@.*//')" >&2
    missing=1
  fi
done
[[ $missing -eq 0 ]] || exit 1

if ! command -v python3 >/dev/null; then
  echo "python3 introuvable : sudo apt install python3" >&2
  exit 1
fi

mkdir -p asterisk/etc data

# Les conteneurs bot et watcher tournent avec ton UID/GID pour pouvoir écrire dans ./data
if ! grep -q '^HOST_UID=' .env; then
  printf '\n# Ajouté par setup.sh\nHOST_UID=%s\nHOST_GID=%s\n' "$(id -u)" "$(id -g)" >> .env
fi
# Seules ces variables sont remplacées : les ${...} du dialplan Asterisk (ex. ${CALLERID(num)}) restent intacts.
python3 - <<'PY'
import os, pathlib
names = ["PUBLIC_IP", "LOCAL_NET", "BOT_SIP_USER", "BOT_SIP_PASSWORD", "MY_SIP_USER", "ARI_PASSWORD"]
for tpl in sorted(pathlib.Path("asterisk/templates").glob("*.conf")):
    text = tpl.read_text(encoding="utf-8")
    for n in names:
        text = text.replace("${" + n + "}", os.environ[n])
    (pathlib.Path("asterisk/etc") / tpl.name).write_text(text, encoding="utf-8")
PY
# asterisk/etc contient des secrets : il est exclu de git (.gitignore).
# Asterisk tourne sous un autre utilisateur dans le conteneur, il doit pouvoir lire les fichiers.
chmod 755 asterisk/etc && chmod 644 asterisk/etc/*.conf

echo "Config Asterisk générée dans asterisk/etc"
