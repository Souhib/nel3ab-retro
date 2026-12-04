"""Inscrire un jeu PS4 extrait: écrire sa fiche à côté de son dossier.

Un jeu PS4 est un DOSSIER extrait, nommé par son titre (`CUSA20499`), que la
salle lance tel quel (D7 de l'intégration PlayStation, 2 décembre 2026). La
page de dépôt ne peut pas le recevoir: une archive de plus de 64 fichiers est
refusée entière (`archives.ENTREES_MAX`), et le jeu de Cuphead en a 543. Le
propriétaire pose donc le dossier dans le dossier `ps4` des jeux, puis lance:

    uv run python -m nel3ab_control.imports.inscrire ~/roms/ps4/CUSA20499

La commande lit `sce_sys/param.sfo` (TITLE_ID, TITLE, CATEGORY) et écrit la
fiche `<dossier>.nel3ab.json` que le worker lit, au nom du TITLE sans marque ni
région comme un disque PS3 (`titre_affiche`), avec `sce_sys/icon0.png` pour
image (`<dossier>.nel3ab.png`). Elle ne lance rien, ne copie rien et ne
remplace rien.

# Ce qu'elle refuse

- un dossier hors du dossier d'une console dont les jeux sont des dossiers:
  le worker ne le listerait pas;
- un lien, à la place du dossier ou n'importe où dedans: la salle monte le
  dossier tel quel, et un lien y mènerait ailleurs;
- une couche que shadPS4 pose sur un jeu, un dossier dont le nom finit par
  `-UPDATE`, `-patch` ou `-mods` (casse ASCII ignorée, comme le worker), même
  si son param.sfo dit gd: le worker ne la listerait jamais;
- une mise à jour (catégorie gp) ou un contenu additionnel (catégorie ac):
  shadPS4 trouve la mise à jour lui-même à côté du jeu, et ni l'une ni l'autre
  n'est un jeu;
- un TITLE_ID qui n'a pas la forme d'un titre PS4, et un dossier sans
  `eboot.bin`;
- un titre déjà inscrit pour la PS4, dans la bibliothèque ou au catalogue des
  salles: shadPS4 range les parties par titre, deux dossiers du même jeu
  partageraient la progression de chacun.

# Ce qu'elle dit en plus

La mise à jour posée à côté du jeu sous `<dossier>-UPDATE`, avec sa version. Un
voisin `<dossier>-patch` sans `-UPDATE`: shadPS4 le prendrait seul, mais la
salle ne monte que `-UPDATE` (D8). La commande dit alors le nom à lui donner.

Le salon qui tourne n'a rien à relire: le worker lit la fiche à sa prochaine
ouverture de salle ou au prochain changement de jeu.
"""

from __future__ import annotations

import os
import stat
import sys
from dataclasses import dataclass
from pathlib import Path

from nel3ab_control import catalogue
from nel3ab_control import consoles as manifeste
from nel3ab_control.consoles import titre_valide
from nel3ab_control.imports.destinations import dossiers
from nel3ab_control.imports.identifier import ICONE_MAX, SFO_MAX, param_sfo
from nel3ab_control.imports.rangement import (
    Bibliotheque,
    Refus,
    fiche_inscrite,
    inscrire_dossier,
    titre_affiche,
)
from nel3ab_control.imports.traitement import VISIBLE, Regles

#: Le plus d'entrées qu'un dossier de jeu peut faire parcourir à la recherche
#: d'un lien. Le jeu de Cuphead en compte 543 (2 décembre 2026): cent mille
#: laissent la place à un jeu bien plus gros et bornent une commande égarée sur
#: un dossier qui n'est pas un jeu.
ENTREES_MAX = 100_000

#: Les suffixes des dossiers que shadPS4 v.0.21.0 pose sur un jeu (fs.cpp:
#: `-mods`, puis `-UPDATE` ou à défaut `-patch`). La même règle que le worker
#: (core/crates/emulator/src/switch.rs, `overlay`) et que la salle
#: (moteurs/shadps4/adaptateur.py): la fin du nom, casse ASCII ignorée.
COUCHES = ("-update", "-patch", "-mods")
#: Le voisin que shadPS4 prendrait faute de `-UPDATE`, à sa casse exacte.
PATCH = "-patch"

#: Ce que dit une catégorie de PARAM.SFO qui n'est pas un jeu (« gd »).
CATEGORIES = {"gp": "une mise à jour", "ac": "un contenu additionnel"}

#: D'où vient la fiche, écrit dans son champ `inscription`, que le worker ne lit
#: pas. Le même texte est dans `consoles/fiche-ps4.json`.
INSCRIPTION = "inscrire: titre lu dans sce_sys/param.sfo du dossier, sans lancement d'essai"

OUVRIR_DOSSIER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
OUVRIR_FICHIER = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC


