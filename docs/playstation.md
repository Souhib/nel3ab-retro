# Les PlayStation dans la salle

Depuis le 2 décembre 2026, sur la branche `chantier/playstation`, le dépôt
connaît la PlayStation 2, la PlayStation 3 et la PlayStation 4. Rien n'est en
service avant la fusion et la mise en service décrites plus bas, et **aucune
vraie salle n'a encore joué un jeu PlayStation** : les jeux ont tourné au
laboratoire, hors du dépôt, sans worker ni capture de salle.

| Console | Moteur | Au manifeste | Ce que le laboratoire a montré |
|---|---|---|---|
| PlayStation 2 | PCSX2, version pas encore choisie | décrite, **pas jouable**, expérimentale | aucun jeu : pas de BIOS sur la machine |
| PlayStation 3 | RPCS3 0.0.44-20683 | jouable, expérimentale | Naruto Shippuden Ultimate Ninja Storm 3 Full Burst à deux, 30 images par seconde présentées, environ 4,4 cœurs et 2 Go |
| PlayStation 4 | shadPS4 v.0.21.0 | jouable, expérimentale | Cuphead 1.04 et son contenu additionnel à deux, 60 images par seconde présentées, environ 0,55 cœur |

Les trois salles naissent sur le socle des moteurs (`moteurs/socle/`) :
`docker/ps2-room.py`, `ps3-room.py` et `ps4-room.py` ne font qu'appeler
`moteurs.socle.salle.principal`. Elles prennent l'image de la salle Switch,
son Sway, ses quatre manettes virtuelles, sa capture et son son. Le récit et
les mesures sont dans le carnet, entrée « 2 décembre 2026 : les trois
PlayStation » ; la décision est l'ADR D72.

## Installer un moteur

`moteurs/installer.py` copie la racine extraite d'un moteur après avoir
vérifié son empreinte contre la fiche du moteur (`moteurs/<moteur>/moteur.json`,
clé `paquet`). Il refuse un lien qui sort de la racine et n'écrase jamais une
installation : il copie sous `<destination>.partiel`, puis renomme. Il écrit
`PROVENANCE.json` à la racine installée, que le lanceur recopie dans le reçu
de chaque départ. Il sort sur 0 quand il installe, sur 10 quand il refuse.

```
paquet=~/nel3ab-labo/playstation/paquets/rpcs3
python3 moteurs/installer.py rpcs3 "$paquet/root" \
    ~/.local/share/nel3ab/rpcs3-0.0.44-20683 \
    --archive "$paquet/rpcs3-v0.0.44-20683-26c0f450_linux64.AppImage"

paquet=~/nel3ab-labo/playstation/paquets/shadps4
python3 moteurs/installer.py shadps4 "$paquet/root" \
    ~/.local/share/nel3ab/shadps4-v.0.21.0 \
    --archive "$paquet/shadps4-linux-sdl-0.21.0.zip"
```

Il n'extrait pas l'AppImage : la racine vient de l'extraction du laboratoire,
décrite dans sa provenance. L'empreinte de l'exécutable relie cette racine à
l'archive publiée. PCSX2 n'a pas encore de paquet épinglé : `installer.py`
le refuse tant que sa version n'est pas choisie, après l'essai avec le BIOS.

## Le firmware de la PS3

RPCS3 demande le firmware 4.93 de la PS3, installé une fois. Le fichier
`PS3UPDAT.PUP` du laboratoire (`~/nel3ab-labo/playstation/systeme/ps3/`) vient
du serveur de mises à jour de Sony, qui ne publie aucune empreinte ; celle
relevée au téléchargement est `158471fd834f8ea8036136b6aab43cd86c7ba73d79ca30e0af3c0fe0001cf365`.

Au laboratoire, RPCS3 l'a installé dans l'image de la salle par
`rpcs3 --headless --installfw /firmware/PS3UPDAT.PUP` (essais `fw` et `fw2`).
Le succès se lit dans `RPCS3.log`, à la ligne « Successfully installed PS3
firmware version 4.93. » : le code de sortie vaut 134 même quand
l'installation réussit. Le résultat est un dossier `dev_flash` de 195 Mo et
1 075 fichiers, sous `home/.config/rpcs3/` du dossier de données.

