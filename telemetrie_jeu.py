"""Télémétrie officielle du jeu : flux gRPC local de Star Citizen (127.0.0.1:2942).

Le jeu l'ouvre si LIVE\\user.cfg contient « grpc.client.server.enabled = 1 ».
Le schéma protobuf n'est pas publié : il est extrait de StarCitizen.exe (fichier sur
le disque, jamais la mémoire du jeu) et gardé en cache jusqu'au patch suivant.
Rien n'est envoyé au jeu : le flux est en lecture seule.
"""
import json
import mmap
import os
import re
import threading
import time
from pathlib import Path

import phrases as modeles_phrases

try:
    import grpc
    from google.protobuf import descriptor_pb2, descriptor_pool, json_format, message_factory
except ImportError:  # l'app tourne sans : la télémétrie est simplement indisponible
    grpc = None

HOTE = "127.0.0.1:2942"
METHODE = "/sc.game.telemetry.v1.GameTelemetryService/TelemetryStream"
PAQUET = "sc.game.telemetry"
LIGNE_CFG = "grpc.client.server.enabled = 1"

# --- Extraction du schéma ------------------------------------------------------

# Numéro de champ -> type de fil attendu dans un FileDescriptorProto.
CHAMPS_FDP = {1: 2, 2: 2, 3: 2, 4: 2, 5: 2, 6: 2, 7: 2, 8: 2, 9: 2, 10: 0, 11: 0, 12: 2, 14: 0}


def _varint(buf, i):
    val, dec = 0, 0
    while True:
        if i >= len(buf) or dec > 63:
            raise ValueError
        b = buf[i]
        i += 1
        val |= (b & 0x7F) << dec
        if not b & 0x80:
            return val, i
        dec += 7


def _longueur(buf, debut, maxi=4_000_000):
    """Parcourt les champs d'un descripteur jusqu'au premier octet incohérent."""
    i, fin = debut, min(len(buf), debut + maxi)
    while i < fin:
        try:
            tag, j = _varint(buf, i)
            champ, fil = tag >> 3, tag & 7
            if CHAMPS_FDP.get(champ) != fil:
                break
            n, j = _varint(buf, j)
            if fil == 2:
                j += n
        except ValueError:
            break
        if j > fin:
            break
        i = j
    return i - debut


def chercher_descripteurs(data):
    trouves = {}
    for m in re.finditer(rb"[\w/.\-]{3,200}\.proto", data):
        nom, debut = m.group(0), m.start()
        for taille in (1, 2):
            d = debut - 1 - taille
            if d < 0 or data[d] != 0x0A:
                continue
            try:
                n, j = _varint(data, d + 1)
            except ValueError:
                continue
            if j != debut or n != len(nom):
                continue
            fdp = descriptor_pb2.FileDescriptorProto()
            try:
                fdp.ParseFromString(bytes(data[d:d + _longueur(data, d)]))
            except Exception:
                continue
            if fdp.name and (fdp.message_type or fdp.service or fdp.enum_type):
                ancien = trouves.get(fdp.name)
                if ancien is None or fdp.ByteSize() > ancien.ByteSize():
                    trouves[fdp.name] = fdp
    return trouves


