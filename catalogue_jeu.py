"""Catalogue des plans lu dans les fichiers du jeu (Data.p4k, lecture seule).

Le site des plans met parfois des semaines a suivre un patch. StarBreaker (outil communautaire,
a installer soi-meme, voir modeles_vaisseaux.py) lit la base du jeu installe : plans, recettes,
missions qui les donnent et rangs demandes. Le resultat a le meme format que plans.build_catalog ;
les photos et les liens, absents du jeu, sont repris du catalogue du site.
"""
import json
import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

# Sans fenetre et en priorite basse : le jeu peut tourner en meme temps.
DRAPEAUX = 0x08000000 | 0x00004000
DELAI_S = 300
OBJET = "EntityClassDefinition.Components[SAttachableComponentParams].AttachDef."
REQUETES = {
    "plans": "CraftingBlueprintRecord", "listes": "BlueprintPoolRecord", "contrats": "ContractGenerator",
    "modeles": "ContractTemplate", "factions": "FactionReputation", "echelles": "SReputationScopeParams",
    "rangs": "SReputationStandingParams", "montants": "SReputationRewardAmount", "lieux": "MissionLocality",
    "global": "CraftingGlobalParams", "ressources": "ResourceTypeDatabase", "noms": OBJET + "Localization.Name", "types": OBJET + "Type",
}
SYSTEMES = ("Stanton", "Pyro", "Nyx")
INI = "Data/Localization/english/global.ini"


# --- Lecture ------------------------------------------------------------------

def lancer(starbreaker, *arguments):
    """Sortie standard de StarBreaker. Leve RuntimeError en cas d'echec."""
    r = subprocess.run([str(starbreaker), *map(str, arguments)], capture_output=True, timeout=DELAI_S,
                       creationflags=DRAPEAUX)
    if r.returncode:
        raise RuntimeError("StarBreaker : " + r.stderr.decode("utf-8", "replace").strip()[-200:])
    return r.stdout.decode("utf-8", "replace")


def lire_fiches(texte):
    """La sortie est une suite d'objets JSON : rend {nom de fichier en minuscules: (nom, valeur)}."""
    decodeur, i, fiches = json.JSONDecoder(), 0, {}
    while True:
        while i < len(texte) and texte[i].isspace():
            i += 1
        if i >= len(texte):
            return fiches
        fiche, i = decodeur.raw_decode(texte, i)
        nom = fiche["_RecordName_"].split(".", 1)[1]
        fiches[nom.lower()] = (nom, fiche["_RecordValue_"])


def lire_colonnes(texte):
    """« EntityClassDefinition.X<tab>valeur » -> {x: valeur}."""
    lignes = (l.rstrip("\r").split("\t", 1) for l in texte.split("\n") if "\t" in l)
    return {nom.split(".", 1)[-1].lower(): valeur for nom, valeur in lignes}


def lire_textes(octets):
    textes = {}
    for ligne in octets.decode("utf-8-sig", "replace").splitlines():
        cle, egal, valeur = ligne.partition("=")
        if egal:
            textes[cle.split(",", 1)[0].strip().lower()] = valeur.strip()
    return textes


def jeu_lisible(starbreaker, dossier_jeu):
    """(starbreaker, Data.p4k, version) si les fichiers du jeu peuvent etre lus, sinon None."""
    p4k = Path(dossier_jeu or "") / "Data.p4k"
    if not starbreaker or not dossier_jeu or not p4k.is_file():
        return None
    try:
        fiche = json.loads((Path(dossier_jeu) / "build_manifest.id").read_text(encoding="utf-8"))["Data"]
    except (OSError, ValueError, KeyError):
        return None
    numero = re.search(r"\d+\.\d+\.\d+", str(fiche.get("Branch", "")))
    if not numero or not fiche.get("RequestedP4ChangeNum"):
        return None
    return starbreaker, str(p4k), f"{numero.group(0)}-LIVE.{fiche['RequestedP4ChangeNum']}"


