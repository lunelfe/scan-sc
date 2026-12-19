"""Partie Plans de Scan SC : suivi local des plans de fabrication de Star Citizen.

Lit uniquement les journaux du jeu (Game.log et logbackups) et le catalogue
public de l'API star-citizen.wiki. Rien n'est envoye nulle part : le serveur
n'ecoute que sur 127.0.0.1.
"""
import json
import os
import re
import string
import sys
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import catalogue_jeu

FROZEN = getattr(sys, "frozen", False)
ROOT = os.path.dirname(sys.executable if FROZEN else os.path.abspath(__file__))
RESOURCES = getattr(sys, "_MEIPASS", ROOT)


def choose_data_dir(root, frozen, local_appdata):
    """Un dossier data a cote du .exe est prioritaire : c'est une copie portable.
    Sinon, l'app installee garde ses donnees hors de son dossier d'installation."""
    beside = os.path.join(root, "data")
    if not frozen or os.path.isdir(beside) or not local_appdata:
        return beside
    return os.path.join(local_appdata, "Scan SC", "data")


DATA_DIR = choose_data_dir(ROOT, FROZEN, os.environ.get("LOCALAPPDATA"))
CATALOG_PATH = os.path.join(DATA_DIR, "catalog.json")
BUNDLED_CATALOG_PATH = os.path.join(RESOURCES, "catalog.json")
# Seuils de la 4.10, pour convertir les rangs saisis avant la 5.0 quand l'ancien catalogue n'est plus la.
ANCIENS_RANGS_PATH = os.path.join(RESOURCES, "rangs_4.10.json")
STATE_PATH = os.path.join(DATA_DIR, "state.json")
SCAN_CACHE_PATH = os.path.join(DATA_DIR, "scan_cache.json")
UI_PATH = os.path.join(RESOURCES, "ui.html")
OVERLAY_PATH = os.path.join(RESOURCES, "overlay.html")
OVERLAY_TEL_PATH = os.path.join(RESOURCES, "overlay_telemetrie.html")
CORPS_PATH = os.path.join(RESOURCES, "corps.webp")
CORPS3D_PATH = os.path.join(RESOURCES, "corps3d.js")
FLAG_PATH = os.path.join(RESOURCES, "drapeau.png")

API = "https://api.star-citizen.wiki/api/"
USER_AGENT = "sc-plans/1.0 (outil personnel)"
MAX_BODY_BYTES = 20 * 1024 * 1024
MAX_RAW_BYTES = 64 * 1024 * 1024
SOURCE_INTERVALLE = 3600  # secondes entre deux lectures de la version du site
SECONDE_ECHELLE = " (2e échelle)"  # comme trackOf() dans ui.html
CATALOG_SCHEMA = 3  # 2 : ajout des photos ; 3 : ajout des recettes
INI_KEY = "crafting_hud_notification_received_blueprint"
# Le pack de langue peut changer : ces textes restent reconnus dans tous les cas.
KNOWN_PREFIXES = ["Received Blueprint", "Plan de fabrication reçu"]
GRADE_SUFFIX = re.compile(r"\s*\([^()]*\s[A-D]\)$", re.I)
# Balises du texte (<EM4>...) et marques ajoutees par les packs ([BP], [800 Rep]) : jamais dans le nom.
BALISES = re.compile(r"</?EM\d*>|\[[^\]]*\]", re.I)
# Mots qui disent le type d'arme et changent d'un pack a l'autre : ils ne distinguent pas un objet.
MOTS_GENERIQUES = {
    "fusil", "precision", "sniper", "pompe", "smg", "energie", "pistolet", "mitraillette", "carabine",
    "rifle", "pistol", "shotgun", "lmg", "mitrailleuse", "legere", "lourde", "assaut", "assault",
    "de", "du", "des", "a", "la", "le", "les", "d", "l", "au", "en",
    "cap", "cart", "cartouches", "capacite",
}
MOTS_ACCESSOIRE = {"chargeur", "batterie", "magazine", "battery", "mag"}
BRACKET_PREFIX = re.compile(r"^\[[^\]]*\]\s*")

# Noms francais des ressources de fabrication ; un nom absent reste en anglais.
RESOURCE_NAMES_FR = {
    "Aluminum": "Aluminium", "Beryl": "Béryl", "Copper": "Cuivre", "Corundum": "Corindon", "Gold": "Or",
    "Hephaestanite": "Héphaestanite", "Iron": "Fer", "Pressurized Ice": "Glace pressurisée",
    "Saldynium (Ore)": "Saldynium (minerai)", "Silicon": "Silicium", "Tin": "Étain", "Titanium": "Titane",
    "Tungsten": "Tungstène", "Yormandi Eye": "Œil de Yormandi",
}
CRAFT_LISTS = ("ressources", "objets")

