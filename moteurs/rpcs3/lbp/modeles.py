"""Les profils modèles « communauté débloquée » de LBP1, LBP2 et LBP3 (décisions 6, 7, 8 et 13).

    /usr/bin/python3 -m moteurs.rpcs3.lbp.modeles choisir --selection SEL --recu RECU \\
        --archive dry.db --magasin NIVEAUX --sortie lune-lbp3.json [--texte lune-lbp3.md]
    /usr/bin/python3 -m moteurs.rpcs3.lbp.modeles construire --lune lune-lbp3.json \\
        --archive dry.db --magasin NIVEAUX --sortie MODELES \\
        --source-lbp1 .../BCES00141_USER1 --source-lbp2 .../BCES00850_USER1 \\
        --source-lbp3 .../BCES01663_USER1

Pour l'opérateur, une fois, hors de toute salle. Aucune salle ne charge ce
module : l'adaptateur copie le modèle figé et vérifie son manifeste.

# choisir

La lune LBP3 : les 61 niveaux les plus aimés (cœurs de l'archive) de la liste
retenue, hors aventures, hors niveaux dont un fichier manque au magasin
(décision 7). Un niveau à égalité de cœurs passe par son numéro. Le manque se
lit en parcourant la fermeture de chaque niveau dans le magasin (racine, icône,
chaque dépendance SHA-1), comme le labo profil l'a fait, et non dans une liste
recopiée. Le choix est écrit en JSON (lu par `construire`) et en Markdown pour
le propriétaire, avant le go.

# construire

Un modèle par titre de profil, à partir d'un profil fait hors ligne et jamais
connecté (`proposition.md` §3.7) : le dossier `<titre>_USER1` que le jeu a écrit
dans un emplacement de labo. Il est recopié, avec une seule retouche :

- LBP1 (BCES00141) : `lbp1GameProgressionStatus` = 4, la valeur qui a ouvert
  Community au labo menus ;
- LBP2 (BCES00850) : `lbp2GameProgressionFlags` |= 0x1fff (décision 8), la
  valeur qui a ouvert les quatre menus et la lune ;
- LBP3 (BCES01663) : les niveaux de `choisir` posés sur la lune, vide au départ.

Le fichier retouché garde son nom (`littlefart<N>`, `bigfart<N>`), comme au labo.
Un profil LBP1 ou LBP2 déjà connecté (EULA du serveur acceptée, NPID posé) est
refusé ; pour LBP3, ce code ne lit pas le profil local et ne le vérifie pas.
Chaque modèle est écrit dans un dossier temporaire puis renommé : un modèle à
moitié écrit n'existe jamais sous son nom. Il contient le dossier `<titre>_USER1`
et `manifeste.json` (`{"fichiers": {"<chemin relatif>": "<sha256>"}}`, chemins
relatifs au dossier du titre), puis il est relu et comparé au manifeste. Un
modèle qui existe déjà n'est jamais réécrit : un modèle figé se retire à la main.
Il est relu contre son manifeste et gardé, et seuls les modèles qui manquent sont
construits : après un passage coupé (une source fausse, un processus tué), la
même commande reprend là où il s'est arrêté. Un modèle déjà là qui ne tient plus
son manifeste arrête tout, sans rien construire de plus.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from moteurs.rpcs3.lbp import commun, importer, profil_local, profil_lune

#: Décision 7 : 61 niveaux, prouvés et joués au labo profil ; 82 cratères pleins ont gelé une salle.
NIVEAUX_DE_LA_LUNE = 61
#: Décision 8.
DRAPEAUX_LBP2 = 0x1FFF
#: `GameProgressionStatus` 4 (`menus/rapport.md` §2).
STATUT_LBP1 = 4
#: Les révisions lues et réécrites au labo : profil local de LBP1 GOTY 1.30 et de LBP2 1.33,
#: `bigfart` de LBP3 1.26. Une autre révision est refusée : ses champs n'ont pas été essayés.
TETES = {"lbp1": 0x272, "lbp2": 0x3F8, "lbp3": 0x21803F9}
LITTLEFART = re.compile(r"^littlefart\d+$")
BIGFART = re.compile(r"^bigfart\d+$")
MANIFESTE = "manifeste.json"


class ModeleError(ValueError):
    """Un profil source, une lune ou un dossier de sortie qui ne permet pas un modèle sûr."""


# --- choisir -------------------------------------------------------------------------------------


def choisir(
    niveaux: list[dict], archive: Path, magasin: Path, nombre: int = NIVEAUX_DE_LA_LUNE
) -> dict[str, Any]:
    """Les `nombre` niveaux les plus aimés, sans aventure ni fichier manquant, et les écartés."""
    connexion = sqlite3.connect(f"file:{archive}?mode=ro&immutable=1", uri=True)
    try:
        lignes = {}
        for n in niveaux:
            trouve = connexion.execute(
                "SELECT heartCount, isAdventurePlanet, name FROM slot WHERE id = ?", (n["id"],)
            ).fetchone()
            if trouve is None:
                raise ModeleError(f"niveau {n['id']}: absent de l'archive")
            lignes[n["id"]] = trouve
    finally:
        connexion.close()
    ordre = sorted(niveaux, key=lambda n: (-lignes[n["id"]][0], n["id"]))
    retenus, aventures, incomplets = [], [], []
    for n in ordre:
        if len(retenus) == nombre:
            break
        coeurs, aventure, titre = lignes[n["id"]]
        if aventure:
            aventures.append(n["id"])
            continue
        info = profil_lune.info_niveau(archive, n["id"])
        icone = info["icone"][1] if info["icone"][0] == "sha1" else None
        ressources, manquants = profil_lune.fermeture(magasin, info["racine"], icone)
        if manquants:
            incomplets.append({"id": n["id"], "manquants": len(manquants)})
            continue
        retenus.append(
            {
                "rang": len(retenus) + 1,
                "id": n["id"],
                "titre": titre or "",
                "jeu": n["jeu"],
                "coeurs": coeurs,
                "ressources": len(ressources),
                "octets": sum(len(d) for d in ressources.values()),
            }
        )
    if len(retenus) < nombre:
        raise ModeleError(f"{len(retenus)} niveaux complets seulement, {nombre} demandés")
    return {
        "regle": (
            "les plus aimés (cœurs de l'archive) de la liste retenue, hors aventures, "
            "hors niveaux dont un fichier de la fermeture manque au magasin ; égalité : le numéro"
        ),
        "nombre": nombre,
        "par_jeu": {jeu: sum(1 for r in retenus if r["jeu"] == jeu) for jeu in commun.TITRES},
        "ecartes_avant_le_dernier": {"aventures": aventures, "fichiers_manquants": incomplets},
        "niveaux": retenus,
    }


def en_markdown(choix: dict[str, Any]) -> str:
    """La liste pour le propriétaire : rang, numéro, titre, jeu, cœurs."""
    lignes = [
        "# La lune de LittleBigPlanet 3 : les niveaux retenus",
        "",
        f"Règle : {choix['regle']}.",
        f"Nombre : {choix['nombre']} ; par jeu : "
        + ", ".join(f"{jeu} {n}" for jeu, n in choix["par_jeu"].items())
        + ".",
        f"Liste retenue : SHA-256 `{choix['selection_sha256']}`.",
        "",
        "| Rang | Numéro | Titre | Jeu | Cœurs |",
        "|---:|---:|---|---|---:|",
    ]
    for n in choix["niveaux"]:
        titre = n["titre"].replace("|", "\\|")
        lignes.append(f"| {n['rang']} | {n['id']} | {titre} | {n['jeu']} | {n['coeurs']} |")
    ecartes = choix["ecartes_avant_le_dernier"]
    lignes += [
        "",
        f"Écartés en chemin : {len(ecartes['aventures'])} aventures "
        f"({', '.join(map(str, ecartes['aventures'])) or 'aucune'}), "
        f"{len(ecartes['fichiers_manquants'])} niveaux à fichier manquant "
        f"({', '.join(str(e['id']) for e in ecartes['fichiers_manquants']) or 'aucun'}).",
        "",
    ]
    return "\n".join(lignes)


def lire_lune(chemin: Path) -> list[int]:
    choix = json.loads(chemin.read_text())
    if choix.get("selection_sha256") != importer.LISTE_RETENUE:
        raise ModeleError("lune choisie dans une autre liste que celle décidée")
    ids = [n["id"] for n in choix["niveaux"]]
    if len(ids) != NIVEAUX_DE_LA_LUNE or len(set(ids)) != len(ids):
        raise ModeleError(f"la lune porte {len(ids)} niveaux, pas {NIVEAUX_DE_LA_LUNE} distincts")
    return ids


# --- construire ----------------------------------------------------------------------------------


def fichiers_du_profil(source: Path) -> list[Path]:
    """Les fichiers ordinaires du dossier source, chemins relatifs, triés. Un lien est refusé."""
    trouves = []
    for racine, dossiers, fichiers in os.walk(source, followlinks=False):
        for nom in sorted(dossiers) + sorted(fichiers):
            chemin = Path(racine) / nom
            if chemin.is_symlink():
                raise ModeleError(f"{chemin} est un lien")
            if chemin.is_file():
                trouves.append(chemin.relative_to(source))
            elif not chemin.is_dir():
                raise ModeleError(f"{chemin} n'est ni un fichier ni un dossier")
    return sorted(trouves)


def un_seul(fichiers: Iterable[Path], motif: re.Pattern, quoi: str) -> Path:
    trouves = [f for f in fichiers if f.parent == Path("USRDIR") and motif.match(f.name)]
    if len(trouves) != 1:
        raise ModeleError(f"{len(trouves)} fichiers {quoi} dans USRDIR, un seul attendu")
    return trouves[0]


def retoucher_littlefart(octets: bytes, jeu: str) -> tuple[bytes, dict[str, Any]]:
    """Le profil local avec son champ posé, relu pour prouver que seul ce champ a changé."""
    a = profil_local.analyser_octets(octets)
    if a["res"]["tete"] != TETES[jeu]:
        raise ModeleError(f"profil {jeu} de révision {a['res']['tete']:#x}, pas {TETES[jeu]:#x}")
    if not profil_local.jamais_connecte(a):
        raise ModeleError(f"le profil {jeu} a déjà été connecté (EULA ou NPID posés)")
    if jeu == "lbp1":
        valeurs = {"lbp1GameProgressionStatus": STATUT_LBP1}
    else:
        valeurs = {
            "lbp2GameProgressionFlags": a["profil"]["lbp2GameProgressionFlags"] | DRAPEAUX_LBP2
        }
    voulu = profil_local.poser(a, valeurs)
    sortie = profil_local.reconstruire(a, voulu)
    relu = profil_local.analyser_octets(sortie)
    if relu["profil"] != voulu:
        raise ModeleError(f"le profil {jeu} écrit ne se relit pas comme posé")
    ecart = profil_local.ecart(a, relu)
    if not set(ecart) <= set(valeurs):
        raise ModeleError(f"le profil {jeu} a changé ailleurs : {sorted(ecart)[:5]}")
    return sortie, {k: [a["profil"][k], relu["profil"][k]] for k in valeurs}


def construire_un(
    jeu: str,
    source: Path,
    sortie: Path,
    archive: Path | None = None,
    magasin: Path | None = None,
    lune: list[int] | None = None,
) -> dict[str, Any]:
    """Le modèle d'un titre, dans `sortie/<titre>/`, ou un refus avant toute écriture définitive."""
    titre = commun.TITRES[jeu]
    if source.name != f"{titre}_USER1" or source.is_symlink() or not source.is_dir():
        raise ModeleError(f"la source de {jeu} doit être un dossier {titre}_USER1")
    final = sortie / titre
    if final.exists() or final.is_symlink():
        raise ModeleError(f"{final} existe : un modèle figé ne se réécrit pas")
    fichiers = fichiers_du_profil(source)
    retouches: dict[Path, bytes] = {}
    if jeu in ("lbp1", "lbp2"):
        cible = un_seul(fichiers, LITTLEFART, "littlefart")
        retouches[cible], detail = retoucher_littlefart(commun.lire_sans_lien(source / cible), jeu)
    else:
        if archive is None or magasin is None or lune is None:
            raise ModeleError("la lune LBP3 demande l'archive, le magasin et la liste choisie")
        cible = un_seul(fichiers, BIGFART, "bigfart")
        octets = commun.lire_sans_lien(source / cible)
        tete = profil_lune.lire(octets)[1]["head"]
        if tete != TETES["lbp3"]:
            raise ModeleError(f"bigfart de révision {tete:#x}, pas {TETES['lbp3']:#x}")
        retouches[cible], detail = profil_lune.poser(octets, archive, magasin, lune)
        # Relu : la lune écrite porte les racines voulues, dans l'ordre des cratères.
        racines = [profil_lune.info_niveau(archive, n)["racine"].hex() for n in lune]
        _, _, _, posees = profil_lune.lire(retouches[cible])
        if [s["root"]["sha1"] for s in posees] != racines:
            raise ModeleError("la lune écrite ne se relit pas avec les niveaux choisis")
    temporaire = sortie / f".{titre}.{os.getpid()}.tmp"
    try:
        dossier = temporaire / f"{titre}_USER1"
        manifeste = {}
        for relatif in fichiers:
            octets = retouches.get(relatif)
            if octets is None:
                octets = commun.lire_sans_lien(source / relatif)
            (dossier / relatif).parent.mkdir(parents=True, exist_ok=True)
            (dossier / relatif).write_bytes(octets)
            os.chmod(dossier / relatif, 0o444)
            manifeste[f"{titre}_USER1/{relatif.as_posix()}"] = hashlib.sha256(octets).hexdigest()
        (temporaire / MANIFESTE).write_text(json.dumps({"fichiers": manifeste}, indent=1) + "\n")
        os.chmod(temporaire / MANIFESTE, 0o444)
        verifier_modele(temporaire)
        os.rename(temporaire, final)
    except BaseException:
        if temporaire.exists():
            for chemin in temporaire.rglob("*"):
                if chemin.is_file():
                    os.chmod(chemin, 0o644)
            shutil.rmtree(temporaire)
        raise
    return {
        "jeu": jeu,
        "titre": titre,
        "fichiers": len(manifeste),
        "retouche": str(cible),
        "detail": detail,
    }


