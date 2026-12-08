"""Les scénarios du banc doré, console par console.

Les trois consoles PlayStation (2 décembre 2026) sont nées sur le socle: leur
seul script est l'enveloppe `docker/ps<n>-room.py`, et leur doré fige ce que le
socle et leur module de moteur font aujourd'hui. Leurs préparations écrivent un
vrai disque (ISO 9660 avec SYSTEM.CNF ou PS3_GAME/PARAM.SFO) ou un vrai dossier
de jeu PS4, par `images.py`: le `b"image du jeu"` du banc serait refusé.

Chaque scénario dit ce que la salle trouve en arrivant: la configuration, le
moteur, la ROM, les emplacements déjà joués, et ce que Docker répondra. Le doré
enregistre ce que le script en fait AUJOURD'HUI, y compris ses tolérances:

- la Switch lance tout le cycle avec une ROM `.iso` ou un moteur absent. Le
  worker ne lui envoie jamais ces cas (switch.rs filtre l'extension), mais
  l'adaptateur ne les refuse pas lui-même;
- la Switch fait sa première copie de sauvegarde et écrit le profil de manette
  AVANT de refuser `refresh_hz: 0`;
- la Xbox 360 écrit ses quatre profils AVANT de refuser `refresh_hz: 0`;
- sans `image`, la Switch copie et prépare l'emplacement, puis échoue en
  `KeyError` avant le profil de manette et avant tout conteneur.

Les refuser autrement est une décision, prise dans un commit qui ne change que
ces scénarios et le dit (moteurs-critique, problème « C4 »).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import images
from banc import Scenario

#: Une clé d'essai pour les profils Xbox 360. La vraie est hors du dépôt.
CLE = bytes(range(16))
IMAGE = "sha256:" + "5a1e" + "0" * 58 + "d0"
#: L'image d'un moteur choisi par titre (Switch 2): une autre empreinte.
IMAGE_ZELDA = "sha256:df06b8ce" + "0" * 56
SWITCH = "0100abcdef012000"
SWITCH2 = "0400123456789000"
ZELDA = "0400486024dec000"
SONIC = "534507d6"
BUDOKAI = "sles_549.45"
NARUTO = "bles01951"
#: Call of Duty: Black Ops II (Europe): son entrée dans la base de RPCS3 est exclue
#: depuis le 4 décembre 2026 (ADR D75 amendé).
BO2 = "bles01717"
#: SSX (Europe), qui garde son entrée dans la base de RPCS3: ses tampons de couleur.
SSX = "bles01437"
#: LittleBigPlanet 2 (Europe): il s'installe au premier lancement, sans marque connue.
LBP2 = "bces00850"
CUPHEAD = "cusa20499"
#: 4 Mio, la taille d'une ROM de BIOS de PS2, en fichier creux: rien n'est écrit.
TAILLE_BIOS = 4 * 1024 * 1024
#: Une valeur à retirer de la configuration de base.
ABSENT = object()


def ecrire(chemin: Path, contenu: bytes) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(contenu)


def configuration(base: dict, changes: dict) -> dict:
    return {cle: valeur for cle, valeur in {**base, **changes}.items() if valeur is not ABSENT}


# --- Switch (Ryubing) --------------------------------------------------------------


def switch(racine: Path, **changes) -> dict:
    gabarit = racine / "gabarit"
    banque = gabarit / "bis/user/save/0000000000000001"
    for numero in ("0", "1"):
        ecrire(banque / numero / "save7.dat", b"progression du gabarit")
    ecrire(banque / "ExtraData0", b"metadonnees du conteneur")
    ecrire(gabarit / "Config.json", b"{}")
    ecrire(racine / "moteurs/ryubing/publish/Ryujinx", b"faux moteur")
    return configuration(
        {
            "image": IMAGE,
            "engine": str(racine / "moteurs/ryubing"),
            "template": str(gabarit),
            "state": str(racine / "state"),
            "refresh_hz": 120,
            "hold_front_buffer": True,
        },
        changes,
    )


def switch_joue(racine: Path, choix: str) -> Path:
    """Un emplacement Switch déjà joué: le gabarit ne doit pas l'écraser."""
    slot = racine / "state" / SWITCH / choix
    ecrire(slot / "data/bis/user/save/0000000000000001/0/save7.dat", f"partie {choix}".encode())
    ecrire(slot / "data/Config.json", b"{}")
    return slot


def switch_joueur(racine: Path, joueur: str = "joueur-ami") -> dict:
    """Trois emplacements avec des caches de tailles DIFFÉRENTES: le plus plein amorce
    le cache partagé, et des tailles égales feraient dépendre le choix de l'ordre du
    système de fichiers. `joueur` est l'emplacement personnel déjà joué."""
    config = switch(racine)
    for choix, cache, mesa in (
        (joueur, 300, 200),
        ("neuve", 500, 50),
        ("debloquee", 100, 10),
    ):
        slot = switch_joue(racine, choix)
        ecrire(slot / f"data/games/{SWITCH}/cache/shaders.bin", b"c" * cache)
        ecrire(slot / "home/.cache/mesa_shader_cache/index", b"m" * mesa)
    return config


def switch_mises_a_jour(racine: Path) -> dict:
    config = switch(racine, updates=str(racine / "mises-a-jour"))
    slot = switch_joue(racine, "neuve")
    jeux = slot / "data/games" / SWITCH
    ecrire(jeux / "updates.json", b'{"selected": "/run-data/updates/maj-v3.nsp"}')
    ecrire(jeux / "dlc.json", b'[{"path": "/run-data/updates/dlc-1.nsp"}]')
    ecrire(racine / "mises-a-jour/maj-v3.nsp", b"mise a jour")
    ecrire(racine / "mises-a-jour/dlc-1.nsp", b"contenu additionnel")
    return config


def switch_contenus_du_titre(racine: Path) -> dict:
    """Le titre tient ses deux listes à côté de ses emplacements (7 décembre 2026):
    un emplacement personnel neuf, copié du gabarit, les reçoit avant le conteneur,
    et le montage des mises à jour suit."""
    config = switch(racine, updates=str(racine / "mises-a-jour"))
    titre = racine / "state" / SWITCH
    ecrire(titre / "updates.json", b'{"selected": "/run-data/updates/maj-v3.nsp"}')
    ecrire(titre / "dlc.json", b'[{"path": "/run-data/updates/dlc-1.nsp"}]')
    ecrire(racine / "mises-a-jour/maj-v3.nsp", b"mise a jour")
    ecrire(racine / "mises-a-jour/dlc-1.nsp", b"contenu additionnel")
    return config


def switch_lien_du_titre(racine: Path) -> dict:
    """Un lien à la place d'une liste du titre: la salle refuse avant tout conteneur,
    et rien n'atteint l'emplacement ni la cible."""
    config = switch_contenus_du_titre(racine)
    ecrire(racine / "hote/secret", b"contenu de l'hote")
    liste = racine / "state" / SWITCH / "dlc.json"
    liste.unlink()
    liste.symlink_to(racine / "hote/secret")
    return config


# --- Switch 2 (Eden) ------------------------------------------------------------------


def switch2(racine: Path, **changes) -> dict:
    for nom in ("eglantine", "lichii"):
        ecrire(racine / "moteurs" / nom / "usr/bin/eden-cli", b"faux moteur")
    return configuration(
        {
            "engine": str(racine / "moteurs/eglantine"),
            "revision": "eglantine-216d3e2943",
            "state": str(racine / "state"),
            "image": "nel3ab/switch-prototype:2026-09-08-recovery",
            "refresh_hz": 120,
            "engines_by_title": {
                ZELDA: {
                    "image": IMAGE_ZELDA,
                    "engine": str(racine / "moteurs/lichii"),
                    "revision": "lichii-30",
                }
            },
        },
        changes,
    )


def switch2_joueur(racine: Path, joueur: str = "joueur-ami") -> dict:
    config = switch2(racine)
    slot = racine / "state" / SWITCH2 / joueur
    ecrire(slot / "home/.local/share/eden/nand/user/save/0000000000000000/partie.bin", b"ma partie")
    ecrire(slot / "emulator.ini", b"[Ancien]\nvaleur=1\n")
    return config


# --- Xbox 360 (Xenia) -----------------------------------------------------------------


def xbox360(racine: Path, ouverte: bool = False, **changes) -> dict:
    ecrire(racine / "moteurs/xenia/usr/bin/xenia_edge", b"faux moteur")
    cle = racine / "cle-des-profils"
    cle.write_text(CLE.hex())
    cle.chmod(0o644 if ouverte else 0o600)
    return configuration(
        {
            "image": IMAGE,
            "engine": str(racine / "moteurs/xenia"),
            "state": str(racine / "state"),
            "profile_key": str(cle),
            "refresh_hz": 120,
            "captures_s": 30,
        },
        changes,
    )


def xbox360_profil_existant(racine: Path) -> dict:
    """Un profil déjà sur le disque porte les sauvegardes de son joueur: il reste."""
    config = xbox360(racine)
    content = racine / "state" / SONIC / "debloquee/xenia/content"
    profil = "E030000000000002"
    ecrire(content / profil / "FFFE07D1/00010000" / profil / "Account", b"profil deja la")
    ecrire(content / profil / "534507D6/00000001/SAVE", b"partie du joueur 2")
    ecrire(content.parent / "cache_host/shader.bin", b"cache hors copie")
    return config


