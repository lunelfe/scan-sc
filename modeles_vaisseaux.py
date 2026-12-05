"""Modeles 3D des vaisseaux pour l'overlay de telemetrie, exportes du jeu avec StarBreaker.

StarBreaker (outil communautaire, a installer soi-meme) lit Data.p4k et ecrit un .glb.
L'export se fait une fois par vaisseau, en tache de fond et en priorite basse, puis le fichier
est garde dans data/vaisseaux_3d. Geometrie seule et detail reduit : le rendu est un hologramme.
"""
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

DELAI_S = 300
CLASSE_VALIDE = re.compile(r"[A-Za-z0-9_]{2,80}")
OPTIONS = ["--materials", "none", "--lod", "3", "--no-interior", "--no-lights", "--threads", "2"]


class ModelesVaisseaux:
    def __init__(self, dossier, starbreaker, dossier_jeu):
        """starbreaker et dossier_jeu : fonctions qui rendent le chemin actuel (ou None)."""
        self.dossier = Path(dossier)
        self.starbreaker = starbreaker
        self.dossier_jeu = dossier_jeu
        self.verrou = threading.Lock()
        self.en_cours = None
        self.echecs = {}  # classe -> message, pour ne pas relancer en boucle pendant la session

    def fichier(self, classe):
        return self.dossier / f"{classe}.glb"

    def p4k(self):
        dossier = self.dossier_jeu()
        chemin = Path(dossier) / "Data.p4k" if dossier else None
        return chemin if chemin and chemin.exists() else None

    def etat(self, classe, exporter=True):
        """{"url": ...} si le modele est pret, sinon ce qui se passe. Lance l'export si besoin."""
        if not classe or not CLASSE_VALIDE.fullmatch(classe):
            return {"etat": "inconnu"}
        f = self.fichier(classe)
        if f.exists():
            return {"etat": "pret", "url": f"/api/telemetrie/modele/{classe}?v={f.stat().st_mtime_ns}"}
        with self.verrou:
            if self.en_cours == classe:
                return {"etat": "export", "message": "Export du modèle 3D…"}
            if classe in self.echecs:
                return {"etat": "echec", "message": self.echecs[classe]}
            exe = self.starbreaker()
            if not exe or not Path(exe).exists():
                return {"etat": "indispo", "message": "StarBreaker introuvable : modèle 3D indisponible"}
            p4k = self.p4k()
            if not p4k:
                return {"etat": "indispo", "message": "Data.p4k introuvable"}
            if not exporter or self.en_cours:
                return {"etat": "attente", "message": "En attente d'export"}
            self.en_cours = classe
        threading.Thread(target=self._exporter, args=(classe, Path(exe), p4k), daemon=True).start()
        return {"etat": "export", "message": "Export du modèle 3D…"}

    def _exporter(self, classe, exe, p4k):
        self.dossier.mkdir(parents=True, exist_ok=True)
        provisoire = self.dossier / f"{classe}.tmp.glb"
        drapeaux = 0
        if sys.platform == "win32":
            drapeaux = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
        try:
            r = subprocess.run([str(exe), "entity", "export", classe, str(provisoire), "--p4k", str(p4k), *OPTIONS],
                               capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=DELAI_S, creationflags=drapeaux)
            if r.returncode != 0 or not provisoire.exists() or provisoire.stat().st_size < 64:
                derniere = [l for l in (r.stderr or r.stdout or "").splitlines() if l.strip()]
                raise RuntimeError(derniere[-1][:160] if derniere else f"code {r.returncode}")
            # StarBreaker prend la correspondance la plus courte : on verifie qu'il a pris ce vaisseau.
            trouve = re.search(r"using shortest match: EntityClassDefinition\.(\S+)", r.stdout + r.stderr)
            if trouve and trouve.group(1).lower() != classe.lower():
                raise RuntimeError(f"le jeu ne connaît pas {classe} (trouvé : {trouve.group(1)})")
            provisoire.replace(self.fichier(classe))
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            message = "délai dépassé" if isinstance(exc, subprocess.TimeoutExpired) else str(exc)
            with self.verrou:
                self.echecs[classe] = f"Modèle 3D indisponible : {message}"
            provisoire.unlink(missing_ok=True)
        finally:
            with self.verrou:
                self.en_cours = None

    def lire(self, classe):
        if not CLASSE_VALIDE.fullmatch(classe or ""):
            return None
        f = self.fichier(classe)
        return (f.read_bytes(), "model/gltf-binary") if f.exists() else None

    def reessayer(self):
        with self.verrou:
            self.echecs.clear()


def chercher_starbreaker(reglage, racine):
    """Chemin donne dans les reglages, sinon outils/starbreaker.exe a cote de l'app."""
    for chemin in (reglage, Path(racine) / "outils" / "starbreaker.exe"):
        # Seul un fichier nomme starbreaker.exe est lance.
        if chemin and Path(chemin).name.lower() == "starbreaker.exe" and Path(chemin).is_file():
            return str(chemin)
    return None
