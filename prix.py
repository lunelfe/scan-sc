"""Prix des minerais et des objets lus a l'ecran, d'apres UEX (api.uexcorp.space).

Les prix viennent des releves communautaires d'UEX : ils peuvent avoir du retard sur le jeu.
Le cache est garde dans data\\prix.json et rafraichi toutes les 6 heures.
Aucun acces au jeu : on ne travaille que sur le texte lu par l'OCR.
"""
import difflib
import json
import os
import re
import threading
import time
import unicodedata
import urllib.request

import chemins
import plans
from traduction import lire_par_morceaux

API = "https://api.uexcorp.space/2.0/"
FICHIER = os.path.join(plans.DATA_DIR, "prix.json")
DUREE_CACHE_S = 6 * 3600
MAX_TAILLE = 40 * 1024 * 1024
RE_BRUT = re.compile(r"\s*\((?:ore|raw|brut|brute|minerai)\)\s*$", re.I)
# L'OCR de Windows lit souvent le signe % comme 0/0 ou o/o.
SIGNE_POURCENT = r"\s*(?:%|[0oO°]\s*/\s*[0oO])"
RE_POURCENT = re.compile(rf"(\d{{1,3}})\s*[.,]\s*(\d{{1,2}}){SIGNE_POURCENT}|(\d{{1,3}}){SIGNE_POURCENT}")
RE_GRADE = re.compile(r"^[a-z]?\d[a-z] ")
MOTS_BRUT = {"brut", "brute", "raw", "ore", "minerai"}


def normaliser(texte):
    texte = unicodedata.normalize("NFKD", texte or "")
    texte = "".join(c for c in texte if not unicodedata.combining(c)).casefold()
    return " ".join(re.findall(r"[a-z0-9]+", texte))