def xbox360_ecran_d_hier(racine: Path) -> dict:
    """L'emplacement garde le `display.json` d'une partie d'hier. La salle doit le
    retirer avant de lancer le moteur: sinon elle prendrait l'ancien compositeur pour
    le nouveau, prêt. Avec un conteneur refusé, rien ne le réécrit, et son retrait se
    voit dans l'arbre (moteurs-critique, revue du 22 novembre 2026)."""
    config = xbox360(racine)
    ecrire(racine / "state" / SONIC / "neuve/display.json", b'{"WAYLAND_DISPLAY": "wayland-0"}')
    return config


# --- PlayStation 2 (PCSX2) ------------------------------------------------------------


def ps2(racine: Path, ouvert: bool = False, rom: bytes | None = None, **changes) -> dict:
    ecrire(racine / "moteurs/pcsx2/usr/bin/pcsx2-qt", b"faux moteur")
    bios = racine / "bios/scph-essai.bin"
    bios.parent.mkdir(parents=True)
    with bios.open("wb") as fichier:
        fichier.truncate(TAILLE_BIOS)
    bios.chmod(0o644 if ouvert else 0o600)
    contenu = images.iso({"SYSTEM.CNF": images.system_cnf("SLES_549.45")}) if rom is None else rom
    ecrire(racine / "roms/jeu.iso", contenu)
    return configuration(
        {
            "image": IMAGE,
            "engine": str(racine / "moteurs/pcsx2"),
            "state": str(racine / "state"),
            "bios": str(bios),
            "refresh_hz": 120,
            "captures_s": 30,
        },
        changes,
    )


def ps2_bios_relatif(racine: Path) -> dict:
    """Un BIOS valable que le dossier courant du worker trouve par un chemin relatif:
    seul le chemin relatif fait refuser. `docker -v` l'aurait lu comme un volume."""
    relatif = Path("bios/scph-essai.bin")
    bios = racine / "cwd" / relatif
    bios.parent.mkdir(parents=True)
    with bios.open("wb") as fichier:
        fichier.truncate(TAILLE_BIOS)
    bios.chmod(0o600)
    return ps2(racine, bios=str(relatif))


def ps2_jeu_du_bios(racine: Path) -> dict:
    """Le jeu du BIOS tel que l'outil d'extraction l'écrit, aux extensions en
    capitales: le NVM et le MEC sont copiés dans `<emplacement>/bios/` en 0600, le
    ROM1 est monté en lecture seule sur /bios/bios.rom1, l'EROM n'est pas monté."""
    config = ps2(racine)
    bios = Path(config["bios"])
    for extension, taille in (("NVM", 1024), ("MEC", 4), ("ROM1", 512 * 1024), ("EROM", 1024)):
        compagnon = bios.with_name(f"{bios.stem}.{extension}")
        with compagnon.open("wb") as fichier:
            fichier.write(extension.encode())
            fichier.truncate(taille)
        compagnon.chmod(0o400)
    return config


# --- PlayStation 3 (RPCS3) ------------------------------------------------------------


def disque_ps3(titre: str = "BLES01951", eboot: bytes = b"SCE\x00\x00\x00\x00\x02") -> bytes:
    return images.iso(
        {
            "PS3_DISC.SFB": b".SFB",
            "PS3_GAME/PARAM.SFO": images.psf({"TITLE_ID": titre, "CATEGORY": "DG"}),
            "PS3_GAME/USRDIR/EBOOT.BIN": eboot + bytes(60),
        }
    )


def ps3(racine: Path, rom: bytes | None = None, **changes) -> dict:
    ecrire(racine / "moteurs/rpcs3/usr/bin/rpcs3", b"faux moteur")
    firmware = racine / "firmware/dev_flash"
    ecrire(firmware / "vsh/etc/version.txt", b"release:04.9300:\nbuild:68500,20260108:\n")
    ecrire(firmware / "sys/external/libsysutil.sprx", b"module du firmware")
    ecrire(racine / "roms/jeu.iso", disque_ps3() if rom is None else rom)
    return configuration(
        {
            "image": IMAGE,
            "engine": str(racine / "moteurs/rpcs3"),
            "state": str(racine / "state"),
            "firmware": str(firmware),
            "refresh_hz": 120,
            "captures_s": 30,
        },
        changes,
    )


def ps3_deja_joue(racine: Path) -> dict:
    """Un emplacement déjà joué: son firmware, une sauvegarde rangée sous le titre de
    la famille, les 4,7 Go installés par le jeu et ses caches. La copie ne prend que
    la sauvegarde."""
    config = ps3(racine)
    rpcs3 = racine / "state" / NARUTO / "neuve/home/.config/rpcs3"
    ecrire(rpcs3 / "dev_flash/vsh/etc/version.txt", b"release:04.9300:\n")
    ecrire(rpcs3 / "dev_hdd0/home/00000001/savedata/BLES01764-NARUTO_STORM3-/STORM3.S", b"partie")
    ecrire(rpcs3 / "dev_hdd0/game/BLES01951/USRDIR/data.cpk", b"installation du jeu")
    ecrire(rpcs3.parent.parent / ".cache/rpcs3/cache/BLES01951/ppu.obj", b"cache")
    ecrire(rpcs3 / "config.yml", b"Video:\n  Renderer: Vulkan\n")
    return config


def ps3_reglages_exclus(racine: Path) -> dict:
    """Black Ops II avec le fichier qu'une salle de la branche du 4 décembre au
    matin a écrit à son nom: son entrée est exclue, le fichier part (ADR D75)."""
    config = ps3(racine, rom=disque_ps3("BLES01717"))
    rpcs3 = racine / "state" / BO2 / "neuve/home/.config/rpcs3"
    ecrire(
        rpcs3 / "custom_configs/config_BLES01717.yml",
        b"Core:\n  SPU Block Size: Safe\n"
        b"Video:\n  Accurate ZCULL stats: false\n  Relaxed ZCULL Sync: false\n",
    )
    return config


def ps3_reglages_perimes(racine: Path) -> dict:
    """Naruto, sans entrée dans la base de RPCS3, avec ce qu'une partie d'avant ou
    un conteneur a pu laisser: des réglages à son nom qui choisissent
    l'interpréteur, et une base de l'interface. Les deux partent (ADR D75)."""
    config = ps3(racine)
    rpcs3 = racine / "state" / NARUTO / "neuve/home/.config/rpcs3"
    ecrire(
        rpcs3 / "custom_configs/config_BLES01951.yml",
        b"Video:\n  Shader Mode: Shader Interpreter only\n",
    )
    ecrire(rpcs3 / "GuiConfigs/config_database.dat", b'{"return_code": 0, "games": {}}')
    return config


#: Le verrou du partage de Naruto, que tient la salle qui l'écrit.
VERROU_NARUTO = f"state/{NARUTO}/partage-rpcs3/ecrivain.lock"


def ps3_partage(racine: Path, achevee: bool = True) -> dict:
    """Le partage de Naruto tel qu'une première salle l'a laissé (labo j2): le
    dossier du titre et son PARAM.SFO, une image, les données, puis
    USRDIR/installlog.log, que le jeu écrit en dernier. Sans lui, l'installation
    a été interrompue ou se poursuit dans l'autre salle."""
    config = ps3(racine)
    jeu = racine / "state" / NARUTO / "partage-rpcs3/game/BLES01951"
    ecrire(jeu / "PARAM.SFO", b"PSF\x00 de l'installation")
    ecrire(jeu / "ICON0.PNG", b"icone")
    ecrire(jeu / "USRDIR/data/sim/data.cpk", b"installation du jeu")
    if achevee:
        ecrire(jeu / "USRDIR/installlog.log", b"")
    ecrire(racine / "state" / NARUTO / "partage-rpcs3/cache/BLES01951/ppu.obj.gz", b"compile")
    ecrire(racine / VERROU_NARUTO, b"")
    return config


#: Les content ID des scénarios de contenus (ADR D76): la mise à jour 1.19 et un contenu
#: payant de Black Ops II, un contenu de Black Ops (BLES01031, hors de la bibliothèque),
#: et un contenu de Naruto inventé, dans le dossier que son paquet nommerait.
BO2_MAJ = "EP0002-BLES01717_00-CODBLOPS2PATCH09"
BO2_DLC = "EP0002-BLES01717_00-CODBLACKOPS2DLC2"
BO1_DLC = "EP0002-BLES01031_00-CODBLACKOPSDLC02"
NARUTO_DLC = "EP0700-BLES01951_00-NARUTOSTORM3DLC1"
#: Deux contenus de LittleBigPlanet 2: l'un dans BCES00850DLC0 (9 des 40 paquets du
#: propriétaire), l'autre, inventé, dans le dossier du titre (où vont les 31 autres).
LBP2_DLC = "EP9000-BCES00850_00-LBPDLCDSTRCO0001"
LBP2_DANS_LE_TITRE = "EP9000-BCES00850_00-LBP2COSTUME00031"
#: Les verrous des partages de Black Ops II et de LittleBigPlanet 2, tenus par une autre salle.
VERROU_BO2 = f"state/{BO2}/partage-rpcs3/ecrivain.lock"
VERROU_LBP2 = f"state/{LBP2}/partage-rpcs3/ecrivain.lock"
#: Le verrou des lecteurs du partage de LittleBigPlanet 2, que l'outil des contenus tient seul
#: avec celui de l'écrivain pendant qu'il installe (revue du 5 décembre 2026, la nuit).
LECTEURS_LBP2 = f"state/{LBP2}/partage-rpcs3/lecteurs.lock"


