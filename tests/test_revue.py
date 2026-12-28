"""Tests de la revue d'actualité et des appels quotidiens, sans réseau ni appel.

Lancement : python3 -m unittest discover tests
"""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ.pop("DAILY_CALLS", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "watcher"))

import common  # noqa: E402
import revue  # noqa: E402
import watcher  # noqa: E402

NOW = datetime(2026, 12, 28, 7, 40, tzinfo=common.PARIS)
RSS = {"nom": "Exemple", "theme": "cyber", "type": "rss", "url": "https://exemple.fr/feed"}


def rss(*items: tuple[str, datetime | None]) -> str:
    rows = "".join(
        f"<item><title>{title}</title><link>https://exemple.fr/{n}</link>"
        + (f"<pubDate>{date:%a, %d %b %Y %H:%M:%S} +0000</pubDate>" if date else "") + "</item>"
        for n, (title, date) in enumerate(items)
    )
    return f"<rss><channel>{rows}</channel></rss>"


def info(title: str, url: str = "", days: float = 1, **extra) -> dict:
    url = url or f"https://exemple.fr/{title}"
    return {"id": url, "url": url, "theme": "cyber", "source": "Exemple", "title": title,
            "summary": "", "date": NOW - timedelta(days=days), **extra}


def all_infos_answer(_system, prompt) -> dict:
    """Faux Gemini qui garde tout."""
    lines = [json.loads(line) for line in prompt.split("</infos>")[0].splitlines() if line.startswith("{")]
    return {"infos": [{"numeros": [x["numero"]], "texte": f"{x['titre']}, selon {x['source']}."} for x in lines]}


class TempDataTest(unittest.TestCase):
    """Chaque test a son propre dossier data/."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        for target, name, value in (
            (common, "PENDING_FILE", self.data / "pending.json"),
            (revue, "HISTORY_DIR", self.data / "history"),
            (revue, "CACHE_DIR", self.data / "cache"),
            (watcher, "DAILY_FILE", self.data / "daily.json"),
        ):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def build(self, read, gemini=all_infos_answer, sources=(RSS,)) -> dict:
        """Lance la revue complète avec un faux réseau."""
        config = self.data / "sources.toml"
        themes = '[themes.cyber]\nnom = "Cyber"\nimportant = "x"\nmots_cles = "faille"\n'
        config.write_text(themes + "".join(
            "[[sources]]\n" + "".join(f"{k} = {json.dumps(v)}\n" for k, v in s.items()) for s in sources
        ), encoding="utf-8")
        with mock.patch.object(revue, "SOURCES_FILE", config), \
                mock.patch.object(revue, "download", read), \
                mock.patch.object(revue, "ask_gemini", gemini):
            return revue.build_revue(NOW)

    def announce(self, item: dict, days_ago: float = 1) -> None:
        """Écrit l'historique comme le fait le bot."""
        revue.HISTORY_DIR.mkdir(exist_ok=True)
        delivered = (NOW - timedelta(days=days_ago)).replace(tzinfo=None).isoformat()
        event = {"delivered_at": delivered, "items": [{"kind": "revue", "infos": [item]}]}
        (revue.HISTORY_DIR / "a.json").write_text(json.dumps(event), encoding="utf-8")


