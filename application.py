#!/usr/bin/env python3
"""Scan SC : annonce vocale du HUD de Star Citizen et suivi des plans de fabrication.

Tout passe par un serveur qui n'ecoute que sur 127.0.0.1, affiche dans une seule fenetre.
"""
import argparse
import collections
import copy
import ctypes
import io
import json
import os
import sys
import threading
import time
import webbrowser
from pathlib import Path

from PIL import Image

import catalogue_jeu
import chemins
import corps_perso
import mise_a_jour
import modeles_vaisseaux
import moteur
import phrases as module_phrases
import plans
import prix as module_prix
import telemetrie_jeu
import traduction
import voix as module_voix

FICHIER_REGLAGES = Path(plans.DATA_DIR) / "reglages.json"

DEFAUTS = {
    "voix": "edge:fr-FR-DeniseNeural",
    "effet": "aucun",
    "vitesse": 110,
    "hauteur": 0,
    "volume": 100,
    "muet": False,
    "phrase_test": "Bexalite, 5 rochers. Cible Gladius, à 0,28 kilomètre.",
    "minerais": True,
    "ferraille": True,
    "mode": "vaisseau",
    "max_rochers": 10,
    "cible": True,
    "champs": {"nom": True, "faction": True, "distance": True, "ir": True, "em": True, "cs": True},
    # Phrases modifiees dans l'onglet « Phrases » (les autres gardent leur texte par defaut).
    "phrases": {},
    "ecran_scan": True,
    "contacts": False,
    "pseudo": "lunelfe",
    "declencheur": {"type": "clavier", "vk": 9, "nom": "Tab"},
    "delais_s": [0.6, 1.6, 3.0],
    "continu": False,
    "intervalle_s": 3,
    "repetition_s": 15,
    "max_annonces": 3,
    "echelle": 2,
    "jeu_seulement": True,
    "titre_fenetre": "Star Citizen",
    "debug": False,
    # Overlay des prix
    "overlay": False,
    "overlay_verrou": False,
    "overlay_opacite": 55,
    "overlay_visibilite": 80,
    "overlay_taille": 15,
    "overlay_brut": True,
    "overlay_raffine": True,
    "overlay_lieu": True,
    "overlay_objets": True,
    "overlay_x": 40,
    "overlay_y": 220,
    "overlay_l": 360,
    "overlay_h": 300,
    "prix_intervalle_s": 2,
    "prix_garder_s": 20,
    "prix_echelle": 1,
    "prix_captures": False,
    # Telemetrie officielle du jeu (flux gRPC local, lecture seule)
    "telemetrie": True,
    "telemetrie_annonces": True,
    # Overlay de telemetrie (deuxieme fenetre, memes reglages que celui des prix)
    "tel_overlay": False,
    "tel_overlay_verrou": False,
    "tel_overlay_opacite": 55,
    "tel_overlay_visibilite": 85,
    "tel_overlay_taille": 15,
    "tel_overlay_perso": True,
    "tel_overlay_vaisseau": True,
    "tel_overlay_armes": True,
    # Modele 3D du vaisseau a la place de son image, exporte du jeu par StarBreaker
    "tel_vaisseau_3d": True,
    "starbreaker": "",  # chemin de starbreaker.exe ; vide : outils\starbreaker.exe a cote de l'app
    "tel_overlay_x": 40,
    "tel_overlay_y": 120,
    "tel_overlay_l": 1000,
    "tel_overlay_h": 620,
    # 2 : tableau de bord ; la taille de l'ancien petit overlay n'est pas reprise.
    "tel_overlay_version": 2,
}
# Prefixe des reglages -> (titre de la fenetre, adresse de la page)
OVERLAYS = {"overlay": ("Scan SC - Prix", "overlay"), "tel_overlay": ("Scan SC - Télémétrie", "overlay-telemetrie")}
BORNES = {
    "vitesse": (50, 200), "hauteur": (-50, 50), "volume": (0, 100), "max_rochers": (1, 20),
    "intervalle_s": (1, 60), "repetition_s": (0, 600), "max_annonces": (1, 10), "echelle": (1, 3),
    "overlay_opacite": (0, 100), "overlay_visibilite": (20, 100), "overlay_taille": (10, 32), "overlay_x": (-20000, 20000), "overlay_y": (-20000, 20000),
    "overlay_l": (180, 1600), "overlay_h": (80, 1600), "prix_intervalle_s": (1, 30), "prix_garder_s": (3, 300),
    "prix_echelle": (1, 3),
    "tel_overlay_opacite": (0, 100), "tel_overlay_visibilite": (20, 100), "tel_overlay_taille": (10, 32),
    "tel_overlay_x": (-20000, 20000), "tel_overlay_y": (-20000, 20000), "tel_overlay_l": (180, 1600), "tel_overlay_h": (80, 1600),
}
CHOIX = {"mode": ("vaisseau", "roc", "fps", "tous"), "effet": tuple(module_voix.EFFETS)}
NON_MODIFIABLES = ("champs", "phrases", "declencheur", "delais_s", "tel_overlay_version")
MAX_IMAGE = 64 * 1024 * 1024


