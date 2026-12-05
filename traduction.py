"""Traduction FR du jeu : mise a jour des packs et marquage des plans obtenus.

Les fichiers de base (sans marquage) sont gardes dans data\\traduction\\<CANAL>.ini.
Le marquage repart toujours de ces bases : le relancer ne cree jamais de doublon.
Le jeu ne lit sa traduction qu'au lancement : si Star Citizen est ouvert, le fichier
est prepare et installe des que le jeu est ferme.
"""
import os
import re
import shutil
import subprocess
import difflib
import json
import threading
import urllib.request
from datetime import datetime

import chemins
import plans

JEU = r"C:\Program Files\Roberts Space Industries\StarCitizen"
CANAUX = ("LIVE",)  # PTU retire a la demande ; remettre "PTU" pour le reactiver
DOSSIER = os.path.join(plans.DATA_DIR, "traduction")
# Fichiers deja prepares a la main a cote de la traduction, repris au premier lancement.
ANCIENNES_BASES = os.path.join(os.path.expanduser("~"), "Desktop", "claude", "StarCitizen-FR")
ANCIENS_NOMS = {"LIVE": "global.ini", "PTU": "global_ptu.ini"}
SOURCES = {
    "LIVE": "https://raw.githubusercontent.com/fplantinet/starcitizen-traduction-fr/main/dist/global.ini",
    "PTU": "https://raw.githubusercontent.com/Raz0rLegend/404-VerseTrad/main/Trad-France-PTU/data/Localization/french_(france)/global.ini",
}
# Textes anglais du jeu (pack BeltaKoda, a jour du LIVE) : on n'en garde que les titres de mission,
# pour relier les contrats aux variantes du catalogue.
SOURCE_ANGLAIS = "https://raw.githubusercontent.com/BeltaKoda/ScCompLangPackRemix/main/LIVE/data/Localization/english/global.ini"
FICHIER_TITRES = "titres_en.json"
# Reputation gagnee par mission (star-citizen.wiki) : {nom technique: [titre anglais, faction, reputation]}.
FICHIER_REPUTATION = "reputation.json"
MAX_TAILLE = 40 * 1024 * 1024
NL = "\\n"
DEBUT_LISTE = "<EM4>Blueprints possibles</EM4>"
# Autre forme du pack : plusieurs listes, une seule tiree au sort (Pool 1, Pool 2...).
RE_DEBUT = re.compile(r"<EM4>(?:Blueprints possibles|Plusieurs listes de blueprints[^<]*|Multiple Blueprint Pools[^<]*)</EM4>")
SYSTEMES = ("Stanton", "Pyro", "Nyx")
FIN_LISTE = "<EM4>Nom(s)"
MARQUE = "<EM4>{nom} (acquis)</EM4>"  # EM2 blanc, EM3 testé : EM4 choisi

# Libelles ajoutes en anglais par le pack enrichi.
RANGS = {"Jr. Contractor": "Prestataire Jr.", "Veteran Contractor": "Prestataire Vétéran",
         "Sr. Contractor": "Prestataire Sr.", "Head Contractor": "Prestataire en chef",
         "Contractor": "Prestataire", "Neutral": "Neutre", "Trusted Associate": "Associé de confiance"}
LIBELLES = [("Debug Name(s):", "Nom(s) technique(s) :"),
            ("Reputation Awarded (by difficulty):", "Réputation gagnée (selon difficulté) :"),
            ("Reputation Awarded:", "Réputation gagnée :"),
            ("Cooldown:", "Délai de réapparition :"),
            ("Ships to Expect", "Vaisseaux attendus"),
            ("Potential Blueprints", "Blueprints possibles"),
            ("Multiple Blueprint Pools", "Plusieurs listes de blueprints")]
LIBELLES += [(f"Awarded from {en} level variants", f"Obtenu aux variantes de niveau {fr}") for en, fr in RANGS.items()]


# --- Fichiers ---------------------------------------------------------------

def lire_ini(chemin):
    with open(chemin, encoding="utf-8-sig") as f:
        return [l.rstrip("\r\n").split("=", 1) for l in f if "=" in l]


def ecrire_ini(chemin, lignes):
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    temp = chemin + ".tmp"
    with open(temp, "w", encoding="utf-8-sig", newline="\r\n") as f:
        f.write("\n".join(f"{k}={v}" for k, v in lignes) + "\n")
    os.replace(temp, chemin)


def base(canal):
    return os.path.join(DOSSIER, canal + ".ini")


