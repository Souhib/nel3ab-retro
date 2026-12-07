"""Les unités optionnelles de `deploy-check`: dites absentes sans rougir, et seulement elles.

Le 7 décembre 2026, l'unité des services LittleBigPlanet entrait dans `deploy/` avant le go de
son installation: telle quelle, `deploy-check` l'aurait déclarée « absente de la machine » et
serait resté rouge sur sa branche puis sur `main`. `deploy/unites-installees.sh` lit donc la
liste `deploy/unites-optionnelles`. Ces essais lancent le vrai script sur une copie de
`deploy/`, avec une fausse racine (`NEL3AB_RACINE_ESSAI`) où chaque unité est installée à
l'identique, puis changent une seule chose par essai. Ils ne lisent pas `/etc`.
"""

import os
import shutil
import subprocess
from pathlib import Path

DEPOT = Path(__file__).parents[2]
#: Une unité du dépôt rendue optionnelle dans la copie de la liste, pour éprouver le mécanisme:
#: celle des services LittleBigPlanet, qui y était jusqu'à son installation (7 décembre 2026).
OPTIONNELLE = "nel3ab-lbp.service"


def installe(racine: Path, nom: str) -> Path:
    """Le chemin où `deploy-check` cherche la copie installée de `deploy/<nom>`."""
    if nom.endswith((".service", ".timer")):
        return racine / "etc/systemd/system" / nom
    if nom == "Caddyfile":
        return racine / "etc/caddy/Caddyfile"
    return racine / "etc/sudoers.d" / nom.removesuffix(".sudoers")


def machine(tmp_path: Path) -> tuple[Path, Path]:
    """Une copie de `deploy/` et une racine où chacun de ses fichiers est installé."""
    depot = tmp_path / "depot"
    shutil.copytree(DEPOT / "deploy", depot / "deploy")
    racine = tmp_path / "racine"
    for fichier in sorted((depot / "deploy").iterdir()):
        if fichier.suffix in (".service", ".timer", ".sudoers") or fichier.name == "Caddyfile":
            copie = installe(racine, fichier.name)
            copie.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(fichier, copie)
    return depot, racine


def rendre_optionnelle(depot: Path, nom: str) -> None:
    """Ajoute `nom` à la copie de la liste, sans toucher celle du dépôt."""
    liste = depot / "deploy/unites-optionnelles"
    liste.write_text(liste.read_text(encoding="utf-8") + f"{nom}\n", encoding="utf-8")


def controler(depot: Path, racine: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - bash et une copie d'un script du dépôt
        ["/usr/bin/env", "bash", str(depot / "deploy/unites-installees.sh")],
        env={**os.environ, "NEL3AB_RACINE_ESSAI": str(racine)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_tout_installe_a_l_identique_est_vert(tmp_path: Path) -> None:
    depot, racine = machine(tmp_path)
    fini = controler(depot, racine)
    assert (fini.returncode, fini.stdout, fini.stderr) == (0, "", "")


def test_une_optionnelle_absente_est_dite_sans_rougir(tmp_path: Path) -> None:
    depot, racine = machine(tmp_path)
    rendre_optionnelle(depot, OPTIONNELLE)
    installe(racine, OPTIONNELLE).unlink()
    fini = controler(depot, racine)
    assert fini.returncode == 0, fini.stdout
    assert fini.stdout == f"  optionnelle, pas installée: {OPTIONNELLE}\n"


def test_une_unite_ordinaire_absente_reste_rouge(tmp_path: Path) -> None:
    """Le jumeau: la liste n'excuse que ses noms. L'unité LittleBigPlanet, sortie de la liste
    une fois installée, est redevenue ordinaire."""
    depot, racine = machine(tmp_path)
    ordinaires = (
        OPTIONNELLE,
        "nel3ab-worker@.service",
        "nel3ab-abri.timer",
        "Caddyfile",
        "nel3ab-salles.sudoers",
    )
    for nom in ordinaires:
        copie = installe(racine, nom)
        contenu = copie.read_bytes()
        copie.unlink()
        fini = controler(depot, racine)
        assert fini.returncode == 1, nom
        assert fini.stdout == f"  absente de la machine: {nom}\n"
        copie.write_bytes(contenu)


def test_une_optionnelle_installee_et_differente_est_rouge(tmp_path: Path) -> None:
    depot, racine = machine(tmp_path)
    rendre_optionnelle(depot, OPTIONNELLE)
    copie = installe(racine, OPTIONNELLE)
    texte = copie.read_text(encoding="utf-8")
    copie.write_text(texte.replace("TimeoutStopSec=600", "TimeoutStopSec=60"), encoding="utf-8")
    fini = controler(depot, racine)
    assert fini.returncode == 1
    assert fini.stdout.startswith(f"  diverge: {OPTIONNELLE}\n")
    assert "TimeoutStopSec=60\n" in fini.stdout


def test_un_nom_de_la_liste_sans_fichier_au_depot_est_rouge(tmp_path: Path) -> None:
    depot, racine = machine(tmp_path)
    liste = depot / "deploy/unites-optionnelles"
    liste.write_text(liste.read_text(encoding="utf-8") + "nel3ab-retire.service  # parti\n")
    fini = controler(depot, racine)
    assert fini.returncode == 1
    assert fini.stdout == "  optionnelle sans fichier au dépôt: nel3ab-retire.service\n"


def test_la_liste_du_depot_ne_nomme_aucune_unite() -> None:
    """Un nom sort de la liste quand il est installé: nel3ab-lbp.service l'a été le
    7 décembre 2026. Un nom qui entre y vient avec sa raison, et cet essai change avec lui."""
    lignes = (DEPOT / "deploy/unites-optionnelles").read_text(encoding="utf-8").splitlines()
    noms = [ligne.split("#", 1)[0].strip() for ligne in lignes]
    assert [nom for nom in noms if nom] == []
    assert (DEPOT / "deploy" / OPTIONNELLE).is_file()


def test_deploy_check_lance_ce_controle_au_lieu_de_sa_boucle() -> None:
    """Un contrôle que rien n'appelle ne protège de rien (justfile, 13 septembre 2026)."""
    recettes = (DEPOT / "justfile").read_text(encoding="utf-8").split("\ndeploy-check:\n", 1)[1]
    recette = recettes.split("\n\n# ", 1)[0]
    assert "if ! bash deploy/unites-installees.sh; then faux=1; fi" in recette
    assert "absente de la machine" not in recette
