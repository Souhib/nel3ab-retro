"""Le carnet de jeu: ce que j'ai joué, où, chez qui, et mes sauvegardes. No logic here.

Quatre lectures, une écriture et une page. Toutes partent de l'identité que le
proxy garantit (`CallerDep`) et d'elle seule: aucune ne prend d'adresse en
paramètre, donc personne ne peut demander le carnet d'un autre. Sans identité, 401.
L'écriture, renommer une sauvegarde, n'a qu'un `id` opaque pour désigner la
sauvegarde: il ne se trouve que parmi celles de la personne qui demande.

Le travail de lecture (journal, dossiers de sauvegarde, catalogue) passe sur un
fil: il lit des fichiers, et une lecture de disque sur la boucle retarderait
chaque page de la salle.
"""

import logging
from pathlib import Path
from typing import Annotated

from anyio import to_thread
from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import HTMLResponse

from nel3ab_control.api.controllers.people import PeopleController
from nel3ab_control.api.controllers.profil import Carnet, Nommage
from nel3ab_control.api.controllers.salons import Salons
from nel3ab_control.api.routes import retro
from nel3ab_control.api.routes.accueil import faces, regie
from nel3ab_control.api.schemas.profil import (
    Emplacement,
    JeuProfil,
    PageParties,
    Profil,
    RefusDeNom,
    RenommerSauvegarde,
)
from nel3ab_control.catalogue import freshest
from nel3ab_control.dependencies import (
    CallerDep,
    NomsDep,
    PartiesDep,
    PeopleDep,
    SalonsDep,
    SettingsDep,
)
from nel3ab_control.noms_sauvegardes import (
    FichierIllisible,
    NomRefuse,
    NomsSauvegardes,
    cle_du_nom,
)
from nel3ab_control.parties import JeuJoue, Parties
from nel3ab_control.personnes import empreinte
from nel3ab_control.reperes import Reperes
from nel3ab_control.sauvegardes import (
    DossierIllisible,
    Trouvee,
    dossier_illisible,
    empreintes_du_gabarit,
    gabarits,
    liste_incomplete,
    mesurer,
    racines,
    trouver,
)
from nel3ab_control.settings import Settings

LOG = logging.getLogger(__name__)

router = APIRouter(prefix="/api/me", tags=["profil"])
page = APIRouter(tags=["profil"])

#: Ce qu'une page du carnet demande au plus d'un coup.
LIMITE_MAX = 100


def _qui(caller: tuple[str, str] | None) -> tuple[str, str]:
    if caller is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="aucune identité: le carnet de jeu se lit depuis le tailnet, à son nom",
        )
    return caller


def nom_par_defaut(numero: int) -> str:
    """« Sauvegarde n »: le nom d'une sauvegarde sans nom, un mot du salon (§5.3)."""
    return retro.mot("carnet.sauvegardeN", n=str(numero))


def _nommage(login: str, reperes: Reperes | None, noms: NomsSauvegardes | None) -> Nommage | None:
    """Les noms de cette personne et la marque de ses sauvegardes. Sur un fil:
    le fichier des noms se lit sur le disque."""
    if reperes is None or noms is None:
        return None
    qui = empreinte(login)
    return Nommage(
        noms=noms.de(qui),
        defaut=nom_par_defaut,
        marque=lambda une: reperes.sauvegarde(qui, une.famille, une.jeu, une.numero),
    )


