"""Des images de disque et des fichiers PARAM.SFO factices, pour le banc et les essais.

Le banc doré écrit sinon `b"image du jeu"` à la place de la ROM (`banc.lancer`).
Les adaptateurs PlayStation lisent le disque avant tout conteneur
(`moteurs/socle/disque.py`): un SYSTEM.CNF pour la PS2, un PS3_GAME/PARAM.SFO pour
la PS3, un sce_sys/param.sfo dans le dossier d'un jeu PS4. Ces images en portent
juste assez, au format réel: ISO 9660 (ECMA-119), secteurs de 2 048 octets, un
dossier par niveau de chemin, et le format PSF de Sony.

Aucune salle ne charge ce module: il sert aux scénarios et aux essais.
"""

from __future__ import annotations

import struct

SECTEUR = 2048


def _enregistrement(nom: bytes, secteur: int, taille: int, dossier: bool) -> bytes:
    """Un enregistrement de répertoire ISO 9660 (ECMA-119, 9.1), longueur paire."""
    longueur = 33 + len(nom) + (len(nom) + 1) % 2
    corps = bytearray(longueur)
    corps[0] = longueur
    corps[2:10] = struct.pack("<I", secteur) + struct.pack(">I", secteur)
    corps[10:18] = struct.pack("<I", taille) + struct.pack(">I", taille)
    corps[25] = 0x02 if dossier else 0x00
    corps[28:32] = struct.pack("<H", 1) + struct.pack(">H", 1)
    corps[32] = len(nom)
    corps[33 : 33 + len(nom)] = nom
    return bytes(corps)


def iso(fichiers: dict[str, bytes]) -> bytes:
    """Une image ISO 9660 qui contient ces fichiers (« SYSTEM.CNF », « PS3_GAME/PARAM.SFO »).

    Les 16 premiers secteurs restent vides (zone système), le descripteur primaire
    est au secteur 16, le terminateur au 17, puis les répertoires et les fichiers.
    """
    dossiers: dict[str, dict[str, bytes]] = {"": {}}
    for chemin, contenu in fichiers.items():
        parent, _, nom = chemin.rpartition("/")
        dossiers.setdefault(parent, {})[nom] = contenu
        # Chaque dossier ancêtre, inscrit dans le sien: PS3_GAME/USRDIR/EBOOT.BIN.
        while parent:
            grand, _, dernier = parent.rpartition("/")
            dossiers.setdefault(grand, {}).setdefault(dernier, b"")
            parent = grand
    secteur = 18
    places: dict[str, int] = {}
    for nom in dossiers:
        places[nom] = secteur
        secteur += 1
    contenus: dict[str, int] = {}
    for chemin, contenu in fichiers.items():
        contenus[chemin] = secteur
        secteur += max(1, -(-len(contenu) // SECTEUR))
    image = bytearray(secteur * SECTEUR)
    for parent, entrees in dossiers.items():
        bloc = bytearray()
        bloc += _enregistrement(b"\x00", places[parent], SECTEUR, True)
        bloc += _enregistrement(b"\x01", places[parent.rpartition("/")[0]], SECTEUR, True)
        for nom in sorted(entrees):
            chemin = f"{parent}/{nom}" if parent else nom
            if chemin in dossiers and chemin not in fichiers:
                bloc += _enregistrement(nom.encode(), places[chemin], SECTEUR, True)
            else:
                taille = len(fichiers[chemin])
                bloc += _enregistrement(f"{nom};1".encode(), contenus[chemin], taille, False)
        debut = places[parent] * SECTEUR
        image[debut : debut + len(bloc)] = bloc
    for chemin, contenu in fichiers.items():
        debut = contenus[chemin] * SECTEUR
        image[debut : debut + len(contenu)] = contenu
    primaire = bytearray(SECTEUR)
    primaire[0:7] = b"\x01CD001\x01"
    primaire[156:190] = _enregistrement(b"\x00", places[""], SECTEUR, True)
    image[16 * SECTEUR : 17 * SECTEUR] = primaire
    image[17 * SECTEUR : 17 * SECTEUR + 7] = b"\xffCD001\x01"
    return bytes(image)


def psf(valeurs: dict[str, str | int]) -> bytes:
    """Un PARAM.SFO: en-tête `\\0PSF`, table d'index, table des clés, table des données."""
    cles = sorted(valeurs)
    table_cles = bytearray()
    donnees = bytearray()
    index = bytearray()
    for cle in cles:
        valeur = valeurs[cle]
        if isinstance(valeur, int):
            brut, forme = struct.pack("<I", valeur), 0x0404
        else:
            brut, forme = valeur.encode() + b"\x00", 0x0204
        place = (len(brut) + 3) // 4 * 4
        index += struct.pack("<HHIII", len(table_cles), forme, len(brut), place, len(donnees))
        table_cles += cle.encode() + b"\x00"
        donnees += brut + bytes(place - len(brut))
    while len(table_cles) % 4:
        table_cles += b"\x00"
    debut_cles = 20 + len(index)
    debut_donnees = debut_cles + len(table_cles)
    entete = b"\x00PSF" + struct.pack("<IIII", 0x0101, debut_cles, debut_donnees, len(cles))
    return entete + bytes(index) + bytes(table_cles) + bytes(donnees)


def system_cnf(boot2: str) -> bytes:
    """Le SYSTEM.CNF d'un disque PS2, tel que le BIOS le lit."""
    return f"BOOT2 = cdrom0:\\{boot2};1\r\nVER = 1.00\r\nVMODE = PAL\r\n".encode()