def construire(
    sortie: Path,
    sources: dict[str, Path],
    archive: Path,
    magasin: Path,
    lune: list[int],
    journal: commun.Journal,
) -> None:
    """Les trois modèles dans `sortie`. Un modèle déjà là est vérifié et gardé; seuls ceux
    qui manquent sont construits, dans l'ordre de `commun.TITRES`."""
    sortie.mkdir(parents=True, exist_ok=True)
    for jeu, titre in commun.TITRES.items():
        final = sortie / titre
        if final.is_symlink() or (final.exists() and not final.is_dir()):
            raise ModeleError(f"{final} n'est pas un dossier de modèle")
        if final.exists():
            verifier_modele(final)
            journal(etape="modele", jeu=jeu, titre=titre, etat="deja-la-verifie")
            continue
        fait = construire_un(jeu, sources[jeu], sortie, archive, magasin, lune)
        journal(etape="modele", etat="construit", **fait)


def verifier_modele(dossier: Path) -> None:
    """Chaque fichier du modèle est au manifeste avec son empreinte, et rien d'autre n'y est.
    Un lien n'y est jamais lu: le modèle est une copie figée, pas un renvoi."""
    liens = [c for c in dossier.rglob("*") if c.is_symlink()]
    if liens:
        raise ModeleError(f"le modèle {dossier} tient un lien : {liens[0]}")
    manifeste = json.loads((dossier / MANIFESTE).read_text())["fichiers"]
    presents = {
        chemin.relative_to(dossier).as_posix()
        for chemin in dossier.rglob("*")
        if chemin.is_file() and chemin.name != MANIFESTE
    }
    if presents != set(manifeste):
        raise ModeleError(
            f"le modèle et son manifeste diffèrent : {sorted(presents ^ set(manifeste))[:3]}"
        )
    for relatif, empreinte in manifeste.items():
        if hashlib.sha256((dossier / relatif).read_bytes()).hexdigest() != empreinte:
            raise ModeleError(f"{relatif}: empreinte différente du manifeste")


