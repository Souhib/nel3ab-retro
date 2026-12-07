"""PCSX2 pour la salle PlayStation 2: disque, BIOS, PCSX2.ini, multitap, copie.

Né sur le socle (moteurs/socle/salle.py), sans ancien script: `docker/ps2-room.py`
n'est qu'une enveloppe qui appelle `principal("ps2")`. La PS2 est jouable au
manifeste depuis le 3 décembre 2026, après la partie à deux décrite en fin de
cette note. Elle ne l'était pas la veille, faute de BIOS.

Les clés de la configuration (`NEL3AB_PS2_CONFIG`, ~/.config/nel3ab/ps2.json):

- `image`: l'image Docker de la salle (lue par `serve`), celle de la Switch.
- `engine`: le dossier extrait de l'AppImage Qt de PCSX2, monté en /emulator.
  La v2.9.206, une version de développement (nightly), choisie pour son
  correctif de sécurité. Le module ne dépend d'aucune version, mais son
  gabarit est celui de la v2.9.206 (plus bas).
- `state`: la racine des emplacements, `<state>/<titre>/<emplacement>`.
- `bios`: le chemin ABSOLU du fichier du BIOS, extrait de la PS2 du
  propriétaire. Aucun droit pour le groupe ni pour les autres: 0600 ou 0400
  (lecture seule), et 0444 est refusé. Monté en lecture seule sur
  /bios/bios.bin, dans le dossier `bios/` de l'emplacement, que PCSX2 peut
  écrire. Un chemin relatif est refusé: il s'ouvrirait depuis le dossier du
  worker, et `docker -v` le lirait comme le nom d'un volume vide.
- `bios_sha256`, facultative: son empreinte, vérifiée à chaque lancement.
- `refresh_hz`, `hold_front_buffer`: la cadence de Sway (`engine_environment`).
- `captures_s`: une capture d'écran toutes les N secondes, 0 pour aucune.
- `mangohud`: true pour mesurer les images par /usr/bin/mangohud (éteint).
- `verbose_logs`: true pour rallumer les journaux bavards de PCSX2 (`BAVARDS`:
  verbeux, consoles EE et IOP, manettes, enregistrement des entrées). Éteints
  par défaut: une salle ne garde que la console système et le fichier.
- `cpuset`: les cœurs réservés au moteur (`cpu_pinning`, lu par `serve`).

Le jeu du BIOS. L'outil d'extraction écrit à côté du BIOS des fichiers de même
nom et d'une autre extension (le SCPH-70004 du propriétaire: .BIN, .NVM, .EROM,
.ROM1, .ROM2; son SCPH-30004R: .bin, .MEC, .NVM). La salle les trouve par ce
nom, l'extension en toutes casses (`COMPAGNONS`), avec la même règle de droits
que le BIOS:

- le .NVM (la mémoire de la console: langue, réglages) et le .MEC (la version
  du Mechacon) sont copiés UNE fois dans `<emplacement>/bios/`, en bios.nvm et
  bios.mec, mode 0600, seulement s'ils y manquent: à l'arrêt, PCSX2 crée
  bios.nvm s'il manque, ou le réécrit quand le jeu l'a changé. Un NVM ajouté à
  la configuration après une première partie n'entre donc pas dans cet
  emplacement;
- le .ROM1 (le lecteur DVD) et le .ROM2 (l'extension chinoise) sont montés en
  lecture seule sur /bios/bios.rom1 et /bios/bios.rom2;
- le .EROM n'est pas monté: PCSX2 v2.9.206 ne le lit nulle part.

Sans .MEC, PCSX2 écrit le sien (la version 0x00020603) dans le dossier au
premier départ. Sans .NVM, il en fait un par défaut, dans la langue de la
région du BIOS.

POURQUOI tant de contrôles avant le moteur. Chaque problème de démarrage vu au
labo le 2 décembre 2026 ouvre une boîte modale que personne ne ferme dans une
salle sans écran: dossier de données absent, ini absent (l'assistant de
réglage), ini de version 0, image absente, BIOS absent. Son code de sortie
après coup ne dit rien (134, 0 ou 137). Le garde du lanceur (spikes/playstation)
arrête le moteur s'il en ouvre une quand même.

PCSX2.ini se réécrit à chaque lancement depuis le gabarit que la v2.9.206 a
écrit elle-même par `-testconfig` (PCSX2-testconfig-2.9.206.ini, labo, essai
r02). Seules les clés de `REGLAGES` et les manettes changent; ce sont celles
de essais/ps2/outils/semer_ini.py, avec lesquelles aucune boîte ni aucun
assistant n'a paru dans 28 essais. Une autre version de PCSX2 demandera son
propre gabarit, écrit de la même façon.

Les places: 1 et 2 aux ports 1A et 2A, 3 et 4 au multitap du port 1 (1B et
1C), selon la numérotation de PCSX2 v2.9.206 (`PLACES`). Ce que la source dit:
un jeu qui n'envoie aucune commande de multitap reste sur l'emplacement A de
chaque port, donc lit les places 1 et 2. Budokai Tenkaichi 3 le confirme en jeu
pour les places 1 et 2 (plus bas).

Les cartes mémoire. PCSX2 crée Mcd001.ps2 et Mcd002.ps2 au premier départ,
8 650 752 octets de 0xFF, donc NON formatées (pcsx2/SIO/Memcard/MemoryCardFile.cpp,
FileMemoryCard::Open puis Create); aucun réglage de la v2.9.206 ne les crée
formatées, et une carte « dossier » commence aussi sans format
(MemoryCardFolder.cpp, IsFormatted lit son superbloc, vide à la création). Au
premier « New Game », un jeu pose donc deux questions, « No » choisi par
défaut: dans Budokai Tenkaichi 3 (labo, essai x02), « Do you wish to create a
save file on the memory card (PS2)? » puis « Memory card (PS2) is unformatted.
Format memory card (PS2)? ». Il faut répondre Yes aux deux; la carte reste
ensuite formatée dans l'emplacement.

Ce que la preuve du 3 décembre 2026 a montré (labo, essais a1 à a4, ce module
à 38feac6, PCSX2 v2.9.206, le BIOS SCPH-70004 du propriétaire, Budokai
Tenkaichi 3, SLES_549.45, `players` 4):

- une partie à deux. « 1P VS 2P » s'ouvre, et chaque place ne pilote que son
  combattant: au choix des personnages, en combat et au menu « 2P PAUSE »
  (jumeaux vus à l'écran, a1 et a4). La place 2 arrive donc au port 2A avec le
  multitap branché au port 1, dans un jeu à deux;
- un combat de 3 minutes (a4) à 50,00 images par seconde de Sway, pire écart
  28 ms, son pendant 180 s sur 180, 2,03 cœurs et 1,01 Go au plus;
- la carte mémoire: Mcd001 écrite au premier « New Game » (a1, après les deux
  questions), relue par « Continue » après un redémarrage (a2), et un
  emplacement neuf qui repose la question (a3);
- quatre arrêts propres maintenant que /bios s'écrit: `docker stop` rend 0,
  code de sortie 0, fenêtre fermée en 0,5 s, jamais forcés. Aucune ligne
  « Failed to write », « read-only » ou « permission denied »; bios.nvm reste
  celui du propriétaire, octet pour octet.

Ce qui reste à prouver: les places 3 et 4 au multitap (1B, 1C), que ce jeu à
deux ne lit pas; un autre jeu; et une vraie salle, avec sa capture et la boîte
noire, absentes du labo.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import time
from pathlib import Path

from moteurs.socle import disque
from moteurs.socle.elagage import elaguer
from moteurs.socle.emplacement import dossier_sans_lien, ouvrir_sans_lien, sans_lien
from moteurs.socle.lancement import (
    DEPOT,
    EngineLaunch,
    captures_s,
    engine_environment,
    jeu_dans_le_conteneur,
    mangohud,
)
from moteurs.socle.salle import Contexte

#: La forme BOOT2 du SYSTEM.CNF (SLES_549.45), celle que l'import écrit; ASCII,
#: les deux casses, le worker l'envoie en minuscules.
TITRE = re.compile(r"[A-Za-z]{4}_[0-9]{3}\.[0-9]{2}")
#: Les lanceurs qui tournent DANS le conteneur, communs aux trois PlayStation.
TOOLS = DEPOT / "spikes" / "playstation"
#: Le gabarit, à côté de ce module.
GABARIT = Path(__file__).with_name("PCSX2-testconfig-2.9.206.ini")
#: Le dossier de données: `-datapath /run-data/pcsx2`. PCSX2 n'en crée que le
#: dernier niveau (PCSX2/): sans le premier, une boîte « Failed to create data
#: directory » (labo, essai r01).
DONNEES = ("pcsx2", "PCSX2")
DANS_LE_CONTENEUR = "/run-data/pcsx2/PCSX2"
#: Le BIOS dans le conteneur: un nom fixe, pour qu'aucun nom de l'hôte n'entre
#: dans l'ini ni dans un `-v` où un deux-points le couperait.
BIOS = "bios.bin"
#: Une ROM de BIOS de PS2 fait 4 Mio. Un fichier plus petit, vide ou coupé, n'en
#: est pas un. Aucune borne haute: la source de la version choisie dira la sienne.
TAILLE_BIOS = 4 * 1024 * 1024
#: Le dossier du BIOS dans l'emplacement, monté en /bios et inscriptible. PCSX2
#: v2.9.206 écrit à côté du BIOS: bios.mec au départ quand il manque
#: (pcsx2/CDVD/CDVD.cpp, cdvdLoadNVRAM, l. 191-203) et bios.nvm à l'arrêt
#: (cdvdSaveNVRAM, l. 207-239, appelée par pcsx2/VMManager.cpp l. 1775). Dans
#: l'ancien /bios en lecture seule, l'écriture du MEC ratait, et
#: Host::ReportErrorAsync ouvrait une boîte « Error » cachée sous le jeu, dans 5
#: essais sur 5; les 5 arrêts ont été forcés (137 après 30 s; labo, 2 décembre
#: 2026, essais x02 à b3). Le lien entre les deux reste à prouver.
DOSSIER_BIOS = "bios"
#: Le ROM1 et le ROM2: PCSX2 en lit 4 Mio au plus chacun (pcsx2/MemoryTypes.h
#: l. 13-14, Ps2MemSize::Rom1 et Rom2), et saute un fichier de taille nulle
#: (pcsx2/ps2/BiosTools.cpp, LoadExtraRom l. 219-228). Ceux du SCPH-70004 du
#: propriétaire font 512 Kio.
TAILLE_ROM_MAX = 4 * 1024 * 1024
#: Ce que PCSX2 v2.9.206 lit à côté du BIOS, sous le nom du BIOS et une autre
#: extension (Path::ReplaceExtension), et la taille qu'il en lit:
#: - « nvm »: 1024 octets d'un bloc (CDVD.cpp l. 46, NVRAM_SIZE; l. 165-174). Un
#:   autre fichier serait remplacé en silence par celui de PCSX2;
#: - « mec »: 4 octets, la version du Mechacon (CDVD.cpp l. 50 et 191-195);
#: - « rom1 » et « rom2 »: de 1 octet à `TAILLE_ROM_MAX` (BiosTools.cpp,
#:   LoadExtraRom, appelée l. 366-367).
#: Le NVM et le MEC sont COPIÉS: PCSX2 les écrit. Le ROM1 et le ROM2 sont MONTÉS
#: en lecture seule, comme le BIOS. Aucun EROM: ni pcsx2/, ni pcsx2-qt/, ni
#: common/ ne lisent un fichier .erom dans la v2.9.206.
COMPAGNONS: dict[str, tuple[int, int]] = {
    "nvm": (1024, 1024),
    "mec": (4, 4),
    "rom1": (1, TAILLE_ROM_MAX),
    "rom2": (1, TAILLE_ROM_MAX),
}
#: Ceux que la salle copie au lieu de les monter: PCSX2 les écrit.
COPIES = ("nvm", "mec")
#: Les points de montage de /bios, que l'hôte crée vides à chaque départ. Créés
#: par le compte de l'hôte: sinon Docker crée le point de montage du BIOS dans
#: l'emplacement, sous root. Vidés: un fichier que le jeu y aurait écrit n'est
#: jamais lu comme un ROM du propriétaire, car PCSX2 saute un module vide.
SUPPORTS = (BIOS, "bios.rom1", "bios.rom2")

#: Les clés que la salle change dans le gabarit, section par section.
REGLAGES: dict[str, dict[str, str]] = {
    "UI": {
        # Sans ces deux-là: l'assistant de réglage, ou « Settings failed to load »
        # (labo, essais f1 et f2).
        "SettingsVersion": "1",
        "SetupWizardIncomplete": "false",
        "HideMouseCursor": "true",
        "ConfirmShutdown": "false",
        "StartFullscreen": "true",
        "InhibitScreensaver": "false",
    },
    "Folders": {
        "Bios": "/bios",
        "MemoryCards": f"{DANS_LE_CONTENEUR}/memcards",
        "Savestates": f"{DANS_LE_CONTENEUR}/sstates",
        "Cache": f"{DANS_LE_CONTENEUR}/cache",
        "Logs": f"{DANS_LE_CONTENEUR}/logs",
        "Snapshots": f"{DANS_LE_CONTENEUR}/snaps",
    },
    "Filenames": {"BIOS": BIOS},
    "EmuCore": {"EnableFastBoot": "true", "EnableDiscordPresence": "false", "EnablePINE": "false"},
    "EmuCore/GS": {
        # 14: Vulkan, le moteur de rendu des autres salles.
        "Renderer": "14",
        # Chaque image de la console, même répétée. Le gabarit dit true: le labo
        # le gardait pour lire la cadence propre du jeu (25 images/s dans le film
        # de Budokai Tenkaichi 3, 45 à 50 dans ses menus). Une salle compte les
        # images REÇUES: la boîte noire dit « chute » sous 50 par défaut
        # (control/nel3ab_control/boite_noire/declencheur.py, seuil), et un film à
        # 25 serait une chute toutes les cinq minutes. Ce que la source dit
        # (pcsx2/GS/Renderers/Common/GSRenderer.cpp l. 607-628, GSExtra.h l. 106):
        # à true, PCSX2 saute au plus 3 images répétées de suite, donc un écran
        # immobile envoie encore une image sur quatre (12,5 par seconde en PAL),
        # pas rien; à false, il les présente toutes: 50 par seconde en PAL, 59,94
        # en NTSC (pcsx2/Config.h l. 714-715). Un jeu PAL est alors pile au seuil
        # de la boîte noire, que la salle ne règle pas.
        "SkipDuplicateFrames": "false",
        "upscale_multiplier": "3",
        "OsdMessagesPos": "0",
        "OsdPerformancePos": "0",
        "OsdShowIndicators": "false",
        "OsdShowVideoCapture": "false",
        "OsdShowInputRec": "false",
    },
    "SPU2/Output": {"Backend": "Cubeb", "DriverName": "pulse"},
    "Achievements": {"Enabled": "false"},
    # La console système sur la sortie standard: le garde du lanceur y lit
    # « ReportErrorAsync », 0,06 à 0,3 s après le départ d'un démarrage raté.
    # C'est un ERROR_LOG (pcsx2-qt/QtHost.cpp, v2.9.206), écrit aussi au niveau
    # INFO que la console prend sans EnableVerbose (pcsx2/VMManager.cpp,
    # UpdateLoggingSettings). Les journaux bavards s'ajoutent dans `pcsx2_ini`.
    "Logging": {
        "EnableSystemConsole": "true",
        "EnableFileLogging": "true",
        "EnableTimestamps": "true",
    },
    "InputSources": {"SDL": "true"},
}

#: Les journaux que PCSX2 n'écrit que sur demande (`verbose_logs`), clés lues
#: par pcsx2/VMManager.cpp v2.9.206. Le 2 décembre 2026, avec eux allumés, les
#: journaux de manette (EnableControllerLogs, les lignes « [PAD n:m] »,
#: « [Buttons] » et « [Analogs] ») ont écrit 99 894 des 100 707 lignes de la
#: sortie en 335 s, 9,3 des 9,4 Mo du journal horodaté (labo, essai x02, quatre
#: manettes). Chaque ligne passe par le garde du lanceur, une écriture par
#: ligne. Le gabarit de PCSX2 allume aussi EnableInputRecordingLogs: la salle
#: ne fait aucun enregistrement d'entrées, il est éteint comme les autres.
BAVARDS = (
    "EnableVerbose",
    "EnableEEConsole",
    "EnableIOPConsole",
    "EnableControllerLogs",
    "EnableInputRecordingLogs",
)

#: Les sections de PCSX2 qui reçoivent les places 1 à 4 de la salle, dans leur
#: ordre. PCSX2 v2.9.206 numérote Pad1 = 1A, Pad2 = 2A, Pad3 à Pad5 = 1B à 1D,
#: Pad6 à Pad8 = 2B à 2D (pcsx2/SIO/Sio.cpp, sioConvertPadToPortAndSlot). Les
#: places 1 et 2 sont les deux ports, ce que lit un jeu à deux sans multitap;
#: les places 3 et 4 sont 1B et 1C, sur le multitap du port 1 (D4).
PLACES = ("Pad1", "Pad2", "Pad3", "Pad4")

#: Chaque bouton d'une DualShock 2 et ce que la SDL lui donne. FaceSouth (A) est
#: la Croix: la disposition xbox de la fiche.
BOUTONS: tuple[tuple[str, str], ...] = (
    ("Up", "DPadUp"),
    ("Right", "DPadRight"),
    ("Down", "DPadDown"),
    ("Left", "DPadLeft"),
    ("Triangle", "FaceNorth"),
    ("Circle", "FaceEast"),
    ("Cross", "FaceSouth"),
    ("Square", "FaceWest"),
    ("Select", "Back"),
    ("Start", "Start"),
    ("L1", "LeftShoulder"),
    ("L2", "+LeftTrigger"),
    ("R1", "RightShoulder"),
    ("R2", "+RightTrigger"),
    ("L3", "LeftStick"),
    ("R3", "RightStick"),
    ("LUp", "-LeftY"),
    ("LRight", "+LeftX"),
    ("LDown", "+LeftY"),
    ("LLeft", "-LeftX"),
    ("RUp", "-RightY"),
    ("RRight", "+RightX"),
    ("RDown", "+RightY"),
    ("RLeft", "-RightX"),
    ("Analog", "Guide"),
    ("LargeMotor", "LargeMotor"),
    ("SmallMotor", "SmallMotor"),
)


def lire_ini(texte: str) -> list[list]:
    """Les sections de l'ini, dans leur ordre: [nom, [[clé, valeur], ...]]."""
    sections: list[list] = []
    for ligne in texte.splitlines():
        nette = ligne.strip()
        if nette.startswith("[") and nette.endswith("]"):
            sections.append([nette[1:-1], []])
        elif "=" in nette and sections:
            cle, valeur = nette.split("=", 1)
            sections[-1][1].append([cle.strip(), valeur.strip()])
    return sections


