"""Le nom du dossier personnel, recalculé par le salon, et celui du worker.

Les vecteurs viennent de `core/crates/emulator/person-key-vectors.json`, que
l'essai Rust `les_vecteurs_partages_avec_le_salon_tiennent` relit aussi. Le
premier vecteur et la paire en collision viennent des essais Rust d'avant
(`la_sauvegarde_d_une_personne_porte_son_nom`,
`distinct_logins_cannot_collide_when_their_readable_names_match`).
"""

import json
import re
from pathlib import Path
from typing import cast

import pytest

from nel3ab_control import personnes

RACINE = Path(__file__).resolve().parents[2]
VECTEURS = json.loads(
    (RACINE / "core/crates/emulator/person-key-vectors.json").read_text(encoding="utf-8")
)["vecteurs"]


def test_le_fichier_de_vecteurs_n_est_pas_vide() -> None:
    """Une boucle sur une liste lue passe sans rien vérifier si la liste est vide."""
    assert len(VECTEURS) >= 10
    assert any(vecteur["dossier"] is None for vecteur in VECTEURS)
    assert any(vecteur["dossier"] is not None for vecteur in VECTEURS)


@pytest.mark.parametrize("vecteur", VECTEURS, ids=lambda vecteur: repr(vecteur["login"]))
def test_chaque_vecteur_donne_le_dossier_du_worker(vecteur: dict[str, str | None]) -> None:
    login = vecteur["login"]
    assert isinstance(login, str)
    assert personnes.dossier_personnel(login) == vecteur["dossier"]
    assert personnes.empreinte(login) == vecteur["empreinte"]


def test_le_premier_vecteur_est_celui_de_l_essai_rust_d_origine() -> None:
    """Recopié de `saves.rs`, ligne de `la_sauvegarde_d_une_personne_porte_son_nom`."""
    assert personnes.dossier_personnel("souhib@example.com") == (
        "joueur-souhib-example-com-b2bc049f29d07e45c04b3aa21b12a5614796b19f59b68528367019150f8f2e8c"
    )


def test_deux_adresses_au_meme_nom_lisible_ne_partagent_pas_un_dossier() -> None:
    """La paire en collision des essais Rust: même préfixe, deux empreintes."""
    plus = personnes.dossier_personnel("alex+test@example.com")
    tiret = personnes.dossier_personnel("alex-test@example.com")
    assert plus is not None
    assert tiret is not None
    assert plus.startswith("joueur-alex-test-example-com-")
    assert tiret.startswith("joueur-alex-test-example-com-")
    assert plus != tiret


def test_une_adresse_illisible_n_a_pas_de_dossier_et_un_nettoyage_qui_garde_l_unicode_diverge() -> (
    None
):
    """Deux pièges épinglés: l'Unicode et les séparateurs que Rust ne coupe pas.

    Le jumeau de chaque vecteur: un nettoyage par `str.isalnum` garderait le
    `é`, et une coupe par `str.strip` retirerait `\\x1f`. Les deux donneraient
    un autre dossier que le worker.
    """
    assert personnes.dossier_personnel("...") is None
    assert personnes.cle("élodie") == "lodie"
    naif = "".join(c.lower() if c.isalnum() else "-" for c in "élodie").strip("-")
    assert naif != personnes.cle("élodie")
    assert personnes.empreinte("\x1funit@example.com") != personnes.empreinte("unit@example.com")
    assert "\x1funit@example.com".strip() == "unit@example.com"


@pytest.mark.parametrize("adaptateur", ["docker/switch-room.py", "docker/switch-saves.py"])
def test_les_adaptateurs_switch_acceptent_chaque_dossier_calcule(adaptateur: str) -> None:
    """Les adaptateurs ne recalculent pas le nom: ils le vérifient par `SLOT`.

    Le motif est lu dans leur source, pas recopié ici: un motif resserré là-bas
    doit faire échouer cet essai, puisque le salon chercherait alors un dossier
    que l'adaptateur refuse de créer.
    """
    source = (RACINE / adaptateur).read_text(encoding="utf-8")
    trouve = re.search(r'^SLOT = r"(.+)"$', source, re.MULTILINE)
    assert trouve is not None, f"motif SLOT introuvable dans {adaptateur}"
    motif = trouve.group(1)
    dossiers = [vecteur["dossier"] for vecteur in VECTEURS if vecteur["dossier"]]
    assert dossiers
    for dossier in dossiers:
        assert re.fullmatch(motif, dossier), dossier
    # Le jumeau: le motif refuse bien un nom qui sortirait de son dossier.
    assert not re.fullmatch(motif, "joueur-../ailleurs")


def test_le_plus_long_dossier_tient_sous_la_limite_des_noms() -> None:
    """24 caractères lisibles, un tiret et 64 d'empreinte: 96 avec `joueur-`."""
    dossier = personnes.dossier_personnel("a" * 300 + "@example.com")
    assert dossier is not None
    assert len(dossier) == len("joueur-") + 24 + 1 + 64


