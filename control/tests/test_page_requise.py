"""`page_requise.avec_la_page` : se sauter ici, échouer dans la CI.

Chaque cas donne son propre environnement, son propre Node et son propre
fichier de jsdom : aucun ne dépend de la machine qui lance l'essai.
"""

from pathlib import Path

import pytest

from tests.page_requise import PageAbsenteError, avec_la_page

NODE = "/usr/bin/node"


@pytest.fixture
def jsdom(tmp_path: Path) -> Path:
    paquet = tmp_path / "package.json"
    paquet.write_text("{}", encoding="utf-8")
    return paquet


def saute(marqueur: pytest.MarkDecorator) -> bool:
    assert marqueur.mark.name == "skipif"
    (condition,) = marqueur.mark.args
    return condition


def test_sans_jsdom_l_essai_se_saute_hors_de_la_ci(tmp_path: Path) -> None:
    marqueur = avec_la_page(jsdom=True, environ={}, node=NODE, paquet=tmp_path / "absent.json")
    assert saute(marqueur)
    assert "front/node_modules/jsdom" in marqueur.mark.kwargs["reason"]


def test_sans_jsdom_la_ci_echoue(tmp_path: Path) -> None:
    with pytest.raises(PageAbsenteError, match="front/node_modules/jsdom manque"):
        avec_la_page(
            jsdom=True, environ={"N3_EXIGER_PAGE": "1"}, node=NODE, paquet=tmp_path / "absent.json"
        )


def test_avec_jsdom_la_ci_lance_l_essai(jsdom: Path) -> None:
    marqueur = avec_la_page(jsdom=True, environ={"N3_EXIGER_PAGE": "1"}, node=NODE, paquet=jsdom)
    assert not saute(marqueur)


def test_sans_node_la_ci_echoue_meme_sans_jsdom_demande(jsdom: Path) -> None:
    with pytest.raises(PageAbsenteError, match="node manque"):
        avec_la_page(jsdom=False, environ={"N3_EXIGER_PAGE": "1"}, node=None, paquet=jsdom)


def test_un_essai_de_node_seul_ne_demande_pas_jsdom(tmp_path: Path) -> None:
    marqueur = avec_la_page(
        jsdom=False, environ={"N3_EXIGER_PAGE": "1"}, node=NODE, paquet=tmp_path / "absent.json"
    )
    assert not saute(marqueur)


def test_une_variable_vide_n_exige_rien(tmp_path: Path) -> None:
    marqueur = avec_la_page(
        jsdom=True, environ={"N3_EXIGER_PAGE": ""}, node=NODE, paquet=tmp_path / "absent.json"
    )
    assert saute(marqueur)


@pytest.mark.parametrize("valeur", ["0", "oui", "true", " 1"])
def test_une_autre_valeur_est_refusee(valeur: str, jsdom: Path) -> None:
    with pytest.raises(ValueError, match="seule la valeur 1 exige la page"):
        avec_la_page(jsdom=True, environ={"N3_EXIGER_PAGE": valeur}, node=NODE, paquet=jsdom)
