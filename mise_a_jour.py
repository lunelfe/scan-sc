"""Mise a jour de Scan SC depuis les Releases GitHub.

La derniere Release est consultee au demarrage puis toutes les 6 heures. Si elle est plus
recente, son installateur est telecharge en arriere-plan et verifie (taille et SHA-256
donnes par GitHub). Il s'installe ensuite, sans fenetre de questions, quand l'utilisateur
le demande (l'app redemarre) ou a la fermeture de l'app.
Seule l'app installee se met a jour ; une copie portable ou les sources montrent juste la page.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

import chemins
from version import DEPOT, VERSION

API = f"https://api.github.com/repos/{DEPOT}/releases/latest"
PAGE = f"https://github.com/{DEPOT}/releases/latest"
USER_AGENT = f"ScanSC/{VERSION}"
INTERVALLE_S = 6 * 3600
TAILLE_MAX = 300 * 1024 * 1024
DOSSIER = Path(tempfile.gettempdir()) / "ScanSC-maj"
CREATE_NO_WINDOW, DETACHED_PROCESS = 0x08000000, 0x00000008


def numero(version):
    """« v1.2.10 » -> (1, 2, 10). Leve ValueError si ce n'est pas une version."""
    m = re.fullmatch(r"\s*v?(\d+(?:\.\d+)*)\s*", str(version or ""))
    if not m:
        raise ValueError(f"Version illisible : {version!r}")
    parties = [int(p) for p in m.group(1).split(".")]
    return tuple(parties + [0] * (3 - len(parties)))


def plus_recente(distante, locale=VERSION):
    try:
        return numero(distante) > numero(locale)
    except ValueError:
        return False


def choisir_installateur(release):
    """L'installateur est le seul .exe de la Release dont le nom commence par « Installateur »."""
    for asset in release.get("assets") or []:
        nom = asset.get("name") or ""
        if nom.lower().endswith(".exe") and nom.lower().startswith("installateur"):
            return asset
    return None


def empreinte_attendue(asset):
    digest = str(asset.get("digest") or "")
    return digest[7:].lower() if digest.startswith("sha256:") else None


def verifier_fichier(chemin, asset):
    """Rend un message d'erreur, ou None si le fichier est bien celui publie."""
    chemin = Path(chemin)
    if not chemin.exists() or chemin.stat().st_size != asset.get("size"):
        return "taille différente de celle publiée"
    attendu = empreinte_attendue(asset)
    if attendu:
        h = hashlib.sha256()
        with chemin.open("rb") as f:
            for bloc in iter(lambda: f.read(1 << 20), b""):
                h.update(bloc)
        if h.hexdigest() != attendu:
            return "empreinte SHA-256 différente de celle publiée"
    return None


def est_installee(racine=chemins.RACINE, gele=chemins.GELE):
    """L'installateur Inno Setup laisse unins000.exe a cote de l'app installee."""
    return bool(gele) and (Path(racine) / "unins000.exe").exists()


def commande_installation(installateur, pids, relancer):
    """PowerShell attend la fin de l'app (et de son lanceur PyInstaller), puis lance l'installateur."""
    chemin = str(installateur).replace("'", "''")
    liste = ",".join(str(int(p)) for p in pids)
    arguments = "'/SILENT','/SUPPRESSMSGBOXES','/NORESTART'" + (",'/RELANCER'" if relancer else "")
    script = (
        f"foreach($i in @({liste})){{$p=Get-Process -Id $i -ErrorAction SilentlyContinue;"
        f"if($p -and -not $p.WaitForExit(90000)){{Stop-Process -Id $i -Force -ErrorAction SilentlyContinue}}}};"
        f"Start-Process -FilePath '{chemin}' -ArgumentList {arguments}"
    )
    return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-Command", script]


def lire_json(url, delai=20):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=delai) as res:
        return json.loads(res.read(2 * 1024 * 1024).decode("utf-8"))


