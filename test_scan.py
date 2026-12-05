import io
import itertools
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import application
import chemins
import lecture
import moteur
import plans
import voix as module_voix

SIGNATURES = lecture.charger_json("signatures.json")
VAISSEAU = lecture.table_signatures(SIGNATURES, "vaisseau")
MODELES = lecture.Modeles(lecture.charger_json("vaisseaux.json"))
CAPTURES = r"C:\Program Files\Roberts Space Industries\StarCitizen\LIVE\screenshots"
CAPTURE_CIBLE = os.path.join(CAPTURES, "ScreenShot-2026-06-22_22-01-15-02D.jpg")
ESSAI_RECLAIMER = os.path.join("debug", "20261103-233558.png")
ESSAI_SCAN = os.path.join("debug", "20261103-233451.png")
ESSAI_FERRAILLE = os.path.join("debug", "20261103-233437.png")


def ligne(texte, x, y, h=30, l=100):
    return {"texte": texte, "x": x, "y": y, "l": l, "h": h}


class Minerais(unittest.TestCase):
    def test_formats_de_nombres(self):
        for texte in ["18000", "18 000", "18,000", "18.000", "RS 18000", "18\u202f000", "18O00"]:
            self.assertIn(18000, lecture.extraire_nombres([texte]), texte)

    def test_multiple_exact(self):
        self.assertEqual(lecture.identifier(18000, VAISSEAU, 10), [("Bexalite", 5)])
        self.assertEqual(lecture.identifier(18001, VAISSEAU, 10), [])
        self.assertEqual(lecture.identifier(3170 * 11, VAISSEAU, 10), [])

    def test_rares_en_premier(self):
        textes = list(lecture.analyser_minerais(["4300", "3170"], VAISSEAU, 10).values())
        self.assertEqual(textes, ["Quantainium, 1 rocher", "Glace, 1 rocher"])

    def test_ferraille(self):
        table = lecture.table_signatures(SIGNATURES, "vaisseau", ferraille=True)
        self.assertEqual(list(lecture.analyser_minerais(["2,000"], table, 10).values()), ["Ferraille, 1 panneau"])
        self.assertEqual(list(lecture.analyser_minerais(["9 10,000"], table, 10).values()), ["Ferraille, 5 panneaux"])
        self.assertIn("ambiguë", list(lecture.analyser_minerais(["18000"], table, 10).values())[0])
        self.assertEqual(lecture.analyser_minerais(["10000"], VAISSEAU, 10), {})

    def test_ambiguites(self):
        for (a, x), (b, y) in itertools.combinations(VAISSEAU.items(), 2):
            for i, j in itertools.product(range(1, 11), repeat=2):
                if x * i == y * j:
                    self.assertIn("ambiguë", list(lecture.analyser_minerais([str(x * i)], VAISSEAU, 10).values())[0])


