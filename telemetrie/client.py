"""Client de la télémétrie locale de Star Citizen (gRPC, 127.0.0.1:2942).

Prérequis :
  - dans LIVE\\user.cfg : grpc.client.server.enabled = 1
  - python -m pip install grpcio protobuf
  - schema.pb à côté de ce script (python extraire_schema.py)

Usage :
  python client.py            tableau de bord en direct dans la console
  python client.py --json     chaque message brut en JSON (une ligne par message)
  python client.py --hote 127.0.0.1:2942
"""

import argparse
import collections
import json
import os
import re
import sys
import time
from pathlib import Path

import grpc
from google.protobuf import descriptor_pb2, descriptor_pool, json_format, message_factory

ICI = Path(__file__).resolve().parent
METHODE = "/sc.game.telemetry.v1.GameTelemetryService/TelemetryStream"


def charger_types(chemin=ICI / "schema.pb"):
    if not chemin.exists():
        sys.exit(f"{chemin} introuvable : lance d'abord  python extraire_schema.py")
    fds = descriptor_pb2.FileDescriptorSet.FromString(chemin.read_bytes())
    pool = descriptor_pool.DescriptorPool()
    for f in fds.file:
        pool.Add(f)
    def classe(nom):
        return message_factory.GetMessageClass(pool.FindMessageTypeByName(nom))
    return classe("sc.game.telemetry.v1.TelemetryStreamRequest"), classe("sc.game.telemetry.v1.TelemetryStreamResponse")


def en_dict(msg):
    # Inclut les champs à 0 / false (sinon omis par proto3) pour distinguer « 0 » de « absent ».
    return json_format.MessageToDict(msg, preserving_proto_field_name=True,
                                     always_print_fields_with_no_presence=True)


def fusionner(etat, nouveau):
    """Les messages peuvent ne contenir qu'une partie de l'état : on garde le dernier connu."""
    for k, v in nouveau.items():
        if isinstance(v, dict) and isinstance(etat.get(k), dict):
            fusionner(etat[k], v)
        else:
            etat[k] = v


def g(d, *chemin, defaut=None):
    for c in chemin:
        if not isinstance(d, dict) or c not in d:
            return defaut
        d = d[c]
    return d


def court(enum_val, prefixe):
    if not isinstance(enum_val, str):
        return "-"
    return enum_val.removeprefix(prefixe).lower()


def sans_id(nom):
    """GLSN_Shiv_950481695588 -> GLSN_Shiv (retire l'identifiant d'entité)."""
    return re.sub(r"_\d{6,}$", "", nom or "") or "-"


def jauge(x):
    if not isinstance(x, dict):
        return "-"
    cur, mx = x.get("current", 0.0), x.get("max", 0.0)
    if mx == 1.0:  # certaines jauges (O2) sont des fractions 0..1
        return f"{cur:.0%}"
    return f"{cur:.0f}/{mx:.0f}" if mx else f"{cur:.1f}"


def num(v, fmt="{:.0f}", unite=""):
    return "-" if v is None else fmt.format(v) + unite