def _assembler(
    login: str,
    settings: Settings,
    parties: Parties,
    ouvertes: dict[str, float],
    noms: dict[str, str] | None,
    strict: bool = False,
    reperes: Reperes | None = None,
    noms_sauvegardes: NomsSauvegardes | None = None,
) -> Carnet:
    """Tout ce que le carnet lit sur le disque, sur un fil.

    Les fichiers des autres aussi quand `noms` est donné, pour le carnet commun
    (D12): le contrôleur n'en rend que des pseudos. Seule la liste des parties
    les montre; les autres lectures ne les ouvrent pas.

    `strict`: refuser, avant de rien mesurer, une liste que le salon sait
    incomplète (`sauvegardes.liste_incomplete`, ADR D83).
    """
    adaptateurs = racines(settings)
    catalogue = freshest(settings.salles_dir)
    if strict and (
        pourquoi := liste_incomplete(
            [jeu.console for jeu in catalogue.games] if catalogue else None,
            settings.personal_save_root,
            adaptateurs,
        )
    ):
        # La page ne montre pas le détail: elle dit seulement que tes
        # sauvegardes ne se lisent pas. Le journal du salon garde la console
        # en cause, pour qui cherche pourquoi « ma sauvegarde » ne se propose
        # plus (seconde relecture du 7 décembre 2026). `pourquoi` ne nomme
        # que des consoles: ni adresse, ni pseudo, ni chemin. En WARNING:
        # le salon ne configure pas `logging`, et c'est le niveau que le
        # dernier recours de Python écrit sur stderr, donc au journal.
        LOG.warning("liste stricte des sauvegardes refusée (503): %s", pourquoi)
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=pourquoi)
    try:
        trouvees = trouver(login, settings.personal_save_root, adaptateurs, strict=strict)
    except DossierIllisible as illisible:
        # Un dossier de jeu qui existe et ne se liste pas cache toutes ses
        # sauvegardes (relecture du 8 décembre 2026, défaut 1): la fiche
        # dirait « aucune sauvegarde ». Le détail ne nomme que la console.
        pourquoi = dossier_illisible(illisible.famille)
        LOG.warning("liste stricte des sauvegardes refusée (503): %s", pourquoi)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=pourquoi
        ) from illisible
    # Les fichiers que le gabarit de chaque console pose (constat 4 du labo
    # Switch, 8 décembre 2026), lus une fois par liste et seulement pour une
    # famille qui a une sauvegarde à mesurer.
    familles = {trouvee.famille for trouvee in trouvees}
    empreintes = {
        famille: empreintes_du_gabarit(famille, chemin)
        for famille, chemin in gabarits(settings).items()
        if famille in familles
    }
    jeux = (
        [
            JeuJoue(cle=jeu.key, console=jeu.console, titre=jeu.name, titre_id=jeu.title_id)
            for jeu in catalogue.games
        ]
        if catalogue
        else []
    )
    return Carnet(
        moi=empreinte(login),
        lignes=parties.lire(login),
        ouvertes=ouvertes,
        sauvegardes=[
            (trouvee, mesurer(trouvee, empreintes.get(trouvee.famille))) for trouvee in trouvees
        ],
        catalogue=jeux,
        autres=parties.tous() if noms is not None else None,
        noms=noms,
        nommage=_nommage(login, reperes, noms_sauvegardes),
    )


async def _carnet(
    login: str,
    settings: Settings,
    parties: Parties,
    salons: Salons,
    people: PeopleController | None = None,
    strict: bool = False,
    noms_sauvegardes: tuple[Reperes, NomsSauvegardes] | None = None,
) -> Carnet:
    # Les places ouvertes sont lues ICI, sur la boucle qui les tient, puis
    # passées au fil: il ne touche à rien de ce que la salle modifie. Celles de
    # tout le monde, pour le carnet commun: leurs `id` ne disent rien d'une adresse.
    ouvertes: dict[str, float] = {}
    for _numero, rooms in salons.eveilles():
        ouvertes.update(rooms.tablee.toutes())
    noms = (
        {empreinte(qui): nom for qui, nom in people.connus().items()}
        if people is not None
        else None
    )
    reperes, fichier = noms_sauvegardes or (None, None)
    return await to_thread.run_sync(
        _assembler, login, settings, parties, ouvertes, noms, strict, reperes, fichier
    )


@router.get("/profil", response_model=Profil)
async def read_my_profile(
    caller: CallerDep,
    people: PeopleDep,
    settings: SettingsDep,
    parties: PartiesDep,
    salons: SalonsDep,
) -> Profil:
    """Mon pseudo, depuis quand le carnet me suit, mes jeux et mon temps de jeu."""
    login, display = _qui(caller)
    carnet = await _carnet(login, settings, parties, salons)
    return carnet.profil(people.name_for(login, display))


