"""Phrases dites par la voix, modifiables depuis l'onglet « Phrases ».

Chaque phrase est un modele ou {variable} est remplace par la valeur lue.
Un modele vide coupe cette annonce. Les reglages ne gardent que les phrases modifiees.
"""
import re

RE_VARIABLE = re.compile(r"\{(\w+)\}")

# cle -> (groupe, libelle, modele par defaut, {variable: description}, exemple de valeurs)
MODELES = {
    # --- Scan : minerais
    "minerai": ("Scan : minerais", "Minerai détecté", "{minerai}, {nombre} {unite}",
                {"minerai": "nom du minerai", "nombre": "nombre de rochers", "unite": "rocher ou rochers"},
                {"minerai": "Bexalite", "nombre": "5", "unite": "rochers"}),
    "ferraille": ("Scan : minerais", "Ferraille détectée", "Ferraille, {nombre} {unite}",
                  {"nombre": "nombre de panneaux", "unite": "panneau ou panneaux"},
                  {"nombre": "3", "unite": "panneaux"}),
    "ambigu": ("Scan : minerais", "Signature ambiguë", "Signature ambiguë : {options}",
               {"options": "les possibilités, séparées par « ou »"},
               {"options": "Quantanium, 1 rocher ou Taranite, 2 rochers"}),
    # --- Scan : vaisseau cible
    "cible": ("Scan : vaisseau ciblé", "Nom de la cible", "Cible {nom}",
              {"nom": "modèle ou nom lu"}, {"nom": "Gladius"}),
    "cible_inconnue": ("Scan : vaisseau ciblé", "Cible inconnue", "Cible inconnue", {}, {}),
    "faction": ("Scan : vaisseau ciblé", "Faction", "faction {faction}",
                {"faction": "faction lue"}, {"faction": "Nine Tails"}),
    "faction_inconnue": ("Scan : vaisseau ciblé", "Faction inconnue", "faction inconnue", {}, {}),
    "distance": ("Scan : vaisseau ciblé", "Distance", "à {distance}",
                 {"distance": "distance avec son unité"}, {"distance": "0,28 kilomètre"}),
    "ir": ("Scan : vaisseau ciblé", "Signature infrarouge", "infrarouge {valeur}",
           {"valeur": "valeur lue"}, {"valeur": "3,4 mille"}),
    "em": ("Scan : vaisseau ciblé", "Signature électromagnétique", "électromagnétique {valeur}",
           {"valeur": "valeur lue"}, {"valeur": "12,5 mille"}),
    "cs": ("Scan : vaisseau ciblé", "Section efficace", "section {valeur}",
           {"valeur": "valeur lue"}, {"valeur": "973,9"}),
    # --- Scan : autres vaisseaux
    "scan": ("Scan : écran de scan et contacts", "Élément de l'écran de scan", "Scan {titre}",
             {"titre": "élément choisi"}, {"titre": "Cutlass Black"}),
    "scan_faction": ("Scan : écran de scan et contacts", "Faction sur l'écran de scan", "faction {faction}",
                     {"faction": "faction lue"}, {"faction": "Xenothreat"}),
    "contact": ("Scan : écran de scan et contacts", "Contact repéré", "Contact {modele}",
                {"modele": "modèle lu"}, {"modele": "Caterpillar"}),
    # --- Télémétrie
    "a_terre": ("Télémétrie : personnage", "À terre", "Tu es à terre.", {}, {}),
    "mort": ("Télémétrie : personnage", "Mort", "Mort.", {}, {}),
    "sante_faible": ("Télémétrie : personnage", "Santé faible", "Santé faible, {valeur} pour cent.",
                     {"valeur": "pourcentage"}, {"valeur": "28"}),
    "oxygene_faible": ("Télémétrie : personnage", "Oxygène faible", "Oxygène faible, {valeur} pour cent.",
                       {"valeur": "pourcentage"}, {"valeur": "22"}),
    "aux_commandes": ("Télémétrie : vaisseau", "Prise des commandes", "Aux commandes : {vaisseau}.",
                      {"vaisseau": "nom du vaisseau"}, {"vaisseau": "AEGS Gladius"}),
    "hydrogene_faible": ("Télémétrie : vaisseau", "Hydrogène faible", "Hydrogène faible, {valeur} pour cent.",
                         {"valeur": "pourcentage"}, {"valeur": "14"}),
    "quantum_faible": ("Télémétrie : vaisseau", "Carburant quantique faible",
                       "Carburant quantique faible, {valeur} pour cent.",
                       {"valeur": "pourcentage"}, {"valeur": "9"}),
    "boucliers_faibles": ("Télémétrie : vaisseau", "Boucliers faibles", "Boucliers à {valeur} pour cent.",
                          {"valeur": "pourcentage"}, {"valeur": "22"}),
    "quantum_arrivee": ("Télémétrie : vaisseau", "Fin du saut quantique", "Arrivée : {destination}.",
                        {"destination": "destination du saut"}, {"destination": "Port Tressler"}),
    "crimestat": ("Télémétrie : personnage", "CrimeStat en hausse", "CrimeStat {valeur}.",
                  {"valeur": "niveau"}, {"valeur": "2"}),
    "crime_journal": ("Télémétrie : personnage", "Crime commis (LIVE, d'après le Game.log)", "Crime commis.", {}, {}),
    "blessure": ("Télémétrie : personnage", "Blessure (d'après le Game.log)",
                 "Blessure {gravite}, {zone}, soin de niveau {niveau}.",
                 {"gravite": "mineure, modérée ou grave", "zone": "partie du corps", "niveau": "niveau de soin requis (1 à 3)"},
                 {"gravite": "modérée", "zone": "bras gauche", "niveau": "2"}),
    "armistice_entree": ("Télémétrie : personnage", "Entrée en zone d'armistice", "Zone d'armistice.", {}, {}),
    "armistice_sortie": ("Télémétrie : personnage", "Sortie de zone d'armistice",
                         "Sortie de la zone d'armistice.", {}, {}),
    "voyant_hit": ("Télémétrie : voyants d'alerte", "Impact", "Impact !", {}, {}),
    "voyant_misl": ("Télémétrie : voyants d'alerte", "Alerte missile", "Alerte missile !", {}, {}),
    "voyant_shld": ("Télémétrie : voyants d'alerte", "Boucliers", "Boucliers !", {}, {}),
    "voyant_pwr": ("Télémétrie : voyants d'alerte", "Alimentation", "Alimentation !", {}, {}),
    "voyant_thr": ("Télémétrie : voyants d'alerte", "Propulseurs", "Propulseurs !", {}, {}),
    "voyant_cool": ("Télémétrie : voyants d'alerte", "Refroidissement", "Refroidissement !", {}, {}),
    "voyant_qdrv": ("Télémétrie : voyants d'alerte", "Moteur quantique", "Moteur quantique !", {}, {}),
    "voyant_radr": ("Télémétrie : voyants d'alerte", "Radar", "Radar !", {}, {}),
    "voyant_prox": ("Télémétrie : voyants d'alerte", "Proximité", "Proximité !", {}, {}),
    "voyant_wpn": ("Télémétrie : voyants d'alerte", "Armes", "Armes !", {}, {}),
}

