"""RPCS3 pour la salle PlayStation 3: disque, firmware, réglages, manettes, partage, copie.

Né sur le socle (moteurs/socle/salle.py), sans ancien script: `docker/ps3-room.py`
n'est qu'une enveloppe qui appelle `principal("ps3")`.

Les clés de la configuration (`NEL3AB_PS3_CONFIG`, ~/.config/nel3ab/ps3.json):

- `image`: l'image Docker de la salle (lue par `serve`), celle de la Switch.
- `engine`: le dossier extrait de l'AppImage de RPCS3, monté en /emulator.
- `state`: la racine des emplacements, `<state>/<titre>/<emplacement>`, et du
  partage de chaque titre, `<state>/<titre>/partage-rpcs3`.
- `firmware`: le dossier `dev_flash` d'un firmware 4.93 déjà installé par
  RPCS3 (`rpcs3 --headless --installfw PS3UPDAT.PUP`). Monté en lecture seule
  dans chaque salle, là où RPCS3 le cherche; jamais copié.
- `refresh_hz`, `hold_front_buffer`: la cadence de Sway (`engine_environment`).
- `captures_s`: une capture d'écran toutes les N secondes, 0 pour aucune.
- `mangohud`: true pour mesurer les images par /usr/bin/mangohud (éteint).
- `cpuset`: les cœurs réservés au moteur (`cpu_pinning`, lu par `serve`).
- `licences` (facultatif): un dossier de l'hôte qui ne tient que des licences
  `<content ID>.rap` de 16 octets, celles du propriétaire. Sans cette clé,
  aucune licence n'est copiée et la salle démarre comme avant (ADR D76).

Chaque réglage de RPCS3 écrit ici vient de la configuration qui a marché au
labo le 2 décembre 2026 (essais/ps3-jeu), et le journal de RPCS3 montre qu'il
l'a lu: « Applying global config: .../config.yml » puis « Shader Mode: Async
Recompiler (multi-threaded) », « Loading input configuration:
.../input_configs/global/salle.yml » puis « Pad 0: device='nel3ab ps3-jeu P1',
handler=Evdev ». La source de RPCS3 0.0.44-20683 n'était pas au labo: aucune
clé n'est reprise d'ailleurs que de ces fichiers.

POURQUOI l'Async Recompiler, toujours. Le mode par défaut de RPCS3 a bloqué la
carte graphique (« ring gfx timeout » du noyau) dans les 6 essais sur 6 où il a
tourné le 2 décembre 2026; l'Async Recompiler (multi-threaded) dans aucun de 12
(84,5 minutes). Ce n'est pas une alternance: une tendance, qui borne le risque
à moins de 27 % par partie, pas à zéro. Le fichier est réécrit à chaque
lancement, pour qu'un réglage laissé dans l'emplacement ne puisse pas le défaire.

LES RÉGLAGES D'UN JEU (ADR D75, 4 décembre 2026). RPCS3 publie des réglages
par jeu que son interface applique d'elle-même; avec --no-gui il ne les lit
jamais (« Cannot find database config for: 'BLES01717' », partie de Black Ops
II du propriétaire). La salle écrit donc l'entrée du titre, prise dans une
copie filtrée de cette base (`BASE`), là où RPCS3 cherche les réglages d'un
jeu: custom_configs/config_<TITRE>.yml. RPCS3 l'applique après config.yml
(« Applying custom config: ... »), et la réapplique quand le jeu passe à un
autre programme (exitspawn, « Applying continuous config: ... »). La base a
perdu Renderer et Shader Mode (`CLES_IMPOSEES`), sinon elle déferait la règle
ci-dessus. Un titre sans entrée n'a pas de fichier: celui d'une partie
précédente est retiré, comme une base de l'interface laissée dans GuiConfigs.

LE PARTAGE D'UN TITRE (décision du propriétaire, 2 décembre 2026). Ce que chaque
personne referait se garde une fois par titre, à côté de ses emplacements:
l'installation que le jeu fait au premier lancement (dev_hdd0/game, 4,7 Go pour
Naruto, environ 20 s de copie après une question à l'écran), la compilation de
RPCS3 (home/.cache/rpcs3/cache) et le cache de Mesa. L'emplacement d'une
personne ne garde que ses sauvegardes, ses réglages et ce que RPCS3 écrit pour
lui seul (dev_flash2 et son registre, dev_hdd1, le reste de dev_hdd0, et les
dossiers que le jeu écrit pour elle dans dev_hdd0/game, voir LES DOSSIERS D'UNE
PERSONNE). Rien n'est compilé à l'avance: la première vraie partie fait ce
travail, comme le `Cache/` de Dolphin d'une salle (ADR D60). Ce n'est pas le
préchauffage refusé le 28 novembre.

Ce que coûte la compilation, mesuré au labo le 3 décembre 2026 avec Naruto, à
la fin de l'initialisation PPU. Un partage vide: 276 modules, les 97 du
firmware puis les 179 du jeu, fin à 140,4 s (b1, sous la charge d'un autre
agent). Une salle lectrice paie la même chose dans son cache privé: 276
modules, fin à 183,8 s pendant qu'une autre salle jouait (c5b). Une seconde
personne sur un partage déjà écrit: aucun module, fin à 11,6 s (b2, sous la
même charge que b1). Un démarrage chaud: 8,7 à 9,0 s, sans autre charge que la
salle. Le cache est celui du titre: les 97 modules du firmware se recompilent
donc dans le partage de chaque titre. Les « 179 modules en 95 s » des essais j1
et j6 du 2 décembre venaient d'un cache où le firmware était déjà compilé.

Une seule salle écrit le partage d'un titre: celle qui tient son verrou
(`ecrivain.lock`, flock), pris par le script de la salle et rendu par `principal`
après l'arrêt de ses conteneurs. Elle monte les trois dossiers en écriture, aux
chemins d'aujourd'hui. Une salle qui arrive pendant sa partie:

- lit l'installation si elle est achevée (`INSTALLE`): le dossier du titre est à
  elle, fait de liens vers `/partage-rpcs3/game`, monté en lecture seule. Pas
  tout dev_hdd0/game en lecture seule: RPCS3 réécrit le PARAM.SFO du titre à
  chaque démarrage (cellGameContentPermit), et sa source fait d'un échec une
  erreur fatale (`ensure(temp.commit())`, 26c0f450). Ses caches restent ceux de
  son emplacement: RPCS3 ouvre son cache SPU en écriture et s'en passe s'il ne
  peut pas (« Failed to initialize SPU cache »), ce qui recompilerait pendant
  le jeu à chaque partie;
- lit de même, sans marque, un titre mesuré pour ne rien écrire dans
  dev_hdd0/game (`SANS_INSTALLATION`: Black Ops II et SSX, depuis le 5 décembre
  2026), tant que le dossier du titre dans le partage est absent ou nommé par le
  reçu des contenus; un dossier du titre que le reçu ne nomme pas a été écrit par
  autre chose que l'outil, et la salle se joue en privé;
- se joue en privé, comme avant le partage, si l'installation n'est pas achevée,
  si le titre n'a pas de marque connue, ou si l'emplacement a sa propre
  installation. Elle relie alors les dossiers du reçu hors de celui du titre
  (voir LES CONTENUS D'UN TITRE).

Elle dit au journal du worker son mode et sa raison (`partage_rpcs3`).

Limite connue, celle du verrou de l'emplacement: un script tué rend son verrou
alors que son conteneur, sous dockerd, écrit encore. `room_held` arrête cet
orphelin au prochain départ de la MÊME salle, pas d'une autre.

LES CONTENUS D'UN TITRE (ADR D76, 4 décembre 2026). Une mise à jour ou un
contenu additionnel s'installe une fois, dans le dev_hdd0/game du partage, par
l'outil du propriétaire (moteurs/rpcs3/contenus.py), jamais par une salle. Il
écrit à la racine du partage le reçu `contenus.json`: chaque content ID, le
dossier de dev_hdd0/game où RPCS3 l'a installé, et sa DRM. À chaque départ:

- la salle lit le reçu avant toute écriture, et refuse la partie s'il est hors
  forme (un dossier en `..`, un content ID d'un autre jeu, le reçu d'un autre
  titre): il ne vient que de l'hôte, un reçu faux est une erreur à lire;
- elle copie dans son emplacement, dev_hdd0/home/00000001/exdata/, les licences
  du dossier `licences` qui appartiennent au titre du disque et aux titres des
  contenus du reçu, et aucune autre. Un contenu payant (DRM « locale ») ne
  s'ouvre qu'avec la sienne; RPCS3 la cherche sous `<content ID>.rap`, extension
  en minuscules, dans le exdata de chaque compte de dev_hdd0/home
  (unself.cpp:1491-1500, system_utils.cpp:423-447 de la 26c0f450). Un dossier
  qui tient autre chose est refusé avant toute commande;
- la salle qui écrit voit tout dev_hdd0/game du partage; celle qui lit relie
  aussi chaque dossier que le reçu nomme, entrée par entrée comme celui du
  titre: un contenu va dans le dossier que son paquet nomme, pas toujours dans
  celui du disque (les 49 de LittleBigPlanet vont dans BCES00141DLC0);
- la salle privée relie, de la même façon et avec le même montage en lecture
  seule, les dossiers du reçu hors de celui du titre (5 décembre 2026, demande
  du propriétaire: la deuxième salle d'un jeu jouait sans ses contenus). Le
  dossier du titre reste le sien: le jeu s'y installe et y écrit à chaque
  départ. Si l'un de ces dossiers ne se relie pas, aucun ne l'est;
- aucune salle ne relie un dossier par joueur que le jeu écrit à chaque partie
  (`DOSSIER_D_UN_JOUEUR`), même nommé par le reçu;
- une ligne du journal du worker dit les contenus du reçu, si la salle les
  voit tous, quels dossiers du reçu elle relie, combien de licences sont venues
  et quel contenu payant n'a pas la sienne (`contenus_rpcs3`). Sans reçu ni
  licence, aucune ligne.

LES DOSSIERS D'UNE PERSONNE (5 décembre 2026, règle du propriétaire: la
progression de chacun est à lui). LittleBigPlanet écrit le profil d'une personne
dans dev_hdd0/game, pas dans dev_hdd0/home: <titre>_USER1 (`DOSSIER_D_UN_JOUEUR`).
Au labo reglages-ps3, la salle qui écrivait l'a donc créé dans le partage, et le
deuxième démarrage de LittleBigPlanet 3, avec un emplacement neuf, a sauté
l'introduction. Ces dossiers vivent maintenant dans l'emplacement, à leur place
(`home/.config/rpcs3/dev_hdd0/game/<dossier>`), dans les trois modes:

- une salle qui lit ou joue en privé a le dev_hdd0/game de son emplacement: le
  jeu y crée et y écrit le sien, et aucune ne relie celui du partage;
- la salle qui écrit monte tout dev_hdd0/game du partage, puis chaque dossier de
  la personne PAR-DESSUS, de son emplacement à sa place
  (`-v <emplacement>/.../game/BCES00850_USER1:/run-data/.../game/BCES00850_USER1`).
  Le jeu le trouve (cellGameDataCheck lit son PARAM.SFO) et y écrit sans rien
  créer: RPCS3 réécrit son PARAM.SFO par un fichier temporaire du même dossier
  (cellGame.cpp:1054-1059 de la 26c0f450), et LittleBigPlanet n'y fait que créer,
  écrire et effacer ses fichiers (aucun sys_fs_rename sous dev_hdd0/game dans les
  46 journaux du labo). Le point de montage, vide, est créé par l'hôte dans le
  partage, comme ceux de PARTAGES. Le plan donne ce montage après celui du
  partage, et Docker trie aussi ses montages pour qu'un chemin ne cache pas un
  montage plus profond (sortMounts de moby). Aucune vraie salle ne l'a encore
  monté: c'est la preuve qui manque;
- une personne qui n'a pas encore son dossier le fait créer par le jeu dans le
  partage: RPCS3 l'écrit dans _GDATA_<n> puis le renomme (cellGame.cpp:1310 et
  1042), et un renommage ne traverse pas un montage (EXDEV), ni ne remplace un
  nom pris (renameat2 avec RENAME_NOREPLACE, File.cpp:1668): aucun montage ne peut
  l'attendre à sa place. Après l'arrêt du conteneur, `backup` le range dans
  l'emplacement par un seul renommage (`rendre`), avant de copier. Si la salle
  meurt avant, il reste au partage, et la salle suivante le met de côté;
- au départ, la salle qui écrit sort de dev_hdd0/game tout dossier de personne
  qu'elle y trouve et qui n'est pas un point de montage vide (une copie du labo,
  un dossier que la salle d'avant n'a pas rendu): il va à la racine du partage,
  qu'aucun conteneur ne voit, sous `mis-de-cote/<heure>/`, par un renommage qui
  ne le suit pas. Personne ne le reçoit. Un point de montage vide d'une partie
  d'avant est repris si l'emplacement a ce dossier, retiré sinon, parce que
  RPCS3 ne créerait pas le dossier d'une personne par-dessus;
- un `_GDATA_<n>` qu'une partie tuée a laissé est effacé par RPCS3 lui-même au
  démarrage suivant (Emulator::Init, System.cpp:800-813), dans le partage;
- un lien à la place d'un dossier de la personne refuse la partie (D36): Docker
  suivrait sur l'hôte un lien donné comme source d'un montage. Au-delà de
  PERSONNELS_MAX dossiers, la salle refuse aussi.

Une ligne du journal du worker dit ce que la salle qui écrit a monté, mis de côté
(et où) ou retiré (`personnels_rpcs3`), une autre ce que `backup` a rendu à
l'emplacement ou laissé au partage (`personnels_rendus_rpcs3`). Sans dossier de
personne, aucune ligne: Naruto et Black Ops II n'en écrivent pas.

NPEA00243, que LittleBigPlanet 2 laisse aussi dans dev_hdd0/game, n'est pas à une
personne: RPCS3 l'installe au premier démarrage depuis PS3_EXTRA/D000/DATA000.PKG
du disque (EP9000-NPEA00243_00-GLBPPACKAGE00001, journal x2 du labo), puis pose
BCES00850_v<version> dans son dossier des verrous (U+FF04 puis « locks ») pour ne
pas recommencer (System.cpp:2356-2460). Il reste au partage.
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import json
import os
import re
import shutil
import stat
import sys
import time
from collections.abc import Collection, Sequence
from pathlib import Path
from typing import NamedTuple

from moteurs.socle import disque
from moteurs.socle.emplacement import (
    REFUS,
    descendre,
    dossier_sans_lien,
    ouvrir_sans_lien,
    sans_lien,
)
from moteurs.socle.lancement import (
    DEPOT,
    EngineLaunch,
    captures_s,
    engine_environment,
    jeu_dans_le_conteneur,
    mangohud,
)
from moteurs.socle.salle import Contexte

#: Quatre lettres, cinq chiffres (BLES01951), en ASCII; le worker l'envoie en
#: minuscules. La PS4 a la même forme: seule la fiche du disque les sépare.
TITRE = re.compile(r"[A-Za-z]{4}[0-9]{5}")
#: Les lanceurs qui tournent DANS le conteneur, communs aux trois PlayStation.
TOOLS = DEPOT / "spikes" / "playstation"
#: Le dossier de RPCS3 dans l'emplacement: runtime.sh pose HOME=/run-data/home
#: et XDG_CONFIG_HOME=$HOME/.config, où RPCS3 range sa configuration.
RPCS3 = ("home", ".config", "rpcs3")
#: Les sauvegardes des joueurs. dev_hdd0/game (les 4,7 Go que Naruto installe au
#: premier lancement) se refait depuis le disque, sauf les dossiers d'une personne
#: (DOSSIER_D_UN_JOUEUR), que `backup` copie aussi.
SAUVEGARDES = (*RPCS3, "dev_hdd0", "home")
#: La première ligne de dev_flash/vsh/etc/version.txt du firmware 4.93, celui
#: que RPCS3 annonce « Firmware version: 4.93 » au labo.
FIRMWARE = "release:04.9300:"
#: Le point de montage du firmware dans l'emplacement. Lecture seule: RPCS3 n'y a
#: rien écrit au labo (aucune des 1 145 entrées de ps3-jeu/slot plus récente que
#: le 8 janvier 2026, date du firmware, après j1 à j7). dev_flash2 (son registre,
#: xRegistry.sys, écrit le 2 décembre) et dev_flash3 sont d'autres dossiers, qui
#: restent dans l'emplacement.
DEV_FLASH = (*RPCS3, "dev_flash")

#: Le dossier que les salles d'un titre partagent: `<state>/<titre>/partage-rpcs3`.
#: À côté des emplacements du titre, jamais dedans: le nom n'est pas un
#: emplacement (`emplacement.SLOT`), donc le worker ne le monte jamais comme
#: celui d'une personne, la « partie neuve » ne l'archive pas, et le salon, qui
#: ne lit que les `joueur-*`, ne le montre pas. Le nom du moteur, parce que
#: son contenu est la disposition de RPCS3; il sert aussi d'exclusion à la copie
#: chiffrée (tools/abri.sh: `**/partage-rpcs3`).
PARTAGE = "partage-rpcs3"
#: Le verrou d'écriture du partage, à sa racine, qu'aucun conteneur ne voit.
VERROU = "ecrivain.lock"
#: Chaque dossier du partage et l'endroit de l'emplacement qu'il remplace, les
#: chemins où RPCS3 a écrit au labo: dev_hdd0/game (« VFS: Mounted path
#: "/dev_hdd0" »), sa compilation (« SYS: Cache: /run-data/home/.cache/rpcs3/
#: cache/BLES01951/... », et les modules du firmware à la racine de cache/), le
#: cache de Mesa (XDG_CACHE_HOME=$HOME/.cache, runtime.sh). Tout dev_hdd0/game et
#: pas le seul dossier du titre: le jeu installe dans `_GDATA_<n>` puis le
#: renomme, ce qui doit rester dans un même montage.
PARTAGES = {
    "game": (*RPCS3, "dev_hdd0", "game"),
    "cache": ("home", ".cache", "rpcs3", "cache"),
    "mesa_shader_cache": ("home", ".cache", "mesa_shader_cache"),
}
#: Là où une salle lectrice voit dev_hdd0/game du partage, en lecture seule.
LECTURE = "/partage-rpcs3/game"
#: Ce qu'un jeu écrit en DERNIER quand son installation est finie, par titre du
#: disque, relatif à dev_hdd0/game/<titre>. Naruto (BLES01951), labo j2: le jeu
#: crée son dossier et son PARAM.SFO dès le début (cellGameContentPermit, 56,3 s),
#: écrit ses trois .cpk sous un nom provisoire puis les renomme, et crée
#: USRDIR/installlog.log, vide, en dernier (1:02,68); il le relit à chaque
#: démarrage (j3 à j7). PARAM.SFO seul ne prouve donc rien. Un titre absent d'ici
#: et de SANS_INSTALLATION se joue en privé pendant qu'une autre salle tient le
#: partage.
#:
#: Les trois LittleBigPlanet n'y sont pas (5 décembre 2026). Leur installation est
#: bien atomique: chacun écrit et ferme tous ses fichiers dans _GDATA_<n> (8, 14 et
#: 630) avant cellGameContentPermit, qui y écrit PARAM.SFO puis le renomme d'un coup
#: (cellGame.cpp:1008-1048 de la 26c0f450; journaux x1, x2 et x4 du labo
#: reglages-ps3). Mais le jeu ouvre USRDIR/output/dl (100 Mio) en création et
#: écriture à CHAQUE démarrage (31 démarrages sur 31 du même labo, lus le
#: 5 décembre 2026): dans une salle lectrice, USRDIR serait un lien vers le partage
#: en lecture seule. Et l'outil des contenus installe 31 paquets de LittleBigPlanet 2
#: et 15 de LittleBigPlanet 3 dans le dossier du titre lui-même, avec un PARAM.SFO
#: de catégorie GD: PARAM.SFO n'y prouve plus l'installation du jeu. Ils se jouent
#: en privé, avec les dossiers du reçu hors de celui du titre (`partager`).
INSTALLE = {"BLES01951": ("USRDIR", "installlog.log")}
#: Les titres mesurés pour n'écrire RIEN dans dev_hdd0/game: une salle qui arrive
#: pendant la partie d'une autre lit leur partage sans marque d'installation, et le
#: dossier du titre qui s'y trouve n'a pu venir que de l'outil des contenus, qui le
#: nomme dans son reçu (ADR D73 et D76 amendés, 5 décembre 2026).
#:
#: - Black Ops II (BLES01717): le dev_hdd0/game du partage de production ne tient
#:   que TEST12345 et le dossier des verrous de RPCS3, ce qu'il crée pour tout jeu,
#:   après la soirée du propriétaire du 4 décembre 2026 (01:15 à 02:31 UTC), comme
#:   les partages etat-A et etat-B du labo bo2 après leurs 17 démarrages du même
#:   jour. Aucun de leurs journaux de RPCS3, qui tracent sys_fs, n'a d'opération
#:   sous /dev_hdd0/game/BLES01717 ni de cellGameCreateGameData: le jeu cherche des
#:   données BLES01717 et BLES01717install (cellGameDataCheck), n'en trouve pas, et
#:   n'en crée pas.
#: - SSX (BLES01437): de même dans les partages etat-A, etat-B et etat-test du labo
#:   reglages-ps3 (4 et 5 décembre 2026) et dans ses sept journaux qui tracent
#:   sys_fs, lus le 5 décembre 2026.
#:
#: Une fois un contenu installé dans BLES01717, sa catégorie GD fait réécrire son
#: PARAM.SFO à RPCS3 à chaque départ (`can_create` de cellGameDataCheck,
#: cellGame.cpp:954 et 1054-1059): la salle lectrice le remplace dans son propre
#: dossier, comme celui de Naruto.
SANS_INSTALLATION = frozenset({"BLES01717", "BLES01437"})
#: Un dossier que le jeu écrit pour une personne, à chaque partie: LittleBigPlanet
#: crée <titre>_USER1 (BCES00141_USER1 pour la GOTY, BCES00850_USER1,
#: BCES01663_USER1) par cellGameCreateGameData, puis y écrit et y efface ses caches
#: (bigfart1, littlefart*, createfart_*) à chaque démarrage (journaux du labo
#: reglages-ps3, 4 et 5 décembre 2026). Il porte la progression de la personne: avec
#: un emplacement neuf, le deuxième démarrage de LittleBigPlanet 3 a sauté
#: l'introduction parce que celui du premier était dans le partage. Il vit dans
#: l'emplacement (voir LES DOSSIERS D'UNE PERSONNE). Aucune salle ne le relie, même
#: si un reçu le nommait.
DOSSIER_D_UN_JOUEUR = re.compile(r"[A-Z]{4}[0-9]{5}_USER[A-Z0-9_]*")
#: Les dossiers d'une personne qu'une salle monte, au plus. Les 35 journaux de RPCS3 des
#: trois LittleBigPlanet au labo reglages-ps3 n'en nomment qu'un par jeu (USER1, relus
#: le 5 décembre 2026); huit laissent de la marge et bornent les montages qu'un
#: conteneur ferait demander à l'hôte en créant des dossiers dans l'emplacement.
PERSONNELS_MAX = 8
#: Là où la salle qui écrit range un dossier de personne trouvé dans le partage, à sa
#: racine, qu'aucun conteneur ne voit: `mis-de-cote/<heure>/<dossier>`.
MIS_DE_COTE = "mis-de-cote"
#: Les emplacements dont la salle écrit en ce moment le partage de leur titre, et les
#: points de montage qu'elle y a créés pour leurs dossiers. `backup` le lit après la
#: partie; la salle le retire en se fermant (`contexte.tenus`), juste avant de rendre
#: le verrou. Une salle est un processus: le dictionnaire n'a qu'une entrée, sauf dans
#: les essais, qui ouvrent plusieurs salles.
ECRIVAINS: dict[Path, frozenset[str]] = {}
#: Les raisons que le journal du worker donne pour une salle qui lit sans marque, pour
#: un titre sans marque connue, et ce qu'ajoute une salle privée qui relie le reçu.
LU_SANS_MARQUE = (
    "une autre salle écrit le partage: ce jeu n'écrit rien dans dev_hdd0/game, "
    "il se lit sans marque d'installation"
)
SANS_MARQUE = "une autre salle écrit le partage et ce titre n'a pas de marque d'installation connue"
RELIES_EN_PRIVE = "; les dossiers du reçu hors de celui du titre sont lus en lecture seule"
#: Les entrées du dossier d'un titre qu'une salle lectrice relie, au plus. Un
#: dossier de jeu PS3 tient son PARAM.SFO, ses images et sons (ICON0.PNG,
#: ICON1.PAM, PIC0.PNG, PIC1.PNG, SND0.AT3) et quelques dossiers (USRDIR,
#: TROPDIR, LICDIR): une dizaine; celui de Naruto en tient 4 (labo). Au-delà, ce
#: n'est pas un dossier de jeu connu, et un conteneur ne fait pas écrire à l'hôte
#: un nombre de liens sans borne.
ENTREES_MAX = 64
#: Un dossier ouvert sans rien créer ni suivre aucun lien.
DOSSIER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
#: Ce qui veut dire « absent » pour une lecture sans lien: manquant, lien, pas un dossier.
ABSENT = (errno.ENOENT, errno.ELOOP, errno.ENOTDIR)

#: essais/ps3-jeu/plans/config-async.yml, tel quel.
CONFIG_YML = "Video:\n  Renderer: Vulkan\n  Shader Mode: Async Recompiler (multi-threaded)\n"
#: Les clés de CONFIG_YML, qu'aucun réglage par jeu ne peut défaire: RPCS3
#: applique custom_configs/config_<titre>.yml APRÈS config.yml (System.cpp:1813-1840
#: de la 26c0f450). Un essai les tient égales aux clés de CONFIG_YML.
CLES_IMPOSEES = ("Renderer", "Shader Mode")
#: La base de réglages par jeu de RPCS3, sans CLES_IMPOSEES (ADR D75). Refaite
#: depuis son original par moteurs/rpcs3/reglages_par_jeu.py, jamais à la main.
#: La lire et y chercher un titre: 1,42 ms (221 Kio, médiane de 50 sous
#: /usr/bin/python3, 1,39 à 1,74 ms, machine au repos, 4 décembre 2026).
BASE = Path(__file__).with_name("reglages-par-jeu.json")
#: Là où RPCS3 cherche les réglages d'un jeu: $XDG_CONFIG_HOME/rpcs3/custom_configs/
#: config_<titre>.yml (get_custom_config_path, system_utils.cpp:600-608).
PAR_JEU = (*RPCS3, "custom_configs")
#: La base que l'interface de RPCS3 télécharge, et que --no-gui lit si elle est
#: là (main_application.cpp:505-531). Appliquée après config.yml à un jeu sans
#: réglages à lui, elle déferait CLES_IMPOSEES: aucune salle ne la garde.
BASE_DE_L_INTERFACE = (*RPCS3, "GuiConfigs", "config_database.dat")
#: Le chemin des réglages du jeu dans le conteneur, pour le lanceur (rpcs3.sh):
#: posé seulement quand la salle en écrit.
VARIABLE_DU_JEU = "NEL3AB_RPCS3_REGLAGES_DU_JEU"

#: Un content ID de la PS3: région et éditeur (EP0002), titre (BLES01717), version
#: (00), puis le nom du contenu en 16 caractères (CODBLACKOPS2DLC2). La forme des 115
#: paquets PS3 du propriétaire, lus le 4 décembre 2026; RPCS3 en accepte de plus
#: larges (`is_valid_content_id`, system_utils.cpp:410-421), aucune salle n'en a besoin.
CONTENT_ID = re.compile(r"[A-Z]{2}[0-9]{4}-([A-Z]{4}[0-9]{5})_[0-9]{2}-[A-Z0-9]{16}")
#: Le dossier de dev_hdd0/game où RPCS3 installe un paquet: le titre de son content ID,
#: ou le dossier que le paquet nomme dans ses métadonnées (BCES00141DLC0 pour les 49
#: contenus de LittleBigPlanet, BCES00850DLC0 pour 9 de LittleBigPlanet 2;
#: `get_install_path`, unpkg.cpp:861-912). Il commence par le titre du contenu.
DOSSIER_DE_CONTENU = re.compile(r"[A-Z]{4}[0-9]{5}[A-Z0-9_]{0,23}")
#: Les disques dont les contenus portent le titre d'un autre disque. LittleBigPlanet
#: GOTY (BCES00611): les 49 contenus du propriétaire pour ce jeu portent BCES00141,
#: l'édition standard. Que le jeu les lise n'est pas prouvé: aucune partie ne l'a
#: montré. L'outil d'installation refuse le contenu d'un titre absent d'ici, la salle
#: un reçu qui en nommerait un.
CONTENUS_D_UN_AUTRE_TITRE: dict[str, tuple[str, ...]] = {"BCES00611": ("BCES00141",)}
#: Le reçu des contenus installés dans un partage, à sa racine, qu'aucun conteneur ne
#: voit: seul moteurs/rpcs3/contenus.py l'écrit.
RECU = "contenus.json"
RECU_FORMAT = 1
#: Un reçu d'une entrée pesait 770 octets au labo du 4 décembre 2026: 1 Mio en tient
#: plus de 1 200, et les 115 paquets du propriétaire n'en feraient pas 100 Kio.
RECU_MAX = 1 << 20
#: Le compte de RPCS3 dans une salle: « Logged in as user '00000001' » dans le
#: journal de chaque partie du labo, la valeur par défaut de l'interface
#: (`GetCurrentUser("00000001")`, gui_application.cpp:289-292) quand
#: persistent_settings.dat n'en nomme pas d'autre, ce qu'aucune salle n'écrit.
#: RPCS3 cherche une licence dans le exdata de CHAQUE compte valide de dev_hdd0/home
#: (system_utils.cpp:423-447): un autre compte actif la trouverait aussi.
COMPTE = "00000001"
EXDATA = (*RPCS3, "dev_hdd0", "home", COMPTE, "exdata")
#: Une licence du dossier `licences`: `<content ID>.rap`, en minuscules comme RPCS3
#: la cherche, et 16 octets (la clé que RPCS3 lit, `rap_key`, unself.cpp:1488).
LICENCE = re.compile(rf"({CONTENT_ID.pattern})\.rap")
LICENCE_OCTETS = 16
#: La DRM « locale » d'un paquet (métadonnée 1 de son en-tête): son contenu ne
#: s'ouvre qu'avec sa licence. 3 est un contenu libre, la mise à jour 1.19 de Black
#: Ops II par exemple.
DRM_LOCALE = 2

#: essais/ps3/seed/CurrentSettings.ini, tel quel: aucune boîte de bienvenue,
#: d'installation ou de confirmation, et pas de recherche de mise à jour.
CURRENT_SETTINGS = (
    "[main_window]\n"
    "infoBoxEnabledWelcome=false\n"
    "infoBoxEnabledInstallPUP=false\n"
    "infoBoxEnabledInstallPKG=false\n"
    "confirmationBoxExitGame=false\n"
    "confirmationBoxBootGame=false\n"
    "confirmationObsoleteCfg=false\n"
    "confirmationSameButtons=false\n"
    "confirmationRestart=false\n"
    "\n"
    "[Meta]\n"
    "checkUpdateStart=false\n"
    "useRichPresence=false\n"
)

#: Les touches d'un joueur Evdev, celles de essais/ps3-jeu/outils/salle_yml.py
#: (« evdev_joystick_handler::init_config » de la 26c0f450, écrites en entier
#: pour que rien ne reste vide). Croix sur A, Rond sur B, Carré sur X,
#: Triangle sur Y: la disposition xbox de la fiche.
TOUCHES: tuple[tuple[str, str | int], ...] = (
    ("Left Stick Left", "LX-"),
    ("Left Stick Down", "LY+"),
    ("Left Stick Right", "LX+"),
    ("Left Stick Up", "LY-"),
    ("Right Stick Left", "RX-"),
    ("Right Stick Down", "RY+"),
    ("Right Stick Right", "RX+"),
    ("Right Stick Up", "RY-"),
    ("Start", "Start"),
    ("Select", "Select"),
    ("PS Button", "Mode"),
    ("Square", "X"),
    ("Cross", "A"),
    ("Circle", "B"),
    ("Triangle", "Y"),
    ("Left", "Hat0 X-"),
    ("Down", "Hat0 Y+"),
    ("Right", "Hat0 X+"),
    ("Up", "Hat0 Y-"),
    ("R1", "TR"),
    ("R2", "RZ+"),
    ("R3", "Thumb R"),
    ("L1", "TL"),
    ("L2", "LZ+"),
    ("L3", "Thumb L"),
    ("Left Stick Deadzone", 30),
    ("Right Stick Deadzone", 30),
    ("Left Stick Anti-Deadzone", 33),
    ("Right Stick Anti-Deadzone", 33),
    ("Left Trigger Threshold", 0),
    ("Right Trigger Threshold", 0),
)


def salle_yml(jeton: str, joueurs: int) -> str:
    """Les joueurs de RPCS3, chacun lié au nom exact d'une manette de la salle.

    pads.py nomme ses manettes « <label> P<n> » et `serve` lui donne le label
    « nel3ab <jeton> », le jeton étant le nom du dossier runtime de la salle.
    Ces noms se connaissent donc avant le conteneur, contrairement aux numéros
    d'événement. Au labo, chaque manette n'a atteint que le port nommé pour elle
    (rotation des quatre, essais b6).
    """
    lignes = []
    for joueur in range(1, joueurs + 1):
        lignes += [
            f"Player {joueur} Input:",
            "  Handler: Evdev",
            f"  Device: {json.dumps(f'nel3ab {jeton} P{joueur}')}",
            "  Config:",
        ]
        for cle, valeur in TOUCHES:
            lignes.append(f"    {cle}: {json.dumps(valeur) if isinstance(valeur, str) else valeur}")
        lignes.append('  Buddy Device: ""')
    return "\n".join(lignes) + "\n"


def verifier_disque(rom: Path, titre: str, extensions: tuple[str, ...]) -> None:
    """Un disque PS3 déchiffré de ce titre, ou un refus avant tout conteneur.

    RPCS3 ne refuse pas lui-même un mauvais disque dans une salle: au labo, un
    démarrage raté a ouvert une fenêtre « Fatal Error » d'un autre processus,
    jamais fermée, et la salle a été tuée au bout de 30 s (essai d1).
    """
    if rom.suffix.lower().lstrip(".") not in extensions or not rom.is_file():
        raise ValueError("PlayStation 3 requires an existing registered ISO")
    if rom.stat().st_size == 0:
        raise ValueError("PlayStation 3 requires an existing registered ISO, not an empty file")
    try:
        sfo = disque.fichier_iso(rom, "PS3_GAME/PARAM.SFO")
        if sfo is None:
            raise ValueError(f"PlayStation 3 disc {rom.name} has no PS3_GAME/PARAM.SFO")
        lu = disque.psf(sfo).get("TITLE_ID")
        if not isinstance(lu, str) or lu.upper() != titre.upper():
            raise ValueError(f"PlayStation 3 disc {rom.name} is {lu!r}, not {titre.upper()}")
        # Un disque chiffré (copie brute) garde son système de fichiers en clair,
        # mais pas ses programmes: l'EBOOT.BIN d'un disque déchiffré est un SELF
        # qui commence par « SCE\0 » (celui de Naruto au labo). RPCS3 0.0.44 lit
        # un disque chiffré seulement avec sa clé à côté, que la salle n'a pas.
        if disque.entete_iso(rom, "PS3_GAME/USRDIR/EBOOT.BIN", 4) != b"SCE\x00":
            raise ValueError(
                f"PlayStation 3 disc {rom.name} is encrypted or damaged: "
                "PS3_GAME/USRDIR/EBOOT.BIN is not a SELF"
            )
    except disque.DisqueInvalideError as erreur:
        raise ValueError(f"PlayStation 3 disc {rom.name} is not ISO 9660: {erreur}") from None


def version_du_firmware(version: Path) -> str:
    return version.read_bytes()[:64].split(b"\n")[0].decode("ascii", "replace").strip()


def firmware(config: dict) -> Path:
    """Le dev_flash que la configuration nomme, au firmware attendu, ou un refus."""
    nomme = config.get("firmware")
    if not isinstance(nomme, str) or not nomme:
        raise ValueError("PlayStation 3 requires firmware: an installed dev_flash folder")
    dossier = Path(nomme)
    version = dossier / "vsh" / "etc" / "version.txt"
    if not dossier.is_dir() or not version.is_file():
        raise ValueError(
            f"PlayStation 3 firmware {dossier} is not an installed dev_flash "
            "(no vsh/etc/version.txt)"
        )
    lue = version_du_firmware(version)
    if lue != FIRMWARE:
        raise ValueError(f"PlayStation 3 firmware {dossier} is {lue!r}, not {FIRMWARE!r}")
    return dossier


def dans_le_conteneur(chemin: tuple[str, ...]) -> str:
    """Un chemin de l'emplacement tel que le conteneur le voit (`serve`: slot:/run-data)."""
    return "/".join(("/run-data", *chemin))


