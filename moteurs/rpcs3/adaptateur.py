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
  elle, fait de liens vers `/partage-rpcs3/game/<titre>`, où tout dev_hdd0/game du
  partage est monté en lecture seule, jamais un de ses dossiers seul: Docker
  suivrait un lien que le conteneur qui écrit y poserait (D36, revue du 5 décembre
  2026). Le dossier qu'une personne y prête le temps de sa partie y est, mais
  aucune salle qui lit ne le relie (voir LES DOSSIERS D'UNE PERSONNE). LUS_MAX
  dossiers reliés au plus. Pas tout dev_hdd0/game de l'emplacement en lecture
  seule: RPCS3 réécrit le PARAM.SFO du titre à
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
orphelin au prochain départ de la MÊME salle. Depuis le 5 décembre 2026 au soir,
une salle qui écrit le partage après une partie qui n'a pas fini (son registre
est encore là) arrête d'abord, sous le verrou de sa salle, tout moteur qui monte
dev_hdd0/game du partage en écriture, de n'importe quelle salle
(`arreter_les_orphelins`).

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
- la salle privée relie, de la même façon et avec les mêmes montages en lecture
  seule, les dossiers du reçu hors de celui du titre (5 décembre 2026, demande
  du propriétaire: la deuxième salle d'un jeu jouait sans ses contenus). Le
  dossier du titre reste le sien: le jeu s'y installe et y écrit à chaque
  départ. Si l'un de ces dossiers ne se relie pas, aucun ne l'est;
- la salle privée a sa propre copie à jour du dossier du titre (5 décembre 2026
  au soir, décision du propriétaire: « Sa propre copie à jour »). Le reçu garde
  l'historique de chaque paquet que l'outil a installé dans le dossier du titre,
  dans l'ordre (`historique`); la salle les refait dans dev_hdd0/game de son
  emplacement, par le même conteneur que l'outil (`installer_un_paquet`), après
  avoir vérifié l'empreinte de chaque fichier, et seulement ce que sa copie n'a
  pas encore (son reçu privé, sous COPIE_PRIVEE). Au labo maj-lbp, la deuxième
  salle de LittleBigPlanet, qui jouait le disque, a réécrit le profil qu'une
  personne avait joué en 1.30, et RPCS3 est tombé en entrant au pod (r4, r14):
  si la copie échoue, la salle refuse, jamais elle ne retombe sur le disque. Un
  reçu sans historique complet garde la salle d'avant pour un titre qui n'écrit
  rien dans dev_hdd0/game (Black Ops II en production), et le journal le dit
  (`copie_privee_rpcs3`); pour tout autre, la salle privée refuse. Une copie qui
  ne peut pas dire si un paquet est entier (une installation coupée) est refaite
  depuis le premier, et un partage en avance sur son historique refuse la copie
  (revue du 5 décembre 2026);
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
- la salle qui écrit monte tout dev_hdd0/game du partage, et y PRÊTE le temps de
  sa partie chaque dossier de la personne: juste avant le moteur, un renommage le
  fait passer de l'emplacement au dev_hdd0/game du partage (`preter`, que `serve`
  appelle par le plan différé, `PretPuis`), et après le `docker stop`, `backup` le rend par un
  autre renommage (`rendre_les_prets`), avant de copier. Le jeu voit alors le
  dossier de son titre et celui de la personne dans un SEUL montage: LittleBigPlanet
  3 à jour renomme, à 2:02 de chaque retour, un fichier du premier vers le second
  (labo maj-lbp, r11 et r12), et entre deux montages Linux refuse (EXDEV,
  « Invalid cross-device link »), RPCS3 en fait une erreur fatale (sys_fs.cpp:2300)
  et la garde arrête le moteur. C'était la façon d'avant: chaque dossier monté
  par-dessus le partage (ADR D73, deuxième amendement). L'emplacement et le partage
  doivent être sur un même système de fichiers (`meme_systeme`), sinon la salle
  refuse: ni copie, ni montage à la place;
- avant de déplacer quoi que ce soit, la salle écrit un jeton daté à la racine de
  l'emplacement (JETON), puis à la racine du partage, qu'aucun conteneur ne voit, un
  registre (PRETS) qui nomme l'emplacement, ce jeton et ses dossiers, écrit en
  entier, synchronisé, renommé d'un coup, sans suivre de lien. Une salle tuée
  pendant sa partie le laisse: le preneur suivant du verrou (une salle qui écrit,
  de n'importe quelle personne, ou l'outil des contenus) rend d'abord chaque
  dossier à l'emplacement que le registre nomme s'il tient encore ce jeton, jamais
  à un autre. Sinon une « partie neuve » l'a archivé (le worker le renomme dans
  history/<nom>-<ns> et en recrée un vide du même nom, avant l'adaptateur): les
  dossiers vont à l'archive qui tient le jeton, avec la partie qu'ils
  accompagnent, jamais dans la partie neuve (revue du 5 décembre 2026). Un dossier
  que l'emplacement a déjà, un emplacement ni présent ni archivé, ou une entrée qui
  n'est pas un dossier vont de côté, et le journal le dit. Le registre part quand
  tout est revenu, puis le jeton. Avant ce rendu, aucun moteur ne doit plus écrire
  le partage: celui de la salle tuée tourne peut-être encore sous dockerd, et lui
  reprendre le dossier qu'il écrit, puis lui prêter celui d'une autre personne, lui
  ferait lire et écrire ce profil-là. Il est arrêté comme son prochain départ
  l'arrêterait, sous le verrou de sa salle; si un script tient ce verrou, ou si le
  conteneur n'est d'aucune salle, la salle refuse (`arreter_les_orphelins`). Une
  salle qui échoue sans `docker stop` confirmé (le moteur peut encore écrire) ne
  rend rien: le registre attend le preneur suivant, comme pour une salle tuée;
- une personne qui n'a pas encore son dossier le fait créer par le jeu dans le
  partage: RPCS3 l'écrit dans _GDATA_<n> puis le renomme (cellGame.cpp:1310 et
  1042). Toute partie de la salle qui écrit a donc son jeton et son registre, même
  sans dossier à prêter: le partage n'en tenait aucun au prêt, et tout dossier de
  personne que le rendu y trouve est à cette partie. Après l'arrêt du conteneur,
  `backup` le range dans l'emplacement avec les prêts, par un seul renommage
  (`rendre_les_prets`), avant de copier. Si la salle meurt avant, le preneur
  suivant du verrou le rend de même (revue du 5 décembre 2026: il allait de côté,
  à personne);