class FiltrageTest(TempDataTest):
    def test_info_de_31_jours_ecartee(self):
        body = rss(("Vieille faille", NOW - timedelta(days=31)), ("Faille récente", NOW - timedelta(days=29)))
        result = self.build(lambda s, n: body)
        self.assertEqual([i["title"] for i in result["infos"]], ["Faille récente"])

    def test_info_sans_date_ecartee(self):
        result = self.build(lambda s, n: rss(("Faille sans date", None), ("Faille datée", NOW)))
        self.assertEqual([i["title"] for i in result["infos"]], ["Faille datée"])

    def test_doublon_entre_sources_regroupe(self):
        merged = revue.merge_duplicates([
            info("Faille critique dans WordPress exploitée", "https://a.fr/1"),
            info("WordPress : faille critique exploitée", "https://b.fr/2"),
        ])
        self.assertEqual(len(merged), 1)
        self.assertCountEqual(merged[0]["ids"], ["https://a.fr/1", "https://b.fr/2"])

    def test_titres_proches_mais_dates_differentes_gardes(self):
        merged = revue.merge_duplicates([
            info("Vulnérabilité dans les produits Ivanti (09 janvier 2026)", "https://a.fr/1"),
            info("Vulnérabilité dans les produits Ivanti (03 avril 2026)", "https://a.fr/2"),
        ])
        self.assertEqual(len(merged), 2)

    def test_info_deja_annoncee_ecartee(self):
        first = self.build(lambda s, n: rss(("Faille critique", NOW)))
        self.announce(first["infos"][0])
        again = self.build(lambda s, n: rss(("Faille critique", NOW)))
        self.assertEqual(again["infos"], [])
        self.assertIn("Rien d'important", again["texte"])

    def test_meme_article_au_titre_modifie_soumis_a_gemini(self):
        old = {**info("Faille", "https://a.fr/1"), "ids": ["https://a.fr/1"], "delivered": NOW - timedelta(days=1)}
        updated = info("[MàJ] Faille", "https://a.fr/1")
        self.assertEqual(revue.drop_announced([updated], [old], NOW), [updated])

    def test_gdacs_en_cours_orange_ou_rouge(self):
        def item(n, level, current):
            return (f"<item><title>t</title><pubDate>Sun, 27 Dec 2026 08:00:00 GMT</pubDate><g:alertlevel>{level}"
                    f"</g:alertlevel><g:iscurrent>{current}</g:iscurrent><g:eventtype>EQ</g:eventtype>"
                    f"<g:eventid>{n}</g:eventid><g:country>Japan</g:country></item>")
        body = ('<rss xmlns:g="http://www.gdacs.org"><channel>' + item(1, "Red", "true")
                + item(2, "Orange", "false") + item(3, "Green", "true") + "</channel></rss>")
        infos = revue.parse_gdacs(body, {**RSS, "nom": "GDACS"})
        self.assertEqual([i["id"] for i in infos], ["gdacs-EQ1-rouge"])

    def test_vigilance_orange_et_rouge(self):
        def domain(code, color):
            return {"domain_id": code, "phenomenon_items": [{"phenomenon_id": "5", "phenomenon_max_color_id": color}]}
        body = json.dumps({"product": {"update_time": "2026-12-28T05:00:00Z", "periods": [
            {"timelaps": {"domain_ids": [domain("FRA", 3), domain("24", 3), domain("2910", 3), domain("33", 2)]}}
        ]}})
        infos = revue.parse_vigilance(body, {**RSS, "nom": "Météo-France"})
        self.assertEqual([i["title"] for i in infos], ["Vigilance orange neige et verglas"])
        self.assertIn("Dordogne, Finistère.", infos[0]["summary"])


class RobustesseTest(TempDataTest):
    def test_source_en_panne_ignoree(self):
        def read(source, _now):
            if source["nom"] == "Panne":
                raise TimeoutError("délai dépassé")
            return rss(("Faille critique", NOW))
        with mock.patch.object(revue, "log") as log:
            result = self.build(read, sources=[{**RSS, "nom": "Panne"}, RSS])
        self.assertEqual(len(result["infos"]), 1)
        self.assertTrue(any("Source en panne : Panne" in c.args[0] for c in log.call_args_list))

    def test_toutes_les_sources_en_panne(self):
        result = self.build(mock.Mock(side_effect=OSError("réseau")))
        self.assertEqual(result["infos"], [])
        self.assertIn("Aucune source", result["texte"])

    def test_gemini_en_panne_tri_par_mots_cles(self):
        body = rss(("Faille critique", NOW), ("Portrait du jour", NOW))
        result = self.build(lambda s, n: body, gemini=mock.Mock(side_effect=OSError("quota")))
        self.assertEqual(result["texte"], "Voici la revue d'actualité. D'après Exemple : Faille critique.")

    def test_config_illisible_ne_leve_pas(self):
        with mock.patch.object(revue, "SOURCES_FILE", self.data / "absent.toml"):
            self.assertEqual(revue.build_revue(NOW), revue.UNAVAILABLE)

    def test_hors_heures_de_visite_copie_reutilisee(self):
        source = {**RSS, "heures_utc": "04:00-06:45"}
        evening = datetime(2026, 12, 28, 19, 0, tzinfo=timezone.utc)
        with mock.patch.object(revue, "fetch") as fetch:
            with self.assertRaises(RuntimeError):
                revue.download(source, evening)
            revue.CACHE_DIR.mkdir()
            cache = revue.CACHE_DIR / "Exemple.txt"
            cache.write_text("copie", encoding="utf-8")
            os.utime(cache, (evening.timestamp(), evening.timestamp()))
            self.assertEqual(revue.download(source, evening), "copie")
            fetch.assert_not_called()


