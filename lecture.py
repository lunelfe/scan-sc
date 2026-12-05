"""Transforme le texte lu sur le HUD en phrases. Aucun acces a l'ecran ni au systeme."""
import difflib
import json
import re
import unicodedata
from dataclasses import dataclass

import chemins
import phrases as P

CONFUSIONS = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "|": "1", "S": "5"})
RE_GROUPE = re.compile(r"[0-9OolIS|](?:[0-9OolIS|]|[\s.,'  ](?=[0-9OolIS|]{3}\b))*")
RE_FACTION = re.compile(r"FACT[I1L]ON", re.I)
RE_PROPRIETAIRE = re.compile(r"PROPRI", re.I)
RE_VALEUR = re.compile(r"^(?:IR|EM|En|Eli|CS)?\s*(\d{1,4})\s*[.,—–-]\s*(\d)\s*([A-Za-z0-9]*)$", re.I)
RE_DISTANCE = re.compile(r"[(\[cC]\s*([0-9oO]+)\s*([.,])?\s*(\d*)\s*([mM]?)")
# Positions dans le panneau de cible, en pixels pour un ecran de 2160 de haut.
LIGNE_HAUTE = (80, 120)
COLONNE_EM = 20
COLONNE_CS = 200


def charger_json(nom):
    return json.loads(chemins.fichier_donnees(nom).read_text(encoding="utf-8"))


# --- Minerais ---

def table_signatures(signatures, mode, ferraille=False):
    groupes = ("vaisseau", "roc", "fps") if mode == "tous" else (mode,)
    table = {nom: base for g in groupes for nom, base in signatures[g].items()}
    if ferraille:
        table.update(signatures["ferraille"])
    return table


def extraire_nombres(textes):
    """Rend les nombres plausibles lus par l'OCR, separateurs de milliers inclus."""
    nombres = set()
    for ligne in textes:
        for groupe in RE_GROUPE.findall(ligne):
            texte = groupe.translate(CONFUSIONS)
            for candidat in [re.sub(r"\D", "", texte), *re.split(r"\D+", texte)]:
                if 4 <= len(candidat) <= 6:
                    nombres.add(int(candidat))
    return nombres


def identifier(valeur, table, max_rochers):
    """Rend [(minerai, rochers)] pour chaque minerai dont un multiple exact donne la valeur."""
    return [
        (nom, valeur // base)
        for nom, base in sorted(table.items(), key=lambda t: t[1])
        if valeur % base == 0 and 1 <= valeur // base <= max_rochers
    ]


def phrase_minerai(correspondances, phrases=None):
    def morceau(nom, n):
        if nom == "Ferraille":
            return P.dire(phrases, "ferraille", nombre=n, unite="panneaux" if n > 1 else "panneau")
        return P.dire(phrases, "minerai", minerai=nom, nombre=n, unite="rochers" if n > 1 else "rocher")

    if len(correspondances) == 1:
        return morceau(*correspondances[0])
    options = " ou ".join(m for m in (morceau(*c) for c in correspondances) if m)
    return P.dire(phrases, "ambigu", options=options) if options else ""


def analyser_minerais(textes, table, max_rochers, phrases=None):
    """Rend {valeur: phrase}, minerais les plus rares d'abord."""
    trouves = []
    for valeur in extraire_nombres(textes):
        correspondances = identifier(valeur, table, max_rochers)
        if correspondances:
            rarete = min(table[nom] for nom, _ in correspondances)
            trouves.append((rarete, valeur, phrase_minerai(correspondances, phrases)))
    return {valeur: texte for _, valeur, texte in sorted(trouves) if texte}


# --- Modeles de vaisseaux ---

def normaliser(texte):
    sans_accent = unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Z0-9]+", " ", sans_accent.upper()).strip()