def recu_des_contenus(partage: Path, titre: str, *contenus: tuple[str, str, int]) -> None:
    """Le reçu de moteurs/rpcs3/contenus.py, réduit à ce que la salle en lit."""
    ecrire(
        partage / "contenus.json",
        json.dumps(
            {
                "format": 1,
                "titre": titre,
                "contenus": [
                    {"content_id": cid, "dossier": dossier, "drm": drm}
                    for cid, dossier, drm in contenus
                ],
            }
        ).encode(),
    )


def ps3_contenus(racine: Path) -> dict:
    """Black Ops II avec sa mise à jour et un contenu payant installés dans le partage,
    et les licences du propriétaire dans un dossier: celle du contenu va dans exdata,
    celle de Black Ops non."""
    licences = racine / "licences"
    ecrire(licences / f"{BO2_DLC}.rap", bytes(range(16)))
    ecrire(licences / f"{BO1_DLC}.rap", bytes(range(16, 32)))
    config = ps3(racine, rom=disque_ps3("BLES01717"), licences=str(licences))
    partage = racine / "state" / BO2 / "partage-rpcs3"
    ecrire(partage / "game/BLES01717/PARAM.SFO", b"PSF\x00 de la mise a jour")
    ecrire(partage / "game/BLES01717/USRDIR/EBOOT.BIN", b"SCE\x00 de la mise a jour")
    recu_des_contenus(partage, "BLES01717", (BO2_MAJ, "BLES01717", 3), (BO2_DLC, "BLES01717", 2))
    return config


def ps3_contenus_lecture(racine: Path) -> dict:
    """Le partage achevé de Naruto, avec un contenu que le reçu nomme dans son propre
    dossier, et un dossier qu'il ne nomme pas: la salle qui lit relie le premier seul."""
    config = ps3_partage(racine)
    partage = racine / "state" / NARUTO / "partage-rpcs3"
    ecrire(partage / "game/BLES01951DLC0/PARAM.SFO", b"PSF\x00 du contenu")
    ecrire(partage / "game/BLES01951DLC0/USRDIR/costume.edat", b"NPD")
    ecrire(partage / "game/NPEB00001/PARAM.SFO", b"PSF\x00 d'un autre jeu")
    recu_des_contenus(partage, "BLES01951", (NARUTO_DLC, "BLES01951DLC0", 3))
    return config


def ps3_contenus_bo2_lecture(racine: Path) -> dict:
    """Black Ops II pendant la partie d'une autre salle (demande du propriétaire,
    5 décembre 2026): le jeu n'écrit rien dans dev_hdd0/game, le dossier BLES01717 du
    partage vient de l'outil et son reçu le nomme. La salle le lit sans marque, le
    relie entrée par entrée et reçoit la licence de son contenu."""
    licences = racine / "licences"
    ecrire(licences / f"{BO2_DLC}.rap", bytes(range(16)))
    config = ps3(racine, rom=disque_ps3("BLES01717"), licences=str(licences))
    partage = racine / "state" / BO2 / "partage-rpcs3"
    ecrire(partage / "game/TEST12345/USRDIR/.keep", b"")
    ecrire(partage / "game/BLES01717/PARAM.SFO", b"PSF\x00 de la mise a jour")
    ecrire(partage / "game/BLES01717/ICON0.PNG", b"icone du contenu")
    ecrire(partage / "game/BLES01717/USRDIR/EBOOT.BIN", b"SCE\x00 de la mise a jour")
    ecrire(partage / "game/BLES01717/USRDIR/dlc2.edat", b"NPD")
    recu_des_contenus(partage, "BLES01717", (BO2_MAJ, "BLES01717", 3), (BO2_DLC, "BLES01717", 2))
    ecrire(racine / VERROU_BO2, b"")
    return config


def ps3_contenus_prive(racine: Path) -> dict:
    """LittleBigPlanet 2 pendant la partie d'une autre salle: son partage n'a pas
    USRDIR/hash.dat, la marque de la disposition C (ADR D77), et il se joue en privé, son
    installation dans l'emplacement. Il relie BCES00850DLC0, que le
    reçu nomme (les 9 contenus du partage de production y vont); ni BCES00850, où le jeu
    s'installe, ni BCES00850_USER1, son cache par joueur, que le reçu ne nomme pas. Un
    paquet au dossier du titre passe par la copie privée (`ps3-copie-privee`): sans son
    historique, la salle refuserait (revue du 5 décembre 2026)."""
    config = ps3(racine, rom=disque_ps3("BCES00850"))
    partage = racine / "state" / LBP2 / "partage-rpcs3"
    ecrire(partage / "game/BCES00850/PARAM.SFO", b"PSF\x00 de l'installation")
    ecrire(partage / "game/BCES00850/USRDIR/data.farc", b"installation du jeu")
    ecrire(partage / "game/BCES00850_USER1/USRDIR/bigfart1", b"cache du joueur")
    ecrire(partage / "game/BCES00850DLC0/PARAM.SFO", b"PSF\x00 du contenu")
    ecrire(partage / "game/BCES00850DLC0/USRDIR/costume.edat", b"NPD")
    recu_des_contenus(partage, "BCES00850", (LBP2_DLC, "BCES00850DLC0", 2))
    ecrire(racine / VERROU_LBP2, b"")
    return config


def ps3_personnels(racine: Path) -> dict:
    """LittleBigPlanet 2, la salle qui écrit le partage (5 décembre 2026): la personne a
    déjà son dossier BCES00850_USER1, prêté au partage le temps de la partie puis rendu
    (ADR D73, troisième amendement). Le partage, copié du labo, tient le dossier
    BCES00850_USER1 de quelqu'un d'autre, mis de côté, et le point de montage vide
    BCES00850_USER2 d'une partie d'avant, retiré. L'installation du jeu et NPEA00243, que
    RPCS3 installe depuis le disque, restent au partage."""
    config = ps3(racine, rom=disque_ps3("BCES00850"))
    partage = racine / "state" / LBP2 / "partage-rpcs3"
    ecrire(partage / "game/BCES00850/PARAM.SFO", b"PSF\x00 de l'installation")
    ecrire(partage / "game/BCES00850/USRDIR/data.farc", b"installation du jeu")
    ecrire(partage / "game/NPEA00243/PARAM.SFO", b"PSF\x00 du disque")
    ecrire(partage / "game/BCES00850_USER1/PARAM.SFO", b"PSF\x00 de quelqu'un d'autre")
    ecrire(partage / "game/BCES00850_USER1/USRDIR/bigfart1", b"profil de quelqu'un d'autre")
    (partage / "game/BCES00850_USER2").mkdir()
    sien = racine / "state" / LBP2 / "joueur-ami/home/.config/rpcs3/dev_hdd0/game/BCES00850_USER1"
    ecrire(sien / "PARAM.SFO", b"PSF\x00 de la personne")
    ecrire(sien / "USRDIR/littlefart3", b"profil de la personne")
    return config


#: Le jeton du prêt de la salle tuée, dans son registre et à la racine de son emplacement.
JETON_DU_PRET = "20261121T230000-1795302000000000000"


def ps3_prets_d_une_salle_tuee(racine: Path) -> dict:
    """LittleBigPlanet 2, la salle de joueur-ami prend le verrou après une salle tuée
    pendant sa partie (ADR D73, troisième amendement), la salle 2: son moteur tourne encore
    sous dockerd, le dev_hdd0/game du partage monté en écriture, et il est arrêté sous le
    verrou de la salle 2 avant tout rendu. Le dossier de joueur-autre est encore prêté au
    partage, le registre le nomme, et l'emplacement tient son jeton. Il retourne à
    l'emplacement de joueur-autre, avec BCES00850_USER2 que sa partie a créé, ni à celui
    de la salle ni de côté; puis la salle prête le sien, le temps de sa partie, et le rend
    après l'arrêt."""
    config = ps3(racine, rom=disque_ps3("BCES00850"))
    partage = racine / "state" / LBP2 / "partage-rpcs3"
    ecrire(partage / "game/BCES00850/PARAM.SFO", b"PSF\x00 de l'installation")
    ecrire(partage / "game/BCES00850_USER1/PARAM.SFO", b"PSF\x00 de l'autre personne")
    ecrire(partage / "game/BCES00850_USER1/USRDIR/littlefart5", b"profil de l'autre personne")
    ecrire(partage / "game/BCES00850_USER2/USRDIR/bigfart1", b"cree pendant la partie")
    ecrire(
        partage / "prets.json",
        json.dumps(
            {
                "format": 1,
                "emplacement": "joueur-autre",
                "jeton": JETON_DU_PRET,
                "dossiers": ["BCES00850_USER1"],
            }
        ).encode(),
    )
    ecrire(racine / "state" / LBP2 / "joueur-autre/pret-au-partage", f"{JETON_DU_PRET}\n".encode())
    (racine / "salles/2").mkdir(parents=True)
    sien = racine / "state" / LBP2 / "joueur-ami/home/.config/rpcs3/dev_hdd0/game/BCES00850_USER1"
    ecrire(sien / "PARAM.SFO", b"PSF\x00 de la personne")
    ecrire(sien / "USRDIR/littlefart3", b"profil de la personne")
    return config


