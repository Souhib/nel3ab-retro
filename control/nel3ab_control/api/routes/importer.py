"""La page de dépôt: déposer des jeux, les voir reconnus, puis rangés.

Servie par le salon, comme l'accueil, et pour la même raison: la page de la
salle n'existe que pendant qu'une salle tourne, et importer un jeu ne doit pas
demander de lancer un émulateur.

Trois fichiers à côté, assemblés une fois au démarrage: le HTML, son module
JavaScript (`importer.mjs`, qu'un essai exécute aussi sous Node pour comparer
son estimation et son empreinte à celles du serveur), et le thème rétro avec
le paquet du salon (`retro.garnir`, Aïn dans le logo, ADR D41). Les polices
sont celles de l'accueil, embarquées: la page ne fait aucune requête vers un
autre site.
"""

import html
import json
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from nel3ab_control.api.routes import retro
from nel3ab_control.api.routes.accueil import faces, regie
from nel3ab_control.consoles import CONSOLES
from nel3ab_control.imports.destinations import noms
from nel3ab_control.imports.traitement import rangees

router = APIRouter(tags=["importer"])

DOSSIER = Path(__file__).parent
SCRIPT = DOSSIER / "importer.mjs"


def enumerer(mots: list[str]) -> str:
    """« A, B et C », comme on le dit. Sans aucun mot, « d'aucune console »."""
    if len(mots) <= 1:
        return mots[0] if mots else "d'aucune console"
    return f"{', '.join(mots[:-1])} et {mots[-1]}"


def noms_en_json(lus: dict[str, str]) -> str:
    """Les noms des consoles, à poser dans un `<script type="application/json">`.

    Sans `<`: un nom qui contiendrait `</script>` fermerait l'élément. JSON lit
    la suite `\\u003c` comme le même caractère.
    """
    return json.dumps(lus, ensure_ascii=False).replace("<", "\\u003c")


def assembler() -> str:
    """La page complète: polices, thème, ce que dit le manifeste, puis le module en dernier.

    Ce qui se range tout de suite et le nom de chaque console viennent du
    manifeste et des règles de l'import (`traitement.rangees`,
    `destinations.noms`): écrits à la main dans la page, ils avaient oublié la
    Xbox 360 rangée par l'import depuis le 21 novembre 2026.

    Le module est posé APRÈS `garnir`: une marque du thème écrite dans une
    chaîne du script serait sinon remplacée par sa pièce. Ses clés de mots
    sont donc vérifiées à part, au même démarrage.
    """
    page = (DOSSIER / "importer.html").read_text(encoding="utf-8")
    phrase = retro.mot("depot.rangees", consoles=enumerer(rangees()))
    page = page.replace("/*__RANGEES__*/", html.escape(phrase))
    page = page.replace("/*__CONSOLES__*/", noms_en_json(noms()))
    # Les consoles à cartouche, d'après le support du manifeste: la rangée les
    # range en cartouche. Le module en gardait sa copie jusqu'au 2 décembre 2026.
    cartes = [one.code for one in CONSOLES.consoles if one.media == "card"]
    page = page.replace("/*__CARTES__*/", json.dumps(cartes).replace("<", "\\u003c"))
    page = retro.garnir(page.replace("/*__POLICES__*/", faces()).replace("/*__REGIE__*/", regie()))
    module = SCRIPT.read_text(encoding="utf-8")
    retro.verifier_cles(module)
    return page.replace("/*__SCRIPT__*/", module)


PAGE = assembler()


@router.get("/importer", response_class=HTMLResponse, include_in_schema=False)
async def read_importer() -> HTMLResponse:
    """La page de dépôt. Hors du contrat OpenAPI: c'est une page, pas une ressource.

    Elle se sert à tout le monde, et c'est l'API qui refuse: la page demande
    `/api/imports/droits` et le dit en clair à qui ne peut pas importer.
    """
    return HTMLResponse(PAGE)