# Ordre d'affichage : (categorie, sous-categories).
CATEGORY_ORDER = [
    ["Armes", ["Pistolets", "Pistolets-mitrailleurs", "Fusils", "Fusils à pompe", "Fusils de précision", "Mitrailleuses", "Arbalètes", "Chargeurs", "Accessoires", "Autres armes"]],
    ["Armes de vaisseau", ["Canons", "Répéteurs", "Gatlings", "Canons à dispersion", "Autres armes de vaisseau"]],
    ["Armures", ["Casques", "Plastrons", "Brassards", "Jambières", "Sacs à dos", "Combinaisons", "Vêtements"]],
    ["Boucliers", []],
    ["Refroidisseurs", []],
    ["Générateurs", []],
    ["Radars", []],
    ["Moteurs quantiques", []],
    ["Minage", ["Lasers de minage", "Modules de minage", "Gadgets de minage", "Conteneurs de minerai"]],
    ["Recyclage et traction", ["Modules de recyclage", "Rayons tracteurs"]],
    ["Autres", ["Colliers d'amarrage", "Divers"]],
]
CATEGORY_BY_TYPE = {
    "Char_Armor_Helmet": ("Armures", "Casques"), "Char_Armor_Torso": ("Armures", "Plastrons"),
    "Char_Armor_Arms": ("Armures", "Brassards"), "Char_Armor_Legs": ("Armures", "Jambières"),
    "Char_Armor_Backpack": ("Armures", "Sacs à dos"), "Char_Armor_Undersuit": ("Armures", "Combinaisons"),
    "WeaponAttachment": ("Armes", "Chargeurs"), "Shield": ("Boucliers", ""), "Cooler": ("Refroidisseurs", ""),
    "PowerPlant": ("Générateurs", ""), "Radar": ("Radars", ""), "QuantumDrive": ("Moteurs quantiques", ""),
    "WeaponMining": ("Minage", "Lasers de minage"), "MiningModifier": ("Minage", "Modules de minage"),
    "Container": ("Minage", "Conteneurs de minerai"), "SalvageModifier": ("Recyclage et traction", "Modules de recyclage"),
    "SalvageHead": ("Recyclage et traction", "Rayons tracteurs"), "TractorBeam": ("Recyclage et traction", "Rayons tracteurs"),
    "Gadget": ("Minage", "Gadgets de minage"), "DockingCollar": ("Autres", "Colliers d'amarrage"),
}
# L'API ne distingue pas les familles d'armes : elles se lisent dans le nom de classe.
PERSONAL_WEAPONS = [("sniper", "Fusils de précision"), ("smg", "Pistolets-mitrailleurs"), ("shotgun", "Fusils à pompe"),
                    ("lmg", "Mitrailleuses"), ("hmg", "Mitrailleuses"), ("crossbow", "Arbalètes"),
                    ("pistol", "Pistolets"), ("rifle", "Fusils")]
SHIP_WEAPONS = [("gatling", "Gatlings"), ("repeater", "Répéteurs"), ("scatter", "Canons à dispersion"), ("cannon", "Canons"), ("massdriver", "Canons")]


def categorize(item_type, item_class):
    """Renvoie (categorie, sous-categorie) pour un objet du catalogue."""
    name = (item_class or "").lower()
    if item_type == "WeaponAttachment" and re.search(r"_(optics|u?barrel)_", name):
        return "Armes", "Accessoires"
    if item_type == "WeaponPersonal" and "tractor" in name:
        return "Recyclage et traction", "Rayons tracteurs"
    if item_type == "WeaponPersonal":
        return "Armes", next((label for word, label in PERSONAL_WEAPONS if word in name), "Autres armes")
    if item_type == "WeaponGun":
        return "Armes de vaisseau", next((label for word, label in SHIP_WEAPONS if word in name), "Autres armes de vaisseau")
    if (item_type or "").startswith("Char_Clothing"):
        return "Armures", "Vêtements"
    return CATEGORY_BY_TYPE.get(item_type, ("Autres", "Divers"))


# --- Fichiers -------------------------------------------------------------

def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False)
    os.replace(tmp, path)


def find_live_dir():
    """Cherche le dossier LIVE aux emplacements d'installation habituels."""
    tails = [
        r"Program Files\Roberts Space Industries\StarCitizen\LIVE",
        r"Roberts Space Industries\StarCitizen\LIVE",
        r"Games\Roberts Space Industries\StarCitizen\LIVE",
    ]
    for drive in string.ascii_uppercase[2:10]:
        for tail in tails:
            path = f"{drive}:\\{tail}"
            if os.path.isdir(path):
                return path
    return None


# --- Localisation ---------------------------------------------------------

def read_ini(path):
    values = {}
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            for line in f:
                if "=" in line:
                    key, value = line.rstrip("\r\n").split("=", 1)
                    values[key.split(",")[0].lower()] = value
    except OSError:
        pass
    return values


def load_languages(live_dir):
    """Renvoie {langue: {cle: texte}} pour chaque pack installe."""
    base = os.path.join(live_dir or "", "data", "Localization")
    languages = {}
    if os.path.isdir(base):
        for name in os.listdir(base):
            values = read_ini(os.path.join(base, name, "global.ini"))
            if values:
                languages[name] = values
    return languages


def blueprint_prefixes(languages):
    prefixes = list(KNOWN_PREFIXES)
    for values in languages.values():
        text = values.get(INI_KEY, "")
        prefix = text.split("%s")[0].rstrip(" : ")
        if prefix and prefix not in prefixes:
            prefixes.append(prefix)
    return prefixes