#: La mise à jour de LittleBigPlanet 2 (ses 32 versions portent ce content ID) et les
#: drapeaux d'une mise à jour (PATCH, 0x10, compris), ceux du labo du 4 décembre 2026.
LBP2_MAJ = "EP9000-BCES00850_00-LBP2PATCH0000000"
MISE_A_JOUR = 0x85A


def paquet_ps3(chemin: Path, cid: str) -> dict:
    """Un paquet dont seul le content ID à 0x30 compte ici: la salle n'en lit que la
    taille et l'empreinte, le faux RPCS3 de l'amorce le titre. Son entrée d'historique."""
    octets = b"\x7fPKG" + bytes(0x2C) + cid.encode().ljust(0x30, b"\0") + b"donnees" * 8
    ecrire(chemin, octets)
    return {
        "content_id": cid,
        "dossier": "BCES00850",
        "paquet": str(chemin),
        "sha256": hashlib.sha256(octets).hexdigest(),
        "octets": len(octets),
        "type_de_contenu": 4,
        "controle_de_version": True,
    }


def ps3_copie_privee(racine: Path) -> dict:
    """LittleBigPlanet 2 pendant la partie d'une autre salle, après la décision du
    propriétaire du 5 décembre 2026 (« Sa propre copie à jour »): le reçu de l'outil
    garde l'historique de ce qu'il a installé dans BCES00850 (une mise à jour, un
    costume). La salle privée les refait dans son emplacement, dans le même ordre, par le
    conteneur de l'outil, puis relie BCES00850DLC0 comme avant; elle reçoit les licences
    du costume et du contenu."""
    licences = racine / "licences"
    ecrire(licences / f"{LBP2_DLC}.rap", bytes(range(16)))
    ecrire(licences / f"{LBP2_DANS_LE_TITRE}.rap", bytes(range(16, 32)))
    config = ps3(racine, rom=disque_ps3("BCES00850"), licences=str(licences))
    partage = racine / "state" / LBP2 / "partage-rpcs3"
    # La version de la dernière mise à jour de l'historique: sinon la salle refuse.
    ecrire(
        partage / "game/BCES00850/PARAM.SFO",
        images.psf({"TITLE_ID": "BCES00850", "CATEGORY": "GD", "APP_VER": "01.33"}),
    )
    ecrire(partage / "game/BCES00850/USRDIR/data.farc", b"installation du jeu")
    ecrire(partage / "game/BCES00850DLC0/PARAM.SFO", b"PSF\x00 du contenu")
    ecrire(partage / "game/BCES00850DLC0/USRDIR/costume.edat", b"NPD")
    maj = paquet_ps3(racine / "paquets/maj-0133.pkg", LBP2_MAJ)
    costume = paquet_ps3(racine / "paquets/costume.pkg", LBP2_DANS_LE_TITRE)
    historique = [
        {**maj, "ordre": 1, "version": "01.33", "drm": 3, "drapeaux": MISE_A_JOUR},
        {**costume, "ordre": 2, "version": "01.00", "drm": 2, "drapeaux": 8},
    ]
    ecrire(
        partage / "contenus.json",
        json.dumps(
            {
                "format": 1,
                "titre": "BCES00850",
                "contenus": [
                    {"content_id": LBP2_DLC, "dossier": "BCES00850DLC0", "drm": 2},
                    {
                        "content_id": LBP2_MAJ,
                        "dossier": "BCES00850",
                        "drm": 3,
                        "sha256": maj["sha256"],
                    },
                    {
                        "content_id": LBP2_DANS_LE_TITRE,
                        "dossier": "BCES00850",
                        "drm": 2,
                        "sha256": costume["sha256"],
                    },
                ],
                "historique": historique,
            }
        ).encode(),
    )
    ecrire(racine / VERROU_LBP2, b"")
    return config


def lbp2_a_jour(partage: Path, version: str = "01.33") -> Path:
    """Le dossier du titre du partage de LittleBigPlanet 2 qu'un écrivain a laissé, à jour et
    fusionné, réduit du partage du labo lbp-lecteur (etats/c, 5 décembre 2026): la marque de
    la disposition C (ADR D77), USRDIR/hash.dat que seul le jeu écrit, et cumulative.txt
    égal à l'APP_VER sans aucun patch_*.farc."""
    jeu = partage / "game/BCES00850"
    ecrire(
        jeu / "PARAM.SFO",
        images.psf({"TITLE_ID": "BCES00850", "CATEGORY": "HG", "APP_VER": version}),
    )
    ecrire(jeu / "ICON0.PNG", b"icone")
    ecrire(jeu / "TROPDIR/NPWR01224_00/TROPHY.TRP", b"trophees")
    ecrire(jeu / "USRDIR/EBOOT.BIN", b"SCE\x00 de la mise a jour")
    ecrire(jeu / "USRDIR/hash.dat", bytes(range(20)))
    ecrire(jeu / "USRDIR/data.farc", b"installation du jeu")
    ecrire(jeu / "USRDIR/finalfantasy.edat", b"NPD")
    ecrire(jeu / "USRDIR/gamedata/audio/musique.fsb", b"son")
    ecrire(jeu / "USRDIR/output/brg_patch.map", b"carte de la mise a jour")
    ecrire(jeu / "USRDIR/output/dl", bytes(4096) + b"telechargement")
    ecrire(jeu / "USRDIR/patches/cumulative_0133.farc", b"fusion")
    ecrire(jeu / "USRDIR/patches/cumulative.txt", b"0133")
    return jeu


def lbp2_dlc0_et_sien(racine: Path, partage: Path) -> None:
    """Le contenu de BCES00850DLC0 que le reçu nomme, et le dossier de la personne de
    joueur-ami, BCES00850_USER1, dans son emplacement."""
    ecrire(partage / "game/BCES00850DLC0/PARAM.SFO", b"PSF\x00 du contenu")
    ecrire(partage / "game/BCES00850DLC0/USRDIR/costume.edat", b"NPD")
    sien = racine / "state" / LBP2 / "joueur-ami/home/.config/rpcs3/dev_hdd0/game/BCES00850_USER1"
    ecrire(sien / "PARAM.SFO", b"PSF\x00 de la personne")
    ecrire(sien / "USRDIR/littlefart3", b"profil de la personne")


def ps3_lecture_c(racine: Path) -> dict:
    """LittleBigPlanet 2 pendant la partie d'une autre salle, le partage à jour et marqué
    (décision du propriétaire du 5 décembre 2026, la nuit; ADR D77): la salle lit dans la
    disposition C. Le dossier du titre de l'emplacement relie chaque entrée du partage sauf
    USRDIR; USRDIR relie les siennes sauf output, privé, et EBOOT.BIN, copié; output relie
    brg_patch.map et reçoit dl. Rien n'est installé ni écrit au partage; BCES00850DLC0 se
    relie et sa licence vient; le dossier de la personne reste dans son emplacement."""
    licences = racine / "licences"
    ecrire(licences / f"{LBP2_DLC}.rap", bytes(range(16)))
    config = ps3(racine, rom=disque_ps3("BCES00850"), licences=str(licences))
    partage = racine / "state" / LBP2 / "partage-rpcs3"
    lbp2_a_jour(partage)
    lbp2_dlc0_et_sien(racine, partage)
    recu_des_contenus(partage, "BCES00850", (LBP2_DLC, "BCES00850DLC0", 2))
    ecrire(racine / VERROU_LBP2, b"")
    return config


def ps3_c_vers_prive(racine: Path) -> dict:
    """La disposition C d'hier, puis le propriétaire installe une mise à jour que personne
    n'a encore fusionnée (patch_0134.farc dans USRDIR/patches): le partage perd sa marque.
    La salle défait la disposition (liens, copie d'EBOOT.BIN, le PARAM.SFO de RPCS3, son
    output privé), le dit au journal, puis installe sa copie privée dans un dossier sans
    lien mort (ADR D77, ordre du propriétaire: B après avoir défait C)."""
    licences = racine / "licences"
    ecrire(licences / f"{LBP2_DLC}.rap", bytes(range(16)))
    ecrire(licences / f"{LBP2_DANS_LE_TITRE}.rap", bytes(range(16, 32)))
    config = ps3(racine, rom=disque_ps3("BCES00850"), licences=str(licences))
    partage = racine / "state" / LBP2 / "partage-rpcs3"
    jeu = lbp2_a_jour(partage, version="01.34")
    ecrire(jeu / "USRDIR/patches/patch_0134.farc", b"mise a jour pas encore fusionnee")
    lbp2_dlc0_et_sien(racine, partage)
    # Ce que la salle C d'hier a laissé dans l'emplacement (labo lbp-lecteur, emplacement n2).
    ici = racine / "state" / LBP2 / "joueur-ami/home/.config/rpcs3/dev_hdd0/game/BCES00850"
    ecrire(ici / "PARAM.SFO", b"PSF\x00 que RPCS3 a reecrit")
    ecrire(ici / "USRDIR/EBOOT.BIN", b"SCE\x00 de la mise a jour")
    ecrire(ici / "USRDIR/output/dl", b"ecrit par le jeu")
    ecrire(ici / "USRDIR/output/dad_cache/cache", b"cache du jeu")
    for nom in ("ICON0.PNG", "TROPDIR"):
        (ici / nom).symlink_to(f"/partage-rpcs3/game/BCES00850/{nom}")
    for nom in ("data.farc", "finalfantasy.edat", "gamedata", "hash.dat", "patches"):
        (ici / "USRDIR" / nom).symlink_to(f"/partage-rpcs3/game/BCES00850/USRDIR/{nom}")
    (ici / "USRDIR/output/brg_patch.map").symlink_to(
        "/partage-rpcs3/game/BCES00850/USRDIR/output/brg_patch.map"
    )
    maj1 = paquet_ps3(racine / "paquets/maj-0133.pkg", LBP2_MAJ)
    costume = paquet_ps3(racine / "paquets/costume.pkg", LBP2_DANS_LE_TITRE)
    maj2 = paquet_ps3(racine / "paquets/maj-0134.pkg", LBP2_MAJ)
    # Les 32 mises à jour de LittleBigPlanet 2 portent le même content ID, pas les mêmes octets.
    octets = (racine / "paquets/maj-0134.pkg").read_bytes() + b" 01.34"
    ecrire(racine / "paquets/maj-0134.pkg", octets)
    maj2 = {**maj2, "sha256": hashlib.sha256(octets).hexdigest(), "octets": len(octets)}
    historique = [
        {**maj1, "ordre": 1, "version": "01.33", "drm": 3, "drapeaux": MISE_A_JOUR},
        {**costume, "ordre": 2, "version": "01.00", "drm": 2, "drapeaux": 8},
        {**maj2, "ordre": 3, "version": "01.34", "drm": 3, "drapeaux": MISE_A_JOUR},
    ]
    ecrire(
        partage / "contenus.json",
        json.dumps(
            {
                "format": 1,
                "titre": "BCES00850",
                "contenus": [
                    {"content_id": LBP2_DLC, "dossier": "BCES00850DLC0", "drm": 2},
                    {
                        "content_id": LBP2_DANS_LE_TITRE,
                        "dossier": "BCES00850",
                        "drm": 2,
                        "sha256": costume["sha256"],
                    },
                    {
                        "content_id": LBP2_MAJ,
                        "dossier": "BCES00850",
                        "drm": 3,
                        "sha256": maj2["sha256"],
                    },
                ],
                "historique": historique,
            }
        ).encode(),
    )
    ecrire(racine / VERROU_LBP2, b"")
    return config