def charger_reglages(chemin=FICHIER_REGLAGES):
    reglages = copy.deepcopy(DEFAUTS)
    if chemin.exists():
        try:
            lus = json.loads(chemin.read_text(encoding="utf-8"))
        except ValueError:
            return reglages
        champs = {**reglages["champs"], **lus.get("champs", {})}
        if lus.get("tel_overlay_version", 1) < DEFAUTS["tel_overlay_version"]:
            for cle in ("tel_overlay_x", "tel_overlay_y", "tel_overlay_l", "tel_overlay_h", "tel_overlay_version"):
                lus.pop(cle, None)
        phrases = {k: v for k, v in (lus.get("phrases") or {}).items()
                   if k in module_phrases.MODELES and isinstance(v, str)}
        reglages.update(lus)
        reglages["champs"] = champs
        reglages["phrases"] = phrases
    return reglages


def sauver_reglages(reglages, chemin=FICHIER_REGLAGES):
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(json.dumps(reglages, ensure_ascii=False, indent=2), encoding="utf-8")


def valider_reglage(cle, valeur):
    """Rend la valeur dans le bon type, ou leve ValueError si ce reglage est refuse."""
    if cle.startswith("phrases."):
        return module_phrases.valider(cle[8:], valeur)
    if cle.startswith("champs."):
        if cle[7:] not in DEFAUTS["champs"]:
            raise ValueError("Réglage inconnu")
        return bool(valeur)
    if cle not in DEFAUTS or cle in NON_MODIFIABLES:
        raise ValueError("Réglage inconnu")
    attendu = DEFAUTS[cle]
    if isinstance(attendu, bool):
        return bool(valeur)
    if isinstance(attendu, int):
        nombre = int(float(valeur))
        debut, fin = BORNES[cle]
        if not debut <= nombre <= fin:
            raise ValueError("Valeur hors limites")
        return nombre
    texte = str(valeur)
    if cle in CHOIX and texte not in CHOIX[cle]:
        raise ValueError("Choix inconnu")
    return texte


