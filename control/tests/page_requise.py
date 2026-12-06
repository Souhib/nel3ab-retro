"""Node et jsdom, pour les essais qui lisent une page du salon dans un vrai moteur.

Sur une machine de travail, un tel essai se saute sans eux, et le dit. Dans la
CI, `N3_EXIGER_PAGE=1` (écrit dans `.github/workflows/ci.yml`) fait de leur
absence une erreur de collecte : la tâche `python` y installe Node et les
dépendances de la page pour ces seuls essais, et si ces deux étapes partaient,
rien d'autre ne le dirait. Mesuré le 6 décembre 2026 sur une copie du dépôt
sans `front/node_modules` : 22 essais sautés, sortie 0.

Seule la valeur `1` exige ; une variable absente ou vide n'exige rien ; toute
autre valeur est refusée plutôt que lue au hasard (un `0` qui exigerait, ou un
`oui` qui n'exigerait pas, CLAUDE.md règle 4).
"""

import os
import shutil
from collections.abc import Mapping
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")
JSDOM = RACINE / "front/node_modules/jsdom/package.json"
VARIABLE = "N3_EXIGER_PAGE"


class PageAbsenteError(RuntimeError):
    """La CI exige Node et jsdom, et l'un des deux manque."""


def avec_la_page(
    *,
    jsdom: bool,
    environ: Mapping[str, str] = os.environ,
    node: str | None = NODE,
    paquet: Path = JSDOM,
) -> pytest.MarkDecorator:
    """Le marqueur d'un essai qui demande Node, et jsdom si `jsdom`.

    Lève `PageAbsenteError` à l'import du module d'essai quand la CI exige la
    page et qu'il manque quelque chose : pytest le rapporte comme une erreur de
    collecte, et la tâche échoue.
    """
    exige = environ.get(VARIABLE, "")
    if exige not in ("", "1"):
        raise ValueError(f"{VARIABLE}={exige!r} : seule la valeur 1 exige la page")
    absent = "node" if node is None else None
    if absent is None and jsdom and not paquet.exists():
        absent = "front/node_modules/jsdom"
    if absent and exige == "1":
        raise PageAbsenteError(
            f"{VARIABLE}=1, et {absent} manque : la tâche qui lance ces essais installe "
            "Node et les dépendances de la page (`npm ci` dans front/), sinon ils se sautent"
        )
    return pytest.mark.skipif(absent is not None, reason=f"{absent} absent de cette machine")