Copier ce dossier à une place stable, sans lien, puis le nommer dans
`ps3.json`. Celui que le laboratoire a installé (essais `fw` et `fw2`) est dans
l'emplacement de son essai PS3 :

```
mkdir -p ~/.local/share/nel3ab/rpcs3-firmware-4.93
cp -a ~/nel3ab-labo/playstation/essais/ps3/slot/home/.config/rpcs3/dev_flash \
    ~/.local/share/nel3ab/rpcs3-firmware-4.93/
head -1 ~/.local/share/nel3ab/rpcs3-firmware-4.93/dev_flash/vsh/etc/version.txt
# doit lire : release:04.9300:
```

L'adaptateur refuse un `dev_flash` d'une autre version, et un lien. Il copie
le firmware dans chaque emplacement à son premier lancement, sous un nom
provisoire puis renommé : environ 195 Mo par emplacement. La copie sur le NAS
le laisse de côté.

## Les configurations

Le propriétaire écrit trois fichiers, comme `xbox360.json`. Les unités les
nomment (`NEL3AB_PS2_CONFIG`, `NEL3AB_PS3_CONFIG`, `NEL3AB_PS4_CONFIG`) ; le
worker et le salon y lisent `state`, l'adaptateur tout le reste. Les essais ne les lisent
jamais. Les chemins sont absolus.

| Clé | PS2 | PS3 | PS4 | Ce qu'elle dit |
|---|---|---|---|---|
| `image` | oui | oui | oui | l'image Docker de la salle : celle de `xbox360.json`, l'image de la salle Switch par son empreinte, celle du laboratoire |
| `engine` | oui | oui | oui | le dossier installé par `installer.py`, monté en `/emulator` |
| `state` | oui | oui | oui | la racine des emplacements, `<state>/<titre>/<emplacement>/` |
| `bios` | oui | | | le fichier du BIOS extrait de la PS2 du propriétaire : un fichier ordinaire, pas un lien, mode 0600, au moins 4 Mio ; monté seul, en lecture seule |
| `bios_sha256` | facultative | | | son empreinte, vérifiée à chaque lancement |
| `firmware` | | oui | | le dossier `dev_flash` du firmware 4.93 installé |
| `addcont` | | | facultative | le dossier des contenus additionnels, rangés par titre en majuscules (`<addcont>/CUSA20499/<contenu>/`) ; seul le dossier du titre joué est monté, en lecture seule |
| `refresh_hz` | oui | oui | oui | la cadence de Sway, de 30 à 240 ; 60 par défaut, mais **120** comme les autres salles (le 10 septembre 2026, 60 Hz perdait une image deux fois par seconde) |
| `hold_front_buffer` | oui | oui | oui | vrai ou faux, faux par défaut |
| `captures_s` | oui | oui | oui | une capture d'écran toutes les N secondes, 0 pour aucune, sinon de 10 à 600 ; 30 comme la Xbox 360 |
| `mangohud` | oui | oui | oui | vrai pour compter les images par `/usr/bin/mangohud`, faux par défaut ; un coût de mesure, à garder hors d'une partie ordinaire |
| `cpuset` | oui | oui | oui | les cœurs du moteur, par exemple `"0-2,6-8"` ; absente, le moteur voit toute la machine |

Un exemple pour la PS3, à recopier pour les autres :

```json
{
  "image": "<la valeur de image dans xbox360.json>",
  "engine": "/home/<compte>/.local/share/nel3ab/rpcs3-0.0.44-20683",
  "state": "/home/<compte>/.local/state/nel3ab/ps3",
  "firmware": "/home/<compte>/.local/share/nel3ab/rpcs3-firmware-4.93/dev_flash",
  "refresh_hz": 120,
  "captures_s": 30
}
```

Un BIOS absent, un firmware d'une autre version, un dossier PS4 sans
`eboot.bin` : chaque problème arrête l'adaptateur avant la première commande
Docker, avec un message. La PS2 n'étant pas jouable, `ps2.json` peut attendre
le BIOS ; le salon ignore une configuration absente.

### La règle du BIOS

Seul le BIOS d'une PS2 que le propriétaire possède, extrait par lui. Il sert
au laboratoire seulement, tant que la clé `bios` de `ps2.json` ne nomme pas ce
fichier. Personne n'en cherche ni n'en télécharge. La documentation de PCSX2
décrit l'extraction : un outil lancé sur la PS2 elle-même écrit le BIOS sur une
clé USB.

