# Les PlayStation dans la salle

Depuis le 2 décembre 2026, sur la branche `chantier/playstation`, le dépôt
connaît la PlayStation 2, la PlayStation 3 et la PlayStation 4. Depuis le
3 décembre, les trois sont jouables au manifeste, et en service depuis
20:57 UTC (section « Mettre en service »). Elles étaient « à l'essai » du 2
au 4 décembre ; le 4, le propriétaire a demandé de retirer la mention (ADR
D72, amendement du 4 décembre). Ce qui reste à prouver est dans « Ce qui
manque », plus bas. Au labo, les trois adaptateurs ont joué leur jeu à deux,
sans worker ni capture de salle ; la preuve dans une vraie salle a sa
section plus bas.

| Console | Moteur | Au manifeste (4 décembre 2026) | Ce que le laboratoire a montré (3 décembre 2026) |
|---|---|---|---|
| PlayStation 2 | PCSX2 v2.9.206, une version de développement, pas encore épinglée | jouable, à l'essai jusqu'au 4 décembre | Budokai Tenkaichi 3 à deux ; un combat de 3 minutes à 50,00 images par seconde de Sway, 2,03 cœurs et 1,01 Go au plus |
| PlayStation 3 | RPCS3 0.0.44-20683 | jouable, à l'essai jusqu'au 4 décembre | Naruto Shippuden Ultimate Ninja Storm 3 Full Burst à deux ; 29,97 images par seconde présentées, 4,95 à 4,97 cœurs et 2,0 Go au plus en combat ; deux salles en même temps |
| PlayStation 4 | shadPS4 v.0.21.0 | jouable, à l'essai jusqu'au 4 décembre | Cuphead 1.04 et son contenu additionnel à deux ; 59,98 images par seconde de Sway, 1,92 cœur et 3,61 Go au plus |

Les images par seconde viennent de l'enregistreur du labo et de MangoHud,
pas d'une page : le labo n'a ni la capture de la salle ni la boîte noire.
Les mesures PS2 et PS4 ont été prises pendant un transcodage Jellyfin.