class MiseAJour:
    def __init__(self, journal=lambda texte: None, installee=None):
        self.journal = journal
        self.installee = est_installee() if installee is None else installee
        self.verrou = threading.Lock()
        self.etat = {"version": VERSION, "etat": "inconnu", "installable": self.installee}
        self.asset = None
        self.fichier = None
        # Fournie par l'app : ferme la fenetre pour laisser la place a l'installateur.
        self.quitter = None
        self.lancee = False

    def resume(self):
        with self.verrou:
            return dict(self.etat)

    def _maj(self, **valeurs):
        with self.verrou:
            self.etat.update(valeurs)

    def demarrer(self):
        threading.Thread(target=self._boucle, daemon=True).start()

    def _boucle(self):
        time.sleep(5)  # laisse l'app finir de demarrer
        while True:
            self.verifier()
            time.sleep(INTERVALLE_S)

    def verifier(self):
        if self.resume()["etat"] in ("telechargement", "pret"):
            return
        try:
            release = lire_json(API)
        except Exception as erreur:
            self._maj(etat="erreur", erreur=f"GitHub injoignable : {erreur}")
            return
        distante = release.get("tag_name") or ""
        if not plus_recente(distante):
            self._maj(etat="a_jour", erreur=None)
            return
        asset = choisir_installateur(release)
        self._maj(etat="disponible", nouvelle=distante.lstrip("v"), page=release.get("html_url") or PAGE,
                  notes=(release.get("body") or "")[:4000], erreur=None)
        self.journal(f"Mise à jour disponible : Scan SC {distante.lstrip('v')}.")
        if self.installee and asset:
            self.telecharger(asset, distante.lstrip("v"))

    def telecharger(self, asset, version):
        if not 0 < (asset.get("size") or 0) <= TAILLE_MAX:
            self._maj(etat="erreur", erreur="installateur publié de taille anormale")
            return
        DOSSIER.mkdir(parents=True, exist_ok=True)
        fichier = DOSSIER / f"Installateur-Scan-SC-{re.sub(r'[^0-9.]', '', version)}.exe"
        if verifier_fichier(fichier, asset) is None:
            self._pret(asset, fichier)
            return
        partiel = fichier.with_suffix(".part")
        self._maj(etat="telechargement", pct=0)
        try:
            req = urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=60) as res, partiel.open("wb") as f:
                recu = 0
                while bloc := res.read(1 << 16):
                    recu += len(bloc)
                    if recu > asset["size"]:
                        raise ValueError("fichier plus gros que prévu")
                    f.write(bloc)
                    self._maj(pct=round(100 * recu / asset["size"]))
            probleme = verifier_fichier(partiel, asset)
            if probleme:
                raise ValueError(probleme)
            os.replace(partiel, fichier)
        except Exception as erreur:
            partiel.unlink(missing_ok=True)
            self._maj(etat="erreur", erreur=f"Téléchargement de la mise à jour : {erreur}")
            self.journal(f"Échec du téléchargement de la mise à jour : {erreur}")
            return
        self._pret(asset, fichier)

    def _pret(self, asset, fichier):
        self.asset, self.fichier = asset, fichier
        self._maj(etat="pret", pct=100)
        self.journal("Mise à jour téléchargée : elle s'installera à la fermeture de Scan SC.")

    def ouvrir_page(self):
        webbrowser.open(self.resume().get("page") or PAGE)

    def installer(self, relancer):
        """Lance l'installation apres la fin de l'app. Rend False si rien n'est pret."""
        with self.verrou:
            if self.lancee or self.etat["etat"] != "pret" or not self.fichier:
                return False
            self.lancee = True
        # Le fichier a pu changer depuis la verification : on le reverifie avant de l'executer.
        probleme = verifier_fichier(self.fichier, self.asset)
        if probleme:
            self._maj(etat="erreur", erreur=f"Installateur refusé : {probleme}")
            self.lancee = False
            return False
        pids = [os.getpid()]
        if getattr(sys, "frozen", False):
            pids.append(os.getppid())  # lanceur PyInstaller --onefile, qui tient Scan SC.exe ouvert
        subprocess.Popen(commande_installation(self.fichier, pids, relancer),
                         creationflags=CREATE_NO_WINDOW | DETACHED_PROCESS, close_fds=True)
        self.journal("Installation de la mise à jour…")
        return True

    def redemarrer(self):
        if self.installer(relancer=True) and self.quitter:
            self.quitter()
        return self.resume()
