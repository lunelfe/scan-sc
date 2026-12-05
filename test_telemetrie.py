import tempfile
import time
import unittest
from pathlib import Path

import telemetrie_jeu as t


def resume(sante=100, oxygene=100, vaisseau=None, role="pilot"):
    return {"perso": {"sante": sante, "oxygene": oxygene, "role": role}, "vaisseau": vaisseau}


def vaisseau(**kw):
    base = {"nom": "GLSN_Shiv", "moteurs": True, "hydrogene": 80, "quantum": 80, "voyants": {"hit": "nominal"}}
    return {**base, **kw}


class Alertes(unittest.TestCase):
    def test_seuil_puis_rearmement(self):
        a = t.Alertes()
        self.assertEqual(a.verifier(resume(sante=50)), [])
        self.assertEqual(a.verifier(resume(sante=25)), ["Santé faible, 25 pour cent."])
        self.assertEqual(a.verifier(resume(sante=20)), [])        # pas de répétition
        self.assertEqual(a.verifier(resume(sante=35)), [])        # pas encore réarmée (marge)
        a.verifier(resume(sante=45))                               # réarmée
        self.assertEqual(a.verifier(resume(sante=20)), ["Santé faible, 20 pour cent."])

    def test_carburant_ignore_moteurs_coupes(self):
        a = t.Alertes()
        a.verifier(resume(vaisseau=vaisseau()))
        self.assertEqual(a.verifier(resume(vaisseau=vaisseau(moteurs=False, hydrogene=0, quantum=0))), [])
        self.assertEqual(a.verifier(resume(vaisseau=vaisseau(hydrogene=10))), ["Hydrogène faible, 10 pour cent."])

    def test_voyant_majeur_avec_delai(self):
        a = t.Alertes(delai_voyant_s=8)
        a.verifier(resume(vaisseau=vaisseau()), maintenant=0)
        self.assertEqual(a.verifier(resume(vaisseau=vaisseau(voyants={"hit": "major_flashing"})), maintenant=1), ["Impact !"])
        self.assertEqual(a.verifier(resume(vaisseau=vaisseau(voyants={"hit": "major_on"})), maintenant=2), [])
        a.verifier(resume(vaisseau=vaisseau(voyants={"hit": "nominal"})), maintenant=3)
        self.assertEqual(a.verifier(resume(vaisseau=vaisseau(voyants={"hit": "major_on"})), maintenant=4), [])  # trop tôt
        a.verifier(resume(vaisseau=vaisseau(voyants={"hit": "nominal"})), maintenant=10)
        self.assertEqual(a.verifier(resume(vaisseau=vaisseau(voyants={"hit": "major_on"})), maintenant=11), ["Impact !"])

    def test_aux_commandes_et_evenements(self):
        a = t.Alertes()
        self.assertEqual(a.verifier(resume(vaisseau=vaisseau())), ["Aux commandes : GLSN Shiv."])
        self.assertEqual(a.verifier(resume(vaisseau=vaisseau())), [])
        self.assertEqual(a.verifier(resume(), ["GAME_EVENT_TYPE_ACTOR_DOWNED"]), ["Tu es à terre."])


