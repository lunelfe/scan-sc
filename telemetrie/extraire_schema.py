"""Extrait de StarCitizen.exe le schéma protobuf de la télémétrie locale.

Le serveur gRPC du jeu (127.0.0.1:2942) ne publie pas son schéma.
Le jeu embarque ses descripteurs protobuf compilés (FileDescriptorProto) :
on les retrouve dans l'exécutable, puis on enregistre :

- schema.pb  : FileDescriptorSet (utilisé par client.py) ;
- schema.txt : liste lisible des services, messages et champs.

Ne lit que le fichier .exe sur le disque (pas la mémoire du jeu).

Usage : python extraire_schema.py [chemin\\vers\\StarCitizen.exe]
"""

import mmap
import re
import sys
from pathlib import Path

from google.protobuf import descriptor_pb2

EXE_DEFAUT = r"C:\Program Files\Roberts Space Industries\StarCitizen\LIVE\Bin64\StarCitizen.exe"
ICI = Path(__file__).resolve().parent

# Numéro de champ -> type de fil attendu dans FileDescriptorProto.
CHAMPS_FDP = {1: 2, 2: 2, 3: 2, 4: 2, 5: 2, 6: 2, 7: 2, 8: 2, 9: 2, 10: 0, 11: 0, 12: 2, 14: 0}


def lire_varint(buf, i):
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


def longueur_descripteur(buf, debut, maxi=4_000_000):
    """Parcourt les champs d'un FileDescriptorProto jusqu'au premier octet incohérent."""
    i, fin = debut, min(len(buf), debut + maxi)
    while i < fin:
        try:
            tag, j = lire_varint(buf, i)
        except ValueError:
            break
        champ, fil = tag >> 3, tag & 7
        if CHAMPS_FDP.get(champ) != fil:
            break
        if fil == 0:
            try:
                _, j = lire_varint(buf, j)
            except ValueError:
                break
        else:
            try:
                n, j = lire_varint(buf, j)
            except ValueError:
                break
            j += n
            if j > fin:
                break
        i = j
    return i - debut


def chercher_descripteurs(data):
    trouves = {}
    for m in re.finditer(rb"[\w/.\-]{3,200}\.proto", data):
        nom = m.group(0)
        debut = m.start()
        # Un descripteur commence par 0x0A <longueur> <nom>.
        for taille_len in (1, 2):
            d = debut - 1 - taille_len
            if d < 0 or data[d] != 0x0A:
                continue
            try:
                n, j = lire_varint(data, d + 1)
            except ValueError:
                continue
            if j != debut or n != len(nom):
                continue
            longueur = longueur_descripteur(data, d)
            fdp = descriptor_pb2.FileDescriptorProto()
            try:
                fdp.ParseFromString(bytes(data[d:d + longueur]))
            except Exception:
                continue
            if fdp.name and (fdp.message_type or fdp.service or fdp.enum_type):
                ancien = trouves.get(fdp.name)
                if ancien is None or fdp.ByteSize() > ancien.ByteSize():
                    trouves[fdp.name] = fdp
    return trouves


def fermeture(noms, tous):
    """Ajoute récursivement les dépendances disponibles."""
    vus, pile = [], list(noms)
    while pile:
        n = pile.pop()
        if n in vus or n not in tous:
            continue
        vus.append(n)
        pile.extend(tous[n].dependency)
    return vus


def ordre_topologique(noms, tous):
    ordre, faits = [], set()

    def visite(n):
        if n in faits or n not in tous:
            return
        faits.add(n)
        for d in tous[n].dependency:
            visite(d)
        ordre.append(n)

    for n in noms:
        visite(n)
    return ordre


TYPES = {v: k[5:].lower() for k, v in descriptor_pb2.FieldDescriptorProto.Type.items()}


def decrire(fdp, sortie):
    sortie.append(f"// ===== {fdp.name}  (package {fdp.package})")
    for s in fdp.service:
        sortie.append(f"service {s.name} {{")
        for m in s.method:
            cs = "stream " if m.client_streaming else ""
            ss = "stream " if m.server_streaming else ""
            sortie.append(f"  rpc {m.name}({cs}{m.input_type}) returns ({ss}{m.output_type});")
        sortie.append("}")

    def msg(m, ind):
        sortie.append(f"{ind}message {m.name} {{")
        for e in m.enum_type:
            enum(e, ind + "  ")
        for n in m.nested_type:
            msg(n, ind + "  ")
        for f in m.field:
            t = f.type_name or TYPES.get(f.type, str(f.type))
            rep = "repeated " if f.label == 3 else ""
            sortie.append(f"{ind}  {rep}{t} {f.name} = {f.number};")
        sortie.append(f"{ind}}}")

    def enum(e, ind):
        sortie.append(f"{ind}enum {e.name} {{")
        for v in e.value:
            sortie.append(f"{ind}  {v.name} = {v.number};")
        sortie.append(f"{ind}}}")

    for e in fdp.enum_type:
        enum(e, "")
    for m in fdp.message_type:
        msg(m, "")
    sortie.append("")


def main():
    exe = Path(sys.argv[1] if len(sys.argv) > 1 else EXE_DEFAUT)
    print(f"Lecture de {exe} ...")
    with open(exe, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        tous = chercher_descripteurs(data)
    print(f"{len(tous)} descripteurs protobuf trouvés.")

    cibles = [n for n, f in tous.items() if f.package.startswith("sc.game.telemetry")]
    if not cibles:
        print("Aucun descripteur sc.game.telemetry trouvé. Paquets 'sc.game' présents :")
        for n, f in sorted(tous.items()):
            if f.package.startswith("sc.game"):
                print("  ", f.package, n)
        sys.exit(1)

    noms = ordre_topologique(fermeture(cibles, tous), tous)
    manquants = {d for n in noms for d in tous[n].dependency if d not in tous}
    # Les types google/protobuf/* standard sont fournis par la bibliothèque protobuf.
    manquants = {d for d in manquants if not d.startswith("google/protobuf/")}
    if manquants:
        print("Attention, dépendances introuvables :", ", ".join(sorted(manquants)))

    fds = descriptor_pb2.FileDescriptorSet()
    fds.file.extend(tous[n] for n in noms)
    (ICI / "schema.pb").write_bytes(fds.SerializeToString())

    texte = [f"// Schéma extrait de {exe}", ""]
    for n in noms:
        decrire(tous[n], texte)
    (ICI / "schema.txt").write_text("\n".join(texte), encoding="utf-8")

    print("Fichiers enregistrés :", *noms, sep="\n  ")
    print(f"-> {ICI / 'schema.pb'}\n-> {ICI / 'schema.txt'}")


if __name__ == "__main__":
    main()