def lire_jeu(starbreaker, p4k, progress=lambda texte, pct=None: None):
    donnees, faits = {}, [0]

    def requete(element):
        cle, chemin = element
        texte = lancer(starbreaker, "dcb", "query", chemin, "--p4k", p4k)
        faits[0] += 1
        progress(f"Lecture des fichiers du jeu : {faits[0]}/{len(REQUETES) + 1}", 90 * faits[0] / (len(REQUETES) + 1))
        return cle, (lire_colonnes if cle in ("noms", "types") else lire_fiches)(texte)

    progress("Lecture des fichiers du jeu", 0)
    with ThreadPoolExecutor(max_workers=3) as pool:
        donnees.update(pool.map(requete, REQUETES.items()))
    with tempfile.TemporaryDirectory() as dossier:
        lancer(starbreaker, "p4k", "extract", "--p4k", p4k, "--output", dossier, "--filter", INI)
        trouve = next(Path(dossier).rglob("global.ini"), None)
        if not trouve:
            raise RuntimeError("textes du jeu introuvables dans Data.p4k")
        donnees["textes"] = lire_textes(trouve.read_bytes())
    return donnees


# --- Construction ---------------------------------------------------------------

def fichier(lien):
    """« file://./../x/y/nom.json » ou reference a une fiche -> « nom »."""
    if isinstance(lien, dict):
        return str(lien.get("_RecordName_", "")).split(".", 1)[-1].lower()
    return re.sub(r"\.json$", "", str(lien or "").rsplit("/", 1)[-1]).lower()


def parcourir(objet, genre):
    """Tous les sous-objets d'un type donne, dans l'ordre."""
    if isinstance(objet, dict):
        if objet.get("_Type_") == genre:
            yield objet
        for valeur in objet.values():
            yield from parcourir(valeur, genre)
    elif isinstance(objet, list):
        for valeur in objet:
            yield from parcourir(valeur, genre)