Les trois salles naissent sur le socle des moteurs (`moteurs/socle/`) :
`docker/ps2-room.py`, `ps3-room.py` et `ps4-room.py` ne font qu'appeler
`moteurs.socle.salle.principal`. Elles prennent l'image de la salle Switch,
son Sway, ses quatre manettes virtuelles, sa capture et son son. Le récit et
les mesures sont dans le carnet, entrées « 2 décembre 2026 : les trois
PlayStation » et « 3 décembre 2026 : la nuit des PlayStation ». Les
décisions sont l'ADR D72, avec ses amendements, l'ADR D73 pour le partage
d'un titre PS3, et l'ADR D75 pour les réglages par jeu de RPCS3. L'ADR D81,
pas encore en service, met LittleBigPlanet en ligne sur un serveur local
(section « LittleBigPlanet en ligne : l'atelier »). L'ADR D86, sur la
branche `integration/sauvegardes-multiples` au 8 décembre, donne jusqu'à
cinq sauvegardes par personne et par jeu (section « Plusieurs sauvegardes par
jeu »).

## Vraie salle (3 décembre)

Le 3 décembre 2026, le worker de la branche (construit à 08:36 UTC sur
4977280) a servi une salle 9 sur les ports 8390 et 8391, avec ses propres
dossiers d'état, de sauvegardes et de session, à deux pages Chrome. Les
fiches des jeux ont été écrites par le code du salon lui-même : l'import pour
les disques PS2 et PS3, la commande `inscrire` pour le dossier PS4. Les
dossiers de la preuve sont dans `~/nel3ab-labo/playstation/essais/vraie-salle/`
(`rapport.md`, `journaux/`, `ecrans/`).

| | PS2, Budokai Tenkaichi 3 | PS3, Naruto Storm 3 | PS4, Cuphead |
|---|---|---|---|
| Images reçues par la page | 49,96 par seconde (PAL), aucun arrêt | 29,99 par seconde, aucun arrêt, pire écart 79 ms | 60,0 par seconde, aucun arrêt, pire écart 27 ms |
| Chaque place commande son joueur | oui : menu des langues, sélection, combat | oui : menu, saut et course en combat | oui : Mugman et Cuphead |
| Son | 284 s, un trou | 216 s, aucun trou | 192 s, un trou |
| Arrêt | code 0 en 0,5 s, rien dans `plantages/` | code 0 en 1,5 s | code 0 en 0,8 s |
| Sauvegarde gardée | cartes mémoire, NVM inchangé | `STORM3.S` identique dans la copie | `memory.dat` identique dans la copie |

Le worker a lancé à chaque fois le script de salle de la branche
(`docker/ps{2,3,4}-room.py`, lu dans `/proc` de son enfant). La PS3 est
partie en écrivain du partage, sans demande d'installation, avec 190 modules
chargés et aucun compilé : l'installation et la compilation du matin
servaient encore. Aucune ligne `amdgpu` dans le journal du noyau pendant les
deux fenêtres.

Ce que cette preuve n'a pas montré :

- l'écran de chargement avec le dessin de la console, et le lancement par le
  bouton de la page : sans salon, la page ne reçoit pas l'annonce du
  lancement, et le jeu a été lancé par le port de contrôle, comme le salon le
  fait ;
- la boîte noire qui nomme les moteurs PlayStation : celle qui tourne lit le
  code de `main`, qui ne les connaît pas encore (la liste de la branche a été
  vérifiée par import) ;
- les places 3 et 4, deux salles PlayStation à la fois dans le worker, et une
  partie pendant un transcodage de Jellyfin (aucun n'a eu lieu).

Deux remarques sans gravité, notées pour plus tard : le journal du worker
ne nomme pas le script de salle qu'il lance, et toutes les salles externes
nomment leurs conteneurs `nel3ab-switch-…`, si bien qu'une salle PS3 a l'air
d'une salle Switch dans `docker ps`. Depuis le 3 décembre au soir (ADR D74),
le worker écrit « lancement de la salle externe » avec la console et le
script. Le nom des conteneurs reste : rien de vivant ne lit son préfixe (la
boîte noire et le ménage des orphelins lisent l'étiquette
`nel3ab.room-root`), et le changer réécrirait chaque fichier doré ; la raison
est écrite dans `moteurs/socle/salle.py`.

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
l'archive publiée.

**PCSX2 a son paquet épinglé depuis le 3 décembre 2026** : la v2.9.206,
celle de la preuve avec le BIOS du propriétaire. Son AppImage, sa
provenance et sa racine extraite sont dans
`~/nel3ab-labo/playstation/paquets/pcsx2-2.9.206/`, et la commande est la
même que pour RPCS3 :

```bash
paquet=~/nel3ab-labo/playstation/paquets/pcsx2-2.9.206
python3 moteurs/installer.py pcsx2 "$paquet/root" \
    ~/.local/share/nel3ab/pcsx2/v2.9.206 \
    --archive "$paquet/pcsx2-v2.9.206-linux-appimage-x64-Qt.AppImage"
```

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

L'adaptateur refuse un `dev_flash` d'une autre version, et un lien. Depuis
le 2 décembre au soir (ADR D73), il **monte** ce dossier en lecture seule
dans chaque salle, là où RPCS3 le cherche, et ne le copie plus. RPCS3 n'y
écrit rien : au labo, ses 1 075 fichiers ont gardé leur empreinte, leur mode
et leur date après 12 départs. Son registre est dans `dev_flash2`, qui reste
dans chaque emplacement. Un emplacement d'avant garde sa propre copie,
cachée sous le montage, jamais lue.

## Les configurations

Le propriétaire écrit trois fichiers, comme `xbox360.json`. Les unités les
nomment (`NEL3AB_PS2_CONFIG`, `NEL3AB_PS3_CONFIG`, `NEL3AB_PS4_CONFIG`) ; le
worker et le salon y lisent `state`, l'adaptateur tout le reste. Les essais
ne les lisent jamais. Les chemins sont absolus : un chemin relatif est
refusé.

| Clé | PS2 | PS3 | PS4 | Ce qu'elle dit |
|---|---|---|---|---|
| `image` | oui | oui | oui | l'image Docker de la salle : celle de `xbox360.json`, l'image de la salle Switch par son empreinte, celle du laboratoire |
| `engine` | oui | oui | oui | le dossier du moteur installé, monté en `/emulator` |
| `state` | oui | oui | oui | la racine des emplacements, `<state>/<titre>/<emplacement>/` ; pour la PS3, aussi le partage de chaque titre, `<state>/<titre>/partage-rpcs3/` |
| `bios` | oui | | | le chemin absolu du BIOS extrait de la PS2 du propriétaire : un fichier ordinaire, pas un lien, au moins 4 Mio, droits **0600 ou 0400** (0444 est refusé) ; ses fichiers compagnons à côté de lui, sous le même nom (plus bas) |
| `bios_sha256` | facultative | | | l'empreinte du BIOS, vérifiée à chaque lancement |
| `verbose_logs` | facultative | | | vrai pour rallumer les journaux bavards de PCSX2 (verbeux, consoles EE et IOP, manettes, enregistrement des entrées) ; faux par défaut |
| `firmware` | | oui | | le dossier `dev_flash` du firmware 4.93 installé, monté en lecture seule, jamais copié |
| `licences` | | facultative | | le dossier des licences du propriétaire, qui ne tient que des `<content ID>.rap` de 16 octets ; chaque départ copie celles du titre dans l'emplacement (« Les contenus d'un jeu PS3 ») |
| `lbp` | | facultative | | un nom de fichier seul, `"lbp.json"`, lu dans le dossier `lbp/` à côté de `ps3.json` : il met les salles LittleBigPlanet en ligne (« LittleBigPlanet en ligne : l'atelier », ADR D81) ; absente, elles restent hors ligne |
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

Un BIOS absent ou relatif, un fichier compagnon de la mauvaise taille, un
firmware d'une autre version, un dossier PS4 sans `eboot.bin` : chaque
problème arrête l'adaptateur avant la première commande Docker, avec un
message. Le salon ignore une configuration absente.

## Les réglages par jeu de la PS3

Depuis le 4 décembre 2026 (ADR D75), une salle PS3 applique les réglages
que RPCS3 conseille pour le jeu du disque, sauf les deux qu'elle impose
(`Renderer: Vulkan` et `Shader Mode: Async Recompiler (multi-threaded)`).
Sans fenêtre, RPCS3 ne les lit jamais lui-même : son journal disait
« Cannot find database config for: 'BLES01717' » pendant la partie de Black
Ops II du propriétaire.

- **Ce que la salle lit.** `moteurs/rpcs3/reglages-par-jeu.json`, la base
  filtrée, refaite depuis l'original rangé à côté
  (`config-database-2026-11-30.json`, octet pour octet). Elle dit sa source,
  son heure, l'empreinte de l'original, la règle, et ce que chaque entrée a
  perdu (`retires`, `vides`).
- **Ce que la salle écrit**, à chaque départ :
  `home/.config/rpcs3/custom_configs/config_<TITRE>.yml` dans l'emplacement,
  le titre du disque en majuscules. Un titre sans entrée n'a pas de fichier,
  et un ancien est retiré, comme un `GuiConfigs/config_database.dat`. Un lien
  à leur place est refusé.
- **Ce que RPCS3 doit dire.** Dans `home/.cache/rpcs3/RPCS3.log` :
  `Applying custom config: /run-data/home/.config/rpcs3/custom_configs/config_<TITRE>.yml`
  au départ, puis `Applying continuous config: …` si le jeu passe à un autre
  programme de son disque. Le reçu du départ (`demarrages.jsonl`, `textes.jeu`)
  garde le texte du fichier. Un autre chemin, ou aucune ligne, est noté dans
  `garde.json` et dit dans le journal du conteneur ; la partie continue.

Ce que reçoivent les disques de la bibliothèque, le 4 décembre 2026 :

| Disque | Réglages écrits | Ce qui change vraiment |
|---|---|---|
| Black Ops II (BLES01717) | aucun fichier, exclu le 4 décembre 2026 au soir | rien : les réglages de RPCS3 par défaut |
| LittleBigPlanet (BCES00611) | MSAA: Auto, Write Color Buffers: true | Write Color Buffers |
| LittleBigPlanet 2 (BCES00850) | Write Color Buffers: true | Write Color Buffers |
| LittleBigPlanet 3 (BCES01663) | Read Color Buffers: true, Write Color Buffers: true | les deux |
| SSX (BLES01437) | Write Color Buffers: true | Write Color Buffers |
| Naruto Storm 3 Full Burst (BLES01951), Guitar Hero III (BLES00134) | aucun fichier | rien |

Les tampons de couleur corrigent des images fausses (éléments manquants,
éclairage faux) et peuvent coûter de la vitesse. Le labo `reglages-ps3` les a
mesurés les 4 et 5 décembre 2026 (ADR D75, amendement du 5 décembre ; rapport
dans `~/nel3ab-labo/playstation/essais/reglages-ps3/rapport.md`), en phases
alternées avec et sans le fichier du jeu :

| Disque | Différence visible | Fluidité sans / avec le fichier |
|---|---|---|
| LittleBigPlanet (BCES00611) | aucune | égale : 29,97 images/s des deux côtés |
| LittleBigPlanet 2 (BCES00850) | aucune | 27,98 / 29,90 images/s à l'introduction, 265 / 98 images à plus de 40 ms ; plus loin 29,73 / 29,97 |
| LittleBigPlanet 3 (BCES01663) | aucune | 29,54 / 29,96 images/s, 123 / 63 images à plus de 40 ms |
| SSX (BLES01437) | aucune | égale : 29,97 images/s |

Aucun blocage dans les 46 journaux de RPCS3 du labo. Les quatre gardent donc
leurs réglages. Pas vu : les scènes où RPCS3 place les défauts que ces
réglages corrigent (la lumière des niveaux de LittleBigPlanet 2 et 3, les
pentes de SSX), ni pourquoi LittleBigPlanet 2 et 3 sont plus réguliers avec.

**Black Ops II est exclu** (ADR D75, amendement du 4 décembre 2026 au soir).
Son entrée (SPU Block Size Safe, ZCULL approximatif) a été essayée au labo le
jour même : aucun gain de cadence au-delà du bruit, 2,1 points de carte en
plus, et les deux seuls blocages du jeu de l'essai dans le bras qui
l'appliquait (2 phases sur 8 contre 0 sur 9). Le propriétaire a décidé
qu'il garde les réglages par défaut. Ses sept séries quittent la base
filtrée (`EXCLUS` dans `reglages_par_jeu.py`, la raison datée sous
`exclus` dans la base). Pour exclure un autre titre, l'ajouter à `EXCLUS`
avec sa raison dans `POURQUOI_EXCLUS`, refaire la base, et relire le diff.

Rafraîchir la base, quand RPCS3 change ou qu'un jeu en a besoin :

```bash
# Hors d'une salle, dans une copie de travail (jamais dans l'arbre principal).
curl -fsS -o moteurs/rpcs3/config-database-AAAA-MM-JJ.json 'https://api.rpcs3.net/config/?api=v1'
/usr/bin/python3 -m moteurs.rpcs3.reglages_par_jeu \
    moteurs/rpcs3/config-database-AAAA-MM-JJ.json AAAA-MM-JJTHH:MM:SSZ
git diff moteurs/rpcs3/reglages-par-jeu.json   # relire ce que chaque titre de la bibliothèque reçoit
```

La date du nom est celle de l'horodatage de la base (`timestamp`), l'heure
du second argument celle du téléchargement. Retirer l'ancien original, puis
mettre à jour l'empreinte et les attentes de `test_reglages_par_jeu.py` :
l'essai les écrit à la main exprès, pour qu'une base remplacée en silence ne
passe pas. Si l'outil refuse une entrée (une forme que sa règle ne sait pas
filtrer), la lire avant de changer la règle.

## Les contenus d'un jeu PS3 : mise à jour, contenus additionnels, licences

Depuis le 4 décembre 2026 (ADR D76), la mise à jour et les contenus
additionnels (DLC) d'un jeu PS3 s'installent une fois, dans le partage du
titre, par un outil que le propriétaire lance. Aucune salle n'installe rien.
Les salles du titre les voient ensuite, et chaque emplacement reçoit à
chaque départ les licences du titre.

**Ce qu'il faut.** Les paquets (`.pkg`) du jeu, et les licences des contenus
payants : un dossier qui ne tient QUE des fichiers `<content ID>.rap` de
16 octets (aujourd'hui `~/roms/ps3/dlc/rap`, 2 060 licences). Un autre
fichier dans ce dossier, un `README`, un `.RAP` en majuscules ou un lien,
refuse chaque salle PS3 avec son nom : le ranger ailleurs.

**Donner les licences aux salles.** Ajouter la clé à
`~/.config/nel3ab/ps3.json`, après la fusion du code qui la lit :

```json
"licences": "/home/souhib/roms/ps3/dlc/rap"
```

À chaque départ, la salle copie dans
`home/.config/rpcs3/dev_hdd0/home/00000001/exdata/` de l'emplacement les
licences du titre du disque et des titres des contenus que le reçu nomme,
aucune autre. Sans la clé, rien n'est copié et la salle démarre comme avant.

**En service depuis le 5 décembre 2026, 15:04 UTC** (`main` 616a581). La clé
est posée, et l'outil a installé :

| Titre (`--titre`) | Installé | Gardé pour plus tard |
|---|---|---|
| Black Ops II (`bles01717`) | 1.09, 1.19 (APP_VER 01.19), les quatre packs de cartes | rien |
| LittleBigPlanet 1 GOTY (`bces00611`) | les 49 contenus, dans `BCES00141DLC0` | rien |
| LittleBigPlanet 2 (`bces00850`) | les 9 contenus de `BCES00850DLC0` | les 31 du dossier du titre |
| LittleBigPlanet 3 (`bces01663`) | rien | les 15 contenus |

Les contenus gardés vont dans le dossier du titre. Ils attendent les mises à
jour de LittleBigPlanet 2 et 3, qui doivent passer avant eux et avant la
première partie (voir « L'ordre », plus bas) ; sans elles, le disque ne
cherche que 4 des 40 contenus de LittleBigPlanet 2 et un des 15 de
LittleBigPlanet 3.

**Installer**, sur `main`, quand aucune salle PS3 ne tourne (l'outil le
vérifie, et prend le verrou du partage et, seul, celui des lecteurs : il
refuse tant qu'une salle du titre lit le partage, même préparée sans
conteneur encore, et une salle qui arrive pendant qu'il installe refuse en
disant « contenus.py is installing » ; la relancer quand l'outil a fini) :

```bash
cd ~/nel3ab-retro
# D'abord vérifier : rien n'est écrit, une ligne par paquet dit où il irait.
/usr/bin/python3 -m moteurs.rpcs3.contenus verifier --config ~/.config/nel3ab/ps3.json \
    --titre ~/.local/state/nel3ab/ps3/bles01717 ~/roms/ps3/dlc/EP0002-BLES01717_00-CODBLOPS2DLC0*.pkg
# Puis installer, les mises à jour AVANT les contenus.
/usr/bin/python3 -m moteurs.rpcs3.contenus installer --config ~/.config/nel3ab/ps3.json \
    --titre ~/.local/state/nel3ab/ps3/bles01717 ~/roms/ps3/dlc/EP0002-BLES01717_00-CODBLOPS2DLC0*.pkg
```

`--titre` est le dossier du titre sous `state`, en minuscules, celui du
disque : pour LittleBigPlanet, c'est `bces00611` (la GOTY du propriétaire),
même si ses contenus portent `BCES00141`. Chaque paquet installé écrit une
ligne `{"installe": ..., "dossier": ..., "secondes": ...}` ; un paquet déjà
installé à l'identique, `{"deja_installe": ...}`. Codes de sortie : 0 fait ;
10 refusé avant toute installation, le message dit pourquoi ; 11 un paquet
refusé par RPCS3 (les précédents restent installés) ; 12 fait, mais une
salle PS3 a démarré pendant : la relancer.

**Ce que l'outil refuse**, avant toute commande : un fichier qui n'est pas
un paquet PS3 entier ; un paquet que Sony n'a pas finalisé (type de
publication autre que 0x8000, comme le « BO2-FIX » reçu le 4 décembre) ; le
contenu d'un autre jeu (Black Ops, BLES01031, n'est pas Black Ops II) ; un
thème, une licence ou un avatar ; un contenu qui demande un compte PSN
activé ; un contenu payant sans sa licence dans `licences` ; une mise à jour
placée après un contenu de son dossier.

**L'ordre : les mises à jour d'abord.** RPCS3 vérifie qu'une mise à jour
vise la version installée. Un contenu écrit dans le même dossier un
PARAM.SFO sans version, et RPCS3 laisse alors passer n'importe quelle mise à
jour (vu au labo le 4 décembre). L'outil refuse donc une mise à jour sur un
dossier qui ne tient que des contenus. Pour la poser quand même, sur
décision du propriétaire : `--sans-controle-de-version`, que le reçu garde.

**La mise à jour 1.19 de Black Ops II ne s'installe pas seule** : elle vise
la 1.09 (« A target app version is required (01.09) »), et RPCS3 la refuse
sans elle. Il faut les mises à jour précédentes, dans l'ordre, puis la 1.19,
puis les contenus. Les contenus seuls s'installent.

**Ce que les salles voient** (depuis le 5 décembre 2026, ADR D73 et D76
amendés). La salle qui écrit le partage voit tout `dev_hdd0/game`. Une salle
qui arrive pendant la partie d'une autre monte tout `dev_hdd0/game` du
partage en lecture seule, mais n'en relie dans son emplacement que les
dossiers du tableau, seize au plus. Jamais un dossier du partage monté seul :
Docker suivrait un lien que le conteneur de la salle qui écrit poserait à sa
place (revue du soir du 5 décembre). Le dossier qu'une personne prête au
partage le temps de sa partie est donc dans ce montage, mais aucune salle qui
lit ne le relie, et son jeu ne le voit pas :

| Titre | Mode | Ce qu'elle relie du partage |
|---|---|---|
| Naruto, installation finie | `lecture` | le dossier du titre et chaque dossier du reçu |
| Black Ops II, SSX | `lecture` | chaque dossier du reçu, `BLES01717` compris : ces jeux n'écrivent rien dans `dev_hdd0/game`, leur dossier n'y vient que de l'outil |
| Black Ops II ou SSX, dont le partage tient un dossier du titre que le reçu ne nomme pas | `prive` | rien : autre chose que l'outil l'a écrit |
| LittleBigPlanet 1, 2 et 3, partage marqué, emplacement sans installation à lui | `lecture-c` | le dossier du titre dans la disposition C (des liens, sauf `USRDIR/output`, privé, et `USRDIR/EBOOT.BIN`, copié ; « La disposition C de LittleBigPlanet », plus bas) et chaque dossier du reçu |
| LittleBigPlanet 1, 2 et 3, sinon ; Naruto, installation pas finie | `prive` | les dossiers du reçu hors de celui du titre (`BCES00141DLC0`, `BCES00850DLC0`) ; le dossier du titre reste celui de l'emplacement, où le jeu s'installe, et la salle y refait les paquets que l'outil a mis dans le dossier du titre du partage (sa copie privée, plus bas) |

Aucune salle ne relie un dossier par joueur, comme `BCES00850_USER1`, que
LittleBigPlanet écrit à chaque partie : il vit dans l'emplacement de la
personne (voir « Les dossiers d'une personne », plus bas). Les paquets que
l'outil installe dans le dossier du titre (les mises à jour, 31 des 40
contenus de LittleBigPlanet 2, les 15 de LittleBigPlanet 3) sont vus par la
salle qui écrit le partage, par une salle C à travers ses liens, et par une
salle privée dans sa propre copie.
Chaque départ écrit au journal du worker une ligne
`{"contenus_rpcs3": [...], "dossiers": [...], "vus": true|false,
"relies": [...], "licences": N, "sans_licence": [...]}`, s'il y a un reçu ou
une licence : `relies` nomme les dossiers du reçu que la salle relie, `vus`
dit si elle les voit tous.

**La copie privée** (depuis le soir du 5 décembre 2026, ADR D76, troisième
amendement, décision du propriétaire : « Sa propre copie à jour »). Au labo
`maj-lbp`, la deuxième salle de LittleBigPlanet, privée, jouait le disque
sans les mises à jour, réécrivait le profil d'une personne qui avait joué en
1.30 avec ses contenus, et RPCS3 tombait en entrant dans la nacelle. Une
salle privée refait maintenant dans son emplacement les paquets que l'outil
a installés dans le dossier du titre, dans le même ordre, par le même
conteneur, seulement ceux qui lui manquent, après avoir vérifié l'empreinte
de chaque fichier. Si quelque chose échoue, elle refuse de démarrer, jamais
elle ne joue le disque à la place. Ce qu'elle a installé est noté dans
`home/.cache/contenus-prives/recu.json` de l'emplacement. Une ligne du
journal du worker le dit : `{"copie_privee_rpcs3": [content ID installés],
"deja_la": N, "paquets": N, "secondes": S, "raison": null, "reprise":
null}`, ou `{"copie_privee_rpcs3": null, "refus": …}`.

Ce que la revue du soir du 5 décembre a resserré :

- avant chaque conteneur, le reçu privé note le paquet en cours (`en_cours`),
  et le reçu qui l'inscrit efface la note. Une note restée (un conteneur
  arrêté au milieu, une salle tuée) veut dire que la copie peut tenir un
  morceau de paquet : le départ suivant retire le dossier du titre de
  l'emplacement et refait toute la copie, et la ligne le dit (`"reprise"`).
  L'APP_VER de la copie ne sert plus de preuve ;
- si le dossier du titre du partage n'est pas à la version de la dernière
  mise à jour de l'historique (l'outil coupé entre une installation et son
  reçu), la salle privée refuse : elle jouerait une autre version que la
  salle qui écrit ;