@dataclass(frozen=True)
class Inscription:
    """Ce que la commande a écrit."""

    #: Le nom que la fiche donne au jeu: le TITLE du PARAM.SFO sans marque ni
    #: région (`titre_affiche`), ou le TITLE_ID s'il n'en reste rien.
    nom: str
    #: Le TITLE_ID, en majuscules comme sur le disque.
    titre: str
    #: `dossier/nom`, comme un rangement.
    destination: str
    #: Vrai quand l'icon0.png a été posée à côté du jeu.
    image: bool
    #: L'APP_VER de la mise à jour posée à côté, ou rien.
    mise_a_jour: str | None
    #: Le voisin `<dossier>-patch` que la salle ne monte pas, quand aucun
    #: `<dossier>-UPDATE` n'est là; ou rien.
    patch: str | None = None


def _dossier_de_jeux(dossier: Path, regles: Regles, source: manifeste.Manifeste) -> Path:
    """Le dossier des jeux qui contient `dossier`, s'il est celui d'une console à dossiers."""
    parent = dossier.parent
    noms = {one.folder for one in source.consoles if one.jeux_en_dossier}
    if parent in dossiers(regles.rom_dir) and parent.name in noms:
        return parent
    raise Refus(
        "refuse",
        f"« {dossier} » n'est pas dans un dossier de jeux en dossier "
        f"({', '.join(sorted(noms))}) de NEL3AB_ROM_DIR: le worker ne le listerait pas",
    )


def _ouvrir_jeu(parent: Path, nom: str) -> int:
    """Le dossier du jeu, ouvert sans suivre de lien."""
    try:
        mode = os.lstat(parent / nom).st_mode
    except OSError as erreur:
        raise Refus("refuse", f"« {nom} » ne se lit pas: {erreur.strerror}") from erreur
    if stat.S_ISLNK(mode):
        raise Refus("refuse", f"« {nom} » est un lien, pas un dossier")
    if not stat.S_ISDIR(mode):
        raise Refus("refuse", f"« {nom} » n'est pas un dossier")
    try:
        return os.open(parent / nom, OUVRIR_DOSSIER)
    except OSError as erreur:
        raise Refus("refuse", f"« {nom} » ne s'ouvre pas: {erreur.strerror}") from erreur


def _sans_lien(jeu: int, nom: str) -> None:
    """Parcourt le dossier du jeu, borné, et refuse au premier lien trouvé."""
    vues = 0
    pile = ["."]
    while pile:
        relatif = pile.pop()
        fd = os.open(relatif, OUVRIR_DOSSIER, dir_fd=jeu)
        try:
            with os.scandir(fd) as entrees:
                for entree in entrees:
                    vues += 1
                    if vues > ENTREES_MAX:
                        raise Refus(
                            "refuse", f"« {nom} » a plus de {ENTREES_MAX} entrées: pas un jeu"
                        )
                    chemin = os.path.normpath(os.path.join(relatif, entree.name))
                    if entree.is_symlink():
                        raise Refus("refuse", f"« {nom}/{chemin} » est un lien")
                    if entree.is_dir(follow_symlinks=False):
                        pile.append(chemin)
        finally:
            os.close(fd)


def _lire(dans: int, chemin: str, plafond: int) -> bytes | None:
    """Un fichier ordinaire du dossier, ouvert sans lien, au plus `plafond` octets."""
    *etages, nom = chemin.split("/")
    ouverts: list[int] = []
    try:
        courant = dans
        for etage in etages:
            courant = os.open(etage, OUVRIR_DOSSIER, dir_fd=courant)
            ouverts.append(courant)
        fd = os.open(nom, OUVRIR_FICHIER, dir_fd=courant)
    except OSError:
        return None
    finally:
        for ouvert in ouverts:
            os.close(ouvert)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        octets = os.read(fd, plafond + 1)
    finally:
        os.close(fd)
    return octets if len(octets) <= plafond else None


def _mise_a_jour(parent: Path, nom: str) -> str | None:
    """L'APP_VER de la mise à jour posée à côté du jeu (`<nom>-UPDATE`), ou rien."""
    try:
        jeu = _ouvrir_jeu(parent, f"{nom}-UPDATE")
    except Refus:
        return None
    try:
        champs = param_sfo(_lire(jeu, "sce_sys/param.sfo", SFO_MAX) or b"")
    finally:
        os.close(jeu)
    version = champs.get("APP_VER") if champs and champs.get("CATEGORY") == "gp" else None
    return version if isinstance(version, str) else None


def _couche(nom: str) -> bool:
    """Vrai pour un nom de couche; bytes.lower() ne change que l'ASCII, comme
    to_ascii_lowercase du worker (str.upper() ferait du s long U+017F un « S »)."""
    return os.fsencode(nom).lower().endswith(tuple(s.encode() for s in COUCHES))