class ServiceScan:
    """Voix, lecture du HUD et surveillance du jeu."""

    def __init__(self, muet=False, chemin_reglages=FICHIER_REGLAGES):
        self.chemin = chemin_reglages
        self.r = charger_reglages(chemin_reglages)
        self.verrou = threading.RLock()
        self.lignes = collections.deque(maxlen=300)
        self.numero = 0
        self.voix = None
        self.analyseur = None
        self.surveillance = None
        self.liste_voix = []
        self.detection = False
        self.pret = False
        self.prix = module_prix.Prix()
        self.prix.mettre_a_jour()
        self.lecture_prix = None
        # Fonction fournie par la fenetre de l'app pour ouvrir, fermer ou regler l'overlay.
        self.fenetre_overlay = None
        self.fenetre_tel = None  # idem pour l'overlay de telemetrie
        # Les overlays s'ouvrent a la demande, pas au demarrage.
        self.r["overlay"] = self.r["tel_overlay"] = False
        # Dossier LIVE du jeu : remplace par celui des plans une fois l'app creee (voir main).
        self.dossier_jeu = plans.find_live_dir
        self.telemetrie = telemetrie_jeu.Telemetrie(
            lambda: self.dossier_jeu(), self.lire_reglages, self.annoncer_telemetrie, self.journal,
            Path(plans.DATA_DIR) / "telemetrie_schema.pb")
        self.telemetrie.start()
        self.fiches = telemetrie_jeu.FichesVaisseaux(Path(plans.DATA_DIR) / "vaisseaux_tel", plans.USER_AGENT)
        # Image ou modele 3D du personnage pour la carte « Corps » de l'overlay.
        self.corps = corps_perso.CorpsPerso(plans.DATA_DIR)
        self.modeles = modeles_vaisseaux.ModelesVaisseaux(
            Path(plans.DATA_DIR) / "vaisseaux_3d",
            lambda: modeles_vaisseaux.chercher_starbreaker(self.lire_reglages().get("starbreaker"), chemins.RACINE),
            lambda: self.dossier_jeu())
        threading.Thread(target=self.demarrer_services, args=(muet,), daemon=True).start()

    def demarrer_services(self, muet):
        try:
            self.voix = module_voix.Voix(muet)
            self.voix.signaler = self.journal
            self.analyseur = moteur.Analyseur(moteur.Aide())
            self.lecture_prix = moteur.LecturePrix(self.analyseur, self.prix, self.lire_reglages, self.journal)
            self.lecture_prix.start()
            self.liste_voix = self.voix.lister()
            ids = [v["id"] for v in self.liste_voix]
            if self.r["voix"] not in ids and ids:
                self.changer("voix", ids[0])
            self.pret = True
            self.journal("Prêt.")
        except Exception as erreur:
            self.journal(f"Erreur au démarrage : {erreur}")

    def annoncer_telemetrie(self, phrase):
        self.journal(phrase)
        if self.voix:
            r = self.lire_reglages()
            self.en_tache(lambda: self.voix.dire(phrase, r))

    def journal(self, texte):
        with self.verrou:
            self.numero += 1
            self.lignes.append(f"{time.strftime('%H:%M:%S')}  {texte}")

    def lire_reglages(self):
        with self.verrou:
            return copy.deepcopy(self.r)

    def changer(self, cle, valeur):
        propre = valider_reglage(cle, valeur)
        with self.verrou:
            if cle.startswith("champs."):
                self.r["champs"][cle[7:]] = propre
            elif cle.startswith("phrases."):
                if propre is None:
                    self.r["phrases"].pop(cle[8:], None)
                else:
                    self.r["phrases"][cle[8:]] = propre
            else:
                self.r[cle] = propre
            sauver_reglages(self.r, self.chemin)
        prefixe = "tel_overlay" if cle.startswith("tel_overlay") else "overlay" if cle.startswith("overlay") else None
        fenetre = self.gestion_fenetre(prefixe) if prefixe else None
        if fenetre:
            fenetre("regler", self.lire_reglages())

    def gestion_fenetre(self, prefixe):
        return self.fenetre_tel if prefixe == "tel_overlay" else self.fenetre_overlay

    def noter(self, valeurs):
        """Position et taille de l'overlay : gardees sans reecrire le fichier a chaque pixel."""
        with self.verrou:
            for cle, valeur in valeurs.items():
                try:
                    self.r[cle] = valider_reglage(cle, valeur)
                except (ValueError, TypeError):
                    pass

    def basculer_overlay(self, ouvert, prefixe="overlay"):
        with self.verrou:
            self.r[prefixe] = bool(ouvert)
            sauver_reglages(self.r, self.chemin)
        if ouvert and prefixe == "overlay":
            self.prix.mettre_a_jour()
        fenetre = self.gestion_fenetre(prefixe)
        if fenetre:
            fenetre("ouvrir" if ouvert else "fermer", self.lire_reglages())

    def etat_telemetrie(self):
        etat = self.telemetrie.etat()
        v = etat.get("vaisseau")
        if v:
            # Nom commercial, constructeur et image, recherches une fois par vaisseau.
            fiche = self.fiches.fiche(v["classe"]) or {}
            v["fiche"] = {"nom": fiche.get("nom"), "fabricant": fiche.get("fabricant"),
                          "image": f"/api/telemetrie/image/{v['classe']}" if fiche.get("image") else None,
                          "cherche": not fiche}
            v["modele"] = (self.modeles.etat(v["classe"]) if self.lire_reglages().get("tel_vaisseau_3d")
                           else {"etat": "coupe"})
        return {**etat, "fenetre": bool(self.fenetre_tel), "corps": self.corps.resume(),
                "reglages": {k: v for k, v in self.lire_reglages().items() if k.startswith(("telemetrie", "tel_overlay"))}}

    def etat_prix(self):
        r = self.lire_reglages()
        lecture_prix = self.lecture_prix
        return {
            "pret": self.pret,
            "fenetre": bool(self.fenetre_overlay),
            "objets": lecture_prix.etat(r["prix_garder_s"]) if lecture_prix else [],
            "lu": lecture_prix.derniere if lecture_prix else 0,
            "prix": self.prix.resume(),
            "reglages": {k: v for k, v in r.items() if k.startswith(("overlay", "prix_"))},
        }

    def etat(self):
        with self.verrou:
            return {
                "pret": self.pret,
                "actif": bool(self.surveillance),
                "detection": self.detection,
                "numero": self.numero,
                "journal": list(self.lignes),
                "reglages": copy.deepcopy(self.r),
            }

    def en_tache(self, fonction):
        def enveloppe():
            try:
                fonction()
            except Exception as erreur:
                self.journal(f"Erreur : {erreur}")
        threading.Thread(target=enveloppe, daemon=True).start()

    def basculer(self):
        with self.verrou:
            if not self.pret:
                return
            if self.surveillance:
                self.surveillance.arret.set()
                self.surveillance = None
                self.journal("Surveillance arrêtée.")
            else:
                self.surveillance = moteur.Surveillance(self.analyseur, self.voix, self.lire_reglages, self.journal)
                self.surveillance.start()
                self.journal("Surveillance démarrée.")

    def ecouter(self):
        if self.voix:
            r = {**self.lire_reglages(), "muet": False}
            self.en_tache(lambda: self.voix.dire(r["phrase_test"], r))

    def tester_phrase(self, cle, texte=None):
        """Dit la phrase avec des valeurs d'exemple, telle qu'elle est en cours de saisie."""
        phrase = module_phrases.exemple(self.lire_reglages()["phrases"], cle,
                                        None if texte is None else str(texte)[:module_phrases.LONGUEUR_MAX])
        if not phrase:
            self.journal("Cette annonce est coupée (phrase vide).")
        elif self.voix:
            r = {**self.lire_reglages(), "muet": False}
            self.en_tache(lambda: self.voix.dire(phrase, r))

    def arreter_voix(self):
        if self.voix:
            self.voix.stop()

    def prereglage_jarvis(self):
        if module_voix.PREREGLAGE_JARVIS["voix"] not in [v["id"] for v in self.liste_voix]:
            self.journal("Le style Jarvis demande les voix en ligne : installe edge-tts.")
            return
        for cle, valeur in module_voix.PREREGLAGE_JARVIS.items():
            self.changer(cle, valeur)
        self.ecouter()

    def detecter(self):
        with self.verrou:
            if self.detection:
                return
            self.detection = True

        def tache():
            try:
                time.sleep(0.3)
                declencheur = moteur.detecter_appui(10, lambda: False)
                if declencheur:
                    with self.verrou:
                        self.r["declencheur"] = declencheur
                        sauver_reglages(self.r, self.chemin)
                    self.journal(f"Déclencheur : {declencheur['nom']}")
                else:
                    self.journal("Aucun appui détecté, déclencheur inchangé.")
            finally:
                self.detection = False

        self.en_tache(tache)

    def analyser_image(self, donnees, nom="image"):
        if not self.pret:
            raise ValueError("L'application démarre encore.")
        with Image.open(io.BytesIO(donnees)) as image:
            rgb = image.convert("RGB")
        r = self.lire_reglages()
        annonces = self.analyseur.analyser(rgb, r)
        message = ". ".join(p for _, p in annonces)
        self.journal(f"{nom} : {message or 'rien de reconnu.'}")
        if message:
            self.en_tache(lambda: self.voix.dire(message, r))
        return message

    def fermer(self):
        self.telemetrie.fermer()
        if self.surveillance:
            self.surveillance.arret.set()
        if self.lecture_prix:
            self.lecture_prix.arret.set()
        sauver_reglages(self.r, self.chemin)
        if self.voix:
            self.voix.fermer()


