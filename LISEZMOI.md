# Scan SC

Application Windows qui lit le HUD de Star Citizen et annonce à voix haute :

- le minerai et le nombre de rochers après un ping, ou la ferraille et son nombre de panneaux (multiples de 2 000) ;
- le vaisseau ciblé : nom ou modèle, faction, distance et signatures IR, EM et CS (ligne du haut du panneau) ;
- l'élément choisi sur l'écran de scan du cockpit et sa faction.

L'onglet **Plans** reprend Plans SC : plans obtenus, où les farmer et réputation.

Elle ne lit que l'écran et l'état des touches et boutons. Elle ne touche ni à la mémoire du jeu ni à ses fichiers, et n'envoie aucune entrée au jeu.
Ce n'est pas un outil validé par CIG : demande confirmation au support RSI en cas de doute.

## Lancer

Installe l'application avec `Installateur Scan SC.exe`, puis lance-la depuis le raccourci. Attends « Prêt », puis clique sur Démarrer. Le jeu doit être en mode sans bordure.

Une fois installée, l'application garde ses données dans `%LOCALAPPDATA%\Scan SC\data`. À la première installation, l'installateur cherche une ancienne copie de Scan SC (Bureau, Documents, Téléchargements, OneDrive, puis racine des disques) et propose d'en reprendre le dossier `data` ; tu peux aussi choisir le dossier à la main. `Scan SC.exe` lancé depuis ce dossier reste une copie portable qui utilise `data` à côté de lui : les deux ne se synchronisent pas.

Depuis les sources : `python -m pip install numpy pillow edge-tts pywebview grpcio protobuf`, puis `python application.py`. Sans pywebview, l'application s'ouvre dans le navigateur.

Pour reconstruire le `.exe` après une modification : `build_exe.bat`.

## Mises à jour

L'application installée regarde la dernière Release de [github.com/lunelfe/scan-sc](https://github.com/lunelfe/scan-sc/releases) au démarrage, puis toutes les 6 heures. Si une version plus récente existe, elle télécharge son installateur en arrière-plan et vérifie sa taille et son empreinte SHA-256 données par GitHub. Un bandeau propose alors « Redémarrer et mettre à jour » ; sinon, la mise à jour s'installe à la fermeture de l'app. Rien n'est envoyé à GitHub à part la demande de la dernière version. Une copie portable ou les sources affichent seulement un lien vers la page de téléchargement.

Pour publier une version :

