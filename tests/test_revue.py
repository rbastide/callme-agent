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
os.environ["GOOGLE_API_KEY"] = ""  # aucun essai réel, et pas d'attente entre deux essais
for name in ("NEWS_REVUE_SLOTS", "NEWS_CALL_SLOTS"):
    os.environ.pop(name, None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "watcher"))

import common  # noqa: E402
import news  # noqa: E402
import revue  # noqa: E402

NOW = datetime(2026, 12, 28, 7, 40, tzinfo=revue.PARIS)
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


def all_infos_answer(prompt, _schema) -> str:
    """Faux Gemini qui garde tout."""
    lines = [json.loads(line) for line in prompt.split("</infos>")[-2].splitlines() if line.startswith("{")]
    return json.dumps({"infos": [{"numeros": [x["numero"]], "importance": 8, "texte": f"{x['titre']}, selon {x['source']}."} for x in lines]})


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
            (revue, "STATE_FILE", self.data / "revue_state.json"),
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
                mock.patch.object(revue, "gemini", gemini):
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

    def test_gemini_sature_puis_disponible(self):
        answers = [RuntimeError("HTTP 503"), json.dumps({"infos": [{"numeros": [1], "importance": 8, "texte": "Ok, Exemple."}]})]
        with mock.patch.object(revue, "API_KEY", "x"), mock.patch.object(revue.time, "sleep") as sleep:
            result = self.build(lambda s, n: rss(("Faille", NOW)), gemini=mock.Mock(side_effect=answers))
        sleep.assert_called_once_with(revue.GEMINI_PAUSE)
        self.assertEqual(result["texte"], "Voici la revue d'actualité. Ok, Exemple.")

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

    def test_importance_filtree_et_triee(self):
        answer = {"infos": [{"numeros": [n], "importance": note, "texte": f"Info {n}, Exemple."}
                            for n, note in ((1, 7), (2, 6), (3, 9))]}
        result = self.build(lambda s, n: rss(("Faille Apache", NOW), ("Faille MySQL", NOW), ("Faille Debian", NOW)),
                            gemini=lambda p, s: json.dumps(answer))
        self.assertEqual(result["texte"], "Voici la revue d'actualité. Info 3, Exemple. Info 1, Exemple.")

    def test_ni_url_ni_cve_et_source_citee(self):
        text = "Faille **critique** (CVE-2026-12345) dans Apache, voir https://exemple.fr/a"
        result = self.build(lambda s, n: rss(("Faille", NOW)),
                            gemini=lambda p, s: json.dumps({"infos": [{"numeros": [1], "importance": 8, "texte": text}]}))
        self.assertNotRegex(result["texte"], r"CVE|http|\*")
        self.assertIn("Exemple", result["texte"])


class CreneauxTest(TempDataTest):
    def test_7h45_et_20h_heure_de_paris_ete_comme_hiver(self):
        for month, utc in ((1, ["06:45", "19:00"]), (7, ["05:45", "18:00"])):
            slots = revue.revue_slots(datetime(2026, month, 15, 3, tzinfo=revue.PARIS))
            self.assertEqual([f"{s:%H:%M}" for s in slots], ["07:45", "20:00"])
            self.assertEqual([f"{s.astimezone(timezone.utc):%H:%M}" for s in slots], utc)

    def test_aucun_appel_aux_anciens_horaires(self):
        calls = revue.RevueCalls()
        state = {"slots_fired": {}}
        for hour in (7, 19):
            old = NOW.replace(hour=hour, minute=30)
            self.assertIsNone(calls.current_slot(old))
            self.assertIsNone(news.due_slot(state, old))
        self.assertIsNotNone(news.due_slot(state, NOW.replace(hour=12, minute=15)))

    def run_morning(self, build):
        """Fait défiler le créneau du matin et renvoie les heures de mise en file."""
        queued, calls = [], revue.RevueCalls()
        thread = mock.Mock(side_effect=lambda target, args, daemon: mock.Mock(start=lambda: target(*args)))
        real_add = common.add_revue
        with mock.patch.object(revue, "build_revue", build), mock.patch.object(revue.threading, "Thread", thread), \
                mock.patch.object(revue, "add_revue", lambda r: (queued.append(now), real_add(r))):
            for second in range(0, 40 * 60, 5):
                now = NOW.replace(minute=30) + timedelta(seconds=second)
                if slot := calls.current_slot(now):
                    calls.run(slot, now)
        self.assertIsNone(revue.RevueCalls().current_slot(NOW.replace(minute=46)))  # après un redémarrage
        return [f"{q:%H:%M:%S}" for q in queued]

    def test_un_seul_appel_a_l_heure(self):
        self.assertEqual(self.run_morning(lambda: {"texte": "Revue.", "infos": []}), ["07:45:00"])
        with mock.patch.object(common, "in_quiet_hours", return_value=False):
            self.assertTrue(common.should_call(common.load_pending()))

    def test_revue_jamais_prete_appel_quand_meme(self):
        self.assertEqual(self.run_morning(lambda: None), ["07:50:00"])
        self.assertEqual(common.load_pending()["items"][0]["details"], revue.UNAVAILABLE["texte"])

    def test_revue_remplace_ce_qui_n_a_pas_ete_ecoute(self):
        common.add_news("Page changée", "", "test")
        common.add_news("Point actus", "midi", common.DIGEST_SOURCE)
        common.add_revue({"texte": "matin", "infos": []})
        common.add_revue({"texte": "soir", "infos": []})
        self.assertEqual([i["details"] for i in common.load_pending()["items"]], ["", "soir"])

    def test_point_actus_recent_rappele_a_gemini(self):
        revue.HISTORY_DIR.mkdir()
        event = {"delivered_at": "2026-12-27T12:16:00",
                 "items": [{"title": "Point actus", "details": "- Cuba", "source": common.DIGEST_SOURCE}]}
        (revue.HISTORY_DIR / "a.json").write_text(json.dumps(event), encoding="utf-8")
        self.assertEqual([a["texte"] for a in revue.load_announced(NOW)], ["- Cuba"])


if __name__ == "__main__":
    unittest.main()
