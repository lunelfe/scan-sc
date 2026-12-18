import os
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


class VersionActive(unittest.TestCase):
    def test_game_log_le_plus_recent_et_cache_par_version(self):
        with tempfile.TemporaryDirectory() as d:
            for nom, age in (("LIVE", 100), ("PTU", 10)):
                (Path(d) / nom / "Bin64").mkdir(parents=True)
                (Path(d) / nom / "Bin64" / "StarCitizen.exe").write_bytes(b"")
                log = Path(d) / nom / "Game.log"
                log.write_text("", encoding="utf-8")
                os.utime(log, (time.time() - age, time.time() - age))
            live = Path(d) / "LIVE"
            self.assertEqual(t.version_active(live).name, "PTU")
            os.utime(live / "Game.log")
            self.assertEqual(t.version_active(live).name, "LIVE")
            cache = Path(d) / "data" / "telemetrie_schema.pb"
            self.assertEqual(t.cache_version(cache, live, live), cache)
            self.assertEqual(t.cache_version(cache, Path(d) / "PTU", live).name, "telemetrie_schema-PTU.pb")


class PhraseSecrete(unittest.TestCase):
    def test_profil_puis_user_cfg(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(t.phrase_secrete(d))
            profil = Path(d) / "user" / "client" / "0" / "Profiles" / "default"
            profil.mkdir(parents=True)
            (profil / "attributes.xml").write_text(
                '<Attributes>\n <Attr name="GameTelemetryEnabled" value="1"/>\n'
                ' <Attr name="GameTelemetryPassphrase" value="abc-&amp;-def"/>\n</Attributes>', encoding="utf-8")
            self.assertEqual(t.phrase_secrete(d), "abc-&-def")
            # Une phrase fixée dans user.cfg passe avant celle du profil.
            (Path(d) / "user.cfg").write_text("server.game.telemetry.passphrase = choisie\n", encoding="utf-8")
            self.assertEqual(t.phrase_secrete(d), "choisie")


class ResumePtu(unittest.TestCase):
    BRUT = {
        "actor": {"state": {"locomotion": "ACTOR_LOCOMOTION_STATE_SEATED", "crew_role": "ACTOR_CREW_ROLE_PILOT",
                            "operator_mode": "ACTOR_OPERATOR_MODE_QUANTUM_NAVIGATION", "crime_stat": 2,
                            "player_name": "Pilote",
                            "location": {"hierarchy": [{"id": "stanton", "display_name": "Stanton"},
                                                       {"id": "hur", "display_name": "Hurston"}],
                                         "jurisdiction": {"display_name": "Hurston Dynamics"},
                                         "armistice_zone": False},
                            "tracked_contract": {"revision": 3, "details": {
                                "contract_id": "c1", "title": "Livraison", "giver_name": "Covalex",
                                "current_objective": {"text": "Aller à Lorville"},
                                "objectives_completed": 1, "objectives_total": 3, "ends_at_unix_ms": "1800000000000"}}}},
        "vehicle": {"state": {"class_name": "AEGS_Gladius_123456789", "health": 0.8,
                              "shields": {"level": 0.5, "faces": [1.0, 0.25]},
                              "master_mode": {"mode": "VEHICLE_MASTER_MODE_NAVIGATION", "spooled": True},
                              "quantum_travel": {"state": "QUANTUM_TRAVEL_STATE_TRAVELING", "spool_ratio": 1.0,
                                                 "calibration_ratio": 1.0, "destination": {"display_name": "Lorville"},
                                                 "eta_seconds": 42.0, "remaining_distance_m": 1.5e9}}},
        "game": {"state": "GAME_STATE_IN_GAME", "menu_open": False, "game_mode": "PU",
                 "debug": {"fps": 60.0, "network": {"ping_ms": 35.0}, "server": {"fps": 30.0}, "shard_name": "EU-1"}},
    }

    def test_champs_ptu(self):
        r = t.resumer(self.BRUT)
        p, v, j = r["perso"], r["vaisseau"], r["jeu"]
        self.assertEqual(p["operateur"], "quantum_navigation")
        self.assertEqual(p["lieu"], ["Stanton", "Hurston"])
        self.assertEqual(p["juridiction"], "Hurston Dynamics")
        self.assertIs(p["armistice"], False)
        self.assertEqual(p["contrat"]["titre"], "Livraison")
        self.assertEqual(p["contrat"]["fin_ms"], 1800000000000)
        self.assertEqual(p["crimestat"], 2)
        self.assertAlmostEqual(v["coque"], 80)
        self.assertEqual(v["bouclier"], {"niveau": 50, "faces": [100, 25]})
        self.assertEqual(v["mode"], "navigation")
        self.assertEqual(v["qt"]["etat"], "traveling")
        self.assertEqual(v["qt"]["destination"], "Lorville")
        self.assertEqual((j["fps"], j["ping"], j["serveur_fps"], j["shard"]), (60.0, 35.0, 30.0, "EU-1"))

    def test_zero_recu_n_est_pas_absent(self):
        brut = {"vehicle": {"state": {"class_name": "AEGS_Gladius", "health": 0.0,
                                      "quantum_travel": {"state": "QUANTUM_TRAVEL_STATE_TRAVELING",
                                                         "eta_seconds": 0.0, "remaining_distance_m": 0.0}}}}
        v = t.resumer(brut)["vaisseau"]
        self.assertEqual(v["coque"], 0)
        self.assertEqual((v["qt"]["eta"], v["qt"]["distance"]), (0.0, 0.0))
        sans = t.resumer({"vehicle": {"state": {"class_name": "AEGS_Gladius",
                                                "quantum_travel": {"state": "QUANTUM_TRAVEL_STATE_IDLE"}}}})["vaisseau"]
        self.assertIsNone(sans["coque"])
        self.assertIsNone(sans["qt"]["eta"])

    def test_live_sans_champs_ptu(self):
        r = t.resumer({"actor": {"state": {"locomotion": "ACTOR_LOCOMOTION_STATE_SEATED"}},
                       "vehicle": {"state": {"class_name": "GLSN_Shiv"}}})
        self.assertIsNone(r["jeu"])
        for cle in ("operateur", "lieu", "juridiction", "armistice", "contrat", "crimestat"):
            self.assertIsNone(r["perso"][cle], cle)
        for cle in ("coque", "bouclier", "mode", "qt"):
            self.assertIsNone(r["vaisseau"][cle], cle)

    def test_annonce_blessure_du_journal(self):
        al = t.Alertes()
        b = {"zone": "bras_g", "nom": "Bras gauche", "gravite": "modérée", "niveau": 2}
        phrases = al.verifier(t.resumer({}), [("blessure", b)])
        self.assertTrue(any("bras gauche" in p and "2" in p for p in phrases), phrases)

    def test_boucliers_qui_chargent_ne_sont_pas_une_alerte(self):
        a = t.Alertes()
        def tour(niveau, gen=True, nom="ANVL_Carrack"):
            return a.verifier({"perso": {}, "vaisseau": {"nom": nom, "moteurs": True, "boucliers": gen, "voyants": {},
                                                          "bouclier": {"niveau": niveau}}})
        # Démarrage : 0 -> 100 %, aucune annonce.
        for n in (0, 5, 12, 20, 31, 36, 60, 100):
            self.assertEqual(tour(n), [])
        # Sous le feu : la baisse sous 25 % est annoncée une fois.
        self.assertEqual(tour(40), [])
        self.assertEqual(tour(22), ["Boucliers à 22 pour cent."])
        self.assertEqual(tour(10), [])
        # Générateurs coupés puis rallumés : la recharge n'est pas annoncée.
        tour(0, gen=False)
        for n in (0, 10, 20):
            self.assertEqual(tour(n), [])
        # Changement de vaisseau en cours de charge : pas d'annonce non plus.
        tour(80)
        self.assertEqual(tour(5, nom="AEGS_Gladius"), [])
        self.assertEqual(tour(15, nom="AEGS_Gladius"), [])

    def test_annonces_ptu(self):
        a = t.Alertes()
        base = {"nom": "AEGS_Gladius", "moteurs": True, "boucliers": True, "voyants": {}}
        a.verifier({"perso": {"crimestat": 0, "armistice": True},
                    "vaisseau": {**base, "bouclier": {"niveau": 80}, "qt": {"etat": "traveling", "destination": "Lorville"}}})
        dites = a.verifier({"perso": {"crimestat": 1, "armistice": False},
                            "vaisseau": {**base, "bouclier": {"niveau": 20}, "qt": {"etat": "idle"}}})
        self.assertEqual(dites, ["Boucliers à 20 pour cent.", "CrimeStat 1.", "Sortie de la zone d'armistice.",
                                 "Arrivée : Lorville."])
        self.assertEqual(a.verifier({"perso": {"crimestat": 1, "armistice": False},
                                     "vaisseau": {**base, "bouclier": {"niveau": 15}, "qt": {"etat": "idle"}}}), [])


@unittest.skipUnless(t.grpc and Path(r"C:\Program Files\Roberts Space Industries\StarCitizen\PTU\Bin64\StarCitizen.exe").exists(),
                     "PTU ou grpc absent")
class SchemaPtu(unittest.TestCase):
    def test_message_ptu_decode(self):
        """Encode un vrai message avec le schéma du PTU puis le passe dans resumer."""
        from google.protobuf import json_format
        exe = Path(r"C:\Program Files\Roberts Space Industries\StarCitizen\PTU\Bin64\StarCitizen.exe")
        with tempfile.TemporaryDirectory() as d:
            _, Reponse = t.charger_schema(exe, Path(d) / "schema.pb")
        if "game" not in Reponse.DESCRIPTOR.fields_by_name:
            self.skipTest("ce PTU n'a pas encore le cadre game")
        msg = Reponse()
        msg.vehicle.state.class_name = "AEGS_Gladius"
        msg.vehicle.state.shields.level = 0.5
        msg.vehicle.state.quantum_travel.state = 4  # TRAVELING
        msg.vehicle.state.quantum_travel.destination.display_name = "Lorville"
        msg.actor.state.locomotion = msg.actor.state.DESCRIPTOR.fields_by_name["locomotion"] \
            .enum_type.values_by_name["ACTOR_LOCOMOTION_STATE_SEATED"].number
        msg.actor.state.crime_stat = 3
        msg.actor.state.location.armistice_zone = True
        msg.game.debug.server.fps = 25
        msg.vehicle.state.health = 0.0  # présent à 0 : coque détruite, pas « inconnue »
        d = json_format.MessageToDict(Reponse.FromString(msg.SerializeToString()), preserving_proto_field_name=True,
                                      always_print_fields_with_no_presence=True)
        r = t.resumer(d)
        self.assertEqual(r["vaisseau"]["bouclier"]["niveau"], 50)
        self.assertEqual(r["vaisseau"]["qt"]["destination"], "Lorville")
        self.assertEqual(r["perso"]["crimestat"], 3)
        self.assertIs(r["perso"]["armistice"], True)
        self.assertEqual(r["jeu"]["serveur_fps"], 25)
        self.assertEqual(r["vaisseau"]["coque"], 0)


if __name__ == "__main__":
    unittest.main()