- un reçu qui a des paquets au dossier du titre sans leur historique complet
  ne garde la salle d'avant que pour Black Ops II et SSX (ces jeux n'écrivent
  rien dans `dev_hdd0/game`) ; pour LittleBigPlanet ou Naruto, la salle
  privée refuse. Aucun reçu de production n'est dans ce cas pour eux.

Les deux refus disent de refaire le dossier du titre du partage : quand
aucune salle PS3 ne tourne, mettre de côté `partage-rpcs3/game/<TITRE>` et
`partage-rpcs3/contenus.json` du titre, puis relancer `installer` avec toute
la suite des paquets, dans l'ordre (plus bas). La salle qui écrit refait
ensuite l'installation du jeu au premier départ.

Ce que la copie coûte, par personne qui joue un titre en privé au moins une
fois, tailles du labo : environ 85 Mo pour LittleBigPlanet (à côté des
451 Mo que le jeu installe déjà dans l'emplacement), 3,7 Go pour
LittleBigPlanet 2, 4,8 Go pour LittleBigPlanet 3. Le premier départ privé
attend l'installation (au labo, 3,5 s, 53 s et 40 s pour les titres entiers),
plus le calcul des empreintes et la première compilation de RPCS3 : la page
peut proposer de sortir après 60 s sans image, il suffit d'attendre. Une
« partie neuve » archive la copie avec l'emplacement. La copie du NAS ne la
prend pas.

**Ce que le partage garde.** `partage-rpcs3/contenus.json`, le reçu : pour
chaque contenu, son content ID, son dossier, sa DRM, le paquet, son
empreinte, la ligne de RPCS3, la date ; et, depuis le soir du 5 décembre,
son `historique` : chaque paquet installé dans le dossier du titre, dans
l'ordre, avec son chemin et son empreinte (le reste du reçu ne garde que le
dernier paquet de chaque content ID). Un reçu d'avant qui avait déjà des
paquets au dossier du titre garde un historique vide de sens (`null`).
`partage-rpcs3/journaux-contenus/`, le journal de RPCS3 de chaque paquet
installé, sous un nom qui n'écrase jamais un autre.
`partage-rpcs3/prets.json`, pendant chaque partie de la salle qui écrit, le
registre des dossiers prêtés (plus bas, « Les dossiers d'une personne »).
Après un refus de RPCS3,
`partage-rpcs3/installation/` garde son journal jusqu'à l'installation
suivante. La copie chiffrée du NAS exclut tout `partage-rpcs3` ; les
licences copiées dans un emplacement partent, elles, avec ses copies.

**Les mises à jour de LittleBigPlanet**, seulement après la fusion de
`chantier/ps3-maj-lbp` et le labo qui la vérifie (rien n'est installé en
service au soir du 5 décembre). Les listes d'ordre des mises à jour sont
celles du labo, recoupées avec les listes de Sony ; les noms des mises à
jour n'ont ni espace ni joker. Durées au labo : 3,5 s, 53 s, 40 s.

```bash
cd ~/nel3ab-retro
L=~/nel3ab-labo/playstation/essais/maj-lbp/plans/maj
C=~/.config/nel3ab/ps3.json
S=~/.local/state/nel3ab/ps3
# LittleBigPlanet GOTY : les 4 mises à jour (les 49 contenus, déjà là, ne repassent pas).
/usr/bin/python3 -m moteurs.rpcs3.contenus verifier  --config $C --titre $S/bces00611 $(cat $L/ordre-BCES00611.txt) ~/roms/ps3/dlc/lbp/BCES00141_*.pkg
/usr/bin/python3 -m moteurs.rpcs3.contenus installer --config $C --titre $S/bces00611 $(cat $L/ordre-BCES00611.txt) ~/roms/ps3/dlc/lbp/BCES00141_*.pkg
# LittleBigPlanet 2 : les 32 mises à jour, puis les 40 contenus (les 9 de BCES00850DLC0 sont sautés).
/usr/bin/python3 -m moteurs.rpcs3.contenus verifier  --config $C --titre $S/bces00850 $(cat $L/ordre-BCES00850.txt) ~/roms/ps3/dlc/lbp/BCES00850_*.pkg
/usr/bin/python3 -m moteurs.rpcs3.contenus installer --config $C --titre $S/bces00850 $(cat $L/ordre-BCES00850.txt) ~/roms/ps3/dlc/lbp/BCES00850_*.pkg
# LittleBigPlanet 3 : les 26 mises à jour, puis les 15 contenus.
/usr/bin/python3 -m moteurs.rpcs3.contenus verifier  --config $C --titre $S/bces01663 $(cat $L/ordre-BCES01663.txt) ~/roms/ps3/dlc/lbp/BCES01663_*.pkg
/usr/bin/python3 -m moteurs.rpcs3.contenus installer --config $C --titre $S/bces01663 $(cat $L/ordre-BCES01663.txt) ~/roms/ps3/dlc/lbp/BCES01663_*.pkg
```

Les partages de LittleBigPlanet 1 et 2 de production ont été écrits avant
l'historique, mais ne tiennent rien dans le dossier du titre : leur
historique commence vide, et chaque mise à jour y entre. Relancer une de ces
commandes ne réinstalle rien de ce que l'historique tient déjà.

**Revenir en arrière**, quand aucune salle PS3 ne tourne :

1. Lire le reçu : `python3 -m json.tool <state>/<titre>/partage-rpcs3/contenus.json`.
2. Retirer chaque dossier que ses entrées nomment (`dossier`), dans
   `partage-rpcs3/game/` : `rm -r <state>/bles01717/partage-rpcs3/game/BLES01717`.
   Pour Naruto, le dossier du titre tient aussi l'installation du jeu : il
   la refera au premier lancement (environ 20 s, après une question).
3. Retirer le reçu (`contenus.json`) ou ses entrées de ces dossiers. Une
   salle qui lisait ces dossiers les défait au départ suivant.
4. Pour les licences : retirer la clé `licences` de `ps3.json`. Les copies
   déjà faites restent dans les `exdata` des emplacements, sans effet sans
   le contenu.

## Le BIOS de la PS2

**La règle.** Seul le BIOS d'une PS2 que le propriétaire possède, extrait
par lui. Personne n'en cherche ni n'en télécharge. La documentation de PCSX2
décrit l'extraction : un outil lancé sur la PS2 elle-même écrit le BIOS sur
une clé USB.

**Ce que l'outil écrit.** À côté du BIOS, des fichiers de même nom et d'une
autre extension : `.NVM`, `.MEC`, `.ROM1`, `.ROM2`, `.EROM`, selon la
console. Le SCPH-70004 du propriétaire donne `.BIN`, `.NVM`, `.EROM`,
`.ROM1` et `.ROM2` ; son SCPH-30004R donne `.bin`, `.MEC` et `.NVM`. Les
garder ensemble, dans un même dossier, avec les mêmes droits que le BIOS :
0600 ou 0400. `bios` nomme le fichier du BIOS ; la salle trouve les autres
par son nom, l'extension en toutes casses.

Le 2 décembre, l'essai des deux BIOS n'a vu aucune différence au-delà du
bruit. Le SCPH-70004 est retenu : la révision la plus récente, européenne
comme le disque de Budokai Tenkaichi 3.

**Ce que la salle en fait.** Chaque emplacement a un dossier `bios/`, monté
en `/bios` et que PCSX2 peut écrire.

- Le BIOS y est monté en lecture seule, sous le nom `bios.bin`.
- Le ROM1 et le ROM2 y sont montés en lecture seule, quand le jeu de fichiers
  en a.
- Le NVM et le MEC y sont copiés **une fois**, en `bios.nvm` et `bios.mec`,
  mode 0600, seulement s'ils manquent. PCSX2 réécrit `bios.nvm` à l'arrêt
  quand le jeu l'a changé. Un NVM ajouté après une première partie n'entre
  donc pas dans cet emplacement.
- Sans MEC, PCSX2 écrit le sien au premier départ, et le dit dans son
  journal (« Failed to open or read MEC file … creating default ») : c'est
  attendu.
- L'EROM n'est pas monté : PCSX2 v2.9.206 ne le lit nulle part.

**La langue vient du NVM.** Le NVM garde les réglages de la console, dont
sa langue. Avec celui du propriétaire, Budokai Tenkaichi 3 présélectionne
DEUTSCH à son écran des langues. Ce n'est pas un défaut de la salle.

Le dossier `bios/` de l'emplacement, avec ce NVM, part dans la copie sur le
NAS.

## Où vont les jeux

Les unités balaient `~/roms/ps2`, `~/roms/ps3` et `~/roms/ps4`, dans l'ordre
du manifeste. Ces dossiers n'existaient pas encore le 3 décembre 2026 : les
créer avant de déposer un jeu. Un dossier absent se lit comme vide.

### PlayStation 2 : une image ISO, par `/importer`

1. Déposer l'image ISO du disque sur `/importer`.
2. Le salon lit le titre dans le `SYSTEM.CNF` du disque (`SLES_549.45` pour
   Budokai Tenkaichi 3). Le nom vient du nom du fichier déposé, sans ses
   étiquettes. Il range le fichier dans `~/roms/ps2` avec sa fiche
   `<fichier>.nel3ab.json`.
3. La salle l'inscrit par sa fiche. Un `.iso` sans fiche reste sur le chemin
   de Dolphin, qui partage l'extension.

### PlayStation 3 : une image ISO, par `/importer`

1. Déposer l'image ISO **déchiffrée** du disque sur `/importer`.
2. Le salon reconnaît un disque PS3 (`PS3_DISC.SFB`, `PS3_GAME/PARAM.SFO`),
   lit son `TITLE_ID` et son `TITLE`, et range le fichier dans `~/roms/ps3`
   avec sa fiche `<fichier>.nel3ab.json`. L'icône du disque
   (`PS3_GAME/ICON0.PNG`) devient l'image du jeu, sans remplacer une image
   déjà posée.

   Le nom est le `TITLE` sans ses signes de marque (™, ®, ©) ni sa région
   finale entre parenthèses (`(EU)`, `(US)`, `(Europe)`…), avec une espace
   là où un signe collait deux mots : « LittleBigPlanet™2 (EU) » devient
   « LittleBigPlanet 2 ». La fiche garde la ponctuation, le fichier perd en
   plus le deux-points : la fiche dit « Call of Duty: Black Ops II », le
   fichier s'appelle `Call of Duty Black Ops II.iso`. Une parenthèse au
   milieu du titre, ou qui n'est pas une région, reste. La règle est
   `rangement.titre_affiche` (ADR D72, amendement du 3 décembre 2026).
3. La salle l'inscrit par sa fiche.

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

**La mise à jour s'appelle `-UPDATE`.** shadPS4 prendrait aussi un voisin
`-patch` quand `-UPDATE` manque, mais la salle ne monte que `-UPDATE`. Un
voisin `-patch` seul n'est pas monté : la salle l'écrit dans le journal du
worker (`mise_a_jour_non_montee`), et le jeu démarre dans sa version
d'origine. Le renommer en `-UPDATE`.

Puis il l'inscrit :

```
cd control && NEL3AB_ROM_DIR=<celui de l'unité du salon> \
    uv run python -m nel3ab_control.imports.inscrire ~/roms/ps4/CUSA20499
```

La commande lit `sce_sys/param.sfo` (`TITLE_ID`, `TITLE`, catégorie `gd`), écrit
`CUSA20499.nel3ab.json` à côté du dossier et pose `sce_sys/icon0.png` comme
image. La fiche nomme le jeu par son `TITLE`, nettoyé par la règle d'un disque
PS3 (sans ™, ®, © ni région finale), ou par son `TITLE_ID` s'il n'en reste rien ;
le dossier garde son nom. La commande ne lance rien, ne copie rien et ne
remplace rien. Elle dit la version de la mise à jour trouvée à côté. Devant un voisin `-patch` sans
`-UPDATE`, elle écrit :

```
« CUSA20499-patch » à côté ne sera pas montée: la salle ne lit que la mise à jour nommée « CUSA20499-UPDATE », renomme-la ainsi
```

Le worker lit la fiche à la prochaine ouverture de salle.

Elle refuse un dossier hors du dossier `ps4` de `NEL3AB_ROM_DIR`, un lien
n'importe où, un dossier sans `eboot.bin`, un titre déjà inscrit (shadPS4
range les parties par titre), et une mise à jour ou un contenu additionnel
pris pour un jeu. Un dossier dont le nom finit par `-UPDATE`, `-patch` ou
`-mods`, casse ASCII ignorée, n'est jamais un jeu : c'est la règle du worker,
de la salle et de la commande. Un paquet `.pkg` déposé sur `/importer` reste
de côté et nomme cette commande. Un dossier sans fiche n'est jamais un jeu.

## Le premier lancement

### PlayStation 2