def principal(arguments: list[str]) -> int:
    analyse = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sous = analyse.add_subparsers(dest="action", required=True)
    c = sous.add_parser("choisir")
    c.add_argument("--selection", type=Path, required=True)
    c.add_argument("--recu", type=Path, required=True)
    c.add_argument("--archive", type=Path, required=True)
    c.add_argument("--magasin", type=Path, required=True)
    c.add_argument("--sortie", type=Path, required=True)
    c.add_argument("--texte", type=Path)
    b = sous.add_parser("construire")
    b.add_argument("--lune", type=Path, required=True)
    b.add_argument("--archive", type=Path, required=True)
    b.add_argument("--magasin", type=Path, required=True)
    b.add_argument("--sortie", type=Path, required=True)
    for jeu in commun.TITRES:
        b.add_argument(f"--source-{jeu}", type=Path, required=True)
    options = analyse.parse_args(arguments)
    journal = commun.Journal()
    try:
        if options.action == "choisir":
            niveaux = importer.lire_selection(options.selection, options.recu)
            choix = {"selection_sha256": importer.LISTE_RETENUE}
            choix.update(choisir(niveaux, options.archive, options.magasin))
            options.sortie.write_text(json.dumps(choix, ensure_ascii=False, indent=1) + "\n")
            if options.texte is not None:
                options.texte.write_text(en_markdown(choix))
            journal(etape="lune", nombre=choix["nombre"], par_jeu=choix["par_jeu"])
            return 0
        lune = lire_lune(options.lune)
        sources = {jeu: getattr(options, f"source_{jeu}") for jeu in commun.TITRES}
        construire(options.sortie, sources, options.archive, options.magasin, lune, journal)
        return 0
    except (
        ModeleError,
        importer.PlanError,
        profil_local.ProfilError,
        profil_lune.LuneError,
        OSError,
    ) as refus:
        sys.stderr.write(f"modèles refusés: {refus}\n")
        return commun.REFUS


if __name__ == "__main__":
    sys.exit(principal(sys.argv[1:]))