def section(sections: list[list], nom: str) -> list[list[str]]:
    for nom_lu, cles in sections:
        if nom_lu == nom:
            return cles
    sections.append([nom, []])
    return sections[-1][1]


def places(joueurs: int) -> list[str]:
    """Les sections de PCSX2 qui reçoivent les manettes SDL-0, SDL-1..., place par place."""
    if not 1 <= joueurs <= len(PLACES):
        raise ValueError(f"PlayStation 2 seats 1 to {len(PLACES)} players, not {joueurs}")
    return list(PLACES[:joueurs])


def verbose_logs(config: dict) -> bool:
    """Vrai seulement quand la configuration demande les journaux bavards."""
    voulu = config.get("verbose_logs", False)
    if type(voulu) is not bool:
        raise ValueError(f"verbose_logs must be true or false, not {voulu!r}")
    return voulu


def pcsx2_ini(gabarit: str, joueurs: int, bavard: bool = False) -> str:
    """Le PCSX2.ini de la salle: le gabarit, les clés de `REGLAGES`, les manettes."""
    sections = lire_ini(gabarit)
    assises = places(joueurs)
    # Le multitap du port 1 dès qu'une place est au-delà des deux ports: sans
    # MultitapPort1 (l'ini de MultitapPort0_Enabled, pcsx2/Pcsx2Config.cpp),
    # Pad.cpp débranche Pad3 à Pad5 au chargement. Il ne retire pas la place 2:
    # Pad2 est le port 2, et un jeu qui n'envoie aucune commande de multitap
    # reste sur l'emplacement A (MultitapProtocol.cpp: FullReset met
    # currentPadSlot à 0, seul Select le change). Jamais celui du port 2.
    multitap = {"MultitapPort1": "true" if joueurs > 2 else "false", "MultitapPort2": "false"}
    journaux = dict.fromkeys(BAVARDS, "true" if bavard else "false")
    for nom, valeurs in [*REGLAGES.items(), ("Pad", multitap), ("Logging", journaux)]:
        cles = section(sections, nom)
        for cle, valeur in valeurs.items():
            trouvee = [paire for paire in cles if paire[0] == cle]
            if trouvee:
                trouvee[0][1] = valeur
            else:
                cles.append([cle, valeur])
    # Aucun raccourci clavier: la salle n'a pas de clavier pour le joueur, et
    # Échap ouvrirait le menu de pause par-dessus le jeu.
    section(sections, "Hotkeys").clear()
    communes = [
        list(paire)
        for paire in section(sections, "Pad1")
        if paire[0] != "Type" and paire[0] not in dict(BOUTONS)
    ]
    for rang in range(1, 9):
        cles = section(sections, f"Pad{rang}")
        cles.clear()
        nom = f"Pad{rang}"
        if nom not in assises:
            cles.append(["Type", "None"])
            continue
        manette = assises.index(nom)
        cles.append(["Type", "DualShock2"])
        cles.extend(list(paire) for paire in communes)
        cles.extend([bouton, f"SDL-{manette}/{element}"] for bouton, element in BOUTONS)
    lignes = []
    for nom, cles in sections:
        lignes.append(f"[{nom}]")
        # « clé = valeur » même vide (« BIOS = »), comme PCSX2 écrit son gabarit.
        lignes.extend(f"{cle} = {valeur}" for cle, valeur in cles)
        lignes += ["", ""]
    return "\n".join(lignes)