class Routes:
    """Adresses de la partie Scan, ajoutees au serveur des plans."""

    def __init__(self, service, app_plans=None, maj=None):
        self.s = service
        self.maj = maj
        self.app = app_plans
        self.trad = traduction.Traduction(app_plans) if app_plans else None

    def progres(self):
        """Progression des plans, plus l'etat de la traduction. Installe les nouveaux plans."""
        progres = self.app.refresh()
        threading.Thread(target=self.trad.verifier, args=(progres,), daemon=True).start()
        return {**progres, "trad": self.trad.resume()}

    def get(self, chemin):
        if self.trad and chemin == "/api/progress":
            return self.progres()
        if self.trad and chemin == "/api/trad/etat":
            return self.trad.resume()
        if self.maj and chemin == "/api/maj":
            return self.maj.resume()
        if chemin == "/api/scan/etat":
            return self.s.etat()
        if chemin == "/api/taches":
            # Etat leger des trois mises a jour, interroge chaque seconde pour les barres d'avancement.
            return {"catalogue": self.app.task if self.app else None,
                    "trad": self.trad.resume() if self.trad else None,
                    "prix": self.s.prix.resume()}
        if chemin == "/api/prix/etat":
            return self.s.etat_prix()
        if chemin == "/api/telemetrie/etat":
            return self.s.etat_telemetrie()
        if chemin.split("?")[0] == "/api/telemetrie/corps":
            return self.s.corps.lire() or {"error": "pas de fichier"}
        if chemin.startswith("/api/telemetrie/modele/"):
            return self.s.modeles.lire(chemin.split("?")[0].rsplit("/", 1)[1]) or {"error": "pas de modèle"}
        if chemin.startswith("/api/telemetrie/image/"):
            return self.s.fiches.image(chemin.rsplit("/", 1)[1]) or {"error": "pas d'image"}
        if chemin == "/api/scan/phrases":
            return {"phrases": module_phrases.catalogue()}
        if chemin == "/api/scan/voix":
            return {"voix": self.s.liste_voix, "effets": module_voix.EFFETS, "enligne": bool(module_voix.edge_tts)}
        return None

    def post(self, chemin, corps):
        actions = {
            "/api/scan/basculer": self.s.basculer,
            "/api/scan/ecouter": self.s.ecouter,
            "/api/scan/stop-voix": self.s.arreter_voix,
            "/api/scan/jarvis": self.s.prereglage_jarvis,
            "/api/scan/detecter": self.s.detecter,
        }
        if self.maj and chemin == "/api/maj/installer":
            return self.maj.redemarrer()
        if self.maj and chemin == "/api/maj/page":
            self.maj.ouvrir_page()
            return self.maj.resume()
        if self.trad and chemin == "/api/trad/source":
            traduction.choisir_source(corps.get("source"))
            return self.trad.resume()
        if self.trad and chemin in ("/api/trad/maj", "/api/trad/marquer"):
            self.trad.lancer(telecharger_packs=chemin == "/api/trad/maj")
            return {**self.app.refresh(), "trad": self.trad.resume()}
        if chemin == "/api/prix/overlay":
            self.s.basculer_overlay(corps.get("ouvert"))
            return self.s.etat_prix()
        if chemin == "/api/telemetrie/overlay":
            self.s.basculer_overlay(corps.get("ouvert"), "tel_overlay")
            return self.s.etat_telemetrie()
        if chemin == "/api/telemetrie/modeles/reessayer":
            self.s.modeles.reessayer()
            return self.s.etat_telemetrie()
        if chemin == "/api/telemetrie/corps/retirer":
            self.s.corps.retirer()
            return self.s.etat_telemetrie()
        if chemin == "/api/prix/maj":
            self.s.prix.mettre_a_jour(forcer=True)
            return self.s.etat_prix()
        if chemin == "/api/scan/phrase-test":
            cle = str(corps.get("cle"))
            if cle not in module_phrases.MODELES:
                raise ValueError("Phrase inconnue")
            self.s.tester_phrase(cle, corps.get("texte"))
        elif chemin == "/api/scan/reglage":
            self.s.changer(str(corps.get("cle")), corps.get("valeur"))
        elif chemin in actions:
            actions[chemin]()
        else:
            return None
        return self.s.etat()

    def brut(self, chemin, donnees, nom):
        if chemin == "/api/telemetrie/corps":
            return {"corps": self.s.corps.definir(donnees, nom)}
        if chemin != "/api/scan/image":
            return None
        return {"message": self.s.analyser_image(donnees, nom)}