@router.get("/jeux", response_model=list[JeuProfil])
async def read_my_games(
    caller: CallerDep, settings: SettingsDep, parties: PartiesDep, salons: SalonsDep
) -> list[JeuProfil]:
    """Chaque jeu joué, avec chez qui, et ma sauvegarde quand elle existe."""
    login, _ = _qui(caller)
    return (await _carnet(login, settings, parties, salons)).jeux()


@router.get("/parties", response_model=PageParties)
async def read_my_plays(
    caller: CallerDep,
    people: PeopleDep,
    settings: SettingsDep,
    parties: PartiesDep,
    salons: SalonsDep,
    avant: Annotated[
        str | None,
        Query(
            pattern=r"^[0-9a-f]{16}$",
            description="L'`id` de la dernière partie de la page précédente.",
        ),
    ] = None,
    limite: Annotated[int, Query(ge=1, le=LIMITE_MAX)] = 50,
) -> PageParties:
    """Mes parties, de la plus récente à la plus ancienne, avec qui j'ai joué (D12)."""
    login, _ = _qui(caller)
    carnet = await _carnet(login, settings, parties, salons, people)
    try:
        return carnet.parties(avant, limite)
    except KeyError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="ce curseur ne désigne aucune de tes parties: recharge la liste",
        ) from error


@router.get(
    "/sauvegardes",
    response_model=list[Emplacement],
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "description": "Avec `strict`: le salon ne lit pas la racine des sauvegardes "
            "d'une console de la bibliothèque, ne lit aucune bibliothèque, ou ne liste "
            "pas le dossier d'un jeu. Le détail nomme la console."
        }
    },
)
async def read_my_saves(
    caller: CallerDep,
    settings: SettingsDep,
    parties: PartiesDep,
    salons: SalonsDep,
    people: PeopleDep,
    noms: NomsDep,
    strict: Annotated[
        bool,
        Query(
            description=(
                "Refuser une liste que le salon sait incomplète, plutôt que de taire une "
                "console. La fiche d'un jeu le demande: elle lit « aucune sauvegarde » "
                "comme un fait (ADR D83). Le carnet ne le demande pas: il montre ce "
                "qu'il trouve."
            )
        ),
    ] = False,
    numeros: Annotated[
        bool,
        Query(
            description=(
                "Rendre chaque sauvegarde, du n°1 au n°99. Sans lui, les seules "
                "sauvegardes n°1: une page d'avant le 8 décembre 2026 lit une "
                "sauvegarde par jeu et la reprend par le code 2, donc le n°1 "
                "(contrats.md §3.1)."
            )
        ),
    ] = False,
) -> list[Emplacement]:
    """Mes sauvegardes personnelles, par jeu et par console.

    Celles qui sont à moi parce que j'ai lancé le jeu. Une partie jouée chez
    quelqu'un d'autre s'écrit dans SA sauvegarde, et « tout débloqué » est
    commune: ni l'une ni l'autre n'apparaît ici.
    """
    login, _ = _qui(caller)
    carnet = await _carnet(
        login, settings, parties, salons, strict=strict, noms_sauvegardes=(people.reperes, noms)
    )
    return carnet.emplacements(numeros)


def _refus(statut: int, code: str) -> HTTPException:
    """Un refus que la page traduit en ses mots: un code, jamais une phrase."""
    return HTTPException(status_code=statut, detail={"code": code})


def _sauvegarde_de(
    login: str, settings: Settings, reperes: Reperes, ident: str
) -> tuple[Trouvee, list[Trouvee]] | None:
    """La sauvegarde de CETTE personne qui porte cet identifiant, et ses voisines
    vivantes du même jeu; rien quand aucune ne le porte. Sur un fil."""
    qui = empreinte(login)
    siennes = trouver(login, settings.personal_save_root, racines(settings))
    for une in siennes:
        if reperes.sauvegarde(qui, une.famille, une.jeu, une.numero) == ident:
            voisines = [
                autre
                for autre in siennes
                if (autre.famille, autre.jeu) == (une.famille, une.jeu) and autre != une
            ]
            return une, voisines
    return None