# --- PlayStation 4 (shadPS4) ----------------------------------------------------------


#: L'ATELIER LITTLEBIGPLANET (ADR D81, 7 décembre 2026): LittleBigPlanet 3, une personne
#: qui a un compte, le réseau interne et isolé que le porteur rejoint. Tout est factice:
#: le compte (NPID et mot de passe d'essai), le correctif (deux petits textes, pas le
#: fichier de Patchwork) et le profil modèle (deux fichiers).
LBP3 = "bces01663"
RESEAU_LBP = "nel3ab-lbp-jeu"
PORTEUR_LBP = "busybox@sha256:" + "dc2d74b2" * 8
#: Le compte d'essai: aucun doré ne doit porter l'un ou l'autre (`test_adaptateur.py`).
NPID_LBP = "Essai-Dore"
MOT_DE_PASSE_LBP = "D0E5" * 16
#: L'étiquette de ce compte sur un porteur (`adaptateur.etiquette_du_compte`, qu'un essai de
#: l'adaptateur compare à celle-ci): les 16 premiers chiffres du sha256 du NPID préfixé.
ETIQUETTE_LBP = hashlib.sha256(b"nel3ab-lbp-compte\0" + NPID_LBP.encode()).hexdigest()[:16]
CORRECTIF_LBP = {
    "imported_patch.yml": b'Version: 1.2\nPPU-essai:\n  "Serveur local": {}\n',
    "patch_config.yml": b'PPU-essai:\n  "Serveur local":\n    Enabled: true\n',
}
MODELE_LBP3 = {
    "BCES01663_USER1/PARAM.SFO": b"PSF\x00 du profil modele",
    "BCES01663_USER1/USRDIR/bigfart8": b"la lune du modele",
}


def ps3_lbp(
    racine: Path,
    compte: bool = True,
    correctif: dict[str, bytes] = CORRECTIF_LBP,
    emplacement: str = "joueur-ami",
) -> dict:
    """LittleBigPlanet 3 avec la clé `lbp` de ps3.json: lbp.json dans `lbp/` à côté de
    config.json, le correctif et le modèle de l'opérateur, le compte de `emplacement`."""
    config = ps3(racine, rom=disque_ps3("BCES01663"), lbp="lbp.json")
    partage = racine / "partage-lbp"
    for nom, octets in correctif.items():
        ecrire(partage / "correctif" / nom, octets)
    modele = partage / "modeles/BCES01663"
    for relatif, octets in MODELE_LBP3.items():
        ecrire(modele / relatif, octets)
    ecrire(
        modele / "manifeste.json",
        json.dumps(
            {"fichiers": {r: hashlib.sha256(o).hexdigest() for r, o in MODELE_LBP3.items()}}
        ).encode(),
    )
    comptes = racine / "lbp/comptes"
    comptes.mkdir(parents=True)
    if compte:
        ecrire(
            comptes / f"{emplacement}.json",
            json.dumps({"npid": NPID_LBP, "mot_de_passe": MOT_DE_PASSE_LBP}).encode(),
        )
        (comptes / f"{emplacement}.json").chmod(0o600)
    ecrire(
        racine / "lbp/lbp.json",
        json.dumps(
            {
                "reseau": RESEAU_LBP,
                "porteur": PORTEUR_LBP,
                "rpcn": "10.213.62.12",
                "correctif": {n: hashlib.sha256(o).hexdigest() for n, o in CORRECTIF_LBP.items()},
                "dossier_correctif": str(partage / "correctif"),
                "modeles": str(partage / "modeles"),
                "comptes": str(comptes),
            }
        ).encode(),
    )
    return config


def ps3_lbp_d_hier_en_ligne(racine: Path) -> dict:
    """La même personne, partie en ligne hier: rpcn.yml et le correctif sont encore dans son
    emplacement (une salle tuée ne retire pas rpcn.yml), et elle a déjà son profil."""
    config = ps3_lbp(racine)
    rpcs3 = racine / "state" / LBP3 / "joueur-ami/home/.config/rpcs3"
    ecrire(rpcs3 / "rpcn.yml", b"Version: 2\nNPID: d'hier\n")
    ecrire(rpcs3 / "patches/imported_patch.yml", CORRECTIF_LBP["imported_patch.yml"])
    ecrire(rpcs3 / "patch_config.yml", CORRECTIF_LBP["patch_config.yml"])
    ecrire(rpcs3 / "dev_hdd0/game/BCES01663_USER1/USRDIR/bigfart8", b"la lune de la personne")
    return config


def jeu_ps4(dossier: Path, titre: str = "CUSA20499", categorie: str = "gd") -> None:
    ecrire(dossier / "eboot.bin", b"\x7fELF faux")
    ecrire(
        dossier / "sce_sys/param.sfo",
        images.psf({"TITLE_ID": titre, "CATEGORY": categorie, "APP_VER": "01.00"}),
    )


def ps4(racine: Path, nom: str = "CUSA20499", **changes) -> dict:
    ecrire(racine / "moteurs/shadps4/usr/bin/shadps4", b"faux moteur")
    (racine / "addcont").mkdir()
    jeu_ps4(racine / "roms" / nom)
    return configuration(
        {
            "image": IMAGE,
            "engine": str(racine / "moteurs/shadps4"),
            "state": str(racine / "state"),
            "addcont": str(racine / "addcont"),
            "refresh_hz": 120,
            "captures_s": 30,
        },
        changes,
    )


def ps4_mise_a_jour(racine: Path) -> dict:
    config = ps4(racine)
    jeu_ps4(racine / "roms/CUSA20499-UPDATE", categorie="gp")
    return config


def ps4_contenu(racine: Path) -> dict:
    """Le contenu de Cuphead, et celui d'un autre titre que la salle ne doit pas monter."""
    config = ps4(racine)
    ecrire(racine / "addcont/CUSA20499/CUPHEADDLC000000/sce_sys/param.sfo", b"contenu")
    ecrire(racine / "addcont/CUSA00001/AUTRE/sce_sys/param.sfo", b"autre titre")
    return config


def ps4_dossier_pointe(racine: Path) -> dict:
    """Un dossier nommé avec un point: serve le monte avec son suffixe, et la mise à
    jour doit suivre au même chemin plus « -UPDATE »."""
    config = ps4(racine, nom="Cuphead.v1.04")
    jeu_ps4(racine / "roms/Cuphead.v1.04-UPDATE", categorie="gp")
    return config


def ps4_patch_voisin(racine: Path) -> dict:
    """Une mise à jour extraite sous -patch, que shadPS4 prendrait faute de -UPDATE:
    la salle ne la monte pas (D8) et écrit dans son journal le nom à lui donner."""
    config = ps4(racine)
    jeu_ps4(racine / "roms/CUSA20499-patch", categorie="gp")
    return config


def ps4_sans_eboot(racine: Path) -> dict:
    config = ps4(racine)
    (racine / "roms/CUSA20499/eboot.bin").unlink()
    return config


def ps4_mise_a_jour_seule(racine: Path) -> dict:
    """Le dossier d'une mise à jour (catégorie gp) donné comme un jeu."""
    config = ps4(racine)
    jeu_ps4(racine / "roms/CUSA20499", categorie="gp")
    return config


def ps4_fichier(racine: Path) -> dict:
    """Un fichier à la place du dossier du jeu."""
    config = ps4(racine, nom="ailleurs")
    ecrire(racine / "roms/CUSA20499", b"un fichier, pas un dossier")
    return config