def deja_ouverte():
    """Deux instances ecraseraient mutuellement leurs donnees enregistrees."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    # Le handle reste ouvert jusqu'a la fin du processus, c'est lui qui bloque.
    kernel32.CreateMutexW(None, False, "Local\\ScanSC")
    return ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS


WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80000, 0x20, 0x80, 0x08000000
GWL_EXSTYLE = -20
LWA_ALPHA = 2
TITRE_OVERLAY = OVERLAYS["overlay"][0]


def style_overlay(fenetre, r, prefixe="overlay"):
    """Hors de la barre des taches, sans prendre le focus du jeu, transparente ; verrouillee, les clics la traversent.

    La transparence de pywebview ne rend transparent que le fond de la page : c'est la fenetre
    entiere qu'on rend translucide, avec la transparence de Windows (fenetre en couche).
    """
    user32 = ctypes.windll.user32
    try:
        hwnd = int(fenetre.native.Handle.ToInt64())
    except Exception:
        hwnd = user32.FindWindowW(None, OVERLAYS[prefixe][0])
    if not hwnd:
        return
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.GetWindowLongPtrW.argtypes = (ctypes.c_void_p, ctypes.c_int)
    user32.SetWindowLongPtrW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t)
    style = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    style |= WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_LAYERED
    if r[f"{prefixe}_verrou"]:
        style |= WS_EX_TRANSPARENT
    else:
        style &= ~WS_EX_TRANSPARENT
    user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style)
    # Une fenetre en couche sans attributs n'est pas affichee : l'alpha est toujours pose.
    # Pas de cle de couleur : WebView2 dessine hors de la surface de la fenetre, Windows la voyait
    # toute noire et laissait passer tous les clics (plus moyen de deplacer l'overlay).
    alpha = round(255 * r[f"{prefixe}_visibilite"] / 100)
    user32.SetLayeredWindowAttributes(ctypes.c_void_p(hwnd), 0, alpha, LWA_ALPHA)


def gestion_overlay(service, url, prefixe="overlay"):
    """Cree, regle et ferme une fenetre d'overlay (prix ou telemetrie), a la demande de l'interface."""
    import webview
    etat = {"fenetre": None}
    titre, page = OVERLAYS[prefixe]

    def k(suffixe):
        return f"{prefixe}_{suffixe}"

    def ouvrir(r):
        if etat["fenetre"]:
            return
        fenetre = webview.create_window(
            titre, url + page, width=r[k("l")], height=r[k("h")], x=r[k("x")], y=r[k("y")],
            frameless=True, easy_drag=True, on_top=True, focus=False, transparent=False, resizable=True,
            min_size=(180, 80), background_color="#000000", shadow=False)
        etat["fenetre"] = fenetre
        fenetre.events.shown += lambda: style_overlay(fenetre, service.lire_reglages(), prefixe)
        fenetre.events.moved += lambda x, y: service.noter({k("x"): x, k("y"): y})
        fenetre.events.resized += lambda l, h: service.noter({k("l"): l, k("h"): h})

        def ferme():
            etat["fenetre"] = None
            with service.verrou:
                service.r[prefixe] = False
                sauver_reglages(service.r, service.chemin)
        fenetre.events.closed += ferme

    def action(nom, r):
        fenetre = etat["fenetre"]
        if nom == "ouvrir":
            ouvrir(r)
        elif nom == "fermer" and fenetre:
            fenetre.destroy()
        elif nom == "regler" and fenetre:
            style_overlay(fenetre, r, prefixe)
            if (fenetre.width, fenetre.height) != (r[k("l")], r[k("h")]):
                fenetre.resize(r[k("l")], r[k("h")])
    return action


def ouvrir_fenetre(app_plans, serveur, url, service=None, maj=None):
    import webview

    class Pont:
        def pick_game_folder(self):
            choisi = fenetre.create_file_dialog(webview.FileDialog.FOLDER)
            if choisi:
                app_plans.set_live_dir(choisi[0])
            return bool(choisi)

    fenetre = webview.create_window("Scan SC", url, js_api=Pont(), width=1180, height=860, min_size=(560, 520), background_color="#07070f")
    if maj:
        maj.quitter = fenetre.destroy  # « Redemarrer et mettre a jour » ferme l'app
    if service:
        service.fenetre_overlay = gestion_overlay(service, url, "overlay")
        service.fenetre_tel = gestion_overlay(service, url, "tel_overlay")

        def fermer_overlays():
            # Fermer l'app ferme aussi les overlays.
            r = service.lire_reglages()
            service.fenetre_overlay("fermer", r)
            service.fenetre_tel("fermer", r)
        fenetre.events.closed += fermer_overlays
    webview.start(private_mode=True)
    serveur.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", help="dossier LIVE du jeu, s'il n'est pas détecté")
    parser.add_argument("--port", type=int, default=7890)
    parser.add_argument("--browser", action="store_true", help="ouvre le navigateur au lieu de la fenêtre de l'app")
    parser.add_argument("--no-browser", action="store_true", help="démarre seulement le serveur local")
    parser.add_argument("--muet", action="store_true", help="n'émet aucun son")
    args = parser.parse_args()

    bureau = not (args.browser or args.no_browser)
    if bureau:
        try:
            import webview  # noqa: F401
        except ImportError:
            bureau = False
            args.browser = True
    if deja_ouverte():
        ctypes.windll.user32.MessageBoxW(None, "Scan SC est déjà ouvert.", "Scan SC", 0x40)
        return
    ctypes.windll.shcore.SetProcessDpiAwareness(2)

    service = ServiceScan(args.muet)
    app_plans = plans.App(args.dir, bureau)
    service.dossier_jeu = lambda: app_plans.live_dir
    app_plans.jeu = lambda: catalogue_jeu.jeu_lisible(
        modeles_vaisseaux.chercher_starbreaker(service.lire_reglages().get("starbreaker"), chemins.RACINE), app_plans.live_dir)
    maj = mise_a_jour.MiseAJour(service.journal)
    maj.demarrer()
    serveur = plans.creer_serveur(app_plans, Routes(service, app_plans, maj), args.port)
    url = f"http://127.0.0.1:{serveur.server_address[1]}/"
    if not app_plans.catalog:
        app_plans.update_catalog()
    try:
        if bureau:
            threading.Thread(target=serveur.serve_forever, daemon=True).start()
            ouvrir_fenetre(app_plans, serveur, url, service, maj)
        else:
            print(f"Scan SC : {url}  (Ctrl+C pour arrêter)", flush=True)
            if args.browser:
                webbrowser.open(url)
            serveur.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        service.fermer()
        # Une mise a jour deja telechargee s'installe a la fermeture (sans relancer l'app).
        maj.installer(relancer=False)


if __name__ == "__main__":
    if sys.stdout:
        sys.stdout.reconfigure(encoding="utf-8")
    main()