def _patch_seul(parent: Path, nom: str) -> str | None:
    """Le voisin `-patch` quand la salle ne monterait aucune mise à jour.

    Les mêmes tests que la salle (`is_dir`, liens suivis): elle monte
    `<nom>-UPDATE` s'il est un dossier, et rien d'autre.
    """
    if (parent / f"{nom}{PATCH}").is_dir() and not (parent / f"{nom}-UPDATE").is_dir():
        return f"{nom}{PATCH}"
    return None


def inscrire(
    dossier: Path, regles: Regles, source: manifeste.Manifeste | None = None
) -> Inscription:
    """Inscrit le jeu PS4 extrait `dossier`, ou lève `Refus` en disant pourquoi."""
    source = manifeste.CONSOLES if source is None else source
    dossier = Path(os.path.abspath(dossier))
    nom = dossier.name
    parent = _dossier_de_jeux(dossier, regles, source)
    if _couche(nom):
        raise Refus(
            "refuse",
            f"« {nom} » est une couche que shadPS4 pose sur un jeu (mise à jour ou mods: "
            "-UPDATE, -patch, -mods), jamais un jeu",
        )
    jeu = _ouvrir_jeu(parent, nom)
    try:
        _sans_lien(jeu, nom)
        champs = param_sfo(_lire(jeu, "sce_sys/param.sfo", SFO_MAX) or b"")
        if champs is None:
            raise Refus("refuse", f"« {nom} » n'a pas de sce_sys/param.sfo lisible")
        categorie = champs.get("CATEGORY")
        if categorie != "gd":
            quoi = CATEGORIES.get(str(categorie), "pas un jeu")
            raise Refus(
                "refuse", f"le param.sfo dit la catégorie {categorie} ({quoi}), pas gd: un jeu"
            )
        titre = champs.get("TITLE_ID")
        if not isinstance(titre, str) or not titre_valide("ps4", titre):
            raise Refus("refuse", f"le TITLE_ID {titre!r} n'a pas la forme d'un titre PS4")
        try:
            eboot = os.stat("eboot.bin", dir_fd=jeu, follow_symlinks=False).st_mode
        except OSError:
            eboot = 0
        if not stat.S_ISREG(eboot):
            raise Refus("refuse", f"« {nom} » n'a pas d'eboot.bin: pas un jeu extrait")
        lu = champs.get("TITLE")
        # La règle de l'import PS3 (`titre_affiche`), sur le texte imprimable.
        affiche = (
            titre_affiche("".join(c for c in lu if c.isprintable())) if isinstance(lu, str) else ""
        )
        icone = _lire(jeu, "sce_sys/icon0.png", ICONE_MAX)
    finally:
        os.close(jeu)
    if icone is not None:
        try:
            catalogue.controler_png(icone)
        except catalogue.ImageRefuseeError:
            icone = None
    try:
        fiche = fiche_inscrite("ps4", affiche or titre.upper(), titre, INSCRIPTION)
    except ValueError as erreur:
        raise Refus("refuse", str(erreur)) from erreur
    bibliotheque = Bibliotheque(
        dossiers(regles.rom_dir), regles.verrou, regles.connus, regles.titres_connus, source
    )
    destination = inscrire_dossier(bibliotheque, parent, nom, fiche, icone)
    return Inscription(
        nom=affiche or titre.upper(),
        titre=titre.upper(),
        destination=destination,
        image=icone is not None and (parent / f"{nom}.nel3ab.png").is_file(),
        mise_a_jour=_mise_a_jour(parent, nom),
        patch=_patch_seul(parent, nom),
    )


def main(argv: list[str]) -> int:
    from nel3ab_control.api.controllers.imports import ImportsController
    from nel3ab_control.settings import Settings

    if len(argv) != 1:
        sys.stderr.write("usage: python -m nel3ab_control.imports.inscrire <dossier>\n")
        return 2
    controleur = ImportsController(Settings())
    try:
        fait = inscrire(Path(argv[0]), controleur.regles())
    except Refus as refus:
        sys.stderr.write(f"refusé: {refus.message}\n")
        return 1
    sys.stdout.write(f"inscrit: {fait.destination}, « {fait.nom} » ({fait.titre})\n")
    sys.stdout.write("image: icon0.png posée à côté\n" if fait.image else "image: aucune\n")
    if fait.mise_a_jour:
        sys.stdout.write(f"mise à jour {fait.mise_a_jour} trouvée à côté, non inscrite\n")
    if fait.patch:
        sys.stdout.write(
            f"« {fait.patch} » à côté ne sera pas montée: la salle ne lit que la mise à "
            f"jour nommée « {fait.patch.removesuffix(PATCH)}-UPDATE », renomme-la ainsi\n"
        )
    sys.stdout.write(f"{VISIBLE}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