class Vaisseaux(unittest.TestCase):
    def test_modele_exact_et_approche(self):
        self.assertEqual(MODELES.reconnaitre("GLADIUS"), "Gladius")
        self.assertEqual(MODELES.reconnaitre("Aegis Avenger Stalker"), "Avenger Stalker")
        self.assertEqual(MODELES.reconnaitre("GLAD1US"), "Gladius")

    def test_nom_inconnu(self):
        self.assertIsNone(MODELES.reconnaitre("INCONNU"))
        self.assertIsNone(MODELES.reconnaitre("FACTION"))

    def test_contacts_ignore_mon_vaisseau(self):
        self.assertEqual(MODELES.contacts(["GREY'S SHIV : LUNELFE", "Cutlass Black"], "lunelfe"), ["Cutlass Black"])

    def test_valeurs(self):
        self.assertEqual(lecture.lire_valeur("973.9"), "973,9")
        for texte in ["3.4K", "3.4H", "3.414", "3. 4K", "cs 3.4K", "3—4K"]:
            self.assertEqual(lecture.lire_valeur(texte), "3,4 mille", texte)
        self.assertIsNone(lecture.lire_valeur("cs"))
        self.assertIsNone(lecture.lire_valeur("21"))

    def test_distance(self):
        self.assertEqual(lecture.lire_distance(["VELOCITE>OM/S (0. 281411)"]), "0,28 kilomètre")
        self.assertEqual(lecture.lire_distance(["VELOCITE>OII/S co.28H11)"]), "0,28 kilomètre")
        self.assertEqual(lecture.lire_distance(["VELOCITE>0M/S (261M)"]), "261 mètres")
        self.assertEqual(lecture.lire_distance(['VELOCITE>OII//S [18.31K")']), "18,31 kilomètres")
        self.assertEqual(lecture.lire_distance(["VELOCITE>OII/S C 18"]), "")

    def test_panneau_complet(self):
        lignes = [
            ligne("GLADIUS", 400, 500), ligne("FACTION > INCONNU", 350, 540, l=200),
            ligne("VELOCITE>120M/S (1.50KM)", 300, 580), ligne("973.9", 300, 640),
            ligne("0.0", 300, 670), ligne("3.414", 450, 640), ligne("4. 2K", 650, 640), ligne("912.7", 450, 670),
        ]
        c = lecture.lire_cible(lignes, MODELES)
        self.assertEqual((c.modele, c.faction, c.distance), ("Gladius", "INCONNU", "1,50 kilomètre"))
        self.assertEqual((c.ir, c.em, c.cs), ("973,9", "3,4 mille", "4,2 mille"))

    def test_seule_la_ligne_haute_compte(self):
        lignes = [ligne("FACTION > INCONNU", 350, 540), ligne("34.3", 300, 670), ligne("912.7", 450, 670)]
        c = lecture.lire_cible(lignes, MODELES)
        self.assertEqual((c.ir, c.em), ("", ""))

    def test_panneau_de_scan_distinct(self):
        lignes = [ligne("PROPRIÉTAIRE: SéCURITé", 500, 1700), ligne("FACTION: SéCURITé", 500, 1760)]
        self.assertIsNone(lecture.trouver_faction(lignes))

    def test_ecran_de_scan(self):
        lignes = [
            ligne("ORBITAL BROAD", 1000, 1500), ligne("> SENTINELLE", 1000, 1550), ligne("ORBITAL BROAD", 1000, 1590),
            ligne("SéCURITé", 1000, 1630), ligne("PROPRIéTAIRE: SéCURITé", 800, 1700), ligne("FACTION: SéCURITé", 800, 1760),
        ]
        scan = lecture.lire_ecran_scan(lignes)
        self.assertEqual(scan, {"titre": "Sentinelle Orbital Broad Sécurité", "faction": "Sécurité"})
        self.assertIsNone(lecture.lire_ecran_scan([ligne("BALAYAGE", 0, 0)]))

    def test_fusion_garde_le_plus_complet(self):
        a = lecture.Cible(nom="INCONNU", faction="INCONNU", ir="1,0")
        b = lecture.Cible(nom="AEGIS RECLAIMER", modele="Reclaimer", ir="1,0 mille", em="2,0 mille")
        c = lecture.fusionner_cibles([a, None, b])
        self.assertEqual((c.nom, c.modele, c.faction, c.ir, c.em), ("AEGIS RECLAIMER", "Reclaimer", "INCONNU", "1,0 mille", "2,0 mille"))
        self.assertIsNone(lecture.fusionner_cibles([None]))

    def test_redressement(self):
        l = [{"texte": "a", "x": 100.0, "y": 0.0, "l": 1, "h": 1}]
        moteur.redresser(l, 90, 0, 0)
        self.assertAlmostEqual(l[0]["x"], 0)
        self.assertAlmostEqual(l[0]["y"], 100)

    def test_options_de_phrase(self):
        c = lecture.Cible(modele="Gladius", faction="INCONNU", distance="1,50 kilomètre", ir="973,9")
        self.assertEqual(lecture.phrase_cible(c, {}), "Cible Gladius, faction inconnue, à 1,50 kilomètre, infrarouge 973,9")
        self.assertEqual(lecture.phrase_cible(c, {"faction": False, "distance": False, "ir": False}), "Cible Gladius")

    def test_sans_panneau(self):
        self.assertIsNone(lecture.lire_cible([ligne("VEL", 0, 0)], MODELES))