def creer_sans_lien(racine: Path, *parties: str) -> Path:
    """`dossier_sans_lien`, avec un lien sur le chemin refusé sous son nom.

    `descendre` ouvre chaque niveau avec O_DIRECTORY et O_NOFOLLOW: le noyau
    répond alors ENOTDIR à un lien, pas ELOOP, et le refus ne disait pas qu'il
    s'agissait d'un lien. `sans_lien` le nomme d'abord; `descendre` refuse
    toujours un lien posé entre les deux.
    """
    sans_lien(racine, *parties)
    return dossier_sans_lien(racine, *parties)


def ouvrir_dossier(racine: Path, *parties: str) -> int | None:
    """Le descripteur de `racine/parties`, sans rien créer ni suivre aucun lien.

    None si un niveau manque, est un lien ou n'est pas un dossier: une salle qui
    écrit le partage peut y poser un lien vers l'hôte, que l'hôte ne suit pas
    (ADR D36). Toute autre erreur remonte.
    """
    try:
        fd = os.open(racine, DOSSIER)
    except OSError as erreur:
        if erreur.errno in ABSENT:
            return None
        raise
    for partie in parties:
        try:
            suivant = os.open(partie, DOSSIER, dir_fd=fd)
        except OSError as erreur:
            os.close(fd)
            if erreur.errno in ABSENT:
                return None
            raise
        os.close(fd)
        fd = suivant
    return fd


