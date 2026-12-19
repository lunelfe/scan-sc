import tempfile
import unittest
from unittest import mock

import traduction


class AlerteCatalogue(unittest.TestCase):
    """Le message « mets le catalogue à jour » ne sort que si le site a vraiment une autre version."""

    def alerte(self, catalogue, source, branche="sc-alpha-5.0.0"):
        jeu = {"change": "1", "version": "", "branche": branche}
        with tempfile.TemporaryDirectory() as dossier, \
                mock.patch.object(traduction, "DOSSIER", dossier), \
                mock.patch.object(traduction, "build_jeu", return_value=jeu), \
                mock.patch.object(traduction, "lire_build_base", return_value=jeu):
            return traduction.alerte_version(catalogue, source)

    def test_site_en_retard_sur_le_jeu(self):
        self.assertIsNone(self.alerte("4.10.3-LIVE.1", "4.10.3-LIVE.1"))

    def test_site_a_jour(self):
        self.assertIn("4.10", self.alerte("4.10.3-LIVE.1", "5.0.0-LIVE.2"))

    def test_site_injoignable(self):
        self.assertIsNone(self.alerte("4.10.3-LIVE.1", ""))

    def test_catalogue_a_jour(self):
        self.assertIsNone(self.alerte("5.0.0-LIVE.2", "5.0.0-LIVE.2"))


if __name__ == "__main__":
    unittest.main()