class Chemins(unittest.TestCase):
    def test_copie_voisine_prioritaire(self):
        with tempfile.TemporaryDirectory() as racine, tempfile.TemporaryDirectory() as embarque:
            sauve = chemins.RACINE, chemins.RESSOURCES
            chemins.RACINE, chemins.RESSOURCES = Path(racine), Path(embarque)
            try:
                (Path(embarque) / "a.json").write_text('{"source": "exe"}', encoding="utf-8")
                self.assertEqual(lecture.charger_json("a.json"), {"source": "exe"})
                (Path(racine) / "a.json").write_text('{"source": "voisin"}', encoding="utf-8")
                self.assertEqual(lecture.charger_json("a.json"), {"source": "voisin"})
            finally:
                chemins.RACINE, chemins.RESSOURCES = sauve

    def test_reglages_crees_avec_leur_dossier(self):
        with tempfile.TemporaryDirectory() as d:
            chemin = Path(d) / "nouveau" / "r.json"
            application.sauver_reglages({"vitesse": 120}, chemin)
            self.assertEqual(application.charger_reglages(chemin)["vitesse"], 120)


class Declencheur(unittest.TestCase):
    def test_filtre_de_repetition(self):
        f = moteur.Filtre()
        a = [(("minerai", 1), "A")]
        self.assertEqual(f.nouveaux(a, 15, maintenant=100), ["A"])
        self.assertEqual(f.nouveaux(a, 15, maintenant=110), [])
        self.assertEqual(f.nouveaux(a, 15, maintenant=116), ["A"])

    def test_joystick_absent_sans_erreur(self):
        self.assertEqual(moteur.boutons_joystick(15), 0)

    def test_reglages_completes_par_defaut(self):
        with tempfile.TemporaryDirectory() as d:
            chemin = Path(d) / "r.json"
            chemin.write_text('{"vitesse": 150, "champs": {"ir": false}}', encoding="utf-8")
            r = application.charger_reglages(chemin)
            self.assertEqual((r["vitesse"], r["champs"]["ir"], r["champs"]["em"], r["volume"]), (150, False, True, 100))
            chemin.write_text("{abime", encoding="utf-8")
            self.assertEqual(application.charger_reglages(chemin)["vitesse"], application.DEFAUTS["vitesse"])