def telecharger(point, avance=lambda fraction: None, taille_estimee=0):
    req = urllib.request.Request(API + point, headers={"User-Agent": plans.USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as res:
        donnees = lire_par_morceaux(res, avance, MAX_TAILLE, taille_estimee)
    reponse = json.loads(donnees)
    if reponse.get("status") != "ok":
        raise ValueError(f"UEX : {reponse.get('message') or reponse.get('status')}")
    return reponse["data"]


def meilleur(lignes, champ, plus_haut=True):
    """Rend (prix, terminal) le plus interessant, en ignorant les prix nuls."""
    valides = [(l[champ], l.get("terminal_name") or "") for l in lignes if (l.get(champ) or 0) > 0]
    if not valides:
        return None
    return max(valides) if plus_haut else min(valides)


def construire(commodites, prix_raffines, prix_bruts, prix_objets):
    """Reduit les reponses UEX a ce dont l'overlay a besoin."""
    par_id = {c["id"]: c for c in commodites}
    par_nom = {}
    for l in prix_raffines:
        par_nom.setdefault(l["commodity_name"], []).append(l)
    bruts = {}
    for l in prix_bruts:
        bruts.setdefault(l["id_commodity"], []).append(l)
    minerais = {}
    for c in commodites:
        if c.get("is_raw"):
            continue
        brut = next((b for b in commodites if b.get("is_raw") and b.get("id_parent") == c["id"]), None)
        if brut is None and c.get("id_parent") in par_id and par_id[c["id_parent"]].get("is_raw"):
            brut = par_id[c["id_parent"]]
        fiche = {
            "nom": c["name"],
            "raffine": meilleur(par_nom.get(c["name"], []), "price_sell"),
            "moyen": c.get("price_sell") or None,
            "brut": meilleur(bruts.get(brut["id"], []), "price_sell") if brut else None,
            "nom_brut": brut["name"] if brut else None,
            "mineral": bool(c.get("is_mineral") or brut),
        }
        if fiche["raffine"] or fiche["brut"] or fiche["moyen"]:
            minerais[c["name"]] = fiche
    objets = {}
    for l in prix_objets:
        objets.setdefault(l["item_name"], []).append(l)
    objets = {nom: {"achat": meilleur(ls, "price_buy", plus_haut=False), "vente": meilleur(ls, "price_sell")}
              for nom, ls in objets.items() if nom}
    objets = {n: f for n, f in objets.items() if f["achat"] or f["vente"]}
    return {"date": time.time(), "minerais": minerais, "objets": objets}


class Prix:
    def __init__(self):
        self.verrou = threading.Lock()
        self.donnees = {"date": 0, "minerais": {}, "objets": {}}
        self.erreur = ""
        self.en_cours = False
        self.pct = None
        self.etape = ""
        self.index_minerais = {}
        self.index_objets = {}
        self.par_premier_mot = {}
        self.noms_fr = {}
        try:
            self.noms_fr = json.loads(chemins.fichier_donnees("noms_fr.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        self.alias_fr = self.charger_alias()
        if os.path.isfile(FICHIER):
            try:
                with open(FICHIER, encoding="utf-8") as f:
                    self.installer(json.load(f))
            except (OSError, ValueError):
                pass

    def charger_alias(self):
        """Noms francais des minerais deja connus de l'app (signatures.json) -> nom anglais UEX."""
        anglais = {"Or": "Gold", "Titane": "Titanium", "Tungstène": "Tungsten", "Étain": "Tin", "Cuivre": "Copper",
                   "Silicium": "Silicon", "Fer": "Iron", "Glace": "Ice", "Corindon": "Corundum",
                   "Héphaestanite": "Hephaestanite", "Quantainium": "Quantainium", "Ferraille": "Scrap"}
        return {normaliser(fr): en for fr, en in anglais.items()}

    # --- Donnees ------------------------------------------------------------

    def installer(self, donnees):
        index_m = {}
        for nom, fiche in donnees["minerais"].items():
            for alias in (nom, self.noms_fr.get(nom), fiche.get("nom_brut"), self.noms_fr.get(fiche.get("nom_brut") or "")):
                if alias:
                    cle = normaliser(RE_BRUT.sub("", alias).rstrip(". "))
                    if len(cle) >= 2:
                        index_m.setdefault(cle, nom)
        for fr, en in self.alias_fr.items():
            if en in donnees["minerais"]:
                index_m.setdefault(fr, en)
        index_o = {}
        for nom in donnees["objets"]:
            for alias in (nom, self.noms_fr.get(nom)):
                cle = normaliser(alias)
                # Le pack FR met la taille et le grade devant le nom (C1A ...) : on garde aussi le nom seul.
                for forme in (cle, RE_GRADE.sub("", cle)):
                    if len(forme) >= 6:
                        index_o.setdefault(forme, nom)
        par_premier_mot = {}
        for cle in index_o:
            par_premier_mot.setdefault(cle.split()[0], []).append(cle)
        with self.verrou:
            self.donnees, self.index_minerais, self.index_objets = donnees, index_m, index_o
            self.par_premier_mot = par_premier_mot

    def a_jour(self):
        return time.time() - self.donnees.get("date", 0) < DUREE_CACHE_S

    def mettre_a_jour(self, forcer=False):
        """Telecharge les prix UEX dans un fil a part. Sans effet si le cache est recent."""
        if self.en_cours or (self.a_jour() and not forcer):
            return
        self.en_cours = True
        self.pct = 0

        def tache():
            try:
                # Poids de chaque telechargement, d'apres leur taille habituelle (les objets font ~6 Mo).
                # UEX n'annonce pas toujours la taille : on donne la taille habituelle de chaque reponse.
                etapes = [("commodities", "Marchandises", 3, 140_000),
                          ("commodities_prices_all", "Prix raffinés", 15, 1_100_000),
                          ("commodities_raw_prices_all", "Prix bruts", 2, 80_000),
                          ("items_prices_all", "Prix des objets", 78, 6_400_000)]
                reponses, fait = [], 0
                for point, nom, poids, taille in etapes:
                    self.etape = nom
                    reponses.append(telecharger(
                        point, lambda f, d=fait, p=poids: setattr(self, "pct", round(d + p * f, 1)), taille))
                    fait += poids
                    self.pct = fait
                self.etape = "Préparation des prix"
                donnees = construire(*reponses)
                if len(donnees["minerais"]) < 20:
                    raise ValueError("réponse UEX incomplète")
                os.makedirs(os.path.dirname(FICHIER), exist_ok=True)
                temp = FICHIER + ".tmp"
                with open(temp, "w", encoding="utf-8") as f:
                    json.dump(donnees, f, ensure_ascii=False)
                os.replace(temp, FICHIER)
                self.installer(donnees)
                self.erreur = ""
                self.pct = 100
            except Exception as exc:
                self.erreur = f"Prix UEX indisponibles : {exc}"
            finally:
                self.en_cours = False
                self.etape = ""

        threading.Thread(target=tache, daemon=True).start()

    def resume(self):
        d = self.donnees
        return {"date": d.get("date", 0), "minerais": len(d["minerais"]), "objets": len(d["objets"]),
                "en_cours": self.en_cours, "erreur": self.erreur, "pct": self.pct, "etape": self.etape}

    # --- Reconnaissance -----------------------------------------------------

    def chercher_objet(self, ligne, mots, index_o):
        """Nom exact, nom de 2 mots ou plus au milieu de la ligne, ou nom mal lu par l'OCR."""
        if ligne in index_o:
            return index_o[ligne]
        for taille in range(min(len(mots), 8), 1, -1):
            for debut in range(len(mots) - taille + 1):
                morceau = " ".join(mots[debut:debut + taille])
                if len(morceau) >= 8 and morceau in index_o:
                    return index_o[morceau]
        if len(ligne) >= 8 and len(mots) <= 8:
            proches = difflib.get_close_matches(ligne, self.par_premier_mot.get(mots[0], ()), n=1, cutoff=0.88)
            if proches:
                return index_o[proches[0]]
        return None

    def reconnaitre(self, textes):
        """Rend les minerais et objets lus dans les lignes OCR, sans doublon, dans l'ordre de l'ecran."""
        with self.verrou:
            index_m, index_o, donnees = self.index_minerais, self.index_objets, self.donnees
        trouves, vus = [], set()
        for texte in textes:
            mots = normaliser(texte).split()
            if not mots:
                continue
            ligne = " ".join(mots)
            # Objets : le nom de l'objet, seul sur la ligne ou entoure d'autres mots.
            nom = self.chercher_objet(ligne, mots, index_o)
            if nom and ("o", nom) not in vus:
                vus.add(("o", nom))
                fiche = donnees["objets"][nom]
                trouves.append({"type": "objet", "nom": self.noms_fr.get(nom, nom), "achat": fiche["achat"], "vente": fiche["vente"]})
                continue
            # Minerais : le nom ouvre la ligne, eventuellement suivi de (brut) et d'un pourcentage.
            # Sur une caisse levee au rayon tracteur, le pourcentage vient avant : 100.0% CUIVRE.
            while len(mots) > 1 and (mots[0].isdigit() or re.fullmatch(r"[0o]+", mots[0])):
                mots = mots[1:]
            for n in (3, 2, 1):
                cle = " ".join(mots[:n])
                if cle not in index_m:
                    continue
                reste = mots[n:]
                court = len(cle) < 4
                if court and any(m not in MOTS_BRUT and not m.isdigit() for m in reste):
                    break  # "or" au milieu d'une phrase : pas un minerai
                if len(reste) > 6:
                    break
                nom = index_m[cle]
                if ("m", nom) in vus:
                    break
                vus.add(("m", nom))
                fiche = donnees["minerais"][nom]
                p = RE_POURCENT.search(texte)
                pourcent = None
                if p:
                    pourcent = float(f"{p.group(1)}.{p.group(2)}") if p.group(1) else float(p.group(3))
                trouves.append({"type": "minerai", "nom": self.noms_fr.get(nom, nom), "brut": fiche["brut"],
                                "raffine": fiche["raffine"], "moyen": fiche["moyen"],
                                "pourcent": pourcent if pourcent is not None and pourcent <= 100 else None,
                                "lu_brut": any(m in MOTS_BRUT for m in reste)})
                break
        return trouves
