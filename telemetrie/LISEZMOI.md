# Télémétrie locale Star Citizen

Lit le flux gRPC officiel du jeu (`127.0.0.1:2942`, `sc.game.telemetry.v1.GameTelemetryService`) : vaisseau, armes, personnage, événements, retour de force.

## Mise en place

1. Dans `LIVE\user.cfg` : `grpc.client.server.enabled = 1`. Au lancement, `Game.log` doit afficher `Services configured: 1 ... 127.0.0.1:2942`.
2. `python -m pip install grpcio protobuf`
3. `python extraire_schema.py` : extrait le schéma de `StarCitizen.exe` vers `schema.pb` et `schema.txt`. Relance-le après chaque patch.

## Utilisation

- `python client.py` : tableau de bord en direct dans la console.
- `python client.py --json` : un message JSON par ligne. Exemple : `python client.py --json > capture.jsonl`.

Le client se reconnecte tout seul si le jeu est fermé ou relancé.

`schema.txt` liste tous les champs disponibles. En 4.10, il n'y a pas de valeurs de boucliers : seulement le voyant `SHLD` et l'alimentation des générateurs.