class Windows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.aide = moteur.Aide()
        cls.voix = module_voix.Voix(muet=True)
        cls.analyseur = moteur.Analyseur(cls.aide)
        cls.r = application.charger_reglages(Path("absent.json"))

    @classmethod
    def tearDownClass(cls):
        cls.aide.fermer()
        cls.voix.fermer()

    def test_minerai_de_bout_en_bout(self):
        image = Image.new("RGB", (3840, 2160), (12, 18, 24))
        ImageDraw.Draw(image).text((1700, 900), "RS 18000", font=ImageFont.truetype("arial.ttf", 26), fill=(90, 230, 210))
        self.assertEqual([p for _, p in self.analyseur.analyser(image, {**self.r, "ferraille": False})], ["Bexalite, 5 rochers"])

    def test_voix_windows(self):
        voix = [v for v in self.voix.lister() if v["groupe"] == "Windows"]
        self.assertGreaterEqual(len(voix), 2)
        for v in voix:
            for effet in module_voix.EFFETS:
                final = self.voix.preparer("Test", {**self.r, "voix": v["id"], "vitesse": 150, "hauteur": 10, "volume": 50, "effet": effet})
                signal, _ = module_voix.lire_wav(final)
                self.assertGreater(np.abs(signal).max(), 0.01, f"{v['nom']} {effet}")

    def test_voix_en_ligne(self):
        voix = [v for v in self.voix.lister() if v["groupe"] == "en ligne"]
        self.assertGreaterEqual(sum(v["genre"] == "femme" for v in voix), 6)
        for v in voix:
            final = self.voix.synthese("Ferraille, 5 panneaux.", {**self.r, "voix": v["id"]})
            signal, taux = module_voix.lire_wav(final)
            self.assertGreater(len(signal) / taux, 0.5, v["nom"])

    def test_prereglage_jarvis(self):
        r = {**self.r, **module_voix.PREREGLAGE_JARVIS}
        signal, _ = module_voix.lire_wav(self.voix.preparer("Bonjour capitaine.", r))
        self.assertGreater(np.abs(signal).max(), 0.01)

    def test_repli_sans_reseau(self):
        messages = []
        self.voix.signaler = messages.append
        original = self.voix.synthese_en_ligne

        def panne(*_):
            raise OSError("pas de réseau")

        self.voix.synthese_en_ligne = panne
        try:
            final = self.voix.preparer("Phrase de repli.", {**self.r, "voix": "edge:fr-FR-DeniseNeural"})
        finally:
            self.voix.synthese_en_ligne = original
            self.voix.signaler = lambda _: None
        self.assertTrue(final.exists())
        self.assertIn("indisponible", messages[0])

    @unittest.skipUnless(os.path.exists(ESSAI_FERRAILLE), "capture absente")
    def test_essai_ferraille(self):
        with Image.open(ESSAI_FERRAILLE) as image:
            annonces = [p for _, p in self.analyseur.analyser(image.convert("RGB"), self.r)]
        self.assertIn("Ferraille, 5 panneaux", annonces)

    @unittest.skipUnless(os.path.exists(CAPTURE_CIBLE), "capture absente")
    def test_vrai_panneau_de_cible(self):
        with Image.open(CAPTURE_CIBLE) as image:
            annonces = dict(self.analyseur.analyser(image.convert("RGB"), self.r))
        phrase = next(p for c, p in annonces.items() if c[0] == "cible")
        print("\nPanneau reel :", phrase)
        self.assertIn("Cible inconnue", phrase)
        self.assertIn("faction inconnue", phrase)

    @unittest.skipUnless(os.path.exists(ESSAI_RECLAIMER), "capture absente")
    def test_essai_reclaimer(self):
        with Image.open(ESSAI_RECLAIMER) as image:
            annonces = dict(self.analyseur.analyser(image.convert("RGB"), self.r))
        phrase = next(p for c, p in annonces.items() if c[0] == "cible")
        print("\nReclaimer :", phrase)
        for attendu in ("Cible Reclaimer", "faction inconnue", "21,6 mille", "36,2 mille"):
            self.assertIn(attendu, phrase)
        self.assertNotIn("912", phrase)
        self.assertTrue(any(c[0] == "scan" for c in annonces))

    @unittest.skipUnless(os.path.exists(ESSAI_SCAN), "capture absente")
    def test_essai_ecran_de_scan_seul(self):
        with Image.open(ESSAI_SCAN) as image:
            annonces = dict(self.analyseur.analyser(image.convert("RGB"), self.r))
        self.assertFalse(any(c[0] == "cible" for c in annonces))
        self.assertIn("Sentinelle", next(p for c, p in annonces.items() if c[0] == "scan"))