# --- Les sauvegardes multiples (contrats.md §1, 8 décembre 2026) ----------------------

#: La sauvegarde n°2 de la personne de `joueur-ami`. Le n°1 garde le nom d'aujourd'hui,
#: les n°2 à 99 ajoutent `-s<n>` sans zéro devant (contrats.md §1.1). Une salle n'en lit
#: que le motif `SLOT`, qui l'accepte déjà. Le scénario `*-joueur-numerote` est donc celui
#: de `*-joueur` où l'emplacement joué devient le n°2, avec le n°1 déjà joué à côté: ses
#: commandes Docker sont celles de `*-joueur`, au nom de l'emplacement près (mesuré le
#: 8 décembre 2026). Seul l'atelier LittleBigPlanet cherche la personne derrière ce nom
#: (`emplacement.personne`, ADR D81).
JOUEUR_N2 = "joueur-ami-s2"
#: Une partie que le n°1 de la même personne tient déjà, à côté du n°2.
PARTIE_N1 = b"partie du numero 1 de joueur-ami"


def avec_le_n1(preparer: Callable[[Path], dict], titre: str, partie: str) -> Callable[[Path], dict]:
    """`preparer`, puis le n°1 de la personne, déjà joué: `partie` est un fichier du
    sous-arbre où la console range ses parties (`PARTIE` de control/.../sauvegardes.py).
    Une salle du n°2 n'y écrit rien: le doré montre ce fichier seul, inchangé, dans un
    n°1 sans copie datée ni verrou."""

    def preparer_avec_le_n1(racine: Path) -> dict:
        config = preparer(racine)
        ecrire(racine / "state" / titre / "joueur-ami" / partie, PARTIE_N1)
        return config

    return preparer_avec_le_n1


#: Le rpcn.yml qu'une salle en ligne tuée laisse dans son emplacement, puis dans son
#: archive quand une « nouvelle partie » le range (`retirer_les_rpcn_des_archives`).
RPCN_D_HIER = b"Version: 2\nNPID: d'hier\n"


def ps3_lbp_numerote(racine: Path) -> dict:
    """LittleBigPlanet 3 sur la sauvegarde n°2 de joueur-ami (contrats.md §6.2): le compte
    est celui de la personne, `joueur-ami.json`, et aucun fichier de compte ne porte de
    numéro. Le n°2 n'a pas encore de profil `BCES01663_USER1`: il reçoit le modèle. Le
    n°1, à côté, garde le sien, qui n'est ni copié ni prêté.

    Deux archives tiennent le rpcn.yml d'une salle tuée: celle du n°1, rangée par une
    « partie neuve » d'avant les numéros, et celle du n°2, qu'un `0-2` arrivé sur un n°2
    déjà là a rangée (contrats.md §2.5). La salle du n°2 ne vide que la sienne: chaque
    salle lit les archives de SON nom (`<emplacement>-<chiffres>`), jamais celles d'une
    autre sauvegarde de la personne."""
    config = ps3_lbp(racine)
    titre = racine / "state" / LBP3
    sien = titre / "joueur-ami/home/.config/rpcs3/dev_hdd0/game/BCES01663_USER1"
    ecrire(sien / "PARAM.SFO", b"PSF\x00 du profil du numero 1")
    ecrire(sien / "USRDIR/bigfart8", b"la lune du numero 1")
    for archive in ("joueur-ami-1795300000000000000", f"{JOUEUR_N2}-1795300000000000001"):
        ecrire(titre / "history" / archive / "home/.config/rpcs3/rpcn.yml", RPCN_D_HIER)
    return config


# --- Les cas communs à chaque console ------------------------------------------------


def communs(modele: Scenario) -> list[Scenario]:
    """Moteur arrêté ou planté, manettes incomplètes ou absentes, capture qui meurt,
    conteneur refusé, orphelins: les mêmes pour chaque console."""
    console = modele.nom
    return [
        replace(modele, nom=f"{console}-moteur-arrete", arret_apres=1),
        # Smash, le 30 novembre 2026 : le moteur s'arrête seul sur le code 134.
        # Sa sortie est gardée sous son heure de départ, dans `plantages/`.
        replace(modele, nom=f"{console}-moteur-plante", arret_apres=1, code_moteur=134),
        replace(modele, nom=f"{console}-manettes-incompletes", manettes=3),
        replace(modele, nom=f"{console}-manettes-absentes", manettes=None),
        replace(modele, nom=f"{console}-capture-relancee", capture_meurt=True, tours=10),
        replace(modele, nom=f"{console}-conteneur-refuse", echec_moteur=True),
        # Une partie tuée avec son script a laissé ses deux conteneurs ; une
        # autre salle en a deux à elle, que celle-ci ne doit pas toucher.
        replace(
            modele,
            nom=f"{console}-orphelins",
            orphelins=(
                ("nel3ab-switch-room-switch-ancien", "salles/1"),
                ("nel3ab-switch-room-switch-ancien-pads", "salles/1"),
                ("nel3ab-switch-room-switch-voisin", "salles/2"),
                ("nel3ab-switch-room-switch-voisin-pads", "salles/2"),
            ),
        ),
    ]


SW = Scenario("switch", "NEL3AB_SWITCH_CONFIG", switch, SWITCH)
S2 = Scenario("switch2", "NEL3AB_SWITCH2_CONFIG", switch2, SWITCH2, rom="jeu.nup")
XB = Scenario("x360", "NEL3AB_XBOX360_CONFIG", xbox360, SONIC, rom="Sonic.iso")

SCENARIOS_SWITCH = [
    replace(SW, nom="switch-neuve"),
    replace(
        SW,
        nom="switch-defauts",
        preparer=lambda r: switch(r, refresh_hz=ABSENT, hold_front_buffer=ABSENT),
    ),
    replace(SW, nom="switch-mises-a-jour", preparer=switch_mises_a_jour),
    replace(SW, nom="switch-cpuset", preparer=lambda r: switch(r, cpuset=" 0-2,6-8 ")),
    replace(SW, nom="switch-joueur", preparer=switch_joueur, emplacement="joueur-ami"),
    replace(
        SW,
        nom="switch-joueur-numerote",
        preparer=avec_le_n1(
            lambda r: switch_joueur(r, JOUEUR_N2),
            SWITCH,
            "data/bis/user/save/0000000000000001/0/save7.dat",
        ),
        emplacement=JOUEUR_N2,
    ),
    replace(
        SW,
        nom="switch-contenus-du-titre",
        preparer=switch_contenus_du_titre,
        emplacement="joueur-ami",
    ),
    replace(
        SW,
        nom="switch-lien-du-titre",
        preparer=switch_lien_du_titre,
        emplacement="joueur-ami",
    ),
    replace(SW, nom="switch-image-absente", preparer=lambda r: switch(r, image=ABSENT)),
    *communs(SW),
    replace(SW, nom="switch-refus-titre", titre=SONIC),
    replace(SW, nom="switch-refus-emplacement", emplacement="joueur-../x"),
    replace(SW, nom="switch-refus-refresh-0", preparer=lambda r: switch(r, refresh_hz=0)),
    replace(SW, nom="switch-tolerance-iso", rom="jeu.iso"),
    replace(
        SW,
        nom="switch-tolerance-moteur-absent",
        preparer=lambda r: switch(r, engine=str(r / "moteurs/absent")),
    ),
]

#: La sonde de latence de spikes/switch-room/latence: même adaptateur, ses deux
#: variables, et le programme de test monté en écriture.
SONDE = replace(
    SW,
    nom="sonde",
    preparer=lambda r: switch(r, hold_front_buffer=False),
    rom="jeu.nro",
    environnement={"NEL3AB_HOLD_FRONT_BUFFER": "1"},
    par_le_worker=False,
)

SCENARIOS_SWITCH2 = [
    replace(S2, nom="switch2-defaut"),
    replace(S2, nom="switch2-zelda", titre=ZELDA),
    replace(S2, nom="switch2-joueur", preparer=switch2_joueur, emplacement="joueur-ami"),
    replace(
        S2,
        nom="switch2-joueur-numerote",
        preparer=avec_le_n1(
            lambda r: switch2_joueur(r, JOUEUR_N2),
            SWITCH2,
            "home/.local/share/eden/nand/user/save/0000000000000000/partie.bin",
        ),
        emplacement=JOUEUR_N2,
    ),
    *communs(S2),
    replace(S2, nom="switch2-refus-titre", titre=SWITCH),
    replace(S2, nom="switch2-refus-emplacement", emplacement="neuve/x"),
    replace(S2, nom="switch2-refus-extension", rom="jeu.xci"),
    replace(
        S2,
        nom="switch2-refus-moteur-absent",
        preparer=lambda r: switch2(r, engine=str(r / "moteurs/absent")),
    ),
    replace(S2, nom="switch2-refus-refresh-0", preparer=lambda r: switch2(r, refresh_hz=0)),
    replace(S2, nom="switch2-refus-revision", preparer=lambda r: switch2(r, revision="")),
    replace(
        S2,
        nom="switch2-refus-profil-titre",
        preparer=lambda r: switch2(r, engines_by_title={SWITCH: {}}),
    ),
]