def clean_label(text):
    return BRACKET_PREFIX.sub("", text or "").strip()


def norm(text):
    text = BALISES.sub("", clean_label(text)).replace("’", "'").casefold()
    return re.sub(r"\s+", " ", text).strip()


def signature(text):
    """Mots qui distinguent un objet, sans accents ni mots de type d'arme.

    Les noms francais changent d'un pack a l'autre (Fusil de precision Scalpel, Fusil sniper Scalpel) :
    on compare les noms propres et les nombres, et on garde a part chargeurs et batteries.
    """
    sans_accents = "".join(c for c in unicodedata.normalize("NFKD", norm(text)) if not unicodedata.combining(c))
    mots = re.findall(r"[a-z0-9]+", sans_accents)
    accessoire = any(m in MOTS_ACCESSOIRE for m in mots)
    distinctifs = frozenset(m for m in mots if m not in MOTS_GENERIQUES and m not in MOTS_ACCESSOIRE)
    return (accessoire, distinctifs) if distinctifs else None


def item_keys(item_class):
    c = item_class.lower()
    bare = c[:-7] if c.endswith("_scitem") else c
    return ["item_name" + c, "item_name_" + c, "item_name" + bare, "item_name_" + bare]


def localize(catalog, languages):
    """Calcule les noms francais du catalogue depuis le pack installe."""
    fr = next((v for k, v in languages.items() if k.startswith("french")), {})
    en = languages.get("english", {})
    names = {}
    for bp in catalog.get("blueprints", []):
        for key in item_keys(bp["c"]):
            if fr.get(key):
                names[bp["k"]] = clean_label(fr[key])
                break
    by_english = {}
    for key, value in en.items():
        by_english.setdefault(value, []).append(key)
    titles = {}
    for debug, mission in catalog.get("missions", {}).items():
        for key in by_english.get(mission["t"], []):
            if fr.get(key) and fr[key] != mission["t"]:
                titles[debug] = fr[key]
                break
    return names, titles


# --- Journaux -------------------------------------------------------------

def notification_regex(prefixes):
    alt = "|".join(re.escape(p) for p in prefixes)
    return re.compile(r'^<([^>]+)>.*Added notification "(?:' + alt + r')\s*:\s*(.*?)\s*:\s*" \[\d+\]')