def verifier_disque(rom: Path, extensions: tuple[str, ...]) -> None:
    """Un disque PS2: une image ISO 9660 dont le SYSTEM.CNF nomme un programme BOOT2.

    PCSX2 ne vérifie que l'existence du chemin avant de chercher le BIOS (labo):
    un fichier vide ou un disque PS1 irait jusqu'à une boîte modale. Le BOOT2
    n'est pas comparé au titre: un jeu sur deux disques pourrait garder le titre
    du premier dans la fiche du second (question ouverte au propriétaire).
    """
    if rom.suffix.lower().lstrip(".") not in extensions or not rom.is_file():
        raise ValueError("PlayStation 2 requires an existing registered ISO")
    if rom.stat().st_size == 0:
        raise ValueError("PlayStation 2 requires an existing registered ISO, not an empty file")
    try:
        cnf = disque.fichier_iso(rom, "SYSTEM.CNF")
    except disque.DisqueInvalideError as erreur:
        raise ValueError(f"PlayStation 2 disc {rom.name} is not ISO 9660: {erreur}") from None
    if cnf is None:
        raise ValueError(f"PlayStation 2 disc {rom.name} has no SYSTEM.CNF")
    if disque.boot2(cnf) is None:
        raise ValueError(f"PlayStation 2 disc {rom.name} names no BOOT2 program in SYSTEM.CNF")


