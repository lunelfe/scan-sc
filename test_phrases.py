"""Phrases modifiables : modeles, coupure et reglages."""
import tempfile
import unittest
from pathlib import Path

import application
import lecture
import phrases
import telemetrie_jeu as t
from test_telemetrie import resume, vaisseau


class Phrases(unittest.TestCase):
    def test_defaut_et_modele(self):
        self.assertEqual(phrases.dire({}, "cible", nom="Gladius"), "Cible Gladius")
        self.assertEqual(phrases.dire({"cible": "Contact {nom} en vue"}, "cible", nom="Gladius"), "Contact Gladius en vue")
        self.assertEqual(phrases.dire({"cible": "{inconnu} {nom}"}, "cible", nom="X"), "{inconnu} X")

    def test_minerais(self):
        table = {"Bexalite": 3170}
        p = {"minerai": "{nombre} {unite} de {minerai}"}
        self.assertEqual(list(lecture.analyser_minerais(["6340"], table, 10, p).values()), ["2 rochers de Bexalite"])
        self.assertEqual(lecture.analyser_minerais(["6340"], table, 10, {"minerai": ""}), {})

    def test_cible_coupee_en_partie(self):
        c = lecture.Cible(nom="GLADIUS", modele="Gladius", faction="INCONNU", distance="1,50 kilomètre")
        self.assertEqual(lecture.phrase_cible(c, {"ir": False}, {"faction_inconnue": "", "distance": "distance {distance}"}),
                         "Cible Gladius, distance 1,50 kilomètre")

    def test_telemetrie(self):
        a = t.Alertes()
        a.verifier(resume(vaisseau=vaisseau()))
        self.assertEqual(a.verifier(resume(sante=20), textes={"sante_faible": "Attention, santé {valeur}"}), ["Attention, santé 20"])
        self.assertEqual(a.verifier(resume(), ["GAME_EVENT_TYPE_ACTOR_DEAD"], textes={"mort": ""}), [])

    def test_reglages(self):
        with tempfile.TemporaryDirectory() as d:
            chemin = Path(d) / "r.json"
            r = application.charger_reglages(chemin)
            self.assertEqual(r["phrases"], {})
            self.assertEqual(application.valider_reglage("phrases.mort", " Tu es mort "), "Tu es mort")
            self.assertIsNone(application.valider_reglage("phrases.mort", None))
            with self.assertRaises(ValueError):
                application.valider_reglage("phrases.nimporte", "x")
            r["phrases"] = {"mort": "Game over", "ancienne": "x"}
            application.sauver_reglages(r, chemin)
            self.assertEqual(application.charger_reglages(chemin)["phrases"], {"mort": "Game over"})


if __name__ == "__main__":
    unittest.main()
