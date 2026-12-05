"""Capture l'ecran, surveille le declencheur et produit les annonces.

Lit uniquement l'ecran et l'etat des touches et boutons. Ne touche ni a la memoire
du jeu, ni a ses fichiers, et n'envoie aucune entree au jeu.
"""
import ctypes
import json
import math
import subprocess
import tempfile
import threading
import time
from ctypes import wintypes
from pathlib import Path

from PIL import Image, ImageChops, ImageGrab, ImageOps

import chemins
import lecture
import phrases
import plans

CREATE_NO_WINDOW = 0x08000000
JOY_RETURNBUTTONS = 0x80


SENS_ANGLE = 1


def redresser(lignes, angle, largeur, hauteur):
    """L'OCR de Windows redresse le texte incline : ramene ses rectangles dans l'image d'origine."""
    if not angle:
        return lignes
    a = math.radians(angle) * SENS_ANGLE
    cx, cy = largeur / 2, hauteur / 2
    for ligne in lignes:
        for r in (ligne, *ligne.get("mots", [])):
            dx, dy = r["x"] - cx, r["y"] - cy
            r["x"] = cx + dx * math.cos(a) - dy * math.sin(a)
            r["y"] = cy + dx * math.sin(a) + dy * math.cos(a)
    return lignes


class Aide:
    """Processus PowerShell qui fournit l'OCR et la voix de Windows."""

    def __init__(self):
        commande = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(chemins.RESSOURCES / "aide_windows.ps1")]
        self.verrou = threading.Lock()
        self.proc = subprocess.Popen(
            commande, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            encoding="utf-8", bufsize=1, creationflags=CREATE_NO_WINDOW,
        )
        pret = self.proc.stdout.readline().strip()
        if pret != "PRET":
            raise RuntimeError(f"Aide Windows indisponible : {pret!r}")

    def appel(self, **commande):
        with self.verrou:
            self.proc.stdin.write(json.dumps(commande) + "\n")
            self.proc.stdin.flush()
            reponse = json.loads(self.proc.stdout.readline())
        if "erreur" in reponse:
            raise RuntimeError(reponse["erreur"])
        return reponse

    def ocr(self, chemin):
        reponse = self.appel(cmd="ocr", chemin=str(chemin))
        return redresser(reponse["lignes"], reponse.get("angle"), reponse["largeur"], reponse["hauteur"])

    def fermer(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def ocr_image(image, aide):
    with tempfile.TemporaryDirectory() as dossier:
        chemin = Path(dossier) / "zone.png"
        image.save(chemin, compress_level=1)
        return aide.ocr(chemin)


def lire_ecran(image, aide, echelle):
    """OCR de tout l'ecran ; les rectangles sont rendus en pixels d'ecran."""
    gris = image.convert("L")
    if echelle != 1:
        gris = gris.resize((gris.width * echelle, gris.height * echelle), Image.LANCZOS)
    lignes = ocr_image(gris, aide)
    return [replacer(ligne, 0, 0, echelle) for ligne in lignes]


def replacer(ligne, x0, y0, echelle):
    """Ramene les rectangles d'une ligne et de ses mots en pixels d'ecran."""
    for r in (ligne, *ligne.get("mots", [])):
        r["x"] = r["x"] / echelle + x0
        r["y"] = r["y"] / echelle + y0
        r["l"] /= echelle
        r["h"] /= echelle
    return ligne


def lire_panneau(image, faction, aide):
    """Relit de pres le panneau de cible a plusieurs tailles : l'OCR varie d'une taille a l'autre."""
    s = image.height / 2160
    zone = (
        max(0, int(faction["x"] - 200 * s)), max(0, int(faction["y"] - 70 * s)),
        min(image.width, int(faction["x"] + 560 * s)), min(image.height, int(faction["y"] + 160 * s)),
    )
    vert = ImageOps.autocontrast(image.convert("RGB").crop(zone).split()[1])
    lectures = []
    for taille in (2, 3, 4):
        lignes = ocr_image(vert.resize((vert.width * taille, vert.height * taille), Image.LANCZOS), aide)
        lectures.append([replacer(ligne, zone[0], zone[1], taille) for ligne in lignes])
    return lectures


class Analyseur:
    def __init__(self, aide):
        self.aide = aide
        self.signatures = lecture.charger_json("signatures.json")
        self.modeles = lecture.Modeles(lecture.charger_json("vaisseaux.json"))

    def analyser(self, image, r):
        """Rend [(cle, phrase)] pour une capture, selon les reglages."""
        annonces = []
        lignes = lire_ecran(image, self.aide, r["echelle"])
        textes = [l["texte"] for l in lignes]
        if r["minerais"]:
            table = lecture.table_signatures(self.signatures, r["mode"], r["ferraille"])
            minerais = lecture.analyser_minerais(textes, table, r["max_rochers"], r.get("phrases"))
            annonces += [(("minerai", valeur), texte) for valeur, texte in minerais.items()]
        faction = lecture.trouver_faction(lignes)
        if r["cible"] and faction:
            s = image.height / 2160
            lectures = [*lire_panneau(image, faction, self.aide), lignes]
            cible = lecture.fusionner_cibles(lecture.lire_cible(l, self.modeles, s) for l in lectures)
            phrase = lecture.phrase_cible(cible, r["champs"], r.get("phrases"))
            if phrase:
                annonces.append((("cible",) + cible.cle(), phrase))
        if r["ecran_scan"]:
            scan = lecture.lire_ecran_scan(lignes)
            phrase = lecture.phrase_ecran_scan(scan, r.get("phrases")) if scan else ""
            if phrase:
                annonces.append((("scan", scan["titre"].split(" ")[0]), phrase))
        if r["contacts"]:
            for modele in self.modeles.contacts(textes, r["pseudo"]):
                phrase = phrases.dire(r.get("phrases"), "contact", modele=modele)
                if phrase:
                    annonces.append((("contact", modele), phrase))
        return annonces


class Filtre:
    """Evite de repeter une annonce avant le delai choisi."""

    def __init__(self):
        self.vus = {}

    def nouveaux(self, annonces, repetition_s, maintenant=None):
        maintenant = time.monotonic() if maintenant is None else maintenant
        phrases = []
        for cle, phrase in annonces:
            if maintenant - self.vus.get(cle, -1e9) > repetition_s:
                self.vus[cle] = maintenant
                phrases.append(phrase)
        return phrases


# --- Declencheur ---

class JOYINFOEX(ctypes.Structure):
    _fields_ = [(nom, wintypes.DWORD) for nom in (
        "dwSize", "dwFlags", "dwXpos", "dwYpos", "dwZpos", "dwRpos", "dwUpos", "dwVpos",
        "dwButtons", "dwButtonNumber", "dwPOV", "dwReserved1", "dwReserved2",
    )]


def boutons_joystick(identifiant):
    info = JOYINFOEX(dwSize=ctypes.sizeof(JOYINFOEX), dwFlags=JOY_RETURNBUTTONS)
    if ctypes.windll.winmm.joyGetPosEx(identifiant, ctypes.byref(info)) != 0:
        return 0
    return info.dwButtons


def declencheur_enfonce(d):
    if d["type"] == "joystick":
        return bool(boutons_joystick(d["id"]) & (1 << d["bouton"]))
    return bool(ctypes.windll.user32.GetAsyncKeyState(d["vk"]) & 0x8000)


def detecter_appui(duree_s, annule):
    """Attend le prochain appui clavier ou joystick et rend le declencheur correspondant."""
    user32 = ctypes.windll.user32
    for vk in range(8, 255):
        user32.GetAsyncKeyState(vk)
    depart_joy = {i: boutons_joystick(i) for i in range(16)}
    fin = time.monotonic() + duree_s
    while time.monotonic() < fin and not annule():
        for vk in range(8, 255):
            if user32.GetAsyncKeyState(vk) & 0x8000:
                return {"type": "clavier", "vk": vk, "nom": nom_touche(vk)}
        for i, avant in depart_joy.items():
            nouveaux = boutons_joystick(i) & ~avant
            if nouveaux:
                bouton = (nouveaux & -nouveaux).bit_length() - 1
                return {"type": "joystick", "id": i, "bouton": bouton, "nom": f"Joystick {i + 1}, bouton {bouton + 1}"}
        time.sleep(0.02)
    return None


def nom_touche(vk):
    code = ctypes.windll.user32.MapVirtualKeyW(vk, 0)
    tampon = ctypes.create_unicode_buffer(64)
    if code and ctypes.windll.user32.GetKeyNameTextW(code << 16, tampon, 64):
        return tampon.value
    return f"Touche {vk}"


def fenetre_active():
    user32 = ctypes.windll.user32
    tampon = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(user32.GetForegroundWindow(), tampon, 256)
    return tampon.value


class Surveillance(threading.Thread):
    """Lit l'ecran au declencheur, ou en continu, tant que l'application le demande."""

    def __init__(self, analyseur, voix, lire_reglages, journal):
        super().__init__(daemon=True)
        self.analyseur = analyseur
        self.voix = voix
        self.lire_reglages = lire_reglages
        self.journal = journal
        self.arret = threading.Event()
        self.filtre = Filtre()

    def lecture_ecran(self, r):
        image = ImageGrab.grab()
        annonces = self.analyseur.analyser(image, r)
        phrases = self.filtre.nouveaux(annonces, r["repetition_s"])
        if r["debug"]:
            self.enregistrer(image, annonces)
        if phrases:
            message = ". ".join(phrases[: r["max_annonces"]])
            self.journal(message)
            self.voix.dire(message, r)

    def enregistrer(self, image, annonces):
        # Avec les donnees : le dossier d'installation n'est pas fait pour ecrire.
        dossier = Path(plans.DATA_DIR) / "debug"
        dossier.mkdir(parents=True, exist_ok=True)
        nom = time.strftime("%Y%m%d-%H%M%S")
        image.save(dossier / f"{nom}.png", compress_level=1)
        (dossier / f"{nom}.txt").write_text("\n".join(p for _, p in annonces), encoding="utf-8")

    def jeu_actif(self, r):
        return not r["jeu_seulement"] or r["titre_fenetre"].lower() in fenetre_active().lower()

    def sequence(self, r):
        debut = time.monotonic()
        for delai in r["delais_s"]:
            if self.arret.wait(max(0, debut + delai - time.monotonic())):
                return
            self.lecture_ecran(r)

    def run(self):
        appuye = False
        prochaine = 0
        while not self.arret.is_set():
            r = self.lire_reglages()
            try:
                etat = declencheur_enfonce(r["declencheur"])
                if etat and not appuye:
                    if self.jeu_actif(r):
                        self.journal(f"Déclenché : {r['declencheur']['nom']}")
                        self.sequence(r)
                    else:
                        self.journal(f"Ignoré, fenêtre active : {fenetre_active() or 'aucune'}")
                appuye = etat
                if r["continu"] and time.monotonic() >= prochaine and self.jeu_actif(r):
                    self.lecture_ecran(r)
                    prochaine = time.monotonic() + r["intervalle_s"]
            except Exception as erreur:
                self.journal(f"Erreur : {erreur}")
                self.arret.wait(2)
            self.arret.wait(0.02)


def rangees(lignes):
    """Recolle les morceaux d'une meme rangee : l'OCR separe souvent un nom et son pourcentage."""
    rangs = []
    for ligne in sorted(lignes, key=lambda l: l["y"]):
        milieu = ligne["y"] + ligne["h"] / 2
        for rang in rangs:
            if abs(rang["milieu"] - milieu) <= max(rang["h"], ligne["h"]) * 0.6:
                rang["morceaux"].append(ligne)
                break
        else:
            rangs.append({"milieu": milieu, "h": ligne["h"], "morceaux": [ligne]})
    return ["  ".join(m["texte"] for m in sorted(rang["morceaux"], key=lambda m: m["x"]))
            for rang in rangs if len(rang["morceaux"]) > 1]


def lire_centre(image, aide):
    """Relit le centre de l'ecran, ou le jeu ecrit en cyan ce que vise le rayon tracteur.

    Ce petit texte cyan passe mal sur un sol clair : on ne garde que ce qui est plus vert-bleu que rouge.
    """
    l, h = image.size
    zone = image.convert("RGB").crop((int(l * .3), int(h * .3), int(l * .7), int(h * .7)))
    r, v, b = zone.split()
    cyan = ImageChops.subtract(ImageChops.darker(v, b), r, scale=0.5, offset=20)
    cyan = cyan.resize((cyan.width * 2, cyan.height * 2), Image.LANCZOS)
    return [ligne["texte"] for ligne in ocr_image(cyan, aide)]


class LecturePrix(threading.Thread):
    """Tant que l'overlay des prix est ouvert : lit l'ecran et garde les minerais et objets reconnus."""

    def __init__(self, analyseur, prix, lire_reglages, journal):
        super().__init__(daemon=True)
        self.analyseur = analyseur
        self.prix = prix
        self.lire_reglages = lire_reglages
        self.journal = journal
        self.arret = threading.Event()
        self.vus = {}  # (type, nom) -> (instant, fiche)
        self.derniere = 0
        self.numero = 0
        self.textes_lus = []
        self.derniere_capture = 0

    def lire(self, image, r):
        lignes = lire_ecran(image, self.analyseur.aide, r["prix_echelle"])
        textes = [l["texte"] for l in lignes]
        centre = lire_centre(image, self.analyseur.aide)
        self.textes_lus = centre + rangees(lignes) + textes
        trouves = self.prix.reconnaitre(self.textes_lus)
        if any(f["type"] == "minerai" for f in trouves):
            return trouves  # panneau de composition : ses chiffres ne sont pas des signatures
        # Signature d'un ping : on ajoute le nom du minerai trouve, pour afficher son prix.
        table = lecture.table_signatures(self.analyseur.signatures, r["mode"], False)
        noms = [nom for valeur in lecture.extraire_nombres(textes)
                for nom, _ in lecture.identifier(valeur, table, r["max_rochers"])]
        return trouves + self.prix.reconnaitre(noms)

    def enregistrer(self, image, fiches):
        """Capture de diagnostic : l'image, le texte lu par l'OCR et ce qui a ete reconnu."""
        dossier = Path(plans.DATA_DIR) / "debug"
        dossier.mkdir(parents=True, exist_ok=True)
        nom = "prix-" + time.strftime("%Y%m%d-%H%M%S")
        image.save(dossier / f"{nom}.png", compress_level=1)
        reconnu = [f"{f['type']} : {f['nom']}" for f in fiches] or ["rien"]
        texte = ["RECONNU", *reconnu, "", "TEXTE LU", *self.textes_lus]
        (dossier / f"{nom}.txt").write_text("\n".join(texte), encoding="utf-8")

    def etat(self, garder_s):
        maintenant = time.monotonic()
        fiches = [(t, f) for t, f in self.vus.values() if maintenant - t <= garder_s]
        return [f for _, f in sorted(fiches, key=lambda x: -x[0])]

    def run(self):
        while not self.arret.is_set():
            r = self.lire_reglages()
            if r["overlay"] and (not r["jeu_seulement"] or r["titre_fenetre"].lower() in fenetre_active().lower()):
                try:
                    maintenant = time.monotonic()
                    self.numero += 1
                    image = ImageGrab.grab()
                    fiches = self.lire(image, r)
                    if r["prix_captures"] and maintenant - self.derniere_capture >= 5:
                        self.derniere_capture = maintenant
                        self.enregistrer(image, fiches)
                    for fiche in fiches:
                        # Le numero de lecture regroupe les minerais d'un meme rocher pour le total.
                        self.vus[(fiche["type"], fiche["nom"])] = (maintenant, {**fiche, "lecture": self.numero})
                    self.derniere = time.time()
                except Exception as erreur:
                    self.journal(f"Erreur de lecture des prix : {erreur}")
                    self.arret.wait(5)
            self.arret.wait(r["prix_intervalle_s"] if r["overlay"] else 1)
