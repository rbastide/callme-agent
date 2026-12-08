"""Déclenche un appel à la main, avec la nouvelle de ton choix.

Exemples :
  docker compose exec watcher python appeler.py "Test" "Ceci est un appel de test."
  docker compose exec watcher python appeler.py --maintenant "Déploiement" "Le pipeline Forgejo a échoué."

Sans --maintenant, les heures silencieuses et le délai entre appels sont respectés
(l'appel partira plus tard, le watcher s'en charge).
"""

import argparse
import sys

from common import add_news, load_pending, log, place_call, should_call


def main() -> int:
    parser = argparse.ArgumentParser(description="Te faire appeler par l'agent avec une nouvelle.")
    parser.add_argument("titre")
    parser.add_argument("details", nargs="?", default="")
    parser.add_argument("--source", default="déclenchement manuel")
    parser.add_argument("--maintenant", action="store_true",
                        help="appeler tout de suite, même pendant les heures silencieuses")
    args = parser.parse_args()

    add_news(args.titre, args.details, args.source)
    if args.maintenant or should_call(load_pending()):
        return 0 if place_call() else 1
    log("Nouvelle enregistrée : l'appel partira dès que possible (heures silencieuses ou délai entre appels).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