def tableau(etat, nb, debit, evenements):
    v = g(etat, "vehicle", "state", defaut={})
    inst = g(v, "flight", "instruments", defaut={})
    fl_state = g(v, "flight", "state", defaut={})
    pwr = g(v, "power", defaut={})
    ann = g(v, "annunciators", defaut={})
    a = g(etat, "actor", defaut={})
    vit = g(a, "vitals", defaut={})
    st = g(a, "state", defaut={})
    env = g(a, "environment", defaut={})
    w = g(etat, "weapons", defaut={})

    l = []
    l.append(f"=== Télémétrie Star Citizen  |  messages : {nb}  |  {debit:.0f}/s  |  Ctrl+C pour quitter")
    l.append("")
    l.append("PERSONNAGE")
    l.append(f"  Santé {jauge(vit.get('health'))}   O2 {jauge(vit.get('oxygen'))}   "
             f"Faim {jauge(vit.get('hunger'))}   Soif {jauge(vit.get('thirst'))}   "
             f"Temp. corps {num(g(vit, 'body_temperature', 'current'), '{:.1f}', ' °C')}")
    l.append(f"  Pouls {num(vit.get('heart_rate'))} bpm   Gravité {num(vit.get('gravity'), '{:.2f}', ' g')}   "
             f"Pression {num(vit.get('pressure'), '{:.2f}')}   Intox {vit.get('intoxication_level', 0)}")
    l.append(f"  Déplacement {court(st.get('locomotion'), 'ACTOR_LOCOMOTION_STATE_')}   "
             f"Rôle {court(st.get('crew_role'), 'ACTOR_CREW_ROLE_')}   Siège {sans_id(st.get('seat_name'))}   "
             f"aUEC {st.get('uec_balance', '-')}")
    l.append(f"  Ext. {num(env.get('external_temperature'), '{:.1f}', ' °C')}   "
             f"Radiation {num(env.get('ambient_radiation_rate'), '{:.2f}')}   "
             f"Air respirable {'oui' if env.get('breathable_atmosphere') else 'non'}")
    l.append("")
    if v:
        l.append(f"VAISSEAU  {sans_id(v.get('class_name') or v.get('name', '?'))}  "
                 f"({v.get('manufacturer') or '-'}, {court(v.get('type'), 'VEHICLE_TYPE_')})")
        boost = inst.get("boost", {})
        l.append(f"  Vitesse {num(inst.get('speed'), '{:.0f}', ' m/s')}   Cap {num(inst.get('heading'), '{:.0f}', '°')}   "
                 f"Alt. {num(inst.get('altitude'), '{:.0f}', ' m')}   Radar alt. {num(inst.get('radar_altitude'), '{:.0f}', ' m')}   "
                 f"V/S {num(inst.get('vertical_speed_indicator'), '{:.1f}', ' m/s')}")
        gm = inst.get("g_meter") or {}
        l.append(f"  G {num(gm.get('current'), '{:.1f}')} (max {num(gm.get('max'), '{:.1f}')})   Hydrogène {num(inst.get('hydrogen_fuel'), '{:.1%}')}   "
                 f"Quantum {num(inst.get('quantum_fuel'), '{:.1%}')}   "
                 f"Boost {'ON' if boost.get('engaged') else 'off'} réserve {num(boost.get('reserves'), '{:.0%}')}")
        l.append(f"  Posé {'oui' if fl_state.get('is_landed') else 'non'}   "
                 f"Train {court(fl_state.get('gear'), 'VEHICLE_COMPONENT_DEPLOYMENT_STATE_')}   "
                 f"Lumières {'on' if v.get('lights_enabled') else 'off'}   "
                 f"Porte {court(g(v, 'doors', 'open_state'), 'DOOR_OPEN_STATE_')}/"
                 f"{court(g(v, 'doors', 'lock_state'), 'DOOR_LOCK_STATE_')}")
        actifs = [k for k, on in pwr.items() if on]
        l.append(f"  Alimenté : {', '.join(actifs) if actifs else '-'}")
        alertes = [f"{k.upper()}={court(s, 'ANNUNCIATOR_STATE_')}" for k, s in ann.items()
                   if s not in ("ANNUNCIATOR_STATE_NOMINAL", "ANNUNCIATOR_STATE_OFF")]
        l.append(f"  Voyants : {' '.join(alertes) if alertes else 'tout nominal'}")
    else:
        l.append("VAISSEAU  (aucun)")
    l.append("")
    if w:
        armes = w.get("weapons", [])
        pretes = sum(1 for x in armes if x.get("ready_to_fire"))
        cm = ", ".join(f"{court(c.get('type'), 'COUNTERMEASURE_TYPE_')} {c.get('amount', 0)}"
                       for c in w.get("countermeasures", []))
        types = collections.Counter(sans_id(x.get("name")) for x in armes)
        l.append(f"ARMES  preset {w.get('preset_name') or w.get('preset_index', '-')}   {pretes}/{len(armes)} prêtes   "
                 f"Cardans {'verrouillés' if g(w, 'settings', 'gimbals_locked') else 'libres'}   Contre-mesures : {cm or '-'}")
        l.append("  " + ", ".join(f"{n}× {t}" for t, n in types.items()))
        l.append("")
    l.append("DERNIERS ÉVÉNEMENTS")
    for t, e in evenements[-5:]:
        l.append(f"  {t}  {e}")
    return "\n".join(l)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--hote", default="127.0.0.1:2942")
    p.add_argument("--json", action="store_true", help="affiche chaque message brut en JSON")
    p.add_argument("--rafraichir", type=float, default=0.25, help="secondes entre deux affichages")
    args = p.parse_args()

    Requete, Reponse = charger_types()
    os.system("")  # active les séquences ANSI dans la console Windows

    while True:
        canal = grpc.insecure_channel(args.hote)
        flux = canal.unary_stream(METHODE, request_serializer=Requete.SerializeToString,
                                  response_deserializer=Reponse.FromString)
        etat, evenements, nb = {}, [], 0
        t0 = dernier = time.monotonic()
        try:
            print(f"Connexion à {args.hote} ...", file=sys.stderr)
            for msg in flux(Requete()):
                nb += 1
                d = en_dict(msg)
                if args.json:
                    print(json.dumps(d, ensure_ascii=False), flush=True)
                    continue
                for e in g(d, "events", "events", defaut=[]):
                    evenements.append((time.strftime("%H:%M:%S"), court(e.get("type"), "GAME_EVENT_TYPE_")))
                d.pop("events", None)
                fusionner(etat, d)
                maintenant = time.monotonic()
                if maintenant - dernier >= args.rafraichir:
                    dernier = maintenant
                    debit = nb / max(maintenant - t0, 1e-6)
                    sys.stdout.write("\x1b[H\x1b[2J" + tableau(etat, nb, debit, evenements) + "\n")
                    sys.stdout.flush()
            print("Flux terminé par le jeu.", file=sys.stderr)
        except grpc.RpcError as e:
            print(f"Erreur gRPC : {e.code().name} — {e.details()}", file=sys.stderr)
        except KeyboardInterrupt:
            print("\nArrêt.")
            return
        finally:
            canal.close()
        print("Nouvelle tentative dans 3 s (jeu fermé ? télémétrie désactivée ?)", file=sys.stderr)
        try:
            time.sleep(3)
        except KeyboardInterrupt:
            return


if __name__ == "__main__":
    main()