1. Change `VERSION` dans `version.py`.
2. Lance `build_installer.bat` (il reconstruit le `.exe`, puis l'installateur avec cette version).
3. Publie l'installateur dans une Release dont le tag est `v` suivi de la version, avec un nom de fichier qui commence par `Installateur` :

       gh release create v1.3.0 "Installateur Scan SC.exe" --title "Scan SC 1.3.0"

## Onglets

- **Scan** : démarrage, journal des annonces et analyse d'une image enregistrée.
- **Voix** : voix Windows ou en ligne, effet, préréglage style Jarvis, vitesse, hauteur, volume et phrase de test. La hauteur n'est pas réglable sur les voix « Desktop ».
- **Lecture** : ce qui est annoncé.
- **Déclencheur** : touche ou bouton de joystick, lecture continue, délai de répétition.
- **Télémétrie** : flux officiel du jeu (127.0.0.1:2942, lecture seule), avec santé, O2, vaisseau, carburant, armes et voyants. Il est affiché en direct, dans un overlay à part (jauges, vaisseau, voyants : déplaçable, transparent, verrouillable) et en annonces vocales (santé, oxygène ou carburant bas, impact, missile, défaut majeur, à terre). Il faut `grpc.client.server.enabled = 1` dans `LIVE\user.cfg`. Le format est extrait de `StarCitizen.exe` puis relu après chaque patch. La carte « Corps » de l'overlay peut montrer ton personnage : une image ou un modèle 3D `.glb` choisi dans l'onglet (exporté avec StarFab puis Blender, sans compression Draco). Il est copié dans `data\perso_corps.*` et prend la couleur de la santé. Le flux ne donne que la santé globale, pas celle de chaque membre. Au centre, le vaisseau occupé s'affiche en 3D (hologramme qui tourne) à la place de son image : il est exporté de `Data.p4k` une fois par vaisseau par StarBreaker (outil communautaire, `outils\starbreaker.exe` à côté de l'app ou chemin réglé dans l'onglet), en tâche de fond, puis gardé dans `data\vaisseaux_3d`. En attendant, ou sans StarBreaker, l'image reste.
  - **PTU 5.0** : Scan SC suit la version qui tourne (LIVE, PTU…, d'après le `Game.log` le plus récent) et lit son propre format. Le PTU ajoute les boucliers (par face), la coque, le master mode (NAV/SCM), le saut quantique (destination, temps et distance restants), le mode de l'opérateur, la position (lieu, juridiction, zone d'armistice), le contrat suivi, le CrimeStat et une ligne d'infos du jeu (état, FPS, ping, serveur). Ces cartes restent cachées sur LIVE. Il y a de nouvelles annonces : boucliers faibles, fin du saut quantique, CrimeStat en hausse, entrée et sortie de zone d'armistice. Le PTU exige une **phrase secrète** (`authorization: Bearer …`). Scan SC la lit dans `server.game.telemetry.passphrase` de `user.cfg` s'il y en a une, sinon dans le profil du jeu (`user\client\0\Profiles\default\attributes.xml`, créée quand « Game Telemetry » est activé dans les options). Elle est relue à chaque connexion et n'est jamais écrite dans le journal.
  - **Game.log (LIVE)** : le flux de LIVE 4.10 ne donne ni la juridiction ni les contrats. Scan SC suit donc aussi le `Game.log` de la version qui tourne, en lecture seule, et reconnaît les notifications du HUD en français (dans leurs différentes formulations) et en anglais : juridiction, entrée et sortie de zone d'armistice, contrat accepté et objectif en cours (le plus récent ; il disparaît quand le contrat est terminé, échoué ou abandonné), crime commis (annonce « Crime commis. »). Ces infos ne remplissent que les champs que la télémétrie laisse vides : sur PTU, ce sont les données du flux qui s'affichent. Le log ne donne ni le niveau de CrimeStat ni le lieu exact.
  - **Blessures** : la télémétrie (LIVE comme PTU) ne donne que la santé globale. Scan SC lit donc les notifications « Blessure … détectée - zone - Traitement de niveau N requis » du `Game.log`. La carte Corps affiche une pastille T1 (rouge), T2 (orange) ou T3 (jaune) sur la tête, le torse, les bras et les jambes de l'image par défaut, et la liste en bas de carte (seulement la liste avec une image ou un modèle personnalisés). Une annonce dit la zone et le niveau. Les blessures s'effacent au lit médical, à la mort, à la réapparition et au retour au menu ; le jeu ne note pas les soins faits sur place (MedPen, Multi-Tool), donc une blessure soignée ainsi reste affichée jusque-là.
- **Plans** : suivi local des plans de fabrication, lu dans les journaux du jeu.
- **Fabrication** : recettes en cases à cocher, recherche inversée (je coche mes ressources, l'app dit ce que je peux fabriquer) et liste de courses.

Les réglages sont enregistrés dans `data\reglages.json`.

## Catalogue des plans

Le catalogue vient de [star-citizen.wiki](https://star-citizen.wiki). Quand ce site est en retard sur la version du jeu installée, « Mettre à jour le catalogue » lit les plans, les missions et les rangs dans `Data.p4k`, en lecture seule, à condition d'avoir StarBreaker (`outils\starbreaker.exe` à côté de l'app, ou son chemin dans le réglage `starbreaker`). Sans StarBreaker, l'app garde le catalogue livré avec elle s'il est plus récent que celui du site. Si un patch change les seuils de réputation, les rangs choisis gardent leur nom et prennent le nouveau seuil.

## Traduction du jeu

Dans l'onglet **Plans** :

- **Marquer mes plans en jeu** : dans les listes « Blueprints possibles » des missions, les plans obtenus passent en couleur avec « (acquis) ». Les titres affichent `[BP 2/5]` ou `[BP acquis]`. LIVE et PTU.
- **Mettre à jour la traduction** : télécharge le pack FR enrichi du LIVE (fplantinet/starcitizen-traduction-fr), traduit ses libellés restés en anglais, ajoute au PTU les textes manquants (404-VerseTrad), puis marque les plans.

Le marquage se refait seul quand l'app trouve un nouveau plan dans les journaux. Le jeu ne lit sa traduction qu'au lancement : si Star Citizen est ouvert, le fichier est installé dès que le jeu est fermé.

Les fichiers de base, sans marquage, sont dans `data\traduction`. Le marquage repart toujours de ces bases.

## Overlay des prix

Dans l'onglet **Prix**, « Ouvrir l'overlay » affiche une petite fenêtre toujours au-dessus du jeu (mode sans bordure). Elle lit l'écran toutes les 2 secondes et montre :

- pour les minerais lus sur le panneau de scan d'un rocher (avec leur pourcentage) ou trouvés par la signature d'un ping : le meilleur prix brut et raffiné par SCU, et où les vendre ;
- pour les objets dont le nom apparaît à l'écran, par exemple au rayon tracteur : le prix en boutique et de revente.

Fais glisser l'overlay pour le déplacer. Sa taille, l'opacité, la taille du texte et les prix affichés se règlent dans l'onglet. « Verrouiller » laisse passer les clics vers le jeu. L'overlay ne prend jamais le focus du jeu.

Les prix viennent d'UEX (api.uexcorp.space), des relevés communautaires qui peuvent avoir du retard sur le jeu. Ils sont gardés dans `data\prix.json` et rafraîchis toutes les 6 heures. La valeur totale d'un rocher n'est pas calculée : le jeu n'affiche pas de volume en SCU.

## Voix en ligne

Elles utilisent le paquet `edge-tts` (`python -m pip install edge-tts`), un outil non officiel. Le texte annoncé est envoyé à un service Microsoft et Internet est nécessaire. Sans connexion, l'application revient à une voix Windows. Les voix Windows restent locales.

## Données

- `signatures.json` : signatures de minerais, valeurs communautaires à revérifier après chaque patch. Le `.exe` utilise en priorité le fichier placé à côté de lui.
- `vaisseaux.json` : modèles de vaisseaux, tirés de l'API star-citizen.wiki.

Si une annonce manque, coche « Garder les captures » : les images vont dans le dossier `debug` des données, puis utilise « Analyser une image… ».

## Tests

    python test_scan.py
    python test_plans.py
    python test_mise_a_jour.py