def prepare(canal):
    return os.path.join(DOSSIER, canal + ".pret.ini")


def dossier_jeu(canal):
    return os.path.join(JEU, canal, "data", "Localization", "french_(france)")


def jeu_ouvert():
    try:
        sortie = subprocess.run(["tasklist", "/FI", "IMAGENAME eq StarCitizen.exe"], capture_output=True,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout or b""
        return b"StarCitizen.exe" in sortie
    except OSError:
        return False


def lire_par_morceaux(res, avance, max_taille, taille_estimee=0):
    """Lit la reponse par morceaux et appelle avance(fraction).

    Sans taille annoncee par le serveur, on se fie a une taille estimee, plafonnee a 99 %.
    """
    total = int(res.headers.get("Content-Length") or 0) or taille_estimee
    morceaux, lu = [], 0
    while True:
        morceau = res.read(256 * 1024)
        if not morceau:
            break
        morceaux.append(morceau)
        lu += len(morceau)
        if lu > max_taille:
            raise ValueError("fichier trop volumineux")
        if total:
            avance(min(0.99, lu / total))
    return b"".join(morceaux)


def telecharger(url, avance=lambda fraction: None):
    req = urllib.request.Request(url, headers={"User-Agent": plans.USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as res:
        donnees = lire_par_morceaux(res, avance, MAX_TAILLE)
    texte = donnees.decode("utf-8-sig")
    lignes = [l.split("=", 1) for l in texte.splitlines() if "=" in l]
    # Garde-fou : un fichier de traduction complet a des dizaines de milliers de lignes.
    if len(lignes) < 50000:
        raise ValueError("le fichier recu n'est pas une traduction complète")
    return lignes


def traduire_libelles(lignes):
    out = []
    for k, v in lignes:
        for en, fr in LIBELLES:
            v = v.replace(f"<EM4>{en}</EM4>", f"<EM4>{fr}</EM4>")
        if "<EM4>Multiple Blueprint Pools" in v:
            v = re.sub(r"<EM4>Multiple Blueprint Pools \(([^)]*)\)</EM4>", r"<EM4>Plusieurs listes de blueprints (\1)</EM4>", v)
            v = v.replace("(Repeat Only)", "(répétition seulement)").replace("Only)", "seulement)")
        if "<EM4>Pool " in v:
            v = re.sub(r"<EM4>Pool (\d+)</EM4>", r"<EM4>Liste \1</EM4>", v)
        out.append((k, v))
    return out


# --- Listes manquantes --------------------------------------------------------
# Les contrats « [BP]* » partagent leur texte entre plusieurs variantes : le pack n'y met
# pas la liste des plans. On la retrouve dans le catalogue (star-citizen.wiki).

def titres_anglais_depuis(lignes):
    return {k.removesuffix(",P"): v for k, v in lignes if re.search(r"title", k, re.I)}


def charger_titres_anglais():
    """Copie mise a jour par « Mettre a jour la traduction », sinon celle livree avec l'app."""
    for chemin in (os.path.join(DOSSIER, FICHIER_TITRES), chemins.fichier_donnees(FICHIER_TITRES)):
        try:
            with open(chemin, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            continue
    return {}


def cles_titre(cle_desc):
    """Cles possibles du titre d'une description (Desc -> Title, desc -> title, avec ou sans ,P)."""
    out = []
    for a, b in (("Desc", "Title"), ("desc", "title"), ("DESC", "TITLE"), ("Description", "Title"), ("description", "title")):
        if a in cle_desc:
            c = cle_desc.replace(a, b)
            out += [c, c.removesuffix(",P"), c.removesuffix(",P") + ",P"]
    return out


def cles_desc(cle_titre):
    out = []
    for a, b in (("Title", "Desc"), ("title", "desc"), ("TITLE", "DESC")):
        if a in cle_titre:
            c = cle_titre.replace(a, b)
            out += [c, c.removesuffix(",P"), c.removesuffix(",P") + ",P"]
    return out


def _propre(texte):
    return re.sub(r"\s+", " ", (texte or "").replace("\u2019", "'")).strip()


def _gabarit(titre_en):
    texte = re.sub(r"</?EM\d*>", "", titre_en)
    texte = re.sub(r"(\s*\[[^\]]*\]\*?)+\s*$", "", texte)  # marques du pack en fin de titre
    parties = re.split(r"~mission\([^)]*\)", _propre(texte))
    if not "".join(parties).strip():
        return None  # titre entierement variable : impossible a relier
    return re.compile("^" + ".+?".join(re.escape(p) for p in parties) + "$", re.I)


def _mots(texte):
    return [m.lower() for m in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", texte)]


def _proximite(cle, debug):
    """Mots communs entre la cle du texte et le nom technique de la variante (fautes tolerees)."""
    a, b = _mots(cle), _mots(debug)
    return sum(1 for m in a if len(m) > 2 and any(difflib.SequenceMatcher(None, m, n).ratio() >= 0.85 for n in b))


def _systemes(debug, mission):
    s = [x for x in mission.get("s") or [] if x]
    return s or [x for x in SYSTEMES if x.lower() in debug.lower()]


# --- Itineraires des transports ----------------------------------------------
# Le jeu remplit ~mission(Location|name) et ~mission(Destination|name) dans les titres
# (certains titres officiels s'en servent deja). On les ajoute en tete des titres de fret,
# destination d'abord, pour reperer d'un coup d'oeil ou va chaque contrat.
RE_FRET = re.compile(r"haulcargo|hauling", re.I)
# Couleurs : depart et arrivee en EM4 (comme les plans).
DEPART, ARRIVEE = "<EM4>~mission(Location|name)</EM4>", "<EM4>~mission(Destination|name)</EM4>"


def ajouter_itineraires(lignes):
    valeurs = dict(lignes)
    jetons = {}
    for k, v in lignes:
        if RE_FRET.search(k) and not re.search(r"title", k, re.I):
            jetons.setdefault(re.sub(r"_?(desc|description).*$", "", k, flags=re.I).lower(), set()).update(re.findall(r"~mission\((\w+)", v))
    ajouts = 0
    for k, titre in lignes:
        if not (RE_FRET.search(k) and re.search(r"title", k, re.I)) or "~mission(Destination" in titre or "~mission(Location" in titre:
            continue
        famille = re.sub(r"_?title.*$", "", k, flags=re.I).lower()
        tj = set().union(*[j for f, j in jetons.items() if f.startswith(famille)] or [set()])
        if re.search(r"LinearChain|RoundDelivery", k, re.I) or "intro" in k.lower() and not re.search(r"atob", k, re.I):
            continue
        if re.search(r"MultiToSingle", k, re.I) and "Destination" in tj:
            route = f"Vers {ARRIVEE}"
        elif re.search(r"SingleToMulti", k, re.I) and "Location" in tj:
            route = f"Depuis {DEPART}"
        elif {"Location", "Destination"} <= tj and not tj & {"SingleToMultiToken", "Location1", "Destination1"} and (re.search(r"atob", k, re.I) or "MultiToSingleToken" not in tj):
            route = f"Vers {ARRIVEE} (depuis {DEPART})"
        else:
            continue
        valeurs[k] = f"{route} | {titre.strip()}"
        ajouts += 1
    return [(k, valeurs[k]) for k, _ in lignes], ajouts


# --- Reputation gagnee -----------------------------------------------------------
def charger_reputation():
    for chemin in (os.path.join(DOSSIER, FICHIER_REPUTATION), chemins.fichier_donnees(FICHIER_REPUTATION)):
        try:
            with open(chemin, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            continue
    return {}


def reputation_depuis(missions):
    """Lignes de l'API missions -> contenu de FICHIER_REPUTATION."""
    return {m["debug_name"]: [m["title"], (m.get("faction") or {}).get("name"), m["reputation_amount"]]
            for m in missions if m.get("debug_name") and m.get("title") and m.get("reputation_amount")}


def ajouter_reputation(lignes, reputation, titres_en):
    """Ajoute « [N Rep] » en EM4 aux titres de mission qui ne l'ont pas encore."""
    if not reputation or not titres_en:
        return lignes, 0
    propres = [(d, _propre(v[0]), v[1], v[2]) for d, v in reputation.items()]
    ajouts, out = 0, []
    for k, titre in lignes:
        if not re.search(r"title", k, re.I) or "Rep]" in titre:
            out.append((k, titre)); continue
        ten = titres_en.get(k.removesuffix(",P"), "")
        gabarit = _gabarit(ten)
        fixe = re.sub(r"~mission\([^)]*\)", "", re.sub(r"<[^>]+>", "", ten))
        # Un titre presque entierement variable correspondrait a n'importe quelle mission.
        if not gabarit or len(re.findall(r"[A-Za-z]", fixe)) < 8:
            out.append((k, titre)); continue
        cands = [c for c in propres if gabarit.match(c[1])]
        if cands:
            prefixe = (re.match(r"[A-Za-z]+", k) or re.match("", "")).group(0).lower()[:5]
            cands = [c for c in cands if re.sub(r"[^a-z]", "", (c[2] or "").lower())[:5] == prefixe] or cands
            meilleur = max(_proximite(k, c[0]) for c in cands)
            valeurs = sorted({c[3] for c in cands if _proximite(k, c[0]) == meilleur})
        else:
            valeurs = []
        if not valeurs or len(valeurs) > 3:
            out.append((k, titre)); continue
        marque = "[" + "/".join(str(v) for v in valeurs) + " Rep]"
        fin = re.search(r"<EM4>((?:\s*\[[^\]]*\]\*?)+)\s*</EM4>\s*$", titre)
        if fin:  # marques du pack en fin de titre ([BP]...) : la reputation passe devant
            titre = titre[:fin.start(1)] + marque + " " + fin.group(1).lstrip() + titre[fin.end(1):]
        else:
            titre = titre.rstrip() + f" <EM4>{marque}</EM4>"
        out.append((k, titre))
        ajouts += 1
    return out, ajouts


def completer_listes(lignes, catalogue, titres_en):
    """Ajoute « Blueprints possibles » aux descriptions des contrats [BP] qui n'en ont pas."""
    if not titres_en or not catalogue.get("missions"):
        return lignes, 0
    valeurs = dict(lignes)
    missions = catalogue["missions"]
    par_mission = {}
    for bp in catalogue.get("blueprints", []):
        for debug, _ in bp.get("m", []):
            par_mission.setdefault(debug, []).append(bp["n"])
    ajouts = 0
    for cle_t, titre in lignes:
        if "[BP" not in titre or not re.search(r"title", cle_t, re.I):
            continue
        cle_d = next((c for c in cles_desc(cle_t) if c in valeurs and c != cle_t), None)
        if not cle_d or RE_DEBUT.search(valeurs[cle_d]):
            continue
        gabarit = _gabarit(titres_en.get(cle_t.removesuffix(",P"), ""))
        if not gabarit:
            continue
        prefixe = re.match(r"[A-Za-z]+", cle_t).group(0).lower()[:5]
        cands = [(d, m) for d, m in missions.items()
                 if re.sub(r"[^a-z]", "", (m.get("f") or "").lower())[:5] == prefixe and gabarit.match(_propre(m.get("t")))]
        rep = re.search(r"\[(\d+) Rep\]", titre)
        if rep:
            cands = [(d, m) for d, m in cands if m.get("x") == int(rep.group(1))] or cands
        cands = [(d, m) for d, m in cands if par_mission.get(d)]
        if not cands:
            continue
        meilleur = max(_proximite(cle_t, d) for d, _ in cands)
        cands = [(d, m) for d, m in cands if _proximite(cle_t, d) == meilleur]
        # Variantes qui donnent les memes plans : regroupees, avec leurs systemes.
        groupes = {}
        for d, m in sorted(cands):
            noms = tuple(sorted(set(par_mission[d]), key=str.casefold))
            groupes.setdefault(noms, set()).update(_systemes(d, m))
        texte = [DEBUT_LISTE + " (selon star-citizen.wiki)"]
        for noms, systemes in groupes.items():
            if len(groupes) > 1:
                texte.append("<EM4>" + (", ".join(s for s in SYSTEMES if s in systemes) or "Autre variante") + "</EM4>")
            texte += ["- " + n for n in noms]
        desc = valeurs[cle_d]
        bloc = NL.join(texte)
        if FIN_LISTE in desc:
            avant, sep, apres = desc.partition(NL + NL + FIN_LISTE)
            valeurs[cle_d] = avant + NL + NL + bloc + sep + apres if sep else desc.replace(FIN_LISTE, bloc + NL + NL + FIN_LISTE, 1)
        else:
            valeurs[cle_d] = desc + NL + NL + bloc
        ajouts += 1
    return [(k, valeurs[k]) for k, _ in lignes], ajouts


# --- Marquage ---------------------------------------------------------------

def norm(t):
    t = re.sub(r"^\[[^\]]*\]\s*", "", t or "").replace("\u2019", "'")
    return re.sub(r"\s+", " ", t).strip().casefold()


def variantes(t):
    n = norm(t)
    sans = re.sub(r"\s*\([^()]*\)$", "", n)
    formes = {n, sans, re.sub(r"\s+base$", "", sans), re.sub(r"[()]", "", n).replace("  ", " ")}
    return {f.strip() for f in formes if f.strip()}


def marquer(lignes, noms_obtenus):
    valeurs = dict(lignes)
    titres = {}
    stats = {"missions": 0, "marques": 0, "completes": 0}
    for k, v in lignes:
        debut = RE_DEBUT.search(v)
        if not debut:
            continue
        entete = debut.group(0)
        avant, reste = v[:debut.start()], v[debut.end():]
        liste, sep, apres = reste.partition(FIN_LISTE)
        parts = liste.split(NL)
        total = acquis = 0
        for i, p in enumerate(parts):
            if p.startswith("- "):
                total += 1
                nom = p[2:].strip()
                if variantes(nom) & noms_obtenus:
                    acquis += 1
                    parts[i] = "- " + MARQUE.format(nom=nom)
        stats["missions"] += 1
        stats["marques"] += acquis
        if acquis:
            valeurs[k] = avant + entete + NL.join(parts) + sep + apres
        if total:
            etiquette = "BP acquis" if acquis == total else f"BP {acquis}/{total}"
            stats["completes"] += acquis == total
            for t in cles_titre(k):
                if t in valeurs and "[BP]" in valeurs[t]:
                    titres[t] = etiquette
    for t, etiquette in titres.items():
        valeurs[t] = valeurs[t].replace("[BP]", f"[{etiquette}]", 1)
    return [(k, valeurs[k]) for k, _ in lignes], stats


# --- Service ----------------------------------------------------------------

class Traduction:
    def __init__(self, app):
        self.app = app
        self.verrou = threading.Lock()
        self.etat = {"en_cours": False, "texte": "", "erreur": "", "attente": [], "fait": "", "pct": None}
        self.dernier = None
        self.reprendre_bases()

    def reprendre_bases(self):
        for canal in CANAUX:
            ancien = os.path.join(ANCIENNES_BASES, ANCIENS_NOMS[canal])
            if not os.path.isfile(base(canal)) and os.path.isfile(ancien):
                os.makedirs(DOSSIER, exist_ok=True)
                shutil.copyfile(ancien, base(canal))

    def resume(self):
        bases = {c: os.path.isfile(base(c)) for c in CANAUX}
        dates = {c: datetime.fromtimestamp(os.path.getmtime(base(c))).strftime("%d/%m %H:%M")
                 for c in CANAUX if bases[c]}
        return {**self.etat, "bases": bases, "dates": dates}

    def noms_obtenus(self, progres):
        """Meme regle que l'onglet Plans : journal, plans de depart, SCMDB, puis coches manuelles."""
        catalogue = self.app.catalog.get("blueprints", [])
        obtenus = set(progres["owned"]) | {b["k"] for b in catalogue if b.get("d")}
        obtenus |= set((progres.get("scmdb") or {}).get("blueprints", []))
        for cle, valeur in progres["manual"].items():
            (obtenus.add if valeur else obtenus.discard)(cle)
        noms = set()
        for b in catalogue:
            if b["k"] in obtenus:
                noms |= variantes(b["n"])
        return obtenus, noms

    def appliquer(self, progres, forcer=False):
        """Marque et installe. Sans changement des plans obtenus, ne fait rien sauf si force."""
        obtenus, noms = self.noms_obtenus(progres)
        empreinte = frozenset(obtenus)
        if not forcer and empreinte == self.dernier and not self.etat["attente"]:
            return
        ouvert = jeu_ouvert()
        attente, bilan, installes = [], [], []
        for canal in CANAUX:
            if not os.path.isfile(base(canal)) or not os.path.isdir(dossier_jeu(canal)):
                continue
            if forcer or empreinte != self.dernier:
                lignes = traduire_libelles(lire_ini(base(canal)))
                lignes, routes = ajouter_itineraires(lignes)
                lignes, reps = ajouter_reputation(lignes, charger_reputation(), charger_titres_anglais())
                lignes, ajouts = completer_listes(lignes, self.app.catalog, charger_titres_anglais())
                lignes, stats = marquer(lignes, noms)
                stats["ajouts"] = ajouts
                stats["routes"] = routes
                stats["reps"] = reps
                ecrire_ini(prepare(canal), lignes)
                bilan.append(f"{canal} : {stats['marques']} plans marqués, {stats['completes']} missions complètes, "
                             f"{stats['ajouts']} listes ajoutées, {stats['routes']} itinéraires de transport, {stats['reps']} réputations ajoutées")
            if not os.path.isfile(prepare(canal)):
                continue
            if ouvert:
                attente.append(canal)
            else:
                shutil.copyfile(prepare(canal), os.path.join(dossier_jeu(canal), "global.ini"))
                installes.append(canal)
        self.dernier = empreinte
        self.etat["attente"] = attente
        if bilan:
            self.etat["fait"] = f"{datetime.now().strftime('%H:%M')} · {len(obtenus)} plans obtenus · " + " · ".join(bilan)
        if attente:
            self.etat["texte"] = "Jeu ouvert : installation au prochain arrêt du jeu."
        elif installes:
            self.etat["texte"] = f"Traduction installée ({', '.join(installes)})."

    def verifier(self, progres):
        """Appele a chaque relecture des journaux : nouveaux plans ou installation en attente."""
        if self.etat["en_cours"] or not self.verrou.acquire(blocking=False):
            return
        try:
            self.appliquer(progres)
        except Exception as exc:
            self.etat["erreur"] = str(exc)
        finally:
            self.verrou.release()

    def lancer(self, telecharger_packs):
        if self.etat["en_cours"]:
            return
        self.etat.update(en_cours=True, erreur="", texte="Démarrage", pct=0)

        def tache():
            with self.verrou:
                try:
                    if telecharger_packs:
                        self.mettre_a_jour_packs()
                    self.etat.update(texte="Marquage des plans obtenus", pct=80 if telecharger_packs else 20)
                    self.appliquer(self.app.refresh(), forcer=True)
                    self.etat["pct"] = 100
                except Exception as exc:
                    self.etat["erreur"] = str(exc)
                    self.etat["texte"] = ""
                finally:
                    self.etat["en_cours"] = False

        threading.Thread(target=tache, daemon=True).start()

    def mettre_a_jour_packs(self):
        # LIVE : pack enrichi (grades, réputation, blueprints), libellés traduits.
        self.etat["texte"] = "Téléchargement de la traduction LIVE"
        live = telecharger(SOURCES["LIVE"], lambda f: self.etat.update(pct=round(50 * f, 1)))
        # Titres anglais du jeu, pour relier les contrats [BP]* au catalogue. Facultatif.
        self.etat.update(texte="Téléchargement des titres anglais", pct=50)
        try:
            anglais = telecharger(SOURCE_ANGLAIS, lambda f: self.etat.update(pct=round(50 + 10 * f, 1)))
            os.makedirs(DOSSIER, exist_ok=True)
            with open(os.path.join(DOSSIER, FICHIER_TITRES), "w", encoding="utf-8") as f:
                json.dump(titres_anglais_depuis(anglais), f, ensure_ascii=False)
        except Exception as exc:
            self.etat["fait"] = f"Titres anglais non mis à jour : {exc}"
        try:
            self.etat["texte"] = "Téléchargement de la réputation des missions"
            missions = plans.api_pages("missions", lambda p, n: self.etat.update(pct=round(60 + 2 * p / n, 1)))
            with open(os.path.join(DOSSIER, FICHIER_REPUTATION), "w", encoding="utf-8") as f:
                json.dump(reputation_depuis(missions), f, ensure_ascii=False, separators=(",", ":"))
        except Exception as exc:
            self.etat["fait"] = f"Réputation des missions non mise à jour : {exc}"
        self.etat.update(texte="Traduction des libellés", pct=62)
        live = traduire_libelles(live)
        self.etat["pct"] = 66
        ecrire_ini(base("LIVE"), live)
        self.etat["pct"] = 70
        # PTU : on garde la base actuelle et on ajoute les textes qu'elle n'a pas encore.
        if "PTU" in CANAUX and (os.path.isdir(dossier_jeu("PTU")) or os.path.isdir(os.path.join(JEU, "PTU"))):
            self.etat["texte"] = "Téléchargement de la traduction PTU"
            ptu = telecharger(SOURCES["PTU"], lambda f: self.etat.update(pct=round(70 + 8 * f, 1)))
            actuel = lire_ini(base("PTU")) if os.path.isfile(base("PTU")) else []
            # Une meme cle peut porter ou non le suffixe ",P" selon le build.
            connus = {k.removesuffix(",P") for k, _ in actuel}
            enrichi = dict(live)
            ajouts = [(k, enrichi.get(k, v)) for k, v in ptu if k.removesuffix(",P") not in connus]
            self.etat["fait"] = f"PTU : {len(ajouts)} textes ajoutés"
            ecrire_ini(base("PTU"), actuel + ajouts)
            os.makedirs(dossier_jeu("PTU"), exist_ok=True)
        self.dernier = None
