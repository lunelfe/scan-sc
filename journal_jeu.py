"""Contexte tiré du Game.log : juridiction, zone d'armistice, contrat suivi, CrimeStat, blessures.

Sur LIVE 4.10, le flux de télémétrie ne donne ni la position ni les contrats : le jeu les
écrit pourtant dans son Game.log, sous forme de notifications du HUD. Ce module suit ce
fichier (lecture seule, comme un éditeur de texte) et reconnaît ces notifications en
français (plusieurs formulations selon les patchs et la traduction) et en anglais.

Le PTU 5.0 envoie ces données par la télémétrie : elles passent alors avant celles du log.
"""
import re
import threading
import time
import unicodedata
from pathlib import Path

LECTURE_S = 0.7
AMORCE_OCTETS = 32 * 1024 * 1024  # log relu au démarrage pour retrouver l'état (une session tient dedans)
CRIME_REGROUPE_S = 5  # « Crime commis » puis « CrimeStat augmenté » : une seule annonce

RE_NOTIF = re.compile(r'Added notification "(.*)$')
RE_FIN_NOTIF = re.compile(r'^(.*?)"\s*\[\d+\]\s*to queue(.*)$')
RE_MISSION = re.compile(r"MissionId: \[([0-9a-f-]{36})\]")
RE_OBJECTIF = re.compile(r"ObjectiveId: \[([^\]]*)\]")
RE_FIN_MISSION = re.compile(r"<EndMission>.*?MissionId\[([0-9a-f-]{36})\].*?CompletionType\[([^\]]+)\]")
RE_MODE = re.compile(r'gamerules="(SC_Default|SC_Frontend)"|GameMode\[(SC_Default|SC_Frontend)\]')
RE_HORODATAGE = re.compile(r"^<[0-9T:.\-]+Z>\s?")
MISSION_VIDE = "00000000-0000-0000-0000-000000000000"


def simple(texte):
    """Minuscules sans accents : « EntrÉ », « Entrée » et « ENTREE » se comparent pareil."""
    t = unicodedata.normalize("NFKD", texte or "")
    return "".join(c for c in t if not unicodedata.combining(c)).lower()


def nettoyer(texte):
    """Retire les balises <EM4>…</EM4>, le « : » final et les espaces en trop."""
    t = re.sub(r"</?EM\d>", "", texte or "")
    t = re.sub(r"\s+", " ", t).strip()
    return re.sub(r"\s*:\s*$", "", t).strip()


def apres(texte, mots):
    """Ce qui suit l'étiquette (« Contrat accepté : X » -> « X »)."""
    m = re.match(r"^[^:]*?" + mots + r"[^:]*:\s*(.*)$", texte, re.I)
    return nettoyer(m[m.lastindex]) if m else ""


# (motif sur le texte simplifié, genre de notification)
GENRES = [
    (r"zone d'armistice|armistice zone", "armistice"),
    (r"^juridiction\s*:|^entree? dans la juridiction|^entered .* jurisdiction", "juridiction"),
    (r"^(contrat accepte|contrat partage|nouvelle mission|contract accepted|contract shared)", "contrat"),
    (r"^(contrat termine|mission terminee|contract complete)", "contrat_fini"),
    (r"^(echec de la mission|contrat echoue|contract failed|mission failed)", "contrat_echoue"),
    (r"^(contrat retire|mission annulee|contract withdrawn|contract abandoned)", "contrat_retire"),
    (r"^(nouvel objectif|new objective)", "objectif"),
    (r"^(objectif (termine|clos|retire|abandonne|echoue)|echec de l'objectif|objective (complete|withdrawn|failed))",
     "objectif_fini"),
    (r"crimestat|^crime commis|^crime committed", "crime"),
    (r"^blessure .*detectee|injury detected", "blessure"),
    (r"^(lit medical|lit medicalise|medical bed)\s*:.*(restaure|retabli|restored)", "lit_medical"),
]

# Blessures : « Blessure mineure détectée - Bras gauche - Traitement de niveau 3 requis ».
# Le niveau de soin (T1 à T3) va du plus grave (1) au plus léger (3).
ZONES = [  # (motif sur le texte simplifié, clé, nom affiché)
    (r"\b(tete|head)\b", "tete", "Tête"),
    (r"\b(torse|torso|chest)\b", "torse", "Torse"),
    (r"bras gauche|left arm", "bras_g", "Bras gauche"),
    (r"bras droit|right arm", "bras_d", "Bras droit"),
    (r"jambe gauche|left leg", "jambe_g", "Jambe gauche"),
    (r"jambe droite|right leg", "jambe_d", "Jambe droite"),
]
GRAVITES = [(r"\b(grave|severe|major)\b", "grave"), (r"\b(moderee|moderate)\b", "modérée"),
            (r"\b(mineure|legere|minor)\b", "mineure")]