def extraire_schema(exe):
    """FileDescriptorSet de la télémétrie, dépendances comprises, dans l'ordre d'import."""
    with open(exe, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        tous = chercher_descripteurs(data)
    ordre, faits = [], set()

    def visite(n):
        if n in faits or n not in tous:
            return
        faits.add(n)
        for d in tous[n].dependency:
            visite(d)
        ordre.append(n)

    for n, f in tous.items():
        if f.package.startswith(PAQUET):
            visite(n)
    if not ordre:
        raise ValueError("schéma de télémétrie introuvable dans StarCitizen.exe")
    fds = descriptor_pb2.FileDescriptorSet()
    fds.file.extend(tous[n] for n in ordre)
    return fds


def charger_schema(exe, cache):
    """Rend (Requete, Reponse). Le cache est refait quand l'exécutable change (patch)."""
    st = os.stat(exe)
    cle = f"{st.st_size}-{int(st.st_mtime)}"
    cache, meta = Path(cache), Path(str(cache) + ".json")
    fds = None
    if cache.exists() and meta.exists():
        try:
            if json.loads(meta.read_text(encoding="utf-8")).get("cle") == cle:
                fds = descriptor_pb2.FileDescriptorSet.FromString(cache.read_bytes())
        except (ValueError, OSError):
            fds = None
    if fds is None:
        fds = extraire_schema(exe)
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(fds.SerializeToString())
        meta.write_text(json.dumps({"cle": cle, "exe": str(exe)}), encoding="utf-8")
    pool = descriptor_pool.DescriptorPool()
    for f in fds.file:
        pool.Add(f)

    def classe(nom):
        return message_factory.GetMessageClass(pool.FindMessageTypeByName(f"{PAQUET}.v1.{nom}"))
    return classe("TelemetryStreamRequest"), classe("TelemetryStreamResponse")


def cfg_active(dossier_live):
    """True / False selon user.cfg, None si le fichier n'existe pas."""
    chemin = Path(dossier_live or "") / "user.cfg"
    try:
        texte = chemin.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for ligne in texte.splitlines():
        cle, _, valeur = ligne.partition("=")
        if cle.strip().lower() == "grpc.client.server.enabled":
            return valeur.strip().lower() in ("1", "true")
    return False


# --- État simplifié -------------------------------------------------------------

def _g(d, *chemin):
    for c in chemin:
        if not isinstance(d, dict) or c not in d:
            return None
        d = d[c]
    return d


def _court(valeur, prefixe):
    return valeur[len(prefixe):].lower() if isinstance(valeur, str) and valeur.startswith(prefixe) else None


def sans_id(nom):
    """GLSN_Shiv_950481695588 -> GLSN_Shiv (retire l'identifiant d'entité)."""
    return re.sub(r"_\d{6,}$", "", nom or "")


def _pct(jauge):
    if not isinstance(jauge, dict) or not jauge.get("max"):
        return None
    return 100 * jauge.get("current", 0) / jauge["max"]


def fusionner(etat, nouveau):
    """Un message peut ne porter qu'une partie de l'état : on garde le dernier connu."""
    for k, v in nouveau.items():
        if isinstance(v, dict) and isinstance(etat.get(k), dict):
            fusionner(etat[k], v)
        else:
            etat[k] = v


def integrer(brut, message, vus, maintenant, delai=1.0):
    """Chaque message porte l'état complet des cadres présents (actor, vehicle, weapons…) :
    un cadre reçu remplace l'ancien, et un cadre absent depuis plus de `delai` secondes
    est oublié. Sans cela, le dernier vaisseau restait en mémoire et réapparaissait
    dès qu'on s'asseyait ailleurs (un ATLS, qui n'envoie pas de cadre véhicule)."""
    for cle, cadre in message.items():
        brut[cle] = cadre
        vus[cle] = maintenant
    for cle in list(brut):
        if maintenant - vus.get(cle, maintenant) > delai:
            del brut[cle]
            vus.pop(cle, None)


def resumer(brut):
    """Ce que l'interface et les annonces utilisent, en unités lisibles."""
    a, v, w = brut.get("actor") or {}, _g(brut, "vehicle", "state") or {}, brut.get("weapons") or {}
    vit, st, env = a.get("vitals") or {}, a.get("state") or {}, a.get("environment") or {}
    perso = {
        "sante": _pct(vit.get("health")), "oxygene": _pct(vit.get("oxygen")),
        "faim": _pct(vit.get("hunger")), "soif": _pct(vit.get("thirst")),
        "temperature": _g(vit, "body_temperature", "current"), "pouls": vit.get("heart_rate"),
        "gravite": vit.get("gravity"), "deplacement": _court(st.get("locomotion"), "ACTOR_LOCOMOTION_STATE_"),
        "role": _court(st.get("crew_role"), "ACTOR_CREW_ROLE_"), "siege": sans_id(st.get("seat_name")),
        "uec": int(st["uec_balance"]) if str(st.get("uec_balance", "")).lstrip("-").isdigit() else None,
        "exterieur": env.get("external_temperature"), "radiation": env.get("ambient_radiation_rate"),
        "respirable": env.get("breathable_atmosphere"),
    } if a else None
    vaisseau = None
    if v and (st.get("locomotion") == "ACTOR_LOCOMOTION_STATE_SEATED" or not a):
        inst = _g(v, "flight", "instruments") or {}
        etat_vol = _g(v, "flight", "state") or {}
        armes = w.get("weapons") or []
        reglages_vol = _g(v, "flight", "settings") or {}
        groupes = {}
        for x in armes:
            nom_arme = sans_id(x.get("name"))
            g = groupes.setdefault(nom_arme, {"nom": nom_arme, "nombre": 0, "pretes": 0, "alimentees": 0})
            g["nombre"] += 1
            g["pretes"] += bool(x.get("ready_to_fire"))
            g["alimentees"] += bool(x.get("is_powered"))
        vaisseau = {
            "nom": sans_id(v.get("class_name") or v.get("name")),
            "classe": sans_id(v.get("class_name") or v.get("name")),
            "fabricant": v.get("manufacturer") or None,
            "type": _court(v.get("type"), "VEHICLE_TYPE_"),
            "lumieres": v.get("lights_enabled"),
            "porte": _court(_g(v, "doors", "open_state"), "DOOR_OPEN_STATE_"),
            "verrou": _court(_g(v, "doors", "lock_state"), "DOOR_LOCK_STATE_"),
            "vtol": _court(etat_vol.get("vtol"), "VEHICLE_COMPONENT_DEPLOYMENT_STATE_"),
            "alimentation": dict(v.get("power") or {}),
            # Aides de vol : actif (allumé) et disponible sur ce vaisseau.
            "aides": {k: {"actif": bool(_g(reglages_vol, f"ifcs_{k}", "active")),
                          "dispo": bool(_g(reglages_vol, f"ifcs_{k}", "enabled"))}
                      for k in ("coupled", "cruise_mode", "g_safe", "esp", "speed_limiter", "proximity_assist")},
            "boost_actif": _g(inst, "boost", "engaged"),
            "densite": inst.get("atmospheric_density"),
            "armes_liste": list(groupes.values()),
            "cardans_verrouilles": _g(w, "settings", "gimbals_locked"),
            "preset": w.get("preset_name") or None,
            "vitesse": inst.get("speed"), "altitude": inst.get("altitude"), "radar": inst.get("radar_altitude"),
            "cap": inst.get("heading"), "vs": inst.get("vertical_speed_indicator"),
            "g": _g(inst, "g_meter", "current"),
            "hydrogene": None if inst.get("hydrogen_fuel") is None else 100 * inst["hydrogen_fuel"],
            "quantum": None if inst.get("quantum_fuel") is None else 100 * inst["quantum_fuel"],
            "boost": None if _g(inst, "boost", "reserves") is None else 100 * inst["boost"]["reserves"],
            "pose": etat_vol.get("is_landed"), "train": _court(etat_vol.get("gear"), "VEHICLE_COMPONENT_DEPLOYMENT_STATE_"),
            "moteurs": _g(v, "power", "engines"), "boucliers": _g(v, "power", "shield_generators"),
            "voyants": {k: _court(s, "ANNUNCIATOR_STATE_") for k, s in (v.get("annunciators") or {}).items()},
            "armes_pretes": sum(1 for x in armes if x.get("ready_to_fire")), "armes": len(armes),
            "contre_mesures": {_court(c.get("type"), "COUNTERMEASURE_TYPE_"): c.get("amount", 0)
                               for c in w.get("countermeasures") or []},
        }
    return {"perso": perso, "vaisseau": vaisseau}


# --- Annonces --------------------------------------------------------------------

VOYANTS = ("hit", "misl", "shld", "pwr", "thr", "cool", "qdrv", "radr", "prox", "wpn")
EVENEMENTS = {"GAME_EVENT_TYPE_ACTOR_DOWNED": "a_terre", "GAME_EVENT_TYPE_ACTOR_DEAD": "mort"}


class Alertes:
    """Transforme les changements d'état en phrases, sans répéter une alerte en boucle.

    Une jauge alerte en passant sous son seuil, puis se réarme au-dessus de seuil + marge.
    Un voyant alerte quand il passe en défaut majeur.
    """

    SEUILS = {"sante": (30, 10), "oxygene": (25, 10), "hydrogene": (15, 5), "quantum": (10, 5)}

    def __init__(self, delai_voyant_s=8):
        self.armees = {}
        self.voyants = {}
        self.dernier_voyant = {}
        self.vaisseau = None
        self.delai = delai_voyant_s

    def verifier(self, resume, evenements=(), maintenant=None, textes=None):
        """Rend les phrases a dire ; textes : phrases modifiees par le joueur (onglet Phrases)."""
        maintenant = time.monotonic() if maintenant is None else maintenant
        phrases = [modeles_phrases.dire(textes, EVENEMENTS[e]) for e in evenements if e in EVENEMENTS]
        p, v = resume.get("perso") or {}, resume.get("vaisseau") or {}
        nom = v.get("nom") if v else None
        if nom and nom != self.vaisseau and p.get("role") == "pilot":
            phrases.append(modeles_phrases.dire(textes, "aux_commandes", vaisseau=nom.replace("_", " ")))
        self.vaisseau = nom
        valeurs = {"sante": p.get("sante"), "oxygene": p.get("oxygene")}
        # Les réservoirs lisent 0 moteurs coupés : on ne les surveille que moteurs allumés.
        if v and v.get("moteurs"):
            valeurs.update(hydrogene=v.get("hydrogene"), quantum=v.get("quantum"))
        for cle, (seuil, marge) in self.SEUILS.items():
            val = valeurs.get(cle)
            if val is None:
                continue
            if val < seuil and self.armees.get(cle, True):
                self.armees[cle] = False
                phrases.append(modeles_phrases.dire(textes, f"{cle}_faible", valeur=round(val)))
            elif val >= seuil + marge:
                self.armees[cle] = True
        for cle, etat in (v.get("voyants") or {}).items() if v else ():
            majeur = bool(etat and etat.startswith("major"))
            if majeur and not self.voyants.get(cle) and cle in VOYANTS \
                    and maintenant - self.dernier_voyant.get(cle, -1e9) >= self.delai:
                self.dernier_voyant[cle] = maintenant
                phrases.append(modeles_phrases.dire(textes, f"voyant_{cle}"))
            self.voyants[cle] = majeur
        return [p for p in phrases if p]


# --- Fiches des vaisseaux (nom, constructeur, image) ------------------------------

API_WIKI = "https://api.star-citizen.wiki/api/vehicles/"
TYPES_IMAGE = {b"RIFF": "image/webp", b"\xff\xd8\xff": "image/jpeg", b"\x89PNG": "image/png"}


def type_image(octets):
    for debut, mime in TYPES_IMAGE.items():
        if octets.startswith(debut):
            return mime
    return None


class FichesVaisseaux:
    """Nom commercial, constructeur et image d'un vaisseau, d'après l'API star-citizen.wiki.

    Une seule requête par vaisseau, faite en arrière-plan ; le résultat (image comprise)
    est gardé dans le dossier des données. Seul le nom de classe du vaisseau est envoyé.
    """

    def __init__(self, dossier, agent="scan-sc/1.0 (outil personnel)", telecharger=None):
        self.dossier = Path(dossier)
        self.agent = agent
        self.telecharger = telecharger or self._telecharger
        self.verrou = threading.Lock()
        self.en_cours = set()
        self.index_chemin = self.dossier / "index.json"
        try:
            self.index = json.loads(self.index_chemin.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.index = {}

    def _telecharger(self, url, delai=20):
        import urllib.request
        requete = urllib.request.Request(url, headers={"User-Agent": self.agent, "Accept": "*/*"})
        with urllib.request.urlopen(requete, timeout=delai) as r:
            return r.read(20 * 1024 * 1024)

    def fiche(self, classe):
        """Fiche connue, ou None (la recherche part alors en arrière-plan)."""
        if not classe or not re.fullmatch(r"[A-Za-z0-9_]{2,80}", classe):
            return None
        with self.verrou:
            if classe in self.index:
                return self.index[classe]
            if classe in self.en_cours:
                return None
            self.en_cours.add(classe)
        threading.Thread(target=self._chercher, args=(classe,), daemon=True).start()
        return None

    def _construire(self, classe, data):
        """Fiche d'après les données du wiki ; télécharge l'image si elle n'est pas déjà gardée."""
        fiche = {"nom": data.get("game_name") or data.get("name"),
                 "fabricant": (data.get("manufacturer") or {}).get("name"),
                 "chassis": data.get("chassis_id"), "image": False}
        deja = self.index.get(classe) or {}
        if deja.get("image") and not deja.get("image_de") and (self.dossier / f"{classe}.img").exists():
            fiche["image"], fiche["mime"] = True, deja.get("mime", "image/jpeg")
            return fiche
        for image in data.get("images") or []:
            for url in (str(image.get("thumbnail_url", "")).replace("/600px-", "/1200px-"),
                        image.get("thumbnail_url"), image.get("original_url")):
                if not url or not str(url).startswith("https://"):
                    continue
                try:
                    octets = self.telecharger(url)
                except Exception:
                    continue
                mime = type_image(octets)
                if mime:
                    self.dossier.mkdir(parents=True, exist_ok=True)
                    (self.dossier / f"{classe}.img").write_bytes(octets)
                    fiche["image"], fiche["mime"] = True, mime
                    return fiche
        return fiche

    def _sauver(self):
        try:
            self.dossier.mkdir(parents=True, exist_ok=True)
            garde = {k: v for k, v in self.index.items() if not v.get("erreur")}
            self.index_chemin.write_text(json.dumps(garde, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass

    def _chercher(self, classe):
        try:
            data = json.loads(self.telecharger(API_WIKI + classe))
            fiche = self._construire(classe, data.get("data", data))
        except Exception:
            fiche = {"nom": None, "fabricant": None, "image": False, "erreur": True}
        with self.verrou:
            self._emprunter(classe, fiche)
            # Une erreur réseau n'est pas gardée sur disque : on réessaiera au prochain lancement.
            self.index[classe] = fiche
            self.en_cours.discard(classe)
            if not fiche.get("erreur"):
                self._sauver()

    def _emprunter(self, classe, fiche):
        """Variante sans photo : prend celle d'un vaisseau du même châssis, sinon celle du
        modèle dont le nom est le plus long préfixe (ANVL_Hornet_F7A_Mk2_Exec_Military -> ANVL_Hornet_F7A_Mk2)."""
        if fiche.get("image"):
            return

        def source(autre):
            f = self.index.get(autre) or {}
            return autre != classe and f.get("image") and not f.get("image_de") and f

        if fiche.get("chassis"):
            for autre, f in self.index.items():
                if f.get("chassis") == fiche["chassis"] and source(autre):
                    fiche.update(image=True, image_de=autre, mime=f.get("mime"))
                    return
        morceaux = classe.split("_")
        for n in range(len(morceaux) - 1, 1, -1):  # au moins constructeur + modèle
            prefixe = "_".join(morceaux[:n])
            candidats = sorted(a for a in self.index if (a == prefixe or a.startswith(prefixe + "_")) and source(a))
            if candidats:
                # Le modèle de base (nom le plus court) plutôt qu'une autre édition.
                autre = min(candidats, key=len)
                fiche.update(image=True, image_de=autre, mime=self.index[autre].get("mime"))
                return

    def tout_precharger(self, progres=lambda fait, total: None, paralleles=4):
        """Fiche et photo de tous les vaisseaux du wiki. Rend (vaisseaux, avec photo)."""
        from concurrent.futures import ThreadPoolExecutor
        vaisseaux, page = [], 1
        while True:
            d = json.loads(self.telecharger(f"{API_WIKI.rstrip('/')}?page%5Bsize%5D=50&page%5Bnumber%5D={page}"))
            vaisseaux += [v for v in d.get("data") or [] if re.fullmatch(r"[A-Za-z0-9_]{2,80}", v.get("class_name") or "")]
            if page >= (d.get("meta") or {}).get("last_page", page):
                break
            page += 1
        fait = [0]

        def un(v):
            fiche = self._construire(v["class_name"], v)
            with self.verrou:
                self.index[v["class_name"]] = fiche
                fait[0] += 1
                progres(fait[0], len(vaisseaux))
        with ThreadPoolExecutor(paralleles) as pool:
            list(pool.map(un, vaisseaux))
        with self.verrou:
            for v in vaisseaux:
                self._emprunter(v["class_name"], self.index[v["class_name"]])
            self._sauver()
            return len(vaisseaux), sum(1 for v in vaisseaux if self.index[v["class_name"]].get("image"))

    def image(self, classe):
        """(octets, type) de l'image gardée, ou None."""
        fiche = self.index.get(classe) or {}
        if not fiche.get("image") or not re.fullmatch(r"[A-Za-z0-9_]{2,80}", classe or ""):
            return None
        source = fiche.get("image_de") or classe
        try:
            return (self.dossier / f"{source}.img").read_bytes(), fiche.get("mime", "image/jpeg")
        except OSError:
            return None


# --- Flux ------------------------------------------------------------------------

class Telemetrie(threading.Thread):
    """Reste connecté au flux du jeu, garde le dernier état et lève les annonces."""

    def __init__(self, dossier_live, lire_reglages, annoncer, journal, cache_schema, hote=HOTE):
        super().__init__(daemon=True)
        self.dossier_live = dossier_live  # fonction : dossier LIVE actuel
        self.lire_reglages = lire_reglages
        self.annoncer = annoncer
        self.journal = journal
        self.cache = cache_schema
        self.hote = hote
        self.arret = threading.Event()
        self.verrou = threading.Lock()
        self.brut, self.vus, self.messages, self.recu = {}, {}, 0, 0.0
        self.connecte, self.message = False, "Démarrage…"
        self.debit, self.alertes = 0.0, Alertes()
        self.types = None
        self.canal = None

    def etat(self):
        with self.verrou:
            recent = self.connecte and time.time() - self.recu < 3
            return {"disponible": grpc is not None, "connecte": recent, "message": self.message,
                    "messages": self.messages, "debit": round(self.debit, 1),
                    "cfg": cfg_active(self.dossier_live()), **(resumer(self.brut) if recent else {"perso": None, "vaisseau": None})}

    def _message(self, texte, journaliser=True):
        with self.verrou:
            change = texte != self.message
            self.message = texte
        if change and journaliser:
            self.journal(f"Télémétrie : {texte}")

    def _types(self):
        if self.types is None:
            dossier = self.dossier_live()
            exe = Path(dossier or "") / "Bin64" / "StarCitizen.exe"
            if not exe.exists():
                raise FileNotFoundError("StarCitizen.exe introuvable (dossier LIVE du jeu ?)")
            self._message("lecture du schéma dans StarCitizen.exe…", journaliser=False)
            self.types = charger_schema(exe, self.cache)
        return self.types

    def run(self):
        if grpc is None:
            self._message("indisponible : installe grpcio et protobuf.")
            return
        while not self.arret.is_set():
            if not self.lire_reglages().get("telemetrie"):
                self._message("désactivée.", journaliser=False)
                with self.verrou:
                    self.connecte = False
                self.arret.wait(1)
                continue
            try:
                Requete, Reponse = self._types()
                self._ecouter(Requete, Reponse)
            except grpc.RpcError as e:
                if e.code() == grpc.StatusCode.UNAVAILABLE:
                    self._message("en attente du jeu (lancé avec la télémétrie activée ?)")
                else:
                    self._message(f"erreur gRPC {e.code().name}")
            except Exception as e:
                self._message(f"erreur : {e}")
                # Un nouveau patch peut corriger le schéma : on le relira.
                self.types = None
            with self.verrou:
                self.connecte = False
            self.arret.wait(3)

    def _ecouter(self, Requete, Reponse):
        self.canal = grpc.insecure_channel(self.hote)
        try:
            flux = self.canal.unary_stream(METHODE, request_serializer=Requete.SerializeToString,
                                           response_deserializer=Reponse.FromString)
            appel = flux(Requete())
            t0, n0 = time.monotonic(), 0
            for msg in appel:
                if self.arret.is_set() or not self.lire_reglages().get("telemetrie"):
                    appel.cancel()
                    return
                d = json_format.MessageToDict(msg, preserving_proto_field_name=True,
                                              always_print_fields_with_no_presence=True)
                evenements = [e.get("type") for e in _g(d, "events", "events") or []]
                d.pop("events", None)
                with self.verrou:
                    if not self.connecte:
                        self.brut, self.vus = {}, {}
                    integrer(self.brut, d, self.vus, time.monotonic())
                    self.messages += 1
                    self.recu = time.time()
                    self.connecte = True
                    n0 += 1
                    if time.monotonic() - t0 >= 2:
                        self.debit, t0, n0 = n0 / (time.monotonic() - t0), time.monotonic(), 0
                    resume = resumer(self.brut)
                self._message("connectée au jeu.")
                r = self.lire_reglages()
                phrases = self.alertes.verifier(resume, evenements, textes=r.get("phrases"))
                if phrases and r.get("telemetrie_annonces"):
                    self.annoncer(" ".join(phrases))
        finally:
            self.canal.close()

    def fermer(self):
        self.arret.set()
        if self.canal:
            self.canal.close()
