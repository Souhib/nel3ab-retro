#!/usr/bin/env python3
"""Installe la racine extraite d'un moteur, vérifiée contre le paquet de sa fiche.

    python3 moteurs/installer.py <moteur> <racine extraite> <destination> [--archive F]

Pour le propriétaire, à la main: aucune salle ne le lance, et aucun essai ne
l'exécute contre ~/.local/share/nel3ab. Exemple, depuis le labo du 2 décembre
2026:

    paquet=~/nel3ab-labo/playstation/paquets/rpcs3
    python3 moteurs/installer.py rpcs3 "$paquet/root" \\
        ~/.local/share/nel3ab/rpcs3-0.0.44-20683 \\
        --archive "$paquet/rpcs3-v0.0.44-20683-26c0f450_linux64.AppImage"

Puis `engine` dans ~/.config/nel3ab/ps3.json nomme la destination.

Ce qu'il vérifie, avant d'écrire quoi que ce soit:

- la fiche `moteurs/<moteur>/moteur.json` épingle un paquet (PCSX2, RPCS3 et
  shadPS4 en ont un; Xenia, Ryubing et Eden s'installent autrement);
- l'archive, si elle est donnée, a l'empreinte `archive_sha256` (celle que
  l'éditeur publie);
- l'exécutable de la racine a l'empreinte `executable_sha256`. C'est ce qui
  relie la racine à l'archive: l'extraction elle-même (unsquashfs, décrite dans
  la provenance du labo) n'est pas refaite ici;
- aucun lien de la racine ne sort d'elle: un lien absolu ou en `..` ferait lire
  au moteur un fichier de l'hôte;
- la destination n'existe pas: une installation n'en écrase jamais une autre.

La copie se fait sous `<destination>.partiel`, puis prend sa place d'un coup;
l'exécutable copié est vérifié une seconde fois. PROVENANCE.json, à la racine
installée, dit d'où elle vient. Le lanceur de la salle (spikes/playstation/
recu.py) le recopie dans le reçu de chaque départ.

Codes de sortie: 0 installé, 10 refusé (le message dit pourquoi). python3 sort
sur 1 d'une exception imprévue: 10 ne le recouvre pas.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

if __name__ == "__main__":
    # Lancé comme script: le dépôt est le parent de ce dossier.
    sys.path.append(str(Path(__file__).resolve().parents[1]))

from moteurs.socle import fiche

#: Le reçu d'installation, à la racine installée.
PROVENANCE = "PROVENANCE.json"
#: Le code d'un refus, distinct du 1 d'une exception imprévue de python3.
REFUS = 10
MOTEURS = Path(__file__).resolve().parent


class InstallationRefuseeError(RuntimeError):
    """L'installation ne se fait pas; rien n'a été écrit à la destination."""


def empreinte(chemin: Path) -> str:
    somme = hashlib.sha256()
    with chemin.open("rb") as fichier:
        while bloc := fichier.read(1 << 20):
            somme.update(bloc)
    return somme.hexdigest()


def liens_sortants(source: Path) -> list[str]:
    """Chaque lien de la racine qui viserait un chemin hors d'elle."""
    racine = source.resolve()
    trouves = []
    for dossier, sous, fichiers in os.walk(source):
        for nom in [*sous, *fichiers]:
            chemin = Path(dossier) / nom
            if not chemin.is_symlink():
                continue
            cible = os.readlink(chemin)
            if os.path.isabs(cible) or not (chemin.parent / cible).resolve().is_relative_to(racine):
                trouves.append(f"{chemin.relative_to(source)} -> {cible}")
    return trouves


def installer(
    lue: fiche.Fiche, source: Path, destination: Path, archive: Path | None = None
) -> dict:
    """Copie `source` à `destination` si chaque empreinte est celle de la fiche."""
    if lue.paquet is None:
        raise InstallationRefuseeError(
            f"aucun paquet épinglé dans moteurs/{lue.name}/moteur.json: choisir la version d'abord"
        )
    paquet = lue.paquet
    if destination.exists() or destination.is_symlink():
        raise InstallationRefuseeError(
            f"{destination} existe déjà: une installation n'en écrase aucune"
        )
    if archive is not None:
        lue_archive = empreinte(archive)
        if lue_archive != paquet["archive_sha256"]:
            attendue = paquet["archive_sha256"]
            raise InstallationRefuseeError(
                f"{archive}: archive_sha256 {lue_archive}, la fiche épingle {attendue}"
            )
    executable = source / lue.executable
    if not executable.is_file() or executable.is_symlink():
        raise InstallationRefuseeError(f"{executable}: l'exécutable de la fiche est absent")
    lu = empreinte(executable)
    if lu != paquet["executable_sha256"]:
        raise InstallationRefuseeError(
            f"{executable}: executable_sha256 {lu}, la fiche épingle {paquet['executable_sha256']}"
        )
    sortants = liens_sortants(source)
    if sortants:
        raise InstallationRefuseeError(f"des liens sortent de la racine: {sortants}")
    partiel = destination.with_name(destination.name + ".partiel")
    if partiel.is_symlink():
        partiel.unlink()
    elif partiel.exists():
        shutil.rmtree(partiel)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, partiel, symlinks=True)
    copie = empreinte(partiel / lue.executable)
    if copie != paquet["executable_sha256"]:
        shutil.rmtree(partiel)
        raise InstallationRefuseeError(f"la copie de l'exécutable a l'empreinte {copie}")
    fichiers = liens = octets = 0
    for dossier, _sous, noms in os.walk(partiel):
        for nom in noms:
            chemin = Path(dossier) / nom
            if chemin.is_symlink():
                liens += 1
            else:
                fichiers += 1
                octets += chemin.stat().st_size
    provenance = {
        "moteur": lue.name,
        "version": paquet["version"],
        "source": paquet["source"],
        "archive_sha256": paquet["archive_sha256"],
        "archive_verifiee": archive is not None,
        "executable": str(lue.executable),
        "executable_sha256": copie,
        "fichiers": fichiers,
        "liens": liens,
        "octets": octets,
        "installe_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "outil": "moteurs/installer.py",
    }
    (partiel / PROVENANCE).write_text(json.dumps(provenance, indent=1, ensure_ascii=False) + "\n")
    partiel.rename(destination)
    return provenance


def principal(arguments: list[str]) -> int:
    analyse = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    analyse.add_argument("moteur")
    analyse.add_argument("source", type=Path)
    analyse.add_argument("destination", type=Path)
    analyse.add_argument("--archive", type=Path)
    options = analyse.parse_args(arguments)
    try:
        if not (MOTEURS / options.moteur / "moteur.json").is_file():
            raise InstallationRefuseeError(f"aucune fiche moteurs/{options.moteur}/moteur.json")
        lue = fiche.lire(MOTEURS / options.moteur / "moteur.json")
        provenance = installer(lue, options.source, options.destination, options.archive)
    except (InstallationRefuseeError, fiche.FicheInvalideError, OSError) as refus:
        sys.stderr.write(f"installation refusée: {refus}\n")
        return REFUS
    sys.stdout.write(json.dumps(provenance, indent=1, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(principal(sys.argv[1:]))