def ouvrir_prive(chemin: Path) -> tuple[int, os.stat_result]:
    """`chemin` ouvert en lecture sans suivre de lien: un fichier ordinaire, sans
    aucun droit pour le groupe ni pour les autres, donc 0600 ou 0400.

    La règle du BIOS, et celle de son jeu: ce qui vient de la console du
    propriétaire ne se lit que par son compte. 0400 passe: un fichier en
    lecture seule pour son propriétaire est plus strict encore. Le message
    disait « (0600) » seul, et les copies du labo, faites en 0444, ont été
    refusées (essai x00 du 2 décembre 2026).
    """
    try:
        fd = os.open(chemin, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except FileNotFoundError:
        raise ValueError(f"PlayStation 2 BIOS {chemin} does not exist") from None
    except OSError as erreur:
        raise ValueError(f"PlayStation 2 BIOS {chemin} must be a regular file: {erreur}") from None
    # Le type se lit sur le descripteur, avant `fdopen`, qui refuserait un
    # dossier par sa propre erreur (IsADirectoryError) au lieu de ce refus.
    etat = os.fstat(fd)
    if not stat.S_ISREG(etat.st_mode):
        os.close(fd)
        raise ValueError(f"PlayStation 2 BIOS {chemin} must be a regular file")
    if etat.st_mode & 0o077:
        os.close(fd)
        raise ValueError(f"{chemin} must be readable by its owner only (0600 ou 0400)")
    return fd, etat


def bios(config: dict) -> Path:
    """Le BIOS que la configuration nomme, ou un refus qui dit pourquoi.

    Jamais FileNotFoundError: un refus avant conteneur est une ValueError,
    comme les autres (docker/test_salles_dore.py). Le fichier est ouvert sans
    suivre de lien, comme le lanceur du labo le demandait, et refusé s'il donne
    un droit au groupe ou aux autres (`ouvrir_prive`: 0600 ou 0400).
    """
    nomme = config.get("bios")
    if not isinstance(nomme, str) or not nomme:
        raise ValueError("PlayStation 2 requires bios: the BIOS file dumped from your console")
    chemin = Path(nomme)
    if ":" in nomme:
        raise ValueError(f"PlayStation 2 bios path {nomme!r} must not contain ':' (docker -v)")
    # Relatif, il s'ouvrirait depuis le dossier du worker (core/), puis `docker -v`
    # le lirait comme le nom d'un volume: un dossier vide monté à la place du BIOS.
    if not chemin.is_absolute():
        raise ValueError(f"PlayStation 2 bios path {nomme!r} must be absolute")
    fd, etat = ouvrir_prive(chemin)
    with os.fdopen(fd, "rb") as fichier:
        if etat.st_size < TAILLE_BIOS:
            raise ValueError(
                f"PlayStation 2 BIOS {chemin} has {etat.st_size} bytes, a PS2 BIOS has "
                f"{TAILLE_BIOS}"
            )
        attendue = config.get("bios_sha256")
        if attendue is not None:
            if not isinstance(attendue, str) or not re.fullmatch(r"[0-9a-f]{64}", attendue):
                raise ValueError("bios_sha256 must be a lowercase sha256")
            if hashlib.sha256(fichier.read()).hexdigest() != attendue:
                raise ValueError(
                    f"PlayStation 2 BIOS {chemin} does not have the sha256 bios_sha256"
                )
    return chemin


def compagnons(fichier_bios: Path) -> tuple[dict[str, bytes], dict[str, Path]]:
    """Le jeu du BIOS à côté de lui: les copies à faire (nom dans /bios, contenu) et
    les fichiers à monter (nom dans /bios, chemin), ou un refus qui dit pourquoi.

    Un compagnon a le nom du BIOS sans son extension, puis une extension de
    `COMPAGNONS` en toutes casses: « SCPH-70004_BIOS_V12_PAL_200.NVM » pour
    « SCPH-70004_BIOS_V12_PAL_200.BIN ». Deux fichiers pour la même extension
    (.NVM et .nvm) sont refusés: aucun ne passe avant l'autre. Chacun suit la
    règle du BIOS (`ouvrir_prive`) et a la taille que PCSX2 en lit.
    """
    dossier = fichier_bios.parent
    try:
        noms = sorted(os.listdir(dossier))
    except OSError as erreur:
        raise ValueError(
            f"PlayStation 2 BIOS folder {dossier} cannot be listed: {erreur}"
        ) from None
    trouves: dict[str, Path] = {}
    for nom in noms:
        base, point, extension = nom.rpartition(".")
        if not point or base != fichier_bios.stem or extension.lower() not in COMPAGNONS:
            continue
        if extension.lower() in trouves:
            raise ValueError(
                f"PlayStation 2 BIOS {fichier_bios} has two .{extension.lower()} files "
                f"beside it: {trouves[extension.lower()].name} and {nom}"
            )
        trouves[extension.lower()] = dossier / nom
    copies: dict[str, bytes] = {}
    montes: dict[str, Path] = {}
    for extension, chemin in sorted(trouves.items()):
        minimum, maximum = COMPAGNONS[extension]
        fd, etat = ouvrir_prive(chemin)
        with os.fdopen(fd, "rb") as fichier:
            if not minimum <= etat.st_size <= maximum:
                attendu = f"{minimum} bytes" if minimum == maximum else f"1 to {maximum} bytes"
                raise ValueError(
                    f"PlayStation 2 BIOS file {chemin} has {etat.st_size} bytes, "
                    f"PCSX2 reads {attendu}"
                )
            if extension in COPIES:
                # Un octet de plus que la taille vue: un fichier qui grandit entre
                # `fstat` et la lecture est refusé, pas coupé.
                contenu = fichier.read(etat.st_size + 1)
                if len(contenu) != etat.st_size:
                    raise ValueError(f"PlayStation 2 BIOS file {chemin} changed while read")
                copies[f"bios.{extension}"] = contenu
            else:
                montes[f"bios.{extension}"] = chemin
    return copies, montes


def dossier_bios(slot: Path, copies: dict[str, bytes]) -> Path:
    """`<emplacement>/bios`: ses supports vidés, puis les copies du jeu du BIOS qui y
    manquent, en 0600. Aucun lien n'est suivi: le conteneur écrit dans ce dossier
    (D36). Un lien à la place d'un support est refusé (OSError); un lien à la place
    d'une copie compte comme une copie déjà là, et l'hôte ne l'ouvre pas."""
    for nom in SUPPORTS:
        with ouvrir_sans_lien(slot, DOSSIER_BIOS, nom):
            pass
    for nom, contenu in copies.items():
        try:
            with ouvrir_sans_lien(slot, DOSSIER_BIOS, nom, mode="wb", neuf=True) as copie:
                os.fchmod(copie.fileno(), 0o600)
                copie.write(contenu)
        except FileExistsError:
            # Une fois seulement: PCSX2 réécrit bios.nvm à l'arrêt (cdvdSaveNVRAM).
            continue
    return slot / DOSSIER_BIOS


def preparer(contexte: Contexte) -> EngineLaunch:
    """Tous les contrôles, puis toutes les écritures, avant la première copie."""
    config, rom, slot = contexte.config, contexte.rom, contexte.emplacement
    verifier_disque(rom, contexte.console.extensions)
    if not (Path(config["engine"]) / contexte.fiche.executable).is_file():
        raise ValueError("PlayStation 2 engine must be an extracted PCSX2 AppImage")
    fichier_bios = bios(config)
    copies, montes = compagnons(fichier_bios)
    joueurs = contexte.console.players
    texte = pcsx2_ini(GABARIT.read_text(encoding="utf-8"), joueurs, verbose_logs(config))
    environment = [
        *engine_environment(config),
        "-e",
        f"NEL3AB_CAPTURES_S={captures_s(config)}",
        *(["-e", "NEL3AB_SWAY_X11=1"] if contexte.fiche.display == "x11" else []),
        *mangohud(config),
    ]
    with ouvrir_sans_lien(slot, *DONNEES, "inis", "PCSX2.ini") as ini:
        ini.write(texte)
    dossier = dossier_bios(slot, copies)
    command = [
        "bash",
        "/playstation/pcsx2.sh",
        "-nogui",
        "-fullscreen",
        "-datapath",
        "/run-data/pcsx2",
        "-logfile",
        "/run-data/pcsx2-run.log",
        "--",
        jeu_dans_le_conteneur(rom),
    ]
    # Le dossier avant les fichiers qu'il porte, dans l'ordre de demarrer.sh
    # BIOS_RW=1 au labo. Ce que le conteneur monte vraiment se lit à l'essai,
    # dans son /proc/self/mountinfo: cet ordre n'a pas encore tourné.
    mounts = ["-v", f"{TOOLS}:/playstation:ro", "-v", f"{dossier}:/bios"]
    for nom, chemin in [(BIOS, fichier_bios), *montes.items()]:
        mounts += ["-v", f"{chemin}:/bios/{nom}:ro"]
    return EngineLaunch(
        environment,
        mounts,
        command,
        joueurs,
        contexte.fiche.pad_layout,
    )


def backup(slot: Path) -> Path | None:
    """Copie les cartes mémoire, et elles seules, avant et après la partie."""
    source = sans_lien(slot, *DONNEES, "memcards")
    if not source.exists():
        return None
    copies = dossier_sans_lien(slot, "backups")
    target = copies / f"{time.strftime('%Y%m%dT%H%M%S', time.gmtime())}-{time.time_ns()}"
    target.mkdir()
    # Un lien de la partie est copié comme un lien: jamais lu, jamais suivi.
    shutil.copytree(source, target / "memcards", symlinks=True)
    elaguer(slot, (target.name,))
    return target


def choisir(config: dict, titre: str) -> dict:
    """Un seul moteur pour tous les jeux PlayStation 2."""
    return config
