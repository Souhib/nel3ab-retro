"""Ce qu'un adaptateur PlayStation lit d'un disque ou d'un dossier de jeu, avant tout conteneur.

POURQUOI lire le jeu avant le moteur. Aucun des trois moteurs ne refuse
proprement un mauvais jeu dans une salle sans écran ni souris (labo du
2 décembre 2026): PCSX2 ouvre une boîte modale qu'il ne ferme jamais, RPCS3 une
fenêtre « Fatal Error » d'un autre processus qui ne se termine pas, et shadPS4
s'arrête sur une assertion. La salle reste alors figée ou finit sans dire
pourquoi. Le contrôle se fait donc ici, et lève `ValueError` avant la première
commande Docker, comme les autres refus du socle.

Trois lectures, chacune bornée:

- `fichier_iso` et `entete_iso`: un fichier, ou son seul début, d'une image
  ISO 9660 (ECMA-119), par le descripteur
  primaire du secteur 16. Les disques PS2 (DVD) et PS3 (Blu-ray) portent ce
  système de fichiers à côté de leur UDF; c'est par lui que RPCS3 a lu le disque
  de Naruto (« Loading ISO », labo du 2 décembre 2026). Ni Joliet ni Rock Ridge:
  les noms de ces disques sont en majuscules 8.3 ou courts.
- `psf`: le format PARAM.SFO de Sony (`\\0PSF`), qui donne le TITLE_ID d'un
  disque PS3 et d'un dossier PS4.
- `boot2`: le programme qu'un disque PS2 nomme dans SYSTEM.CNF. Un disque PS1
  écrit `BOOT` sans le 2: PCSX2 le lancerait autrement, et la salle PS2 le refuse.

Le jeu vient de `~/roms`, que le propriétaire remplit et qu'aucun conteneur
n'écrit: il est lu par des chemins ordinaires, en lecture seule.
"""

from __future__ import annotations

import re
import struct
from pathlib import Path

#: La taille d'un secteur logique ISO 9660 sur CD, DVD et Blu-ray.
SECTEUR = 2048
#: Le descripteur primaire est au secteur 16, après la zone système (ECMA-119, 6.2).
DESCRIPTEUR = 16
#: Un répertoire de disque PS2 ou PS3 tient en quelques secteurs. Au-delà de cette
#: borne, l'image est abîmée ou n'est pas un disque de console: on refuse plutôt
#: que de lire des mégaoctets avant la partie.
REPERTOIRE_MAX = 1 << 20
#: Un PARAM.SFO ou un SYSTEM.CNF fait moins d'un kilo-octet sur les disques lus au
#: labo; 64 Kio est la borne de `fiche.TAILLE_MAX`.
FICHIER_MAX = 1 << 16
#: `BOOT2 = cdrom0:\\SLES_549.45;1`, espaces et casse libres, le nom sans son `;1`.
BOOT2 = re.compile(rb"^\s*BOOT2\s*=\s*cdrom0:\\+([^;\r\n]+)", re.IGNORECASE | re.MULTILINE)


class DisqueInvalideError(ValueError):
    """L'image ou le fichier ne se lit pas comme un disque ou un PARAM.SFO."""


def _lire(fichier, debut: int, taille: int) -> bytes:
    fichier.seek(debut)
    donnees = fichier.read(taille)
    if len(donnees) != taille:
        raise DisqueInvalideError(f"image coupée: {taille} octets attendus à {debut}")
    return donnees


