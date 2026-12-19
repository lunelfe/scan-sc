import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import catalogue_jeu as c
import plans


def ref(nom):
    return f"file://./../../libs/foundry/records/x/{nom}.json"


def contrat(debug, rang, **plus):
    return {"debugName": debug, "minStanding": ref(rang), "paramOverrides": {
        "stringParamOverrides": [{"param": "Title", "value": "@titre"}],
        "boolParamOverrides": [{"param": "Illegal", "value": True}]},
        "additionalPrerequisites": [{"_Type_": "ContractPrerequisite_Locality", "localityAvailable": ref("Nyx1")}],
        "contractResults": {"contractResults": [{"_Type_": "BlueprintRewards", "chance": 1.0, "blueprintPool": ref("Liste")}]}, **plus}


def donnees():
    cout = lambda q: {"_Type_": "CraftingCost_Resource", "resource": {"_RecordName_": "ResourceType.RMC"}, "quantity": {"standardCargoUnits": q}}
    plan = {"processSpecificData": {"entityClass": ref("arme_a")}, "tiers": [{"recipe": {"costs": {
        "craftTime": {"minutes": 1, "seconds": 5.0},
        "mandatoryCost": {"_Type_": "CraftingCost_Select", "options": [cout(0.1), cout(0.2)]}}}}]}
    return {
        "plans": {"bp_a": ("BP_A", {"blueprint": plan})},
        "listes": {"liste": ("Liste", {"blueprintRewards": [{"blueprintRecord": ref("bp_a")}]})},
        "contrats": {"g": ("G", {"generators": [{
            "factionReputation": ref("F"), "reputationScope": ref("E"),
            "contracts": [contrat("M", "R0"), contrat("M", "R1"), contrat("Cachee", "R0", notForRelease=True)]}]})},
        "modeles": {}, "montants": {}, "lieux": {"nyx1": ("Nyx1", {"availableLocations": []})},
        "factions": {"f": ("F", {"displayName": "@faction"})},
        "echelles": {"e": ("E", {"standingMap": {"standings": [ref("R0"), ref("R1")]}})},
        "rangs": {"r0": ("R0", {"displayName": "@r0", "minReputation": 0}), "r1": ("R1", {"displayName": "@r1", "minReputation": 350})},
        "global": {"g": ("G", {"defaultBlueprintSelection": {"blueprintRecords": []}})},
        "ressources": {"b": ("B", {"groups": [{"_Type_": "ResourceType", "_RecordName_": "ResourceType.RMC", "displayName": "@rmc"}]})},
        "noms": {"arme_a": "@nom"}, "types": {"arme_a": "WeaponPersonal"},
        "textes": {"titre": "Prime : ~mission(TargetName|Last)", "faction": "Headhunters", "r0": "Applicant", "r1": "Jr.",
                   "rmc": "Recycled Material Composite", "nom": "Arme A"},
    }


