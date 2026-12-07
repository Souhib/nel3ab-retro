"""shadPS4 pour la salle PlayStation 4: dossier de jeu, mise à jour, contenu, joueurs, copie.

Né sur le socle (moteurs/socle/salle.py), sans ancien script: `docker/ps4-room.py`
n'est qu'une enveloppe qui appelle `principal("ps4")`.

Les clés de la configuration (`NEL3AB_PS4_CONFIG`, ~/.config/nel3ab/ps4.json):

- `image`: l'image Docker de la salle (lue par `serve`), celle de la Switch.
- `engine`: le dossier extrait de l'AppImage de shadPS4, monté en /emulator.
- `state`: la racine des emplacements, `<state>/<titre>/<emplacement>`.
- `addcont`, facultative: le dossier du contenu additionnel, rangé par titre en
  majuscules (`<addcont>/CUSA20499/<contenu>/`). Seul le dossier du titre joué
  est monté, en lecture seule.
- `refresh_hz`, `hold_front_buffer`: la cadence de Sway (`engine_environment`).
- `captures_s`: une capture d'écran toutes les N secondes, 0 pour aucune.
- `mangohud`: true pour mesurer les images par /usr/bin/mangohud (éteint).
- `cpuset`: les cœurs réservés au moteur (`cpu_pinning`, lu par `serve`).

Un jeu PS4 est un dossier extrait (eboot.bin, sce_sys/param.sfo), pas un fichier;
sa mise à jour est le dossier voisin `<dossier>-UPDATE`. Chaque réglage de
shadPS4 écrit ici a été lu dans la source de la v.0.21.0 (commit 11557f2e,
fichiers gardés au labo, essais/ps4/sources et essais/ps4-jeu/sources):

- `XDG_DATA_HOME`: path_util.cpp prend `$XDG_DATA_HOME/shadPS4` pour dossier
  de l'utilisateur. Dans l'emplacement, il garde les sauvegardes de la partie.
- config.json: les clés de emulator_settings.h (`General.addon_install_dir`,
  `GPU.full_screen`, `Audio.audio_backend`, `Network.connected_to_network`...),
  les valeurs du labo (essais/ps4-jeu/outils/semer.py) qui ont joué Cuphead à deux.
- users.json: la structure `Users` de user_manager.h; user_settings.cpp le
  relit en partant des utilisateurs par défaut, puis le réécrit avec son
  `commit_hash`. Les identifiants 1000 à 1003 sont ceux de ses défauts.
- La mise à jour: fs.cpp empile `<dossier>-UPDATE`, s'il existe, au-dessus du
  dossier du jeu monté en /app0 (OverlayPath ajoute le suffixe au chemin). Sans
  lui, il prendrait `<dossier>-patch`: la salle ne monte que `-UPDATE` (D8), et
  dit dans le journal de la salle qu'un voisin `-patch` doit être renommé.
- Le contenu additionnel: app_content.cpp lit `addon_install_dir/<TITLE_ID>/*`.

Ce qui reste ouvert, et accepté: un jeu qui demande à redémarrer
(sceSystemServiceLoadExec) fait sortir shadPS4 sur 0 après avoir lancé un
enfant, et la salle se termine (essai h7). Ni polices ni modules système d'une
vraie PS4: le moteur les remplace et un texte du système peut manquer.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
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

#: Quatre lettres, cinq chiffres (CUSA20499), en ASCII; le worker l'envoie en
#: minuscules. La PS3 a la même forme: seule la fiche du jeu les sépare.
TITRE = re.compile(r"[A-Za-z]{4}[0-9]{5}")
#: Les lanceurs qui tournent DANS le conteneur, communs aux trois PlayStation.
TOOLS = DEPOT / "spikes" / "playstation"
#: `XDG_DATA_HOME` dans le conteneur, et le dossier de shadPS4 dans l'emplacement.
XDG = "/run-data/xdg"
UTILISATEUR = ("xdg", "shadPS4")
#: Où le contenu additionnel du titre arrive dans le conteneur.
CONTENU = "/game/addcont"
#: Les suffixes des dossiers que shadPS4 v.0.21.0 pose sur un jeu (fs.cpp,
#: `-mods`, puis `-UPDATE` ou à défaut `-patch`): jamais un jeu. La même règle que
#: le worker (core/crates/emulator/src/switch.rs, `overlay`) et que la commande
#: `inscrire` du salon: la fin du nom, casse ASCII ignorée.
COUCHES = ("-update", "-patch", "-mods")
#: Le voisin que shadPS4 prendrait faute de `-UPDATE`, à sa casse exacte.
PATCH = "-patch"

#: Les catégories PARAM.SFO qui ne sont pas un jeu: « gp », une mise à jour (le
#: CUSA20499-UPDATE du labo), et « ac », un contenu additionnel.
PAS_UN_JEU = {"gp": "an update", "ac": "additional content"}

#: essais/ps4-jeu/outils/semer.py, sans addon_install_dir que `preparer` ajoute.
CONFIG = {
    "General": {
        "trophy_popup_disabled": True,
        "show_splash": False,
        "discord_rpc_enabled": False,
        "show_fps_counter": False,
    },
    "Network": {
        "connected_to_network": False,
        "shad_net_enabled": False,
        "enable_upnp": False,
        "enable_device_discovery": False,
    },
    # Les manettes de la salle restent lues quand la fenêtre n'a pas le focus.
    "Input": {"background_controller_input": True},
    # 0, le moteur SDL: joué au labo dans le puits de son de la salle, à 48 kHz.
    "Audio": {"audio_backend": 0},
    "GPU": {"full_screen": True, "full_screen_mode": "Fullscreen (Borderless)"},
}


def utilisateur(rang: int) -> dict:
    """Le joueur `rang` (1 à 4), comme les défauts de shadPS4 mais nommé pour la salle."""
    return {
        "user_id": 999 + rang,
        "user_name": f"Joueur {rang}",
        "user_color": rang,
        "player_index": rang,
        "shadnet_npid": "",
        "shadnet_password": "",
        "shadnet_token": "",
        "shadnet_email": "",
        "shadnet_enabled": False,
    }


def verifier_jeu(rom: Path, titre: str, containers: tuple[str, ...]) -> None:
    """Un dossier de jeu PS4 de ce titre, ou un refus avant tout conteneur.

    Sans eboot.bin, shadPS4 s'arrête sur une assertion (code 133) sans rien dire
    à la salle (labo, essais a3 et a4).
    """
    if "folder" not in containers or not rom.is_dir():
        raise ValueError("PlayStation 4 requires an existing registered game folder")
    # bytes.lower() ne change que l'ASCII, comme to_ascii_lowercase du worker.
    if os.fsencode(rom.name).lower().endswith(tuple(s.encode() for s in COUCHES)):
        raise ValueError(
            f"PlayStation 4 folder {rom.name} is an overlay shadPS4 stacks on a game, not a game"
        )
    if not (rom / "eboot.bin").is_file():
        raise ValueError(f"PlayStation 4 folder {rom.name} has no eboot.bin")
    sfo = rom / "sce_sys" / "param.sfo"
    if not sfo.is_file() or sfo.stat().st_size > disque.FICHIER_MAX:
        raise ValueError(f"PlayStation 4 folder {rom.name} has no readable sce_sys/param.sfo")
    valeurs = disque.psf(sfo.read_bytes())
    lu = valeurs.get("TITLE_ID")
    if not isinstance(lu, str) or lu.upper() != titre.upper():
        raise ValueError(f"PlayStation 4 folder {rom.name} is {lu!r}, not {titre.upper()}")
    categorie = valeurs.get("CATEGORY")
    if categorie in PAS_UN_JEU:
        raise ValueError(f"PlayStation 4 folder {rom.name} is {PAS_UN_JEU[categorie]}, not a game")


def contenu(config: dict, titre: str) -> Path | None:
    """Le dossier du contenu additionnel de ce titre, s'il y en a un."""
    if config.get("addcont") is None:
        return None
    racine = config["addcont"]
    if not isinstance(racine, str) or not Path(racine).is_dir():
        raise ValueError(f"PlayStation 4 addcont must name an existing folder, not {racine!r}")
    dossier = Path(racine) / titre.upper()
    return dossier if dossier.is_dir() else None


