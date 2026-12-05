"""Image ou modele 3D (.glb) du personnage, affiche dans la carte « Corps » de l'overlay de telemetrie.

Le fichier choisi est copie dans le dossier des donnees sous le nom perso_corps.<ext> :
il n'en existe qu'un a la fois.
"""
from pathlib import Path

# Extension -> type MIME, reconnus par leurs premiers octets (pas par le nom du fichier).
TYPES = {"glb": "model/gltf-binary", "png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}
NOM = "perso_corps"
MAX_OCTETS = 64 * 1024 * 1024


def reconnaitre(donnees):
    if donnees[:4] == b"glTF":
        return "glb"
    if donnees[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if donnees[:3] == b"\xff\xd8\xff":
        return "jpg"
    if donnees[:4] == b"RIFF" and donnees[8:12] == b"WEBP":
        return "webp"
    return None


class CorpsPerso:
    def __init__(self, dossier):
        self.dossier = Path(dossier)

    def fichier(self):
        for ext in TYPES:
            chemin = self.dossier / f"{NOM}.{ext}"
            if chemin.exists():
                return chemin
        return None

    def resume(self):
        """Ce que l'overlay doit afficher ; v change a chaque nouveau fichier (evite le cache)."""
        f = self.fichier()
        if not f:
            return None
        ext = f.suffix[1:]
        return {"type": "modele" if ext == "glb" else "image",
                "url": f"/api/telemetrie/corps?v={f.stat().st_mtime_ns}"}

    def lire(self):
        f = self.fichier()
        return (f.read_bytes(), TYPES[f.suffix[1:]]) if f else None

    def definir(self, donnees, nom="fichier"):
        if len(donnees) > MAX_OCTETS:
            raise ValueError("Ce fichier est trop volumineux (64 Mo au plus).")
        ext = reconnaitre(donnees)
        if not ext:
            raise ValueError(f"{nom} : il faut une image PNG, JPEG ou WebP, ou un modèle 3D .glb.")
        self.dossier.mkdir(parents=True, exist_ok=True)
        provisoire = self.dossier / f"{NOM}.tmp"
        provisoire.write_bytes(donnees)
        self.retirer()
        provisoire.replace(self.dossier / f"{NOM}.{ext}")
        return self.resume()

    def retirer(self):
        for ext in TYPES:
            (self.dossier / f"{NOM}.{ext}").unlink(missing_ok=True)