class Resume(unittest.TestCase):
    BRUT = {
        "actor": {"vitals": {"health": {"current": 80.0, "max": 100.0}, "oxygen": {"current": 0.5, "max": 1.0}},
                  "state": {"locomotion": "ACTOR_LOCOMOTION_STATE_SEATED", "crew_role": "ACTOR_CREW_ROLE_PILOT",
                            "seat_name": "GLSN_Shiv_Seat_Pilot_950481695639", "uec_balance": "13893477"}},
        "vehicle": {"state": {"name": "GLSN_Shiv_950481695588", "class_name": "GLSN_Shiv",
                              "flight": {"instruments": {"speed": 212.0, "hydrogen_fuel": 0.83, "quantum_fuel": 0.5}},
                              "power": {"engines": True},
                              "annunciators": {"misl": "ANNUNCIATOR_STATE_MAJOR_FLASHING"}}},
        "weapons": {"weapons": [{"ready_to_fire": True}, {"ready_to_fire": False}],
                    "countermeasures": [{"type": "COUNTERMEASURE_TYPE_DECOY", "amount": 48}]},
    }

    def test_resumer(self):
        r = t.resumer(self.BRUT)
        self.assertEqual(r["perso"]["sante"], 80)
        self.assertEqual(r["perso"]["oxygene"], 50)
        self.assertEqual(r["perso"]["siege"], "GLSN_Shiv_Seat_Pilot")
        self.assertEqual(r["perso"]["uec"], 13893477)
        v = r["vaisseau"]
        self.assertEqual(v["nom"], "GLSN_Shiv")
        self.assertAlmostEqual(v["hydrogene"], 83)
        self.assertEqual(v["voyants"]["misl"], "major_flashing")
        self.assertEqual((v["armes_pretes"], v["armes"]), (1, 2))
        self.assertEqual(v["contre_mesures"], {"decoy": 48})
        self.assertEqual(v["classe"], "GLSN_Shiv")
        self.assertTrue(v["alimentation"]["engines"])
        self.assertEqual(v["aides"]["coupled"], {"actif": False, "dispo": False})

    def test_a_pied_pas_de_vaisseau(self):
        brut = {**self.BRUT, "actor": {**self.BRUT["actor"], "state": {"locomotion": "ACTOR_LOCOMOTION_STATE_ON_FOOT"}}}
        self.assertIsNone(t.resumer(brut)["vaisseau"])

    def test_vaisseau_oublie_quand_le_jeu_ne_l_envoie_plus(self):
        """Shiv, puis à pied, puis assis dans un ATLS (pas de cadre véhicule) : plus de Shiv."""
        brut, vus = {}, {}
        t.integrer(brut, self.BRUT, vus, 0.0)
        self.assertEqual(t.resumer(brut)["vaisseau"]["nom"], "GLSN_Shiv")
        a_pied = {"actor": {**self.BRUT["actor"], "state": {"locomotion": "ACTOR_LOCOMOTION_STATE_ON_FOOT"}}}
        t.integrer(brut, a_pied, vus, 0.5)
        t.integrer(brut, a_pied, vus, 5.0)
        atls = {"actor": {**self.BRUT["actor"], "state": {"locomotion": "ACTOR_LOCOMOTION_STATE_SEATED",
                                                          "seat_name": "ARGO_ATLS_Seat_123456789"}}}
        t.integrer(brut, atls, vus, 6.0)
        r = t.resumer(brut)
        self.assertIsNone(r["vaisseau"])
        self.assertEqual(r["perso"]["siege"], "ARGO_ATLS_Seat")

    def test_cadre_garde_pendant_un_court_trou(self):
        brut, vus = {}, {}
        t.integrer(brut, self.BRUT, vus, 0.0)
        t.integrer(brut, {"actor": self.BRUT["actor"]}, vus, 0.5)  # un message sans véhicule
        self.assertEqual(t.resumer(brut)["vaisseau"]["nom"], "GLSN_Shiv")

    def test_fusionner_garde_le_dernier_connu(self):
        etat = {"actor": {"vitals": {"health": 1}, "state": {"a": 1}}}
        t.fusionner(etat, {"actor": {"vitals": {"health": 2}}})
        self.assertEqual(etat, {"actor": {"vitals": {"health": 2}, "state": {"a": 1}}})