def lire_blessure(texte):
    """{"zone", "nom", "gravite", "niveau"} ou None si la notification n'est pas lisible."""
    s = simple(texte)
    zone = next(((cle, nom) for motif, cle, nom in ZONES if re.search(motif, s)), None)
    niveau = re.search(r"(?:niveau|niv\.?|tier)\s*(\d)", s)
    if not zone or not niveau:
        return None
    gravite = next((g for motif, g in GRAVITES if re.search(motif, s)), None)
    return {"zone": zone[0], "nom": zone[1], "gravite": gravite, "niveau": int(niveau[1])}


def genre(texte):
    s = simple(texte)
    for motif, g in GENRES:
        if re.search(motif, s):
            return g
    return None


def armistice_entree(texte):
    """True en entrant, False en sortant, None si on ne sait pas."""
    s = simple(texte)
    if re.search(r"\b(entr|entering)", s):
        return True
    if re.search(r"\b(quitt|depart|sortie|leaving|exit)", s):
        return False
    return None


def nom_juridiction(texte):
    t = nettoyer(texte)
    s = simple(t)
    m = re.match(r"^entered (.*) jurisdiction", s)
    if m:
        return t[len("Entered "):len("Entered ") + len(m[1])]
    m = re.match(r"^[^:]*juridiction(?: de| :|:)\s*(.*)$", t, re.I)
    return nettoyer(m[1]) if m else None


class Contexte:
    """État reconstruit à partir des lignes du log."""

    def __init__(self):
        self.en_jeu = None
        self.juridiction = None
        self.armistice = None
        self.missions = {}       # id -> {"titre", "objectifs": {id: texte}, "t"}
        self.evenements = []     # "crime", ("blessure", {...})…, vidés par l'appelant
        self.dernier_crime = -1e9
        self.blessures = {}      # zone -> dernière blessure signalée (voir lire_blessure)

    def liste_blessures(self):
        """Blessures en cours, de la plus grave (T1) à la plus légère."""
        return sorted(self.blessures.values(), key=lambda b: (b["niveau"], b["zone"])) or None

    def contrat(self):
        """Le contrat le plus récemment accepté ou mis à jour, au format de telemetrie_jeu."""
        if not self.missions:
            return None
        m = max(self.missions.values(), key=lambda x: x["t"])
        objectifs = list(m["objectifs"].values())
        return {"titre": m["titre"] or "Contrat", "donneur": None,
                "objectif": objectifs[-1] if objectifs else None,
                "faits": None, "total": None, "fin_ms": None, "source": "journal"}

    def _mission(self, mid, titre=None):
        if not mid or mid == MISSION_VIDE:
            return None
        m = self.missions.setdefault(mid, {"titre": None, "objectifs": {}, "t": 0})
        if titre:
            m["titre"] = titre
        m["t"] = time.monotonic()
        return m

    def notification(self, texte, suite, signaler):
        g = genre(texte)
        if not g:
            return
        mid = (RE_MISSION.search(suite) or [None, None])[1]
        oid = (RE_OBJECTIF.search(suite) or [None, ""])[1]
        if g == "armistice":
            a = armistice_entree(texte)
            if a is not None:
                self.armistice = a
        elif g == "juridiction":
            self.juridiction = nom_juridiction(texte) or self.juridiction
        elif g == "contrat":
            self._mission(mid, apres(texte, r"(contrat|mission|contract)"))
        elif g in ("contrat_fini", "contrat_echoue", "contrat_retire"):
            self.missions.pop(mid, None)
        elif g == "objectif":
            m = self._mission(mid)
            if m is not None:
                m["objectifs"][oid or texte] = apres(texte, r"(objectif|objective)")
        elif g == "objectif_fini":
            m = self.missions.get(mid)
            if m is not None:
                m["objectifs"].pop(oid, None)
        elif g == "blessure":
            b = lire_blessure(texte)
            if b:
                self.blessures[b["zone"]] = b
                if signaler:
                    self.evenements.append(("blessure", dict(b)))
        elif g == "lit_medical":
            self.blessures.clear()  # le lit soigne toutes les blessures
        elif g == "crime" and signaler:
            maintenant = time.monotonic()
            if maintenant - self.dernier_crime > CRIME_REGROUPE_S:
                self.evenements.append("crime")
            self.dernier_crime = maintenant

    def ligne(self, ligne, signaler=True):
        if "<[ActorState] Dead>" in ligne:  # mort du personnage (lignes du client local)
            self.blessures.clear()
            return
        mode = RE_MODE.search(ligne)
        if mode:
            en_jeu = (mode[1] or mode[2]) == "SC_Default"
            if en_jeu != self.en_jeu:
                self.en_jeu = en_jeu
                if not en_jeu:  # retour au menu : la session de jeu est finie
                    self.juridiction = self.armistice = None
                    self.missions.clear()
                    self.blessures.clear()
        fin = RE_FIN_MISSION.search(ligne)
        if fin:
            self.missions.pop(fin[1], None)