def fichier_ordinaire(racine: Path, *chemin: str) -> bool:
    *parties, nom = chemin
    fd = ouvrir_dossier(racine, *parties)
    if fd is None:
        return False
    try:
        return stat.S_ISREG(os.stat(nom, dir_fd=fd, follow_symlinks=False).st_mode)
    except FileNotFoundError:
        return False
    finally:
        os.close(fd)


def installe(partage: Path, titre: str) -> bool:
    """L'installation du titre est achevée dans le partage: son PARAM.SFO, et ce
    que le jeu écrit en dernier (`INSTALLE`), tous deux des fichiers ordinaires."""
    marque = INSTALLE.get(titre)
    return marque is not None and all(
        fichier_ordinaire(partage, "game", titre, *chemin) for chemin in (("PARAM.SFO",), marque)
    )


def tenir(partage: Path, tenus: contextlib.ExitStack) -> bool:
    """Le verrou d'écriture du partage, tenu jusqu'à la fin de la salle, ou False.

    Le fichier s'ouvre sans suivre de lien (`ouvrir_sans_lien`, O_CLOEXEC: un
    processus lancé ensuite ne le garde pas après son exec). Tenu, il passe à
    `tenus`, que `principal` ferme après l'arrêt des conteneurs; le noyau le rend
    aussi quand le script meurt.
    """
    with contextlib.ExitStack() as essai:
        verrou = essai.enter_context(ouvrir_sans_lien(partage, VERROU))
        try:
            fcntl.flock(verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        tenus.enter_context(essai.pop_all())
    return True


class Examen(NamedTuple):
    """Ce qu'une salle relierait du partage, ou pourquoi elle n'en relie rien."""

    #: Les entrées de chaque dossier à relier, lues dans le partage.
    entrees: dict[str, list[str]]
    #: La raison de n'en relier aucun, et le dossier qu'elle concerne.
    refus: str | None = None
    en_cause: str | None = None


def examiner(
    slot: Path, partage: Path, titre: str, dossiers: Sequence[str], installation: bool = False
) -> Examen:
    """Les entrées de chaque dossier à relier, ou la raison de n'en relier aucun, sans rien écrire.

    `installation`: le dossier du titre est relié comme l'installation achevée du
    jeu (`INSTALLE`), pas comme un dossier du reçu. Une installation propre à
    l'emplacement (un vrai dossier dans l'un de ces dossiers) n'est ni remplacée ni
    effacée: elle refuse la lecture.
    """
    entrees: dict[str, list[str]] = {}
    for dossier in dossiers:
        source = ouvrir_dossier(partage, "game", dossier)
        if source is None:
            if installation and dossier == titre:
                raison = "l'installation a quitté le partage pendant la préparation"
            else:
                raison = f"le contenu {dossier} que le reçu nomme n'est pas un dossier du partage"
            return Examen({}, raison, dossier)
        try:
            noms = os.listdir(source)
        finally:
            os.close(source)
        if len(noms) > ENTREES_MAX:
            return Examen(
                {},
                f"le dossier {dossier} dans le partage tient {len(noms)} entrées, "
                f"plus que les {ENTREES_MAX} d'un dossier de jeu",
                dossier,
            )
        entrees[dossier] = noms
    for dossier in dossiers:
        chemin = (*PARTAGES["game"], dossier)
        sans_lien(slot, *chemin)
        if (propre := ouvrir_dossier(slot, *chemin)) is not None:
            try:
                if any(
                    stat.S_ISDIR(os.stat(nom, dir_fd=propre, follow_symlinks=False).st_mode)
                    for nom in os.listdir(propre)
                ):
                    return Examen(
                        {},
                        "l'emplacement a sa propre installation de "
                        + ("ce titre" if dossier == titre else dossier),
                        dossier,
                    )
            finally:
                os.close(propre)
    return Examen(entrees)


def relier(slot: Path, entrees: dict[str, list[str]]) -> None:
    """Chaque dossier examiné, un lien par entrée, après avoir défait les lectures d'hier.

    Chaque lien vise `/partage-rpcs3/game/<dossier>/<entrée>`, un chemin du
    conteneur: l'hôte ne le suit jamais, et le conteneur le résout dans son propre
    montage en lecture seule. RPCS3 remplace le lien de PARAM.SFO par son propre
    fichier en le réécrivant (renommage par-dessus), dans l'emplacement.
    """
    # Une lecture d'hier peut avoir relié un dossier qui ne se relie plus.
    defaire_les_lectures(slot)
    for dossier, noms in entrees.items():
        fd = descendre(slot, (*PARTAGES["game"], dossier))
        try:
            for nom in noms:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(nom, dir_fd=fd)
                os.symlink(f"{LECTURE}/{dossier}/{nom}", nom, dir_fd=fd)
        finally:
            os.close(fd)


def present(partage: Path, titre: str) -> bool | None:
    """Le partage tient une entrée `game/<titre>`, quelle qu'elle soit, lien compris.

    None si `game` n'est pas un vrai dossier: absent (l'autre salle vient de prendre
    le verrou et ne l'a pas encore créé), ou un lien. Docker créerait le premier sous
    root, et suivrait le second sur l'hôte.
    """
    fd = ouvrir_dossier(partage, "game")
    if fd is None:
        return None
    try:
        os.stat(titre, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    finally:
        os.close(fd)
    return True


def raison_du_prive(partage: Path, titre: str, dossiers: Collection[str]) -> str | None:
    """None si le titre se lit pendant la partie d'une autre salle, sinon pourquoi non.

    `dossiers`: ceux du reçu. Un titre de SANS_INSTALLATION n'écrit rien dans son
    dossier: celui du partage ne peut venir que de l'outil, qui le nomme dans son
    reçu. S'il n'y est pas nommé, autre chose l'a écrit, et rien ne dit qu'il est
    complet.
    """
    if titre in INSTALLE:
        if installe(partage, titre):
            return None
        return "une autre salle écrit le partage et l'installation n'y est pas achevée"
    if titre not in SANS_INSTALLATION:
        return SANS_MARQUE
    if (dossier := present(partage, titre)) is None:
        return "une autre salle écrit le partage, et son dossier game n'est pas un dossier"
    if titre in dossiers or not dossier:
        return None
    return (
        f"une autre salle écrit le partage, et son dossier {titre} n'est pas dans le reçu: "
        "ce jeu n'y écrit rien (mesuré le 4 décembre 2026), autre chose l'a écrit"
    )


def defaire_les_lectures(slot: Path) -> None:
    """Retire chaque dossier de dev_hdd0/game qu'une lecture d'hier a composé, et eux seuls.

    Sans le montage de `/partage-rpcs3`, ses liens ne mènent nulle part et le jeu
    ne pourrait pas s'installer dans l'emplacement. Un dossier qui contient un
    vrai sous-dossier, ou aucun lien vers le partage, est une installation propre
    à l'emplacement, ou ce que RPCS3 y crée (son dossier des verrous, TEST12345):
    il reste tel quel.
    """
    parent = ouvrir_dossier(slot, *PARTAGES["game"])
    if parent is None:
        return
    try:
        for nom in os.listdir(parent):
            defaire_dans(parent, nom)
    finally:
        os.close(parent)


def defaire_dans(parent: int, nom_du_dossier: str) -> None:
    try:
        dossier = os.open(nom_du_dossier, DOSSIER, dir_fd=parent)
    except OSError as erreur:
        if erreur.errno in ABSENT:
            return
        raise
    try:
        entrees = {
            nom: os.stat(nom, dir_fd=dossier, follow_symlinks=False).st_mode
            for nom in os.listdir(dossier)
        }
        lus = [
            os.readlink(nom, dir_fd=dossier) for nom, mode in entrees.items() if stat.S_ISLNK(mode)
        ]
        if any(stat.S_ISDIR(mode) for mode in entrees.values()) or not any(
            lu.startswith(f"{LECTURE}/") for lu in lus
        ):
            return
        for nom in entrees:
            os.unlink(nom, dir_fd=dossier)
    finally:
        os.close(dossier)
    os.rmdir(nom_du_dossier, dir_fd=parent)


class Personnels(NamedTuple):
    """Ce que la salle qui écrit le partage fait des dossiers d'une personne."""

    #: Les dossiers de l'emplacement, montés chacun à sa place dans dev_hdd0/game.
    montes: tuple[str, ...]
    #: Les dossiers de personne trouvés dans le partage, sortis de dev_hdd0/game, et
    #: où ils sont, relatif au dossier du titre.
    mis_de_cote: tuple[str, ...] = ()
    vers: str | None = None
    #: Les points de montage vides qu'une partie d'avant a laissés, retirés.
    points_retires: tuple[str, ...] = ()


def noms_de_personne(dossier: int) -> list[str]:
    return sorted(nom for nom in os.listdir(dossier) if DOSSIER_D_UN_JOUEUR.fullmatch(nom))


def a_la_personne(slot: Path, stricte: bool) -> list[str]:
    """Les dossiers d'une personne de l'emplacement: de vrais dossiers, jamais un lien.

    `stricte`, pour un montage: Docker suivrait sur l'hôte un lien donné comme source,
    il refuse la partie sous le message de D36, comme ce qui n'est pas un dossier ou un
    nombre au-delà de PERSONNELS_MAX. Sinon, pour une copie, un lien est laissé de côté.
    """
    sans_lien(slot, *PARTAGES["game"])
    jeu = ouvrir_dossier(slot, *PARTAGES["game"])
    if jeu is None:
        return []
    try:
        siens = []
        for nom in noms_de_personne(jeu):
            mode = os.stat(nom, dir_fd=jeu, follow_symlinks=False).st_mode
            if stat.S_ISDIR(mode):
                siens.append(nom)
            elif stricte:
                lieu = slot.joinpath(*PARTAGES["game"], nom)
                if stat.S_ISLNK(mode):
                    raise OSError(errno.ELOOP, REFUS, str(lieu))
                raise ValueError(f"PlayStation 3 save folder {lieu} is not a folder")
    finally:
        os.close(jeu)
    if stricte and len(siens) > PERSONNELS_MAX:
        raise ValueError(
            f"PlayStation 3 slot {slot} holds {len(siens)} personal game folders, "
            f"more than the {PERSONNELS_MAX} a room mounts"
        )
    return siens


def vide(dossier: int, nom: str) -> bool:
    """`nom` est un vrai dossier vide de `dossier`, ouvert sans suivre de lien."""
    try:
        fd = os.open(nom, DOSSIER, dir_fd=dossier)
    except OSError as erreur:
        if erreur.errno in ABSENT:
            return False
        raise
    try:
        return not os.listdir(fd)
    finally:
        os.close(fd)


def horodatage() -> str:
    """Un nom de dossier unique et daté, comme celui d'une copie de `backup`."""
    return f"{time.strftime('%Y%m%dT%H%M%S', time.gmtime())}-{time.time_ns()}"


def monter_les_personnels(slot: Path, racine: Path) -> tuple[Personnels, list[str]]:
    """Les dossiers de la personne montés par-dessus le partage, qui n'en garde aucun autre.

    Dans le partage, un dossier de personne vide est un point de montage qu'une partie
    d'avant a laissé: repris si l'emplacement a le sien, retiré sinon (RPCS3 ne crée
    pas un dossier par-dessus un nom pris). Tout autre (rempli, lien, fichier) est le
    profil de quelqu'un d'autre: sorti de dev_hdd0/game vers MIS_DE_COTE par un seul
    renommage, sans le suivre, et donné à personne. Le contrôle de l'emplacement vient
    d'abord: un refus laisse le partage tel quel.
    """
    siens = a_la_personne(slot, stricte=True)
    jeu = ouvrir_dossier(racine, "game")
    if jeu is None:
        raise OSError(errno.ENOENT, "le dossier game du partage a disparu", str(racine / "game"))
    mis, retires, vers, cote = [], [], None, None
    try:
        for nom in noms_de_personne(jeu):
            if vide(jeu, nom):
                if nom not in siens:
                    os.rmdir(nom, dir_fd=jeu)
                    retires.append(nom)
                continue
            if cote is None:
                heure = horodatage()
                cote = descendre(racine, (MIS_DE_COTE, heure))
                vers = f"{PARTAGE}/{MIS_DE_COTE}/{heure}"
            os.rename(nom, nom, src_dir_fd=jeu, dst_dir_fd=cote)
            mis.append(nom)
        for nom in siens:
            # Le point de montage, créé par l'hôte comme ceux de PARTAGES.
            with contextlib.suppress(FileExistsError):
                os.mkdir(nom, dir_fd=jeu)
    finally:
        os.close(jeu)
        if cote is not None:
            os.close(cote)
    montages = []
    for nom in siens:
        chemin = (*PARTAGES["game"], nom)
        montages += ["-v", f"{slot.joinpath(*chemin)}:{dans_le_conteneur(chemin)}"]
    return Personnels(tuple(siens), tuple(mis), vers, tuple(retires)), montages


def rendre(slot: Path, points: Collection[str]) -> None:
    """Après la partie de la salle qui écrit, chaque dossier de personne que le jeu a
    créé dans le partage rejoint l'emplacement, par un seul renommage.

    `points`: les points de montage de la salle, vides après l'arrêt; ils restent, la
    salle suivante les reprend ou les retire. Un dossier que l'emplacement a déjà, ou
    qui n'en est pas un, reste aussi: la salle suivante le met de côté. Appelée par
    `backup`, que le socle n'appelle qu'avant le conteneur ou après son `docker stop`.
    """
    racine = slot.parent / PARTAGE
    jeu = ouvrir_dossier(racine, "game")
    if jeu is None:
        return
    rendus, laisses = [], []
    try:
        noms = [nom for nom in noms_de_personne(jeu) if nom not in points]
        if not noms:
            return
        cible = descendre(slot, PARTAGES["game"])
        try:
            for nom in noms:
                mode = os.stat(nom, dir_fd=jeu, follow_symlinks=False).st_mode
                try:
                    os.stat(nom, dir_fd=cible, follow_symlinks=False)
                except FileNotFoundError:
                    if stat.S_ISDIR(mode):
                        os.rename(nom, nom, src_dir_fd=jeu, dst_dir_fd=cible)
                        rendus.append(nom)
                        continue
                laisses.append(nom)
        finally:
            os.close(cible)
    finally:
        os.close(jeu)
    sys.stderr.write(
        json.dumps({"personnels_rendus_rpcs3": rendus, "laisses_au_partage": laisses}) + "\n"
    )
    sys.stderr.flush()


def dire_les_personnels(personnels: Personnels | None) -> None:
    """Une ligne pour le journal du worker, si la salle monte, sort ou retire un dossier."""
    if personnels is None or not any(
        (personnels.montes, personnels.mis_de_cote, personnels.points_retires)
    ):
        return
    ligne = {
        "personnels_rpcs3": list(personnels.montes),
        "mis_de_cote": list(personnels.mis_de_cote),
        "vers": personnels.vers,
        "points_retires": list(personnels.points_retires),
    }
    sys.stderr.write(json.dumps(ligne, ensure_ascii=False) + "\n")
    sys.stderr.flush()


class Partage(NamedTuple):
    """Ce que la salle fait du partage de son titre, et pourquoi."""

    mode: str
    raison: str
    montages: list[str]
    #: Les dossiers du reçu que la salle relie, un lien par entrée. La salle qui
    #: écrit n'en relie aucun: elle monte tout dev_hdd0/game du partage.
    relies: tuple[str, ...] = ()
    #: Ce que la salle qui écrit fait des dossiers d'une personne; None pour les autres,
    #: dont le dev_hdd0/game est celui de l'emplacement.
    personnels: Personnels | None = None


def partager(contexte: Contexte, dossiers: Sequence[str] = ()) -> Partage:
    """Écrire le partage, le lire, ou jouer en privé: le verrou et le titre décident.

    `dossiers`: ceux des contenus du reçu. Une salle qui lit relie le dossier du
    titre et ceux du reçu; une salle privée relie ceux du reçu hors du dossier du
    titre, que le jeu installe lui-même dans l'emplacement. Aucune ne relie un
    dossier par joueur (`DOSSIER_D_UN_JOUEUR`).
    """
    slot, titre = contexte.emplacement, contexte.titre.upper()
    racine = creer_sans_lien(slot.parent, PARTAGE)
    if tenir(racine, contexte.tenus):
        montages = []
        for nom, chemin in PARTAGES.items():
            creer_sans_lien(racine, nom)
            # Le point de montage, créé par l'hôte: Docker le créerait sinon
            # sous root dans l'emplacement, et RPCS3 ne pourrait plus écrire son
            # journal dans home/.cache/rpcs3.
            creer_sans_lien(slot, *chemin)
            montages += ["-v", f"{racine / nom}:{dans_le_conteneur(chemin)}"]
        # Après ceux du partage: chaque dossier de la personne se monte DANS le
        # dev_hdd0/game qu'il monte (voir LES DOSSIERS D'UNE PERSONNE).
        personnels, siens = monter_les_personnels(slot, racine)
        ECRIVAINS[slot] = frozenset(personnels.montes)
        contexte.tenus.callback(ECRIVAINS.pop, slot, None)
        return Partage(
            "ecriture",
            "cette salle est la seule à écrire le partage du titre",
            montages + siens,
            personnels=personnels,
        )
    lecture_seule = ["-v", f"{racine / 'game'}:{LECTURE}:ro"]
    lisibles = [d for d in dict.fromkeys(dossiers) if not DOSSIER_D_UN_JOUEUR.fullmatch(d)]
    raison = raison_du_prive(racine, titre, lisibles)
    if raison is None:
        lus = list(dict.fromkeys([titre, *lisibles])) if titre in INSTALLE else lisibles
        examen = examiner(slot, racine, titre, lus, installation=titre in INSTALLE)
        if examen.refus is None:
            relier(slot, examen.entrees)
            texte = (
                "une autre salle écrit le partage: son installation achevée est lue"
                if titre in INSTALLE
                else LU_SANS_MARQUE
            )
            return Partage("lecture", texte, lecture_seule, tuple(lisibles))
        if examen.en_cause != titre:
            # Un dossier du reçu que le partage ne tient pas comme il le dit: rien
            # n'est relié, pas même les autres.
            defaire_les_lectures(slot)
            return Partage("prive", examen.refus, [])
        raison = examen.refus
    # En privé, le dossier du titre est celui de l'emplacement: le jeu s'y installe.
    autres = [d for d in lisibles if d != titre]
    if not autres:
        defaire_les_lectures(slot)
        return Partage("prive", raison, [])
    examen = examiner(slot, racine, titre, autres)
    if examen.refus is not None:
        defaire_les_lectures(slot)
        return Partage("prive", f"{raison}; aucun dossier du reçu n'est relié: {examen.refus}", [])
    relier(slot, examen.entrees)
    return Partage("prive", raison + RELIES_EN_PRIVE, lecture_seule, tuple(autres))


def ecrire(slot: Path, chemin: tuple[str, ...], texte: str) -> None:
    """`ouvrir_sans_lien`, un lien sur le chemin refusé sous son nom (`creer_sans_lien`)."""
    sans_lien(slot, *chemin)
    with ouvrir_sans_lien(slot, *chemin) as fichier:
        fichier.write(texte)


def retirer(slot: Path, chemin: tuple[str, ...]) -> None:
    """Retire `slot/chemin` s'il existe, sans suivre aucun lien.

    Un lien sur le chemin est refusé et laissé où il est, comme pour une
    écriture (`sans_lien`, D36). `ouvrir_dossier` ne suit pas non plus un lien
    posé entre les deux, et `unlink` depuis le dossier retire une entrée sans
    jamais la suivre.
    """
    *parties, nom = chemin
    lieu = sans_lien(slot, *chemin)
    fd = ouvrir_dossier(slot, *parties)
    if fd is None:
        return
    try:
        try:
            mode = os.stat(nom, dir_fd=fd, follow_symlinks=False).st_mode
        except FileNotFoundError:
            return
        if stat.S_ISLNK(mode):
            raise OSError(errno.ELOOP, REFUS, str(lieu))
        os.unlink(nom, dir_fd=fd)
    finally:
        os.close(fd)


def lire_base() -> dict[str, str]:
    """Les entrées de la base filtrée, par titre en majuscules."""
    return json.loads(BASE.read_text(encoding="utf-8"))["jeux"]


def reglages_du_jeu(titre: str, jeux: dict[str, str]) -> str | None:
    """Le texte de custom_configs/config_<TITRE>.yml, ou None si le titre n'a pas d'entrée.

    Un contrôle, fait avant toute écriture: une entrée qui nomme une clé
    imposée (une base retouchée à la main) refuse la partie.
    """
    texte = jeux.get(titre.upper())
    if texte is None:
        return None
    if imposees := [cle for cle in CLES_IMPOSEES if cle in texte]:
        raise ValueError(
            f"RPCS3 settings for {titre.upper()} name {', '.join(imposees)}, which config.yml "
            f"imposes: rebuild {BASE.name} with moteurs/rpcs3/reglages_par_jeu.py"
        )
    return texte if texte.endswith("\n") else texte + "\n"


class Contenu(NamedTuple):
    """Un contenu que le reçu du partage nomme: ce que la salle en lit."""

    content_id: str
    #: Le titre que porte le content ID (BLES01717, BCES00141).
    titre: str
    #: Son dossier dans dev_hdd0/game du partage.
    dossier: str
    drm: int


def titres_permis(titre: str) -> tuple[str, ...]:
    """Le titre du disque, puis ceux dont il porte les contenus (`CONTENUS_D_UN_AUTRE_TITRE`)."""
    return (titre, *CONTENUS_D_UN_AUTRE_TITRE.get(titre, ()))


def lire_sans_lien(dossier: int, nom: str, plafond: int, lieu: Path) -> bytes:
    """Les octets d'un fichier ordinaire de `dossier`, sans suivre de lien, `plafond` au plus.

    O_NONBLOCK: un tube nommé posé à sa place est refusé au lieu de faire
    attendre l'hôte. Un lien est refusé sous le message de D36.
    """
    try:
        fd = os.open(
            nom, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=dossier
        )
    except OSError as erreur:
        if erreur.errno == errno.ELOOP:
            raise OSError(errno.ELOOP, REFUS, str(lieu)) from erreur
        raise
    with os.fdopen(fd, "rb") as fichier:
        if not stat.S_ISREG(os.fstat(fichier.fileno()).st_mode):
            raise OSError(errno.EINVAL, "pas un fichier ordinaire", str(lieu))
        octets = fichier.read(plafond + 1)
    if len(octets) > plafond:
        raise ValueError(f"{lieu} is larger than {plafond} bytes")
    return octets


def lire_recu(partage: Path, titre: str) -> list[Contenu]:
    """Les contenus que le reçu du partage nomme, [] sans reçu, ou un refus.

    Le partage n'est pas créé ici: une lecture, faite avant toute écriture. Un
    partage qui serait un lien se lit comme absent; `partager` le refuse ensuite.
    """
    racine = ouvrir_dossier(partage)
    if racine is None:
        return []
    lieu = partage / RECU
    try:
        octets = lire_sans_lien(racine, RECU, RECU_MAX, lieu)
    except FileNotFoundError:
        return []
    finally:
        os.close(racine)

    def refus(raison: str) -> ValueError:
        return ValueError(f"PlayStation 3 contents receipt {lieu}: {raison}")

    try:
        brut = json.loads(octets)
    except ValueError:
        raise refus("not JSON") from None
    if not isinstance(brut, dict) or brut.get("format") != RECU_FORMAT:
        raise refus(f"not a receipt of format {RECU_FORMAT}")
    if brut.get("titre") != titre:
        raise refus(f"written for {brut.get('titre')!r}, not {titre}")
    if not isinstance(brut.get("contenus"), list):
        raise refus("no list of contents")
    permis = titres_permis(titre)
    contenus = []
    for entree in brut["contenus"]:
        entree = entree if isinstance(entree, dict) else {}
        cid, dossier, drm = entree.get("content_id"), entree.get("dossier"), entree.get("drm")
        forme = CONTENT_ID.fullmatch(cid) if isinstance(cid, str) else None
        if forme is None:
            raise refus(f"{cid!r} is not a PlayStation 3 content ID")
        if forme.group(1) not in permis:
            raise refus(f"{cid} belongs to {forme.group(1)}, not to {' or '.join(permis)}")
        if not (
            isinstance(dossier, str)
            and DOSSIER_DE_CONTENU.fullmatch(dossier)
            and dossier.startswith(forme.group(1))
        ):
            raise refus(f"folder {dossier!r} of {cid} is not a game folder of {forme.group(1)}")
        if type(drm) is not int:
            raise refus(f"DRM type {drm!r} of {cid} is not a number")
        contenus.append(Contenu(cid, forme.group(1), dossier, drm))
    return contenus


def lire_licences(config: dict, titres: Collection[str]) -> dict[str, bytes]:
    """Les licences du dossier `licences` qui appartiennent à ces titres, par content ID.

    Tout le dossier est lu, pas seulement ce qui est choisi: un fichier qui n'est
    pas un `<content ID>.rap` ordinaire de 16 octets refuse la partie par son nom,
    avant toute écriture. Sans la clé, aucune licence.
    """
    if "licences" not in config:
        return {}
    nomme = config["licences"]
    if not isinstance(nomme, str) or not nomme:
        raise ValueError("PlayStation 3 licences must name a folder of <content ID>.rap files")
    dossier = Path(nomme)
    try:
        fd = os.open(dossier, DOSSIER)
    except OSError as erreur:
        raise ValueError(
            f"PlayStation 3 licences {dossier} is not a folder, and a link is not followed "
            f"({erreur.strerror})"
        ) from None
    try:
        hors_forme, choisies = [], []
        with os.scandir(fd) as entrees:
            for entree in entrees:
                forme = LICENCE.fullmatch(entree.name)
                if (
                    forme is None
                    or not entree.is_file(follow_symlinks=False)
                    or entree.stat(follow_symlinks=False).st_size != LICENCE_OCTETS
                ):
                    hors_forme.append(entree.name)
                elif forme.group(2) in titres:
                    choisies.append(forme.group(1))
        if hors_forme:
            raise ValueError(
                f"PlayStation 3 licences {dossier} must hold only <content ID>.rap files of "
                f"{LICENCE_OCTETS} bytes, not {', '.join(sorted(hors_forme)[:5])}"
            )
        lues = {}
        for cid in sorted(choisies):
            octets = lire_sans_lien(fd, f"{cid}.rap", LICENCE_OCTETS, dossier / f"{cid}.rap")
            if len(octets) != LICENCE_OCTETS:
                raise ValueError(f"PlayStation 3 licence {dossier / cid}.rap changed while read")
            lues[cid] = octets
        return lues
    finally:
        os.close(fd)


def copier_licences(slot: Path, licences: dict[str, bytes]) -> None:
    """Chaque licence dans exdata, réécrite à chaque départ, sans suivre aucun lien."""
    for cid, octets in licences.items():
        chemin = (*EXDATA, f"{cid}.rap")
        sans_lien(slot, *chemin)
        with ouvrir_sans_lien(slot, *chemin, mode="wb") as fichier:
            fichier.write(octets)


def dire_les_contenus(contenus: list[Contenu], partage: Partage, licences: dict) -> None:
    """Une ligne pour le journal du worker, s'il y a un reçu ou une licence."""
    if not contenus and not licences:
        return
    dossiers = list(dict.fromkeys(contenu.dossier for contenu in contenus))
    ligne = {
        "contenus_rpcs3": [contenu.content_id for contenu in contenus],
        "dossiers": dossiers,
        # Chaque dossier du reçu est vu: la salle qui écrit monte tout dev_hdd0/game,
        # les autres ne voient que ce qu'elles relient.
        "vus": partage.mode == "ecriture" or set(dossiers) <= set(partage.relies),
        "relies": list(partage.relies),
        "licences": len(licences),
        "sans_licence": [
            contenu.content_id
            for contenu in contenus
            if contenu.drm == DRM_LOCALE and contenu.content_id not in licences
        ],
    }
    sys.stderr.write(json.dumps(ligne, ensure_ascii=False) + "\n")
    sys.stderr.flush()


def preparer(contexte: Contexte) -> EngineLaunch:
    """Tous les contrôles, puis toutes les écritures, avant la première copie."""
    config, rom, slot = contexte.config, contexte.rom, contexte.emplacement
    verifier_disque(rom, contexte.titre, contexte.console.extensions)
    if not (Path(config["engine"]) / contexte.fiche.executable).is_file():
        raise ValueError("PlayStation 3 engine must be an extracted RPCS3 AppImage")
    source = firmware(config)
    # Le titre du disque: verifier_disque l'a lu dans PARAM.SFO, égal à celui-ci.
    serie = contexte.titre.upper()
    reglages = reglages_du_jeu(serie, lire_base())
    contenus = lire_recu(slot.parent / PARTAGE, serie)
    licences = lire_licences(config, {serie, *(contenu.titre for contenu in contenus)})
    par_jeu = (*PAR_JEU, f"config_{serie}.yml")
    environment = [
        *engine_environment(config),
        "-e",
        f"NEL3AB_CAPTURES_S={captures_s(config)}",
        *(["-e", "NEL3AB_SWAY_X11=1"] if contexte.fiche.display == "x11" else []),
        *mangohud(config),
        *(["-e", f"{VARIABLE_DU_JEU}={dans_le_conteneur(par_jeu)}"] if reglages else []),
    ]
    creer_sans_lien(slot, *DEV_FLASH)
    partage = partager(contexte, [contenu.dossier for contenu in contenus])
    ecrire(slot, (*RPCS3, "config.yml"), CONFIG_YML)
    # Réécrits ou retirés à chaque départ, comme config.yml: un fichier laissé
    # dans l'emplacement ne décide jamais à la place de la base.
    if reglages is None:
        retirer(slot, par_jeu)
    else:
        ecrire(slot, par_jeu, reglages)
    retirer(slot, BASE_DE_L_INTERFACE)
    ecrire(slot, (*RPCS3, "GuiConfigs", "CurrentSettings.ini"), CURRENT_SETTINGS)
    ecrire(
        slot,
        (*RPCS3, "input_configs", "global", "salle.yml"),
        salle_yml(contexte.pads.name, contexte.console.players),
    )
    copier_licences(slot, licences)
    # Une ligne pour le journal du worker, qui garde la sortie d'erreur de la salle.
    sys.stderr.write(
        json.dumps({"partage_rpcs3": partage.mode, "raison": partage.raison}, ensure_ascii=False)
        + "\n"
    )
    sys.stderr.flush()
    dire_les_personnels(partage.personnels)
    dire_les_contenus(contenus, partage, licences)
    command = [
        "bash",
        "/playstation/rpcs3.sh",
        "--no-gui",
        "--fullscreen",
        "--input-config",
        "salle",
        jeu_dans_le_conteneur(rom),
    ]
    return EngineLaunch(
        environment,
        [
            "-v",
            f"{TOOLS}:/playstation:ro",
            "-v",
            f"{source.resolve()}:{dans_le_conteneur(DEV_FLASH)}:ro",
            *partage.montages,
        ],
        command,
        contexte.console.players,
        contexte.fiche.pad_layout,
    )


def backup(slot: Path) -> Path | None:
    """Copie dev_hdd0/home (les sauvegardes des joueurs) et les dossiers d'une personne
    de dev_hdd0/game, avant et après la partie.

    Les sauvegardes de Naruto vont dans savedata/BLES01764-NARUTO_STORM3-, le
    titre de la famille et pas celui du disque (BLES01951): tout dev_hdd0/home
    est donc copié, sans filtre par titre. De dev_hdd0/game, seuls les dossiers
    d'une personne (DOSSIER_D_UN_JOUEUR, sous `game/` dans la copie): le reste
    est l'installation du jeu ou un contenu, qui se refont.

    Le socle l'appelle avant le conteneur et après son `docker stop`, jamais pendant.
    Si la salle écrit le partage, les dossiers que la partie y a créés rejoignent
    d'abord l'emplacement (`rendre`): la copie d'après les tient.
    """
    if (points := ECRIVAINS.get(slot)) is not None:
        rendre(slot, points)
    source = sans_lien(slot, *SAUVEGARDES)
    siens = a_la_personne(slot, stricte=False)
    if not source.exists() and not siens:
        return None
    copies = dossier_sans_lien(slot, "backups")
    target = copies / horodatage()
    target.mkdir()
    # Un lien de la partie est copié comme un lien: jamais lu, jamais suivi.
    if source.exists():
        shutil.copytree(source, target / "home", symlinks=True)
    for nom in siens:
        shutil.copytree(slot.joinpath(*PARTAGES["game"], nom), target / "game" / nom, symlinks=True)
    return target


def choisir(config: dict, titre: str) -> dict:
    """Un seul moteur pour tous les jeux PlayStation 3."""
    return config