@router.put(
    "/sauvegardes/nom",
    response_model=Emplacement,
    responses={
        status.HTTP_404_NOT_FOUND: {
            "model": RefusDeNom,
            "description": "`inconnue`: aucune de TES sauvegardes ne porte cet `id`.",
        },
        status.HTTP_409_CONFLICT: {
            "model": RefusDeNom,
            "description": "`pris`: une autre de tes sauvegardes vivantes de ce jeu porte ce nom.",
        },
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": RefusDeNom,
            "description": "`trop_long`, `caractere` ou `reserve` (contrats.md §3.9).",
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": RefusDeNom,
            "description": (
                "`fichier_illisible`: le fichier des noms existe et ne se lit pas, et "
                "la route ne le réécrit pas; `ecriture`: il n'a pas pu être écrit."
            ),
        },
    },
)
async def rename_my_save(
    caller: CallerDep,
    settings: SettingsDep,
    parties: PartiesDep,
    salons: SalonsDep,
    people: PeopleDep,
    noms: NomsDep,
    demande: RenommerSauvegarde,
) -> Emplacement:
    """Donne un nom à une de mes sauvegardes, ou lui rend son nom par défaut.

    Dans le carnet seulement (réponse 3 du propriétaire): la salle ne renomme
    pas. Le nom ne part vers aucune autre page ni aucun journal. Rend
    l'entrée de la liste, mise à jour.
    """
    login, _ = _qui(caller)
    trouvee = await to_thread.run_sync(_sauvegarde_de, login, settings, people.reperes, demande.id)
    # Celle d'une autre personne répond comme une qui n'existe pas: la même
    # réponse, pour ne rien laisser deviner.
    if trouvee is None:
        raise _refus(status.HTTP_404_NOT_FOUND, "inconnue")
    une, voisines = trouvee
    try:
        await noms.changer(
            empreinte(login),
            cle_du_nom(une.famille, une.jeu, une.numero),
            demande.nom,
            une.numero,
            nom_par_defaut,
            [cle_du_nom(v.famille, v.jeu, v.numero) for v in voisines],
        )
    except NomRefuse as refus:
        statut = (
            status.HTTP_409_CONFLICT
            if refus.code == "pris"
            else status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        raise _refus(statut, refus.code) from refus
    except FichierIllisible as illisible:
        LOG.warning("renommage refusé, le fichier des noms ne se lit pas: %s", illisible.raison)
        raise _refus(status.HTTP_503_SERVICE_UNAVAILABLE, "fichier_illisible") from illisible
    except OSError as erreur:
        # Ni nom ni chemin: `strerror` dit la panne (disque plein, lecture seule).
        LOG.warning("renommage refusé, le fichier des noms ne s'écrit pas: %s", erreur.strerror)
        raise _refus(status.HTTP_503_SERVICE_UNAVAILABLE, "ecriture") from erreur
    carnet = await _carnet(
        login, settings, parties, salons, noms_sauvegardes=(people.reperes, noms)
    )
    entree = next((e for e in carnet.emplacements() if e.id == demande.id), None)
    if entree is None:
        # Rangée entre le renommage et la relecture: le nom est gardé, mais la
        # sauvegarde n'est plus là pour le montrer.
        raise _refus(status.HTTP_404_NOT_FOUND, "inconnue")
    return entree


#: La page, garnie une fois au démarrage: polices, régie, et le thème rétro
#: avec le paquet du salon (Aïn, ADR D41).
PAGE = retro.garnir(
    (Path(__file__).parent / "profil.html")
    .read_text(encoding="utf-8")
    .replace("/*__POLICES__*/", faces())
    .replace("/*__REGIE__*/", regie())
)


@page.get("/profil", response_class=HTMLResponse, include_in_schema=False)
async def read_profil_page() -> HTMLResponse:
    """Le carnet de jeu. Une page, pas une ressource: hors du contrat OpenAPI.

    Servie à tout le monde: c'est la page qui demande l'identité, par les
    lectures ci-dessus. Sans identité, elle le dit au lieu de montrer un carnet
    vide qui passerait pour celui de quelqu'un qui n'a jamais joué.
    """
    return HTMLResponse(PAGE)