Au premier départ d'un emplacement, PCSX2 crée `bios.mec` et deux cartes
mémoire. Il ne sait pas les créer formatées. Au premier « New Game », un jeu
demande donc de créer une sauvegarde, puis de formater la carte, avec « No »
choisi par défaut : il faut répondre **Yes deux fois**. La carte reste
ensuite formatée dans l'emplacement. Au labo, la sauvegarde écrite au
premier essai a été relue par « Continue » au suivant.

La première image du jeu arrivait de 7,26 à 7,55 s après le départ du
conteneur (essai du 2 décembre, démarrage rapide de PCSX2, quatre essais).

### PlayStation 3 : le partage d'un titre

Depuis le 2 décembre au soir (ADR D73), ce que chaque personne referait se
garde une fois par titre, dans `<state>/<titre>/partage-rpcs3/`, à côté des
emplacements : l'installation que le jeu demande au premier lancement, la
compilation de RPCS3 et le cache de Mesa. Rien n'est compilé d'avance : le
premier vrai joueur fait ce travail. Ce n'est pas le préchauffage que le
propriétaire a refusé le 28 novembre 2026 (ADR D54).

- **Une seule salle écrit le partage** : celle qui tient son verrou,
  `partage-rpcs3/ecrivain.lock`, pris quand la salle se prépare et rendu
  après l'arrêt de ses conteneurs.
- **Les autres salles du titre tiennent le verrou des lecteurs**,
  `partage-rpcs3/lecteurs.lock`, en partage, de leur préparation à l'arrêt
  de leurs conteneurs (depuis la revue de la nuit du 5 décembre 2026, ADR
  D77). L'outil des contenus le prend seul : il n'installe jamais pendant
  qu'une salle lit, et une salle qui arrive pendant qu'il installe refuse.
- **Une salle qui arrive pendant sa partie lit l'installation**, si elle est
  finie. Son dossier du jeu est fait de liens vers le partage, dont tout
  `dev_hdd0/game` est monté en lecture seule (jamais un dossier seul, que
  Docker suivrait s'il devenait un lien). Ses caches restent les siens : elle
  paie sa propre compilation, une fois.
- **Black Ops II et SSX se lisent sans marque** (depuis le 5 décembre 2026) :
  ces jeux n'écrivent rien dans `dev_hdd0/game`, mesuré sur le partage de la
  soirée du 4 décembre et dans deux labos. Leur dossier dans le partage ne
  vient que de l'outil des contenus, qui le nomme dans son reçu ; un dossier
  du titre que le reçu ne nomme pas fait jouer la salle en privé.
- **LittleBigPlanet se lit dans la disposition C** (depuis la nuit du
  5 décembre 2026, ADR D77), si l'emplacement n'a pas sa propre
  installation du jeu et que le partage porte sa marque : plus bas.
- **Sinon, elle joue en privé**, comme avant le partage : l'installation
  n'est pas finie, le titre n'a pas de marque de fin connue, ou
  l'emplacement a sa propre installation. Elle relie quand même les
  dossiers de contenus du reçu hors de celui du titre (voir « Les contenus
  d'un jeu PS3 »).

Chaque départ écrit sa décision dans le journal du worker, une ligne
`{"partage_rpcs3": "ecriture" | "lecture" | "lecture-c" | "prive", "raison": …}`. La
raison dit pourquoi : « ce jeu n'écrit rien dans dev_hdd0/game, il se lit
sans marque d'installation », « ce titre n'a pas de marque d'installation
connue », « son dossier BLES01717 n'est pas dans le reçu », « la disposition
C n'est pas prise : » et pourquoi, et, en privé,
« les dossiers du reçu hors de celui du titre sont lus en lecture seule »
ou « aucun dossier du reçu n'est relié : … ». L'installation est « finie »
quand le jeu a écrit son dernier fichier. Pour Naruto (`BLES01951`), c'est
`USRDIR/installlog.log`. LittleBigPlanet a la sienne depuis la nuit du
5 décembre, celle de la disposition C.

**Pourquoi LittleBigPlanet n'a pas de marque.** Son installation est
atomique : le jeu écrit et ferme tous ses fichiers dans un dossier
provisoire `_GDATA_<n>`, puis RPCS3 y écrit PARAM.SFO et le renomme d'un
coup (source de RPCS3, et les journaux des premiers lancements du labo du
4 décembre). Mais le jeu rouvre `USRDIR/output/dl` (100 Mio) en écriture à
chaque départ, ce qu'un dossier relié en lecture seule refuserait, et
l'outil installe des contenus de LittleBigPlanet 2 et 3 dans le dossier du
titre lui-même. Ce qui le prouverait : un essai au labo d'une salle
lectrice de LittleBigPlanet, avec le journal de RPCS3 pour l'ouverture de
`USRDIR/output/dl` et le jeu jusqu'à un niveau avec un costume de contenu.
(Fait le 5 décembre au soir, labo `lbp-lecteur` : il en est sorti la
disposition C, qui suit.)

**La disposition C de LittleBigPlanet** (depuis la nuit du 5 décembre 2026,
ADR D77, décision du propriétaire : « Fait le C directement tant qu'on y
est »). Pour une salle des trois LittleBigPlanet qui arrive pendant la
partie d'une autre, dans cet ordre :

1. si son emplacement a déjà sa propre installation du jeu (sa copie
   privée, ou le disque d'une partie d'avant), elle la garde et joue sa
   copie privée. Rien ne la retire ni ne la déplace ;
2. sinon, si le partage porte la marque et que ses dossiers de contenus se
   relient, elle lit le partage dans la disposition C ;
3. sinon, elle défait la disposition C de la veille, s'il y en a une, et
   installe sa copie privée.

La marque : `USRDIR/hash.dat` dans le dossier du titre du partage, un
fichier que seul le jeu écrit à la fin de son installation (jamais l'outil
seul), et, pour LittleBigPlanet 2 et 3, `USRDIR/patches/cumulative.txt` égal
à la version du jeu sans le point (« 0133 ») et plus aucun
`USRDIR/patches/patch_*.farc`. Le jeu fusionne les mises à jour de l'outil à
sa première partie dans la salle qui écrit : une nouvelle mise à jour
installée par l'outil défait donc la marque jusqu'à cette partie, et les
deuxièmes salles jouent leur copie privée entre-temps.

La disposition, refaite à chaque départ dans
`home/.config/rpcs3/dev_hdd0/game/<TITRE>` de l'emplacement : un lien par
entrée du dossier du titre du partage, sauf `USRDIR` ; `USRDIR` est un vrai
dossier, un lien par entrée, sauf `output`, un vrai dossier à la personne,
et `EBOOT.BIN`, copié (4 à 7 Mo, recopié quand celui du partage change :
relié, RPCS3 jouerait la version du disque). `output` relie les
`brg_patch.*` du partage et reçoit `dl`, copié creux s'il manque ; ce que
le jeu y écrit reste. Le dossier de la personne, à côté, ne bouge pas. Un
emplacement neuf écrit ainsi environ 150 Mo (1,3 Go pour LittleBigPlanet 2,
dont 1,12 Go de `NPEA00243` que RPCS3 tire du disque pour chaque
emplacement).

Le journal du worker dit `{"partage_rpcs3": "lecture-c", …}` puis
`{"disposition_c_rpcs3": "faite", "liens": N, "eboot": "copie" |
"identique", "output_relies": [...], "output_gardes": [...], "semes":
[...]}` ; ou, quand la salle défait la disposition avant sa copie privée,
`{"disposition_c_rpcs3": "defaite", "titre": …, "liens": N, "fichiers":
[...], "output": [...], "output_entrees": N}` (le `output` part en entier :
`dl`, `dad_cache`, ce que le jeu refait à chaque départ ; `fichiers` ne nomme
que ce qui a été retiré). Avant de retirer quoi que ce soit, la salle compte
`output` : plus de huit niveaux de dossiers ou plus de 16 384 entrées, et
elle refuse, `{"disposition_c_rpcs3": null, "refus": …}`, le dossier entier.
Une erreur du système pendant la défaite donne la même ligne. Salle fermée,
mettre ce dossier de côté, comme un dossier mêlé (plus bas).

La disposition C n'est pas prise, et la salle joue sa copie privée, si
`USRDIR/EBOOT.BIN` du partage est vide, ne commence pas par « SCE\0 »
(l'en-tête des programmes signés de la PS3), ou change pendant que la salle
le lit ; la raison le dit.

**Un dossier mêlé refuse la salle.** Si le dossier du jeu de l'emplacement
tient des liens de la disposition C et autre chose (un vrai dossier dans
`USRDIR`, un fichier inconnu, un lien vers ailleurs, plus de 128 entrées au
premier niveau de `output`), la salle refuse de
démarrer : `{"disposition_c_rpcs3": null, "refus": …}`, qui nomme jusqu'à
trois entrées. Ni la disposition C ni la copie privée ne le remplacent, et
rien ne dit à qui est chaque fichier. La progression de la personne n'y est
pas (elle est dans `<TITRE>_USER*` et `dev_hdd0/home`) : salle fermée,
mettre ce dossier de côté, hors de `dev_hdd0/game` ; le départ suivant le
refait. Un tel dossier voudrait dire que le jeu a écrit hors de `output`,
ce qu'aucun départ du labo n'a fait : le signaler.

**Un emplacement qui tombe une fois sur sa copie privée la garde.** C'est
la règle 1 : sa copie est son installation. Pour qu'il revienne à la
disposition C, une « partie neuve », ou, décision du propriétaire, salle
fermée, mettre de côté `dev_hdd0/game/<TITRE>` de l'emplacement et son
`home/.cache/contenus-prives/`.

**Les dossiers d'une personne** (depuis le 5 décembre 2026, ADR D73,
deuxième et troisième amendements). LittleBigPlanet garde le profil d'une
personne dans `dev_hdd0/game/<titre>_USER1` (`BCES00141_USER1` pour la GOTY,
`BCES00850_USER1`, `BCES01663_USER1`), pas avec ses sauvegardes. Au labo,
la salle qui écrivait le partage l'y a créé, et la personne suivante
l'aurait reçu. Ce dossier vit maintenant dans l'emplacement, à sa place,
`home/.config/rpcs3/dev_hdd0/game/<titre>_USER1` :

- une salle privée, ou qui lit, a le `dev_hdd0/game` de son emplacement : le
  jeu y écrit directement ;
- la salle qui écrit le partage le lui PRÊTE le temps de la partie : juste
  avant le moteur, un renommage le fait passer de l'emplacement au
  `dev_hdd0/game` du partage, et après l'arrêt du moteur, un autre le rend,
  avant la copie de fin de partie. Le jeu voit ainsi son dossier et celui de
  la personne dans un seul montage : LittleBigPlanet 3 à jour renomme de l'un
  à l'autre à 2 min 02 s, ce que deux montages refusent (EXDEV ; c'était la
  façon du matin du 5 décembre, un montage par-dessus le partage).
  L'emplacement et le partage doivent être sur le même disque, sinon la
  salle refuse ;
- avant de déplacer quoi que ce soit, à chaque partie de la salle qui écrit,
  même sans dossier à prêter, la salle écrit un jeton daté à la racine de
  l'emplacement (`pret-au-partage`), puis le registre
  `partage-rpcs3/prets.json` (quel emplacement, ce jeton, quels dossiers).
  Si elle meurt pendant la partie, la prochaine salle qui prend le verrou, de
  n'importe quelle personne, ou l'outil des contenus, rend d'abord chaque
  dossier à l'emplacement que le registre nomme, s'il tient encore le jeton.
  Sinon une « partie neuve » a archivé cet emplacement (le worker le renomme
  dans `history/<nom>-<nanosecondes>` et en recrée un vide) : les dossiers
  vont à l'archive qui tient le jeton, jamais dans la partie neuve. Un
  dossier que l'emplacement a déjà, ou un emplacement ni présent ni archivé,
  va de côté, et le journal dit pourquoi. Une salle qui échoue avant l'arrêt
  confirmé de son moteur ne rend rien elle-même : le registre attend la
  suivante ;
- avant ce rendu, le moteur de la salle morte ne doit plus écrire : il peut
  tourner encore sous Docker, `dev_hdd0/game` du partage monté en écriture,
  et il lirait puis écrirait le dossier que la salle suivante prête. La
  salle qui trouve un registre arrête donc tout conteneur qui monte ce
  dossier en écriture, comme le prochain départ de sa salle l'arrêterait
  (ligne `orphelins_arretes`). Si cette salle a un script vivant, ou si le
  conteneur n'est d'aucune salle, elle refuse : `docker ps` le nomme ;
- la première fois, le jeu crée le dossier dans le partage (RPCS3 l'écrit
  dans un dossier provisoire puis le renomme) ; après l'arrêt du conteneur,
  la copie de l'emplacement le range d'abord dans l'emplacement, avec les
  prêts. Le partage ne tenait aucun dossier de personne au prêt : tout ce
  que la partie y crée est à elle, et une salle tuée ne le perd plus ;
- au départ, la salle qui écrit sort du partage tout dossier de personne
  qu'aucun registre ne nomme, vers `partage-rpcs3/mis-de-cote/<heure>/`, et
  ne le donne à personne. Un dossier vide de la façon d'avant (un point de
  montage) est retiré.