def ecrire(slot: Path, chemin: tuple[str, ...], valeur: dict) -> None:
    with ouvrir_sans_lien(slot, *chemin) as fichier:
        fichier.write(json.dumps(valeur, indent=2) + "\n")


def preparer(contexte: Contexte) -> EngineLaunch:
    """Tous les contrôles, puis toutes les écritures, avant la première copie."""
    config, rom, slot = contexte.config, contexte.rom, contexte.emplacement
    titre = contexte.titre.upper()
    try:
        verifier_jeu(rom, titre, contexte.console.containers)
    except disque.DisqueInvalideError as erreur:
        raise ValueError(f"PlayStation 4 folder {rom.name}: {erreur}") from None
    if not (Path(config["engine"]) / contexte.fiche.executable).is_file():
        raise ValueError("PlayStation 4 engine must be an extracted shadPS4 AppImage")
    additionnel = contenu(config, titre)
    jeu = jeu_dans_le_conteneur(rom)
    # shadPS4 cherche lui-même `<chemin du jeu>-UPDATE` à côté de /app0: la mise à
    # jour monte donc au chemin du jeu suivi de ce suffixe, et pas ailleurs.
    mise_a_jour = rom.parent / f"{rom.name}-UPDATE"
    x11 = contexte.fiche.display == "x11"
    environment = [
        *engine_environment(config),
        "-e",
        f"NEL3AB_CAPTURES_S={captures_s(config)}",
        *(["-e", "NEL3AB_SWAY_X11=1"] if x11 else []),
        "-e",
        f"XDG_DATA_HOME={XDG}",
        # Toujours dit: sans lui, la SDL3 du moteur suit le SDL_VIDEODRIVER de
        # runtime.sh, ou retombe sur Xwayland faute de wp_fifo_manager_v1 dans
        # Sway (labo, essais a9 à a14).
        "-e",
        f"SDL_VIDEO_DRIVER={'x11' if x11 else 'wayland'}",
        "-e",
        "SDL_AUDIO_DRIVER=pulseaudio",
        *mangohud(config),
    ]
    mounts = ["-v", f"{TOOLS}:/playstation:ro"]
    if mise_a_jour.is_dir():
        mounts += ["-v", f"{mise_a_jour.resolve()}:{jeu}-UPDATE:ro"]
    elif (rom.parent / f"{rom.name}{PATCH}").is_dir():
        # Jamais monté: une seule forme de mise à jour (D8). Le journal de la salle
        # (la sortie d'erreur, que le worker garde) dit le nom qu'elle doit porter.
        sys.stderr.write(
            json.dumps(
                {
                    "mise_a_jour_non_montee": f"{rom.name}{PATCH}",
                    "raison": f"the room mounts only an update named {mise_a_jour.name}: "
                    "rename the folder to that name",
                }
            )
            + "\n"
        )
        sys.stderr.flush()
    if additionnel is not None:
        mounts += ["-v", f"{additionnel.resolve()}:{CONTENU}/{titre}:ro"]
    reglages = json.loads(json.dumps(CONFIG))
    # Vide: le dossier par défaut de shadPS4, absent de l'emplacement, donc aucun
    # contenu (le jumeau r4 du labo: aucune ligne « Entitlement »).
    reglages["General"]["addon_install_dir"] = CONTENU if additionnel is not None else ""
    ecrire(slot, (*UTILISATEUR, "config.json"), reglages)
    joueurs = contexte.console.players
    ecrire(
        slot,
        (*UTILISATEUR, "users.json"),
        {"Users": {"user": [utilisateur(r) for r in range(1, joueurs + 1)], "commit_hash": ""}},
    )
    for rang in range(1, joueurs + 1):
        for sous in ("savedata", "trophy", "inputs"):
            dossier_sans_lien(slot, *UTILISATEUR, "home", str(999 + rang), sous)
    return EngineLaunch(
        environment,
        mounts,
        ["bash", "/playstation/shadps4.sh", "--fullscreen", "true", jeu],
        joueurs,
        contexte.fiche.pad_layout,
        # Les places libres débranchées pour shadPS4, par lien (ADR D85).
        manettes_par_liens=True,
    )


def backup(slot: Path) -> Path | None:
    """Copie le dossier home de shadPS4 (sauvegardes et trophées) avant et après la partie."""
    source = sans_lien(slot, *UTILISATEUR, "home")
    if not source.exists():
        return None
    copies = dossier_sans_lien(slot, "backups")
    target = copies / f"{time.strftime('%Y%m%dT%H%M%S', time.gmtime())}-{time.time_ns()}"
    target.mkdir()
    # Un lien de la partie est copié comme un lien: jamais lu, jamais suivi.
    shutil.copytree(source, target / "home", symlinks=True)
    elaguer(slot, (target.name,))
    return target


def choisir(config: dict, titre: str) -> dict:
    """Un seul moteur pour tous les jeux PlayStation 4."""
    return config
