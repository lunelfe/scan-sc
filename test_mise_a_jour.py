import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import mise_a_jour as m


class Versions(unittest.TestCase):
    def test_numero(self):
        self.assertEqual(m.numero("v1.2.10"), (1, 2, 10))
        self.assertEqual(m.numero("2"), (2, 0, 0))
        with self.assertRaises(ValueError):
            m.numero("nightly")

    def test_plus_recente(self):
        self.assertTrue(m.plus_recente("v1.10.0", "1.9.3"))
        self.assertFalse(m.plus_recente("v1.2.0", "1.2.0"))
        self.assertFalse(m.plus_recente("v1.1.9", "1.2.0"))
        self.assertFalse(m.plus_recente("pas-une-version", "1.2.0"))


class Fichiers(unittest.TestCase):
    def test_choisir_installateur(self):
        release = {"assets": [{"name": "notes.txt"}, {"name": "Installateur-Scan-SC.exe", "size": 3}]}
        self.assertEqual(m.choisir_installateur(release)["size"], 3)
        self.assertIsNone(m.choisir_installateur({"assets": [{"name": "Autre.exe"}]}))

    def test_verifier_fichier(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "i.exe"
            f.write_bytes(b"abc")
            bon = {"size": 3, "digest": "sha256:" + hashlib.sha256(b"abc").hexdigest()}
            self.assertIsNone(m.verifier_fichier(f, bon))
            self.assertIsNone(m.verifier_fichier(f, {"size": 3}))  # pas d'empreinte publiee
            self.assertIn("taille", m.verifier_fichier(f, {"size": 4}))
            self.assertIn("SHA-256", m.verifier_fichier(f, {"size": 3, "digest": "sha256:" + "0" * 64}))
            self.assertIn("taille", m.verifier_fichier(Path(d) / "absent.exe", bon))

    def test_est_installee(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(m.est_installee(d, True))
            (Path(d) / "unins000.exe").write_bytes(b"")
            self.assertTrue(m.est_installee(d, True))
            self.assertFalse(m.est_installee(d, False))  # depuis les sources

    def test_commande(self):
        cmd = m.commande_installation(r"C:\T\l'installateur.exe", [12, 34], relancer=True)
        script = cmd[-1]
        self.assertIn("@(12,34)", script)
        self.assertIn("'C:\\T\\l''installateur.exe'", script)
        self.assertIn("'/RELANCER'", script)
        self.assertNotIn("/RELANCER", m.commande_installation("x.exe", [1], relancer=False)[-1])


class Verification(unittest.TestCase):
    def release(self, tag):
        return {"tag_name": tag, "html_url": "https://exemple/page", "body": "notes",
                "assets": [{"name": "Installateur-Scan-SC.exe", "size": 3, "browser_download_url": "https://exemple/i"}]}

    def test_a_jour(self):
        maj = m.MiseAJour(installee=True)
        with mock.patch.object(m, "lire_json", return_value=self.release("v" + m.VERSION)):
            maj.verifier()
        self.assertEqual(maj.resume()["etat"], "a_jour")

    def test_portable_ne_telecharge_pas(self):
        maj = m.MiseAJour(installee=False)
        with mock.patch.object(m, "lire_json", return_value=self.release("v99.0.0")), \
                mock.patch.object(maj, "telecharger") as telecharger:
            maj.verifier()
        self.assertEqual(maj.resume()["etat"], "disponible")
        self.assertEqual(maj.resume()["nouvelle"], "99.0.0")
        telecharger.assert_not_called()

    def test_installee_telecharge(self):
        maj = m.MiseAJour(installee=True)
        with mock.patch.object(m, "lire_json", return_value=self.release("v99.0.0")), \
                mock.patch.object(maj, "telecharger") as telecharger:
            maj.verifier()
        telecharger.assert_called_once()

    def test_hors_ligne(self):
        maj = m.MiseAJour(installee=True)
        with mock.patch.object(m, "lire_json", side_effect=OSError("pas de réseau")):
            maj.verifier()
        self.assertEqual(maj.resume()["etat"], "erreur")

    def test_installer_sans_fichier_pret(self):
        maj = m.MiseAJour(installee=True)
        with mock.patch.object(m.subprocess, "Popen") as popen:
            self.assertFalse(maj.installer(relancer=False))
        popen.assert_not_called()

    def test_installer_une_seule_fois(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "i.exe"
            f.write_bytes(b"abc")
            maj = m.MiseAJour(installee=True)
            maj._pret({"size": 3}, f)
            with mock.patch.object(m.subprocess, "Popen") as popen:
                self.assertTrue(maj.installer(relancer=True))
                self.assertFalse(maj.installer(relancer=False))
            popen.assert_called_once()

    def test_installer_refuse_fichier_modifie(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "i.exe"
            f.write_bytes(b"abc")
            maj = m.MiseAJour(installee=True)
            maj._pret({"size": 3, "digest": "sha256:" + hashlib.sha256(b"abc").hexdigest()}, f)
            f.write_bytes(b"xyz")
            with mock.patch.object(m.subprocess, "Popen") as popen:
                self.assertFalse(maj.installer(relancer=False))
            popen.assert_not_called()
            self.assertEqual(maj.resume()["etat"], "erreur")


if __name__ == "__main__":
    unittest.main()