class Modeles:
    def __init__(self, vaisseaux):
        self.par_cle = {}
        for v in vaisseaux:
            for cle in (v["jeu"], v["nom"]):
                if cle:
                    self.par_cle.setdefault(normaliser(cle), v["nom"])
        self.noms = {normaliser(v["nom"]): v["nom"] for v in vaisseaux if len(v["nom"]) >= 5}
        self.motifs = {
            cle: re.compile(rf"(?<![A-Z0-9]){re.escape(cle)}(?![A-Z0-9])") for cle in self.noms
        }

    def reconnaitre(self, texte):
        """Rend le modele le plus proche d'un nom lu, ou None."""
        cle = normaliser(texte)
        if cle in self.par_cle:
            return self.par_cle[cle]
        proches = difflib.get_close_matches(cle, self.par_cle, n=1, cutoff=0.82)
        return self.par_cle[proches[0]] if proches else None

    def contacts(self, textes, pseudo=""):
        """Rend les modeles cites mot pour mot, sans les lignes qui nomment le joueur."""
        pseudo = normaliser(pseudo)
        trouves = []
        for texte in textes:
            ligne = normaliser(texte)
            if pseudo and pseudo in ligne:
                continue
            for cle in sorted(self.noms, key=len, reverse=True):
                if self.motifs[cle].search(ligne):
                    if self.noms[cle] not in trouves:
                        trouves.append(self.noms[cle])
                    break
        return trouves


# --- Panneau de cible ---

@dataclass
class Cible:
    nom: str = ""
    modele: str = ""
    faction: str = ""
    distance: str = ""
    ir: str = ""
    em: str = ""
    cs: str = ""

    def cle(self):
        return (self.modele or self.nom, self.faction)


def trouver_faction(lignes):
    """Rend la ligne FACTION du panneau de cible, placee sur le mot FACTION.

    Le rectangle d'une ligne entiere varie trop. Celle de l'ecran de scan porte un deux-points.
    """
    ligne = next((l for l in lignes if RE_FACTION.search(l["texte"]) and ":" not in l["texte"]), None)
    if ligne is None:
        return None
    mot = next((m for m in ligne.get("mots", []) if RE_FACTION.search(m["texte"])), None)
    if mot is None:
        return ligne
    return {**ligne, "x": mot["x"], "y": mot["y"], "l": mot["l"], "h": mot["h"]}


def propre(texte):
    """Corrige les confusions courantes de l'OCR dans un mot du HUD."""
    return re.sub(r"\s+", " ", texte.replace("ClJ", "CU").replace("Se", "Sé", 1) if texte.lstrip(" >").startswith("SeC") else texte.replace("ClJ", "CU")).strip(" >:.")


def est_inconnu(texte):
    return bool(difflib.get_close_matches(normaliser(texte), ["INCONNU"], n=1, cutoff=0.7))


def lire_valeur(texte):
    """Lit 973.9 ou 3.4K ; l'OCR lit souvent le K comme H, 14 ou 11. Le HUD affiche toujours une decimale."""
    m = RE_VALEUR.match(texte.strip())
    if not m:
        return None
    entier, decimale, suffixe = m.groups()
    nombre = f"{entier},{decimale}"
    if not suffixe:
        return nombre
    return f"{nombre} {'millions' if suffixe == 'M' else 'mille'}"


def lire_distance(textes):
    for texte in textes:
        if "VELOC" not in texte.upper() and not re.match(r"^\s*[(c]", texte):
            continue
        trouves = RE_DISTANCE.findall(texte)
        if not trouves:
            continue
        entier, point, decimales, metres = trouves[-1]
        entier = entier.translate(CONFUSIONS)
        if point and decimales:
            kilometres = f"{entier},{decimales[:2]}"
            return f"{kilometres} kilomètre{'s' if int(entier) >= 2 else ''}"
        if metres:
            return f"{entier} mètres"
    return ""


