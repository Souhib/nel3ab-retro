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
- `lbp` (facultatif): le nom d'un fichier du dossier `lbp/` à côté de ps3.json,
  qui dit le réseau, le porteur, RPCN, le correctif, les modèles de profil et
  les comptes de l'atelier LittleBigPlanet (ADR D81, voir L'ATELIER
  LITTLEBIGPLANET). Sans cette clé, les trois LittleBigPlanet partent hors ligne,
  comme avant.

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
- lit, pour les trois LittleBigPlanet (`LECTEUR_C`), le partage dans la
  disposition C (voir LA DISPOSITION C), si l'emplacement n'a pas sa propre
  installation du titre et que le partage tient la marque de l'installation du
  jeu, à jour et fusionnée;
- se joue en privé, comme avant le partage, si l'installation n'est pas achevée,
  si le titre n'a pas de marque connue, ou si l'emplacement a sa propre
  installation. Elle relie alors les dossiers du reçu hors de celui du titre
  (voir LES CONTENUS D'UN TITRE).

Elle dit au journal du worker son mode et sa raison (`partage_rpcs3`). Avant de lire quoi
que ce soit du partage, elle prend le verrou des lecteurs (`lecteurs.lock`) en partage, et le
tient jusqu'à l'arrêt de ses conteneurs: l'outil des contenus, qui tient aussi
`ecrivain.lock`, le prend seul pour tout son passage. Une salle qui arrive pendant l'outil
refuse, au lieu de lire un dossier du titre que RPCS3 réécrit en place, et l'outil refuse tant
qu'une salle lit, même préparée sans conteneur encore (revue du 5 décembre 2026, la nuit).

LA DISPOSITION C (ADR D77, décision du propriétaire du 5 décembre 2026, la nuit:
« Fait le C directement tant qu'on y est »). LittleBigPlanet n'est ni Naruto, ni
Black Ops II, ni SSX: le profil d'une personne vit dans dev_hdd0/game
(<titre>_USER1), et le jeu réécrit USRDIR/output/dl à chaque départ. Le dossier du
titre ne peut donc pas être fait de liens vers le partage en lecture seule. Pour la
deuxième salle d'un LittleBigPlanet pendant qu'une autre écrit le partage, l'ordre
du propriétaire:

1. un emplacement qui a déjà sa propre installation du titre (la copie privée, ou
   le disque d'une partie d'avant: aucun lien de la disposition C) la garde et
   joue sa copie privée, que celle-ci met à jour. Rien ne la retire ni ne la
   déplace;
2. sinon, si le partage tient la marque (`marque_c`: USRDIR/hash.dat, que seul le
   jeu écrit, et des mises à jour fusionnées) et que les dossiers du reçu se
   relient: la disposition C;
3. sinon (le jeu n'a pas encore installé ses données au partage, ou une mise à
   jour de l'outil attend la partie d'un écrivain): la copie privée, après avoir
   défait la disposition C d'hier (`defaire_les_lectures`).

La disposition C, refaite à chaque départ (`disposer_c`): le dossier du titre de
l'emplacement est un vrai dossier, un lien par entrée du dossier du titre du
partage, sauf USRDIR; USRDIR est un vrai dossier, un lien par entrée, sauf
USRDIR/output, un vrai dossier privé, et USRDIR/EBOOT.BIN, une copie; output relie
les brg_patch.* du partage et reçoit dl, copié creux, s'il ne l'a pas. Le
PARAM.SFO que RPCS3 réécrit dans l'emplacement redevient un lien à chaque départ.
Le jeu écrit dans output et dans <titre>_USER1, les deux dans l'emplacement: le
renommage de LittleBigPlanet 3 à 2:02 reste dans un seul montage. Les caches sont
ceux de l'emplacement, comme pour toute salle qui lit; les licences, celles du
titre et du reçu, comme toujours. Un dossier qui mêle la disposition C et ce
qu'elle ne fait jamais refuse la salle (`essayer_c`). La ligne
`disposition_c_rpcs3` du journal dit ce qui est fait, défait ou refusé.

Prouvé au labo lbp-lecteur (5 décembre 2026) sur un prototype, pas sur ce code:
dix salles sans ligne fatale, les trois titres, à côté d'un écrivain ou seules.
Le coût d'un emplacement neuf: 151 Mo (LittleBigPlanet), 1,30 Go dont 1,12 Go de
NPEA00243 que RPCS3 installe depuis le disque (LittleBigPlanet 2), 159 Mo
(LittleBigPlanet 3), contre 0,56, 5,3 et 8 Go pour la copie privée.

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
import ipaddress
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
from moteurs.socle.elagage import elaguer
from moteurs.socle.emplacement import (
    REFUS,
    descendre,
    dossier_sans_lien,
    ouvrir_sans_lien,
    personne,
    sans_lien,
)
from moteurs.socle.emplacement import valide as emplacement_valide
from moteurs.socle.lancement import (
    DEPOT,
    ETIQUETTE_COMPTE,
    IMAGE_PAR_EMPREINTE,
    NOM_DE_RESEAU,
    ROOM_LABEL,
    ROOM_LOCK,
    EngineLaunch,
    Porteur,
    captures_s,
    engine_environment,
    etat_du_reseau,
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
#: Le verrou des salles qui lisent le partage, à sa racine, à côté de VERROU. Chaque salle qui
#: ne l'écrit pas le tient en partage (LOCK_SH), de sa préparation à l'arrêt de ses conteneurs
#: (`contexte.tenus`); l'outil des contenus le prend seul (LOCK_EX), après VERROU, pour tout son
#: passage. L'outil tient le même VERROU qu'une salle qui écrit: une salle qui arrivait pendant
#: son passage lisait un dossier du titre que RPCS3 réécrit en place, et l'outil, qui ne
#: regarde les conteneurs qu'une fois, ne voyait pas une salle préparée dont le conteneur
#: n'avait pas encore démarré (revue du 5 décembre 2026, la nuit).
LECTEURS = "lecteurs.lock"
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
#: de catégorie GD: PARAM.SFO n'y prouve plus l'installation du jeu. Depuis le
#: 5 décembre 2026 la nuit, ils ont leur propre marque et leur propre lecture, la
#: disposition C (`marque_c`, LECTEUR_C, ADR D77); sans elle, ils se jouent en privé,
#: avec les dossiers du reçu hors de celui du titre (`partager`).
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
#: Les raisons d'une salle d'un titre de LECTEUR_C qui lit dans la disposition C, et de
#: celle qui ne la prend pas (ADR D77).
LU_EN_C = (
    "une autre salle écrit le partage: son installation à jour est lue dans la "
    "disposition C, USRDIR/output privé et USRDIR/EBOOT.BIN copié"
)
SANS_C = "une autre salle écrit le partage et la disposition C n'est pas prise: "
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

#: LA DISPOSITION C (ADR D77, décision du propriétaire du 5 décembre 2026, la nuit: « Fait le
#: C directement tant qu'on y est »). Les titres dont une salle qui arrive pendant la partie
#: d'une autre lit le partage dans la disposition C: les trois LittleBigPlanet du
#: propriétaire, les seuls que le labo lbp-lecteur a joués ainsi (dix salles sans ligne
#: fatale, 5 décembre 2026). Pour tout autre titre, rien ne change.
LECTEUR_C = frozenset({"BCES00611", "BCES00850", "BCES01663"})
#: Le dossier de USRDIR que la disposition C garde privé, dans l'emplacement. Le jeu y ouvre
#: output/dl en création et écriture à chaque départ, et LittleBigPlanet 3 à jour y écrit
#: output/playfartbuild_* puis le renomme vers <titre>_USER1, dans le même montage (salles c7
#: et c13). Relié en lecture seule, la partie meurt à l'ouverture de dl (« unknown error Read
#: only », salle c12).
PRIVE_C = "output"
#: Ce que USRDIR reçoit en COPIE, jamais en lien: RPCS3 résout les liens du chemin de
#: l'exécutable (resolve_path, System.cpp:1681 et 2667-2692 de la 26c0f450). Relié vers
#: /partage-rpcs3, le jeu n'est plus dans dev_hdd0/game: RPCS3 prend le disque pour dossier
#: du jeu, cellGamePatchCheck lit le PARAM.SFO du disque, et LittleBigPlanet 3 se croit en
#: 01.00 et refait sa fusion dans patches, en lecture seule: arrêt fatal (salles c4 et c5).
EBOOT = "EBOOT.BIN"
#: Les EBOOT.BIN des trois partages du labo font 4,2 à 7,0 Mo (5 décembre 2026).
EBOOT_MAX = 64 << 20
#: Le début d'un exécutable signé de la PS3 (SELF): les EBOOT.BIN des trois partages des labos
#: maj-lbp et lbp-lecteur commencent ainsi (lus le 5 décembre 2026, la nuit). Un fichier vide
#: ou coupé avant son en-tête n'est pas copié (revue de la même nuit).
EN_TETE_SELF = b"SCE\x00"
#: Ce que les paquets de mise à jour posent dans USRDIR/output, relié dans le output privé:
#: brg_patch.map, et brg_patch.map.csv pour LittleBigPlanet 3 (partages du labo).
RELIES_DANS_OUTPUT = re.compile(r"brg_patch\.[A-Za-z0-9_.]{1,32}")
#: Ce que le output privé reçoit du partage quand il ne l'a pas, copié creux: output/dl, que
#: le jeu ouvre en écriture à chaque départ (100 Mio, des zéros sauf 80 Kio pour
#: LittleBigPlanet 3, dans les partages du labo). Toutes les salles C du labo l'avaient;
#: qu'il soit nécessaire n'est pas prouvé (c2, sans lui, a créé le sien).
SEME = "dl"
SEME_MAX = 256 << 20
#: Le nom d'une copie de la disposition C pendant qu'elle s'écrit, renommé par-dessus quand
#: elle est entière: une salle tuée au milieu ne laisse jamais un EBOOT.BIN coupé.
PROVISOIRE_C = ".{}.c-partiel"
#: Le fichier que RPCS3 laisse à côté du PARAM.SFO s'il meurt en le réécrivant
#: (fs::pending_file: le nom du PARAM.SFO précédé d'un dollar pleine chasse, U+FF04, puis
#: « .<base57>.tmp »; File.cpp:3062, cellGame.cpp:1057).
PROVISOIRE_DE_RPCS3 = re.compile(r"\uff04PARAM\.SFO\.[0-9A-Za-z]{1,32}\.tmp")
#: Les entrées que la disposition C lit dans le partage, au plus, par niveau; au-delà, elle
#: n'est pas prise. Mesurées dans les partages du labo lbp-lecteur (etats/c, 5 décembre
#: 2026): le dossier du titre en tient 5 à 7 (ENTREES_MAX), USRDIR 9, 38 et 22 (38 pour
#: LittleBigPlanet 2 avec les 31 contenus du propriétaire de son dossier du titre),
#: USRDIR/output 2, 3 et 6, USRDIR/patches 3 et 30 (les 26 .csv des mises à jour fusionnées
#: de LittleBigPlanet 3). Dans l'emplacement, un niveau de la disposition C en tient autant,
#: plus ce que RPCS3 et le jeu y écrivent: au-delà du double, la salle refuse.
USRDIR_MAX = 128
OUTPUT_MAX = 64
PATCHES_MAX = 128
#: Une mise à jour que le jeu n'a pas encore fusionnée: l'outil pose patch_<version>.farc
#: dans USRDIR/patches, le jeu en fait cumulative_<version>.farc puis l'efface (labo
#: maj-lbp). patch_0101.farc.csv, que le jeu garde, n'en est pas une.
A_FUSIONNER = re.compile(r"patch_[^/]*\.farc")
#: Une APP_VER de PARAM.SFO, « 01.26 »: cumulative.txt en porte les chiffres, « 0126 ».
APP_VER = re.compile(r"[0-9]{2}\.[0-9]{2}")

#: essais/ps3-jeu/plans/config-async.yml, tel quel, plus « Keep pads connected: false »
#: (ADR D85, 7 décembre 2026). C'est le défaut de RPCS3 (system_config.h:304 de la
#: 26c0f450), et le débranchement des places libres n'existe que par lui: vrai, RPCS3
#: garde une manette « connectée » pour le jeu quand son nœud devient illisible
#: (PadHandler.cpp:883-894), et LittleBigPlanet ferait entrer quatre Sackboy. Écrit
#: plutôt que seulement vérifié (relecture du 7 décembre 2026): une autre valeur devient
#: impossible au lieu d'être signalée. Le garde de rpcs3.sh la vérifie encore, second
#: filet si un fichier venait la défaire.
CONFIG_YML = (
    "Video:\n  Renderer: Vulkan\n  Shader Mode: Async Recompiler (multi-threaded)\n"
    "Input/Output:\n  Keep pads connected: false\n"
)
#: Les clés de CONFIG_YML et de NET_YML, qu'aucun réglage par jeu ne peut défaire: RPCS3
#: applique custom_configs/config_<titre>.yml APRÈS config.yml (System.cpp:1813-1840
#: de la 26c0f450). Un essai les tient égales aux clés de ces deux textes. Les six clés
#: Net (ADR D81): une entrée qui couperait Internet ou changerait de serveur PSN ferait
#: partir hors ligne une salle LittleBigPlanet que l'adaptateur a mise en ligne. La base
#: du 30 novembre 2026 n'en nomme aucune (relu le 7 décembre 2026): la filtrer ne change
#: aucune entrée. « Keep pads connected » (ADR D85): la base n'en nomme aucune non plus
#: (relu le 7 décembre 2026).
CLES_IMPOSEES = (
    "Renderer",
    "Shader Mode",
    "Keep pads connected",
    "Internet enabled",
    "DNS address",
    "IP swap list",
    "UPNP Enabled",
    "PSN status",
    "Clans Enabled",
)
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


def prendre(partage: Path, nom: str, operation: int, tenus: contextlib.ExitStack) -> bool:
    """Le verrou `nom` du partage, pris sans attendre (`operation`: LOCK_EX ou LOCK_SH) et tenu
    jusqu'à la fin de `tenus`, ou False.

    Le fichier s'ouvre sans suivre de lien (`ouvrir_sans_lien`, O_CLOEXEC: un
    processus lancé ensuite ne le garde pas après son exec). Tenu, il passe à
    `tenus`, que `principal` ferme après l'arrêt des conteneurs; le noyau le rend
    aussi quand le script meurt.
    """
    with contextlib.ExitStack() as essai:
        verrou = essai.enter_context(ouvrir_sans_lien(partage, nom))
        try:
            fcntl.flock(verrou, operation | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        tenus.enter_context(essai.pop_all())
    return True


def tenir(partage: Path, tenus: contextlib.ExitStack) -> bool:
    """Le verrou d'écriture du partage (VERROU), tenu jusqu'à la fin de la salle, ou False."""
    return prendre(partage, VERROU, fcntl.LOCK_EX, tenus)


def lire_sous_verrou(partage: Path, tenus: contextlib.ExitStack) -> bool:
    """Le verrou des lecteurs (LECTEURS), tenu en partage jusqu'à la fin de la salle, ou False:
    l'outil des contenus le tient, et réécrit le partage en ce moment."""
    return prendre(partage, LECTEURS, fcntl.LOCK_SH, tenus)


def ecarter_les_lecteurs(partage: Path, tenus: contextlib.ExitStack) -> bool:
    """Le verrou des lecteurs (LECTEURS), tenu seul par l'outil des contenus jusqu'à la fin de
    `tenus`, ou False: une salle qui n'écrit pas le partage le tient, de sa préparation à
    l'arrêt de ses conteneurs."""
    return prendre(partage, LECTEURS, fcntl.LOCK_EX, tenus)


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


def relier(slot: Path, entrees: dict[str, list[str]], garder: Collection[str] = ()) -> list[dict]:
    """Chaque dossier examiné, un lien par entrée, après avoir défait les lectures d'hier,
    sauf `garder` (le dossier du titre que la disposition C refait elle-même). Rend ce que
    `defaire_les_lectures` a retiré d'une disposition C.

    Chaque lien vise `/partage-rpcs3/game/<dossier>/<entrée>`, un chemin du
    conteneur: l'hôte ne le suit jamais, et le conteneur le résout dans son propre
    montage en lecture seule. RPCS3 remplace le lien de PARAM.SFO par son propre
    fichier en le réécrivant (renommage par-dessus), dans l'emplacement.
    """
    # Une lecture d'hier peut avoir relié un dossier qui ne se relie plus.
    defaits = defaire_les_lectures(slot, garder)
    for dossier, noms in entrees.items():
        fd = descendre(slot, (*PARTAGES["game"], dossier))
        try:
            for nom in noms:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(nom, dir_fd=fd)
                os.symlink(f"{LECTURE}/{dossier}/{nom}", nom, dir_fd=fd)
        finally:
            os.close(fd)
    return defaits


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


def defaire_les_lectures(slot: Path, garder: Collection[str] = ()) -> list[dict]:
    """Retire chaque dossier de dev_hdd0/game qu'une lecture d'hier a composé, et eux seuls,
    sauf ceux de `garder`. Rend ce qu'il a retiré d'une disposition C, pour le journal.

    Sans le montage de `/partage-rpcs3`, ses liens ne mènent nulle part et le jeu
    ne pourrait pas s'installer dans l'emplacement. Un dossier qui contient un
    vrai sous-dossier, ou aucun lien vers le partage, est une installation propre
    à l'emplacement, ou ce que RPCS3 y crée (son dossier des verrous, TEST12345):
    il reste tel quel. Le dossier d'un titre de LECTEUR_C dans la disposition C a de
    vrais sous-dossiers, USRDIR et USRDIR/output: `forme_dans` le reconnaît et
    `defaire_c` le retire (labo lbp-lecteur: une salle privée après une salle C aurait
    trouvé des liens morts).
    """
    parent = ouvrir_dossier(slot, *PARTAGES["game"])
    if parent is None:
        return []
    defaits = []
    try:
        for nom in os.listdir(parent):
            if nom in garder:
                continue
            if nom in LECTEUR_C and forme_dans(parent, nom).etat == "c":
                try:
                    defaits.append(defaire_c(parent, nom))
                except (OSError, ValueError) as erreur:
                    # Le journal dit aussi une défaite qui n'a pas eu lieu (revue du 5
                    # décembre 2026): la salle refuse ensuite sur la même erreur.
                    dire_le_refus_c(erreur)
                    raise
            else:
                defaire_dans(parent, nom)
    finally:
        os.close(parent)
    return defaits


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
    #: La ligne `disposition_c_rpcs3` du journal: la disposition C faite, ou défaite avant
    #: la copie privée; None pour une salle qui n'a rien fait de tel.
    disposition: dict | None = None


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


# --- La disposition C (ADR D77, 5 décembre 2026, la nuit) -----------------------------------


def nature(dossier: int, nom: str) -> str:
    """Ce qu'est l'entrée `nom` de `dossier`, sans la suivre: « absente », « un lien »,
    « un dossier », « un fichier » ou « autre chose »."""
    try:
        mode = os.stat(nom, dir_fd=dossier, follow_symlinks=False).st_mode
    except FileNotFoundError:
        return "absente"
    if stat.S_ISLNK(mode):
        return "un lien"
    if stat.S_ISDIR(mode):
        return "un dossier"
    return "un fichier" if stat.S_ISREG(mode) else "autre chose"


def sous_dossier(dossier: int, nom: str) -> int | None:
    """Le descripteur du vrai dossier `nom` de `dossier`, ou None: absent, lien, autre chose."""
    try:
        return os.open(nom, DOSSIER, dir_fd=dossier)
    except OSError as erreur:
        if erreur.errno in ABSENT:
            return None
        raise


def lire_ou_dire(dossier: int, nom: str, plafond: int, lieu: Path) -> bytes | str:
    """Les octets d'un fichier ordinaire du partage, ou pourquoi ils ne se lisent pas.

    Le conteneur de la salle qui écrit peut poser n'importe quoi dans le dossier du titre:
    rien de ce qu'il y pose ne refuse une autre salle, qui joue alors sa copie privée, et
    rien n'est suivi (D36)."""
    try:
        return lire_sans_lien(dossier, nom, plafond, lieu)
    except FileNotFoundError:
        return "absent"
    except OSError as erreur:
        return "un lien" if erreur.errno == errno.ELOOP else "autre chose qu'un fichier"
    except ValueError:
        return f"plus grand que {plafond} octets"


def marque_c(partage: Path, titre: str) -> str | None:
    """None si le dossier du titre du partage tient l'installation du jeu, à jour et
    fusionnée; sinon pourquoi non. Rien n'est écrit ni suivi.

    L'outil des contenus n'écrit jamais USRDIR/hash.dat: le jeu l'écrit après data.sdat, à
    la fin de son installation (labo maj-lbp, journaux r1, r8 et r9), et il manque à l'état
    où l'outil seul a installé. LittleBigPlanet 2 et 3 fusionnent ensuite les mises à jour:
    patches/cumulative_<version>.farc, puis patches/cumulative.txt (« 0133 », « 0126 »),
    puis ils effacent les patch_*.farc de l'outil. Une mise à jour que l'outil ajoute défait
    donc la marque jusqu'à la partie d'une salle qui écrit (labo lbp-lecteur, question 7).
    LittleBigPlanet n'a pas de USRDIR/patches: hash.dat suffit.
    """
    lieu = partage / "game" / titre
    titre_fd = ouvrir_dossier(partage, "game", titre)
    if titre_fd is None:
        return f"le partage n'a pas de dossier {titre}"
    try:
        sfo = lire_ou_dire(titre_fd, "PARAM.SFO", SFO_MAX, lieu / "PARAM.SFO")
        if isinstance(sfo, str):
            return f"le PARAM.SFO du titre est {sfo}"
        try:
            version = disque.psf(sfo).get("APP_VER")
        except disque.DisqueInvalideError:
            version = None
        usr = sous_dossier(titre_fd, "USRDIR")
    finally:
        os.close(titre_fd)
    if usr is None:
        return "le dossier du titre n'a pas de vrai dossier USRDIR"
    try:
        if (hash_dat := nature(usr, "hash.dat")) == "absente":
            return "pas de USRDIR/hash.dat: l'installation du jeu n'est pas dans le partage"
        if hash_dat != "un fichier":
            return f"USRDIR/hash.dat est {hash_dat}, pas un fichier ordinaire"
        if (etat := nature(usr, "patches")) == "absente":
            return None
        patches = sous_dossier(usr, "patches")
    finally:
        os.close(usr)
    if patches is None:
        return f"USRDIR/patches est {etat}, pas un dossier"
    try:
        noms = os.listdir(patches)
        if len(noms) > PATCHES_MAX:
            return f"USRDIR/patches tient {len(noms)} entrées, plus que les {PATCHES_MAX} lues"
        if restes := sorted(nom for nom in noms if A_FUSIONNER.fullmatch(nom)):
            return f"mises à jour pas encore fusionnées par le jeu: {', '.join(restes[:3])}"
        cumul = lire_ou_dire(patches, "cumulative.txt", 64, lieu / "USRDIR/patches/cumulative.txt")
    finally:
        os.close(patches)
    if cumul == "absent":
        return "pas de USRDIR/patches/cumulative.txt: les mises à jour ne sont pas fusionnées"
    if isinstance(cumul, str):
        return f"USRDIR/patches/cumulative.txt est {cumul}"
    if not isinstance(version, str) or not APP_VER.fullmatch(version):
        return f"le PARAM.SFO du titre n'a pas d'APP_VER lisible ({version!r})"
    lu = cumul.decode("ascii", "replace").strip()
    if lu != version.replace(".", ""):
        return (
            f"USRDIR/patches/cumulative.txt dit {lu!r} et le PARAM.SFO {version}: la fusion "
            "n'est pas celle de cette version"
        )
    return None


class TitreC(NamedTuple):
    """Ce que la disposition C relie et copie du dossier du titre du partage."""

    #: Les entrées du dossier du titre, sauf USRDIR: un lien chacune.
    haut: tuple[str, ...]
    #: Les entrées de USRDIR, sauf output et EBOOT.BIN: un lien chacune.
    usrdir: tuple[str, ...]
    #: Les brg_patch.* de USRDIR/output: un lien chacun dans le output privé.
    output: tuple[str, ...]
    #: USRDIR/EBOOT.BIN, copié.
    eboot: bytes


def lire_jusqu_a(fd: int, limite: int) -> bytes:
    """Au plus `limite` octets du fichier ouvert en `fd`, depuis sa position, jusqu'à sa fin."""
    morceaux, reste = [], limite
    while reste > 0:
        morceau = os.read(fd, min(reste, 1 << 20))
        if not morceau:
            break
        morceaux.append(morceau)
        reste -= len(morceau)
    return b"".join(morceaux)


def lire_l_eboot(usr: int) -> bytes | str:
    """USRDIR/EBOOT.BIN du USRDIR du partage ouvert en `usr`, ou pourquoi la disposition C ne le
    copie pas: absent, un lien, autre chose qu'un fichier, plus grand que EBOOT_MAX, vide, sans
    EN_TETE_SELF, ou changé pendant sa lecture (sa taille et sa date, lues avant et après sur
    le même descripteur, diffèrent). Rien n'est suivi (D36).

    Le verrou des lecteurs écarte l'outil des contenus pendant la préparation (`partager`), et
    le jeu de la salle qui écrit ne réécrit pas EBOOT.BIN (labo lbp-lecteur, section 6): ces
    deux refus gardent ce qu'un autre écrivain laisserait, un fichier coupé ou en cours.
    """
    try:
        fd = os.open(EBOOT, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=usr)
    except FileNotFoundError:
        return "est absent"
    except OSError as erreur:
        return "est un lien" if erreur.errno == errno.ELOOP else "est autre chose qu'un fichier"
    try:
        avant = os.fstat(fd)
        if not stat.S_ISREG(avant.st_mode):
            return "est autre chose qu'un fichier"
        if avant.st_size > EBOOT_MAX:
            return f"est plus grand que {EBOOT_MAX} octets"
        octets = lire_jusqu_a(fd, EBOOT_MAX + 1)
        apres = os.fstat(fd)
    finally:
        os.close(fd)
    if len(octets) > EBOOT_MAX:
        return f"est plus grand que {EBOOT_MAX} octets"
    if (avant.st_size, avant.st_mtime_ns, len(octets)) != (
        apres.st_size,
        apres.st_mtime_ns,
        apres.st_size,
    ):
        return "a changé pendant sa lecture"
    if not octets:
        return "est vide"
    if not octets.startswith(EN_TETE_SELF):
        return "ne commence pas par « SCE\\0 », l'en-tête des exécutables de la PS3"
    return octets


def lire_le_titre_c(partage: Path, titre: str) -> TitreC | str:
    """Ce que la disposition C fera du dossier du titre du partage, ou pourquoi elle n'est pas
    prise: un niveau au-delà de sa borne, pas de vrai USRDIR, un EBOOT.BIN qui n'est pas un
    exécutable entier (`lire_l_eboot`), un USRDIR/output qui n'est pas un dossier. Rien n'est
    suivi."""
    titre_fd = ouvrir_dossier(partage, "game", titre)
    if titre_fd is None:
        return f"le partage n'a pas de dossier {titre}"
    try:
        haut = os.listdir(titre_fd)
        if len(haut) > ENTREES_MAX:
            return (
                f"le dossier {titre} du partage tient {len(haut)} entrées, "
                f"plus que les {ENTREES_MAX} lues"
            )
        usr = sous_dossier(titre_fd, "USRDIR")
    finally:
        os.close(titre_fd)
    if usr is None:
        return "le dossier du titre du partage n'a pas de vrai dossier USRDIR"
    try:
        usrdir = os.listdir(usr)
        if len(usrdir) > USRDIR_MAX:
            return f"USRDIR du partage tient {len(usrdir)} entrées, plus que les {USRDIR_MAX} lues"
        eboot = lire_l_eboot(usr)
        if isinstance(eboot, str):
            return f"USRDIR/{EBOOT} du partage {eboot}"
        etat = nature(usr, PRIVE_C)
        out = sous_dossier(usr, PRIVE_C) if etat == "un dossier" else None
    finally:
        os.close(usr)
    output: list[str] = []
    if etat != "absente" and out is None:
        return f"USRDIR/{PRIVE_C} du partage est {etat}, pas un dossier"
    if out is not None:
        try:
            noms = os.listdir(out)
        finally:
            os.close(out)
        if len(noms) > OUTPUT_MAX:
            return (
                f"USRDIR/{PRIVE_C} du partage tient {len(noms)} entrées, "
                f"plus que les {OUTPUT_MAX} lues"
            )
        output = [nom for nom in noms if RELIES_DANS_OUTPUT.fullmatch(nom)]
    return TitreC(
        tuple(sorted(nom for nom in haut if nom != "USRDIR")),
        tuple(sorted(nom for nom in usrdir if nom not in (PRIVE_C, EBOOT))),
        tuple(sorted(output)),
        eboot,
    )


class FormeC(NamedTuple):
    """Ce qu'est le dossier d'un titre de LECTEUR_C dans l'emplacement."""

    #: « absent » (aucun, ou vide), « c » (la disposition C, et rien d'autre), « propre »
    #: (une installation de l'emplacement: aucun lien de la disposition C), « melange » (des
    #: liens de la disposition C et ce qu'elle ne fait jamais).
    etat: str
    #: Pour « melange »: les entrées que la disposition C ne fait jamais, relatives au titre.
    autres: tuple[str, ...] = ()


def lien_c(dossier: int, nom: str, base: str) -> bool:
    """`nom` est un lien de la disposition C: il vise exactement `base/nom`."""
    return os.readlink(nom, dir_fd=dossier) == f"{base}/{nom}"


def forme_dans(jeu: int, titre: str) -> FormeC:
    """La forme du dossier `titre` du dev_hdd0/game ouvert en `jeu`, sans rien suivre.

    La disposition C ne fait que ceci: au premier niveau, des liens vers
    `/partage-rpcs3/game/<titre>/<nom>` et un vrai dossier USRDIR; dans USRDIR, des liens
    vers `.../USRDIR/<nom>`, la copie d'EBOOT.BIN (et son nom provisoire) et un vrai dossier
    output, à la personne, que rien ne vérifie. RPCS3 y ajoute le PARAM.SFO qu'il réécrit à
    chaque départ par-dessus le lien, et le fichier provisoire de cette réécriture s'il
    meurt pendant (PROVISOIRE_DE_RPCS3). Sans aucun lien de la disposition C, le dossier est
    une installation de l'emplacement (la copie privée, ou le disque d'une partie d'avant):
    « propre ». Des liens et autre chose: « melange », que personne ne remplace ni ne
    retire, et la salle refuse (`essayer_c`).
    """
    etat = nature(jeu, titre)
    if etat == "absente":
        return FormeC("absent")
    if etat != "un dossier":
        return FormeC("melange", (f"{titre} est {etat}",))
    fd = os.open(titre, DOSSIER, dir_fd=jeu)
    liens, autres = 0, []
    try:
        haut = os.listdir(fd)
        if not haut:
            return FormeC("absent")
        if len(haut) > 2 * ENTREES_MAX:
            return FormeC("melange", (f"{len(haut)} entrées",))
        usr = False
        for nom in sorted(haut):
            etat = nature(fd, nom)
            if etat == "un lien" and lien_c(fd, nom, f"{LECTURE}/{titre}"):
                liens += 1
            elif etat == "un dossier" and nom == "USRDIR":
                usr = True
            elif etat == "un fichier" and (
                nom == "PARAM.SFO" or PROVISOIRE_DE_RPCS3.fullmatch(nom)
            ):
                pass
            else:
                autres.append(nom)
        if usr:
            u = os.open("USRDIR", DOSSIER, dir_fd=fd)
            try:
                noms = os.listdir(u)
                if len(noms) > 2 * USRDIR_MAX:
                    autres.append(f"USRDIR: {len(noms)} entrées")
                    noms = []
                for nom in sorted(noms):
                    etat = nature(u, nom)
                    if etat == "un lien" and lien_c(u, nom, f"{LECTURE}/{titre}/USRDIR"):
                        liens += 1
                    elif (etat, nom) not in (
                        ("un dossier", PRIVE_C),
                        ("un fichier", EBOOT),
                        ("un fichier", PROVISOIRE_C.format(EBOOT)),
                    ):
                        autres.append(f"USRDIR/{nom}")
                if PRIVE_C in noms and (sien := sous_dossier(u, PRIVE_C)) is not None:
                    # Le contenu du output n'est pas vérifié, mais chaque départ en relit le
                    # premier niveau (`retirer_liens_c`): il a la borne des autres niveaux de
                    # l'emplacement (revue du 5 décembre 2026).
                    try:
                        if (compte := compter(sien, 2 * OUTPUT_MAX)) > 2 * OUTPUT_MAX:
                            autres.append(
                                f"USRDIR/{PRIVE_C}: {compte} entrées ou plus, au-delà de "
                                f"{2 * OUTPUT_MAX}"
                            )
                    finally:
                        os.close(sien)
            finally:
                os.close(u)
    finally:
        os.close(fd)
    if not liens:
        return FormeC("propre")
    return FormeC("melange", tuple(autres)) if autres else FormeC("c")


def compter(dossier: int, plafond: int) -> int:
    """Les entrées du dossier ouvert en `dossier`, comptées jusqu'à `plafond` + 1 au plus:
    `os.scandir` s'arrête là, sans lire le reste d'un dossier qu'un conteneur a rempli."""
    compte = 0
    with os.scandir(dossier) as entrees:
        for _entree in entrees:
            compte += 1
            if compte > plafond:
                break
    return compte


def forme_c(slot: Path, titre: str) -> FormeC:
    """`forme_dans` pour le dossier du titre de l'emplacement. Un lien à sa place, ou sur son
    chemin, est refusé sous le message de D36, comme `examiner` le fait."""
    sans_lien(slot, *PARTAGES["game"], titre)
    jeu = ouvrir_dossier(slot, *PARTAGES["game"])
    if jeu is None:
        return FormeC("absent")
    try:
        return forme_dans(jeu, titre)
    finally:
        os.close(jeu)


def retirer_liens_c(
    dossier: int, base: str, aussi: Callable[[str, str], bool]
) -> tuple[int, list[str]]:
    """Dans `dossier`: chaque lien de la disposition C (vers `base/<nom>`), et chaque entrée
    que `aussi(nom, nature)` désigne, retirés sans rien suivre. Rend le nombre de liens, et
    le nom de chaque autre entrée retirée, une fois retirée."""
    liens, autres = 0, []
    for nom in sorted(os.listdir(dossier)):
        etat = nature(dossier, nom)
        if etat == "un lien" and lien_c(dossier, nom, base):
            os.unlink(nom, dir_fd=dossier)
            liens += 1
        elif aussi(nom, etat):
            os.unlink(nom, dir_fd=dossier)
            autres.append(nom)
    return liens, autres


def ecrire_entier(dossier: int, nom: str, octets: bytes) -> None:
    """`octets` dans `nom` de `dossier`: écrits sous PROVISOIRE_C, synchronisés, puis renommés
    par-dessus d'un coup, sans suivre de lien."""
    provisoire = PROVISOIRE_C.format(nom)
    with contextlib.suppress(FileNotFoundError):
        os.unlink(provisoire, dir_fd=dossier)
    fd = os.open(
        provisoire,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o644,
        dir_fd=dossier,
    )
    try:
        vue = memoryview(octets)
        while vue:
            vue = vue[os.write(fd, vue) :]
        os.fsync(fd)
    finally:
        os.close(fd)
    os.rename(provisoire, nom, src_dir_fd=dossier, dst_dir_fd=dossier)


def copier_l_eboot(usr: int, octets: bytes, lieu: Path) -> str:
    """USRDIR/EBOOT.BIN de l'emplacement égal à celui du partage: « identique » s'il l'était
    déjà, sinon recopié (« copie »)."""
    if nature(usr, EBOOT) == "un fichier":
        with contextlib.suppress(OSError, ValueError):
            if lire_sans_lien(usr, EBOOT, EBOOT_MAX, lieu) == octets:
                return "identique"
    ecrire_entier(usr, EBOOT, octets)
    return "copie"


def semer(partage: Path, titre: str, output: int) -> list[str]:
    """SEME, s'il manque au output privé, copié creux depuis le output du partage: seuls ses
    blocs non nuls sont écrits, le reste reste un trou (100 Mio, 0 octet sur le disque pour
    les dl de zéros). Rien si le partage ne le tient pas comme un fichier ordinaire de
    SEME_MAX octets au plus: le jeu crée alors le sien."""
    if nature(output, SEME) != "absente":
        return []
    source = ouvrir_dossier(partage, "game", titre, "USRDIR", PRIVE_C)
    if source is None:
        return []
    try:
        try:
            lu = os.open(
                SEME, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=source
            )
        except OSError as erreur:
            if erreur.errno in ABSENT:
                return []
            raise
        try:
            etat = os.fstat(lu)
            if not stat.S_ISREG(etat.st_mode) or etat.st_size > SEME_MAX:
                return []
            provisoire = PROVISOIRE_C.format(SEME)
            with contextlib.suppress(FileNotFoundError):
                os.unlink(provisoire, dir_fd=output)
            ecrit = os.open(
                provisoire,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o644,
                dir_fd=output,
            )
            try:
                copier_creux(lu, ecrit, etat.st_size)
                os.ftruncate(ecrit, etat.st_size)
                os.fsync(ecrit)
            finally:
                os.close(ecrit)
            os.rename(provisoire, SEME, src_dir_fd=output, dst_dir_fd=output)
            return [SEME]
        finally:
            os.close(lu)
    finally:
        os.close(source)


def copier_creux(source: int, cible: int, taille: int) -> None:
    """Les blocs non nuls de `source` aux mêmes places dans `cible`: les trous du partage
    (SEEK_DATA) et ses blocs de zéros restent des trous."""
    bloc = 1 << 20
    zeros = bytes(bloc)
    position = 0
    while position < taille:
        try:
            debut = os.lseek(source, position, os.SEEK_DATA)
        except OSError as erreur:
            if erreur.errno == errno.ENXIO:
                return
            raise
        fin = min(os.lseek(source, debut, os.SEEK_HOLE), taille)
        while debut < fin:
            octets = os.pread(source, min(bloc, fin - debut), debut)
            if not octets:
                return
            if octets != zeros[: len(octets)]:
                ecrire_a(cible, octets, debut)
            debut += len(octets)
        position = fin


def ecrire_a(cible: int, octets: bytes, position: int) -> None:
    """`octets` en entier à `position` de `cible`. `os.pwrite` peut en écrire moins (un disque
    presque plein): la suite repart d'où il s'est arrêté, sans laisser de zéros à la place des
    données (revue du 5 décembre 2026). Un écrit qui n'avance plus est un disque plein."""
    vue = memoryview(octets)
    while vue:
        ecrit = os.pwrite(cible, vue, position)
        if ecrit <= 0:
            raise OSError(errno.ENOSPC, "rien n'a pu s'écrire", f"position {position}")
        vue, position = vue[ecrit:], position + ecrit


def disposer_c(slot: Path, partage: Path, titre: str, lu: TitreC) -> dict:
    """Le dossier du titre de l'emplacement dans la disposition C, refait à chaque départ.

    Les liens d'hier partent, ceux du partage d'aujourd'hui arrivent: un lien périmé ne
    reste pas, une entrée nouvelle du partage est vue. Le PARAM.SFO que RPCS3 a réécrit
    redevient un lien: RPCS3 lit celui du partage au départ, à jour. EBOOT.BIN est recopié
    s'il diffère de celui du partage. Le output privé reste: seuls ses liens sont refaits,
    et dl semé s'il manque. Appelée sur un dossier « absent » ou « c » (`forme_c`): tout ce
    qu'elle retire, elle l'a fait, ou RPCS3 l'a fait par-dessus.
    """
    base = f"{LECTURE}/{titre}"
    haut = descendre(slot, (*PARTAGES["game"], titre))
    try:
        retirer_liens_c(
            haut,
            base,
            lambda nom, etat: (
                etat == "un fichier"
                and (nom == "PARAM.SFO" or PROVISOIRE_DE_RPCS3.fullmatch(nom) is not None)
            ),
        )
        for nom in lu.haut:
            os.symlink(f"{base}/{nom}", nom, dir_fd=haut)
        with contextlib.suppress(FileExistsError):
            os.mkdir("USRDIR", dir_fd=haut)
        usr = os.open("USRDIR", DOSSIER, dir_fd=haut)
    finally:
        os.close(haut)
    try:
        retirer_liens_c(
            usr,
            f"{base}/USRDIR",
            lambda nom, etat: etat == "un fichier" and nom == PROVISOIRE_C.format(EBOOT),
        )
        for nom in lu.usrdir:
            os.symlink(f"{base}/USRDIR/{nom}", nom, dir_fd=usr)
        eboot = copier_l_eboot(usr, lu.eboot, slot.joinpath(*PARTAGES["game"], titre, "USRDIR"))
        with contextlib.suppress(FileExistsError):
            os.mkdir(PRIVE_C, dir_fd=usr)
        output = os.open(PRIVE_C, DOSSIER, dir_fd=usr)
    finally:
        os.close(usr)
    try:
        retirer_liens_c(output, f"{base}/USRDIR/{PRIVE_C}", lambda _nom, _etat: False)
        relies, gardes = [], []
        for nom in lu.output:
            if nature(output, nom) != "absente":
                # Écrit par le jeu dans son output: c'est le sien, il reste.
                gardes.append(nom)
                continue
            os.symlink(f"{base}/USRDIR/{PRIVE_C}/{nom}", nom, dir_fd=output)
            relies.append(nom)
        semes = semer(partage, titre, output)
    finally:
        os.close(output)
    return {
        "disposition_c_rpcs3": "faite",
        "liens": len(lu.haut) + len(lu.usrdir) + len(relies),
        "eboot": eboot,
        "output_relies": relies,
        "output_gardes": gardes,
        "semes": semes,
    }


#: Les niveaux de sous-dossiers que `vider` descend au plus dans le output privé: le jeu n'y a
#: créé que dad_cache, vide, dans les salles du labo lbp-lecteur (5 décembre 2026).
VIDER_PROFONDEUR = 8
#: Les entrées du output privé, à tous les niveaux, que la défaite retire au plus. Les salles
#: du labo lbp-lecteur n'y ont laissé que dl, dad_cache vide et deux liens brg_patch.* (5
#: décembre 2026). La revue de la même nuit a retiré 50 000 fichiers en 0,88 s: 16 384
#: bornent la défaite sous une demi-seconde, mille fois ce que le labo a vu. Le premier
#: niveau a déjà sa borne, celle des autres niveaux de l'emplacement (`forme_dans`).
VIDER_MAX = 1 << 14


def mesurer(dossier: int, profondeur: int, reste: int) -> int:
    """Ce qui reste de `reste` après les entrées du dossier ouvert en `dossier`, à tous les
    niveaux, sans rien suivre ni rien retirer: un refus au-delà de `profondeur` niveaux de
    sous-dossiers ou de `reste` entrées. La défaite mesure AVANT de retirer quoi que ce soit:
    un refus laisse le dossier du titre entier, et le départ suivant le reconnaît encore
    (revue du 5 décembre 2026). `os.scandir` s'arrête à la première entrée de trop, sans lire
    le reste d'un dossier sans fin."""
    with os.scandir(dossier) as entrees:
        for entree in entrees:
            reste -= 1
            if reste < 0:
                raise ValueError(
                    f"PlayStation 3 private output folder holds more than {VIDER_MAX} entries: "
                    "nothing was removed, move its title folder aside by hand"
                )
            if nature(dossier, entree.name) != "un dossier":
                continue
            if profondeur <= 0:
                raise ValueError(
                    f"PlayStation 3 private output folder holds folders deeper than "
                    f"{VIDER_PROFONDEUR} levels ({entree.name}): nothing was removed, move its "
                    "title folder aside by hand"
                )
            sous = os.open(entree.name, DOSSIER, dir_fd=dossier)
            try:
                reste = mesurer(sous, profondeur - 1, reste)
            finally:
                os.close(sous)
    return reste


def vider(dossier: int, profondeur: int) -> None:
    """Chaque entrée du dossier ouvert en `dossier` retirée, sous-dossiers compris, sans suivre
    aucun lien: chaque niveau s'ouvre depuis le précédent avec O_NOFOLLOW, et un lien se
    retire comme un fichier. Pas `shutil.rmtree(dir_fd=)`: il refuse de marcher dès que
    `os.stat` est remplacé avant son import (« dir_fd unavailable on this platform »), ce
    que fait le banc doré, et rien ne doit dépendre de cet état. Au-delà de `profondeur`
    niveaux, un refus: `mesurer` l'a déjà dit avant, celui-ci reste la garde du parcours."""
    for nom in os.listdir(dossier):
        if nature(dossier, nom) != "un dossier":
            os.unlink(nom, dir_fd=dossier)
            continue
        if profondeur <= 0:
            raise ValueError(
                f"PlayStation 3 private output folder holds folders deeper than "
                f"{VIDER_PROFONDEUR} levels ({nom}): remove it by hand"
            )
        sous = os.open(nom, DOSSIER, dir_fd=dossier)
        try:
            vider(sous, profondeur - 1)
        finally:
            os.close(sous)
        os.rmdir(nom, dir_fd=dossier)


def defaire_c(jeu: int, titre: str) -> dict:
    """Le dossier `titre` du dev_hdd0/game ouvert en `jeu`, dans la disposition C, retiré: ses
    liens, la copie d'EBOOT.BIN, le PARAM.SFO que RPCS3 y a réécrit (une copie de celui du
    partage), et le output privé en entier. Celui-ci ne tient que ce que le jeu refait à
    chaque départ (dl, dad_cache, et les playfartbuild_* que LittleBigPlanet 3 écrit puis
    renomme vers <titre>_USER1) et les liens de la disposition: rien d'une personne, dont la
    progression vit dans <titre>_USER1 et dev_hdd0/home. Rend ce qui est parti, pour le
    journal.

    Le output se mesure d'abord (`mesurer`): trop profond ou trop plein, un refus avant de
    rien retirer. Puis l'ordre garde un dossier reconnaissable si la salle meurt au milieu:
    les copies, puis le output, puis les liens de USRDIR, puis ceux du premier niveau. Le
    output se vide par `vider`, de descripteur en descripteur, sans suivre aucun lien.
    """
    fd = os.open(titre, DOSSIER, dir_fd=jeu)
    base = f"{LECTURE}/{titre}"
    liens, output, fichiers = 0, [], []
    try:
        usr = sous_dossier(fd, "USRDIR")
        if usr is not None:
            try:
                sien = sous_dossier(usr, PRIVE_C)
                try:
                    if sien is not None:
                        mesurer(sien, VIDER_PROFONDEUR, VIDER_MAX)
                    for nom in (EBOOT, PROVISOIRE_C.format(EBOOT)):
                        if nature(usr, nom) == "un fichier":
                            os.unlink(nom, dir_fd=usr)
                            fichiers.append(f"USRDIR/{nom}")
                    if sien is not None:
                        output = sorted(os.listdir(sien))
                        vider(sien, VIDER_PROFONDEUR)
                finally:
                    if sien is not None:
                        os.close(sien)
                if sien is not None:
                    os.rmdir(PRIVE_C, dir_fd=usr)
                liens += retirer_liens_c(usr, f"{base}/USRDIR", lambda _nom, _etat: False)[0]
            finally:
                os.close(usr)
            os.rmdir("USRDIR", dir_fd=fd)
        haut, retires = retirer_liens_c(
            fd,
            base,
            lambda nom, etat: (
                etat == "un fichier"
                and (nom == "PARAM.SFO" or PROVISOIRE_DE_RPCS3.fullmatch(nom) is not None)
            ),
        )
        liens += haut
        fichiers += retires
    finally:
        os.close(fd)
    os.rmdir(titre, dir_fd=jeu)
    return {
        "disposition_c_rpcs3": "defaite",
        "titre": titre,
        "liens": liens,
        # Chaque fichier une fois retiré: ce qui a été fait, pas ce qui était demandé (revue
        # du 5 décembre 2026).
        "fichiers": sorted(fichiers),
        "output": output[:16],
        "output_entrees": len(output),
    }


def dire_le_refus_c(erreur: Exception) -> None:
    """La ligne `disposition_c_rpcs3` d'une disposition C ni faite ni défaite: un dossier mêlé,
    ou une défaite refusée (trop profonde, trop pleine) ou en échec."""
    sys.stderr.write(
        json.dumps({"disposition_c_rpcs3": None, "refus": str(erreur)}, ensure_ascii=False) + "\n"
    )
    sys.stderr.flush()


def essayer_c(contexte: Contexte, racine: Path, titre: str, autres: Sequence[str]) -> Partage | str:
    """La salle lit le partage dans la disposition C, ou la raison de jouer sa copie privée.

    L'ordre du propriétaire (5 décembre 2026, la nuit): un emplacement qui a sa propre
    installation du titre la garde, et joue sa copie privée, que celle-ci met à jour; sinon,
    la disposition C si le partage tient la marque (`marque_c`) et que ses dossiers se
    relient; sinon la copie privée, après avoir défait une disposition C d'hier
    (`defaire_les_lectures`). Un dossier qui mêle la disposition C et autre chose refuse la
    salle: ni l'une ni l'autre ne le remplace, et rien ne dit à qui chaque fichier est.
    """
    slot = contexte.emplacement
    forme = forme_c(slot, titre)
    if forme.etat == "melange":
        erreur = ValueError(
            f"PlayStation 3 slot {slot}: its {titre} folder mixes the C layout with what it "
            f"never makes ({', '.join(forme.autres[:3])}); neither the C layout nor a private "
            "copy replaces it. Move that folder aside by hand: a person's progress is not in "
            f"it ({titre}_USER* and dev_hdd0/home hold it), and the next start rebuilds it"
        )
        dire_le_refus_c(erreur)
        raise erreur
    if forme.etat == "propre":
        return (
            "l'emplacement a sa propre installation de ce titre, gardée et mise à jour par "
            "la copie privée"
        )
    if (sans_marque := marque_c(racine, titre)) is not None:
        return sans_marque
    lu = lire_le_titre_c(racine, titre)
    if isinstance(lu, str):
        return lu
    examen = examiner(slot, racine, titre, autres)
    if examen.refus is not None:
        return "un dossier du reçu hors de celui du titre ne se relie pas"
    relier(slot, examen.entrees, garder=(titre,))
    detail = disposer_c(slot, racine, titre, lu)
    return Partage(
        "lecture-c",
        LU_EN_C,
        montages_de_lecture(racine, [titre]),
        (titre, *autres),
        disposition=detail,
    )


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
    # Avant de lire quoi que ce soit du partage, et jusqu'à l'arrêt des conteneurs: l'outil
    # des contenus ne le réécrit pas pendant ce temps, et ne commence pas tant qu'une salle le
    # lit (LECTEURS). La salle qui tient VERROU n'en a pas besoin: l'outil prend VERROU aussi.
    if not lire_sous_verrou(racine, contexte.tenus):
        raise RuntimeError(
            f"moteurs/rpcs3/contenus.py is installing into the PlayStation 3 share {racine} "
            f"(it holds {racine / LECTEURS}): this room would read a title folder being "
            "rewritten. Start it again when the tool ends"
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
    autres = [d for d in lisibles if d != titre]
    if titre in LECTEUR_C:
        # Avant la copie privée, la disposition C (ADR D77): la décision du propriétaire.
        c = essayer_c(contexte, racine, titre, autres)
        if isinstance(c, Partage):
            return c
        raison = SANS_C + c
    # En privé, le dossier du titre est celui de l'emplacement: le jeu s'y installe.
    if not autres:
        defaits = defaire_les_lectures(slot)
        return Partage("prive", raison, [], disposition=defaite(defaits))
    examen = examiner(slot, racine, titre, autres)
    if examen.refus is not None:
        defaits = defaire_les_lectures(slot)
        return Partage(
            "prive",
            f"{raison}; aucun dossier du reçu n'est relié: {examen.refus}",
            [],
            disposition=defaite(defaits),
        )
    defaits = relier(slot, examen.entrees)
    return Partage(
        "prive",
        raison + RELIES_EN_PRIVE,
        montages_de_lecture(racine, examen.entrees),
        tuple(autres),
        disposition=defaite(defaits),
    )


def defaite(defaits: list[dict]) -> dict | None:
    """La ligne du journal d'une disposition C défaite avant la copie privée, ou None.
    Un emplacement ne tient que le dossier de son titre: une au plus."""
    return defaits[0] if defaits else None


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

    Pour un titre de LECTEUR_C, seulement quand la disposition C n'est pas prise
    (`essayer_c`, ADR D77). None sans paquet au dossier du titre. Un reçu sans
    historique complet garde la salle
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


#: L'ATELIER LITTLEBIGPLANET (ADR D81, décisions du propriétaire du 7 décembre 2026). Une
#: salle LittleBigPlanet 1, 2 ou 3 d'une personne qui a un compte se connecte au serveur
#: local (RPCN, Refresh) par un réseau Docker interne, par le porteur du socle
#: (`Porteur`, lancé par `serve`). Elle est EN LIGNE si cinq conditions tiennent, dans
#: cet ordre:
#:
#: 1. le titre est l'un de PROFILS_LBP, les trois LittleBigPlanet du propriétaire;
#: 2. ps3.json porte la clé `lbp`, et le fichier qu'elle nomme se lit (`lire_l_atelier`);
#: 3. l'emplacement est celui d'une personne (`joueur-<clé>`, ou une sauvegarde de plus
#:    `joueur-<clé>-s<n>`) et son compte existe, `<comptes>/joueur-<clé>.json`
#:    (`lire_le_compte`, `emplacement.personne`): un compte par personne, quel que soit le
#:    numéro de la sauvegarde jouée. `neuve` et `debloquee` restent hors ligne: le script
#:    d'une salle ne sait pas qui les a lancées (décision 12);
#: 4. le réseau existe, interne, à la passerelle isolée (`etat_du_reseau` du socle). C'est
#:    la première commande Docker de la décision: un départ refusé avant ne lance rien;
#: 5. aucune autre salle ne tient le compte de la personne (`tenir_le_compte`). RPCN
#:    refuse un second login du même compte (LoginAlreadyLoggedIn), et si le joueur répond
#:    « Yes » à « Do you want to go online? », RPCS3 meurt 0,7 s plus tard, 2 fois sur 2 au
#:    labo final du 7 décembre 2026 (salles a2 et a3). La salle qui part en ligne tient donc
#:    un verrou exclusif sur le fichier du compte toute sa vie, et une seconde salle de la
#:    même personne (un autre LittleBigPlanet, ou une autre sauvegarde) part hors ligne.
#:    Le verrou ne suffit pas: il va avec le descripteur du script de la salle, et le
#:    noyau le rend quand ce script meurt, alors que le moteur, son porteur et ses manettes
#:    vivent sous dockerd. Au labo final bis du 7 décembre 2026 (B4, 1 fois sur 1), le
#:    script de f1 (LBP3) tué par SIGKILL a rendu le verrou tout de suite; son moteur est
#:    resté connecté à RPCN (RequestTicket, SyncTrophies après le kill); g1, une autre salle
#:    de la même personne (LBP1), a trouvé le verrou libre, RPCN a répondu
#:    LoginAlreadyLoggedIn, et RPCS3 est mort sur « Yes » (Segfault, code 154). Le départ
#:    suivant de la MÊME salle (h1) a arrêté ses orphelins (`stop_orphans`), RPCN a reçu
#:    Terminate, et h1 s'est connectée normalement. Le verrou pris, la salle demande donc
#:    aussi à Docker les porteurs qui portent l'étiquette de ce compte (ETIQUETTE_COMPTE,
#:    posée par `serve` d'après `porteur_de`): le porteur d'une AUTRE salle la fait partir
#:    hors ligne, verrou rendu, pour la même raison. Le sien ne compte pas: la décision
#:    passe avant `room_held` (`principal` appelle `preparer` avant `serve`), donc ce
#:    porteur tourne encore quand la salle le lit, et c'est le filtre sur la racine de la
#:    salle (`porteurs_d_autres_salles`) qui l'écarte; `room_held` (`stop_orphans`)
#:    l'arrête ensuite, avant le premier conteneur (labo final ter: le `docker ps` du compte
#:    est parti 0,2 s avant `stop_orphans`, deux fois). C'est la seconde commande Docker de
#:    la décision, et la dernière.
#:
#: Une condition manque: la salle part hors ligne, comme avant l'atelier. La section Net de
#: config.yml n'est pas écrite, et rpcn.yml et le correctif qu'un départ précédent a
#: laissés sont retirés. Un titre hors de PROFILS_LBP n'est pas touché du tout: aucune
#: ligne, aucun retrait (un correctif que le propriétaire poserait pour un autre jeu
#: reste le sien). Une ligne du journal du worker dit en ligne ou hors ligne, la
#: condition qui manque et le sort du profil modèle (`dire_l_atelier`); jamais un nom de
#: compte, jamais un mot de passe.
#:
#: Ce qui n'est pas « hors ligne » mais un refus, avant toute écriture: un `lbp.json` hors
#: de sa forme (comme une clé `licences` fausse, D76), un fichier de compte hors de sa
#: forme ou lisible par d'autres, un correctif dont l'empreinte n'est pas celle de
#: `lbp.json`, un profil modèle qui ne tient pas son manifeste. Un fichier de l'opérateur
#: qui ment est une erreur à lire, pas une partie à jouer autrement.
#:
#: LE PROFIL MODÈLE (décision 6, « communauté débloquée »). Une personne qui n'a pas
#: encore de dossier `<profil>_USER1` dans son emplacement reçoit celui du modèle de son
#: titre, copié une fois, avant le partage (la salle qui écrit le prête alors comme le
#: sien). Jamais par-dessus un dossier qui existe, quel qu'il soit; jamais pendant qu'une
#: salle tuée le tient encore prêté au partage (le registre PRETS nomme cet emplacement et
#: son jeton): la salle qui écrit le rendra, et le départ suivant n'aura rien à copier.
#: Les conditions 3 et 4 n'y comptent pas: une personne sans compte ou un réseau absent
#: jouent hors ligne avec le même départ, et le profil qu'un jeu crée seul ne recevrait
#: plus jamais le modèle.
PROFILS_LBP = {"BCES00611": "BCES00141", "BCES00850": "BCES00850", "BCES01663": "BCES01663"}
#: La clé de ps3.json et le dossier, à côté de ps3.json, où vit le fichier qu'elle nomme.
CLE_LBP = "lbp"
DOSSIER_LBP = "lbp"
#: Le nom de ce fichier: un nom seul, jamais un chemin.
NOM_LBP = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\.json")
#: lbp.json et un fichier de compte pèsent quelques centaines d'octets.
LBP_MAX = 64 << 10
COMPTE_MAX = 4096
#: Les clés de lbp.json, toutes exigées; une autre clé est ignorée (un outil d'opérateur
#: peut en ajouter sans arrêter les salles).
CHEMINS_LBP = ("dossier_correctif", "modeles", "comptes")
#: Les deux fichiers du correctif, et là où RPCS3 les lit dans l'emplacement:
#: <config>/patches/imported_patch.yml et <config>/patch_config.yml (bin_patch.cpp:130-151
#: et 895-900 de la 26c0f450, relus par le labo lbp-niveaux/serveur, rapport section 4).
CORRECTIF = {
    "imported_patch.yml": (*RPCS3, "patches", "imported_patch.yml"),
    "patch_config.yml": (*RPCS3, "patch_config.yml"),
}
#: Au labo: 6 589 et 740 octets.
CORRECTIF_MAX = 1 << 20
#: Là où RPCS3 lit son compte RPCN (« rpcn: Loading RPCN config. Path:
#: /run-data/home/.config/rpcs3/rpcn.yml », journaux du labo lbp-niveaux/serveur).
RPCN_YML = (*RPCS3, "rpcn.yml")
#: La section Net du labo (serveur/outils/salle.py, `NET`), écrite après la section Video
#: de CONFIG_YML. Ses six clés sont dans CLES_IMPOSEES: un réglage par jeu ne les défait pas.
NET_YML = (
    "Net:\n"
    "  Internet enabled: Connected\n"
    "  DNS address: 8.8.8.8\n"
    '  IP swap list: ""\n'
    "  UPNP Enabled: false\n"
    "  PSN status: RPCN\n"
    "  Clans Enabled: false\n"
)
#: Un NPID: 3 à 16 caractères parmi A-Z a-z 0-9 _ - (rpcn.txt:43 du labo).
NPID = re.compile(r"[A-Za-z0-9_-]{3,16}")
#: La forme dérivée du mot de passe que rpcn.yml attend: PBKDF2-SHA3-256, 200 000 tours,
#: sel de RPCS3, en hexadécimal majuscule (serveur/outils/rpcn_comptes.py du labo).
MOT_DE_PASSE = re.compile(r"[0-9A-F]{64}")
EMPREINTE = re.compile(r"[0-9a-f]{64}")
#: Le manifeste d'un modèle, à côté de son dossier `<profil>_USER1`: {"fichiers":
#: {"<profil>_USER1/USRDIR/bigfart8": "<sha256>", ...}}, chemins relatifs au dossier du
#: modèle, comme profil/profils/modele-lbp3.sha256 du labo (sans son « ./ »).
MANIFESTE = "manifeste.json"
MANIFESTE_MAX = 1 << 20
#: Un nom de fichier ou de dossier du modèle. Le modèle LBP3 du labo: PARAM.SFO,
#: ICON0.PNG, USRDIR/bigfart8, USRDIR/littlefart14.
NOM_DU_MODELE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
#: Les fichiers d'un modèle, au plus, et leur poids: le modèle LBP3 du labo en tient 4, et
#: son profil de 61 niveaux pèse 43,6 Mo (profil/rapport.md:231). Seize fichiers, 128 Mio
#: chacun et 256 Mio en tout laissent de la marge et bornent ce que l'hôte copie.
MODELE_FICHIERS_MAX = 16
MODELE_FICHIER_MAX = 128 << 20
MODELE_MAX = 256 << 20
MODELE_PROFONDEUR = 4
#: Le dossier où la copie s'écrit, renommé d'un coup en `<profil>_USER1` quand elle est
#: entière et vérifiée: une salle tuée au milieu ne laisse jamais un profil coupé.
PROVISOIRE_MODELE = ".{}.modele-partiel"
#: La variable qui dit au lanceur que la salle est en ligne: rpcs3.sh vérifie alors que
#: RPCS3 applique le correctif et se connecte à RPCN (deux lignes `--reglage`).
VARIABLE_EN_LIGNE = "NEL3AB_RPCS3_EN_LIGNE"
#: Les raisons d'une salle hors ligne, par condition.
SANS_CLE_LBP = "ps3.json ne porte pas la clé lbp"
SANS_PERSONNE = "la partie n'est à personne (neuve ou debloquee)"
SANS_COMPTE = "cette personne n'a pas de compte"
COMPTE_EN_PARTIE = "compte déjà en partie dans une autre salle"
COMPTE_INCONNU = "docker ne dit pas si le compte est en partie dans une autre salle"


class Atelier(NamedTuple):
    """Ce que lbp.json dit (contrat du 7 décembre 2026, section 3.2)."""

    reseau: str
    porteur: str
    rpcn: str
    #: L'empreinte de chaque fichier du correctif, par nom (CORRECTIF).
    correctif: dict[str, str]
    dossier_correctif: Path
    modeles: Path
    comptes: Path


class Compte(NamedTuple):
    """Le compte RPCN d'une personne. Jamais affiché: `repr` ne montre aucun champ."""

    npid: str
    mot_de_passe: str

    def __repr__(self) -> str:
        return "Compte(…)"


class Modele(NamedTuple):
    """Un profil modèle vérifié: son dossier, le nom `<profil>_USER1`, et l'empreinte de
    chaque fichier, par chemin relatif à `<profil>_USER1`."""

    dossier: Path
    nom: str
    fichiers: dict[str, str]


class EnLigne(NamedTuple):
    """La décision d'une salle LittleBigPlanet, prise avant toute écriture."""

    #: La condition qui manque (2, 3, 4 ou 5), None en ligne.
    condition: int | None
    raison: str | None
    atelier: Atelier | None = None
    compte: Compte | None = None
    #: Les octets vérifiés de chaque fichier du correctif, par nom (en ligne seulement).
    correctif: dict[str, bytes] | None = None
    #: Le modèle à copier, ou None; et ce que la ligne du journal dira du profil.
    modele: Modele | None = None
    profil: str | None = None

    @property
    def en_ligne(self) -> bool:
        return self.condition is None


def chemin_absolu(valeur: object, cle: str) -> Path:
    """Un chemin absolu déjà normalisé (ni `..`, ni `//`, ni `/` final), ou un refus.

    `normpath` garde deux barres en tête, que POSIX laisse à l'implémentation: elles sont
    refusées à part, comme partout ailleurs dans le chemin."""
    if (
        not isinstance(valeur, str)
        or not valeur.startswith("/")
        or valeur.startswith("//")
        or os.path.normpath(valeur) != valeur
    ):
        raise ValueError(f"lbp.json: {cle} must be an absolute normalized path, not {valeur!r}")
    return Path(valeur)


def lire_l_atelier(contexte: Contexte) -> Atelier | None:
    """lbp.json, que la clé `lbp` de ps3.json nomme dans le dossier `lbp/` à côté de
    ps3.json; None sans la clé (la salle d'avant). Hors de sa forme: un refus, avant tout."""
    nom = contexte.config.get(CLE_LBP)
    if nom is None:
        return None
    if not isinstance(nom, str) or not NOM_LBP.fullmatch(nom):
        raise ValueError(f"lbp must be a file name like lbp.json, not {nom!r}")
    if contexte.configuration is None:
        raise ValueError("lbp is set, but the room does not know where its configuration lives")
    dossier = contexte.configuration.parent / DOSSIER_LBP
    fd = ouvrir_dossier(dossier)
    if fd is None:
        raise ValueError(f"lbp: {dossier} is not a folder")
    try:
        octets = lire_sans_lien(fd, nom, LBP_MAX, dossier / nom)
    finally:
        os.close(fd)
    try:
        brut = json.loads(octets)
    except ValueError:
        raise ValueError(f"{dossier / nom} is not JSON") from None
    if not isinstance(brut, dict):
        raise ValueError(f"{dossier / nom} is not a JSON object")
    reseau, porteur, rpcn = brut.get("reseau"), brut.get("porteur"), brut.get("rpcn")
    if not isinstance(reseau, str) or not NOM_DE_RESEAU.fullmatch(reseau):
        raise ValueError(f"lbp.json: reseau must be a Docker network name, not {reseau!r}")
    if not isinstance(porteur, str) or not IMAGE_PAR_EMPREINTE.fullmatch(porteur):
        raise ValueError(f"lbp.json: porteur must be name@sha256:<64 hex>, not {porteur!r}")
    try:
        adresse = str(ipaddress.IPv4Address(rpcn))
    except (TypeError, ValueError):
        adresse = None
    if adresse is None or adresse != rpcn:
        raise ValueError(f"lbp.json: rpcn must be an IPv4 address, not {rpcn!r}")
    correctif = brut.get("correctif")
    if (
        not isinstance(correctif, dict)
        or sorted(correctif) != sorted(CORRECTIF)
        or not all(isinstance(e, str) and EMPREINTE.fullmatch(e) for e in correctif.values())
    ):
        raise ValueError(
            f"lbp.json: correctif must give the sha256 of {' and '.join(CORRECTIF)}, in lower case"
        )
    chemins = {cle: chemin_absolu(brut.get(cle), cle) for cle in CHEMINS_LBP}
    return Atelier(reseau, porteur, rpcn, dict(correctif), **chemins)


def lire_le_compte(atelier: Atelier, slot: Path) -> Compte | None:
    """Le compte de la personne de l'emplacement, `<comptes>/<personne>.json`, ou None s'il
    n'existe pas ou que l'emplacement n'est à personne. La personne de `joueur-<clé>-s<n>`
    est `joueur-<clé>` (`emplacement.personne`): une sauvegarde de plus ne demande pas un
    autre compte, et `comptes` n'en écrit qu'un par personne.

    Un secret de l'opérateur: un fichier ordinaire, lu sans suivre de lien, que ni le
    groupe ni les autres ne lisent (mode 600). Hors de ça, ou hors de sa forme, un refus:
    un NPID ou un mot de passe qui ne sont pas de leur forme iraient tels quels dans
    rpcn.yml."""
    ouvert = ouvrir_le_compte(atelier, slot)
    if ouvert is None:
        return None
    fd, lieu = ouvert
    try:
        return compte_du_descripteur(fd, lieu)
    finally:
        os.close(fd)


def ouvrir_le_compte(atelier: Atelier, slot: Path) -> tuple[int, Path] | None:
    """Le descripteur du fichier de compte de la personne de l'emplacement, et son chemin;
    None s'il n'existe pas ou que l'emplacement n'est à personne. En lecture seule, sans
    suivre de lien, et fermé à l'exec: un programme que la salle lance ne le garde pas."""
    qui = personne(slot.name)
    if qui is None:
        return None
    fd = ouvrir_dossier(atelier.comptes)
    if fd is None:
        raise ValueError(f"lbp.json: comptes {atelier.comptes} is not a folder")
    nom = f"{qui}.json"
    lieu = atelier.comptes / nom
    try:
        try:
            lu = os.open(nom, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=fd)
        except FileNotFoundError:
            return None
        except OSError as erreur:
            if erreur.errno == errno.ELOOP:
                raise OSError(errno.ELOOP, REFUS, str(lieu)) from erreur
            raise
    finally:
        os.close(fd)
    return lu, lieu


def compte_du_descripteur(fd: int, lieu: Path) -> Compte:
    """Le compte que tient le descripteur ouvert `fd`, lu depuis son début, sans le fermer."""
    etat = os.fstat(fd)
    if not stat.S_ISREG(etat.st_mode):
        raise ValueError(f"{lieu} is not a regular file")
    if stat.S_IMODE(etat.st_mode) & 0o077:
        raise ValueError(f"{lieu} is readable by others: an account file is mode 600")
    octets = os.pread(fd, COMPTE_MAX + 1, 0)
    if len(octets) > COMPTE_MAX:
        raise ValueError(f"{lieu} is larger than {COMPTE_MAX} bytes")
    try:
        brut = json.loads(octets)
    except ValueError:
        raise ValueError(f"{lieu} is not JSON") from None
    npid = brut.get("npid") if isinstance(brut, dict) else None
    mot_de_passe = brut.get("mot_de_passe") if isinstance(brut, dict) else None
    # Le message ne cite jamais la valeur lue: ce serait un nom de compte, ou un secret.
    if not isinstance(npid, str) or not NPID.fullmatch(npid):
        raise ValueError(f"{lieu}: npid is not 3 to 16 of A-Z a-z 0-9 _ -")
    if not isinstance(mot_de_passe, str) or not MOT_DE_PASSE.fullmatch(mot_de_passe):
        raise ValueError(f"{lieu}: mot_de_passe is not 64 upper case hex digits")
    return Compte(npid, mot_de_passe)


def lire_le_correctif(atelier: Atelier) -> dict[str, bytes]:
    """Les octets de chaque fichier du correctif, d'empreinte celle de lbp.json, ou un
    refus: aucun autre contenu n'entre dans un emplacement (le correctif publié de LBP3,
    qui écrit en 0x00d8429c et 0x00d842ec, l'a fait planter à 4:03 au labo)."""
    fd = ouvrir_dossier(atelier.dossier_correctif)
    if fd is None:
        raise ValueError(f"lbp.json: dossier_correctif {atelier.dossier_correctif} is not a folder")
    lus = {}
    try:
        for nom, attendue in atelier.correctif.items():
            octets = lire_sans_lien(fd, nom, CORRECTIF_MAX, atelier.dossier_correctif / nom)
            if hashlib.sha256(octets).hexdigest() != attendue:
                raise ValueError(
                    f"{atelier.dossier_correctif / nom} is not the patch lbp.json names "
                    f"(sha256 {attendue[:12]}…): the room does not apply another"
                )
            lus[nom] = octets
    finally:
        os.close(fd)
    return lus


def fichiers_du_modele(dossier: int, prefixe: str, profondeur: int, trouves: dict) -> int:
    """Chaque fichier ordinaire sous le dossier ouvert en `dossier`, par chemin relatif
    (`prefixe/...`), sans suivre de lien; rend leur nombre. Un lien, un fichier spécial, un
    dossier sans aucun fichier (la copie ne le referait pas), un nom hors de NOM_DU_MODELE
    ou trop de niveaux ou de fichiers: un refus."""
    nombre = 0
    for nom in sorted(os.listdir(dossier)):
        relatif = f"{prefixe}/{nom}"
        if not NOM_DU_MODELE.fullmatch(nom):
            raise ValueError(f"profile template entry {relatif!r} has a name the room refuses")
        mode = os.stat(nom, dir_fd=dossier, follow_symlinks=False).st_mode
        if stat.S_ISREG(mode):
            trouves[relatif] = None
            nombre += 1
            if len(trouves) > MODELE_FICHIERS_MAX:
                raise ValueError(f"profile template holds more than {MODELE_FICHIERS_MAX} files")
        elif stat.S_ISDIR(mode):
            if profondeur <= 0:
                raise ValueError(
                    f"profile template folder {relatif!r} is deeper than {MODELE_PROFONDEUR} levels"
                )
            sous = os.open(nom, DOSSIER, dir_fd=dossier)
            try:
                if fichiers_du_modele(sous, relatif, profondeur - 1, trouves) == 0:
                    raise ValueError(f"profile template folder {relatif!r} holds no file")
                nombre += 1
            finally:
                os.close(sous)
        else:
            raise ValueError(f"profile template entry {relatif!r} is not a file or a folder")
    return nombre


def lire_un_fichier_du_modele(racine: int, relatif: str, lieu: Path) -> bytes:
    """Les octets de `relatif` sous le dossier ouvert en `racine`, chaque niveau ouvert sans
    suivre de lien, MODELE_FICHIER_MAX au plus."""
    *parties, nom = relatif.split("/")
    fd = os.dup(racine)
    try:
        for partie in parties:
            suivant = os.open(partie, DOSSIER, dir_fd=fd)
            os.close(fd)
            fd = suivant
        return lire_sans_lien(fd, nom, MODELE_FICHIER_MAX, lieu)
    finally:
        os.close(fd)


def verifier_le_modele(modeles: Path, profil: str) -> Modele:
    """Le modèle du titre de profil `profil`, vérifié fichier par fichier contre son
    manifeste, ou un refus. Le dossier `<profil>_USER1` ne tient que les fichiers du
    manifeste, chacun de son empreinte; aucun lien, aucun autre contenu."""
    dossier = modeles / profil
    nom = f"{profil}_USER1"
    fd = ouvrir_dossier(dossier)
    if fd is None:
        raise ValueError(f"no profile template for {profil}: {dossier} is not a folder")
    try:
        brut = json.loads(lire_sans_lien(fd, MANIFESTE, MANIFESTE_MAX, dossier / MANIFESTE))
        fichiers = brut.get("fichiers") if isinstance(brut, dict) else None
        if (
            not isinstance(fichiers, dict)
            or not fichiers
            or not all(isinstance(e, str) and EMPREINTE.fullmatch(e) for e in fichiers.values())
        ):
            raise ValueError(f"{dossier / MANIFESTE}: fichiers must map paths to sha256")
        racine = ouvrir_dossier(dossier, nom)
        if racine is None:
            raise ValueError(f"profile template {dossier / nom} is not a folder")
        try:
            trouves: dict[str, None] = {}
            fichiers_du_modele(racine, nom, MODELE_PROFONDEUR, trouves)
            if sorted(trouves) != sorted(fichiers):
                raise ValueError(
                    f"profile template {dossier / nom} does not hold exactly the files of "
                    f"{MANIFESTE}: {sorted(set(trouves) ^ set(fichiers))}"
                )
            total = 0
            for relatif, attendue in fichiers.items():
                octets = lire_un_fichier_du_modele(
                    racine, relatif.split("/", 1)[1], dossier / relatif
                )
                total += len(octets)
                if total > MODELE_MAX:
                    raise ValueError(
                        f"profile template {dossier / nom} weighs more than {MODELE_MAX} bytes"
                    )
                if hashlib.sha256(octets).hexdigest() != attendue:
                    raise ValueError(
                        f"profile template file {dossier / relatif} is not the one "
                        f"{MANIFESTE} names"
                    )
        finally:
            os.close(racine)
    except json.JSONDecodeError:
        raise ValueError(f"{dossier / MANIFESTE} is not JSON") from None
    finally:
        os.close(fd)
    return Modele(dossier, nom, {r.split("/", 1)[1]: e for r, e in fichiers.items()})


def pret_en_attente(slot: Path) -> str | None:
    """Pourquoi le modèle ne se copie pas maintenant, ou None: le registre d'une salle tuée
    nomme cet emplacement et le jeton qu'il tient encore. Ses dossiers sont alors encore au
    partage, et la salle qui écrit les lui rendra (`rendre_les_prets`); un modèle copié
    avant les y mettrait de côté. Un registre qui nomme cet emplacement sans son jeton va
    à l'archive d'une partie neuve, jamais ici: la copie ne gêne rien."""
    try:
        pret = lire_les_prets(slot.parent / PARTAGE)
    except (OSError, ValueError):
        return "registre_illisible"
    if pret is None or pret.emplacement != slot.name:
        return None
    fd = ouvrir_dossier(slot)
    if fd is None:
        return None
    try:
        return "pret_en_attente" if jeton_de(fd, slot) == pret.jeton else None
    finally:
        os.close(fd)


def profil_present(slot: Path, nom: str) -> bool:
    """`nom` existe dans le dev_hdd0/game de l'emplacement, quoi qu'il soit (lien compris)."""
    sans_lien(slot, *PARTAGES["game"])
    fd = ouvrir_dossier(slot, *PARTAGES["game"])
    if fd is None:
        return False
    try:
        return existe(fd, nom)
    finally:
        os.close(fd)


def decider_l_atelier(contexte: Contexte) -> EnLigne | None:
    """En ligne ou hors ligne, et le modèle à copier: tous les contrôles, avant toute
    écriture. None pour un titre qui n'est pas un LittleBigPlanet (condition 1)."""
    profil = PROFILS_LBP.get(contexte.titre.upper())
    if profil is None:
        return None
    slot = contexte.emplacement
    atelier = lire_l_atelier(contexte)
    if atelier is None:
        return EnLigne(2, SANS_CLE_LBP)
    # Le modèle d'abord: il ne dépend ni du compte ni du réseau (décision 6).
    modele, etat = None, None
    a_quelqu_un = personne(slot.name) is not None
    if a_quelqu_un:
        nom = f"{profil}_USER1"
        etat = pret_en_attente(slot)
        if etat is None:
            if profil_present(slot, nom):
                etat = "deja_la"
            else:
                modele, etat = verifier_le_modele(atelier.modeles, profil), "copie"
    if not a_quelqu_un:
        return EnLigne(3, SANS_PERSONNE, atelier, modele=modele, profil=etat)
    compte = lire_le_compte(atelier, slot)
    if compte is None:
        return EnLigne(3, SANS_COMPTE, atelier, modele=modele, profil=etat)
    correctif = lire_le_correctif(atelier)
    raison = etat_du_reseau(
        atelier.reseau, executer(["docker", "network", "inspect", atelier.reseau])
    )
    if raison is not None:
        return EnLigne(4, raison, atelier, modele=modele, profil=etat)
    raison = tenir_le_compte(atelier, slot, compte, contexte.tenus, contexte.pads.parent)
    if raison is not None:
        return EnLigne(5, raison, atelier, modele=modele, profil=etat)
    return EnLigne(None, None, atelier, compte, correctif, modele, etat)


def etiquette_du_compte(compte: Compte) -> str:
    """La valeur de l'étiquette ETIQUETTE_COMPTE du porteur: les 16 premiers chiffres
    hexadécimaux du sha256 du NPID préfixé. Le même compte donne la même valeur dans toutes
    les salles; ni le NPID, ni la clé de la personne n'y sont en clair."""
    return hashlib.sha256(b"nel3ab-lbp-compte\0" + compte.npid.encode()).hexdigest()[:16]


def porteurs_d_autres_salles(compte: Compte, salle: Path) -> list[str] | None:
    """Les salles, autres que `salle`, dont un porteur en marche (pause comprise: `docker
    ps` sans `--all`) porte l'étiquette de ce compte; None si docker ne répond pas. Une
    ligne vide est un porteur sans étiquette de salle: une autre salle, faute de mieux."""
    reponse = executer(
        [
            "docker",
            "ps",
            "--filter",
            f"label={ETIQUETTE_COMPTE}={etiquette_du_compte(compte)}",
            "--format",
            f'{{{{.Label "{ROOM_LABEL}"}}}}',
        ]
    )
    if reponse.returncode != 0:
        return None
    return [ligne for ligne in reponse.stdout.splitlines() if ligne != str(salle)]


def tenir_le_compte(
    atelier: Atelier, slot: Path, compte: Compte, tenus: contextlib.ExitStack, salle: Path
) -> str | None:
    """Le compte de la personne, tenu pour toute la vie de la salle (condition 5): un verrou
    exclusif (flock) sur son fichier, pris sans attendre et rendu quand `principal` ferme
    `tenus`, après l'arrêt des conteneurs et le retrait de rpcn.yml. None quand il est tenu;
    sinon la raison de partir hors ligne, verrou rendu. Le verrou va avec le descripteur,
    ouvert fermé à l'exec: un programme que la salle lance (le client docker du moteur vit
    toute la partie) ne le garde pas après elle. Le fichier tenu est relu: il doit dire le
    compte déjà lu, sinon un fichier remplacé entre-temps aurait son verrou à lui.

    Le verrou pris, le porteur d'une autre salle sous l'étiquette du compte (B4, voir les
    cinq conditions) fait aussi partir hors ligne. Un docker qui ne répond pas aussi, avec
    sa propre raison: comme pour la condition 4, hors ligne est l'état qui ne peut ni
    connecter le compte deux fois ni faire mourir RPCS3, et la partie se joue; un refus
    arrêterait une partie jouable, et si docker est vraiment tombé, la salle refusera de
    toute façon à son premier `docker run`."""
    ouvert = ouvrir_le_compte(atelier, slot)
    if ouvert is None:
        raise ValueError(f"the account of {slot.name} disappeared while the room read it")
    fd, lieu = ouvert
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return COMPTE_EN_PARTIE
        if compte_du_descripteur(fd, lieu) != compte:
            raise ValueError(f"{lieu} changed while the room read it")
        ailleurs = porteurs_d_autres_salles(compte, salle)
    except BaseException:
        with contextlib.suppress(OSError):
            os.close(fd)
        raise
    if ailleurs is None or ailleurs:
        os.close(fd)
        return COMPTE_INCONNU if ailleurs is None else COMPTE_EN_PARTIE
    tenus.callback(os.close, fd)
    return None


def creer_le_fichier(dossier: int, nom: str, octets: bytes) -> str:
    """`octets` dans un fichier neuf `nom` du dossier ouvert en `dossier`, sans suivre de
    lien, synchronisé; rend son empreinte."""
    fd = os.open(
        nom,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o644,
        dir_fd=dossier,
    )
    try:
        vue = memoryview(octets)
        while vue:
            vue = vue[os.write(fd, vue) :]
        os.fsync(fd)
    finally:
        os.close(fd)
    return hashlib.sha256(octets).hexdigest()


def retirer_le_provisoire(jeu: int, nom: str, lieu: Path) -> None:
    """Le dossier provisoire d'une copie coupée, retiré sans rien suivre: un lien ou un
    fichier à sa place part comme une entrée, un dossier après avoir été mesuré (VIDER_MAX)."""
    nature_lue = nature(jeu, nom)
    if nature_lue == "absente":
        return
    if nature_lue != "un dossier":
        os.unlink(nom, dir_fd=jeu)
        return
    fd = os.open(nom, DOSSIER, dir_fd=jeu)
    try:
        try:
            mesurer(fd, VIDER_PROFONDEUR, VIDER_MAX)
        except ValueError as refus:
            raise ValueError(f"{lieu}: {refus}") from None
        vider(fd, VIDER_PROFONDEUR)
    finally:
        os.close(fd)
    os.rmdir(nom, dir_fd=jeu)


def copier_le_modele(slot: Path, modele: Modele) -> str:
    """Le modèle dans le dev_hdd0/game de l'emplacement, sous `<profil>_USER1`: écrit dans
    un dossier provisoire, chaque octet relu de la source et revérifié (le modèle peut avoir
    changé depuis `verifier_le_modele`), puis renommé d'un coup. Jamais par-dessus un dossier
    qui existe: s'il est apparu entre-temps, la copie est retirée et le sien reste."""
    jeu = descendre(slot, PARTAGES["game"])
    provisoire = PROVISOIRE_MODELE.format(modele.nom)
    try:
        retirer_le_provisoire(jeu, provisoire, slot.joinpath(*PARTAGES["game"], provisoire))
        os.mkdir(provisoire, 0o755, dir_fd=jeu)
        source = ouvrir_dossier(modele.dossier, modele.nom)
        if source is None:
            raise ValueError(f"profile template {modele.dossier / modele.nom} disappeared")
        try:
            for relatif, attendue in sorted(modele.fichiers.items()):
                *parties, nom = relatif.split("/")
                cible = descendre(slot, (*PARTAGES["game"], provisoire, *parties))
                try:
                    octets = lire_un_fichier_du_modele(source, relatif, modele.dossier / relatif)
                    if creer_le_fichier(cible, nom, octets) != attendue:
                        raise ValueError(
                            f"profile template file {modele.dossier / relatif} changed while it "
                            "was copied: nothing was copied"
                        )
                finally:
                    os.close(cible)
        finally:
            os.close(source)
        if existe(jeu, modele.nom):
            retirer_le_provisoire(jeu, provisoire, slot.joinpath(*PARTAGES["game"], provisoire))
            return "deja_la"
        try:
            os.rename(provisoire, modele.nom, src_dir_fd=jeu, dst_dir_fd=jeu)
        except OSError as erreur:
            # Apparu entre le contrôle et le renommage, et plein: rien n'est remplacé.
            if erreur.errno not in (errno.EEXIST, errno.ENOTEMPTY, errno.ENOTDIR):
                raise
            retirer_le_provisoire(jeu, provisoire, slot.joinpath(*PARTAGES["game"], provisoire))
            return "deja_la"
        os.fsync(jeu)
        return "copie"
    except BaseException:
        with contextlib.suppress(OSError, ValueError):
            retirer_le_provisoire(jeu, provisoire, slot.joinpath(*PARTAGES["game"], provisoire))
        raise
    finally:
        os.close(jeu)


def ecrire_octets(slot: Path, chemin: tuple[str, ...], octets: bytes, mode: int = 0o644) -> None:
    """`ecrire`, en octets et au mode donné, posé avant le premier octet: un lien sur le
    chemin est refusé sous son nom, rien n'est suivi (D36)."""
    sans_lien(slot, *chemin)
    with ouvrir_sans_lien(slot, *chemin, mode="wb") as fichier:
        os.fchmod(fichier.fileno(), mode)
        fichier.write(octets)


def rpcn_yml(compte: Compte, hote: str) -> str:
    """rpcn.yml du labo (serveur/outils/salle.py:262-269), le NPID et le mot de passe entre
    guillemets: leurs formes (NPID, MOT_DE_PASSE) n'ont rien à y échapper."""
    return (
        "Version: 2\n"
        f"Host: {hote}\n"
        f'NPID: "{compte.npid}"\n'
        f'Password: "{compte.mot_de_passe}"\n'
        'Token: ""\n'
        f'Hosts: "nel3ab|{hote}"\n'
        "Experimental IPv6 support: false\n"
    )


def ecrire_l_atelier(slot: Path, decision: EnLigne | None, tenus: contextlib.ExitStack) -> None:
    """En ligne: rpcn.yml (mode 600) et le correctif. Hors ligne: ceux d'un départ précédent
    retirés. Un titre qui n'est pas un LittleBigPlanet: rien. rpcn.yml porte le mot de
    passe dérivé: il est retiré après la partie, quand `principal` ferme `tenus`, après
    l'arrêt des conteneurs. Une salle tuée le laisse dans l'emplacement jusqu'à son départ
    suivant; et si ce départ est une « partie neuve », le worker a d'abord rangé tout
    l'emplacement dans HISTORIQUE, rpcn.yml compris: chaque départ d'une personne retire
    donc aussi ceux des archives de son emplacement (`retirer_les_rpcn_des_archives`)."""
    if decision is None:
        return
    if personne(slot.name) is not None:
        dire_les_archives(retirer_les_rpcn_des_archives(slot))
    if not decision.en_ligne:
        for chemin in (RPCN_YML, *CORRECTIF.values()):
            retirer(slot, chemin)
        return
    tenus.callback(retirer_apres_la_partie, slot, RPCN_YML)
    ecrire_octets(slot, RPCN_YML, rpcn_yml(decision.compte, decision.atelier.rpcn).encode(), 0o600)
    for nom, chemin in CORRECTIF.items():
        ecrire_octets(slot, chemin, decision.correctif[nom])


def retirer_les_rpcn_des_archives(slot: Path) -> tuple[int, list[str]]:
    """Le rpcn.yml que chaque archive de CET emplacement (`<titre>/history/<emplacement>-
    <chiffres>`, rangée par une « partie neuve », personal.rs) tient encore, retiré. Rend
    le nombre retiré et les archives où un lien était à sa place, laissé où il est.

    Chaque niveau s'ouvre depuis le précédent sans suivre de lien (D36): l'archive est
    l'ancien emplacement, que le conteneur du moteur montait en écriture, et un lien qu'il
    y a laissé n'est jamais suivi. Les archives d'une autre personne, et celles d'une autre
    sauvegarde de la même personne (`<emplacement>-s<n>-<chiffres>`), ne sont pas lues."""
    titre = ouvrir_dossier(slot.parent)
    if titre is None:
        return 0, []
    retires, liens = 0, []
    try:
        try:
            historique = os.open(HISTORIQUE, DOSSIER, dir_fd=titre)
        except OSError as erreur:
            if erreur.errno in ABSENT:
                return 0, []
            raise
        try:
            forme = re.compile(re.escape(slot.name) + r"-[0-9]+")
            for nom in sorted(n for n in os.listdir(historique) if forme.fullmatch(n)):
                fd = descendre_sans_lien(historique, (nom, *RPCN_YML[:-1]))
                if fd is None:
                    continue
                try:
                    try:
                        mode = os.stat(RPCN_YML[-1], dir_fd=fd, follow_symlinks=False).st_mode
                    except FileNotFoundError:
                        continue
                    if not stat.S_ISREG(mode):
                        liens.append(nom)
                        continue
                    os.unlink(RPCN_YML[-1], dir_fd=fd)
                    retires += 1
                finally:
                    os.close(fd)
        finally:
            os.close(historique)
    finally:
        os.close(titre)
    return retires, liens


def descendre_sans_lien(racine: int, parties: tuple[str, ...]) -> int | None:
    """Le descripteur de `parties` sous le dossier ouvert en `racine`, chaque niveau ouvert
    depuis le précédent sans suivre de lien; None si un niveau manque, est un lien ou n'est
    pas un dossier. Ne crée rien."""
    fd = os.dup(racine)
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


def dire_les_archives(retires_et_liens: tuple[int, list[str]]) -> None:
    """Une ligne du journal du worker si une archive tenait un rpcn.yml; aucune sinon. Le
    nom d'une archive porte celui de l'emplacement, déjà dans ce journal; jamais le compte."""
    retires, liens = retires_et_liens
    if not retires and not liens:
        return
    ligne = {"rpcn_yml_des_archives": {"retires": retires, "liens_laisses": liens}}
    sys.stderr.write(json.dumps(ligne, ensure_ascii=False) + "\n")
    sys.stderr.flush()


def retirer_apres_la_partie(slot: Path, chemin: tuple[str, ...]) -> None:
    """`retirer`, sans lever: la salle s'arrête, parfois sur une autre erreur, qu'un échec
    ici ne doit pas remplacer. Il va sur la sortie d'erreur, que le journal du worker garde."""
    try:
        retirer(slot, chemin)
    except OSError as erreur:
        sys.stderr.write(
            json.dumps(
                {"non_retire_rpcs3": "/".join(chemin), "raison": str(erreur)}, ensure_ascii=False
            )
            + "\n"
        )
        sys.stderr.flush()


def dire_l_atelier(decision: EnLigne | None) -> None:
    """La ligne du journal du worker d'une salle LittleBigPlanet: en ligne ou hors ligne, la
    condition qui manque, et le sort du profil modèle. Jamais un nom de compte ni un mot de
    passe: la décision n'en passe aucun ici."""
    if decision is None:
        return
    ligne = {"lbp_rpcs3": "en_ligne" if decision.en_ligne else "hors_ligne"}
    if not decision.en_ligne:
        ligne |= {"condition": decision.condition, "raison": decision.raison}
    ligne["profil"] = decision.profil
    sys.stderr.write(json.dumps(ligne, ensure_ascii=False) + "\n")
    sys.stderr.flush()


def porteur_de(decision: EnLigne | None) -> Porteur | None:
    """Le porteur du plan: seulement en ligne."""
    if decision is None or not decision.en_ligne:
        return None
    return Porteur(
        decision.atelier.reseau,
        decision.atelier.porteur,
        compte=etiquette_du_compte(decision.compte),
    )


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
    # L'atelier LittleBigPlanet (ADR D81), le dernier des contrôles: sa lecture du réseau
    # et celle des porteurs du compte sont les seules commandes Docker avant les écritures,
    # et un refus plus haut n'en lance aucune. None pour tout autre titre.
    atelier = decider_l_atelier(contexte)
    en_ligne = atelier is not None and atelier.en_ligne
    par_jeu = (*PAR_JEU, f"config_{serie}.yml")
    environment = [
        *engine_environment(config),
        "-e",
        f"NEL3AB_CAPTURES_S={captures_s(config)}",
        *(["-e", "NEL3AB_SWAY_X11=1"] if contexte.fiche.display == "x11" else []),
        *mangohud(config),
        *(["-e", f"{VARIABLE_DU_JEU}={dans_le_conteneur(par_jeu)}"] if reglages else []),
        *(["-e", f"{VARIABLE_EN_LIGNE}=1"] if en_ligne else []),
    ]
    creer_sans_lien(slot, *DEV_FLASH)
    # Le profil modèle avant le partage: la salle qui écrit prête alors ce dossier au
    # partage comme celui de toute personne (`preparer_les_personnels`).
    if atelier is not None and atelier.modele is not None:
        atelier = atelier._replace(profil=copier_le_modele(slot, atelier.modele))
    partage = partager(contexte, [contenu.dossier for contenu in contenus])
    ecrire(slot, (*RPCS3, "config.yml"), CONFIG_YML + (NET_YML if en_ligne else ""))
    ecrire_l_atelier(slot, atelier, contexte.tenus)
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
    if partage.disposition is not None:
        sys.stderr.write(json.dumps(partage.disposition, ensure_ascii=False) + "\n")
    sys.stderr.flush()
    dire_l_atelier(atelier)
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
        porteur_de(atelier),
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
    est l'installation du jeu, une copie privée, un contenu ou la disposition C
    (ses liens, sa copie d'EBOOT.BIN, son output), qui se refont.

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
    elaguer(slot, (target.name,))
    return target


def choisir(config: dict, titre: str) -> dict:
    """Un seul moteur pour tous les jeux PlayStation 3."""
    return config