class LecteurLignes:
    """Assemble les notifications écrites sur plusieurs lignes du log."""

    def __init__(self, contexte):
        self.ctx = contexte
        self.attente = None  # début d'une notification pas encore fermée

    def __call__(self, ligne, signaler=True):
        if self.attente is not None:
            corps = RE_HORODATAGE.sub("", ligne)
            fin = RE_FIN_NOTIF.match(corps)
            if fin:
                texte, self.attente = self.attente + " " + fin[1], None
                self.ctx.notification(texte, fin[2], signaler)
                return
            self.attente += " " + corps
            if len(self.attente) > 2000:  # jamais fermée : on abandonne
                self.attente = None
            return
        n = RE_NOTIF.search(ligne)
        if n:
            fin = RE_FIN_NOTIF.match(n[1])
            if fin:
                self.ctx.notification(fin[1], fin[2], signaler)
            else:
                self.attente = n[1]
            return
        self.ctx.ligne(ligne, signaler)


class JournalJeu(threading.Thread):
    """Suit le Game.log de la version qui tourne (fonction `dossier`) et garde le contexte."""

    def __init__(self, dossier, actif=lambda: True):
        super().__init__(daemon=True)
        self.dossier, self.actif = dossier, actif
        self.arret = threading.Event()
        self.verrou = threading.Lock()
        self.ctx, self.chemin, self.position = Contexte(), None, 0
        self.lecteur = LecteurLignes(self.ctx)
        self.reste = b""

    def etat(self):
        """Contexte courant (juridiction, armistice, contrat)."""
        with self.verrou:
            if not self.chemin or self.ctx.en_jeu is False:
                return {"juridiction": None, "armistice": None, "contrat": None, "blessures": None}
            return {"juridiction": self.ctx.juridiction, "armistice": self.ctx.armistice,
                    "contrat": self.ctx.contrat(), "blessures": self.ctx.liste_blessures()}

    def effacer_blessures(self):
        """Mort ou réapparition (événements de la télémétrie) : le corps repart sans blessure."""
        with self.verrou:
            self.ctx.blessures.clear()

    def evenements(self):
        """Événements lus depuis le dernier appel (« crime »…), rendus une seule fois."""
        with self.verrou:
            evenements, self.ctx.evenements = self.ctx.evenements, []
        return evenements

    def _lire(self, debut, fin):
        with open(self.chemin, "rb") as f:
            f.seek(debut)
            return f.read(fin - debut)

    def _traiter(self, octets, signaler):
        lignes = (self.reste + octets).split(b"\n")
        self.reste = lignes.pop()
        with self.verrou:
            for brute in lignes:
                self.lecteur(brute.decode("utf-8", "replace").rstrip("\r"), signaler)

    def _ouvrir(self, chemin):
        """Nouveau fichier (lancement du jeu, changement LIVE/PTU) : on relit sa fin."""
        with self.verrou:
            self.ctx, self.chemin, self.reste = Contexte(), chemin, b""
            self.lecteur = LecteurLignes(self.ctx)
        taille = chemin.stat().st_size
        debut = max(0, taille - AMORCE_OCTETS)
        octets = self._lire(debut, taille)
        if debut:  # on a coupé au milieu d'une ligne
            octets = octets.split(b"\n", 1)[-1]
        self._traiter(octets, signaler=False)
        self.position = taille

    def tour(self):
        dossier = self.dossier()
        chemin = Path(dossier) / "Game.log" if dossier else None
        if not chemin or not chemin.exists():
            return
        taille = chemin.stat().st_size
        if chemin != self.chemin or taille < self.position:
            self._ouvrir(chemin)
        elif taille > self.position:
            self._traiter(self._lire(self.position, taille), signaler=True)
            self.position = taille

    def run(self):
        while not self.arret.is_set():
            if self.actif():
                try:
                    self.tour()
                except OSError:
                    pass
            self.arret.wait(LECTURE_S)

    def fermer(self):
        self.arret.set()


def completer(resume, journal):
    """Ajoute au résumé de la télémétrie ce que seul le log connaît (champs restés vides)."""
    p = resume.get("perso")
    if not p or not journal:
        return resume
    for cle in ("juridiction", "armistice", "contrat", "blessures"):
        if p.get(cle) is None and journal.get(cle) is not None:
            p[cle] = journal[cle]
    return resume