## Où vont les jeux

Les unités balaient `~/roms/ps3` et `~/roms/ps4`, dans l'ordre du manifeste.
`~/roms/ps2` n'y est pas tant que la PS2 n'est pas jouable. Ces deux dossiers
n'existaient pas encore le 2 décembre 2026 : les créer avant de déposer un
jeu. Un dossier absent se lit comme vide.

### PlayStation 3 : une image ISO, par `/importer`

1. Déposer l'image ISO **déchiffrée** du disque sur `/importer`.
2. Le salon reconnaît un disque PS3 (`PS3_DISC.SFB`, `PS3_GAME/PARAM.SFO`),
   lit son `TITLE_ID` et son `TITLE`, et range le fichier dans `~/roms/ps3`
   avec sa fiche `<fichier>.nel3ab.json`. L'icône du disque
   (`PS3_GAME/ICON0.PNG`) devient l'image du jeu, sans remplacer une image
   déjà posée.
3. La salle l'inscrit par sa fiche. Un `.iso` sans fiche reste sur le chemin
   de Dolphin, qui partage l'extension.

Un disque **chiffré** (une copie brute) attend, « à confirmer », avec un
message : RPCS3 ne le lit qu'avec la clé du disque. L'adaptateur refuse aussi
un disque dont `PS3_GAME/USRDIR/EBOOT.BIN` ne commence pas par `SCE`. Cette
règle n'a été vérifiée que sur un disque déchiffré réel.

### PlayStation 4 : un dossier extrait, inscrit par une commande

La page de dépôt refuse une archive de plus de 64 fichiers, et un jeu PS4 en a
des centaines (543 pour Cuphead). Le propriétaire pose donc le jeu lui-même :

```
~/roms/ps4/CUSA20499/            le jeu : eboot.bin, sce_sys/param.sfo
~/roms/ps4/CUSA20499-UPDATE/     sa mise à jour, que shadPS4 trouve seul
~/roms/ps4/addcont/CUSA20499/    son contenu additionnel, un dossier par contenu
```

`addcont` vaut alors `/home/<compte>/roms/ps4/addcont` dans `ps4.json`. Ni la
mise à jour ni le dossier `addcont` n'ont de fiche : le worker ne les liste
jamais.

Puis il l'inscrit :

```
cd control && NEL3AB_ROM_DIR=<celui de l'unité du salon> \
    uv run python -m nel3ab_control.imports.inscrire ~/roms/ps4/CUSA20499
```

La commande lit `sce_sys/param.sfo` (`TITLE_ID`, `TITLE`, catégorie `gd`), écrit
`CUSA20499.nel3ab.json` à côté du dossier et pose `sce_sys/icon0.png` comme
image. Elle ne lance rien, ne copie rien et ne remplace rien. Elle refuse un
dossier hors du dossier `ps4` de `NEL3AB_ROM_DIR`, un lien n'importe où, une
mise à jour ou un contenu additionnel pris pour un jeu, un dossier sans
`eboot.bin`, et un titre déjà inscrit : shadPS4 range les parties par titre.
Elle dit la version de la mise à jour trouvée à côté. Le worker lit la fiche
à la prochaine ouverture de salle.

Un paquet `.pkg` déposé sur `/importer` reste de côté et nomme cette
commande. Un dossier sans fiche n'est jamais un jeu, ni un dossier qui finit
par `-UPDATE`, `-patch` ou `-mods`.

### PlayStation 2 : plus tard

`/importer` lit déjà le titre d'un disque PS2 dans son `SYSTEM.CNF`
(`SLES_549.45` pour Budokai Tenkaichi 3), mais le met de côté tant que la
console n'est pas jouable.

## Le premier lancement d'un jeu PS3

Le premier lancement d'un titre dans un emplacement neuf coûte, mesuré sur
Naruto au laboratoire :

1. la copie du firmware, environ 195 Mo ;
2. la compilation de 179 modules du jeu, environ 95 s, derrière l'écran de
   démarrage de RPCS3 ;
3. l'installation de 4,7 Go demandée par le jeu, qu'un joueur accepte avec
   Croix ; elle reste dans l'emplacement.