SCENARIOS_X360 = [
    replace(XB, nom="x360-captures"),
    replace(XB, nom="x360-sans-captures", preparer=lambda r: xbox360(r, captures_s=ABSENT)),
    replace(XB, nom="x360-majuscules", titre=SONIC.upper()),
    replace(
        XB, nom="x360-profil-existant", preparer=xbox360_profil_existant, emplacement="debloquee"
    ),
    replace(XB, nom="x360-joueur", emplacement="joueur-ami"),
    replace(
        XB,
        nom="x360-joueur-numerote",
        preparer=avec_le_n1(
            xbox360, SONIC, "xenia/content/E030000000000001/534507D6/00000001/SAVE"
        ),
        emplacement=JOUEUR_N2,
    ),
    # Le serve d'aujourd'hui (switch-room.py) sert aussi la Switch et la Switch 2:
    # ce scénario passe par lui, par le socle du canari et par le différentiel.
    replace(XB, nom="x360-ecran-d-hier", preparer=xbox360_ecran_d_hier, echec_moteur=True),
    *communs(XB),
    replace(XB, nom="x360-refus-titre", titre=SWITCH),
    replace(XB, nom="x360-refus-emplacement", emplacement="joueur-../x"),
    replace(XB, nom="x360-refus-extension", rom="default.xex"),
    replace(
        XB,
        nom="x360-refus-moteur-absent",
        preparer=lambda r: xbox360(r, engine=str(r / "moteurs/absent")),
    ),
    replace(XB, nom="x360-refus-refresh-0", preparer=lambda r: xbox360(r, refresh_hz=0)),
    replace(XB, nom="x360-refus-captures", preparer=lambda r: xbox360(r, captures_s=5)),
    replace(XB, nom="x360-refus-cle-ouverte", preparer=lambda r: xbox360(r, ouverte=True)),
]

P2 = Scenario("ps2", "NEL3AB_PS2_CONFIG", ps2, BUDOKAI, rom="jeu.iso")
P3 = Scenario("ps3", "NEL3AB_PS3_CONFIG", ps3, NARUTO, rom="jeu.iso")
P4 = Scenario("ps4", "NEL3AB_PS4_CONFIG", ps4, CUPHEAD, rom="CUSA20499")

SCENARIOS_PS2 = [
    replace(P2, nom="ps2-defaut"),
    replace(P2, nom="ps2-majuscules", titre=BUDOKAI.upper()),
    replace(P2, nom="ps2-joueur", emplacement="joueur-ami"),
    replace(
        P2,
        nom="ps2-joueur-numerote",
        preparer=avec_le_n1(ps2, BUDOKAI, "pcsx2/PCSX2/memcards/Mcd001.ps2"),
        emplacement=JOUEUR_N2,
    ),
    replace(P2, nom="ps2-jeu-du-bios", preparer=ps2_jeu_du_bios),
    *communs(P2),
    # Le titre d'un disque PS3, puis la forme de PCSX2: aucun n'est un titre PS2.
    replace(P2, nom="ps2-refus-titre", titre=NARUTO),
    replace(P2, nom="ps2-refus-titre-pcsx2", titre="sles-54945"),
    replace(P2, nom="ps2-refus-emplacement", emplacement="joueur-../x"),
    replace(P2, nom="ps2-refus-extension", rom="jeu.bin"),
    replace(
        P2,
        nom="ps2-refus-moteur-absent",
        preparer=lambda r: ps2(r, engine=str(r / "moteurs/absent")),
    ),
    replace(P2, nom="ps2-refus-refresh-0", preparer=lambda r: ps2(r, refresh_hz=0)),
    replace(P2, nom="ps2-refus-captures", preparer=lambda r: ps2(r, captures_s=5)),
    replace(
        P2,
        nom="ps2-refus-bios-absent",
        preparer=lambda r: ps2(r, bios=str(r / "bios/absent.bin")),
    ),
    replace(P2, nom="ps2-refus-bios-ouvert", preparer=lambda r: ps2(r, ouvert=True)),
    replace(P2, nom="ps2-refus-bios-relatif", preparer=ps2_bios_relatif),
    replace(P2, nom="ps2-refus-image-vide", preparer=lambda r: ps2(r, rom=b"")),
    replace(
        P2,
        nom="ps2-refus-disque-ps1",
        preparer=lambda r: ps2(r, rom=images.iso({"SYSTEM.CNF": b"BOOT = cdrom:\\X;1\r\n"})),
    ),
]