# ---- Les sauvegardes numérotées (contrats.md §1.2, 8 décembre 2026) ----

NUMEROTES = json.loads(
    (RACINE / "core/crates/emulator/person-key-vectors.json").read_text(encoding="utf-8")
)["numerotes"]
DOSSIERS = NUMEROTES["dossiers"]
PAS_UN_NUMERO = NUMEROTES["pas_un_numero"]
#: Le dossier n°1 de chaque adresse qui en a un: chaque suffixe s'y colle.
PREMIERS = [entree for entree in DOSSIERS if entree["numero"] == 1 and entree["dossier"]]


def test_les_vecteurs_numerotes_ne_sont_pas_vides() -> None:
    """Une boucle sur une liste lue passe sans rien vérifier si la liste est vide."""
    assert len(DOSSIERS) >= 10
    assert any(entree["dossier"] is None for entree in DOSSIERS)
    assert len(PREMIERS) >= 3
    assert len(PAS_UN_NUMERO) >= 10


@pytest.mark.parametrize(
    "entree", DOSSIERS, ids=lambda entree: f"{entree['login']!r}-{entree['numero']}"
)
def test_chaque_numero_donne_le_dossier_du_worker(entree: dict) -> None:
    """`dossier_personnel(login, n)` rend le dossier des vecteurs, ou rien pour un nul."""
    assert personnes.dossier_personnel(entree["login"], entree["numero"]) == entree["dossier"]


@pytest.mark.parametrize("entree", PREMIERS, ids=lambda entree: repr(entree["login"]))
def test_le_numero_un_est_le_dossier_d_aujourd_hui(entree: dict) -> None:
    """La preuve que rien ne bouge sur le disque: le n°1 de chaque adresse est
    son dossier de `vecteurs`, à l'octet près, et l'appel sans numéro aussi."""
    (avant,) = [v["dossier"] for v in VECTEURS if v["login"] == entree["login"]]
    assert entree["dossier"] == avant
    assert personnes.dossier_personnel(entree["login"]) == avant


@pytest.mark.parametrize(
    "entree",
    [entree for entree in DOSSIERS if entree["dossier"]],
    ids=lambda entree: f"{entree['login']!r}-{entree['numero']}",
)
def test_un_nom_de_dossier_se_relit_en_son_numero(entree: dict) -> None:
    assert personnes.numero_du_dossier(entree["login"], entree["dossier"]) == entree["numero"]
    # Le jumeau: le même nom ne dit rien pour une autre personne.
    assert personnes.numero_du_dossier("quelquun@exemple.invalid", entree["dossier"]) is None


@pytest.mark.parametrize("suffixe", PAS_UN_NUMERO)
@pytest.mark.parametrize("entree", PREMIERS, ids=lambda entree: repr(entree["login"]))
def test_un_suffixe_que_le_worker_n_ecrit_pas_n_est_pas_un_numero(
    entree: dict, suffixe: str
) -> None:
    """`-s1`, `-s01`, `-s100`, `-S2`, `-s٢`... collés au n°1 ne désignent aucune
    sauvegarde, et aucun numéro de 1 à 99 ne s'écrit ainsi."""
    nom = entree["dossier"] + suffixe
    assert personnes.numero_du_dossier(entree["login"], nom) is None
    assert nom not in {personnes.dossier_personnel(entree["login"], n) for n in range(1, 100)}


@pytest.mark.parametrize("numero", [0, 100, -1, True, 2.0, "2"])
def test_un_numero_hors_de_un_a_quatre_vingt_dix_neuf_ne_s_ecrit_pas(numero: object) -> None:
    """Le jumeau de chaque vecteur: 0, 100, un booléen ou un texte lèvent."""
    with pytest.raises(ValueError, match="hors de 1 à 99"):
        # Le mauvais type est voulu: ce qui arrive d'une page n'est pas typé.
        personnes.dossier_personnel("souhib@example.com", cast(int, numero))


def test_une_archive_se_relit_en_son_numero_et_rien_d_autre() -> None:
    """`joueur-<clé>-<chiffres>` vaut 1, `joueur-<clé>-s<n>-<chiffres>` vaut n."""
    login = "souhib@example.com"
    un = personnes.dossier_personnel(login)
    assert un is not None
    assert personnes.numero_d_archive(login, f"{un}-1796500800000000001") == 1
    assert personnes.numero_d_archive(login, f"{un}-s2-1796500800000000001") == 2
    assert personnes.numero_d_archive(login, f"{un}-s99-1") == 99
    for pas_une in (
        un,
        f"{un}-s2",
        f"{un}-copie",
        f"{un}-s1-5",
        f"{un}-s100-5",
        f"{un}-s2-",
        f"{un}--5",
    ):
        assert personnes.numero_d_archive(login, pas_une) is None, pas_une
    autre = personnes.dossier_personnel("benoit@example.com")
    assert personnes.numero_d_archive(login, f"{autre}-s2-5") is None