Ensuite, l'écran titre arrive en 55 s environ. Chaque personne paie ce coût
une fois par titre, puisque chaque emplacement a le sien : 4,7 Go de disque
par emplacement pour Naruto. Aucun préchauffage : le propriétaire l'a refusé
le 27 novembre 2026 (ADR D54). Le dossier installé, le firmware et les caches
restent hors de la copie sur le NAS ; les sauvegardes (`dev_hdd0/home`) y
vont.

La salle lance toujours RPCS3 dans le mode « Async Recompiler
(multi-threaded) », réécrit à chaque lancement : le mode par défaut a bloqué
la carte graphique dans 6 essais sur 6. Le prix : la première fois qu'une
scène apparaît, un objet dont le shader n'est pas prêt manque quelques images.

## Ce qu'une partie laisse dans son emplacement

| Fichier | Ce qu'il dit |
|---|---|
| `rpcs3-horodate.log`, `shadps4-horodate.log`, `pcsx2-horodate.log` | la sortie du moteur, chaque ligne datée |
| `journaux/<heure>-<journal>` | le journal propre du moteur de chaque départ, rangé avant le suivant ; huit gardés par nom |
| `demarrages.jsonl` | un reçu par départ : exécutable et provenance, réglages, affichage, manettes ; ses erreurs dans `demarrages.err` |
| `garde.json` | pourquoi la garde a arrêté le moteur, s'il l'a fait (le conteneur sort alors sur 154) |
| `captures/*.png`, `captures/grim.log` | les captures toutes les `captures_s` secondes, et les erreurs de l'outil |
| `performance/` | les relevés de MangoHud, seulement avec `mangohud: true` |
| `emulator.log`, `lifecycle.json`, `exit.json`, `plantages/`, `backups/` | comme pour les autres salles du socle |

Les sauvegardes des joueurs : `pcsx2/PCSX2/memcards` (PS2),
`home/.config/rpcs3/dev_hdd0/home` (PS3), `xdg/shadPS4/home` (PS4). Une partie
PS3 se range sous le nom que le jeu choisit, pas sous le titre du disque :
`BLES01764-NARUTO_STORM3-` pour le disque `BLES01951`.

La boîte noire reconnaît `pcsx2-qt`, `rpcs3`, `shadps4` et `shadPS4:Main`. Elle
ne capture pas de « chute » pour un jeu PS3 à 30 images par seconde : la PS3 a
un plafond de 30 (`boite_noire_plafonds_console`). Un jeu PS3 à 60 qui tombe à
30 n'est donc capturé que si la table des jeux le nomme.

## Ce qui manque, et le restera pour l'instant

- **Pas de bouton PS.** La trame des manettes a 16 boutons et aucun bit pour
  lui. Un dialogue du système qui le demande bloquerait la manette.
- **Pas de Share** sur PS4, ni de balayage du pavé tactile : MOINS en est le
  clic, la touche que shadPS4 y met par défaut.
- **Pas de pression** des boutons (PS2), pas de mouvement (PS3, PS4), et des
  gâchettes L2 et R2 tout ou rien.
- **Une image 4:3 entre deux bandes noires.** La sortie de Sway fait toujours
  1280x720 : un jeu PS2 en 4:3 y arrive avec ses bandes.
- **Des textes du système qui peuvent manquer** sur PS4. shadPS4 n'a ni les
  polices ni les modules système d'une vraie PS4 : il les imite (HLE).
- **Un jeu PS4 qui demande à redémarrer termine la salle.** shadPS4 relance
  un enfant et sort sur 0.
- **Aucun verrou.** Deux salles PlayStation ensemble, ou une à côté d'une salle
  Switch, n'ont pas été mesurées.
- **Les places 3 et 4** n'ont été essayées sur aucune des trois consoles.

## Refaire la série de la carte graphique