class TexteTest(TempDataTest):
    def test_cinq_infos_maximum(self):
        names = ("Apache", "MySQL", "Windows", "WordPress", "Debian", "Outlook", "Exchange", "Drupal")
        body = rss(*[(f"Faille {name}", NOW) for name in names])
        self.assertEqual(len(self.build(lambda s, n: body)["infos"]), 5)
        fallback = self.build(lambda s, n: body, gemini=mock.Mock(side_effect=OSError("quota")))
        self.assertEqual(len(fallback["infos"]), 5)

    def test_ni_url_ni_cve_et_source_citee(self):
        text = "Faille **critique** (CVE-2026-12345) dans Apache, voir https://exemple.fr/a"
        result = self.build(lambda s, n: rss(("Faille", NOW)),
                            gemini=lambda s, p: {"infos": [{"numeros": [1], "texte": text}]})
        self.assertNotRegex(result["texte"], r"CVE|http|\*")
        self.assertIn("Exemple", result["texte"])


class AppelsQuotidiensTest(TempDataTest):
    def test_7h45_et_20h_heure_de_paris_ete_comme_hiver(self):
        for month, utc in ((1, ["06:45", "19:00"]), (7, ["05:45", "18:00"])):
            slots = watcher.daily_slots(datetime(2026, month, 15, 3, tzinfo=common.PARIS))
            self.assertEqual([f"{s:%H:%M}" for s in slots], ["07:45", "20:00"])
            self.assertEqual([f"{s.astimezone(timezone.utc):%H:%M}" for s in slots], utc)

    def test_aucun_appel_aux_anciens_horaires(self):
        daily = watcher.DailyCalls()
        for hour in (7, 19):
            self.assertIsNone(daily.current_slot(NOW.replace(hour=hour, minute=30)))

    def run_day(self, build):
        """Fait défiler le créneau du matin et renvoie l'heure des appels."""
        calls, daily = [], watcher.DailyCalls()
        thread = mock.Mock(side_effect=lambda target, args, daemon: mock.Mock(start=lambda: target(*args)))
        with mock.patch.object(watcher, "build_revue", build), mock.patch.object(watcher.threading, "Thread", thread), \
                mock.patch.object(watcher, "place_call", lambda: calls.append(now)), \
                mock.patch.object(common, "QUIET_HOURS", "22-8"):
            for second in range(0, 40 * 60, 5):
                now = NOW.replace(minute=30) + timedelta(seconds=second)
                if slot := daily.current_slot(now):
                    daily.run(slot, now)
        self.assertIsNone(watcher.DailyCalls().current_slot(NOW.replace(minute=46)))  # après un redémarrage
        return [f"{c:%H:%M:%S}" for c in calls]

    def test_un_seul_appel_a_l_heure_malgre_les_heures_silencieuses(self):
        self.assertEqual(self.run_day(lambda: {"texte": "Revue.", "infos": []}), ["07:45:00"])
        self.assertEqual(common.load_pending()["items"][0]["details"], "Revue.")

    def test_revue_jamais_prete_appel_quand_meme(self):
        self.assertEqual(self.run_day(lambda: None), ["07:50:00"])
        self.assertEqual(common.load_pending()["items"][0]["details"], revue.UNAVAILABLE["texte"])

    def test_revue_manquee_remplacee(self):
        common.add_news("Page changée", "", "test")
        common.add_revue({"texte": "matin", "infos": []})
        common.add_revue({"texte": "soir", "infos": []})
        self.assertEqual([i["details"] for i in common.load_pending()["items"]], ["", "soir"])


if __name__ == "__main__":
    unittest.main()
