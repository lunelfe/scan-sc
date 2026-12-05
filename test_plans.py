import os
import tempfile
import unittest

import plans as s

CATALOG = {"blueprints": [
    {"k": "A", "n": "RPEL", "c": "shld_seco_s02_rpel_scitem"},
    {"k": "B", "n": "Omnisky XVIII Cannon", "c": "amrs_lasercannon_s6"},
    {"k": "C", "n": "Cinch Scraper Module", "c": "salvage_modifier_scraper_small"},
    {"k": "D", "n": "P8 Magazine (15 cap)", "c": "mag_15"},
    {"k": "E", "n": "P8 Magazine (30 cap)", "c": "mag_30"},
]}
LANGS = {"french_(france)": {
    "item_name_shld_seco_s02_rpel": "[CIV-S2-D] RPEL",
    "item_nameamrs_lasercannon_s6": "[EN-S6] Canon Omnisky XVIII",
}}


class ParseTests(unittest.TestCase):
    def test_reads_french_and_english_lines(self):
        pattern = s.notification_regex(s.KNOWN_PREFIXES)
        lines = [
            '<2026-06-06T17:22:17.815Z> [Notice] <SHUDEvent_OnNotification> Added notification "Plan de fabrication reçu: Pistolet Coda "Big Boss": " [19] to queue.\n',
            '<2026-06-07T17:22:17.815Z> [Notice] <SHUDEvent_OnNotification> Added notification "Plan de fabrication reçu: Pistolet Coda "Big Boss": " [19] to queue.\n',
            '<2026-06-08T17:22:17.815Z> [Notice] <SHUDEvent_OnNotification> Added notification "Received Blueprint: Coda Pistol: " [19] to queue.\n',
            '<2026-06-08T17:22:18.815Z> [Notice] <SHUDEvent_OnNotification> Added notification "Nouvel objectif : Rejoindre: " [37] to queue.\n',
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "Game.log")
            with open(path, "w", encoding="utf-8") as f:
                f.writelines(lines)
            found = s.parse_log(path, pattern)
        self.assertEqual(found, {
            'Pistolet Coda "Big Boss"': "2026-06-06T17:22:17.815Z",
            "Coda Pistol": "2026-06-08T17:22:17.815Z",
        })

    def test_deleted_logs_stay_in_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = {"signature": "|".join(sorted(s.KNOWN_PREFIXES)), "files": {
                "old.log": {"size": 1, "mtime": 1, "found": {"Ezra": "2026-01-01"}}}}
            cache, _ = s.scan(folder, s.KNOWN_PREFIXES, cache)
            self.assertEqual(s.merge_found(cache), {"Ezra": "2026-01-01"})


class ScmdbTests(unittest.TestCase):
    def test_keeps_only_completed_entries(self):
        parsed = s.parse_scmdb({
            "exportedAt": "2026-11-03T18:24:14.856Z",
            "missions": [{"hash": "a", "name": "Kill Order", "completed": True},
                         {"hash": "b", "name": "Kill Order", "completed": True},
                         {"hash": "c", "name": "Pas faite", "completed": False}],
            "blueprints": [{"tag": "A", "completed": True}, {"tag": "B", "completed": False},
                           {"tag": 12, "completed": True}, "invalide"],
        })
        self.assertEqual(parsed["blueprints"], ["A"])
        self.assertEqual(parsed["missions"], ["Kill Order"])
        self.assertEqual(parsed["exported_at"], "2026-11-03T18:24:14.856Z")

    def test_rejects_other_files(self):
        for data in ([1, 2], {"autre": []}, "texte", None):
            with self.assertRaises(ValueError):
                s.parse_scmdb(data)