- au départ, après le rendu des prêts d'une salle tuée, la salle qui écrit sort de
  dev_hdd0/game tout dossier de personne qu'elle y trouve (une copie du labo, un
  dossier qu'une partie n'a pas rendu): il va à la racine du partage, sous
  `mis-de-cote/<heure>/`, par un renommage qui ne le suit pas. Personne ne le
  reçoit. Un dossier de personne vide (un point de montage de la façon d'avant) est
  retiré, parce que RPCS3 ne créerait pas le dossier d'une personne par-dessus, et
  qu'un prêt le remplacerait sans rien dire;
- un `_GDATA_<n>` qu'une partie tuée a laissé est effacé par RPCS3 lui-même au
  démarrage suivant (Emulator::Init, System.cpp:800-813), dans le partage;
- un lien à la place d'un dossier de la personne refuse la partie (D36). Au-delà
  de PERSONNELS_MAX dossiers, la salle refuse aussi.

Des lignes du journal du worker disent ce que la salle qui écrit prête, met de
côté (et où) ou retire (`personnels_rpcs3`), et ce qu'un registre a rendu, prêté
ou créé par le jeu, si c'était à cet emplacement ou à son archive
(`prets_rendus_rpcs3`, sans le nom d'un autre emplacement). Sans dossier de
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
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Collection, Sequence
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
from moteurs.socle.emplacement import valide as emplacement_valide
from moteurs.socle.lancement import (
    DEPOT,
    ROOM_LABEL,
    ROOM_LOCK,
    EngineLaunch,
    captures_s,
    engine_environment,
    jeu_dans_le_conteneur,
    mangohud,
    stop_orphans,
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
#: Là où une salle lectrice voit le dev_hdd0/game du partage, en lecture seule, et où mènent
#: les liens des dossiers qu'elle relie (`montages_de_lecture`).
LECTURE = "/partage-rpcs3/game"
#: Les dossiers du partage qu'une salle qui lit, ou qui joue en privé, relie au plus. Les
#: reçus du 5 décembre 2026 en font lire deux au plus par titre (Naruto et un contenu, ou
#: BCES00850 et BCES00850DLC0); seize laissent de la marge et bornent les liens qu'un reçu
#: fait écrire à l'hôte (ENTREES_MAX par dossier).
LUS_MAX = 16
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
#: Le registre des dossiers d'une personne que la salle qui écrit prête au dev_hdd0/game du
#: partage le temps de sa partie, à la racine du partage, qu'aucun conteneur ne voit: quel
#: emplacement, quels dossiers. Écrit en entier et synchronisé AVANT le premier
#: déplacement, retiré quand le dernier dossier est revenu (ADR D73, troisième amendement).
PRETS = "prets.json"
PRETS_FORMAT = 1
#: Un registre de huit dossiers pèse moins de 400 octets.
PRETS_MAX = 4096
#: Le jeton d'un prêt, à la racine de l'emplacement qui prête, le même que dans le registre:
#: il dit que l'emplacement de ce nom est encore celui qui a prêté. Une « partie neuve »
#: renomme l'emplacement en entier dans HISTORIQUE puis en recrée un vide du même nom,
#: avant l'adaptateur (core/crates/emulator/src/personal.rs, `begin`): le nom seul
#: rendrait l'ancien profil à la partie neuve (revue du 5 décembre 2026). Un jeton daté à
#: la nanoseconde (`horodatage`), écrit par l'hôte; le conteneur de l'emplacement peut le
#: changer, et n'envoie alors que ses propres dossiers de côté.
JETON = "pret-au-partage"
FORME_DU_JETON = re.compile(r"[0-9]{8}T[0-9]{6}-[0-9]{1,20}")
#: Là où le worker range l'ancien emplacement d'une « partie neuve »: `<state>/<titre>/
#: history/<emplacement>-<nanosecondes>` (personal.rs).
HISTORIQUE = "history"
#: Les emplacements dont la salle écrit en ce moment le partage de leur titre. `backup` le
#: lit; la salle le retire en se fermant (`contexte.tenus`), juste avant de rendre le
#: verrou. Une salle est un processus: l'ensemble n'a qu'une entrée, sauf dans les
#: essais, qui ouvrent plusieurs salles.
ECRIVAINS: set[Path] = set()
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
    if len(dossiers) > LUS_MAX:
        return Examen(
            {},
            f"le reçu fait lire {len(dossiers)} dossiers du partage, plus que les "
            f"{LUS_MAX} qu'une salle relie",
        )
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

    #: Les dossiers de l'emplacement, prêtés au dev_hdd0/game du partage au départ du moteur.
    prets: tuple[str, ...]
    #: Les dossiers de personne trouvés dans le partage, sortis de dev_hdd0/game, et
    #: où ils sont, relatif au dossier du titre.
    mis_de_cote: tuple[str, ...] = ()
    vers: str | None = None
    #: Les dossiers de personne vides trouvés dans le partage (les points de montage de la
    #: façon d'avant le 5 décembre 2026 au soir), retirés.
    points_retires: tuple[str, ...] = ()


def noms_de_personne(dossier: int) -> list[str]:
    return sorted(nom for nom in os.listdir(dossier) if DOSSIER_D_UN_JOUEUR.fullmatch(nom))


def a_la_personne(slot: Path, stricte: bool) -> list[str]:
    """Les dossiers d'une personne de l'emplacement: de vrais dossiers, jamais un lien.

    `stricte`, pour un prêt: un lien prêté au partage mènerait le conteneur, et l'hôte au
    rendu, ailleurs; il refuse la partie sous le message de D36, comme ce qui n'est pas un
    dossier ou un nombre au-delà de PERSONNELS_MAX. Sinon, pour une copie, un lien est
    laissé de côté.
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
            f"more than the {PERSONNELS_MAX} a room lends to its share"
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


def existe(dossier: int, nom: str) -> bool:
    """Une entrée `nom` de `dossier`, quelle qu'elle soit, lien compris, sans la suivre."""
    try:
        os.stat(nom, dir_fd=dossier, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True


def horodatage() -> str:
    """Un nom de dossier unique et daté, comme celui d'une copie de `backup`."""
    return f"{time.strftime('%Y%m%dT%H%M%S', time.gmtime())}-{time.time_ns()}"


def ecrire_en_entier(racine: Path, nom: str, texte: str) -> None:
    """`racine/nom` écrit sous un nom partiel, synchronisé, puis renommé d'un coup, sans
    suivre de lien: un lecteur, ou la salle qui suit une salle tuée, ne lit jamais un
    fichier à moitié écrit. Le reçu des contenus et le registre des prêts passent par là."""
    partiel = nom + ".partiel"
    sans_lien(racine, partiel)
    with ouvrir_sans_lien(racine, partiel) as fichier:
        fichier.write(texte)
        fichier.flush()
        os.fsync(fichier.fileno())
    fd = os.open(racine, DOSSIER)
    try:
        os.rename(partiel, nom, src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
    finally:
        os.close(fd)


def meme_systeme(slot: Path, racine: Path) -> None:
    """dev_hdd0/game de l'emplacement et celui du partage sont sur un même système de
    fichiers, ou un refus: un renommage ne passe pas de l'un à l'autre (EXDEV). Ni copie ni
    montage à la place: la copie laisserait deux profils, le montage est le défaut que le
    prêt répare (labo maj-lbp, r11 et r12). Les deux sont frères sous `<state>/<titre>`."""
    jeu_slot = ouvrir_dossier(slot, *PARTAGES["game"])
    jeu_partage = ouvrir_dossier(racine, "game")
    try:
        if jeu_slot is None or jeu_partage is None:
            raise OSError(errno.ENOENT, "dev_hdd0/game manque", str(slot))
        if os.fstat(jeu_slot).st_dev != os.fstat(jeu_partage).st_dev:
            raise ValueError(
                f"PlayStation 3 slot {slot} and its title's share {racine} are not on the same "
                "file system: a person's folder cannot be lent to the share by one rename"
            )
    finally:
        for fd in (jeu_slot, jeu_partage):
            if fd is not None:
                os.close(fd)


def preparer_les_personnels(slot: Path, racine: Path) -> Personnels:
    """Les dossiers que la salle qui écrit prêtera au partage, et le partage vidé de ceux
    de quiconque, avant le moteur et sans rien prêter encore (voir `preter`).

    Dans le partage, après le rendu des prêts d'une salle tuée (`rendre_les_prets`), un
    dossier de personne vide est un point de montage de la façon d'avant: retiré, parce que
    RPCS3 ne crée pas un dossier par-dessus un nom pris, et qu'un renommage le remplacerait
    sans rien dire. Tout autre (rempli, lien, fichier) est le profil de quelqu'un que
    personne ne réclame: sorti de dev_hdd0/game vers MIS_DE_COTE par un seul renommage,
    sans le suivre, et donné à personne. Les contrôles de l'emplacement viennent d'abord:
    un refus laisse le partage tel quel.
    """
    siens = a_la_personne(slot, stricte=True)
    # Même sans dossier à prêter: le rendu ramène aussi ce que le jeu crée (`rendre_les_prets`).
    meme_systeme(slot, racine)
    jeu = ouvrir_dossier(racine, "game")
    if jeu is None:
        raise OSError(errno.ENOENT, "le dossier game du partage a disparu", str(racine / "game"))
    mis, retires, vers, cote = [], [], None, None
    try:
        for nom in noms_de_personne(jeu):
            if vide(jeu, nom):
                os.rmdir(nom, dir_fd=jeu)
                retires.append(nom)
                continue
            if cote is None:
                heure = horodatage()
                cote = descendre(racine, (MIS_DE_COTE, heure))
                vers = f"{PARTAGE}/{MIS_DE_COTE}/{heure}"
            os.rename(nom, nom, src_dir_fd=jeu, dst_dir_fd=cote)
            mis.append(nom)
    finally:
        os.close(jeu)
        if cote is not None:
            os.close(cote)
    return Personnels(tuple(siens), tuple(mis), vers, tuple(retires))


def preter(slot: Path, racine: Path, noms: Sequence[str]) -> None:
    """Chaque dossier de la personne passe de l'emplacement au dev_hdd0/game du partage, par
    un seul renommage, juste avant le moteur: le jeu renomme alors entre le dossier du titre
    et le sien dans un seul montage (labo maj-lbp: LittleBigPlanet 3 à jour le fait à 2:02).

    Le registre d'abord, en entier et synchronisé: une salle tuée entre deux renommages
    laisse un registre qui nomme tout ce qui a pu partir. Un registre déjà là, ou un nom
    déjà pris dans le partage, refuse: `rendre_les_prets` et `preparer_les_personnels` les
    ont retirés sous le même verrou, quelque chose d'autre écrit donc le partage.
    """
    meme_systeme(slot, racine)
    jeu_slot = descendre(slot, PARTAGES["game"])
    try:
        jeu_partage = descendre(racine, ("game",))
        try:
            racine_fd = os.open(racine, DOSSIER)
            try:
                if existe(racine_fd, PRETS):
                    raise RuntimeError(f"{racine / PRETS} is already there: the share is in use")
            finally:
                os.close(racine_fd)
            if pris := [nom for nom in noms if existe(jeu_partage, nom)]:
                raise RuntimeError(f"{racine / 'game'} already holds {', '.join(pris)}")
            # Le jeton dans l'emplacement d'abord: un registre sans lui ne rendrait rien à
            # cet emplacement. Une salle tuée entre les deux ne laisse qu'un jeton.
            jeton = horodatage()
            ecrire_en_entier(slot, JETON, jeton + "\n")
            ecrire_en_entier(
                racine,
                PRETS,
                json.dumps(
                    {
                        "format": PRETS_FORMAT,
                        "emplacement": slot.name,
                        "jeton": jeton,
                        "dossiers": list(noms),
                    }
                )
                + "\n",
            )
            for nom in noms:
                os.rename(nom, nom, src_dir_fd=jeu_slot, dst_dir_fd=jeu_partage)
        finally:
            os.close(jeu_partage)
    finally:
        os.close(jeu_slot)


class PretPuis(NamedTuple):
    """Le plan différé de la salle qui écrit: `serve` l'appelle juste avant ses conteneurs,
    après la copie d'avant la partie, qui prend donc les dossiers dans l'emplacement. Il
    prête (`preter`: le jeton, le registre, puis chaque dossier), puis rend le plan, que
    l'on peut lire sans rien prêter."""

    slot: Path
    racine: Path
    noms: tuple[str, ...]
    plan: EngineLaunch

    def __call__(self) -> EngineLaunch:
        preter(self.slot, self.racine, self.noms)
        return self.plan


class Pret(NamedTuple):
    """Ce qu'un registre dit: l'emplacement, relatif au dossier du titre, le jeton du prêt
    (JETON), et ses dossiers."""

    emplacement: str
    jeton: str
    dossiers: tuple[str, ...]


def lire_les_prets(racine: Path) -> Pret | None:
    """Le registre des prêts du partage, None sans registre, ou un refus.

    Seule une salle qui tient le verrou l'écrit, à la racine du partage: hors forme, c'est
    une erreur à lire, pas un dossier à donner à quelqu'un. Un lien à sa place est refusé
    sans être suivi (D36).
    """
    fd = ouvrir_dossier(racine)
    if fd is None:
        return None
    lieu = racine / PRETS
    try:
        octets = lire_sans_lien(fd, PRETS, PRETS_MAX, lieu)
    except FileNotFoundError:
        return None
    finally:
        os.close(fd)

    def refus(raison: str) -> ValueError:
        return ValueError(f"PlayStation 3 lending record {lieu}: {raison}")

    try:
        brut = json.loads(octets)
    except ValueError:
        raise refus("not JSON") from None
    if not isinstance(brut, dict) or brut.get("format") != PRETS_FORMAT:
        raise refus(f"not a record of format {PRETS_FORMAT}")
    nom = brut.get("emplacement")
    if not isinstance(nom, str) or not emplacement_valide(nom):
        raise refus(f"{nom!r} is not a save slot")
    jeton = brut.get("jeton")
    if not isinstance(jeton, str) or not FORME_DU_JETON.fullmatch(jeton):
        raise refus(f"{jeton!r} is not a lending token")
    dossiers = brut.get("dossiers")
    if (
        not isinstance(dossiers, list)
        or len(dossiers) > PERSONNELS_MAX
        or not all(isinstance(d, str) and DOSSIER_D_UN_JOUEUR.fullmatch(d) for d in dossiers)
        or len(set(dossiers)) != len(dossiers)
    ):
        raise refus(f"not a list of at most {PERSONNELS_MAX} distinct personal game folders")
    return Pret(nom, jeton, tuple(dossiers))


class Retour(NamedTuple):
    """Ce que `rendre_les_prets` a fait des dossiers qu'un registre nomme."""

    emplacement: str
    rendus: tuple[str, ...]
    mis_de_cote: tuple[str, ...]
    vers: str | None
    #: Pourquoi chaque dossier mis de côté n'est pas rendu.
    raisons: dict[str, str]
    #: Les dossiers sont allés à l'archive de l'emplacement (une « partie neuve »).
    a_l_archive: bool = False
    #: Les dossiers de personne que le jeu a créés pendant la partie, rendus avec les prêts.
    crees: tuple[str, ...] = ()


def jeton_de(dossier: int, lieu: Path) -> str | None:
    """Le jeton du prêt que tient la racine d'un emplacement, ou None: absent, lien, autre
    chose qu'un petit fichier ordinaire, hors forme. Jamais un refus: le conteneur de cet
    emplacement l'écrit aussi, et ne doit pas pouvoir bloquer le partage de tous."""
    try:
        octets = lire_sans_lien(dossier, JETON, 64, lieu / JETON)
    except (OSError, ValueError):
        return None
    texte = octets.decode("ascii", "replace").strip()
    return texte if FORME_DU_JETON.fullmatch(texte) else None


def archive_de(titre: Path, pret: Pret) -> Path | None:
    """L'archive d'une « partie neuve » qui tient le jeton du prêt, sous HISTORIQUE, ou None."""
    historique = ouvrir_dossier(titre, HISTORIQUE)
    if historique is None:
        return None
    forme = re.compile(re.escape(pret.emplacement) + r"-[0-9]+")
    try:
        for nom in sorted(os.listdir(historique)):
            if not forme.fullmatch(nom):
                continue
            try:
                fd = os.open(nom, DOSSIER, dir_fd=historique)
            except OSError as erreur:
                if erreur.errno in ABSENT:
                    continue
                raise
            try:
                if jeton_de(fd, titre / HISTORIQUE / nom) == pret.jeton:
                    return titre / HISTORIQUE / nom
            finally:
                os.close(fd)
    finally:
        os.close(historique)
    return None


def ou_rendre(titre: Path, pret: Pret) -> tuple[Path | None, bool, str | None]:
    """Où rendre les dossiers d'un registre: l'emplacement qu'il nomme, s'il tient encore le
    jeton du prêt; sinon l'archive qui le tient (une « partie neuve », JETON); sinon nulle
    part, et pourquoi. (racine, à l'archive, raison).

    Jamais un emplacement recréé: il rendrait l'ancien profil à une partie neuve. Un lien à
    la place de l'emplacement, ou sur son chemin, est refusé sans être suivi.
    """
    sans_lien(titre, pret.emplacement)
    slot = titre / pret.emplacement
    fd = ouvrir_dossier(slot)
    if fd is not None:
        try:
            if jeton_de(fd, slot) == pret.jeton:
                return slot, False, None
        finally:
            os.close(fd)
    if (archive := archive_de(titre, pret)) is not None:
        return archive, True, None
    if fd is None:
        return None, False, "l'emplacement n'existe plus"
    return (
        None,
        False,
        "l'emplacement de ce nom a été refait (une partie neuve), et son archive est introuvable",
    )


def rendre_les_prets(racine: Path) -> Retour | None:
    """Chaque dossier qu'un registre nomme, encore dans le dev_hdd0/game du partage, revient
    à l'emplacement que le registre nomme, par un seul renommage; puis le registre part.

    Appelée par `backup` de la salle qui écrit, après son `docker stop` (le cas ordinaire),
    et par le preneur suivant du verrou avant tout (une salle tuée pendant sa partie): une
    salle qui écrit, de n'importe quelle personne, ou l'outil des contenus. Jamais vers un
    autre emplacement que celui que le registre nomme. Un dossier absent du partage y est
    déjà revenu, ou n'en est jamais parti. Mis de côté, et dit, sans rien remplacer: un
    dossier que l'emplacement a déjà (les deux restent), un emplacement qui n'existe plus,
    une entrée qui n'est pas un dossier. Une erreur imprévue garde le registre: le preneur
    suivant recommence.
    """
    pret = lire_les_prets(racine)
    if pret is None:
        return None
    sans_lien(racine, "game")
    jeu = ouvrir_dossier(racine, "game")
    rendus, crees, mis, raisons = [], [], [], {}
    vers, cote, cible, a_l_archive, pourquoi = None, None, None, False, None
    try:
        presents = [] if jeu is None else [nom for nom in pret.dossiers if existe(jeu, nom)]
        # Le partage ne tenait aucun dossier de personne au prêt (`preparer_les_personnels`,
        # sous le même verrou): tout autre dossier de personne, la partie l'y a créé.
        presents += [] if jeu is None else [n for n in noms_de_personne(jeu) if n not in presents]
        if presents:
            lieu, a_l_archive, pourquoi = ou_rendre(racine.parent, pret)
            if lieu is not None:
                cible = descendre(lieu, PARTAGES["game"])
        for nom in presents:
            if cible is None:
                raisons[nom] = pourquoi or "l'emplacement n'existe plus"
            elif not stat.S_ISDIR(os.stat(nom, dir_fd=jeu, follow_symlinks=False).st_mode):
                raisons[nom] = "ce n'est pas un dossier"
            elif existe(cible, nom):
                raisons[nom] = "l'emplacement a déjà ce dossier"
            else:
                try:
                    os.rename(nom, nom, src_dir_fd=jeu, dst_dir_fd=cible)
                except OSError as erreur:
                    # Apparu entre le contrôle et le renommage: rien n'est remplacé.
                    if erreur.errno not in (errno.EEXIST, errno.ENOTEMPTY):
                        raise
                    raisons[nom] = "l'emplacement a déjà ce dossier"
                else:
                    (rendus if nom in pret.dossiers else crees).append(nom)
                    continue
            if cote is None:
                heure = horodatage()
                cote = descendre(racine, (MIS_DE_COTE, heure))
                vers = f"{PARTAGE}/{MIS_DE_COTE}/{heure}"
            os.rename(nom, nom, src_dir_fd=jeu, dst_dir_fd=cote)
            mis.append(nom)
    finally:
        for fd in (jeu, cible, cote):
            if fd is not None:
                os.close(fd)
    fd = os.open(racine, DOSSIER)
    try:
        os.unlink(PRETS, dir_fd=fd)
        os.fsync(fd)
    finally:
        os.close(fd)
    # Après le registre: une salle tuée entre les deux ne laisse qu'un jeton, sans effet.
    retirer_le_jeton(racine.parent / pret.emplacement, pret.jeton)
    return Retour(
        pret.emplacement, tuple(rendus), tuple(mis), vers, raisons, a_l_archive, tuple(crees)
    )


def retirer_le_jeton(slot: Path, jeton: str) -> None:
    """Le jeton du prêt quitte l'emplacement s'il est encore le sien, sans suivre de lien."""
    fd = ouvrir_dossier(slot)
    if fd is None:
        return
    try:
        if jeton_de(fd, slot) == jeton:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(JETON, dir_fd=fd)
    finally:
        os.close(fd)


def dire_les_prets_rendus(retour: Retour | None, slot: Path) -> None:
    """Une ligne pour le journal du worker, si un registre a rendu ou mis de côté un dossier,
    ou s'il n'était pas celui de cette salle. Le nom de l'emplacement n'y est pas: seulement
    s'il est celui de cette salle. Une partie sans dossier de personne n'en écrit aucune."""
    if retour is None:
        return
    ici = retour.emplacement == slot.name and not retour.a_l_archive
    if ici and not (retour.rendus or retour.crees or retour.mis_de_cote):
        return
    ligne = {
        "prets_rendus_rpcs3": list(retour.rendus),
        "crees": list(retour.crees),
        "a_cet_emplacement": ici,
        "a_son_archive": retour.a_l_archive,
        "mis_de_cote": list(retour.mis_de_cote),
        "vers": retour.vers,
        "raisons": retour.raisons,
    }
    sys.stderr.write(json.dumps(ligne, ensure_ascii=False) + "\n")
    sys.stderr.flush()


def dire_les_personnels(personnels: Personnels | None) -> None:
    """Une ligne pour le journal du worker, si la salle prête, sort ou retire un dossier."""
    if personnels is None or not any(
        (personnels.prets, personnels.mis_de_cote, personnels.points_retires)
    ):
        return
    ligne = {
        "personnels_rpcs3": list(personnels.prets),
        "mis_de_cote": list(personnels.mis_de_cote),
        "vers": personnels.vers,
        "points_retires": list(personnels.points_retires),
    }
    sys.stderr.write(json.dumps(ligne, ensure_ascii=False) + "\n")
    sys.stderr.flush()


class Ecrivain(NamedTuple):
    """Un conteneur qui tourne avec le dev_hdd0/game du partage monté en écriture."""

    nom: str
    #: La salle de son étiquette (`nel3ab.room-root`), None s'il n'en porte pas.
    salle: str | None


def ecrivains_du_partage(racine: Path) -> list[Ecrivain]:
    """Les conteneurs qui tournent avec le dev_hdd0/game du partage monté en écriture.

    Le moteur d'une salle qui écrit, ou celui d'une salle tuée, que dockerd garde après la
    mort de son script (ADR D55). Une salle qui lit le monte en lecture seule: elle n'en est
    pas. `executer` est lu à chaque appel: les essais le remplacent.
    """
    liste = executer(["docker", "ps", "--format", "{{.Names}}"])
    if liste.returncode != 0:
        # Sans réponse de dockerd, la liste est vide: ce n'est pas « aucun conteneur ».
        raise RuntimeError(
            f"docker ps failed ({liste.returncode}): {liste.stderr.strip()}; no engine can be "
            f"proven to have stopped writing {racine / 'game'}"
        )
    noms = liste.stdout.split()
    if not noms:
        return []
    # Un conteneur arrêté entre les deux n'est pas dans la réponse, et n'écrit plus.
    inspectes = executer(
        [
            "docker",
            "inspect",
            "--format",
            "{{.Name}}\t{{json .Config.Labels}}\t{{json .Mounts}}",
            *noms,
        ]
    ).stdout
    jeu = racine / "game"
    trouves = []
    for ligne in inspectes.splitlines():
        if not ligne.strip():
            continue
        nom, etiquettes, montes = ligne.split("\t")
        if any(
            m.get("RW") is True and Path(m.get("Source") or "/") == jeu
            for m in json.loads(montes) or []
        ):
            trouves.append(
                Ecrivain(nom.lstrip("/"), (json.loads(etiquettes) or {}).get(ROOM_LABEL))
            )
    return trouves


def arreter_les_orphelins(racine: Path) -> None:
    """Aucun moteur n'écrit plus le partage avant que le registre d'une salle tuée soit rendu
    ou qu'un dossier soit prêté, ou un refus.

    Un registre veut dire qu'une partie n'a pas fini proprement: son script est mort, et son
    moteur peut tourner encore sous dockerd, dev_hdd0/game du partage monté en écriture.
    Lui reprendre le dossier qu'il écrit, puis prêter à sa place celui d'une autre personne,
    lui ferait lire et écrire ce profil-là (revue du 5 décembre 2026). Un tel conteneur
    porte l'étiquette de sa salle: sous le verrou de cette salle (ROOM_LOCK), libre, aucun
    script ne la tient, et tout conteneur à son étiquette est un orphelin, arrêté comme son
    prochain départ l'arrêterait (`stop_orphans`, ADR D55). Si un script la tient, il est
    entre son verrou et cet arrêt: la salle refuse, et le départ suivant passe. Un
    conteneur sans étiquette de salle refuse aussi: il s'arrête à la main.

    Sans registre, rien n'est demandé à Docker: une partie qui a fini a rendu le sien
    après le `docker stop` confirmé de son moteur.
    """
    for ecrivain in ecrivains_du_partage(racine):
        salle = Path(ecrivain.salle) if ecrivain.salle else None
        if salle is None or not salle.is_absolute():
            raise RuntimeError(
                f"container {ecrivain.nom} writes {racine / 'game'} and belongs to no room: "
                "stop it by hand before a room writes this share"
            )
        with ouvrir_sans_lien(salle, ROOM_LOCK) as verrou:
            try:
                fcntl.flock(verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError(
                    f"container {ecrivain.nom} of room {salle} still writes {racine / 'game'}, "
                    "and that room's adapter is starting: it stops its orphans, start again"
                ) from None
            stop_orphans(salle)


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
    #: Ce que la salle qui écrit a rendu des prêts d'une salle tuée, avant tout.
    retour: Retour | None = None


def montages_de_lecture(racine: Path, dossiers: Collection[str]) -> list[str]:
    """Le dev_hdd0/game du partage en entier, en lecture seule, sous LECTURE, s'il y a un
    dossier à relier; rien sinon.

    Jamais un dossier de game seul: son nom est une entrée que le conteneur de la salle qui
    écrit peut remplacer par un lien entre l'examen et le `docker run`, et Docker suit un
    lien à la source d'un montage (Docker 29.3, revue du 5 décembre 2026; runc refuse aussi
    un /proc/<pid>/fd/<n> comme source). `game` lui-même est un point de montage dans ce
    conteneur, que rien ne peut remplacer, et le partage n'est monté par aucun (D36). Un
    lien d'un dossier relié se résout dans le conteneur de la salle qui lit.

    Un dossier qu'une personne prête au partage le temps de sa partie est donc dans ce
    montage, mais aucune salle qui lit ne le relie (DOSSIER_D_UN_JOUEUR): son jeu ne voit
    que dev_hdd0, où il n'est pas.
    """
    return ["-v", f"{racine / 'game'}:{LECTURE}:ro"] if dossiers else []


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
        # Avant tout: le moteur d'une salle tuée pendant sa partie ne doit plus écrire le
        # partage, puis ce qu'elle y a laissé retourne là où son registre le dit.
        if lire_les_prets(racine) is not None:
            arreter_les_orphelins(racine)
        retour = rendre_les_prets(racine)
        montages = []
        for nom, chemin in PARTAGES.items():
            creer_sans_lien(racine, nom)
            # Le point de montage, créé par l'hôte: Docker le créerait sinon
            # sous root dans l'emplacement, et RPCS3 ne pourrait plus écrire son
            # journal dans home/.cache/rpcs3.
            creer_sans_lien(slot, *chemin)
            montages += ["-v", f"{racine / nom}:{dans_le_conteneur(chemin)}"]
        personnels = preparer_les_personnels(slot, racine)
        ECRIVAINS.add(slot)
        contexte.tenus.callback(ECRIVAINS.discard, slot)
        return Partage(
            "ecriture",
            "cette salle est la seule à écrire le partage du titre",
            montages,
            personnels=personnels,
            retour=retour,
        )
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
            return Partage(
                "lecture", texte, montages_de_lecture(racine, examen.entrees), tuple(lisibles)
            )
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
    return Partage(
        "prive",
        raison + RELIES_EN_PRIVE,
        montages_de_lecture(racine, examen.entrees),
        tuple(autres),
    )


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


class Paquet(NamedTuple):
    """Un paquet PKG de PS3, tel que son en-tête en clair le dit (moteurs/rpcs3/contenus.py)."""

    chemin: Path
    content_id: str
    #: Le titre que porte le content ID.
    titre: str
    #: Le dossier de dev_hdd0/game où RPCS3 l'installe.
    dossier: str
    drm: int
    type_de_contenu: int
    octets: int
    #: Les drapeaux de la métadonnée 3: PATCH pour une mise à jour.
    drapeaux: int = 0


class Installe(NamedTuple):
    """Un paquet que l'outil a installé dans le dossier du titre, à son rang (`historique`)."""

    ordre: int
    paquet: Paquet
    sha256: str
    #: La version que RPCS3 a annoncée (« Successfully installed ... version=01.33 »).
    version: str
    controle_de_version: bool


class Recu(NamedTuple):
    """Ce que la salle lit du reçu: ses contenus, et l'historique du dossier du titre."""

    contenus: list[Contenu]
    #: Chaque paquet installé dans le dossier du titre, dans l'ordre, s'il couvre chaque
    #: entrée du reçu qui y va; None sinon (un reçu d'avant l'historique, Black Ops II en
    #: production, ou un historique qui en oublie une).
    historique: tuple[Installe, ...] | None
    #: Le reçu a au moins une entrée dans le dossier du titre.
    au_titre: bool


#: Un historique tient les 63 paquets de LittleBigPlanet 2 au dossier du titre (32 mises à
#: jour et 31 contenus) et les 41 de LittleBigPlanet 3; 1 024 en laissent de la marge.
HISTORIQUE_MAX = 1024
SHA256 = re.compile(r"[0-9a-f]{64}")
#: La version que RPCS3 annonce d'un paquet: « 01.33 », « 01.00 ».
VERSION_ANNONCEE = re.compile(r"[0-9A-Za-z._-]{0,16}")


def lire_historique(brut: object, titre: str, refus) -> tuple[Installe, ...] | None:
    """L'historique du reçu, vérifié entrée par entrée, ou None s'il n'y en a pas.

    Écrit par l'outil des contenus depuis le 5 décembre 2026 au soir, en plus des clés que
    lit une salle d'avant: un reçu de format 1 sans lui se lit toujours. Hors forme, il
    refuse la salle, comme le reste du reçu.
    """
    if brut is None:
        return None
    if not isinstance(brut, list) or len(brut) > HISTORIQUE_MAX:
        raise refus(f"history is not a list of at most {HISTORIQUE_MAX} packages")
    permis = titres_permis(titre)
    lus = []
    for rang, entree in enumerate(brut, start=1):
        entree = entree if isinstance(entree, dict) else {}
        cid, chemin, somme = entree.get("content_id"), entree.get("paquet"), entree.get("sha256")
        forme = CONTENT_ID.fullmatch(cid) if isinstance(cid, str) else None
        nombres = [entree.get(cle) for cle in ("drm", "type_de_contenu", "octets", "drapeaux")]
        if entree.get("ordre") != rang:
            raise refus(f"history entry {rang} is not at its rank")
        if forme is None or forme.group(1) not in permis:
            raise refus(f"history entry {rang}: {cid!r} is not a content of {titre}")
        if entree.get("dossier") != titre:
            raise refus(f"history entry {rang} was not installed into {titre}")
        if not (
            isinstance(chemin, str)
            and Path(chemin).is_absolute()
            and ":" not in chemin
            and "," not in chemin
        ):
            raise refus(f"history entry {rang}: package path {chemin!r} cannot be mounted")
        if not isinstance(somme, str) or not SHA256.fullmatch(somme):
            raise refus(f"history entry {rang}: {somme!r} is not a SHA-256")
        version = entree.get("version")
        if not isinstance(version, str) or not VERSION_ANNONCEE.fullmatch(version):
            raise refus(f"history entry {rang}: version {version!r}")
        if any(type(n) is not int or n < 0 for n in nombres):
            raise refus(f"history entry {rang}: DRM, type, size and flags are not numbers")
        if type(entree.get("controle_de_version")) is not bool:
            raise refus(f"history entry {rang}: controle_de_version is not true or false")
        drm, type_de_contenu, octets, drapeaux = nombres
        paquet = Paquet(
            Path(chemin), cid, forme.group(1), titre, drm, type_de_contenu, octets, drapeaux
        )
        lus.append(Installe(rang, paquet, somme, version, entree["controle_de_version"]))
    return tuple(lus)


def lire_le_recu(partage: Path, titre: str) -> Recu:
    """Les contenus que le reçu du partage nomme et l'historique du dossier du titre,
    un reçu vide sans reçu, ou un refus.

    Le partage n'est pas créé ici: une lecture, faite avant toute écriture. Un
    partage qui serait un lien se lit comme absent; `partager` le refuse ensuite.
    """
    racine = ouvrir_dossier(partage)
    if racine is None:
        return Recu([], None, False)
    lieu = partage / RECU
    try:
        octets = lire_sans_lien(racine, RECU, RECU_MAX, lieu)
    except FileNotFoundError:
        return Recu([], None, False)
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
    contenus, au_titre = [], []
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
        if dossier == titre:
            au_titre.append((cid, entree.get("sha256")))
    historique = lire_historique(brut.get("historique"), titre, refus)
    if historique is not None:
        faits = {(installe.paquet.content_id, installe.sha256) for installe in historique}
        if not all(paire in faits for paire in au_titre):
            historique = None
    return Recu(contenus, historique, bool(au_titre))


def lire_recu(partage: Path, titre: str) -> list[Contenu]:
    """Les contenus que le reçu du partage nomme, [] sans reçu, ou un refus."""
    return lire_le_recu(partage, titre).contenus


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


def dire_les_contenus(
    contenus: list[Contenu], partage: Partage, licences: dict, vus_en_copie: Collection[str] = ()
) -> None:
    """Une ligne pour le journal du worker, s'il y a un reçu ou une licence.

    `vus_en_copie`: le dossier du titre, quand la salle privée a sa copie à jour (tout ce
    que l'outil y a installé y est aussi).
    """
    if not contenus and not licences:
        return
    dossiers = list(dict.fromkeys(contenu.dossier for contenu in contenus))
    ligne = {
        "contenus_rpcs3": [contenu.content_id for contenu in contenus],
        "dossiers": dossiers,
        # Chaque dossier du reçu est vu: la salle qui écrit monte tout dev_hdd0/game,
        # les autres ne voient que ce qu'elles relient, et ce que leur copie tient.
        "vus": partage.mode == "ecriture"
        or set(dossiers) <= set(partage.relies) | set(vus_en_copie),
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


# --- Installer un paquet par RPCS3 (l'outil des contenus, et la salle privée) ---------------

#: Le dossier de travail de RPCS3, refait pour chaque paquet: sa configuration, son
#: journal. À la racine du partage pour l'outil, dans COPIE_PRIVEE pour une salle.
TRAVAIL = "installation"
#: Les journaux de RPCS3 des paquets installés, gardés à côté du reçu.
JOURNAUX = "journaux-contenus"
#: Là où le conteneur voit le dossier de travail et le paquet.
RUN_DATA = "/run-data"
PAQUET = "/paquet/paquet.pkg"
#: Le journal de RPCS3 dans le dossier de travail: $XDG_CACHE_HOME/rpcs3/RPCS3.log.
JOURNAL = ("home", ".cache", "rpcs3", "RPCS3.log")
JOURNAL_MAX = 64 << 20
#: L'étiquette du conteneur d'installation, sa valeur le dossier qu'il écrit.
ETIQUETTE = "nel3ab.contenus-ps3"
#: Le poids processeur du conteneur (cgroup cpu.weight d'environ 5 sur 100): une
#: installation cède la place à une partie, à Jellyfin ou à un labo qui mesure. Le même
#: pour la salle privée, que sa personne attend: une partie qui tourne dans une autre
#: salle passe avant, un accroc y coûte plus que quelques secondes d'attente ici.
POIDS = "128"
#: Le drapeau d'une mise à jour dans la métadonnée 3 (`PKG_FLAG_PATCH`, unpkg.h:88).
PATCH = 0x10
#: Un PARAM.SFO tient en quelques centaines d'octets; 64 Kio le bornent.
SFO_MAX = 64 << 10
#: Sortie 0, ou 127: le plantage de RPCS3 0.0.44-20683 au démontage après
#: --installpkg, mesuré au labo le 4 décembre 2026 (moteurs/rpcs3/contenus.py).
FINS_CONNUES = (0, 127)
SUCCES = re.compile(
    r"^·S [0-9:.]+ GUI: Successfully installed /paquet/paquet\.pkg "
    r"\(title_id=(?P<titre>[^,]*), title=(?P<nom>.*?), version=(?P<version>[^)\n]*)\)\.$",
    re.MULTILINE | re.DOTALL,
)
ERREUR = re.compile(r"^·[EF] .*$", re.MULTILINE)
VERSION = re.compile(r"^\ufeff?RPCS3 v(\S+)")
HEURE = "%Y-%m-%dT%H:%M:%SZ"


class InstallationRateeError(RuntimeError):
    """RPCS3 n'a pas installé un paquet; ceux d'avant restent installés."""


def executer(argv: list[str], delai: float | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603 -- programme fixe, tableau d'arguments, aucun shell
        argv, capture_output=True, text=True, check=False, timeout=delai
    )


def version_du_dossier(racine: Path, *parties: str) -> str | None:
    """L'APP_VER du PARAM.SFO de `racine/parties`: None sans PARAM.SFO, "" quand il n'en
    porte pas (celui d'un contenu). Lu sans suivre de lien."""
    fd = ouvrir_dossier(racine, *parties)
    if fd is None:
        return None
    try:
        octets = lire_sans_lien(fd, "PARAM.SFO", SFO_MAX, racine.joinpath(*parties, "PARAM.SFO"))
    except FileNotFoundError:
        return None
    finally:
        os.close(fd)
    try:
        lu = disque.psf(octets).get("APP_VER")
    except disque.DisqueInvalideError:
        lu = None
    return lu if isinstance(lu, str) else ""


def refaire_le_travail(racine: Path) -> Path:
    """Le dossier de travail de RPCS3, vidé de ce qu'une installation coupée a laissé.

    `shutil.rmtree` ne suit aucun lien sous Linux (`avoids_symlink_attacks`), et
    un lien à la place du dossier lui-même est refusé avant.
    """
    sans_lien(racine, TRAVAIL)
    if (racine / TRAVAIL).exists():
        shutil.rmtree(racine / TRAVAIL)
    # Le point de montage du jeu, créé par l'hôte: Docker le créerait sinon sous
    # root, et RPCS3 ne pourrait plus écrire le reste de dev_hdd0.
    creer_sans_lien(racine, TRAVAIL, *PARTAGES["game"])
    return racine / TRAVAIL


def commande_d_installation(
    config: dict,
    executable: str,
    travail: Path,
    jeu: Path,
    paquet: Paquet,
    nom: str,
    etiquettes: Sequence[str],
) -> list[str]:
    """Le conteneur d'un paquet, bâti comme celui d'une salle sans manette ni carte:
    l'image et le moteur de la configuration, aucun réseau, aucune capacité, le compte
    de l'hôte, le dev_hdd0/game à écrire et le paquet en lecture seule. `--headless`:
    `--no-gui` refuse d'installer (rpcs3.cpp:1146-1189).

    Sans `--rm`: l'appelant le retire lui-même (`docker rm --force`, dans un `finally`). Un
    conteneur que la mort de son adaptateur laisse sous dockerd est un orphelin de la salle,
    que son départ suivant arrête puis retire (`stop_orphans`, ADR D55); avec `--rm`, il
    disparaîtrait à son `docker stop`, et le `docker rm` qui suit ferait échouer ce départ
    (Docker 29.3, revue du 5 décembre 2026)."""
    return [
        "docker",
        "run",
        "--name",
        nom,
        *(valeur for etiquette in etiquettes for valeur in ("--label", etiquette)),
        "--network",
        "none",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=512",
        f"--cpu-shares={POIDS}",
        "--user",
        f"{os.getuid()}:{os.getgid()}",
        "-e",
        f"HOME={RUN_DATA}/home",
        "-e",
        f"XDG_CONFIG_HOME={RUN_DATA}/home/.config",
        "-e",
        f"XDG_CACHE_HOME={RUN_DATA}/home/.cache",
        "-v",
        f"{Path(config['engine']).resolve()}:/emulator:ro",
        "-v",
        f"{travail}:{RUN_DATA}",
        "-v",
        f"{jeu}:{dans_le_conteneur(PARTAGES['game'])}",
        "-v",
        f"{paquet.chemin}:{PAQUET}:ro",
        config["image"],
        f"/emulator/{executable}",
        "--headless",
        "--installpkg",
        PAQUET,
    ]


def garder_le_journal(racine: Path, maintenant: str, content_id: str, texte: str) -> str:
    """Le journal de RPCS3 d'un paquet, gardé sous un nom neuf, relatif à `racine`.

    `<heure>-<content ID>.log`, puis `-2`, `-3`... si ce nom est pris: les 32 mises à
    jour de LittleBigPlanet 2 portent un seul content ID, et celles installées dans la
    même seconde s'écrasaient (27 journaux gardés sur 32 au labo maj-lbp). Jamais
    d'écrasement, aucun lien suivi.
    """
    base = f"{maintenant.replace(':', '-')}-{content_id}"
    sans_lien(racine, JOURNAUX)
    for rang in range(1, 1001):
        nom = f"{base}.log" if rang == 1 else f"{base}-{rang}.log"
        try:
            with ouvrir_sans_lien(racine, JOURNAUX, nom, neuf=True) as copie:
                copie.write(texte)
        except FileExistsError:
            continue
        return f"{JOURNAUX}/{nom}"
    raise InstallationRateeError(f"{racine / JOURNAUX}: 1000 journaux de {content_id} à {base}")


def installer_un_paquet(
    config: dict,
    executable: str,
    racine: Path,
    jeu: tuple[Path, tuple[str, ...]],
    paquet: Paquet,
    lancer: Callable[..., subprocess.CompletedProcess],
    nom: str,
    etiquettes: Sequence[str],
    delai: float,
) -> tuple[dict, str]:
    """Un paquet dans son conteneur, puis son entrée de reçu, ou InstallationRateeError.

    `racine` tient le dossier de travail et les journaux; `jeu` est le dev_hdd0/game à
    écrire (une base et ses parties, ouvertes sans suivre de lien). La ligne
    « Successfully installed » d'un journal neuf décide, avec une sortie 0 ou 127
    (moteurs/rpcs3/contenus.py). Le conteneur est retiré quoi qu'il arrive: un client
    docker coupé le laisse sous dockerd (ADR D55).
    """
    travail = refaire_le_travail(racine)
    base, parties = jeu
    debut = time.monotonic()
    try:
        fini = lancer(
            commande_d_installation(
                config, executable, travail, base.joinpath(*parties), paquet, nom, etiquettes
            ),
            delai,
        )
    except subprocess.TimeoutExpired:
        raise InstallationRateeError(
            f"{paquet.chemin.name}: RPCS3 n'a pas fini en {delai} s, conteneur arrêté"
        ) from None
    finally:
        lancer(["docker", "rm", "--force", nom])
    secondes = round(time.monotonic() - debut, 1)
    fd = ouvrir_dossier(travail, *JOURNAL[:-1])
    texte = ""
    if fd is not None:
        try:
            texte = lire_sans_lien(fd, JOURNAL[-1], JOURNAL_MAX, travail.joinpath(*JOURNAL)).decode(
                "utf-8", "replace"
            )
        except FileNotFoundError:
            pass
        finally:
            os.close(fd)
    succes = SUCCES.search(texte)
    if succes is None or fini.returncode not in FINS_CONNUES:
        erreurs = [ligne.strip() for ligne in ERREUR.findall(texte)][:4]
        raise InstallationRateeError(
            f"{paquet.chemin.name} ({paquet.content_id}): RPCS3 ne l'a pas installé, "
            f"sortie {fini.returncode}, "
            + ("; ".join(erreurs) if erreurs else "aucune erreur dans son journal")
        )
    installe = ouvrir_dossier(base, *parties, paquet.dossier)
    if installe is None:
        raise InstallationRateeError(
            f"{paquet.chemin.name}: RPCS3 dit l'avoir installé, mais game/{paquet.dossier} "
            "n'est pas un dossier"
        )
    os.close(installe)
    version = VERSION.match(texte)
    maintenant = time.strftime(HEURE, time.gmtime())
    garde = garder_le_journal(racine, maintenant, paquet.content_id, texte)
    shutil.rmtree(travail)
    entree = {
        "content_id": paquet.content_id,
        "dossier": paquet.dossier,
        "drm": paquet.drm,
        "type_de_contenu": paquet.type_de_contenu,
        "paquet": paquet.chemin.name,
        "octets": paquet.octets,
        "sha256": "",
        "title_id": succes.group("titre"),
        "version": succes.group("version"),
        "rpcs3": version.group(1) if version else None,
        "sortie": fini.returncode,
        "secondes": secondes,
        "ligne": succes.group(0).removeprefix("·S ").split(" ", 1)[1],
        "installe_le": maintenant,
        "journal": garde,
    }
    return entree, texte


def empreinte(chemin: Path) -> str:
    somme = hashlib.sha256()
    with chemin.open("rb") as fichier:
        while bloc := fichier.read(1 << 20):
            somme.update(bloc)
    return somme.hexdigest()


# --- La copie privée (ADR D76 amendé, 5 décembre 2026 au soir) -------------------------------

#: Ce que la salle privée garde de ce qu'elle installe dans son emplacement: son reçu, le
#: dossier de travail de RPCS3 et ses journaux. Sous home/.cache, que la copie chiffrée
#: exclut (tools/abri.sh: `**/.cache`): tout s'y refait depuis les paquets du propriétaire.
COPIE_PRIVEE = ("home", ".cache", "contenus-prives")
RECU_PRIVE = "recu.json"
#: Le délai d'un paquet dans une salle. Au labo maj-lbp (5 décembre 2026), chaque titre
#: entier s'est installé en 3,5 s (LittleBigPlanet), 53 s (LittleBigPlanet 2, 63 paquets)
#: et 40 s (LittleBigPlanet 3, 41 paquets, dont la 01.01 de 4,7 Go); 300 s pour un seul
#: paquet, c'est plus de cinq fois le plus long de ces titres entiers.
DELAI_EN_SALLE_S = 300
#: La raison d'une salle privée qui joue sans les paquets du dossier du titre: un titre de
#: SANS_INSTALLATION seulement (Black Ops II), les autres refusent.
SANS_HISTORIQUE = (
    "le reçu n'a pas l'historique complet des paquets installés dans le dossier du titre "
    "(écrit par l'outil depuis le 5 décembre 2026 au soir): la salle privée joue sans eux, "
    "comme avant"
)


class Copie(NamedTuple):
    """Ce que la salle privée a fait de sa copie du dossier du titre."""

    #: Les content ID installés à ce départ, dans l'ordre.
    installes: tuple[str, ...]
    #: Les paquets de l'historique que la copie avait déjà.
    deja_la: int
    paquets: int
    secondes: float
    #: Pourquoi la copie n'est pas faite; None quand elle est à jour.
    raison: str | None = None
    #: Pourquoi la copie a été refaite depuis le premier paquet; None sinon.
    reprise: str | None = None


class RecuPrive(NamedTuple):
    """Ce que le reçu privé dit de la copie de l'emplacement."""

    #: (content ID, empreinte) de chaque paquet qu'elle tient, dans l'ordre.
    faits: list[tuple[str, str]]
    #: Le rang du paquet dont le conteneur est parti sans que son installation soit
    #: inscrite: la copie peut en tenir une partie. None sinon.
    en_cours: int | None = None


def lire_recu_prive(slot: Path, titre: str) -> RecuPrive:
    """Ce que la copie de l'emplacement tient déjà, dans l'ordre, et le rang d'un paquet
    dont l'installation n'a pas été inscrite; vide sans reçu privé. Hors forme: un refus
    qui dit quoi retirer."""
    fd = ouvrir_dossier(slot, *COPIE_PRIVEE)
    if fd is None:
        return RecuPrive([])
    lieu = slot.joinpath(*COPIE_PRIVEE, RECU_PRIVE)
    try:
        octets = lire_sans_lien(fd, RECU_PRIVE, RECU_MAX, lieu)
    except FileNotFoundError:
        return RecuPrive([])
    finally:
        os.close(fd)
    try:
        brut = json.loads(octets)
    except ValueError:
        brut = None
    faits = brut.get("installes") if isinstance(brut, dict) else None
    en_cours = brut.get("en_cours") if isinstance(brut, dict) else None
    if (
        not isinstance(brut, dict)
        or brut.get("format") != 1
        or brut.get("titre") != titre
        or not isinstance(faits, list)
        or not all(
            isinstance(fait, dict)
            and fait.get("ordre") == rang
            and isinstance(fait.get("content_id"), str)
            and isinstance(fait.get("sha256"), str)
            for rang, fait in enumerate(faits, start=1)
        )
        or not (en_cours is None or (type(en_cours) is int and en_cours == len(faits) + 1))
    ):
        raise ValueError(
            f"PlayStation 3 private copy record {lieu} is not one of {titre}: remove it and "
            f"{slot.joinpath(*PARTAGES['game'], titre)}, the next start reinstalls them"
        )
    return RecuPrive([(fait["content_id"], fait["sha256"]) for fait in faits], en_cours)


def ecrire_recu_prive(
    slot: Path, titre: str, faits: list[dict], en_cours: int | None = None
) -> None:
    """Le reçu privé, en entier: `en_cours`, le rang du paquet dont le conteneur va partir,
    écrit AVANT lui et retiré par le reçu qui inscrit son installation."""
    ecrire_en_entier(
        dossier_sans_lien(slot, *COPIE_PRIVEE),
        RECU_PRIVE,
        json.dumps(
            {"format": 1, "titre": titre, "installes": faits, "en_cours": en_cours}, indent=1
        )
        + "\n",
    )


def verifier_le_paquet(installe: Installe, titre: str) -> None:
    """Le fichier que l'historique nomme est encore celui que l'outil a installé: même
    taille, même SHA-256. Sinon un refus qui le nomme, avant tout conteneur."""
    chemin = installe.paquet.chemin
    if not chemin.is_file():
        raise ValueError(
            f"PlayStation 3 private copy of {titre}: {chemin} is no longer there "
            f"(rank {installe.ordre} of the share's history)"
        )
    if chemin.stat().st_size != installe.paquet.octets or empreinte(chemin) != installe.sha256:
        raise ValueError(
            f"PlayStation 3 private copy of {titre}: {chemin} changed since the tool installed "
            f"it into the share (rank {installe.ordre}): reinstall it there with "
            "moteurs/rpcs3/contenus.py"
        )


def verifier_la_version_du_partage(
    partage: Path, titre: str, historique: tuple[Installe, ...]
) -> None:
    """Le dossier du titre du partage est à la version de la dernière mise à jour de son
    historique, ou un refus, avant tout conteneur.

    L'outil inscrit un paquet après que RPCS3 l'a installé: coupé entre les deux (Ctrl-C),
    il laisse le partage en avance sur son historique. Les salles qui écrivent joueraient
    alors une version que la copie privée n'aurait pas, et son journal la dirait à jour
    (revue du 5 décembre 2026). Les partages du labo maj-lbp gardaient l'APP_VER de leur
    dernière mise à jour après les parties de leurs salles (01.30, 01.33, 01.26, lus le
    5 décembre 2026). Sans mise à jour à version connue dans l'historique, ou sans
    PARAM.SFO au partage, rien à comparer.
    """
    majs = [installe for installe in historique if installe.paquet.drapeaux & PATCH]
    if not majs or not majs[-1].version:
        return
    lue = version_du_dossier(partage, "game", titre)
    if lue is not None and lue != majs[-1].version:
        raise ValueError(
            f"PlayStation 3 share of {titre} is at version {lue or 'unknown'}, and its "
            f"receipt's history ends at update {majs[-1].version}: a run of "
            "moteurs/rpcs3/contenus.py may have stopped between an install and its receipt. "
            "A private copy would play another version than the room that writes the share: "
            "rebuild the share's title folder with the tool (docs/playstation.md)"
        )


def copier_en_prive(
    contexte: Contexte, recu: Recu, lancer: Callable[..., subprocess.CompletedProcess] = executer
) -> Copie | None:
    """La copie à jour du dossier du titre, dans l'emplacement, pour une salle privée.

    Les paquets que l'outil a installés dans le dossier du titre du partage (mises à jour
    et contenus qui y vont) sont refaits, dans le même ordre et par le même conteneur, dans
    dev_hdd0/game de l'emplacement: la deuxième salle d'un titre joue la même version que
    la première, jamais le disque (labo maj-lbp, r4 et r14: le disque réécrit un profil de
    la 1.30 et RPCS3 tombe). Seulement ce qui manque: le reçu privé dit ce que la copie
    tient, dans l'ordre de l'historique, empreinte par empreinte. Il marque aussi, avant
    chaque conteneur, le rang du paquet en cours (`en_cours`), que le reçu suivant efface:
    un conteneur arrêté au milieu (sa borne, une salle tuée) laisse la marque, et la copie
    peut tenir une partie du paquet. Rien ne dit laquelle: l'APP_VER de la copie, que RPCS3
    écrit peut-être d'abord, ne prouve pas le reste (revue du 5 décembre 2026). Le départ
    suivant refait donc la copie depuis le premier paquet, après avoir retiré le dossier
    du titre de l'emplacement: tout s'y refait depuis les paquets du propriétaire, et le
    jeu y refait ce qu'il installe lui-même.

    None sans paquet au dossier du titre. Un reçu sans historique complet garde la salle
    d'avant (SANS_HISTORIQUE) pour un titre qui n'écrit rien dans dev_hdd0/game
    (SANS_INSTALLATION: Black Ops II en production), et refuse la salle pour tout autre:
    jouer sans ces paquets, c'est jouer la version d'avant (revue du 5 décembre 2026).
    Tout échec lève: la salle refuse plutôt que de jouer le disque.
    """
    serie, slot = contexte.titre.upper(), contexte.emplacement
    if not recu.au_titre:
        return None
    if recu.historique is None:
        if serie not in SANS_INSTALLATION:
            raise ValueError(
                f"PlayStation 3 receipt of {serie} holds packages in the title folder without "
                "their complete history (written by moteurs/rpcs3/contenus.py since 2026-12-05 "
                "evening): a private room would play the version before them, the crash of "
                "the maj-lbp lab; rebuild the share's title folder with the tool"
            )
        return Copie((), 0, 0, 0.0, SANS_HISTORIQUE)
    historique = recu.historique
    verifier_la_version_du_partage(slot.parent / PARTAGE, serie, historique)
    debut = time.monotonic()
    sans_lien(slot, *PARTAGES["game"], serie)
    faits, en_cours = lire_recu_prive(slot, serie)
    copie = ouvrir_dossier(slot, *PARTAGES["game"], serie)
    if copie is None:
        # Le dossier du titre est parti (retiré à la main): le reçu privé ne dit plus rien,
        # et il le dit tout de suite. Gardé jusqu'au premier paquet réussi, il ferait croire
        # la copie complète au départ suivant si celui-ci échouait après que RPCS3 a recréé
        # le dossier (revue du 5 décembre 2026).
        if faits or en_cours is not None:
            ecrire_recu_prive(slot, serie, [])
        faits, en_cours = [], None
    else:
        os.close(copie)
    for rang, (fait, installe) in enumerate(zip(faits, historique, strict=False), start=1):
        if fait != (installe.paquet.content_id, installe.sha256):
            raise ValueError(
                f"PlayStation 3 private copy of {serie} in {slot} does not follow the share's "
                f"history at rank {rang}: remove {slot.joinpath(*COPIE_PRIVEE)} and "
                f"{slot.joinpath(*PARTAGES['game'], serie)}, the next start reinstalls them"
            )
    if len(faits) > len(historique):
        raise ValueError(
            f"PlayStation 3 private copy of {serie} in {slot} holds {len(faits)} packages, "
            f"the share's history {len(historique)}: remove {slot.joinpath(*COPIE_PRIVEE)} and "
            f"{slot.joinpath(*PARTAGES['game'], serie)}, the next start reinstalls them"
        )
    reprise = None
    if en_cours is not None:
        reprise = (
            f"l'installation du paquet de rang {en_cours} a été coupée: la copie est refaite "
            "depuis le premier"
        )
        faits = []
    manquants = historique[len(faits) :]
    for installe in manquants:
        verifier_le_paquet(installe, serie)
    inscrits = [
        {"ordre": rang, "content_id": cid, "sha256": somme}
        for rang, (cid, somme) in enumerate(faits, start=1)
    ]
    installes = []
    if manquants:
        racine = creer_sans_lien(slot, *COPIE_PRIVEE)
        executable = contexte.fiche.executable
        cle = hashlib.sha256(slot.name.encode()).hexdigest()[:12]
        nom = f"nel3ab-contenus-ps3-{serie.lower()}-{cle}"
        etiquettes = [f"{ETIQUETTE}={slot}", f"{ROOM_LABEL}={contexte.pads.parent}"]
        # Un conteneur de cet emplacement laissé par une salle tuée: celle-ci tient le
        # verrou de l'emplacement, il n'est à personne d'autre (ADR D55).
        lancer(["docker", "rm", "--force", nom])
        if reprise is not None:
            # Plus rien n'écrit la copie: elle part en entier, sans suivre de lien.
            titre = sans_lien(slot, *PARTAGES["game"], serie)
            if titre.is_dir():
                shutil.rmtree(titre)
            ecrire_recu_prive(slot, serie, [])
        for installe in manquants:
            paquet = installe.paquet
            ecrire_recu_prive(slot, serie, inscrits, en_cours=installe.ordre)
            entree, _texte = installer_un_paquet(
                contexte.config,
                executable,
                racine,
                (slot, PARTAGES["game"]),
                paquet,
                lancer,
                nom,
                etiquettes,
                DELAI_EN_SALLE_S,
            )
            installes.append(paquet.content_id)
            inscrits.append(
                {
                    "ordre": installe.ordre,
                    "content_id": paquet.content_id,
                    "sha256": installe.sha256,
                    **{champ: entree[champ] for champ in ("version", "installe_le", "journal")},
                }
            )
            ecrire_recu_prive(slot, serie, inscrits)
    return Copie(
        tuple(installes),
        len(historique) - len(installes),
        len(historique),
        round(time.monotonic() - debut, 1),
        reprise=reprise,
    )


def dire_la_copie(copie: Copie | None, refus: Exception | None = None) -> None:
    """Une ligne pour le journal du worker, si le reçu a des paquets au dossier du titre."""
    if refus is not None:
        ligne = {"copie_privee_rpcs3": None, "refus": str(refus)}
    elif copie is None:
        return
    elif copie.raison is not None:
        ligne = {"copie_privee_rpcs3": None, "raison": copie.raison}
    else:
        ligne = {
            "copie_privee_rpcs3": list(copie.installes),
            "deja_la": copie.deja_la,
            "paquets": copie.paquets,
            "secondes": copie.secondes,
            "raison": None,
            "reprise": copie.reprise,
        }
    sys.stderr.write(json.dumps(ligne, ensure_ascii=False) + "\n")
    sys.stderr.flush()


def preparer(contexte: Contexte) -> EngineLaunch | Callable[[], EngineLaunch]:
    """Tous les contrôles, puis toutes les écritures, avant la première copie.

    Le plan de la salle qui écrit est différé (`PretPuis`): `serve` l'appelle juste avant
    ses conteneurs, et il prête alors au partage les dossiers de la personne, après avoir
    écrit le registre, même sans dossier à prêter.
    """
    config, rom, slot = contexte.config, contexte.rom, contexte.emplacement
    verifier_disque(rom, contexte.titre, contexte.console.extensions)
    if not (Path(config["engine"]) / contexte.fiche.executable).is_file():
        raise ValueError("PlayStation 3 engine must be an extracted RPCS3 AppImage")
    source = firmware(config)
    # Le titre du disque: verifier_disque l'a lu dans PARAM.SFO, égal à celui-ci.
    serie = contexte.titre.upper()
    reglages = reglages_du_jeu(serie, lire_base())
    recu = lire_le_recu(slot.parent / PARTAGE, serie)
    contenus = recu.contenus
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
    dire_les_prets_rendus(partage.retour, slot)
    dire_les_personnels(partage.personnels)
    copie = None
    if partage.mode == "prive":
        try:
            copie = copier_en_prive(contexte, recu)
        except (OSError, RuntimeError, ValueError) as refus:
            dire_la_copie(None, refus)
            if isinstance(refus, InstallationRateeError):
                raise RuntimeError(
                    f"PlayStation 3 private copy of {serie} refused, the room does not play "
                    f"the disc instead: {refus}"
                ) from refus
            raise
        dire_la_copie(copie)
    a_jour = copie is not None and copie.raison is None
    dire_les_contenus(contenus, partage, licences, (serie,) if a_jour else ())
    command = [
        "bash",
        "/playstation/rpcs3.sh",
        "--no-gui",
        "--fullscreen",
        "--input-config",
        "salle",
        jeu_dans_le_conteneur(rom),
    ]
    plan = EngineLaunch(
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
    if partage.personnels is not None:
        # Toute partie de la salle qui écrit a son registre, même sans dossier à prêter: une
        # salle tuée ne perd pas ce que le jeu y crée, et le preneur suivant sait qu'un
        # moteur peut encore y écrire (`arreter_les_orphelins`).
        return PretPuis(slot, slot.parent / PARTAGE, partage.personnels.prets, plan)
    return plan


def backup(slot: Path) -> Path | None:
    """Copie dev_hdd0/home (les sauvegardes des joueurs) et les dossiers d'une personne
    de dev_hdd0/game, avant et après la partie.

    Les sauvegardes de Naruto vont dans savedata/BLES01764-NARUTO_STORM3-, le
    titre de la famille et pas celui du disque (BLES01951): tout dev_hdd0/home
    est donc copié, sans filtre par titre. De dev_hdd0/game, seuls les dossiers
    d'une personne (DOSSIER_D_UN_JOUEUR, sous `game/` dans la copie): le reste
    est l'installation du jeu, une copie privée ou un contenu, qui se refont.

    Le socle l'appelle avant le conteneur et après son `docker stop`, jamais pendant.
    Si la salle écrit le partage, ce qu'elle y a prêté et ce que la partie y a créé
    reviennent d'abord à l'emplacement (`rendre_les_prets`): la copie d'après les tient.
    Avant la partie, rien n'est encore prêté ni écrit au registre (`PretPuis`): la copie
    d'avant prend les dossiers dans l'emplacement.
    """
    if slot in ECRIVAINS:
        dire_les_prets_rendus(rendre_les_prets(slot.parent / PARTAGE), slot)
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