Le journal du worker le dit, seulement quand il y a quelque chose :
`{"personnels_rpcs3": [...], "mis_de_cote": [...], "vers": …,
"points_retires": [...]}` au départ (les dossiers prêtés, mis de côté,
retirés), et `{"prets_rendus_rpcs3": [...], "crees": [...],
"a_cet_emplacement": true|false, "a_son_archive": true|false, "mis_de_cote":
[...], "vers": …, "raisons": {…}}` quand un registre rend ou met de côté un
dossier (au départ après une salle tuée, ou après la partie) : les dossiers
prêtés, puis ceux que le jeu a créés. Un lien à la place d'un de ces
dossiers dans l'emplacement refuse la partie, comme plus de huit dossiers.
`NPEA00243`, que LittleBigPlanet 2 laisse aussi dans `dev_hdd0/game`, n'est à
personne : RPCS3 l'installe une fois depuis le disque. Il reste au partage.

Pour retrouver un profil mis de côté : `ls <state>/<titre>/partage-rpcs3/mis-de-cote/`.
Le rendre à quelqu'un est une décision du propriétaire : salle fermée, le
déplacer dans `home/.config/rpcs3/dev_hdd0/game/` de son emplacement.

**Une limite acceptée par le propriétaire** (5 décembre 2026, ADR D73,
troisième amendement). Pendant qu'une salle écrit le partage d'un
LittleBigPlanet, le dossier prêté est dans le `dev_hdd0/game` du partage.
Une deuxième salle du même titre, qui lit ou joue sa copie privée, monte ce
`game` entier en lecture seule. Son jeu ne voit pas le dossier prêté :
aucun lien ne le relie dans son emplacement. Mais un programme qui
tournerait dans le conteneur de cette deuxième salle pourrait le lister et
lire ses fichiers (vu aux labos `maj-lbp-reparee`, L3, et `c-final`, F7).
Le propriétaire l'a accepté : lecture seule, seulement pendant que deux
salles du même titre jouent en même temps, hors d'atteinte du jeu. Pas
vérifié : qu'un chemin du jeu ne puisse pas sortir de `/dev_hdd0` par un
dossier relié comme `USRDIR/gamedata`.

Ce que coûte un premier lancement, mesuré au labo le 3 décembre 2026 avec
Naruto, à la fin de l'initialisation PPU de RPCS3 :

| Situation | Question d'installation | Modules compilés | Fin de l'initialisation | Écran titre |
|---|---|---|---|---|
| Première personne, partage vide | oui, une fois, à 176,9 s ; installation finie à 197,9 s | 276 (97 du firmware, 179 du jeu) | 140,4 s | 245,6 s |
| Seconde personne, partage écrit | non | 0 | 11,6 s | 49,3 s (intro passée à 44,9 s) |
| Salle qui lit pendant qu'une autre joue | non | 276, dans ses caches | 183,8 s | non relevé |
| Départ chaud | non | 0 | 8,7 à 9,0 s | non relevé |

Les deux premières lignes ont été prises sous la charge d'un autre agent ;
la troisième pendant qu'une autre salle jouait. Le partage de Naruto tient
4 952 177 219 octets, environ 4,95 Go, une fois pour le titre. Le cache est
par titre : les 97 modules du firmware se recompilent dans le partage de
chaque titre. RPCS3 installe aussi le pack de trophées une fois par
emplacement.

La salle lance toujours RPCS3 dans le mode « Async Recompiler
(multi-threaded) », réécrit à chaque lancement : le mode par défaut a bloqué
la carte graphique dans 6 essais sur 6. Le prix : la première fois qu'une
scène apparaît, un objet dont le shader n'est pas prêt manque quelques images.

**Les emplacements d'avant le partage** (ceux des essais du labo) gardent
leur copie du firmware, leur installation et leurs caches, cachés sous les
montages, ni lus ni effacés. Les effacer revient au propriétaire. Le premier
écrivain installe une fois de plus, dans le partage.