LONGUEUR_MAX = 300


def modele(phrases, cle):
    """Modele choisi par le joueur, ou celui par defaut."""
    choisi = (phrases or {}).get(cle)
    return MODELES[cle][2] if choisi is None else choisi


def dire(phrases, cle, **valeurs):
    """Rend la phrase avec ses variables remplacees ; vide si le joueur a coupe cette annonce."""
    valeurs = {k: str(v) for k, v in valeurs.items()}
    texte = RE_VARIABLE.sub(lambda m: valeurs.get(m[1], m[0]), modele(phrases, cle))
    return re.sub(r"\s+", " ", texte).strip()


def exemple(phrases, cle, texte=None):
    """Phrase d'exemple pour le bouton Tester, avec le texte en cours de saisie s'il est fourni."""
    if texte is not None:
        phrases = {**(phrases or {}), cle: texte}
    return dire(phrases, cle, **MODELES[cle][4])


def catalogue():
    """Description des phrases pour l'interface, dans l'ordre d'affichage."""
    return [{"cle": cle, "groupe": g, "libelle": l, "defaut": d, "variables": v}
            for cle, (g, l, d, v, _) in MODELES.items()]


def valider(cle, valeur):
    """None remet la phrase par defaut ; sinon rend le texte, ou leve ValueError."""
    if cle not in MODELES:
        raise ValueError("Phrase inconnue")
    if valeur is None:
        return None
    texte = str(valeur).strip()
    if len(texte) > LONGUEUR_MAX:
        raise ValueError("Phrase trop longue")
    return texte