def parse_log(path, pattern):
    """Renvoie {nom: premier horodatage} pour un fichier journal."""
    found = {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if "Added notification" not in line:
                continue
            match = pattern.search(line)
            if match and match.group(2) not in found:
                found[match.group(2)] = match.group(1)
    return found


def log_files(live_dir):
    files = []
    if live_dir:
        current = os.path.join(live_dir, "Game.log")
        if os.path.isfile(current):
            files.append(current)
        backups = os.path.join(live_dir, "logbackups")
        if os.path.isdir(backups):
            files += [os.path.join(backups, n) for n in os.listdir(backups) if n.endswith(".log")]
    return files


def scan(live_dir, prefixes, cache):
    """Met a jour le cache. Les entrees des journaux supprimes par le jeu restent."""
    signature = "|".join(sorted(prefixes))
    if cache.get("signature") != signature:
        cache = {"signature": signature, "files": {}}
    pattern = notification_regex(prefixes)
    changed = False
    for path in log_files(live_dir):
        name = os.path.basename(path)
        try:
            stat = os.stat(path)
            entry = cache["files"].get(name)
            if entry and entry["size"] == stat.st_size and entry["mtime"] == stat.st_mtime:
                continue
            found = parse_log(path, pattern)
        except OSError:
            continue
        cache["files"][name] = {"size": stat.st_size, "mtime": stat.st_mtime, "found": found}
        changed = True
    return cache, changed


def merge_found(cache):
    seen = {}
    for entry in cache.get("files", {}).values():
        for name, stamp in entry["found"].items():
            if name not in seen or stamp < seen[name]:
                seen[name] = stamp
    return seen


# --- Rapprochement avec le catalogue ---------------------------------------

def build_index(catalog, languages):
    index, words, signatures = {}, {}, {}
    packs = list(languages.values())
    for bp in catalog.get("blueprints", []):
        labels = {bp["n"]}
        for values in packs:
            for key in item_keys(bp["c"]):
                if values.get(key):
                    labels.add(values[key])
        for label in labels:
            if label:
                index.setdefault(norm(label), set()).add(bp["k"])
                sig = signature(label)
                if sig:
                    signatures.setdefault(sig, set()).add(bp["k"])
        for word in re.findall(r"[\w-]{4,}", norm(bp["n"])):
            words.setdefault(word, set()).add(norm(bp["n"]))
    words[None] = signatures  # signatures des noms, pour resolve()
    return index, words


def resolve(name, index, words):
    """Renvoie (cles, approximatif) pour un nom lu dans le journal."""
    key = norm(name)
    if key in index:
        return sorted(index[key]), False
    stripped = GRADE_SUFFIX.sub("", key)
    if stripped in index:
        return sorted(index[stripped]), False
    # Dernier recours : un mot qui n'existe que dans un seul nom du catalogue.
    candidates = {next(iter(words[w])) for w in re.findall(r"[\w-]{4,}", key) if len(words.get(w, ())) == 1}
    if len(candidates) == 1:
        candidate = candidates.pop()
        if candidate in index:
            return sorted(index[candidate]), True
    # Ancien nom francais : memes noms propres et nombres, meme sorte d'objet (arme ou chargeur).
    sig = signature(name)
    trouves = words.get(None, {}).get(sig, set()) if sig else set()
    if len(trouves) == 1:
        return sorted(trouves), True
    return [], False


# --- Import SCMDB ----------------------------------------------------------

def parse_scmdb(data):
    """Lit un export de suivi scmdb.net. Seules les entrees terminees sont gardees."""
    if not isinstance(data, dict):
        raise ValueError("Ce fichier n'est pas un export SCMDB.")
    blueprints, missions = data.get("blueprints"), data.get("missions")
    if not isinstance(blueprints, list) and not isinstance(missions, list):
        raise ValueError("Ce fichier n'est pas un export SCMDB : il ne contient ni plans ni missions.")

    def done(rows, field):
        rows = rows if isinstance(rows, list) else []
        values = (row.get(field) for row in rows if isinstance(row, dict) and row.get("completed") is True)
        return sorted({v for v in values if isinstance(v, str) and v})

    exported = data.get("exportedAt")
    return {
        "exported_at": exported if isinstance(exported, str) else "",
        "blueprints": done(blueprints, "tag"),
        "missions": done(missions, "name"),
    }


# --- Catalogue -------------------------------------------------------------

def api_get(url):
    last = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as res:
                return json.load(res)
        except Exception as exc:  # reseau instable : on reessaie avant d'abandonner
            last = exc
            time.sleep(1 + attempt * 2)
    raise RuntimeError(f"{url} : {last}")


def api_pages(endpoint, avance=lambda page, total: None):
    rows, page = [], 1
    while True:
        data = api_get(f"{API}{endpoint}?page%5Bsize%5D=200&page%5Bnumber%5D={page}")
        rows += data["data"]
        avance(page, data["meta"]["last_page"])
        if page >= data["meta"]["last_page"]:
            return rows
        page += 1


def version_en_ligne():
    """Version des plans que donnerait un telechargement maintenant."""
    rows = api_get(f"{API}blueprints?page%5Bsize%5D=1")["data"]
    return rows[0].get("game_version", "") if rows else ""


def numero_build(version):
    """« 5.0.0-LIVE.13468618 » -> 13468618 : il augmente a chaque version du jeu."""
    m = re.search(r"\.(\d+)$", version or "")
    return int(m.group(1)) if m else 0


def pistes(catalog):
    """Rangs de chaque echelle de reputation, {piste: {rang: seuil}}. Memes regles que prepare() dans ui.html."""
    factions = catalog.get("factions", {})
    trouvees = {nom: {r[0]: r[1] for r in rangs if r[1] >= 0} for nom, rangs in factions.items()}
    for m in catalog.get("missions", {}).values():
        if m.get("f") and m.get("r") is not None:
            connue = m["f"] not in factions or any(r[0] == m["rn"] for r in factions[m["f"]])
            trouvees.setdefault(m["f"] if connue else m["f"] + SECONDE_ECHELLE, {})[m["rn"]] = m["r"]
    return trouvees


def convertir_rangs(rangs, avant, apres):
    """Un patch peut changer les seuils : on garde le nom du rang choisi, pas son ancien nombre."""
    avant, apres, resultat = pistes(avant), pistes(apres), {}
    for piste, valeur in rangs.items():
        nom = next((n for n, seuil in avant.get(piste, {}).items() if seuil == valeur), None)
        faction = piste.removesuffix(SECONDE_ECHELLE)
        cible = next((p for p in (piste, faction, faction + SECONDE_ECHELLE) if nom in apres.get(p, {})), None)
        if cible:
            resultat[cible] = apres[cible][nom]
        else:
            resultat.setdefault(piste, valeur)
    return resultat


def build_catalog(progress=lambda text, pct=None: None):
    """progress(texte, pourcentage) : les etapes ont un poids fixe, du plus long au plus court."""
    progress("Téléchargement des plans", 0)
    blueprints = api_pages("blueprints", lambda p, n: progress(f"Téléchargement des plans : page {p}/{n}", 10 * p / n))
    progress("Téléchargement des missions", 10)
    missions = api_pages("missions", lambda p, n: progress(f"Téléchargement des missions : page {p}/{n}", 10 + 10 * p / n))
    by_debug = {m["debug_name"]: m for m in missions if m.get("debug_name")}

    linked = [b for b in blueprints if b.get("unlocking_missions_count")]
    done = [0]

    def detail(bp):
        data = api_get(bp["link"])
        done[0] += 1
        if done[0] % 10 == 0 or done[0] == len(linked):
            progress(f"Détail des plans : {done[0]}/{len(linked)}", 20 + 50 * done[0] / max(1, len(linked)))
        return bp["uuid"], data.get("data", data).get("unlocking_missions") or []

    with ThreadPoolExecutor(max_workers=6) as pool:
        unlocks = dict(pool.map(detail, linked))

    # Les variantes de mission ne sont pas dans la liste : il faut leur fiche.
    variants = {}
    for rows in unlocks.values():
        for unlock in rows:
            debug = unlock.get("debug_name")
            if debug and debug not in by_debug and unlock.get("web_url"):
                variants[debug] = unlock["web_url"].rsplit("/", 1)[-1]
    progress(f"Détail des variantes de mission : {len(variants)}", 70)
    faits = [0]

    def variant_detail(item):
        data = api_get(f"{API}missions/{item[1]}")
        faits[0] += 1
        progress(f"Variantes de mission : {faits[0]}/{len(variants)}", 70 + 10 * faits[0] / max(1, len(variants)))
        return item[0], data.get("data", data)

    with ThreadPoolExecutor(max_workers=6) as pool:
        by_debug.update(pool.map(variant_detail, variants.items()))

    progress("Récupération des photos", 80)
    photos_faites = [0]

    def item_photo(bp):
        photos_faites[0] += 1
        if photos_faites[0] % 10 == 0 or photos_faites[0] == len(blueprints):
            progress(f"Photos : {photos_faites[0]}/{len(blueprints)}", 80 + 19 * photos_faites[0] / max(1, len(blueprints)))
        uuid = bp.get("output_item_uuid")
        if not uuid:
            return bp["uuid"], ""
        try:
            data = api_get(f"{API}items/{uuid}")
        except RuntimeError:  # une photo manquante ne doit pas faire echouer la mise a jour
            return bp["uuid"], ""
        for image in data.get("data", data).get("images") or []:
            if str(image.get("original_url", "")).startswith("https://"):
                return bp["uuid"], image["original_url"]
        return bp["uuid"], ""

    with ThreadPoolExecutor(max_workers=6) as pool:
        photos = dict(pool.map(item_photo, blueprints))

    out_missions, out_blueprints, used_factions = {}, [], {}
    hidden = 0
    for bp in blueprints:
        # Un plan sans objet produit n'a pas de nom : le journal ne pourra jamais le citer.
        if not (bp.get("output_name") or bp.get("output_class")):
            continue
        kept = []
        for unlock in unlocks.get(bp["uuid"], []):
            debug = unlock.get("debug_name") or unlock.get("title")
            mission = by_debug.get(debug)
            if mission and (mission.get("not_for_release") or mission.get("released") is False):
                hidden += 1
                continue
            if debug not in out_missions:
                out_missions[debug] = mission_row(unlock, mission, used_factions)
            kept.append([debug, unlock.get("chance")])
        output = bp.get("output") or {}
        out_blueprints.append({
            "k": bp["key"],
            "n": bp.get("output_name") or bp["output_class"],
            "c": bp["output_class"],
            "t": output.get("type") or "",
            "d": bool(bp.get("is_available_by_default")),
            "w": bp.get("web_url") or "",
            "p": photos.get(bp["uuid"], ""),
            "m": kept,
            "i": recipe_row(bp),
            "ct": bp.get("craft_time_seconds") or 0,
        })

    progress("Téléchargement des rangs de faction")
    factions = {}

    def faction_detail(item):
        name, link = item
        data = api_get(link)
        return name, data.get("data", data)

    with ThreadPoolExecutor(max_workers=6) as pool:
        for name, data in pool.map(faction_detail, used_factions.items()):
            ladder = (data.get("reputation_ladder") or {}).get("standings") or []
            factions[name] = [[s.get("display_name") or s.get("name"), s.get("min_reputation", 0)] for s in ladder]

    return {
        "schema": CATALOG_SCHEMA,
        "version": blueprints[0].get("game_version", "") if blueprints else "",
        "fetched": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "hidden_edges": hidden,
        "factions": factions,
        "missions": out_missions,
        "blueprints": out_blueprints,
    }


def recipe_row(bp):
    """Recette compacte : [nom, quantite, "scu" pour une ressource raffinee ou "" pour un objet]."""
    rows = []
    for ingredient in bp.get("ingredients") or []:
        scu = ingredient.get("quantity_scu")
        quantity = scu if scu is not None else ingredient.get("quantity")
        rows.append([ingredient.get("name") or "?", quantity or 0, "scu" if scu is not None else ""])
    return rows


def mission_row(unlock, mission, used_factions):
    if not mission:
        return {"t": unlock.get("title") or "?", "f": "", "r": None, "rn": "", "x": 0, "s": [],
                "u": unlock.get("web_url") or "", "i": False, "p": False, "ok": False}
    faction = (mission.get("faction") or {}).get("name") or ""
    if faction and (mission.get("faction") or {}).get("link"):
        used_factions[faction] = mission["faction"]["link"]
    standing = mission.get("min_standing") or {}
    # La reputation peut etre versee sous un autre nom que la faction affichee.
    gained = max([e.get("amount") or 0 for e in mission.get("reputation_gained") or []], default=0)
    return {
        "t": mission.get("title") or unlock.get("title") or "?",
        "f": faction or mission.get("mission_giver") or "",
        "r": standing.get("min_reputation"),
        "rn": standing.get("name") or "",
        "x": gained,
        "s": mission.get("star_systems") or [],
        "u": mission.get("web_url") or unlock.get("web_url") or "",
        "i": bool(mission.get("illegal")),
        "p": bool(mission.get("has_prerequisites") or mission.get("prerequisite_groups")),
        "ok": True,
    }


# --- Application -----------------------------------------------------------

class App:
    def __init__(self, live_dir, desktop=False):
        self.desktop = desktop
        self.lock = threading.RLock()
        self.state = read_json(STATE_PATH, {})
        self.state.setdefault("manual", {})
        self.state.setdefault("ranks", {})
        self.state.setdefault("fabrication", {name: [] for name in CRAFT_LISTS})
        self.live_dir = live_dir or self.state.get("live_dir") or find_live_dir()
        self.languages = load_languages(self.live_dir)
        self.prefixes = blueprint_prefixes(self.languages)
        self.cache = read_json(SCAN_CACHE_PATH, {})
        # Un catalogue telecharge par une ancienne version n'a pas tous les champs.
        saved = read_json(CATALOG_PATH, {})
        valide = saved.get("schema") == CATALOG_SCHEMA
        embarque = read_json(BUNDLED_CATALOG_PATH, {})
        # Une nouvelle version de l'app peut apporter un catalogue plus recent que celui deja telecharge.
        if valide and numero_build(saved.get("version")) >= numero_build(embarque.get("version")):
            self.catalog = saved
        else:
            self.catalog = embarque
            if self.state["ranks"] and numero_build(self.state.get("catalogue")) < numero_build(embarque.get("version")):
                avant = saved if valide else read_json(ANCIENS_RANGS_PATH, {})
                self.state["ranks"] = convertir_rangs(self.state["ranks"], avant, embarque)
                write_json(STATE_PATH, {**self.state, "catalogue": embarque["version"]})
        self.state["catalogue"] = self.catalog.get("version", "")  # version des seuils de "ranks"
        self.task = {"running": False, "text": "", "error": ""}
        self.source, self.source_lue = "", None
        # Fournie par application.py : (starbreaker, Data.p4k, version) si le jeu est lisible, sinon None.
        self.jeu = lambda: None
        self.reindex()

    def reindex(self):
        for bp in self.catalog.get("blueprints", []):
            bp["g"], bp["s"] = categorize(bp.get("t"), bp["c"])
        self.index, self.words = build_index(self.catalog, self.languages)
        self.names, self.titles = localize(self.catalog, self.languages)

    def refresh(self):
        with self.lock:
            self.cache, changed = scan(self.live_dir, self.prefixes, self.cache)
            if changed:
                write_json(SCAN_CACHE_PATH, self.cache)
            owned, unmatched = {}, []
            for name, stamp in sorted(merge_found(self.cache).items()):
                keys, approx = resolve(name, self.index, self.words)
                if not keys:
                    unmatched.append({"name": name, "at": stamp})
                for key in keys:
                    current = owned.get(key)
                    if not current or stamp < current["at"]:
                        owned[key] = {"at": stamp, "log": name, "approx": approx}
            return {
                "owned": owned,
                "unmatched": unmatched,
                "logs": len(self.cache.get("files", {})),
                "live_dir_found": bool(self.live_dir and os.path.isdir(self.live_dir)),
                "desktop": self.desktop,
                "scanned_at": datetime.now().strftime("%H:%M:%S"),
                "task": self.task,
                "manual": self.state["manual"],
                "scmdb": self.state.get("scmdb"),
                "ranks": self.state["ranks"],
                "fabrication": self.state["fabrication"],
            }

    def payload(self):
        with self.lock:
            return {
                "catalog": self.catalog,
                "categories": CATEGORY_ORDER,
                "names": self.names,
                "titles": self.titles,
                "resources_fr": RESOURCE_NAMES_FR,
                "progress": self.refresh(),
            }

    def import_scmdb(self, data):
        """Remplace l'import precedent : un export decrit tout le suivi SCMDB."""
        parsed = parse_scmdb(data)
        with self.lock:
            known = {bp["k"]: bp for bp in self.catalog.get("blueprints", [])}
            parsed["imported_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            logged = self.refresh()["owned"]
            found = [k for k in parsed["blueprints"] if k in known]
            summary = {
                "blueprints": len(parsed["blueprints"]),
                "new": sum(1 for k in found if k not in logged and not known[k]["d"]),
                "unknown": len(parsed["blueprints"]) - len(found),
                "missions": len(parsed["missions"]),
            }
            self.state["scmdb"] = parsed
            write_json(STATE_PATH, self.state)
            return summary

    def restore_unchecked(self):
        """Annule les decochages : les plans prouves par une source redeviennent obtenus."""
        with self.lock:
            progress = self.refresh()
            proven = set(progress["owned"]) | set((self.state.get("scmdb") or {}).get("blueprints", []))
            proven |= {bp["k"] for bp in self.catalog.get("blueprints", []) if bp.get("d")}
            unchecked = [key for key, value in self.state["manual"].items() if value is False]
            for key in unchecked:
                del self.state["manual"][key]
            if unchecked:
                write_json(STATE_PATH, self.state)
            return sum(1 for key in unchecked if key in proven)

    def clear_scmdb(self):
        with self.lock:
            self.state.pop("scmdb", None)
            write_json(STATE_PATH, self.state)

    def set_live_dir(self, path):
        with self.lock:
            self.live_dir = path
            self.state["live_dir"] = path
            write_json(STATE_PATH, self.state)
            self.languages = load_languages(path)
            self.prefixes = blueprint_prefixes(self.languages)
            self.reindex()

    def set_manual(self, key, value):
        with self.lock:
            if value is None:
                self.state["manual"].pop(key, None)
            else:
                self.state["manual"][key] = bool(value)
            write_json(STATE_PATH, self.state)

    def set_fabrication(self, list_name, keys, value):
        """Coche ou decoche des ressources possedees ou des objets a fabriquer."""
        if list_name not in CRAFT_LISTS or not isinstance(keys, list) or not all(isinstance(k, str) and k for k in keys):
            raise ValueError("Liste de fabrication inconnue.")
        with self.lock:
            current = set(self.state["fabrication"].get(list_name, []))
            current = current | set(keys) if value else current - set(keys)
            self.state["fabrication"][list_name] = sorted(current)
            write_json(STATE_PATH, self.state)

    def set_rank(self, faction, value):
        with self.lock:
            if value is None:
                self.state["ranks"].pop(faction, None)
            else:
                self.state["ranks"][faction] = value
            write_json(STATE_PATH, self.state)

    def version_source(self):
        """Version proposee par le site, relue en arriere-plan au plus une fois par heure. "" si inconnue."""
        with self.lock:
            if self.source_lue is not None and time.monotonic() - self.source_lue < SOURCE_INTERVALLE:
                return self.source
            self.source_lue = time.monotonic()

        def worker():
            try:
                site, jeu = version_en_ligne(), self.jeu()
                self.source = jeu[2] if jeu and numero_build(jeu[2]) > numero_build(site) else site
            except Exception:  # hors ligne : on reessaiera dans une heure
                pass

        threading.Thread(target=worker, daemon=True).start()
        return self.source

    def telecharger(self, progress):
        """Catalogue du site, ou des fichiers du jeu quand le site est en retard sur lui."""
        site, jeu = version_en_ligne(), self.jeu()
        if not jeu or numero_build(jeu[2]) <= numero_build(site):
            # Le catalogue livre avec l'app peut etre en avance sur le site : on ne revient pas en arriere.
            return self.catalog if numero_build(self.catalog.get("version")) > numero_build(site) else build_catalog(progress)
        # Le catalogue du site sert encore pour les photos et les liens.
        base = self.catalog if self.catalog.get("site", self.catalog.get("version")) == site else build_catalog(progress)
        starbreaker, p4k, version = jeu
        donnees = catalogue_jeu.lire_jeu(starbreaker, p4k, progress)
        progress("Construction du catalogue", 95)
        return {"schema": CATALOG_SCHEMA, "site": site, **catalogue_jeu.Constructeur(donnees, base).construire(version)}

    def update_catalog(self):
        with self.lock:
            if self.task["running"]:
                return
            self.task = {"running": True, "text": "Démarrage", "error": "", "pct": 0}

        def worker():
            try:
                catalog = self.telecharger(lambda text, pct=None: self.task.update(
                    text=text, pct=self.task.get("pct", 0) if pct is None else round(pct, 1)))
                write_json(CATALOG_PATH, catalog)
                with self.lock:
                    self.state["ranks"] = convertir_rangs(self.state["ranks"], self.catalog, catalog)
                    self.state["catalogue"] = catalog["version"]
                    write_json(STATE_PATH, self.state)
                    self.catalog = catalog
                    self.source = catalog["version"]
                    self.reindex()
                self.task = {"running": False, "text": "Catalogue à jour", "error": "", "pct": 100}
            except Exception as exc:
                self.task = {"running": False, "text": "", "error": str(exc)}

        threading.Thread(target=worker, daemon=True).start()


# Adresses GET qu'une autre page (widget iCUE) peut lire. Rien d'autre n'est ouvert :
# l'etat de la telemetrie, et les modeles 3D (personnage, vaisseaux) qu'elle annonce.
LECTURE_AUTRES_PAGES = ("/api/telemetrie/etat", "/api/telemetrie/corps", "/corps.webp")
LECTURE_AUTRES_PREFIXES = ("/api/telemetrie/modele/",)


def lisible_ailleurs(chemin):
    chemin = chemin.split("?", 1)[0]
    return chemin in LECTURE_AUTRES_PAGES or chemin.startswith(LECTURE_AUTRES_PREFIXES)


def make_handler(app, routes=None):
    """routes ajoute les adresses de la partie Scan : voir application.Routes."""
    class Handler(BaseHTTPRequestHandler):
        # Fermer juste apres l'envoi coupait parfois la fin des reponses sous Windows :
        # la connexion reste ouverte, c'est le client qui la ferme une fois servi.
        protocol_version = "HTTP/1.1"
        timeout = 30

        def log_message(self, *args):
            pass

        def host_allowed(self):
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            return host in ("127.0.0.1", "localhost")

        def send_body(self, body, content_type, status=200):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if self.command == "GET" and lisible_ailleurs(self.path):
                # Lecture seule par une autre page, le widget iCUE de telemetrie par exemple.
                self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, value, status=200):
            self.send_body(json.dumps(value, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", status)

        def do_GET(self):
            if not self.host_allowed():
                return self.send_json({"error": "hôte refusé"}, 403)
            if self.path == "/":
                with open(UI_PATH, "rb") as f:
                    return self.send_body(f.read(), "text/html; charset=utf-8")
            if self.path == "/overlay":
                with open(OVERLAY_PATH, "rb") as f:
                    return self.send_body(f.read(), "text/html; charset=utf-8")
            if self.path == "/overlay-telemetrie":
                with open(OVERLAY_TEL_PATH, "rb") as f:
                    return self.send_body(f.read(), "text/html; charset=utf-8")
            if self.path == "/corps.webp":
                with open(CORPS_PATH, "rb") as f:
                    return self.send_body(f.read(), "image/webp")
            if self.path == "/corps3d.js":
                with open(CORPS3D_PATH, "rb") as f:
                    return self.send_body(f.read(), "text/javascript; charset=utf-8")
            if self.path == "/drapeau.png":
                with open(FLAG_PATH, "rb") as f:
                    return self.send_body(f.read(), "image/png")
            extra = routes.get(self.path) if routes else None
            if isinstance(extra, tuple):  # (octets, type) : fichier binaire, une image par exemple
                return self.send_body(*extra)
            if extra is not None:
                return self.send_json(extra)
            if self.path == "/api/data":
                return self.send_json(app.payload())
            if self.path == "/api/progress":
                return self.send_json(app.refresh())
            self.send_json({"error": "introuvable"}, 404)

        def post_raw(self):
            # Un type d'image declenche lui aussi un preflight : un autre site ne peut pas l'envoyer.
            size = int(self.headers.get("Content-Length") or 0)
            if size > MAX_RAW_BYTES:
                self.close_connection = True
                return self.send_json({"error": "Ce fichier est trop volumineux."}, 413)
            data = self.rfile.read(size)
            try:
                answer = routes.brut(self.path, data, urllib.parse.unquote(self.headers.get("X-Nom-Fichier") or "image"))
            except (ValueError, OSError) as exc:
                return self.send_json({"error": str(exc)}, 400)
            if answer is None:
                return self.send_json({"error": "introuvable"}, 404)
            return self.send_json(answer)

        def do_POST(self):
            # Images, et modele 3D du personnage (.glb) pour l'overlay de telemetrie.
            if routes and self.host_allowed() and (self.headers.get("Content-Type") or "").startswith(("image/", "model/gltf-binary")):
                return self.post_raw()
            # JSON obligatoire : un autre site ne peut pas envoyer ce type sans preflight.
            if not self.host_allowed() or "application/json" not in (self.headers.get("Content-Type") or ""):
                # Le corps n'est pas lu : la connexion ne peut pas servir a une autre requete.
                self.close_connection = True
                return self.send_json({"error": "requête refusée"}, 403)
            try:
                size = int(self.headers.get("Content-Length") or 0)
                if size > MAX_BODY_BYTES:
                    self.close_connection = True
                    return self.send_json({"error": "Ce fichier est trop volumineux."}, 413)
                body = json.loads(self.rfile.read(size) or b"{}")
            except ValueError:
                return self.send_json({"error": "Ce fichier n'est pas un JSON valide."}, 400)
            if routes:
                try:
                    extra = routes.post(self.path, body)
                except ValueError as exc:
                    return self.send_json({"error": str(exc)}, 400)
                if extra is not None:
                    return self.send_json(extra)
            if self.path == "/api/import-scmdb":
                try:
                    summary = app.import_scmdb(body)
                except ValueError as exc:
                    return self.send_json({"error": str(exc)}, 400)
                return self.send_json({"summary": summary, "progress": app.refresh()})
            if self.path == "/api/reread":
                restored = app.restore_unchecked()
                return self.send_json({"restored": restored, "progress": app.refresh()})
            if self.path == "/api/clear-scmdb":
                app.clear_scmdb()
            elif self.path == "/api/manual":
                app.set_manual(str(body.get("key")), body.get("value"))
            elif self.path == "/api/rank":
                app.set_rank(str(body.get("faction")), body.get("value"))
            elif self.path == "/api/fabrication":
                try:
                    app.set_fabrication(body.get("liste"), body.get("cles"), bool(body.get("valeur")))
                except ValueError as exc:
                    return self.send_json({"error": str(exc)}, 400)
            elif self.path == "/api/update-catalog":
                app.update_catalog()
            else:
                return self.send_json({"error": "introuvable"}, 404)
            self.send_json(app.refresh())

    return Handler


def creer_serveur(app, routes, port):
    for essai in range(port, port + 10):
        try:
            return ThreadingHTTPServer(("127.0.0.1", essai), make_handler(app, routes))
        except OSError:
            continue
    raise SystemExit("Aucun port libre trouvé.")