class CategoryTests(unittest.TestCase):
    def test_families_are_read_from_the_class_name(self):
        self.assertEqual(s.categorize("WeaponPersonal", "lbco_sniper_energy_01"), ("Armes", "Fusils de précision"))
        self.assertEqual(s.categorize("WeaponPersonal", "apar_hmg_ballistic_01"), ("Armes", "Mitrailleuses"))
        self.assertEqual(s.categorize("WeaponGun", "hrst_laserrepeater_s5"), ("Armes de vaisseau", "Répéteurs"))
        self.assertEqual(s.categorize("Shield", "shld_seco_s02_rpel_scitem"), ("Boucliers", ""))
        self.assertEqual(s.categorize("Char_Clothing_Legs", "x"), ("Armures", "Vêtements"))

    def test_unknown_type_stays_visible(self):
        self.assertEqual(s.categorize("Nouveau", "x"), ("Autres", "Divers"))

    def test_every_category_has_a_display_slot(self):
        slots = {(g, sub) for g, subs in s.CATEGORY_ORDER for sub in subs or [""]}
        results = list(s.CATEGORY_BY_TYPE.values()) + [label for label in slots]
        self.assertTrue(set(results) <= slots)


class DataDirTests(unittest.TestCase):
    def test_installed_app_uses_local_appdata(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(s.choose_data_dir(root, True, "APPDATA"), os.path.join("APPDATA", "Scan SC", "data"))

    def test_portable_copy_keeps_its_folder(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "data"))
            self.assertEqual(s.choose_data_dir(root, True, "APPDATA"), os.path.join(root, "data"))

    def test_sources_stay_beside_the_script(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(s.choose_data_dir(root, False, "APPDATA"), os.path.join(root, "data"))


class RestoreTests(unittest.TestCase):
    def test_reread_rechecks_unchecked_plans_but_keeps_hand_checked_ones(self):
        line = '<2026-06-06T17:22:17.815Z> [Notice] Added notification "Plan de fabrication reçu: RPEL (Civi D): " [19] to queue.\n'
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, "Game.log"), "w", encoding="utf-8") as f:
                f.write(line)
            saved = s.STATE_PATH, s.SCAN_CACHE_PATH, s.CATALOG_PATH, s.BUNDLED_CATALOG_PATH
            s.STATE_PATH = os.path.join(folder, "state.json")
            s.SCAN_CACHE_PATH = os.path.join(folder, "cache.json")
            s.CATALOG_PATH = s.BUNDLED_CATALOG_PATH = os.path.join(folder, "none.json")
            try:
                app = s.App(folder)
                app.catalog = CATALOG
                app.reindex()
                app.state["scmdb"] = {"blueprints": ["B"], "missions": []}
                app.state["manual"] = {"A": False, "B": False, "E": False, "D": True}
                self.assertEqual(app.restore_unchecked(), 2)  # A (journal) et B (SCMDB) ; pas E
                self.assertEqual(app.state["manual"], {"D": True})
                self.assertEqual(s.read_json(s.STATE_PATH, {})["manual"], {"D": True})
            finally:
                s.STATE_PATH, s.SCAN_CACHE_PATH, s.CATALOG_PATH, s.BUNDLED_CATALOG_PATH = saved


class GameFolderTests(unittest.TestCase):
    def test_choosing_a_folder_reads_its_logs_and_is_saved(self):
        line = '<2026-06-06T17:22:17.815Z> [Notice] Added notification "Plan de fabrication reçu: RPEL (Civi D): " [19] to queue.\n'
        with tempfile.TemporaryDirectory() as folder:
            live = os.path.join(folder, "LIVE")
            os.makedirs(live)
            with open(os.path.join(live, "Game.log"), "w", encoding="utf-8") as f:
                f.write(line)
            saved = s.STATE_PATH, s.SCAN_CACHE_PATH, s.CATALOG_PATH, s.BUNDLED_CATALOG_PATH
            s.STATE_PATH = os.path.join(folder, "state.json")
            s.SCAN_CACHE_PATH = os.path.join(folder, "cache.json")
            s.CATALOG_PATH = s.BUNDLED_CATALOG_PATH = os.path.join(folder, "none.json")
            try:
                app = s.App(os.path.join(folder, "absent"))
                app.catalog = CATALOG
                self.assertFalse(app.refresh()["live_dir_found"])
                app.set_live_dir(live)
                progress = app.refresh()
                self.assertTrue(progress["live_dir_found"])
                self.assertIn("A", progress["owned"])
                self.assertEqual(s.read_json(s.STATE_PATH, {})["live_dir"], live)
            finally:
                s.STATE_PATH, s.SCAN_CACHE_PATH, s.CATALOG_PATH, s.BUNDLED_CATALOG_PATH = saved


