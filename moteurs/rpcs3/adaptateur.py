"""RPCS3 pour la salle PlayStation 3: disque, firmware, réglages, manettes, copie.

Né sur le socle (moteurs/socle/salle.py), sans ancien script: `docker/ps3-room.py`
n'est qu'une enveloppe qui appelle `principal("ps3")`.

Les clés de la configuration (`NEL3AB_PS3_CONFIG`, ~/.config/nel3ab/ps3.json):

- `image`: l'image Docker de la salle (lue par `serve`), celle de la Switch.
- `engine`: le dossier extrait de l'AppImage de RPCS3, monté en /emulator.
- `state`: la racine des emplacements, `<state>/<titre>/<emplacement>`.
- `firmware`: le dossier `dev_flash` d'un firmware 4.93 déjà installé par
  RPCS3 (`rpcs3 --headless --installfw PS3UPDAT.PUP`). Copié dans chaque
  emplacement à son premier lancement.
- `refresh_hz`, `hold_front_buffer`: la cadence de Sway (`engine_environment`).
- `captures_s`: une capture d'écran toutes les N secondes, 0 pour aucune.
- `mangohud`: true pour mesurer les images par /usr/bin/mangohud (éteint).
- `cpuset`: les cœurs réservés au moteur (`cpu_pinning`, lu par `serve`).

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
"""

from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

from moteurs.socle import disque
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

#: Quatre lettres, cinq chiffres (BLES01951), en ASCII; le worker l'envoie en
#: minuscules. La PS4 a la même forme: seule la fiche du disque les sépare.
TITRE = re.compile(r"[A-Za-z]{4}[0-9]{5}")
#: Les lanceurs qui tournent DANS le conteneur, communs aux trois PlayStation.
TOOLS = DEPOT / "spikes" / "playstation"
#: Le dossier de RPCS3 dans l'emplacement: runtime.sh pose HOME=/run-data/home
#: et XDG_CONFIG_HOME=$HOME/.config, où RPCS3 range sa configuration.
RPCS3 = ("home", ".config", "rpcs3")
#: Les sauvegardes des joueurs, et elles seules. dev_hdd0/game (les 4,7 Go que
#: Naruto installe au premier lancement) se refait depuis le disque.
SAUVEGARDES = (*RPCS3, "dev_hdd0", "home")
#: La première ligne de dev_flash/vsh/etc/version.txt du firmware 4.93, celui
#: que RPCS3 annonce « Firmware version: 4.93 » au labo.
FIRMWARE = "release:04.9300:"

#: essais/ps3-jeu/plans/config-async.yml, tel quel.
CONFIG_YML = "Video:\n  Renderer: Vulkan\n  Shader Mode: Async Recompiler (multi-threaded)\n"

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


def installer_firmware(source: Path, slot: Path) -> None:
    """Le firmware dans l'emplacement: copié s'il manque, gardé s'il est le même.

    La copie se fait sous un nom provisoire puis prend sa place d'un coup: un
    lancement interrompu en pleine copie ne laisse jamais un dev_flash à moitié
    là. Aucun conteneur ne tourne encore: rien ne peut poser un lien entre le
    contrôle de `sans_lien` et la copie (même raisonnement que `backup`).
    """
    dossier = dossier_sans_lien(slot, *RPCS3)
    cible = sans_lien(slot, *RPCS3, "dev_flash")
    if cible.exists():
        version = sans_lien(slot, *RPCS3, "dev_flash", "vsh", "etc", "version.txt")
        lue = version_du_firmware(version) if version.is_file() else "aucune version"
        if lue != FIRMWARE:
            raise ValueError(
                f"the slot's PlayStation 3 firmware {cible} is {lue!r}, not {FIRMWARE!r}"
            )
        return
    provisoire = sans_lien(slot, *RPCS3, "dev_flash.copie")
    if provisoire.exists():
        shutil.rmtree(provisoire)
    shutil.copytree(source, provisoire, symlinks=True)
    provisoire.rename(dossier / "dev_flash")


def ecrire(slot: Path, chemin: tuple[str, ...], texte: str) -> None:
    with ouvrir_sans_lien(slot, *chemin) as fichier:
        fichier.write(texte)


def preparer(contexte: Contexte) -> EngineLaunch:
    """Tous les contrôles, puis toutes les écritures, avant la première copie."""
    config, rom, slot = contexte.config, contexte.rom, contexte.emplacement
    verifier_disque(rom, contexte.titre, contexte.console.extensions)
    if not (Path(config["engine"]) / contexte.fiche.executable).is_file():
        raise ValueError("PlayStation 3 engine must be an extracted RPCS3 AppImage")
    source = firmware(config)
    environment = [
        *engine_environment(config),
        "-e",
        f"NEL3AB_CAPTURES_S={captures_s(config)}",
        *(["-e", "NEL3AB_SWAY_X11=1"] if contexte.fiche.display == "x11" else []),
        *mangohud(config),
    ]
    installer_firmware(source, slot)
    ecrire(slot, (*RPCS3, "config.yml"), CONFIG_YML)
    ecrire(slot, (*RPCS3, "GuiConfigs", "CurrentSettings.ini"), CURRENT_SETTINGS)
    ecrire(
        slot,
        (*RPCS3, "input_configs", "global", "salle.yml"),
        salle_yml(contexte.pads.name, contexte.console.players),
    )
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
        ["-v", f"{TOOLS}:/playstation:ro"],
        command,
        contexte.console.players,
        contexte.fiche.pad_layout,
    )


def backup(slot: Path) -> Path | None:
    """Copie dev_hdd0/home (les sauvegardes des joueurs) avant et après la partie.

    Les sauvegardes de Naruto vont dans savedata/BLES01764-NARUTO_STORM3-, le
    titre de la famille et pas celui du disque (BLES01951): tout dev_hdd0/home
    est donc copié, sans filtre par titre.
    """
    source = sans_lien(slot, *SAUVEGARDES)
    if not source.exists():
        return None
    copies = dossier_sans_lien(slot, "backups")
    target = copies / f"{time.strftime('%Y%m%dT%H%M%S', time.gmtime())}-{time.time_ns()}"
    target.mkdir()
    # Un lien de la partie est copié comme un lien: jamais lu, jamais suivi.
    shutil.copytree(source, target / "home", symlinks=True)
    return target


def choisir(config: dict, titre: str) -> dict:
    """Un seul moteur pour tous les jeux PlayStation 3."""
    return config