class Constructeur:
    def __init__(self, donnees, ancien):
        self.d = donnees
        self.anciens = {b["k"].lower(): b for b in ancien.get("blueprints", [])}
        self.anciennes_missions = ancien.get("missions", {})
        self.factions, self.masquees = {}, 0
        self.ressources = {}
        self.lire_ressources([f for _, f in donnees["ressources"].values()])

    def lire_ressources(self, noeud):
        if isinstance(noeud, dict):
            if noeud.get("_Type_") == "ResourceType" and noeud.get("displayName"):
                self.ressources[fichier(noeud)] = self.texte(noeud["displayName"])
            for valeur in noeud.values():
                self.lire_ressources(valeur)
        elif isinstance(noeud, list):
            for valeur in noeud:
                self.lire_ressources(valeur)

    def valeur(self, table, lien):
        return self.d[table].get(fichier(lien), ("", {}))[1]

    def texte(self, cle):
        cle = str(cle or "")
        trouve = self.d["textes"].get(cle[1:].lower(), "") if cle.startswith("@") else cle
        return re.sub(r"</?EM\d>", "", trouve).replace("~mission(", "[").replace("\\n", " ").strip()

    def titre(self, cle):
        # « ~mission(TargetName|Last) » -> « [TargetName] », comme sur le site.
        brut = self.d["textes"].get(str(cle or "")[1:].lower(), "")
        return re.sub(r"</?EM\d>", "", re.sub(r"~mission\(([^)|]*)[^)]*\)", r"[\1]", brut)).strip()

    def nom_objet(self, classe):
        return self.texte(self.d["noms"].get(classe)) if classe in self.d["noms"] else ""

    def recette(self, plan):
        lignes = {}  # un meme ingredient peut servir a plusieurs pieces : on additionne
        for palier in (plan.get("tiers") or [])[:1]:
            couts = palier["recipe"]["costs"]
            for cout in self.couts(couts.get("mandatoryCost")):
                if cout["_Type_"] == "CraftingCost_Resource":
                    nom = fichier(cout["resource"])
                    cle, quantite = (self.ressources.get(nom) or nom.title(), "scu"), cout["quantity"].get("standardCargoUnits")
                else:
                    classe = fichier(cout["entityClass"])
                    cle, quantite = (self.nom_objet(classe) or classe, ""), cout.get("quantity")
                lignes[cle] = round(lignes.get(cle, 0) + (quantite or 0), 5)
        return [[nom, quantite, unite] for (nom, unite), quantite in lignes.items()]

    def couts(self, noeud):
        if isinstance(noeud, dict):
            if noeud.get("_Type_") in ("CraftingCost_Resource", "CraftingCost_Item"):
                yield noeud
            for option in noeud.get("options") or []:
                yield from self.couts(option)

    def duree(self, plan):
        for palier in (plan.get("tiers") or [])[:1]:
            t = palier["recipe"]["costs"].get("craftTime") or {}
            return round(t.get("days", 0) * 86400 + t.get("hours", 0) * 3600 + t.get("minutes", 0) * 60 + t.get("seconds", 0))
        return 0

    def faction(self, lien, lien_echelle):
        """Nom de la faction ; retient au passage ses rangs."""
        fiche = self.valeur("factions", lien)
        nom = self.texte(fiche.get("displayName")) if fiche else ""
        # Une faction peut avoir deux echelles : celle de reputation generale passe en premier.
        if nom and (nom not in self.factions or fichier(lien_echelle) == "factionreputationscope"):
            echelle = self.valeur("echelles", lien_echelle)
            rangs = [self.valeur("rangs", r) for r in (echelle.get("standingMap") or {}).get("standings") or []]
            self.factions[nom] = [[self.texte(r.get("displayName")) or r.get("name", ""), r.get("minReputation", 0)]
                                  for r in rangs if r]
        return nom

    def systemes(self, *noeuds):
        trouves = set()
        for noeud in noeuds:
            for condition in parcourir(noeud, "ContractPrerequisite_Locality"):
                nom = fichier(condition.get("localityAvailable"))
                endroits = " ".join([nom] + [str(x) for x in self.valeur("lieux", nom).get("availableLocations") or []]).lower()
                trouves |= {s for s in SYSTEMES if s.lower() in endroits}
        return sorted(trouves)

    def illegale(self, contrat, generateur):
        for source in (contrat.get("paramOverrides"), generateur.get("contractParams")):
            for p in (source or {}).get("boolParamOverrides") or []:
                if p.get("param") == "Illegal":
                    return bool(p.get("value"))
        return any(m.get("illegal") for m in self.illegales_du_modele(contrat))

    def illegales_du_modele(self, contrat):
        def chercher(noeud):
            if isinstance(noeud, dict):
                if "illegal" in noeud:
                    yield noeud
                for v in noeud.values():
                    yield from chercher(v)
            elif isinstance(noeud, list):
                for v in noeud:
                    yield from chercher(v)
        return chercher(self.valeur("modeles", contrat.get("template")))

    def mission(self, contrat, generateur):
        def parametre(nom):
            for source in (contrat.get("paramOverrides"), generateur.get("contractParams")):
                for p in (source or {}).get("stringParamOverrides") or []:
                    if p.get("param") == nom:
                        return p.get("value")
            return ""

        gains = []
        for gain in parcourir(contrat.get("contractResults"), "SReputationAmountParams"):
            gains.append((self.valeur("montants", gain.get("reward")).get("reputationAmount") or 0, gain))
        lien, echelle = generateur.get("factionReputation"), generateur.get("reputationScope")
        if not lien and gains:
            # Panneaux de guilde : la faction est celle du gain qui n'est pas la guilde elle-meme.
            gain = next((g for _, g in gains if "guild" not in fichier(g.get("factionReputation"))), gains[0][1])
            lien, echelle = gain.get("factionReputation"), gain.get("reputationScope")
        rang = self.valeur("rangs", contrat.get("minStanding"))
        prealables = [contrat.get("additionalPrerequisites"), (generateur.get("defaultAvailability") or {}).get("prerequisites")]
        etapes = [t for p in prealables for c in parcourir(p, "ContractPrerequisite_CompletedContractTags")
                  for t in (c.get("requiredCompletedContractTags") or {}).get("tags") or []]
        debug = contrat.get("debugName") or contrat.get("id")
        ancienne = self.anciennes_missions.get(debug, {})
        titre = self.titre(parametre("Title"))
        if not titre or ("[" in titre and ancienne.get("t")):  # le site connait parfois la valeur du champ variable
            titre = ancienne.get("t") or titre or debug
        return {
            "t": titre,
            "f": self.faction(lien, echelle) or ancienne.get("f", ""),
            "r": rang.get("minReputation") if rang else None,
            "rn": self.texte(rang.get("displayName")) if rang else "",
            "x": max([m for m, _ in gains], default=0),
            "s": self.systemes(*prealables, contrat.get("subContracts")),
            "u": ancienne.get("u", ""),
            "i": self.illegale(contrat, generateur),
            "p": bool(etapes),
            "ok": True,
        }

    def missions(self):
        """Rend les missions utiles et {plan: [[mission, chance]]}."""
        missions, par_plan = {}, {}
        for _, fiche in self.d["contrats"].values():
            for generateur in fiche.get("generators") or []:
                for cle in ("contracts", "introContracts"):
                    for contrat in generateur.get(cle) or []:
                        recompenses = list(parcourir(contrat.get("contractResults"), "BlueprintRewards"))
                        if not recompenses:
                            continue
                        if any(x.get("notForRelease") or x.get("workInProgress") for x in (contrat, generateur)):
                            self.masquees += 1
                            continue
                        mission = self.mission(contrat, generateur)
                        # Des contrats differents (rang, systeme) portent parfois le meme nom technique.
                        base = debug = contrat.get("debugName") or contrat.get("id")
                        numero = 1
                        while missions.get(debug, mission) != mission:
                            numero += 1
                            debug = f"{base}#{numero}"
                        missions[debug] = mission
                        for recompense in recompenses:
                            for lot in self.valeur("listes", recompense.get("blueprintPool")).get("blueprintRewards") or []:
                                liens = par_plan.setdefault(fichier(lot.get("blueprintRecord")), {})
                                liens[debug] = max(liens.get(debug, 0), round(recompense.get("chance") or 0, 4))
        return missions, par_plan

    def construire(self, version):
        missions, par_plan = self.missions()
        defaut = self.plans_par_defaut()
        plans = []
        for cle, (nom, fiche) in self.d["plans"].items():
            plan = fiche.get("blueprint") or {}
            classe = fichier((plan.get("processSpecificData") or {}).get("entityClass"))
            if not classe:
                continue  # recette generique, sans objet produit
            ancien = self.anciens.get(cle, {})
            plans.append({
                "k": ancien.get("k") or nom,
                "n": self.nom_objet(classe) or ancien.get("n") or classe,
                "c": ancien.get("c") or classe,
                "t": self.d["types"].get(classe) or ancien.get("t") or "",
                "d": cle in defaut,
                "w": ancien.get("w", ""),
                "p": ancien.get("p", ""),
                "m": [[debug, chance] for debug, chance in par_plan.get(cle, {}).items()],
                "i": self.recette(plan),
                "ct": self.duree(plan),
            })
        return {
            "version": version,
            "fetched": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "origine": "jeu",
            "hidden_edges": self.masquees,
            "factions": self.factions,
            "missions": missions,
            "blueprints": plans,
        }

    def plans_par_defaut(self):
        trouves = set()

        def chercher(noeud):
            if isinstance(noeud, dict):
                for valeur in noeud.values():
                    chercher(valeur)
            elif isinstance(noeud, list):
                for valeur in noeud:
                    chercher(valeur)
            elif isinstance(noeud, str) and "/blueprints/" in noeud:
                trouves.add(fichier(noeud))
        chercher([fiche for _, fiche in self.d["global"].values()])
        return trouves