class CraftTests(unittest.TestCase):
    def test_recipe_keeps_units(self):
        bp = {"ingredients": [
            {"name": "Agricium", "quantity_scu": 0.36, "quantity": None},
            {"name": "Hadanite", "quantity_scu": None, "quantity": 7},
        ]}
        self.assertEqual(s.recipe_row(bp), [["Agricium", 0.36, "scu"], ["Hadanite", 7, ""]])
        self.assertEqual(s.recipe_row({}), [])

    def test_lists_are_saved_and_validated(self):
        with tempfile.TemporaryDirectory() as folder:
            saved = s.STATE_PATH, s.SCAN_CACHE_PATH, s.CATALOG_PATH, s.BUNDLED_CATALOG_PATH
            s.STATE_PATH = os.path.join(folder, "state.json")
            s.SCAN_CACHE_PATH = os.path.join(folder, "cache.json")
            s.CATALOG_PATH = s.BUNDLED_CATALOG_PATH = os.path.join(folder, "none.json")
            try:
                app = s.App(folder)
                app.set_fabrication("ressources", ["Iron", "Gold"], True)
                app.set_fabrication("ressources", ["Gold"], False)
                app.set_fabrication("objets", ["A"], True)
                self.assertEqual(s.read_json(s.STATE_PATH, {})["fabrication"], {"ressources": ["Iron"], "objets": ["A"]})
                self.assertEqual(app.refresh()["fabrication"]["ressources"], ["Iron"])
                for bad in (("autre", ["x"]), ("ressources", "Iron"), ("ressources", [3]), ("objets", [""])):
                    with self.assertRaises(ValueError):
                        app.set_fabrication(bad[0], bad[1], True)
            finally:
                s.STATE_PATH, s.SCAN_CACHE_PATH, s.CATALOG_PATH, s.BUNDLED_CATALOG_PATH = saved

    def test_bundled_catalog_has_recipes(self):
        catalog = s.read_json(os.path.join(os.path.dirname(os.path.abspath(__file__)), "catalog.json"), {})
        self.assertEqual(catalog["schema"], s.CATALOG_SCHEMA)
        self.assertTrue(all(isinstance(b.get("i"), list) for b in catalog["blueprints"]))
        self.assertGreater(sum(1 for b in catalog["blueprints"] if b["i"]), 1500)


class ResolveTests(unittest.TestCase):
    def setUp(self):
        self.index, self.words = s.build_index(CATALOG, LANGS)

    def test_old_grade_format(self):
        self.assertEqual(s.resolve("RPEL (Civi D)", self.index, self.words), (["A"], False))

    def test_new_bracket_format(self):
        self.assertEqual(s.resolve("[CIV-S2-D] RPEL", self.index, self.words), (["A"], False))

    def test_french_name(self):
        self.assertEqual(s.resolve("Canon Omnisky XVIII", self.index, self.words), (["B"], False))

    def test_unique_word_is_flagged_as_approximate(self):
        self.assertEqual(s.resolve("Module de recyclage Cinch", self.index, self.words), (["C"], True))

    def test_capacity_is_not_treated_as_grade(self):
        self.assertEqual(s.resolve("P8 Magazine (30 cap)", self.index, self.words), (["E"], False))

    def test_unknown_name(self):
        self.assertEqual(s.resolve("Objet inconnu", self.index, self.words), ([], False))


if __name__ == "__main__":
    unittest.main()
