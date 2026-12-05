"""Emplacements des fichiers, que l'application tourne depuis les sources ou depuis le .exe."""
import sys
from pathlib import Path

GELE = getattr(sys, "frozen", False)
# Dossier du .exe ou des sources : fichiers que l'utilisateur peut modifier.
RACINE = Path(sys.executable if GELE else __file__).resolve().parent
# Fichiers embarques dans le .exe ; ce sont les memes que RACINE depuis les sources.
RESSOURCES = Path(getattr(sys, "_MEIPASS", RACINE))


def fichier_donnees(nom):
    """Une copie a cote du .exe l'emporte, pour corriger les signatures apres un patch."""
    voisin = RACINE / nom
    return voisin if voisin.exists() else RESSOURCES / nom