SCENARIOS_PS3 = [
    replace(P3, nom="ps3-defaut"),
    replace(P3, nom="ps3-majuscules", titre=NARUTO.upper()),
    replace(P3, nom="ps3-joueur", emplacement="joueur-ami"),
    replace(
        P3,
        nom="ps3-joueur-numerote",
        preparer=avec_le_n1(
            ps3,
            NARUTO,
            "home/.config/rpcs3/dev_hdd0/home/00000001/savedata/BLES01951-STORM3/DATA.BIN",
        ),
        emplacement=JOUEUR_N2,
    ),
    replace(P3, nom="ps3-mangohud", preparer=lambda r: ps3(r, mangohud=True)),
    replace(P3, nom="ps3-deja-joue", preparer=ps3_deja_joue),
    # Les réglages par jeu de RPCS3 (ADR D75): SSX a son entrée, Naruto n'en a pas
    # et perd ce qu'une partie d'avant a laissé, Black Ops II est exclu et perd le
    # fichier d'une partie du 4 décembre au matin.
    replace(
        P3,
        nom="ps3-reglages-du-jeu",
        titre=SSX,
        preparer=lambda r: ps3(r, rom=disque_ps3("BLES01437")),
    ),
    replace(P3, nom="ps3-reglages-perimes", preparer=ps3_reglages_perimes),
    replace(P3, nom="ps3-reglages-exclus", titre=BO2, preparer=ps3_reglages_exclus),
    # Le partage d'un titre: la deuxième personne après la partie de la première
    # écrit le partage à son tour; pendant, elle lit l'installation achevée, ou
    # joue en privé si elle ne l'est pas.
    replace(P3, nom="ps3-second-apres", emplacement="joueur-ami", preparer=ps3_partage),
    replace(
        P3,
        nom="ps3-second-pendant",
        emplacement="joueur-ami",
        preparer=ps3_partage,
        tenus=(VERROU_NARUTO,),
    ),
    replace(
        P3,
        nom="ps3-second-inacheve",
        emplacement="joueur-ami",
        preparer=lambda r: ps3_partage(r, achevee=False),
        tenus=(VERROU_NARUTO,),
    ),
    # Les contenus d'un titre (ADR D76): l'écrivain de Black Ops II voit le partage
    # et reçoit la licence de son contenu; la salle qui lit Naruto relie aussi le
    # dossier que le reçu nomme, et lui seul.
    replace(P3, nom="ps3-contenus", titre=BO2, preparer=ps3_contenus),
    replace(
        P3,
        nom="ps3-contenus-lecture",
        emplacement="joueur-ami",
        preparer=ps3_contenus_lecture,
        tenus=(VERROU_NARUTO,),
    ),
    # La deuxième salle d'un titre qui n'écrit rien lit le dossier que le reçu nomme
    # (Black Ops II); celle d'un titre sans marque joue en privé et relie les dossiers
    # du reçu hors de celui du titre (LittleBigPlanet 2). ADR D73 et D76 amendés.
    replace(
        P3,
        nom="ps3-contenus-bo2-lecture",
        titre=BO2,
        emplacement="joueur-ami",
        preparer=ps3_contenus_bo2_lecture,
        tenus=(VERROU_BO2,),
    ),
    replace(
        P3,
        nom="ps3-contenus-prive",
        titre=LBP2,
        emplacement="joueur-ami",
        preparer=ps3_contenus_prive,
        tenus=(VERROU_LBP2,),
    ),
    # Les dossiers qu'un jeu écrit pour une personne vivent dans son emplacement: la
    # salle qui écrit le partage monte le sien, et sort du partage celui d'un autre.
    replace(
        P3, nom="ps3-personnels", titre=LBP2, emplacement="joueur-ami", preparer=ps3_personnels
    ),
    # Le dossier prêté au partage par une salle tuée retourne à l'emplacement que son
    # registre nomme; la deuxième salle de LittleBigPlanet 2 a sa propre copie à jour
    # (ADR D73 troisième amendement, D76 amendé, 5 décembre 2026 au soir).
    replace(
        P3,
        nom="ps3-prets-d-une-salle-tuee",
        titre=LBP2,
        emplacement="joueur-ami",
        preparer=ps3_prets_d_une_salle_tuee,
        ecrivains=(
            (
                "nel3ab-switch-room-switch-tuee",
                "salles/2",
                f"state/{LBP2}/partage-rpcs3/game",
            ),
        ),
    ),
    replace(
        P3,
        nom="ps3-copie-privee",
        titre=LBP2,
        emplacement="joueur-ami",
        preparer=ps3_copie_privee,
        tenus=(VERROU_LBP2,),
    ),
    # La deuxième salle de LittleBigPlanet 2 lit le partage marqué dans la disposition C;
    # sans la marque, elle défait celle d'hier et installe sa copie privée (ADR D77).
    replace(
        P3,
        nom="ps3-lecture-c",
        titre=LBP2,
        emplacement="joueur-ami",
        preparer=ps3_lecture_c,
        tenus=(VERROU_LBP2,),
    ),
    replace(
        P3,
        nom="ps3-c-vers-prive",
        titre=LBP2,
        emplacement="joueur-ami",
        preparer=ps3_c_vers_prive,
        tenus=(VERROU_LBP2,),
    ),
    # L'outil des contenus installe dans le partage marqué de LittleBigPlanet 2: il tient le
    # verrou de l'écrivain et, seul, celui des lecteurs. La deuxième salle refuse avant de
    # rien relier ni copier (revue du 5 décembre 2026, la nuit).
    replace(
        P3,
        nom="ps3-pendant-l-outil",
        titre=LBP2,
        emplacement="joueur-ami",
        preparer=ps3_lecture_c,
        tenus=(VERROU_LBP2, LECTEURS_LBP2),
    ),
    # L'atelier LittleBigPlanet (ADR D81): en ligne, la personne reçoit le profil modèle,
    # le porteur part juste avant le moteur et part après lui. Hors ligne: sans compte,
    # partie sans personne (même un fichier de compte « neuve »), réseau ouvert (ce qu'un
    # départ d'hier a laissé est retiré, le profil de la personne reste).
    replace(
        P3,
        nom="ps3-lbp-en-ligne",
        titre=LBP3,
        emplacement="joueur-ami",
        preparer=ps3_lbp,
        reseaux={RESEAU_LBP: (True, "isolated")},
    ),
    # La sauvegarde n°2 d'une personne joue sous son compte et reçoit le modèle
    # (contrats.md §6.2): le compte se lit par `emplacement.personne`.
    replace(
        P3,
        nom="ps3-lbp-en-ligne-numerote",
        titre=LBP3,
        emplacement=JOUEUR_N2,
        preparer=ps3_lbp_numerote,
        reseaux={RESEAU_LBP: (True, "isolated")},
    ),
    replace(
        P3,
        nom="ps3-lbp-sans-compte",
        titre=LBP3,
        emplacement="joueur-ami",
        preparer=lambda r: ps3_lbp(r, compte=False),
        reseaux={RESEAU_LBP: (True, "isolated")},
    ),
    replace(
        P3,
        nom="ps3-lbp-neuve",
        titre=LBP3,
        preparer=lambda r: ps3_lbp(r, emplacement="neuve"),
        reseaux={RESEAU_LBP: (True, "isolated")},
    ),
    replace(
        P3,
        nom="ps3-lbp-reseau-ouvert",
        titre=LBP3,
        emplacement="joueur-ami",
        preparer=ps3_lbp_d_hier_en_ligne,
        reseaux={RESEAU_LBP: (False, "isolated")},
    ),
    # Une autre salle de la même personne tient son compte (condition 5, labo final du
    # 7 décembre 2026): la salle part hors ligne, sans porteur, et le rpcn.yml d'hier part.
    replace(
        P3,
        nom="ps3-lbp-compte-en-partie",
        titre=LBP3,
        emplacement="joueur-ami",
        preparer=ps3_lbp_d_hier_en_ligne,
        reseaux={RESEAU_LBP: (True, "isolated")},
        tenus=("lbp/comptes/joueur-ami.json",),
    ),
    # Le script d'une autre salle de la même personne, tué par SIGKILL, a rendu le verrou du
    # compte et laissé son porteur en marche, son moteur connecté à RPCN (B4, labo final
    # bis du 7 décembre 2026): hors ligne, sans porteur, le rpcn.yml d'hier part. Le jumeau:
    # le porteur laissé est celui de CETTE salle, qui part en ligne après l'avoir arrêté
    # (`stop_orphans`, sous `room_held`).
    replace(
        P3,
        nom="ps3-lbp-compte-orphelin",
        titre=LBP3,
        emplacement="joueur-ami",
        preparer=ps3_lbp_d_hier_en_ligne,
        reseaux={RESEAU_LBP: (True, "isolated")},
        porteurs=(("nel3ab-switch-room-switch-voisin-porteur", "salles/2", ETIQUETTE_LBP),),
    ),
    replace(
        P3,
        nom="ps3-lbp-orphelin-de-la-salle",
        titre=LBP3,
        emplacement="joueur-ami",
        preparer=ps3_lbp_d_hier_en_ligne,
        reseaux={RESEAU_LBP: (True, "isolated")},
        porteurs=(("nel3ab-switch-room-switch-ancien-porteur", "salles/1", ETIQUETTE_LBP),),
    ),
    replace(
        P3,
        nom="ps3-lbp-refus-correctif",
        titre=LBP3,
        emplacement="joueur-ami",
        preparer=lambda r: ps3_lbp(
            r, correctif={**CORRECTIF_LBP, "imported_patch.yml": b"0x00d8429c 0x00d842ec\n"}
        ),
        reseaux={RESEAU_LBP: (True, "isolated")},
    ),
    *communs(P3),
    replace(P3, nom="ps3-refus-titre", titre=SWITCH),
    replace(P3, nom="ps3-refus-titre-ps2", titre=BUDOKAI),
    replace(P3, nom="ps3-refus-emplacement", emplacement="joueur-../x"),
    replace(P3, nom="ps3-refus-extension", rom="jeu.pkg"),
    replace(
        P3,
        nom="ps3-refus-moteur-absent",
        preparer=lambda r: ps3(r, engine=str(r / "moteurs/absent")),
    ),
    replace(P3, nom="ps3-refus-refresh-0", preparer=lambda r: ps3(r, refresh_hz=0)),
    replace(P3, nom="ps3-refus-captures", preparer=lambda r: ps3(r, captures_s=5)),
    replace(
        P3,
        nom="ps3-refus-firmware-absent",
        preparer=lambda r: ps3(r, firmware=str(r / "firmware/absent")),
    ),
    replace(
        P3,
        nom="ps3-refus-disque-chiffre",
        preparer=lambda r: ps3(r, rom=disque_ps3(eboot=b"\x8e\x11\x02\xf0")),
    ),
    replace(
        P3, nom="ps3-refus-autre-disque", preparer=lambda r: ps3(r, rom=disque_ps3("BLUS30001"))
    ),
]

SCENARIOS_PS4 = [
    replace(P4, nom="ps4-defaut"),
    replace(P4, nom="ps4-majuscules", titre=CUPHEAD.upper()),
    replace(P4, nom="ps4-joueur", emplacement="joueur-ami"),
    replace(
        P4,
        nom="ps4-joueur-numerote",
        preparer=avec_le_n1(
            ps4, CUPHEAD, "xdg/shadPS4/home/1000/savedata/CUSA20499/SAVEDATA00/data.bin"
        ),
        emplacement=JOUEUR_N2,
    ),
    replace(P4, nom="ps4-mise-a-jour", preparer=ps4_mise_a_jour),
    replace(P4, nom="ps4-contenu", preparer=ps4_contenu),
    replace(P4, nom="ps4-dossier-pointe", preparer=ps4_dossier_pointe, rom="Cuphead.v1.04"),
    replace(P4, nom="ps4-patch-voisin", preparer=ps4_patch_voisin),
    *communs(P4),
    replace(P4, nom="ps4-refus-titre", titre=SWITCH),
    replace(P4, nom="ps4-refus-titre-ps2", titre=BUDOKAI),
    replace(P4, nom="ps4-refus-emplacement", emplacement="joueur-../x"),
    replace(P4, nom="ps4-refus-fichier", preparer=ps4_fichier),
    replace(P4, nom="ps4-refus-sans-eboot", preparer=ps4_sans_eboot),
    replace(P4, nom="ps4-refus-mise-a-jour-seule", preparer=ps4_mise_a_jour_seule),
    # Une couche que shadPS4 pose sur un jeu, même avec un param.sfo de jeu.
    replace(
        P4,
        nom="ps4-refus-couche",
        preparer=lambda r: ps4(r, nom="CUSA20499-mods"),
        rom="CUSA20499-mods",
    ),
    replace(
        P4,
        nom="ps4-refus-moteur-absent",
        preparer=lambda r: ps4(r, engine=str(r / "moteurs/absent")),
    ),
    replace(P4, nom="ps4-refus-refresh-0", preparer=lambda r: ps4(r, refresh_hz=0)),
    replace(P4, nom="ps4-refus-captures", preparer=lambda r: ps4(r, captures_s=5)),
    replace(
        P4,
        nom="ps4-refus-contenu-absent",
        preparer=lambda r: ps4(r, addcont=str(r / "absent")),
    ),
]

#: Chaque scénario, et les scripts qui doivent tous rendre son doré.
SCRIPTS: dict[str, tuple[str, ...]] = {
    **{s.nom: ("docker/switch-room.py",) for s in SCENARIOS_SWITCH},
    SONDE.nom: ("spikes/switch-room/latence/adaptateur-sonde.py",),
    **{s.nom: ("docker/switch2-room.py",) for s in SCENARIOS_SWITCH2},
    # Le canari doit rendre exactement le doré de l'ancien script.
    **{s.nom: ("docker/xbox360-room.py", "docker/xbox360-room-socle.py") for s in SCENARIOS_X360},
    **{s.nom: ("docker/ps2-room.py",) for s in SCENARIOS_PS2},
    **{s.nom: ("docker/ps3-room.py",) for s in SCENARIOS_PS3},
    **{s.nom: ("docker/ps4-room.py",) for s in SCENARIOS_PS4},
}

TOUS = {
    s.nom: s
    for s in [
        *SCENARIOS_SWITCH,
        SONDE,
        *SCENARIOS_SWITCH2,
        *SCENARIOS_X360,
        *SCENARIOS_PS2,
        *SCENARIOS_PS3,
        *SCENARIOS_PS4,
    ]
}