def lire_cible(lignes, modeles, echelle=1.0):
    """Lit le panneau : nom, FACTION > x, VELOCITE > v (d), puis IR, EM et CS en colonnes.

    Chaque signature a deux lignes de valeurs : seule celle du haut est lue.
    echelle vaut la hauteur de l'ecran divisee par 2160.
    """
    faction = trouver_faction(lignes)
    if faction is None:
        return None
    cible = Cible()

    morceaux = re.split(r">|FACT[I1L]ON", faction["texte"], flags=re.I)
    cible.faction = propre(morceaux[-1])
    if est_inconnu(cible.faction):
        cible.faction = "INCONNU"

    dessus = [
        l for l in lignes
        if 0 < faction["y"] - l["y"] < 70 * echelle
        and -150 * echelle < l["x"] - faction["x"] < 300 * echelle
        and not RE_FACTION.search(l["texte"])
    ]
    if dessus:
        cible.nom = propre(max(dessus, key=lambda l: l["y"])["texte"])
        cible.modele = modeles.reconnaitre(cible.nom) or ""

    dessous = sorted((l for l in lignes if l["y"] > faction["y"]), key=lambda l: l["y"])
    cible.distance = lire_distance(l["texte"] for l in dessous)

    for ligne in dessous:
        valeur = lire_valeur(ligne["texte"])
        # Le libelle IR, EM ou CS est decale : seul le dernier mot, le nombre, donne la position.
        place = ligne["mots"][-1] if ligne.get("mots") else ligne
        ecart_y = (place["y"] - faction["y"]) / echelle
        if valeur is None or not LIGNE_HAUTE[0] <= ecart_y <= LIGNE_HAUTE[1]:
            continue
        ecart_x = (place["x"] - faction["x"]) / echelle
        colonne = "ir" if ecart_x < COLONNE_EM else "cs" if ecart_x > COLONNE_CS else "em"
        if not getattr(cible, colonne):
            setattr(cible, colonne, valeur)
    return cible


def fusionner_cibles(cibles):
    """Reunit plusieurs lectures du meme panneau ; une valeur avec son unite l'emporte."""
    cibles = [c for c in cibles if c]
    if not cibles:
        return None
    resultat = Cible()
    for cible in cibles:
        for champ in ("nom", "modele", "faction", "distance", "ir", "em", "cs"):
            actuel, nouveau = getattr(resultat, champ), getattr(cible, champ)
            sans_unite = champ in ("ir", "em", "cs") and actuel and "mille" not in actuel and "mille" in nouveau
            inconnu = champ == "nom" and actuel and est_inconnu(actuel) and cible.modele
            if nouveau and (not actuel or sans_unite or inconnu):
                setattr(resultat, champ, nouveau)
    return resultat


def lire_ecran_scan(lignes):
    """Lit l'ecran de scan du cockpit : titre de l'element choisi, puis PROPRIETAIRE et FACTION."""
    proprietaire = next((l for l in lignes if RE_PROPRIETAIRE.search(l["texte"])), None)
    if proprietaire is None:
        return None
    gauche = proprietaire["x"] - 100 * proprietaire["h"] / 40
    dessus = sorted(
        (l for l in lignes if 0 < proprietaire["y"] - l["y"] < 8 * proprietaire["h"] and l["x"] > gauche),
        key=lambda l: l["y"],
    )
    debut = max((i for i, l in enumerate(dessus) if l["texte"].lstrip().startswith(">")), default=None)
    titre = dessus[debut:] if debut is not None else dessus[-4:]
    mots = [m for l in titre for m in propre(l["texte"]).split() if m.isalpha() and len(m) > 2]
    faction = next((l["texte"] for l in lignes if RE_FACTION.search(l["texte"]) and ":" in l["texte"]), "")
    return {
        "titre": " ".join(mots).title(),
        "faction": propre(faction.split(":", 1)[1]).title() if ":" in faction else "",
    }


def phrase_ecran_scan(scan, phrases=None):
    morceaux = [P.dire(phrases, "scan", titre=scan["titre"])] if scan["titre"] else []
    if scan["faction"]:
        morceaux.append(P.dire(phrases, "scan_faction", faction=scan["faction"]))
    return ", ".join(m for m in morceaux if m)


def phrase_cible(cible, options, phrases=None):
    morceaux = []
    if options.get("nom", True):
        titre = cible.modele or cible.nom.title()
        if titre and est_inconnu(titre):
            morceaux.append(P.dire(phrases, "cible_inconnue"))
        elif titre:
            morceaux.append(P.dire(phrases, "cible", nom=titre))
    if options.get("faction", True) and cible.faction:
        inconnue = cible.faction == "INCONNU"
        morceaux.append(P.dire(phrases, "faction_inconnue") if inconnue
                        else P.dire(phrases, "faction", faction=cible.faction.title()))
    if options.get("distance", True) and cible.distance:
        morceaux.append(P.dire(phrases, "distance", distance=cible.distance))
    for champ in ("ir", "em", "cs"):
        if options.get(champ, True) and getattr(cible, champ):
            morceaux.append(P.dire(phrases, champ, valeur=getattr(cible, champ)))
    return ", ".join(m for m in morceaux if m)