class Fiches(unittest.TestCase):
    JSON = b'{"data":{"game_name":"Grey\'s Shiv","manufacturer":{"name":"Grey\'s Market"},' \
           b'"images":[{"thumbnail_url":"https://x/thumb/a/600px-shiv.jpg.webp"}]}}'
    WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 fake"

    def attendre(self, fiches, classe):
        for _ in range(200):
            f = fiches.fiche(classe)
            if f is not None:
                return f
            time.sleep(0.01)
        self.fail("fiche jamais prête")

    def test_fiche_et_image_puis_cache(self):
        demandes = []

        def faux(url, delai=20):
            demandes.append(url)
            return self.JSON if "/vehicles/" in url else self.WEBP
        with tempfile.TemporaryDirectory() as d:
            fiches = t.FichesVaisseaux(d, telecharger=faux)
            f = self.attendre(fiches, "GLSN_Shiv")
            self.assertEqual((f["nom"], f["fabricant"], f["image"]), ("Grey's Shiv", "Grey's Market", True))
            self.assertIn("/1200px-", demandes[1])  # image agrandie demandée d'abord
            self.assertEqual(fiches.image("GLSN_Shiv"), (self.WEBP, "image/webp"))
            # Relu depuis le disque, sans nouvelle requête.
            n = len(demandes)
            self.assertEqual(t.FichesVaisseaux(d, telecharger=faux).fiche("GLSN_Shiv")["nom"], "Grey's Shiv")
            self.assertEqual(len(demandes), n)

    def test_erreur_reseau_non_gardee(self):
        def panne(url, delai=20):
            raise OSError("hors ligne")
        with tempfile.TemporaryDirectory() as d:
            fiches = t.FichesVaisseaux(d, telecharger=panne)
            self.assertTrue(self.attendre(fiches, "AEGS_Gladius").get("erreur"))
            self.assertIsNone(fiches.image("AEGS_Gladius"))
            self.assertFalse((Path(d) / "index.json").exists())

    def test_tout_precharger_et_variante(self):
        import json
        pages = {
            1: {"data": [{"class_name": "AEGS_Gladius", "game_name": "Aegis Gladius", "chassis_id": 7,
                          "images": [{"thumbnail_url": "https://x/600px-g.webp"}]}], "meta": {"last_page": 2}},
            2: {"data": [{"class_name": "AEGS_Gladius_Valiant", "game_name": "Gladius Valiant", "chassis_id": 7, "images": []},
                         {"class_name": "../mauvais"}], "meta": {"last_page": 2}},
        }

        def faux(url, delai=20):
            if "page%5Bnumber%5D=" in url:
                return json.dumps(pages[int(url.rsplit("=", 1)[1])]).encode()
            return self.WEBP
        with tempfile.TemporaryDirectory() as d:
            fiches = t.FichesVaisseaux(d, telecharger=faux)
            vus = []
            self.assertEqual(fiches.tout_precharger(lambda f, n: vus.append((f, n))), (2, 2))
            self.assertEqual(vus[-1], (2, 2))
            self.assertEqual(fiches.fiche("AEGS_Gladius_Valiant")["image_de"], "AEGS_Gladius")
            self.assertEqual(fiches.image("AEGS_Gladius_Valiant"), (self.WEBP, "image/webp"))
            self.assertFalse((Path(d) / "AEGS_Gladius_Valiant.img").exists())  # pas de copie

    def test_classe_refusee(self):
        with tempfile.TemporaryDirectory() as d:
            fiches = t.FichesVaisseaux(d, telecharger=lambda *a, **k: self.fail("pas de requête"))
            self.assertIsNone(fiches.fiche("../etc"))
            self.assertIsNone(fiches.image("../etc"))


class Reglages(unittest.TestCase):
    def test_ancienne_taille_overlay_oubliee(self):
        import json
        import application
        with tempfile.TemporaryDirectory() as d:
            chemin = Path(d) / "reglages.json"
            chemin.write_text(json.dumps({"tel_overlay_l": 300, "tel_overlay_h": 330, "volume": 40}), encoding="utf-8")
            r = application.charger_reglages(chemin)
            self.assertEqual((r["tel_overlay_l"], r["tel_overlay_h"], r["volume"]), (1000, 620, 40))
            # Une fois au nouveau format, la taille choisie est gardée.
            chemin.write_text(json.dumps({**r, "tel_overlay_l": 800}), encoding="utf-8")
            self.assertEqual(application.charger_reglages(chemin)["tel_overlay_l"], 800)


class Cfg(unittest.TestCase):
    def test_user_cfg(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(t.cfg_active(d))
            (Path(d) / "user.cfg").write_text("g_language = english\n", encoding="utf-8")
            self.assertFalse(t.cfg_active(d))
            (Path(d) / "user.cfg").write_text("g_language = english\ngrpc.client.server.enabled = 1\n", encoding="utf-8")
            self.assertTrue(t.cfg_active(d))


@unittest.skipUnless(t.grpc and Path(r"C:\Program Files\Roberts Space Industries\StarCitizen\LIVE\Bin64\StarCitizen.exe").exists(),
                     "jeu ou grpc absent")
class Schema(unittest.TestCase):
    def test_extraction_depuis_le_jeu(self):
        exe = Path(r"C:\Program Files\Roberts Space Industries\StarCitizen\LIVE\Bin64\StarCitizen.exe")
        with tempfile.TemporaryDirectory() as d:
            Requete, Reponse = t.charger_schema(exe, Path(d) / "schema.pb")
            self.assertIn("actor", Reponse.DESCRIPTOR.fields_by_name)
            self.assertIn("vehicle", Reponse.DESCRIPTOR.fields_by_name)
            # Deuxième appel : depuis le cache.
            t.charger_schema(exe, Path(d) / "schema.pb")


if __name__ == "__main__":
    unittest.main()