class Interface(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dossier = tempfile.TemporaryDirectory()
        d = Path(cls.dossier.name)
        cls.sauve = plans.STATE_PATH, plans.SCAN_CACHE_PATH, plans.CATALOG_PATH
        plans.STATE_PATH = str(d / "state.json")
        plans.SCAN_CACHE_PATH = str(d / "cache.json")
        plans.CATALOG_PATH = str(d / "none.json")
        cls.service = application.ServiceScan(muet=True, chemin_reglages=d / "r.json")
        for _ in range(200):
            if cls.service.pret:
                break
            time.sleep(0.05)
        cls.serveur = plans.creer_serveur(plans.App(str(d)), application.Routes(cls.service), 7990)
        threading.Thread(target=cls.serveur.serve_forever, daemon=True).start()
        cls.port = cls.serveur.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.serveur.shutdown()
        cls.serveur.server_close()
        cls.service.fermer()
        plans.STATE_PATH, plans.SCAN_CACHE_PATH, plans.CATALOG_PATH = cls.sauve
        cls.dossier.cleanup()

    def appel(self, chemin, corps=None, entetes=None):
        donnees = None if corps is None else (corps if isinstance(corps, bytes) else json.dumps(corps).encode())
        requete = urllib.request.Request(f"http://127.0.0.1:{self.port}{chemin}", data=donnees, headers=entetes or {"Content-Type": "application/json"})
        with urllib.request.urlopen(requete) as reponse:
            return reponse.read(), reponse.headers.get("Content-Type")

    def test_page_et_drapeau(self):
        page, _ = self.appel("/")
        for attendu in ("SCAN SC", 'data-page="plans"', 'data-page="fabrication"', 'id="fabPossible"', 'id="view"', "Importer SCMDB", "/drapeau.png"):
            self.assertIn(attendu, page.decode("utf-8"))
        image, genre = self.appel("/drapeau.png")
        self.assertEqual(genre, "image/png")
        self.assertEqual(image[:4], b"\x89PNG")

    def test_voix_et_etat(self):
        voix = json.loads(self.appel("/api/scan/voix")[0])
        self.assertGreaterEqual(len(voix["voix"]), 5)
        self.assertTrue(json.loads(self.appel("/api/scan/etat")[0])["pret"])

    def test_reglages(self):
        etat = json.loads(self.appel("/api/scan/reglage", {"cle": "vitesse", "valeur": "140"})[0])
        self.assertEqual(etat["reglages"]["vitesse"], 140)
        etat = json.loads(self.appel("/api/scan/reglage", {"cle": "champs.ir", "valeur": False})[0])
        self.assertFalse(etat["reglages"]["champs"]["ir"])
        for corps in ({"cle": "vitesse", "valeur": 900}, {"cle": "declencheur", "valeur": "x"}, {"cle": "inconnu", "valeur": 1}, {"cle": "effet", "valeur": "x"}):
            with self.assertRaises(urllib.error.HTTPError) as erreur:
                self.appel("/api/scan/reglage", corps)
            self.assertEqual(erreur.exception.code, 400)

    def test_surveillance(self):
        self.assertTrue(json.loads(self.appel("/api/scan/basculer", {})[0])["actif"])
        self.assertFalse(json.loads(self.appel("/api/scan/basculer", {})[0])["actif"])

    def test_image(self):
        tampon = io.BytesIO()
        Image.new("RGB", (800, 600)).save(tampon, "PNG")
        reponse = self.appel("/api/scan/image", tampon.getvalue(), {"Content-Type": "image/png", "X-Nom-Fichier": "vide%20test.png"})
        self.assertEqual(json.loads(reponse[0]), {"message": ""})
        self.assertIn("vide test.png", json.loads(self.appel("/api/scan/etat")[0])["journal"][-1])

    def test_securite(self):
        requete = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/scan/basculer", data=b"{}", headers={"Content-Type": "text/plain"})
        with self.assertRaises(urllib.error.HTTPError) as erreur:
            urllib.request.urlopen(requete)
        self.assertEqual(erreur.exception.code, 403)
        requete = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/scan/etat", headers={"Host": "exemple.com"})
        with self.assertRaises(urllib.error.HTTPError) as erreur:
            urllib.request.urlopen(requete)
        self.assertEqual(erreur.exception.code, 403)

    def test_partie_plans(self):
        self.assertIn("owned", json.loads(self.appel("/api/progress")[0]))

    def test_fabrication(self):
        etat = json.loads(self.appel("/api/fabrication", {"liste": "ressources", "cles": ["Iron"], "valeur": True})[0])
        self.assertEqual(etat["fabrication"]["ressources"], ["Iron"])
        with self.assertRaises(urllib.error.HTTPError) as erreur:
            self.appel("/api/fabrication", {"liste": "autre", "cles": ["Iron"], "valeur": True})
        self.assertEqual(erreur.exception.code, 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)