class Construction(unittest.TestCase):
    def test_plan_mission_et_rangs(self):
        cat = c.Constructeur(donnees(), {"blueprints": [{"k": "BP_A", "c": "arme_a", "p": "https://photo"}]}).construire("5.0.0-LIVE.2")
        plan = cat["blueprints"][0]
        self.assertEqual((plan["n"], plan["ct"], plan["p"]), ("Arme A", 65, "https://photo"))
        self.assertEqual(plan["i"], [["Recycled Material Composite", 0.3, "scu"]])
        self.assertEqual(plan["m"], [["M", 1.0], ["M#2", 1.0]])  # meme nom technique, rangs differents
        self.assertEqual(cat["hidden_edges"], 1)
        m = cat["missions"]["M#2"]
        self.assertEqual((m["t"], m["f"], m["r"], m["rn"], m["s"], m["i"]), ("Prime : [TargetName]", "Headhunters", 350, "Jr.", ["Nyx"], True))
        self.assertEqual(cat["factions"], {"Headhunters": [["Applicant", 0], ["Jr.", 350]]})

    def test_fiches_a_la_suite(self):
        fiche = json.dumps({"_RecordName_": "T.Nom", "_RecordValue_": {"a": 1}})
        self.assertEqual(c.lire_fiches(fiche + "\r\n" + fiche.replace("Nom", "Autre") + "\n"), {"nom": ("Nom", {"a": 1}), "autre": ("Autre", {"a": 1})})

    def test_version_du_jeu(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(c.jeu_lisible("sb.exe", d))
            Path(d, "Data.p4k").write_bytes(b"")
            Path(d, "build_manifest.id").write_text(json.dumps({"Data": {"Branch": "sc-alpha-5.0.0", "RequestedP4ChangeNum": "42"}}))
            self.assertEqual(c.jeu_lisible("sb.exe", d)[2], "5.0.0-LIVE.42")
            self.assertIsNone(c.jeu_lisible(None, d))


class Rangs(unittest.TestCase):
    def test_le_nom_du_rang_est_garde(self):
        avant = {"factions": {"HH": [["Neutral", 0], ["Jr.", 800], ["Contractor", 2200]]},
                 "missions": {"a": {"f": "HH", "r": 30000, "rn": "Security"}}}
        apres = {"factions": {"HH": [["Applicant", 0], ["Jr.", 350], ["Contractor", 750]]},
                 "missions": {"a": {"f": "HH", "r": 25000, "rn": "Security"}}}
        rangs = {"HH": 800, "HH (2e échelle)": 30000, "Autre": 5}
        self.assertEqual(plans.convertir_rangs(rangs, avant, apres), {"HH": 350, "HH (2e échelle)": 25000, "Autre": 5})
        self.assertEqual(plans.convertir_rangs(rangs, avant, avant), rangs)


class CatalogueLivre(unittest.TestCase):
    """Au premier lancement d'une nouvelle version de l'app."""

    def ouvrir(self, enregistre, etat):
        with tempfile.TemporaryDirectory() as d:
            chemins = {"STATE_PATH": "state.json", "SCAN_CACHE_PATH": "cache.json", "CATALOG_PATH": "c.json", "BUNDLED_CATALOG_PATH": "b.json"}
            chemins = {k: str(Path(d, v)) for k, v in chemins.items()}
            livre = {"schema": plans.CATALOG_SCHEMA, "version": "5.0.0-LIVE.20", "blueprints": [], "missions": {},
                     "factions": {"Headhunters": [["Applicant", 0], ["Jr. Contractor", 350]]}}
            plans.write_json(chemins["BUNDLED_CATALOG_PATH"], livre)
            plans.write_json(chemins["STATE_PATH"], etat)
            if enregistre:
                plans.write_json(chemins["CATALOG_PATH"], enregistre)
            with mock.patch.multiple(plans, **chemins):
                plans.App(d)
                app = plans.App(d)  # le second lancement ne doit pas convertir une deuxieme fois
            return app.catalog["version"], app.state["ranks"]

    def test_remplace_un_catalogue_plus_ancien(self):
        ancien = {"schema": plans.CATALOG_SCHEMA, "version": "4.10.3-LIVE.10", "blueprints": [], "missions": {},
                  "factions": {"Headhunters": [["Neutral", 0], ["Jr. Contractor", 800]]}}
        self.assertEqual(self.ouvrir(ancien, {"ranks": {"Headhunters": 800}}), ("5.0.0-LIVE.20", {"Headhunters": 350}))

    def test_rangs_sans_catalogue_enregistre(self):
        self.assertEqual(self.ouvrir(None, {"ranks": {"Headhunters": 800}}), ("5.0.0-LIVE.20", {"Headhunters": 350}))

    def test_garde_un_catalogue_plus_recent(self):
        recent = {"schema": plans.CATALOG_SCHEMA, "version": "5.0.1-LIVE.30", "blueprints": [], "missions": {}, "factions": {}}
        self.assertEqual(self.ouvrir(recent, {"ranks": {"Headhunters": 350}}), ("5.0.1-LIVE.30", {"Headhunters": 350}))


class Choix(unittest.TestCase):
    def telecharger(self, jeu, version="4.10.3-LIVE.1"):
        app = mock.Mock(catalog={"version": version, "blueprints": []}, jeu=lambda: jeu)
        with mock.patch.object(plans, "version_en_ligne", return_value="4.10.3-LIVE.1"), \
                mock.patch.object(plans, "build_catalog", return_value={"version": "site"}) as site, \
                mock.patch.object(c, "lire_jeu", return_value=donnees()):
            return plans.App.telecharger(app, lambda *a: None), site.called

    def test_jeu_plus_recent_que_le_site(self):
        cat, site = self.telecharger(("sb", "p4k", "5.0.0-LIVE.2"))
        self.assertEqual((cat["version"], cat["site"], cat["schema"], site), ("5.0.0-LIVE.2", "4.10.3-LIVE.1", plans.CATALOG_SCHEMA, False))

    def test_jamais_de_retour_en_arriere(self):
        cat, site = self.telecharger(None, "5.0.0-LIVE.2")
        self.assertEqual((cat["version"], site), ("5.0.0-LIVE.2", False))

    def test_site_a_jour_ou_jeu_illisible(self):
        self.assertEqual(self.telecharger(("sb", "p4k", "4.10.3-LIVE.1")), ({"version": "site"}, True))
        self.assertEqual(self.telecharger(None), ({"version": "site"}, True))


if __name__ == "__main__":
    unittest.main()