**Ce qu'une « partie neuve » range.** Elle renomme l'emplacement de la
personne dans son historique, que rien ne vide, avec ses dossiers
`<titre>_USER*` et, si elle a joué en privé, sa copie à jour du dossier du
titre (jusqu'à 4,8 Go pour LittleBigPlanet 3), ou sa disposition C telle
quelle (des liens, la copie d'`EBOOT.BIN`, 4 à 7 Mo, et `dl`, creux). Le partage, à côté, n'y va jamais. Un emplacement neuf pesait 17 Mo au labo après une partie ; un
emplacement d'avant y emporterait sa copie cachée du firmware et son
installation, environ 4,9 Go.

## LittleBigPlanet en ligne : l'atelier

**En service depuis le 7 décembre 2026, 9h45 UTC** (`main` à e819b4e, code à
e2a0ca5). Trois labos finaux l'ont fait tourner sur de vrais conteneurs avant
le feu vert du propriétaire ; l'ADR D81, « Going live », dit chaque étape de la
mise en service. Leurs rapports sont sous
`~/nel3ab-labo/playstation/essais/lbp-niveaux/final/` (`rapport.md`
d'abord). Les commandes ci-dessous suivent ce code ; les labos les ont jouées
dans leur propre dossier. Les raisons sont dans l'ADR D81, le récit dans le
carnet (« 7 décembre 2026, la nuit : l'atelier LittleBigPlanet, construit en
parallèle », puis « 7 décembre 2026, le matin : deux labos finaux pour
l'atelier, et un verrou qui meurt avec son script »).

### Ce qui tourne

Un serveur LittleBigPlanet sur la machine : Refresh v3.7.2 (les niveaux),
RPCN 1.12.1 (les comptes, à la place du PSN) et PostgreSQL 17 (la base de
Refresh). Depuis la branche `chantier/refresh-archive` (ADR D84, pas encore
en service), Refresh est notre version : l'image officielle avec trois
assemblages recompilés, qui ajoutent aux compteurs de chaque niveau ceux de
l'archive 2023, pour que les classements « les plus aimés », « les mieux
notés » et « les plus joués » suivent l'archive, et que LBP1 montre ses
étoiles. Sa recette, sa retouche et son manifeste sont dans
`moteurs/rpcs3/lbp/refresh/`. L'unité `nel3ab-lbp.service` les lance au démarrage de la machine,
jamais une salle. Ils vivent sur deux réseaux Docker internes, d'où rien ne
sort et que la machine elle-même ne joint pas :

| Réseau | Sous-réseau | Qui y est |
|---|---|---|
| `nel3ab-lbp-jeu` | 10.213.62.0/24 | Refresh en .11, RPCN en .12, les porteurs des salles, la sonde et le relais des outils (adresses de Docker en .128/25) |
| `nel3ab-lbp-base` | 10.213.63.0/24 | PostgreSQL en .10, Refresh en .11 (adresses de Docker en .128/25) ; jamais un moteur |

Les labos gardent 10.213.61.0/24. Refresh est en lecture seule : un joueur ne
publie rien, et ne donne ni cœur, ni note, ni commentaire. Dive In est coupé.

| Dossier | Ce qu'il tient |
|---|---|
| `~/.local/state/nel3ab/lbp/` | `postgres/` (jamais copié sur le NAS), `refresh/`, `rpcn/`, `niveaux/` (le magasin, 1,7 Go, monté en lecture seule dans Refresh), `sauvegarde/` (les copies `pg_dump`, cinq gardées), `journaux/` (le journal de chaque conteneur retiré), `services.verrou` |
| `~/.config/nel3ab/lbp/` (700, fichiers 600) | `lbp.json`, `outils.json`, `postgres-mot-de-passe`, `comptes/` (un fichier par personne), `import-api.json`, `relais-comptes.err` (ce que le relais des comptes a dit en erreur) |
| `~/.local/share/nel3ab/lbp/` (700) | `rpcn/` (le binaire et ses empreintes), `correctif/` (le correctif de production), `modeles/` (les trois profils modèles), `import/` (le plan, le reçu, la vérification), `chiffres-archive.json` (les chiffres de l'archive que notre Refresh ajoute, ADR D84 ; écrit par `importer.py chiffres` seul, monté en lecture seule dans le Refresh de l'unité) |

### Les cinq conditions d'une salle en ligne

Une salle PS3 passe en ligne si les cinq tiennent, lues dans cet ordre :

1. le titre est BCES00611 (LittleBigPlanet 1), BCES00850 (2) ou BCES01663 (3) ;
2. `ps3.json` porte la clé `lbp`, et `lbp.json` se lit ;
3. l'emplacement est celui d'une personne (`joueur-<clé>`, ou une sauvegarde
   numérotée `joueur-<clé>-s<n>`, qui prend le compte de sa personne), et
   `~/.config/nel3ab/lbp/comptes/joueur-<clé>.json` existe ;
4. le réseau `nel3ab-lbp-jeu` existe, interne, à la passerelle isolée ;
5. aucune autre salle ne tient le compte de cette personne. La salle prend un
   verrou (`flock`) sur le fichier du compte et le garde toute la partie,
   puis demande à Docker si le porteur d'une autre salle porte l'étiquette de
   ce compte (`nel3ab.lbp.compte`, une valeur opaque tirée du compte). Le
   verrou déjà pris, ou un tel porteur, et la salle part hors ligne. Le
   porteur laissé par cette même salle ne compte pas : elle l'arrête avant
   son premier conteneur.

Il en manque une : la salle part hors ligne, comme avant l'atelier, et retire
le `rpcn.yml` et le correctif d'un départ précédent. Une partie neuve sans
personne et une partie « tout débloqué » restent toujours hors ligne : le
script de la salle ne sait pas qui l'a lancée. Le journal du worker dit la
décision sur une ligne, sans nom de compte ni mot de passe :

    {"lbp_rpcs3": "hors_ligne", "condition": 3, "raison": "cette personne n'a pas de compte", "profil": "deja_la"}

`profil` dit le sort du profil modèle : `copie`, `deja_la`, `pret_en_attente`
(une salle tuée tient encore le profil de la personne dans le partage),
`registre_illisible`, ou `null` pour une partie qui n'est à personne.

En ligne, la salle écrit le compte RPCN de la personne
(`home/.config/rpcs3/rpcn.yml`, mode 600, retiré à la fin de la partie), le
correctif du jeu, et lance un « porteur », un petit conteneur qui tient le
réseau du moteur. Le moteur ne reçoit aucun droit ; il garde `--cap-drop=ALL`.
Le lanceur écrit deux lignes de garde dans `garde.json`, sans arrêter la
partie :

- « Correctif » : aucun correctif du serveur local appliqué dans la minute ;
- « RPCN » : aucune connexion à RPCN en 300 s, ou un échec dit tout de suite
  (« RPCN login attempt failed », « Failed to discover ethernet or ip
  address », « Connection to RPCN Failed! »). Le délai est de 300 s parce
  qu'un premier départ compile : sa connexion est venue jusqu'à 3 min 08
  aux labos finaux, et jusqu'à 4 min 21 au labo du 6 décembre. Au-delà,
  la ligne « aucune connexion » reste, même si la connexion arrive après.

Un RPCN joignable mais muet (la connexion réseau s'ouvre, puis rien ne
répond) ne donne aucune de ces lignes : au labo, RPCS3 s'est figé tout
entier, et la salle s'est arrêtée sur « Capture
failed… » sans nommer RPCN. Ce cas n'a jamais été vu hors du labo (ADR D81,
« Not proven »).

La salle **refuse de démarrer**, avec un message, si `lbp.json` est mal formé,
si un fichier de compte est lisible par d'autres que le compte de la machine
ou n'a pas sa forme, si un fichier du correctif n'a pas l'empreinte que
`lbp.json` attend, ou si une personne sans profil doit recevoir un modèle
absent ou abîmé. D'où l'ordre des étapes plus bas : les modèles avant la clé.

La même personne dans deux salles : la seconde part hors ligne, par la
condition 5, car un compte RPCN ne se connecte qu'une fois à la fois. Le
journal dit :

    {"lbp_rpcs3": "hors_ligne", "condition": 5, "raison": "compte déjà en partie dans une autre salle", "profil": "deja_la"}

Le joueur de cette salle joue hors ligne. S'il va vers la communauté, le jeu
demande « Do you want to go online? » (ou d'accepter l'EULA, pour un profil
jamais connecté) ; « Yes » donne « Failed to sign in », et la partie
continue. Sans cette condition, la seconde salle partait en ligne, RPCN
refusait le second login, et « Yes » faisait planter RPCS3, deux fois sur
deux au labo final. Si le script d'une salle est tué, son moteur peut rester
connecté jusqu'au départ suivant de cette salle : pendant ce temps, la
personne joue hors ligne dans ses autres salles. Si Docker ne répond pas,
la salle part hors ligne aussi, avec la raison « docker ne dit pas si le
compte est en partie dans une autre salle ». Dive In étant coupé, une salle
ne rejoint pas la partie d'une autre ; le jeu entre salles n'a jamais été
essayé.

### La clé `lbp` et `lbp.json`

Le geste qui met les salles en ligne est une ligne de plus dans
`~/.config/nel3ab/ps3.json` :

```json
  "lbp": "lbp.json"
```

`lbp.json`, à côté, dans `~/.config/nel3ab/lbp/`, est écrit par la
préparation, jamais à la main : le réseau, l'image du porteur par son
empreinte, l'adresse de RPCN, l'empreinte des deux fichiers du correctif, et
les chemins absolus des dossiers du correctif, des modèles et des comptes.
Retirer la clé remet toutes les salles LittleBigPlanet hors ligne, au départ
suivant de chacune.

### Les comptes

Un compte par personne du tailnet, créé par
`python3 -m moteurs.rpcs3.lbp.comptes synchroniser` : à chaque départ de
l'unité, ou à la main depuis `~/nel3ab-retro`. Le nom en ligne, le NPID, est
le pseudo du salon nettoyé (3 à 16 caractères parmi `A-Z a-z 0-9 _ -`),
sinon le nom que le salon propose, sinon « joueur », suivi d'un numéro en cas
de doublon. Il est fixé à la création et jamais renommé. Le fichier
`comptes/joueur-<clé>.json` (mode 600) porte le NPID et le mot de passe sous
sa forme dérivée ; il ne s'affiche pas. Une personne qui a déjà son fichier
n'est pas touchée. Un passage coupé reprend au suivant (`comptes/en-cours/`).

Un passage qui a lancé au moins une fois la commande de création de Refresh,
réussie ou non, redémarre ensuite le Refresh de l'unité, une fois, par la
commande `redemarrer_refresh` d'`outils.json`. Cette commande de création
démarre un Refresh entier, qui
arrête le travail de fond de celui qui tourne : nettoyage, statistiques,
Cool Levels. Le redémarrage le lui rend. Refresh ne répond pas pendant 2,5 à
3,6 s ; au labo, une salle en partie a réessayé sans message. Le journal de
l'unité garde la ligne `{"etape": "refresh", "redemarre": true}` et ce que
le redémarrage a dit. Un passage qui n'a rien créé ne redémarre rien.

Codes : 0 fait ; 10 refusé (configuration, tailscaled muet, un autre passage
en cours) ; 11 au moins une personne sans compte, ou le redémarrage de
Refresh raté.

### L'unité

| Geste | Commande |
|---|---|
| installer (sudo) | `sudo install -m 644 deploy/nel3ab-lbp.service /etc/systemd/system/`, puis `sudo systemctl daemon-reload` et `sudo systemctl enable --now nel3ab-lbp` |
| état | `systemctl status nel3ab-lbp` : active, et le code du départ |
| journal | `journalctl -u nel3ab-lbp`, et `~/.local/state/nel3ab/lbp/journaux/` pour les conteneurs retirés |
| relancer | `sudo systemctl restart nel3ab-lbp` : un service tombé seul reste arrêté jusque-là, Docker ne le relance pas |
| arrêter | `sudo systemctl stop nel3ab-lbp` : Refresh, RPCN, une copie `pg_dump`, PostgreSQL, puis le réseau du jeu retiré ; une salle qui part ensuite est hors ligne |

Codes du départ : 0 en marche ; 10 refusé avant tout conteneur (préparation
absente, réglage de Refresh changé à la main, réseau d'une autre forme,
sous-réseau déjà routé, service déjà en marche, import en cours) ; 11 un
service n'a pas démarré ou n'a pas répondu, et ce qui était lancé est
arrêté ; 12 services en marche mais comptes ou redémarrage de Refresh ratés,
que systemd compte comme un succès. Un départ ordinaire prend environ 6 s.
Le premier, qui crée un compte par personne, est estimé à 250 s pour 23
personnes (non mesuré) ; l'unité laisse 600 s aux comptes et 1 260 s au
départ entier. Sans Docker au démarrage de la machine, systemd ne lance pas
l'unité ; une fois Docker revenu, `sudo systemctl start nel3ab-lbp`.

### Une fois, avant la première soirée

Dans cet ordre, quand aucune salle ne tourne, depuis l'arbre principal (les
commandes écrites dans `outils.json` nomment l'arbre d'où la préparation
part) :

```
cd ~/nel3ab-retro
LABO=~/nel3ab-labo/playstation/essais/lbp-niveaux

# 1. La préparation : dossiers, secrets, RPCN, correctif, fichiers de Refresh,
#    lbp.json, outils.json, et la copie vérifiée du magasin.
/usr/bin/python3 -B -m moteurs.rpcs3.lbp.preparer \
    --rpcn "$LABO/serveur/sources/rpcn-1.12.1/rpcn-linux.tar.gz" \
    --correctif-labo "$LABO/serveur/patch/imported_patch.yml" \
    --config-correctif "$LABO/serveur/patch/patch_config-actif.yml" \
    --magasin "$LABO/selection-5000/ressources" \
    --index "$LABO/selection-5000/index/ressources.jsonl"

# 2. L'import, l'unité absente ou arrêtée (sinon il refuse, code 10) :
#    2 534 publications. Au labo final, le passage complet a pris 825,5 s
#    et 176 redémarrages de son propre Refresh (2 459 publications, après
#    un premier passage coupé à 75).
mkdir -m 700 ~/.local/share/nel3ab/lbp/import
/usr/bin/python3 -B -m moteurs.rpcs3.lbp.importer planifier \
    --selection "$LABO/selection-5000/selection-retenue.json" \
    --recu "$LABO/selection-5000/liste-retenue.json" \
    --archive "$LABO/base/archive/dry.db" \
    --magasin ~/.local/state/nel3ab/lbp/niveaux \
    --sortie ~/.local/share/nel3ab/lbp/import/plan.json
/usr/bin/python3 -B -m moteurs.rpcs3.lbp.importer importer \
    --plan ~/.local/share/nel3ab/lbp/import/plan.json \
    --recu-import ~/.local/share/nel3ab/lbp/import/recu.json

# 3. Les modèles, depuis les trois profils sources du labo final (leur
#    provenance : final/salles/preuves/sources-provenance.md).
/usr/bin/python3 -B -m moteurs.rpcs3.lbp.modeles construire \
    --lune moteurs/rpcs3/lbp/lune-lbp3.json \
    --archive "$LABO/base/archive/dry.db" \
    --magasin ~/.local/state/nel3ab/lbp/niveaux \
    --sortie ~/.local/share/nel3ab/lbp/modeles \
    --source-lbp1 "$LABO/final/salles/sources/lbp1/BCES00141_USER1" \
    --source-lbp2 "$LABO/final/salles/sources/lbp2/BCES00850_USER1" \
    --source-lbp3 "$LABO/final/salles/sources/lbp3/BCES01663_USER1"
```

Puis les chiffres de l'archive (ADR D84), que l'unité exige au départ. Lors
d'une mise à jour du code qui les demande pour la première fois, ils
s'écrivent avant la fusion, depuis le worktree (ADR D84, « Going live ») ;
l'unité refuse, avant Docker et avec la cause, un fichier que Refresh
refuserait :

```
/usr/bin/python3 -B -m moteurs.rpcs3.lbp.importer chiffres \
    --plan ~/.local/share/nel3ab/lbp/import/plan.json \
    --recu-import ~/.local/share/nel3ab/lbp/import/recu.json \
    --archive "$LABO/base/archive/dry.db"
```

Puis l'unité (tableau plus haut), qui crée les comptes en démarrant, et la
vérification, l'unité en marche, six minutes après son départ (le travail de
fond de Refresh ajoute les chiffres à 500 niveaux par minute). Elle exige
des cœurs et des pouces égaux à ceux du fichier (personne n'en donne en
lecture seule), des joueurs uniques et des parties au moins égaux, et ne lit
pas les fins de niveau :

```
/usr/bin/python3 -B -m moteurs.rpcs3.lbp.verifier \
    --plan ~/.local/share/nel3ab/lbp/import/plan.json \
    --chiffres ~/.local/share/nel3ab/lbp/chiffres-archive.json \
    --sortie ~/.local/share/nel3ab/lbp/import/verification.json
```

Enfin la clé `lbp` dans `ps3.json`, et `just deploy-check`.

- **Notre Refresh** se construit sur la machine, aucun registre ne le sert,
  depuis un worktree (la recette refuse l'arbre principal, où elle
  réécrirait son manifeste hors d'une fusion) :
  `/usr/bin/python3 -B -m moteurs.rpcs3.lbp.refresh.construire --archive
  <archive GitHub de 4060ec45> --travail <dossier>` (son en-tête dit où la
  prendre). Une image reconstruite a un autre identifiant : le reporter de
  `manifeste.json` dans `IMAGES["refresh"]` de `services.py`, commiter les
  deux et fusionner. Le départ de l'unité et celui de l'import refusent une
  image absente ou sans nos étiquettes, et disent ce remède entier. Elle
  n'existe que dans le Docker de la machine, et se perd par `docker image
  prune -a`, une réinstallation, ou une reconstruction qui lui prend son
  étiquette (vu le 7 décembre 2026) : chaque construction a donc la sienne,
  la recette suivie de l'instant UTC. L'image d'aujourd'hui :
  `sha256:6effa4f8…`, étiquette
  `nel3ab/refresh:v3.7.2-archive.1-20261207T204234Z` (le manifeste dit
  l'identifiant entier). Ses essais C# et leurs mutants :
  `just refresh-essais`, à chaque changement de la retouche (hors de
  `local`, il demande Docker et le réseau pour NuGet).
- **La préparation** vérifie tout sans rien écrire, puis ne fait que ce qui
  manque, dossiers en 700 et secrets en 600. Un produit déjà là mais
  différent est refusé, jamais écrasé. Une image Docker absente est nommée
  avec la commande `docker pull` qui manque, ou, pour notre Refresh, celle
  qui le construit. Le correctif de production
  attendu a le SHA-256 `9ccbee3f…`. Au labo final, elle a pris 36,9 s,
  cache chaud.
- **Mettre à jour `outils.json`.** Une version nouvelle du code peut écrire un
  `outils.json` différent (291682d y a ajouté `import.verifier` et
  `import.verrou`). La préparation refuse alors l'ancien (code 10), en
  nommant les clés qui diffèrent, jamais leurs valeurs, et le remède :
  retirer `~/.config/nel3ab/lbp/outils.json`, puis relancer la préparation,
  qui reste son seul écrivain. Il en va de même pour `lbp.json`.
- **Le texte d'accueil.** Refresh montre `LicenseText` de
  `refreshGameServer.json` en tête des conditions que LittleBigPlanet 2
  affiche à la connexion. Depuis ADR D84, sa dernière ligne dit que ce
  Refresh est une version modifiée (licence AGPL-3.0) et donne l'adresse du
  dépôt public, où `main` est poussé avant le redémarrage qui met une
  version en service. Notre Refresh n'ajoute plus après lui la ligne « …
  is operated by Administrator, who you can email at refresh@example.com »
  (décision du propriétaire du 7 décembre 2026, ADR D84) : les conditions
  sont ce texte, puis le copyright et l'avis AGPL de Refresh. Les deux
  lignes Discord de Refresh restent dans son code, vides ici. Une version
  du code qui change ce texte trouve l'ancien : la préparation refuse
  (code 10) en nommant `LicenseText`. Le
  remède : retirer `~/.local/state/nel3ab/lbp/refresh/refreshGameServer.json`,
  relancer la préparation, puis redémarrer l'unité, car Refresh ne lit ce
  texte qu'à son départ. Le fichier retiré ne porte que ce que la
  préparation écrit, tant que personne n'y a touché à la main (le 7 décembre
  2026, il était identique, octet pour octet, à ce qu'elle écrit).
- **L'import** est rejouable : il lit d'abord ce que Refresh a déjà, et ne
  republie rien. Code 10 : refusé avant tout travail ; 11 : arrêté après le
  début, relancer la même commande.
- **L'import et l'unité.** Tant que les services de l'unité tournent,
  l'import refuse (10) et le dit, avant toute ligne de commande de Refresh
  et tout conteneur : une ligne de commande arrêterait le travail de fond du
  Refresh de l'unité. Sinon il tient le verrou commun des services jusqu'à
  sa fin, et l'unité ne peut pas partir entre-temps ; elle refuse aussi
  tant qu'un conteneur de l'import tourne. Si un import tué net laisse ses
  conteneurs, le suivant refuse de partir ; depuis `~/nel3ab-retro`,
  `/usr/bin/python3 -B -m moteurs.rpcs3.lbp.services import-arreter` les
  arrête. Il retire aussi le réseau du jeu, sauf si les services de l'unité
  tournent : ce réseau est alors le leur, et il le dit (`reseau_garde`). Si
  Docker refuse de le retirer, le message nomme, sur une ligne, les
  conteneurs que Docker y dit attachés.
- **Les rôles.** `archive` ne reçoit Trusted que s'il reste à publier,
  `nel3ab-import` Curator que s'il reste à compléter. Ils sont rendus à la
  fin, sur un signal aussi, et encore au début de l'import suivant.
- **Les modèles** : une commande relancée garde les modèles déjà faits qui
  tiennent leur manifeste, et construit seulement ceux qui manquent. Un modèle
  figé ne se réécrit jamais ; le refaire demande de le retirer à la main. Le
  labo final a construit les trois en 1,27 s depuis les mêmes sources.
  Garder `final/salles/sources/` tant que les modèles de production ne sont
  pas construits. Lire `moteurs/rpcs3/lbp/lune-lbp3.md` avant le feu vert :
  les 61 niveaux de la lune, dont des titres d'horreur.
- **La vérification** doit dire qu'aucun utilisateur de Refresh ne garde un
  rôle.

### Ce qu'il faut regarder

- `systemctl status nel3ab-lbp` : actif, code 0 (ou 12, et alors relancer la
  synchronisation des comptes).
- Le journal du worker, à chaque départ LittleBigPlanet : la ligne
  `lbp_rpcs3`, et sa condition quand la salle est hors ligne.
- `garde.json` de l'emplacement : aucun avertissement « Correctif » ou
  « RPCN ». Un échec « RPCN » dit qu'une salle partie en ligne n'a pas pu se
  connecter : services arrêtés pendant que le réseau du jeu reste, pas de
  route, ou un login refusé. Une salle partie hors ligne, condition 5
  comprise, n'a pas cette garde : sa raison est dans le journal du worker.
- `~/.local/state/nel3ab-abri/etat.json` : `base_lbp` vaut « copiée » tant
  que l'unité tourne ([la copie chiffrée](abri.md)).
- `just deploy-check` : l'unité installée identique à celle du dépôt, et
  `deploy/services-a-jour.sh` qui compare son départ à la date de
  `services.py`. Une fois l'unité installée, retirer son nom de
  `deploy/unites-optionnelles`.

Jamais `deploy/mettre-en-service.sh` pour l'atelier : il installe d'autres
unités et relance le salon, la boîte noire et Caddy, et relancer Caddy coupe
les joueurs.

**Revenir en arrière.** Retirer la clé `lbp` de `ps3.json` : chaque salle
LittleBigPlanet repart hors ligne à son départ suivant.
`sudo systemctl disable --now nel3ab-lbp` arrête les services et écrit une
dernière copie de la base. Ce retour n'a pas été essayé.

## Les manettes des places libres (ADR D85)

Une place libre est une manette débranchée pour le jeu, d'après le fichier
`seats` que le worker écrit dans chaque salle externe : une place prise s'y
ajoute tout de suite, une place quittée en sort 5 s plus tard, et la place 1
y reste quand personne n'est assis. Aucune autre règle pour la place 1.

- **PS3.** `rpcs3.sh` lance le suiveur des places
  (`/probe/manettes_branchees.py noeuds`) avant RPCS3, une fois rangé le
  journal du départ précédent. Il attend que RPCS3 ait lié ses quatre
  manettes, puis passe en 0000 le nœud d'une place libre dans le conteneur
  (le nœud de l'hôte reste en 0600), et le rouvre quand la place est prise.
  Il rouvre tout dès qu'un programme s'arrête pour en lancer un autre
  (exitspawn, Black Ops II : les lignes `_sys_process_exit2(` et « SYS:
  Stopping emulator »), avant le nouvel `Init` de RPCS3. La salle écrit
  « Keep pads connected: false » dans `config.yml`, et la garde le vérifie
  encore. Avec la seule place 1, LittleBigPlanet 1 fait entrer un Sackboy,
  pas quatre ; un joueur qui arrive en reçoit un, dans l'introduction sans
  appuyer, dans « First Steps » en appuyant sur croix ; un joueur parti
  laisse le sien à l'écran, immobile, sans pause, et le reprend à son
  retour. RPCS3 reconnaît chaque manette par son nom : la place N reste la
  manette N, et un joueur seul en place 2 peut prendre la place 1 d'un
  toucher sur la place libre, sans rien bloquer. Un suiveur qui refuse
  laisse les quatre manettes branchées, comme avant, et une ligne sur la
  sortie de la salle le dit.
- **PS4.** La salle passe les manettes sous `/dev/nel3ab/p1` à `p4`, et
  `shadps4.sh` lance le suiveur (`liens`) avant shadPS4 : un lien par place
  prise dans un `/dev/input` en mémoire au compte du moteur. Sans lui, la
  partie ne part pas (sortie 150). shadPS4 numérote les manettes à leur
  arrivée : les places prises dans les 5 s après la mise en place du
  suiveur entrent dans l'ordre des places, la place 1 en joueur 1 ; ensuite,
  une manette qui arrive prend la première case libre de la console, comme
  sur une vraie PS4. Changer de place ne fait donc pas de soi le joueur 1,
  et dans Cuphead, un joueur parti plus de 5 s, ou une place quittée pour une
  autre, bloque la partie sur « WIRELESS CONTROLLER DISCONNECTED, Player N »
  jusqu'au retour d'une manette.
- **PS2.** Rien ne change : PCSX2 n'offre aucun levier sans correctif.

À lire après une partie : `manettes-branchees.jsonl` dans l'emplacement, et
pour la PS3 les lignes « Evdev device N connected » ou « disconnected » de
`home/.cache/rpcs3/RPCS3.log`. Le retour arrière est un `git revert` des
onze commits du chantier (`git log --oneline 60f43c3..chantier/manettes-branchees`) :
aucun état à défaire.

## Plusieurs sauvegardes par jeu (depuis le 8 décembre 2026, ADR D86)

Sur la branche `integration/sauvegardes-multiples`, ni fusionnée ni en
service au 8 décembre. Une personne connue peut avoir jusqu'à cinq
sauvegardes vivantes d'un même jeu : la n°1 garde son nom, `joueur-<clé>`, et
les suivantes s'appellent `joueur-<clé>-s2` à `joueur-<clé>-s99`, à côté
d'elle dans `<state>/<titre>/`. Aucun adaptateur n'a changé : le motif `SLOT`
du socle acceptait déjà ces noms.

- **PS2 et PS4** : chaque sauvegarde numérotée a ses cartes mémoire (PS2) ou
  son `xdg/shadPS4/home` (PS4), comme un emplacement de plus.
- **PS3** : le partage du titre (D73, D77) reste commun. Le registre des
  prêts nomme l'emplacement exact, et l'archive d'une sauvegarde numérotée
  s'écrit `history/joueur-<clé>-s2-<nanosecondes>`. D'après le code
  (`archive_de` ancre le nom exact de l'emplacement), le rendu d'un prêt
  interrompu cherche ce nom-là, jamais celui du n°1 ; aucun essai ne le
  montre encore pour une sauvegarde numérotée.
- **LittleBigPlanet en ligne** : une sauvegarde numérotée joue sous le compte
  de sa personne, `comptes/joueur-<clé>.json`, sans fichier de compte par
  numéro (condition 3 plus haut). Chaque sauvegarde neuve sans
  `<profil>_USER1` reçoit le modèle. LittleBigPlanet 2 et 3 sont deux jeux :
  une personne peut jouer aux deux en même temps, et la seconde salle part
  hors ligne (condition 5).
- Une personne ne joue qu'une sauvegarde d'un jeu à la fois : le worker prend
  `.personal-locks/joueur-<clé>`, le nom du n°1, quel que soit le numéro.

Ce qui le prouve aujourd'hui : sept fichiers dorés, un `*-joueur-numerote`
par console et `ps3-lbp-en-ligne-numerote`, qui part en ligne sous le compte
de la personne et laisse le profil du n°1 intact. Le labo PS3 du 8 décembre
2026 (LittleBigPlanet 2, sur une copie figée de la branche, contre un Refresh
de labo sur d'autres sous-réseaux que ceux de la production) a vu un `-s2` en
ligne sous le compte de la personne, le profil du n°1 intact et le n°1
reconnecté après lui, une deuxième sauvegarde de la même personne refusée
pendant que la première jouait, et un prêt rendu à `-s2` après un script de
salle tué (ADR D86, « review and labs »). Aucune salle de production PS2, PS3
ou PS4 n'a encore joué une sauvegarde numérotée ; LittleBigPlanet 1 et 3
n'ont pas eu de `-s2`.

À cinq sauvegardes vivantes, « nouvelle partie » est grisée et le salon la
refuse. Libérer une place se fait à la main jusqu'à « Ranger », sans salle de
cette personne ouverte sur ce jeu, dans `<state>/<titre>/` :

```sh
mkdir -p history
mv joueur-<clé>-s3 "history/joueur-<clé>-s3-$(date +%s%N)"
```

`history/` n'existe pas tant que rien n'y a été rangé, et « nouvelle partie »
n'y range plus rien : sans le `mkdir -p`, le `mv` échoue (relecture du
8 décembre 2026, défaut 11).

Une sauvegarde neuve de LittleBigPlanet 2 jouée dans une deuxième salle, en
disposition C, pèse 1,24 Go sur le disque (labo PS3 du 8 décembre 2026,
1 240 133 632 octets) : RPCS3 installe `NPEA00243` du disque, 1,1 Go, dans
l'emplacement neuf à son premier départ, qui atteint alors RPCN en 2 min 33 s.
Les 1,24 Go sont ceux de la sauvegarde 1 de Bo après une reprise. La sauvegarde
2 d'Ana, jouée dans la salle qui écrit le partage, pesait 23 Mo après sa
première partie. Les deux relevés portent sur LittleBigPlanet 2.

## Ce qu'une partie laisse dans son emplacement

| Fichier | Ce qu'il dit |
|---|---|
| `rpcs3-horodate.log`, `shadps4-horodate.log`, `pcsx2-horodate.log` | la sortie du moteur, chaque ligne datée ; rangée avant chaque départ, huit gardées |
| `journaux/<heure>-<journal>` | le journal propre du moteur de chaque départ, rangé avant le suivant ; huit gardés par nom |
| `demarrages.jsonl` | un reçu par départ : exécutable et provenance, réglages, affichage, manettes, et pour la PS2 l'empreinte du BIOS et de ses compagnons ; ses erreurs dans `demarrages.err` |
| `manettes-branchees.jsonl` | PS3 et PS4 : le suiveur des places (ADR D85), une ligne par changement (places lues, nœud ou lien branché ou débranché, liaison de RPCS3, arrêt d'un programme) ; rangé avant chaque départ dans `journaux/`, huit gardés |
| `manettes-branchees.err` | les erreurs du suiveur, jamais perdues : chaque départ y ajoute les siennes, et il n'est jamais rangé |
| `garde.json` | pourquoi la garde a arrêté le moteur, s'il l'a fait (le conteneur sort alors sur 154) ; pour la PS2, sous `avertissements`, les autres erreurs que PCSX2 a signalées sans arrêter la partie (16 textes au plus) ; pour la PS3, sous `avertissements` avec `reglage`, `lu` et `attendu`, un mode de shaders appliqué autre que « Async Recompiler (multi-threaded) », ou aucune ligne « Shader Mode » dans la minute du départ (ADR D74) ; pour la PS3 encore, « Keep pads connected » lu autrement que « false » : les places libres resteraient branchées pour le jeu, et une manette que RPCS3 n'a pas pu lier à son `Init` (« bindPadToDevice failed ») : elle n'aura pas de manette de la partie (ADR D85) ; pour la PS3 et la PS4, un suiveur des places qui s'arrête avant le moteur (ADR D85) ; pour une salle LittleBigPlanet en ligne, « Correctif » (aucun correctif du serveur local appliqué dans la minute) et « RPCN » (aucune connexion en 300 s, ou un échec de connexion dit tout de suite) (ADR D81) |
| `home/.config/rpcs3/rpcn.yml`, `patches/imported_patch.yml`, `patch_config.yml` | une salle LittleBigPlanet en ligne seulement : le compte RPCN de la personne (mode 600, retiré à la fin de la partie) et le correctif du jeu ; une salle hors ligne retire ceux d'un départ précédent |
| `bios/` | PS2 seulement : `bios.nvm`, `bios.mec` et les points de montage vides du BIOS |
| `captures/*.png`, `captures/grim.log` | les captures toutes les `captures_s` secondes, et les erreurs de l'outil |
| `performance/` | les relevés de MangoHud, seulement avec `mangohud: true` |
| `emulator.log`, `lifecycle.json`, `exit.json`, `plantages/`, `backups/` | comme pour les autres salles du socle |

Les sauvegardes des joueurs : `pcsx2/PCSX2/memcards` (PS2),
`home/.config/rpcs3/dev_hdd0/home` et les dossiers `<titre>_USER*` de
`home/.config/rpcs3/dev_hdd0/game` (PS3), `xdg/shadPS4/home` (PS4). Une partie
PS3 se range sous le nom que le jeu choisit, pas sous le titre du disque :
`BLES01764-NARUTO_STORM3-` pour le disque `BLES01951`. Les copies `backups/`
d'un emplacement PS3 tiennent `home/` et `game/<titre>_USER*/`. La copie sur le NAS
garde les sauvegardes et laisse de côté ce que les salles refont : le
partage PS3 (`**/partage-rpcs3`, dossiers mis de côté compris), le reste de
`dev_hdd0/game` et le firmware d'un emplacement, les caches.

## La boîte noire

Elle reconnaît `pcsx2-qt`, `rpcs3`, `shadps4` et `shadPS4:Main`. Elle lit les
noms des moteurs dans le manifeste à son démarrage.

Elle capture une « chute » quand la médiane des images reçues passe sous
50 par seconde, une règle stricte. Deux consoles ont un plafond
(`boite_noire_plafonds_console`), et leur seuil est 0,9 de ce plafond :

| Console | Plafond | Seuil | Pourquoi | Ce que ça coûte |
|---|---|---|---|---|
| PS3 | 30 | 27 | Naruto présente 30 images par seconde : au seuil de 50, la salle chuterait toutes les cinq minutes | un jeu PS3 à 60 qui tombe à 30 n'est pas capturé |
| PS2 | 50 | 45 | un jeu PAL présente 50,00 images par seconde, et la page lit déjà 49 à un écart médian de 20,3 ms | un jeu NTSC à 59,94 qui tombe entre 45 et 49 n'est pas capturé |

Un jeu que la table des jeux nomme garde son propre plafond. Le film
d'ouverture de Budokai Tenkaichi 3 arrivait à 25 images par seconde le
2 décembre, quand PCSX2 ne présentait que les images nouvelles. Depuis, la
salle lui fait présenter chaque image (`SkipDuplicateFrames` à faux), et ce
qu'une salle reçoit pendant un film n'est pas mesuré. Si c'est encore 25, un
film de plus de trente secondes déclenche une capture.

### Les blocages de la carte graphique (depuis le 3 décembre, ADR D74)

La boîte noire suit le journal du noyau (`journalctl -k -f`, 0,01 % d'un
cœur et 34 Mio mesurés) et y lit chaque blocage de la carte : l'anneau, le
processus que le noyau nomme, sa réinitialisation, et les défauts de page.
Elle rattache le processus à sa salle par son pid et sa naissance ; un
`ffmpeg` de Jellyfin est « hors salle ». Chaque épisode s'écrit dans les
relevés, en clair, par exemple :

    la carte graphique s'est bloquée 2 s (délai du noyau) puis réinitialisée : rpcs3, salle 1, anneau gfx_0.0.0

Un blocage demande une capture « reset GPU » de sa salle (dossier
`…-salleN-reset-gpu`), avec tout ce qu'une chute garde. Elle a sa propre
pause d'une minute par salle : une chute ne la fait pas taire, ni l'inverse.
Chaque capture, chute comprise, garde dans `noyau.log` les lignes
`amdgpu` et `[drm]` du noyau, de trois minutes avant elle à sa fin.

Pour relire :

- `just boite-noire 2026-12-02` liste les blocages du jour et les trous du
  suivi (« suivi du noyau perdu », « repris ») ;
- `just chronologie 2026-12-02 13:40-13:45` les liste pour la plage, et un
  moment difficile d'une salle porte la phrase de chaque blocage qui le
  chevauche, de sa salle ou hors salle.

Chaque relevé porte `noyau_suivi` et le coût du suiveur
(`boite_noire.noyau_ms`). Un blocage pendant le redémarrage de la boîte
noire n'est pas lu : `journalctl -k` le garde.

RPCS3, lui, est surveillé dans son propre journal : sa garde lit le mode de
shaders qu'il APPLIQUE, sur toute la partie. Un autre mode que « Async
Recompiler (multi-threaded) », ou aucune ligne « Shader Mode » dans la minute
du départ, s'écrit dans `garde.json` et sur une ligne de la sortie du moteur
(que `docker logs`, la capture de la boîte noire et `plantages/` gardent).
La partie n'est pas arrêtée : les deux coûts sont dans l'ADR D74.

## Ce qui manque, et le restera pour l'instant

- **Pas de bouton PS.** La trame des manettes a 16 boutons et aucun bit pour
  lui. Un dialogue du système qui le demande bloquerait la manette.
- **Share, sur PS4, est le clic du pavé tactile.** La touche MOINS est le
  clic du pavé, la touche que shadPS4 y met par défaut. Une manette tenue
  l'envoie par son bouton Share (Create), pas par son pavé : le panneau
  « Touches et manettes » le dit sous les boutons. L'indice du vrai clic du
  pavé dans un navigateur n'est pas mesuré. Aucun balayage du pavé.
- **Pas de pression** des boutons (PS2), pas de mouvement (PS3, PS4), et des
  gâchettes L2 et R2 tout ou rien.
- **Une image 4:3 entre deux bandes noires.** La sortie de Sway fait toujours
  1280x720 : un jeu PS2 en 4:3 y arrive avec ses bandes.
- **Deux questions au premier « New Game » d'un jeu PS2**, parce que les
  cartes mémoire naissent sans format. Répondre Yes deux fois.
- **Des textes du système qui peuvent manquer** sur PS4. shadPS4 n'a ni les
  polices ni les modules système d'une vraie PS4 : il les imite (HLE).
- **Un jeu PS4 qui demande à redémarrer termine la salle.** shadPS4 relance
  un enfant et sort sur 0.
- **Les places 3 et 4** n'ont été essayées sur aucune des trois consoles.
  Pour la PS2, elles passent par le multitap du port 1 (1B et 1C), et chaque
  jeu l'accepte ou non ; Budokai Tenkaichi 3 se joue à deux.
- **Aucun verrou.** Deux salles PS3 ont joué ensemble au labo, à deux
  chacune ; elles laissaient 21 à 26 % de la machine inactive en moyenne.
  Une salle PlayStation à côté d'une salle Switch n'a pas été mesurée.
- **Black Ops II meurt en match quand le processeur sature** (labo du
  5 décembre, `essais/contenus-ps3/rapport.md`). Son propre contrôle le tue
  après 30 s sans tour de sa boucle principale (« Hang detected. », puis une
  faute volontaire) : sept fois en six épisodes de saturation, jamais en
  24 minutes sans. Le démarrage d'une deuxième salle Black Ops II (environ
  cinq minutes de compilation pour une personne neuve) suffit, et deux matchs
  en même temps meurent tous les deux. Le disque 1.00 fait de même. Rien ne
  réserve encore de processeur à la salle qui joue.
- **Les contenus que le disque ne cherche pas.** Un contenu de
  LittleBigPlanet n'est qu'une clé ; le programme du jeu doit connaître son
  nom. Les disques en cherchent 34 sur 49 (LittleBigPlanet 1), 4 sur 40
  (LittleBigPlanet 2) et 1 sur 15 (LittleBigPlanet 3, aucun costume vu).
  Les mises à jour de LittleBigPlanet ne sont pas encore récupérées.
- **Un seul jeu par console prouvé.** Un autre jeu PS2 et un jeu NTSC n'ont
  pas tourné. Black Ops II a tourné dans une vraie salle le 4 décembre
  (15 min 43 s, deux gels pendant des rafales de compilation SPU, carnet du
  4 décembre), sans preuve écrite comme celle de Naruto.
- **Les réglages par jeu de RPCS3 vus au labo, pas encore dans une vraie
  salle.** La ligne « Applying custom config: » est dans les 14 journaux de
  RPCS3 du labo LittleBigPlanet du 5 décembre. Black Ops II n'en a plus
  (ADR D75) ; LittleBigPlanet 2 et 3 sont plus réguliers avec, LittleBigPlanet
  et SSX égaux (labo `reglages-ps3`).

## Refaire la série de la carte graphique

Le banc du 2 décembre 2026 est dans `~/nel3ab-labo/playstation/essais/gpu/`.
Son mode d'emploi est `refaire-la-serie.md`, son rapport `rapport.md`, ses
outils dans `outils/`. Il ne touche ni au dépôt, ni aux services, ni à
Jellyfin. Le refaire avant de changer de version de RPCS3, avant d'essayer un
réglage contre le blocage (le plan `plans2/b3-reglage.json` est écrit), ou
pour mettre shadPS4 ou PCSX2 sous les mêmes sondes (le plan d'endurance le
contient pour shadPS4).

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

## Refaire la preuve des adaptateurs

La preuve du 3 décembre 2026 est dans
`~/nel3ab-labo/playstation/essais/preuve-adaptateurs/` : son rapport
`rapport.md`, son résumé `resume.json`, ses outils dans `outils/`, ses plans
et scripts figés dans `plans/`, et les analyses de la fin dans `fin/`.

- Elle lance une salle de labo par le vrai code du socle
  (`outils/salle.py`, lu dans le dépôt en lecture seule), sous des noms de
  conteneur qui ne ressemblent jamais à une salle. Ce qui diffère de `serve()`
  est écrit dans chaque run (`ecarts.json`) : pas de `capture.py`, un
  enregistreur à la place, et un arrêt demandé par un fichier.
- `outils/veille.py` fait un contrôle de garde toutes les 1,5 s pendant toute
  la session. Une salle de joueur ou un travail de CI arrête tout, à la façon
  de la salle. Un Chrome de l'hôte, un client KFD ou les essais d'un autre
  agent gâchent seulement une phase mesurée, qui est alors écartée. Un
  transcodage Jellyfin est noté, jamais bloquant.
- `outils/lancer.py <run> <ps2|ps3|ps4> <emplacement>` démarre une salle ;
  `outils/arreter.py <run> <raison>` l'arrête comme le fait la salle.
- `outils/phase-ab.sh <run> <A|B>` joue une phase mesurée de la comparaison
  du partage PS3. Ne jamais éditer un script pendant qu'il tourne.

La refaire avant de changer de version d'un moteur, après un changement d'un
adaptateur, ou pour un nouveau jeu.

## Mettre en service, et revenir en arrière

Fait le 3 décembre 2026 : la PS2, la PS3 et la PS4 sont en service depuis 20:57 UTC, avec le BIOS SCPH-70004 du propriétaire pour la PS2. Les étapes ci-dessous restent la recette, et le retour en arrière.

L'ordre compte. Un worker d'avant lirait une fiche `ps2` ou `ps3` comme une
console inconnue et donnerait le disque à Dolphin ; il ne listerait pas les
dossiers PS4. Un salon d'avant ne connaît pas les consoles qu'un nouveau
worker annonce.

1. Fusionner `chantier/playstation` dans `main` par `git merge --ff-only`,
   quand aucun conteneur de salle ne tourne. Fait le 3 décembre 2026
   (`main` 248e4be, CI verte sur 836a025).
2. Construire le worker (`cd core && cargo build --release -p nel3ab-worker`)
   **avant** d'installer les unités. Rien ne redémarre à cette étape, mais
   une salle qui démarrerait ensuite prendrait ce worker : faire cette étape
   et la suivante d'affilée, quand aucune salle n'est ouverte.
3. Depuis le dossier de production, sur `main` :
   `sudo bash deploy/mettre-en-service.sh`. Le script valide le Caddyfile,
   installe les unités (elles balaient maintenant `~/roms/ps2`), vérifie que
   le salon s'importe avec l'interpréteur que systemd lance, puis redémarre
   ensemble le salon, la boîte noire et Caddy. Il finit par
   `just deploy-check`. La boîte noire lit les noms des moteurs et les
   plafonds des consoles à son démarrage.
4. Les salles prennent le nouveau worker à leur prochain démarrage ; une salle
   ouverte pendant la mise en service garde l'ancien jusqu'à sa fermeture.
5. Installer PCSX2, RPCS3 et shadPS4 par `installer.py` (section
   « Installer un moteur »). Copier le firmware de la PS3. Poser le BIOS de la PS2 et
   ses compagnons dans un dossier, en 0600 ou 0400. Écrire `ps2.json`,
   `ps3.json` et `ps4.json`. Créer `~/roms/ps2`, `~/roms/ps3` et
   `~/roms/ps4`, puis y mettre les jeux.
6. La preuve dans une vraie salle, pour chaque console : un jeu lancé depuis
   le salon, l'image reçue par les pages, chaque manette lue dans le jeu, le
   son, un arrêt propre (`window_closed` dans `lifecycle.json`), une partie
   reprise. Pour la PS3, une seconde personne sur le même titre, sans
   question d'installation.

**Retirer les jeux sans toucher au code.** Déplacer chaque jeu, avec sa
fiche et son image, hors de `~/roms/ps2`, `~/roms/ps3` et `~/roms/ps4`. Pas
la fiche seule : une image ISO restée sans sa fiche partirait chez Dolphin,
comme un jeu « ? ». Le worker ne liste plus ces jeux à la prochaine ouverture
de salle. Les emplacements et les partages restent sous `state`.

**Revenir au code d'avant.** Dans l'ordre inverse : d'abord les unités sans
les dossiers PlayStation, ou les jeux retirés, puis l'ancien worker, puis le
salon et la boîte noire. Un ancien worker devant une fiche `ps2` ou `ps3`
proposerait le disque à Dolphin. Ce retour n'a pas été essayé.