Le banc du 2 décembre 2026 est dans `~/nel3ab-labo/playstation/essais/gpu/`.
Son mode d'emploi est `refaire-la-serie.md`, son rapport `rapport.md`. Il ne
touche ni au dépôt, ni aux services, ni à Jellyfin. Le refaire avant de
changer de version de RPCS3, avant d'essayer un réglage contre le blocage
(le plan `plans2/b3-reglage.json` est écrit), ou pour mettre shadPS4 sous les
mêmes sondes (le plan d'endurance le contient).

D'abord les essais du banc, sans conteneur :

```
cd ~/nel3ab-labo/playstation/essais/gpu
python3 -I outils/tests/test_garde.py
python3 -I outils/tests/test_gpu_metrics.py
python3 -I outils/tests/test_titre.py
```

Puis une série entière, d'une commande, quand aucune salle ne joue :

```
setsid nohup bash outils/lancer-serie.sh serie3 t3 plans2/b1-identification.json \
    plans2/b2-resolution.json plans2/b3-reglage.json plans2/b4-endurance.json \
    > serie3.out 2>&1 < /dev/null &
```

`touch serie3/ARRET` l'arrête après le run en cours. À la fin, `serie3/table.txt`
donne chaque bras et `serie3/voisins.txt` ce que chaque blocage a coûté aux
canaris. La garde arrête tout dès qu'un worker, un transcodage Jellyfin ou un
travail de CI apparaît, et la série s'arrête à 10 remises à zéro de la carte.

Ce qu'elle prouve : quel pipeline tourne quand la carte se bloque (le rapport
de RADV), si le travail est lent ou sans fin, combien de runs bloquent dans
chaque mode, et ce que perdent deux imitations des voisins. Ce qu'elle ne
prouve pas : une cadence (elle compte des blocages), ni ce que perdraient
Jellyfin ou une vraie salle. Ses comptes sont petits : 0 blocage en 12 runs
laisse une borne haute de 26,5 % par run.

Le noyau garde l'état de la carte après une remise à zéro (le devcoredump),
lisible par root seulement, un à la fois, effacé au bout d'environ cinq
minutes. Pour le garder, le propriétaire lance avec sudo, dans un second
terminal, avant une série :

```
sudo bash ~/nel3ab-labo/playstation/essais/gpu/outils/capturer-devcoredump.sh
```

Ce script n'a jamais tourné ; il ne lit et ne libère que le devcoredump.

## Mettre en service, et revenir en arrière

L'ordre compte. Un worker d'avant lirait une fiche `ps3` comme une console
inconnue et donnerait le disque à Dolphin ; il ne listerait pas les dossiers
PS4.

1. Fusionner `chantier/playstation` dans `main` par `git merge --ff-only`,
   quand aucune salle ne joue.
2. Construire le worker (`cd core && cargo build --release -p nel3ab-worker`)
   **avant** d'installer les unités. Rien ne redémarre à cette étape.
3. `sudo bash deploy/mettre-en-service.sh` : il installe les unités, vérifie
   que le salon s'importe, puis redémarre ensemble le salon, la boîte noire et
   Caddy. Le salon doit tourner avec le nouveau code avant qu'une salle tourne
   avec le nouveau worker : un salon d'avant ne connaît pas les consoles `ps3`
   et `ps4` qu'un nouveau worker annonce. La boîte noire lit les noms des
   moteurs dans le manifeste à son démarrage.
4. Les salles prennent le nouveau worker à leur prochain démarrage ; une salle
   ouverte pendant la mise en service garde l'ancien jusqu'à sa fermeture.
5. Installer les moteurs et le firmware, écrire `ps3.json` et `ps4.json`,
   créer `~/roms/ps3` et `~/roms/ps4`, y mettre les jeux.
6. `just deploy-check`, puis la preuve dans une vraie salle : un jeu PS3 et un
   jeu PS4 lancés depuis le salon, l'image reçue par les pages, chaque manette
   lue dans le jeu, le son, un arrêt propre (`window_closed` dans
   `lifecycle.json`), une partie reprise.

**Retirer les jeux sans toucher au code.** Déplacer chaque jeu, avec sa
fiche et son image, hors de `~/roms/ps3` et `~/roms/ps4`. Pas la fiche seule :
une image ISO restée sans sa fiche partirait chez Dolphin, comme un jeu « ? ».
Le worker ne liste plus ces jeux à la prochaine ouverture de salle. Les
emplacements restent sous `state`.

**Revenir au code d'avant.** Dans l'ordre inverse : d'abord les unités sans
`~/roms/ps3` ni `~/roms/ps4`, ou les jeux retirés, puis l'ancien worker, puis
le salon et la boîte noire. Un ancien worker devant une fiche `ps3`
proposerait le disque à Dolphin. Ce retour n'a pas été essayé.