def _entrees(fichier, secteur: int, taille: int) -> list[tuple[str, int, int, bool]]:
    """Les entrées d'un répertoire: (nom sans « ;1 », secteur, taille, dossier)."""
    if taille > REPERTOIRE_MAX:
        raise DisqueInvalideError(f"répertoire de {taille} octets, plus de {REPERTOIRE_MAX}")
    bloc = _lire(fichier, secteur * SECTEUR, taille)
    entrees = []
    position = 0
    while position < len(bloc):
        longueur = bloc[position]
        if longueur == 0:
            # Un enregistrement ne franchit jamais un secteur: le reste est vide.
            position = (position // SECTEUR + 1) * SECTEUR
            continue
        if longueur < 34 or position + longueur > len(bloc):
            raise DisqueInvalideError(f"enregistrement de répertoire mal formé à {position}")
        enregistrement = bloc[position : position + longueur]
        nom_longueur = enregistrement[32]
        if 33 + nom_longueur > longueur:
            raise DisqueInvalideError(f"nom de répertoire hors de son enregistrement à {position}")
        brut = enregistrement[33 : 33 + nom_longueur]
        if brut not in (b"\x00", b"\x01"):
            nom = brut.decode("ascii", "replace").split(";")[0].upper()
            debut = struct.unpack_from("<I", enregistrement, 2)[0]
            longueur_donnees = struct.unpack_from("<I", enregistrement, 10)[0]
            entrees.append((nom, debut, longueur_donnees, bool(enregistrement[25] & 0x02)))
        position += longueur
    return entrees


def _trouver(fichier, nom_image: str, chemin: str) -> tuple[int, int] | None:
    """Le secteur et la taille du fichier `chemin` dans l'image, None s'il n'y est pas."""
    primaire = _lire(fichier, DESCRIPTEUR * SECTEUR, SECTEUR)
    if primaire[0:6] != b"\x01CD001":
        raise DisqueInvalideError(f"{nom_image}: aucun descripteur primaire ISO 9660")
    racine = primaire[156:190]
    secteur = struct.unpack_from("<I", racine, 2)[0]
    taille = struct.unpack_from("<I", racine, 10)[0]
    *dossiers, nom = chemin.upper().strip("/").split("/")
    for dossier in dossiers:
        trouve = [e for e in _entrees(fichier, secteur, taille) if e[0] == dossier and e[3]]
        if not trouve:
            return None
        _nom, secteur, taille, _dossier = trouve[0]
    trouve = [e for e in _entrees(fichier, secteur, taille) if e[0] == nom and not e[3]]
    return None if not trouve else (trouve[0][1], trouve[0][2])


def fichier_iso(image: Path, chemin: str, taille_max: int = FICHIER_MAX) -> bytes | None:
    """Le contenu de `chemin` (« PS3_GAME/PARAM.SFO ») dans l'image, None s'il n'y est pas.

    Refuse (`DisqueInvalideError`) une image sans descripteur primaire ISO 9660,
    coupée, ou dont le fichier dépasse `taille_max`.
    """
    with image.open("rb") as fichier:
        place = _trouver(fichier, image.name, chemin)
        if place is None:
            return None
        secteur, taille = place
        if taille > taille_max:
            raise DisqueInvalideError(f"{chemin}: {taille} octets, plus de {taille_max}")
        return _lire(fichier, secteur * SECTEUR, taille)


def entete_iso(image: Path, chemin: str, octets: int) -> bytes | None:
    """Les `octets` premiers octets de `chemin` dans l'image (moins si le fichier est plus
    court), None s'il n'y est pas. Pour un gros fichier dont seul l'en-tête compte."""
    with image.open("rb") as fichier:
        place = _trouver(fichier, image.name, chemin)
        if place is None:
            return None
        secteur, taille = place
        return _lire(fichier, secteur * SECTEUR, min(octets, taille, FICHIER_MAX))


def psf(donnees: bytes) -> dict[str, str | int]:
    """Les valeurs d'un PARAM.SFO: textes UTF-8 (formats 0x0004 et 0x0204), entiers (0x0404)."""
    if len(donnees) < 20 or donnees[0:4] != b"\x00PSF":
        raise DisqueInvalideError("pas un PARAM.SFO (signature \\0PSF absente)")
    _version, debut_cles, debut_donnees, nombre = struct.unpack_from("<IIII", donnees, 4)
    if 20 + 16 * nombre > len(donnees) or not debut_cles <= debut_donnees <= len(donnees):
        raise DisqueInvalideError("PARAM.SFO coupé ou tables hors du fichier")
    valeurs: dict[str, str | int] = {}
    for rang in range(nombre):
        place_cle, forme, longueur, _maximum, place = struct.unpack_from(
            "<HHIII", donnees, 20 + 16 * rang
        )
        cle_debut = debut_cles + place_cle
        cle_fin = donnees.find(b"\x00", cle_debut, debut_donnees)
        valeur_debut = debut_donnees + place
        if cle_fin < 0 or valeur_debut + longueur > len(donnees):
            raise DisqueInvalideError(f"PARAM.SFO: entrée {rang} hors du fichier")
        cle = donnees[cle_debut:cle_fin].decode("ascii", "replace")
        brut = donnees[valeur_debut : valeur_debut + longueur]
        if forme == 0x0404 and longueur == 4:
            valeurs[cle] = struct.unpack("<I", brut)[0]
        elif forme in (0x0004, 0x0204):
            valeurs[cle] = brut.split(b"\x00")[0].decode("utf-8", "replace")
    return valeurs


def boot2(system_cnf: bytes) -> str | None:
    """Le programme `BOOT2` d'un SYSTEM.CNF de PS2 (« SLES_549.45 »), None s'il n'y en a pas."""
    trouve = BOOT2.search(system_cnf)
    return None if trouve is None else trouve.group(1).decode("ascii", "replace").strip()
