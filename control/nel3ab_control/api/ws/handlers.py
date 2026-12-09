"""Ce que le salon fait quand une page dit quelque chose.

Chaque geste laisse une ligne dans le journal des séances. Le pourquoi est dans
[`nel3ab_control.journal`]: une soirée dont personne ne garde trace est une
soirée qu'on ne peut pas expliquer le lendemain, et ça s'est produit.

L'inscription se fait ICI plutôt que dans les contrôleurs, parce que c'est ici
qu'on sait à la fois QUI parle, ce qu'il vient de faire, et à quoi la salle
ressemble à cet instant. Un contrôleur ne connaît qu'un tiers de la ligne.
"""

import json
import logging
import stat
from collections.abc import Awaitable, Callable
from contextlib import nullcontext, suppress
from functools import wraps
from pathlib import Path
from time import monotonic
from typing import Any, Protocol

from anyio import to_thread
from socketio.exceptions import ConnectionRefusedError as Refused

from nel3ab_control.api.controllers.people import PeopleController
from nel3ab_control.api.controllers.rooms import RoomController, jeu_joue
from nel3ab_control.api.controllers.salles import SALLES
from nel3ab_control.api.controllers.salons import Salons
from nel3ab_control.api.schemas.error import SeatTaken, WorkerUnreachable
from nel3ab_control.api.schemas.player import NAME_MAX
from nel3ab_control.api.schemas.room import Game, GameGuide
from nel3ab_control.api.ws.server import broadcast, piece, sio
from nel3ab_control.catalogue import freshest
from nel3ab_control.choix import Choix
from nel3ab_control.connection import read_connection
from nel3ab_control.consoles import CONSOLES
from nel3ab_control.identity import caller_of
from nel3ab_control.journal import Journal
from nel3ab_control.parties import Fin
from nel3ab_control.personnes import NUMERO_MAX, dossier_personnel, empreinte
from nel3ab_control.sauvegardes import PLAFOND as PLAFOND_SAUVEGARDES
from nel3ab_control.sauvegardes import (
    DossierIllisible,
    NouvellePartieRefusee,
    dossier_du_jeu,
    numero_de_nouvelle_partie,
    presence,
    racines,
    vivantes,
)
from nel3ab_control.settings import Settings
from nel3ab_control.worker import may_decide

logger = logging.getLogger(__name__)


def _name(value: object) -> str | None:
    """Le même plafond que PUT /me, sans convertir un objet en pseudo."""
    if not isinstance(value, str) or len(value) > NAME_MAX:
        return None
    return value.strip() or None


class Handler(Protocol):
    """Ce qu'un gestionnaire de message est.

    Un protocole plutôt qu'un simple `Callable`, pour une raison précise: le
    garde de cadence range son horodate sous le NOM du gestionnaire, et un
    `Callable` ne promet pas d'en avoir un. Le dire ici fait vérifier par le
    typeur ce qui serait sinon un `getattr` avec une valeur de repli, c'est-à-
    dire une fusion silencieuse de deux quotas le jour où quelqu'un décore
    autre chose qu'une fonction.
    """

    __name__: str

    def __call__(self, sid: str, data: dict[str, Any]) -> Awaitable[object]: ...


def _port(data: dict[str, Any]) -> int | None:
    """Le port d'un message, ou rien. Ce qui arrive d'une page n'est pas un
    nombre parce qu'on l'espère."""
    try:
        port = int(data.get("port", 0))
    except (TypeError, ValueError):
        return None
    return port if 1 <= port <= 4 else None


async def _pour(sid: str) -> tuple[RoomController, PeopleController, Journal, int]:
    """Les contrôleurs de LA salle dont cette socket parle, et son numéro.

    Le numéro est posé à la connexion, depuis ce que la page annonce, et il ne
    bouge plus: une socket appartient à une salle pour toute sa vie. Le relire
    ici à chaque événement plutôt que de le passer de main en main évite qu'un
    gestionnaire oublie de le transmettre et serve la salle 1 à quelqu'un
    d'ailleurs.
    """
    session = await sio.get_session(sid)
    salle = session.get("salle", 1)
    rooms, people, journal = _state(sio.get_environ(sid), salle)
    return rooms, people, journal, salle


def _salle_demandee(auth: dict[str, Any]) -> int:
    """La salle qu'une page annonce en se connectant.

    Un numéro qui n'est pas une salle retombe sur la première: la page le tire
    de son adresse, donc s'en écarter est le signe d'un proxy mal réglé plutôt
    que d'une demande à honorer.
    """
    try:
        salle = int(auth.get("salle", 1))
    except (TypeError, ValueError):
        return 1
    return salle if salle in SALLES else 1


def _state(environ: dict[str, Any], salle: int) -> tuple[RoomController, PeopleController, Journal]:
    """Les contrôleurs, tirés de la portée ASGI que l'application y a mise.

    Par la portée plutôt que par une dépendance, parce qu'un gestionnaire
    Socket.IO n'est pas un point d'entrée FastAPI et n'en a pas. Le couplage que
    ça crée, à la façon dont l'application est montée, est la raison pour
    laquelle le salon a un essai d'intégration contre un vrai serveur plutôt
    qu'un test unitaire avec une fausse session.

    La salle est OBLIGATOIRE. Elle valait 1 par défaut, et la reprise du rôle de
    chef l'oubliait: une page de la salle 2 qui demandait ce rôle agissait sur la
    salle 1 (audit du 20 novembre 2026, `tests/ws/test_two_rooms.py`).
    """
    app = environ["asgi.scope"]["app"]
    return app.state.salons.pour(salle), app.state.people, app.state.journal


def _who(sid: str, session: dict[str, Any]) -> dict[str, Any]:
    """De qui parle la ligne de journal.

    Les trois identifiants et pas un seul, parce qu'ils ne durent pas pareil:

    - la **visite** naît au chargement de la page et survit aux reconnexions,
      donc c'est elle qui recolle une mauvaise connexion en une seule séance;
    - la **socket** change à chaque reconnexion, donc c'est elle qui les compte;
    - le **login** vient du proxy et survit à tout, donc c'est lui qui relie deux
      soirées de la même personne.

    Le `banc` dit que ce n'est pas quelqu'un mais un pilote d'essai. Sans lui, le
    journal se noie dès le premier jour dans mes propres pilotes, qui ouvrent la
    salle des dizaines de fois par soirée et prennent de vraies places.
    """
    return {
        "visite": session.get("visite"),
        "socket": sid,
        "login": session.get("login"),
        "pseudo": session.get("name"),
        "banc": bool(session.get("banc")),
    }


def _joueur(session: dict[str, Any]) -> str | None:
    """L'identité sous laquelle le journal des parties écrit, ou rien.

    Rien pour une page de banc: mes pilotes d'essai prennent de vraies places
    et lancent de vrais jeux, souvent sous ma propre identité. Écrits au journal
    des parties, ils rempliraient mon profil de parties que personne n'a jouées.
    """
    return None if session.get("banc") else session.get("login")


def _room_now(rooms: RoomController, people: PeopleController) -> dict[str, Any]:
    """La salle à cet instant, telle qu'une ligne seule doit pouvoir la raconter.

    Recopiée dans CHAQUE ligne, ce qui est une redondance assumée: ça coûte une
    centaine d'octets et ça évite de rejouer tout le fichier depuis le début pour
    répondre à « qui d'autre était là ». À deux jours de rétention, la place ne
    se discute pas.

    Le jeu vient de ce que le worker a dit la dernière fois, sans l'appeler: une
    trace ne doit pas ajouter un aller-retour réseau au chemin d'un joueur.
    """
    return {
        "jeu": rooms.known_game(),
        # La console du jeu: la boîte noire y lit le plafond d'une console dont
        # les jeux tournent sous 60 images par seconde (la PS3 à 30 le 2 décembre
        # 2026, la PS2 à 50 le 3).
        "console": rooms.known_console(),
        "présents": len(people.present()),
        "places": {
            str(seat.port): seat.player for seat in rooms.seats() if seat.player is not None
        },
    }


#: Ce qu'un relevé du navigateur a le droit de peser, en octets une fois remis
#: en JSON.
#:
#: Deux kilo-octets. Un vrai relevé en fait trois cents; le facteur six laisse
#: la place à des champs futurs sans laisser la place à autre chose. Sans cette
#: borne, une page — la nôtre modifiée, ou celle de quelqu'un d'autre sur le
#: réseau — peut faire grossir le journal aussi vite qu'elle sait écrire, et le
#: balayage de deux jours n'y peut rien puisqu'il est journalier.
VITALS_MAX = 2048

#: Ce que l'APPAREIL dit à l'arrivée a le droit de peser, même mesure.
#:
#: 512. Un téléphone Android en écrit environ 250 (essai `device.test.ts`, le
#: 14 septembre 2026), un identifiant de navigateur étant coupé à 160 caractères
#: par la page. Il n'est écrit qu'une fois par socket, sur la ligne `arrivée`.
DEVICE_MAX = 512

#: Ce qu'un SIGNALEMENT a le droit de peser, en octets.
#:
#: Seize kilo-octets, huit fois la borne d'un relevé, parce qu'un signalement
#: emporte les deux dernières minutes à la seconde. Une trace pleine en fait
#: environ trois; le reste est de la marge pour des colonnes futures.
#:
#: Deux bornes et pas une seule: un relevé arrive six fois par minute et par
#: personne, un signalement demande un clic. Leur donner la même borne
#: reviendrait à autoriser le débit du premier à la taille du second.
COMPLAINT_MAX = 16_384

#: Le temps minimum entre deux relevés d'une même page, en secondes.
#:
#: La page en envoie un toutes les dix secondes. Cinq laisse de la marge à un
#: minuteur de navigateur, qui n'arrive jamais à l'heure, sans laisser la place à
#: autre chose.
#:
#: Ce n'est pas de la prudence: mesuré le 17 août 2026, une seule page émettant
#: en boucle a fait écrire **22,6 Mo en trente secondes**, soit 2,7 Go par heure.
#: La taille d'un relevé était bornée, son DÉBIT ne l'était pas, et le balayage
#: de deux jours n'y peut rien puisqu'il efface des journées entières. Un disque
#: plein sur cette machine emporte les parties en cours avec le journal.
VITALS_EVERY = 5.0

#: Et entre deux signalements. Vingt secondes.
#:
#: Le bouton se désarme déjà trois secondes pour éviter le double clic, mais ça
#: vit dans la page, donc ça ne protège rien: ce qui compte est ce que le serveur
#: accepte. Un signalement pèse jusqu'à seize kilo-octets.
COMPLAINT_EVERY = 20.0

#: Ce qu'une page a le droit de dire sur la qualité, et à quel rythme.
#:
#: Trois mots et cinq secondes PAR MOT. La page ne propose le format réduit
#: qu'après deux mauvaises fenêtres, soit vingt secondes au plus tôt; ce garde
#: est là pour qu'une page modifiée ne puisse pas écrire une ligne par image.
#:
#: Par mot depuis le 22 novembre 2026. « proposé » part quand la proposition
#: s'AFFICHE, sur l'image, téléphone compris; quelqu'un qui répond en moins de
#: cinq secondes perdait son « refusé » ou son « accepté », et le journal lisait
#: une proposition ignorée. Le débit reste borné: trois lignes par cinq secondes
#: au plus, quatre clés au plus dans la session.
QUALITY_EVERY = 5.0
QUALITY_WORDS = ("proposé", "accepté", "refusé")


def _mot_de_qualite(data: object) -> str:
    """Le mot qui découpe la cadence de `qualite`, dans un ensemble fini."""
    quoi = data.get("quoi") if isinstance(data, dict) else None
    return quoi if isinstance(quoi, str) and quoi in QUALITY_WORDS else "autre"


#: Ce qu'une page a le droit de dire de sa sourdine, et à quel rythme.
#:
#: Deux mots et une seconde. La page n'envoie un changement qu'après deux
#: secondes de volume stable, donc une seconde ne perd jamais un vrai geste; le
#: garde borne ce qu'une page modifiée pourrait écrire.
SOUND_EVERY = 1.0
SOUND_WORDS = ("coupé", "remis")

#: Le temps minimum entre deux messages de salle d'une même page, en secondes.
#:
#: Prendre une manette, la demander, répondre, changer de pseudo: tous des gestes
#: humains, tous rares. Une demi-seconde ne gêne personne et borne ce qu'une page
#: peut faire faire au salon.
#:
#: Et ce qu'elle fait faire n'est pas petit. Mesuré le 19 août 2026 sur le journal
#: du 18: un `seat` écrit 277 octets, appelle `GET /roms` sur le worker, et
#: diffuse l'état de la salle à toutes les pages connectées. Un message reçu
#: coûtait donc une écriture disque, une requête réseau, et autant de messages
#: sortants qu'il y a de monde. Le premier audit avait borné le débit des
#: relevés; il avait borné une charge utile plutôt qu'une classe, et ces
#: quatre-là étaient restés dehors.
ROOM_EVERY = 0.5


def not_too_often(
    gap: float, par: Callable[[object], str] | None = None
) -> Callable[[Handler], Handler]:
    """Refuse un message qui arrive trop tôt après le précédent accepté.

    Un décorateur plutôt qu'un appel dans chaque corps, parce que c'est
    exactement l'oubli qu'on répare: l'appel existait, il était juste absent de
    quatre gestionnaires sur six.

    La cadence est retenue par NOM d'événement, donc prendre une manette ne
    consomme pas le droit de changer de pseudo. Sur le temps monotone, comme le
    reste: régler l'horloge de la machine ne doit ni ouvrir les vannes ni
    bloquer quelqu'un pour une heure.

    Le comptage se fait AVANT que le gestionnaire regarde la charge utile. Un
    message mal formé consomme donc le tour de celui qui l'envoie, ce qui est le
    bon sens: ça coûte à l'émetteur plutôt qu'au salon.

    `par` découpe la cadence d'un même événement, par exemple par mot: voir
    `qualite`. Sa valeur entre dans la clé, donc elle doit rester dans un
    ensemble fini, sans quoi la session grossirait d'une clé par message.
    """

    def wrap(handler: Handler) -> Handler:
        base = f"last_{handler.__name__}"

        @wraps(handler)
        async def guarded(sid: str, data: object = None) -> object:
            key = base if par is None else f"{base}_{par(data)}"
            session = await sio.get_session(sid)
            now = monotonic()
            previous = session.get(key)
            if too_soon(previous, now, gap):
                return {
                    "ok": False,
                    "error": "Demande trop rapprochée. Réessaie dans un instant.",
                    # Combien de secondes avant le prochain message accepté, pour
                    # que la page dise « dans 8 s » plutôt que « plus tard » (D20).
                    "reste_s": round(max(0.0, gap - (now - previous)), 1),
                }
            await sio.save_session(sid, {**session, key: now})
            # Une liste vide devenait {}, donc pouvait rendre une manette.
            # Refuser après le quota évite aussi de rendre les erreurs gratuites.
            if not isinstance(data, dict):
                return {"ok": False, "error": "Message invalide."}
            return await handler(sid, data)

        return guarded

    return wrap


def too_soon(previous: float | None, now: float, gap: float) -> bool:
    """Vrai quand ce message arrive trop tôt après le précédent accepté.

    Sur le temps MONOTONE, comme les demandes de manette: régler l'horloge de la
    machine ne doit ni ouvrir les vannes ni bloquer quelqu'un pour une heure.

    `None` veut dire « le premier », et un premier n'est jamais trop tôt: une
    page qui vient d'arriver doit pouvoir parler tout de suite, sinon on perd la
    fenêtre où les problèmes de connexion se voient le mieux.
    """
    return previous is not None and (now - previous) < gap


@sio.event
async def connect(sid: str, environ: dict[str, Any], auth: object) -> None:
    """Une page arrive, et le proxy dit déjà qui c'est.

    L'identité vient de la MONTÉE EN GRADE de la WebSocket, où Tailscale écrit le
    même en-tête que sur une requête ordinaire (vérifié le 16 août 2026). Il n'y
    a donc pas de jeton à faire circuler entre une route et une socket, ce qui
    est une pièce de moins à se faire voler.

    Sans proxy devant, on retombe sur le prénom que la page envoie: c'est du
    développement local, où il n'y a personne à usurper.
    """
    if auth is None:
        auth = {}
    if not isinstance(auth, dict):
        raise Refused("les informations de connexion doivent être un objet")
    salle = _salle_demandee(auth)
    rooms, people, journal = _state(environ, salle)
    caller = await caller_of(environ["asgi.scope"])
    login = caller[0] if caller else None
    name = people.name_for(login, caller[1]) if caller else _name(auth.get("name", "quelqu'un"))
    if name is None:
        raise Refused(f"le pseudo doit contenir de 1 à {NAME_MAX} caractères")
    # L'instant d'arrivée est MONOTONE et pas une heure: il ne sert qu'à mesurer
    # une durée au départ, et régler l'horloge de la machine ne doit pas donner
    # une séance de moins l'infini.
    session = {
        "name": name,
        "login": login,
        "visite": str((auth or {}).get("visite") or "")[:16] or None,
        "banc": bool((auth or {}).get("banc")),
        # « manette » n'est plus lu : le mode « manette seule » est retiré
        # depuis le 27 novembre 2026, et un onglet d'avant qui l'envoie encore
        # reçoit l'image comme les autres.
        # L'appareil, gardé pour la ligne d'arrivée seulement. Un appareil qui n'a pas
        # la forme ou la taille d'un appareil est laissé de côté sans refuser la page:
        # jouer ne dépend pas de ce que le journal sait de la machine.
        "appareil": _measured((auth or {}).get("appareil"), DEVICE_MAX),
        "since": monotonic(),
        #: La salle de cette socket, pour toute sa vie. Voir `_pour`.
        "salle": salle,
    }
    admitted = False
    try:
        await sio.save_session(sid, session)
        people.arrived(sid, login, name, salle)
        await sio.enter_room(sid, piece(salle))
        journal.write(
            "arrivée",
            **_who(sid, session),
            salle=_room_now(rooms, people),
            **({"appareil": session["appareil"]} if session["appareil"] else {}),
        )
        await broadcast(rooms, people, journal, bool(session.get("banc")))
        admitted = True
    except Exception as error:
        # Socket.IO ne nettoie sa propre connexion que pour ce refus nommé.
        # La trace technique reste ici ; le client ne reçoit aucun détail local.
        logger.exception("connexion au salon abandonnée", extra={"sid": sid})
        raise Refused("le salon ne peut pas encore accueillir cette connexion") from error
    finally:
        # Couvre aussi l'annulation pendant l'attente du worker. Une présence
        # ajoutée avant CONNECT ne doit jamais survivre à son échec.
        if not admitted:
            people.left(sid)
            rooms.release(sid, Fin.DECONNECTEE)
            await sio.leave_room(sid, piece(salle))


@sio.event
@not_too_often(ROOM_EVERY)
async def seat(sid: str, data: dict[str, Any]) -> None:
    """Une page dit quelle manette le worker lui a donnée.

    Trois lectures possibles de ce qui arrive, et elles ne se confondent pas:
    une place absente veut dire « je rends la mienne », une place valide veut
    dire « je prends celle-là », et n'importe quoi d'autre ne veut rien dire.

    Ce troisième cas manquait. `int(port)` était appelé sans borne, alors que
    `ask` et `answer` passaient déjà par `_port`, et un objet à la place d'un
    nombre levait une `TypeError` que personne ne rattrapait.
    """
    session = await sio.get_session(sid)
    rooms, people, journal, _salle = await _pour(sid)
    receipt = data.get("claim")
    if receipt is not None and (not isinstance(receipt, str) or len(receipt) > 53):
        return
    if data.get("port") is None:
        port = None
        if not rooms.watch(sid, login=_joueur(session), pseudo=session["name"]):
            return
    else:
        port = _port(data)
        if port is None:
            return
        if rooms.announced(sid, port, receipt):
            return
        await rooms.synchronise()
        # Le jeu qui tourne MAINTENANT, avant que la place ne commence au
        # journal des parties. Après un lancement, le worker redémarre et la
        # page revient avec un nouveau reçu: sans cette lecture, sa place
        # commençait sur le jeu d'avant, puis se coupait à la diffusion
        # suivante, et le jeu d'avant gagnait une partie d'une seconde.
        with suppress(WorkerUnreachable):
            await rooms.library()
        # Rendre d'abord ce que des sockets mortes tiennent encore.
        #
        # Une page qui recharge ouvre sa nouvelle socket AVANT que l'ancienne
        # soit déclarée partie, alors que le worker a déjà réattribué le port:
        # il ne compte que les tuyaux vivants. Sans ce balayage, la nouvelle
        # annonce tombait sur une place tenue par un fantôme.
        rooms.forget_absent(people.live())
        try:
            rooms.claim(port, sid, session["name"], receipt, login=_joueur(session))
        except SeatTaken:
            # Refusée, mais la salle est prévenue QUAND MÊME.
            #
            # L'exception traversait le gestionnaire sans que personne ne la
            # rattrape: ni le journal ni la diffusion ne tournaient, donc les
            # autres pages restaient sur l'affichage d'avant et le refus était
            # invisible. Une place refusée est un fait à montrer, pas une panne.
            journal.write(
                "place refusée",
                **_who(sid, session),
                place=port,
                raison="attribution absente" if receipt is None else "attribution non confirmée",
                salle=_room_now(rooms, people),
            )
            await broadcast(rooms, people, journal, bool(session.get("banc")))
            return
    journal.write(
        "place",
        **_who(sid, session),
        place=port,
        salle=_room_now(rooms, people),
    )
    await broadcast(rooms, people, journal, bool(session.get("banc")))


@sio.event
@not_too_often(ROOM_EVERY)
async def ask(sid: str, data: dict[str, Any]) -> None:
    """Quelqu'un demande la manette d'un autre.

    Une demande et pas une prise: le porteur est en train de jouer, et la lui
    arracher est le geste que cette salle ne doit pas rendre facile. Le serveur
    sait qui tient quoi, donc la page n'envoie qu'un numéro de port; elle n'a
    jamais à savoir comment adresser une autre page.
    """
    rooms, people, journal, _salle = await _pour(sid)
    port = _port(data)
    if port is None:
        return
    holder = rooms.holder_of(port)
    if holder is None or holder == sid:
        return
    session = await sio.get_session(sid)
    rooms.asked(port, sid)
    journal.write("demande", **_who(sid, session), place=port, salle=_room_now(rooms, people))
    await sio.emit("asked", {"from": session["name"], "port": port}, to=holder)


@sio.event
@not_too_often(ROOM_EVERY)
async def answer(sid: str, data: dict[str, Any]) -> None:
    """Le porteur accepte ou refuse.

    En acceptant, il libère la place ICI aussi: sans ça, la salle continuerait
    de l'afficher à son nom pendant que l'autre s'y branche, et les deux pages
    se contrediraient le temps d'un aller-retour.
    """
    rooms, people, journal, _salle = await _pour(sid)
    port = _port(data)
    if port is None:
        return
    # Seul le PORTEUR répond. Sans cette ligne, n'importe qui — y compris celui
    # qui demande — pouvait envoyer « oui » à sa propre demande et libérer la
    # place de quelqu'un en train de jouer: exactement la prise que « demander
    # au lieu de prendre » existe pour empêcher. Trouvé par l'audit du
    # 2026-09-05. Vérifié AVANT de consommer la demande, sinon un faux « oui »
    # l'effacerait et le vrai porteur n'aurait plus rien à quoi répondre.
    if rooms.holder_of(port) != sid:
        return
    asker = rooms.take_ask(port)
    if asker is None:
        return
    session = await sio.get_session(sid)
    agreed = bool(data.get("ok"))
    if agreed:
        rooms.free(port)
    journal.write(
        "réponse",
        **_who(sid, session),
        place=port,
        accordé=agreed,
        salle=_room_now(rooms, people),
    )
    await sio.emit("answered", {"ok": agreed, "port": port, "from": session["name"]}, to=asker)
    await broadcast(rooms, people, journal, bool(session.get("banc")))


@sio.event
@not_too_often(ROOM_EVERY)
async def rename(sid: str, data: dict[str, Any]) -> None:
    """Quelqu'un change de pseudo, et la salle le voit tout de suite.

    Le changement est écrit par la route `PUT /api/me`, qui est la seule à savoir
    l'enregistrer. Ce message-ci ne fait que rafraîchir la session ouverte et
    prévenir les autres: sans lui, une salle continuerait d'afficher l'ancien
    pseudo jusqu'à la prochaine reconnexion.
    """
    session = await sio.get_session(sid)
    _, people, journal, salle = await _pour(sid)
    now = people.name_for(session["login"]) if session["login"] else _name(data.get("name"))
    if now is None:
        return
    environ = sio.get_environ(sid)
    touched = {salle}
    # Toutes les sockets de la personne, et pas seulement celle qui annonce: voir
    # `PeopleController.renamed`. Y compris quand CETTE socket avait déjà le bon
    # nom, puisque c'est justement le cas d'un onglet ouvert après le changement.
    for other, (ou, was) in people.renamed(sid, now).items():
        try:
            other_session = {**await sio.get_session(other), "name": now}
        except KeyError:
            # Partie pendant une attente de cette boucle: `disconnect` range sa
            # présence et sa place, il n'y a plus rien à renommer.
            continue
        # La place suit son occupant: elle est retenue sous un nom, et un nom qui
        # change sans que la place suive laisse une manette au nom d'un fantôme.
        other_rooms = _state(environ, ou)[0]
        other_rooms.rename(other, now)
        await sio.save_session(other, other_session)
        # Après la mise à jour, pour que la ligne porte le nom d'ARRIVÉE de la
        # suite du journal plutôt que celui qu'on vient d'abandonner: c'est ce
        # nom-là qu'on cherchera dans les lignes suivantes.
        journal.write(
            "pseudo", **_who(other, other_session), avant=was, salle=_room_now(other_rooms, people)
        )
        touched.add(ou)
    for ou in sorted(touched):
        await broadcast(_state(environ, ou)[0], people, journal, bool(session.get("banc")))


def _measured(data: object, ceiling: int = VITALS_MAX) -> dict[str, Any] | None:
    """Un relevé, ou rien s'il n'a pas la tête d'un relevé.

    Ce qui arrive d'une page n'est pas un relevé parce qu'on l'espère. On garde
    la forme plutôt que chaque champ: la liste des mesures va bouger souvent, et
    un contrôle champ par champ ici deviendrait une deuxième définition à tenir
    d'accord avec celle de la page.

    Ce qu'on vérifie est donc ce qui protège le FICHIER, pas ce qui décrit une
    bonne mesure: que ce soit un objet, et qu'il tienne dans sa borne.

    Ce qu'on ne vérifie PAS, parce que la structure s'en charge: le relevé est
    rangé sous sa propre clé plutôt que fondu dans la ligne. Une page qui
    enverrait un champ `login` ne peut donc pas se réécrire une identité, et le
    gestionnaire ne peut pas tomber sur un argument en double. C'est une
    contrainte de forme plutôt qu'un contrôle, donc elle ne s'oublie pas.
    """
    if not isinstance(data, dict):
        return None
    return data if len(json.dumps(data, ensure_ascii=False)) <= ceiling else None


@sio.event
@not_too_often(VITALS_EVERY)
async def mesures(sid: str, data: dict[str, Any]) -> None:
    """Ce que ce navigateur voit, toutes les dix secondes.

    Le salon ne fait que l'écrire. Il n'en tire aucune conclusion et n'agit sur
    rien: décider quoi que ce soit à partir d'un chiffre qu'une page envoie
    donnerait à cette page le pouvoir de changer la salle en mentant.

    Aucune diffusion non plus. Les autres n'ont pas à savoir que la liaison de
    quelqu'un est mauvaise, et une diffusion toutes les dix secondes par personne
    serait un trafic ajouté à une salle qui va déjà mal.
    """
    kept = _measured(data)
    if kept is None:
        return
    session = await sio.get_session(sid)
    rooms, people, journal, salle = await _pour(sid)
    # Le numéro de la salle, pour la boîte noire: c'est lui qui dit quel émulateur
    # profiler quand la cadence de ces pages chute et que plusieurs salles tournent.
    journal.write(
        "mesures",
        **_who(sid, session),
        vu=kept,
        salle={**_room_now(rooms, people), "numéro": salle},
    )


@sio.event
@not_too_often(COMPLAINT_EVERY)
async def plainte(sid: str, data: dict[str, Any]) -> dict[str, Any]:
    """« Ça saccade, maintenant. »

    Le repère qui manquait le plus. Une plainte arrive le lendemain avec une
    heure approximative, et il a fallu deux fois demander une capture d'écran à
    quelqu'un qui jouait pour savoir ce qui se passait chez lui.

    Écrit comme un relevé, mais sous un autre nom pour que `just sessions` puisse
    le mettre en évidence: c'est la ligne autour de laquelle on lira les autres.

    Il emporte en plus les deux dernières minutes à la seconde, ce que les
    relevés ordinaires ne portent pas. La question devant un signalement est
    toujours « et juste avant, ça allait ? », et le relevé de dix secondes y
    répond trop grossièrement: trois secondes qui rament au milieu de sept qui
    vont bien s'y lisent comme une fenêtre à peine moins bonne.
    """
    kept = _measured(data, COMPLAINT_MAX)
    if kept is None:
        return {"ok": False, "error": "Le relevé est trop volumineux."}
    session = await sio.get_session(sid)
    rooms, people, journal, _salle = await _pour(sid)
    scope = sio.get_environ(sid)["asgi.scope"]
    peer = scope.get("client")
    connection = await read_connection(peer[0] if peer else "")
    lost = journal.dropped
    journal.write(
        "plainte",
        **_who(sid, session),
        vu=kept,
        lien=connection.kind,
        salle=_room_now(rooms, people),
    )
    return {
        "ok": journal.dropped == lost,
        "error": "Le journal n'a pas pu enregistrer le signalement.",
    }


#: Ce qu'un signalement peut dire de son motif. Une liste fermée, comme
#: `QUALITY_WORDS`: une page ne choisit pas le texte du journal.
COMPLAINT_WORDS = ("image", "son", "manette", "autre")


@sio.event
@not_too_often(COMPLAINT_EVERY)
async def plainte_quoi(sid: str, data: dict[str, Any]) -> dict[str, Any]:
    """Le motif d'un signalement: l'image, le son, la manette ou autre chose (D20).

    À part de `plainte`, qui emporte deux minutes de relevés: le motif est un
    mot, et il se lit à côté de la trace dans `just sessions`. Même cadence,
    tenue à part, pour que le motif ne consomme pas le droit de signaler.
    """
    quoi = data.get("quoi")
    if quoi not in COMPLAINT_WORDS:
        return {"ok": False, "error": "Ce motif n'en est pas un."}
    session = await sio.get_session(sid)
    rooms, people, journal, _salle = await _pour(sid)
    lost = journal.dropped
    # `motif` et pas `quoi`: le journal prend déjà `quoi` comme nom d'événement.
    journal.write("plainte_quoi", **_who(sid, session), motif=quoi, salle=_room_now(rooms, people))
    return {"ok": journal.dropped == lost}


@sio.event
@not_too_often(QUALITY_EVERY, par=_mot_de_qualite)
async def qualite(sid: str, data: dict[str, Any]) -> None:
    """« La page a proposé le format réduit », « on l'a pris », « on l'a refusé ».

    Le format EFFECTIF est déjà dans chaque relevé (`demi`). Ce qui manquait est la
    PROPOSITION: le 16 septembre 2026, un joueur a joué quinze minutes sur une
    liaison effondrée, et rien ne disait si sa page lui avait proposé quoi que ce
    soit. Sans cette ligne, on ne peut pas savoir si la fonction sert à quelqu'un.

    Trois mots connus, et rien d'autre: une page ne choisit pas le texte du journal.
    """
    quoi = data.get("quoi") if isinstance(data, dict) else None
    if quoi not in QUALITY_WORDS:
        return
    session = await sio.get_session(sid)
    rooms, people, journal, _salle = await _pour(sid)
    # `choix` et pas `quoi`: le journal prend déjà `quoi` comme nom d'événement, et
    # deux valeurs pour le même paramètre ne passent pas.
    journal.write("qualité", **_who(sid, session), choix=quoi, salle=_room_now(rooms, people))


@sio.event
@not_too_often(SOUND_EVERY)
async def son(sid: str, data: dict[str, Any]) -> None:
    """« Le son de cette page vient d'être coupé », ou « remis ».

    Depuis le 23 septembre 2026, la sourdine ferme la socket du son: une page à
    volume nul ne reçoit plus 1,5 Mbit/s. Le relevé de dix secondes le montre à
    dix secondes près, et le worker ne sait pas à qui appartient une socket.
    Cette ligne dit qui et quand, pour comparer une même liaison avec et sans le
    son (proposition d'amendement de D10, `just soiree`).
    """
    quoi = data.get("quoi") if isinstance(data, dict) else None
    if quoi not in SOUND_WORDS:
        return
    session = await sio.get_session(sid)
    rooms, people, journal, _salle = await _pour(sid)
    journal.write("son", **_who(sid, session), etat=quoi, salle=_room_now(rooms, people))


def _mot_du_menu(data: object) -> str:
    """Ce qui découpe la cadence de `menu`: ouvrir et refermer ont chacun la leur."""
    ouvert = data.get("ouvert") if isinstance(data, dict) else None
    if ouvert is True:
        return "ouvert"
    return "ferme" if ouvert is False else "autre"


@sio.event
@not_too_often(ROOM_EVERY, par=_mot_du_menu)
async def menu(sid: str, data: dict[str, Any]) -> dict[str, Any]:
    """« J'ai ouvert mon menu », ou « je l'ai refermé » (D15).

    Les autres pages le lisent sur la place de cette personne (`Person.au_menu`).
    La cadence est tenue PAR MOT, comme `qualite`: ouvrir puis refermer dans la
    même demi-seconde garderait sinon la marque « au menu » sur quelqu'un qui
    est revenu au jeu. Un booléen et rien d'autre; aucune ligne de journal, un
    menu ouvert n'est pas un fait de la soirée.
    """
    ouvert = data.get("ouvert")
    if type(ouvert) is not bool:
        return {"ok": False, "error": "Message invalide."}
    rooms, people, journal, _salle = await _pour(sid)
    session = await sio.get_session(sid)
    if rooms.menu(sid, ouvert):
        await broadcast(rooms, people, journal, bool(session.get("banc")))
    return {"ok": True}


@sio.event
async def disconnect(sid: str) -> None:
    """Une page part. SES manettes retournent à la salle, pas celles du même nom
    sur une autre machine."""
    rooms, people, journal, _salle = await _pour(sid)
    session = await sio.get_session(sid)
    people.left(sid)
    rooms.release(sid, Fin.DECONNECTEE)
    journal.write(
        "départ",
        **_who(sid, session),
        # Combien de temps la socket a tenu. Court et répété est la signature
        # d'une mauvaise connexion; c'est le chiffre qui distingue « il est
        # parti » de « il a été déconnecté onze fois ».
        secondes=round(monotonic() - float(session.get("since") or monotonic()), 1),
        salle=_room_now(rooms, people),
    )
    await broadcast(rooms, people, journal, bool(session.get("banc")))


#: Les TROIS emplacements de sauvegarde, nommés comme la page les nomme.
#:
#: Ils étaient deux, et la page en proposait trois depuis le 12 septembre 2026.
#: La préparation acceptait pourtant l'emplacement 2, puis l'annonce indexait
#: cette liste: lancer « ta sauvegarde » levait une `IndexError` APRÈS que le
#: worker avait pris l'ordre. La partie démarrait, l'appel de la page expirait,
#: et personne d'autre ne recevait l'écran de chargement — les dix secondes de
#: noir que cette annonce existe précisément pour éviter. Mesuré le 13 septembre
#: 2026 par l'essai `test_lancer_sur_sa_propre_sauvegarde_annonce_le_bon_emplacement`.
#:
#: Un deuxième exemplaire de deux chaînes, et il est assumé: l'alternative serait
#: de laisser la page envoyer le texte à afficher, donc de laisser n'importe quel
#: navigateur écrire ce qu'il veut sur l'écran des autres. Ici, une page n'envoie
#: qu'un code, et c'est le serveur qui parle.
#:
#: Les deux exemplaires ne peuvent pas diverger en silence: un essai lit
#: `front/src/lib/saves.ts` et compare, parce que deux libellés qui se
#: contredisent donneraient à celui qui lance et à ceux qui regardent deux
#: versions différentes du même écran.
SAVES = ("nouvelle partie", "tout débloqué", "ma sauvegarde")


#: Les voyelles qui font élider « de ».
VOYELLES = "aeiouàâäéèêëîïôöùûüœæ"


def de(nom: str) -> str:
    """« de Bo », « d'Ami »: la même élision que `front/src/lib/mots.ts`.

    Devant une voyelle; devant un « y » seulement suivi d'une consonne
    (« d'Yves », « de Yassine »); jamais devant un « h », dont le salon ne sait
    pas s'il est muet. Les deux côtés lisent la même table d'exemples,
    `front/src/test/elisions.json`.
    """
    premiere = nom[:1].lower()
    seconde = nom[1:2].lower()
    # `"" in "aeiou"` est vrai en Python: chaque lettre est testée non vide.
    voyelle = premiere != "" and premiere in VOYELLES
    y = premiere == "y" and seconde != "" and seconde not in VOYELLES + "y"
    return f"d'{nom}" if voyelle or y else f"de {nom}"


#: Les deux refus d'une reprise sans sauvegarde (ADR D83). La page les affiche
#: tels quels, dans le bloc du menu ou au-dessus de l'écran éteint: une page
#: d'avant le 7 décembre 2026 proposait « ma sauvegarde » à toute identité.
REPRISE_SANS_SAUVEGARDE = (
    f"Tu n'as pas encore de sauvegarde de ce jeu. Choisis « {SAVES[0]} » : elle la commence."
)
REPRISE_SANS_COMPTE = (
    f"Sans compte reconnu, tu n'as pas de sauvegarde à toi. Choisis « {SAVES[0]} »."
)


#: Les refus des sauvegardes numérotées (contrats.md §5.4, 8 décembre 2026).
#: La page les montre tels quels, comme ceux de D83.
#:
#: La reprise d'une sauvegarde n°2 à 99 qui n'est plus là: rangée à la main
#: depuis que la page a lu sa liste.
REPRISE_INTROUVABLE = "Cette sauvegarde n'est plus là. Rouvre le menu pour revoir tes sauvegardes."
#: « nouvelle partie » quand la personne a déjà `PLAFOND` sauvegardes vivantes de ce
#: jeu (réponse 5 du propriétaire, dès la première étape).
PLAFOND = f"Tu as déjà {PLAFOND_SAUVEGARDES} sauvegardes de ce jeu. Reprends-en une."
#: « nouvelle partie » quand le jeu a déjà reçu ses 99 numéros: un numéro ne sert
#: qu'une fois.
NUMEROS_EPUISES = (
    f"Ce jeu a déjà reçu {NUMERO_MAX} sauvegardes à ton nom : « {SAVES[0]} » ne peut "
    "plus en commencer."
)
#: « nouvelle partie » quand le salon ne compose pas le dossier du jeu (la
#: lecture « inconnue » de D83). Il n'envoie jamais `0` à la place: pour une
#: personne qui a un n°1, le worker le rangerait dans `history`.
DOSSIER_INCONNU = (
    "Le salon ne retrouve pas tes sauvegardes de ce jeu pour l'instant : "
    f"« {SAVES[0]} » attend. Réessaie dans un instant."
)
#: La même personne joue déjà ce jeu, sur une de ses sauvegardes, dans une autre
#: salle (réponse 7 du propriétaire, question 2 de contrats.md). Le verrou du
#: worker reste la règle; le salon en dit la raison plus tôt.
DEJA_EN_JEU = (
    "Tu joues déjà à ce jeu dans la salle {n}. Une seule de tes sauvegardes d'un jeu "
    "tourne à la fois."
)
#: Le refus de chaque raison de `sauvegardes.NouvellePartieRefusee`.
REFUS_NOUVELLE = {
    "dossier_inconnu": DOSSIER_INCONNU,
    "plafond": PLAFOND,
    "numeros_epuises": NUMEROS_EPUISES,
}


def _titre(settings: Settings, console: str, cle: str | None) -> str | None:
    """L'identifiant du titre d'un jeu d'adaptateur, lu au catalogue le plus frais.

    Par sa clé ET sa console (`test_le_titre_de_la_reprise_vient_de_la_console_du_jeu`).
    Rien pour Dolphin, qui range ses sauvegardes par la clé. Sur un fil.
    """
    decrite = CONSOLES.console(console)
    if decrite is None or decrite.config_env is None or not cle:
        return None
    catalogue = freshest(settings.salles_dir)
    return next(
        (
            jeu.title_id
            for jeu in (catalogue.games if catalogue else [])
            if jeu.key == cle and jeu.console == console
        ),
        None,
    )


def dossier_de(settings: Settings, console: str, cle: str | None) -> Path | None:
    """Le dossier du jeu où le worker rangera les sauvegardes, ou rien. Sur un fil."""
    return dossier_du_jeu(
        console,
        cle,
        _titre(settings, console, cle),
        settings.personal_save_root,
        racines(settings),
    )


async def reprise_refusee(
    settings: Settings, login: str | None, game: Game, numero: int = 1
) -> str | None:
    """Pourquoi « ma sauvegarde » n°`numero` ne peut pas partir pour ce jeu, ou rien.

    Le worker, lui, ne refuse pas le n°1: sur le code 2 sans dossier, il en crée
    un vide (`personal::begin`), et sans identité il joue la partie neuve
    commune. Dans les deux cas, la personne croit reprendre et repart de zéro.
    Un n°2 à 99 absent, il le refuse, et la salle reste sur son menu sans rien
    dire (contrats.md §2.5): le salon en dit la raison avant.

    La lecture suit le chemin que le worker composera (`sauvegardes.presence`):
    deux `lstat`, plus le catalogue le plus frais pour le titre d'une console
    d'adaptateur. Pas `trouver` ni le carnet, qui parcourent chaque jeu et
    mesurent chaque partie. Une lecture « inconnue » (jeu sans clé, titre
    absent du catalogue, console sans racine) LAISSE PASSER: le salon ne
    refuse pas une reprise qu'il ne sait pas juger, et le worker garde son
    comportement d'avant.
    """
    if not login:
        return REPRISE_SANS_COMPTE

    def lire() -> str:
        return presence(
            login,
            game.console,
            game.key,
            _titre(settings, game.console, game.key),
            settings.personal_save_root,
            racines(settings),
            numero=numero,
        )

    trouvee = await to_thread.run_sync(lire)
    if trouvee != "absente":
        return None
    return REPRISE_SANS_SAUVEGARDE if numero == 1 else REPRISE_INTROUVABLE


def _salons(sid: str) -> Salons:
    """Le registre des salles, pour ce qui les regarde toutes: le verrou d'une
    personne, et ce qu'elle joue dans les autres salles."""
    return sio.get_environ(sid)["asgi.scope"]["app"].state.salons


async def deja_en_jeu(
    salons: Salons, salle: int, settings: Settings, login: str, jeu: Path
) -> int | None:
    """La salle où cette personne joue déjà ce dossier de jeu, sur une de SES sauvegardes.

    Lue dans le lancement qui tient, ou va tenir, chaque AUTRE salle éveillée
    (`Tablee.lancement_actif`), comparé par dossier de jeu et non par clé: deux
    disques GameCube et Wii qui se nettoient pareil sont un même jeu pour le
    worker, et le même titre Switch en deux formats aussi. Relancer dans la
    même salle n'est pas « déjà »: le worker de la salle repart et rend son
    verrou. Une partie sur « tout débloqué », ou sur la sauvegarde de quelqu'un
    d'autre, ne prend pas le verrou de la personne: elle ne compte pas.

    La personne est celle dont le worker écrit la sauvegarde
    (`Lancement.personne`), et non celle du journal des parties: une page de
    banc lance sous l'identité du proxy sans rien y écrire, et le worker en
    prend pourtant le verrou (labo Switch du 8 décembre 2026, constat 1).

    Si le salon a perdu ce lancement, le fichier du verrou identifie la
    sauvegarde à demander aux workers sur leur port privé. Un fichier laissé
    par une partie terminée ne suffit pas. Le worker compare le fichier qu'il
    tient effectivement.
    """
    qui = empreinte(login)
    candidats = [
        (numero, lancement.jeu)
        for numero, rooms in salons.eveilles()
        if numero != salle
        and (lancement := rooms.tablee.lancement_actif()) is not None
        and lancement.personne == qui
    ]

    def lire() -> list[Path | None]:
        return [dossier_de(settings, jeu.console, jeu.cle) for _, jeu in candidats]

    if candidats:
        for (numero, _), dossier in zip(candidats, await to_thread.run_sync(lire), strict=True):
            if dossier == jeu:
                return numero

    nom = dossier_personnel(login)
    if nom is None:
        return None
    verrou = jeu / ".personal-locks" / nom
    try:
        info = await to_thread.run_sync(verrou.lstat)
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return await salons.salle_tenant_verrou(salle, info.st_dev, info.st_ino)


async def deja_en_jeu_par_cle(
    salons: Salons, salle: int, settings: Settings, login: str, cle: str
) -> int | None:
    """`deja_en_jeu` pour un jeu nommé par sa clé, sa console lue au catalogue.

    Pour `POST /api/salles` avec `cle` (D17), qui suit la règle d'un lancement
    (relecture du 8 décembre 2026, défaut 9). Rien pour une adresse sans
    dossier personnel, ou un jeu dont le salon ne compose pas le dossier: le
    verrou du worker reste la règle.
    """
    if dossier_personnel(login) is None:
        return None

    def lire() -> Path | None:
        catalogue = freshest(settings.salles_dir)
        console = next(
            (jeu.console for jeu in (catalogue.games if catalogue else []) if jeu.key == cle),
            None,
        )
        return dossier_de(settings, console, cle) if console else None

    jeu = await to_thread.run_sync(lire)
    return await deja_en_jeu(salons, salle, settings, login, jeu) if jeu is not None else None


def annonce_de(slot: int, nom: str) -> str:
    """L'emplacement tel que les AUTRES le lisent sur leur écran de chargement.

    « ma sauvegarde » est le mot de celui qui lance. Les autres lisaient
    « sur « reprendre » » sans savoir à qui elle était (audit T06, 22 novembre
    2026): ils lisent maintenant « la sauvegarde de Bo ». Le nom est celui que
    le salon tient pour la session, jamais un texte envoyé par la page.
    """
    return f"la sauvegarde {de(nom)}" if slot == 2 else SAVES[slot]


@sio.event
@not_too_often(ROOM_EVERY)
async def booting(sid: str, data: dict[str, Any]) -> None:
    """« Je change de jeu, tenez-vous prêts. »

    Le worker ne peut pas porter ce message: changer de jeu l'arrête, et ses
    sockets partent avec lui. Le salon reste debout pendant ces dix secondes,
    donc c'est lui qui prévient. Sans ça, seul celui qui a cliqué voyait l'écran
    de chargement; les autres regardaient du noir sans savoir si c'était cassé.

    La page envoie l'INDICE du jeu et le CODE de l'emplacement. Le serveur les
    traduit depuis sa propre bibliothèque, donc une page ne peut pas écrire un
    texte de son choix sur l'écran des autres.

    Et seul CELUI QUI DÉCIDE est relayé. Sans ce contrôle, n'importe quelle page
    pourrait cacher le jeu de tous derrière un écran de chargement qui ne mène
    nulle part.

    La règle est DEMANDÉE AU WORKER, pas rejouée ici. Ce gestionnaire tranchait
    autrefois sur son propre propriétaire élu, celui du plan de contrôle, qui est
    « le premier arrivé identifié » et ne connaît pas les absences. Le jour où le
    worker s'est mis à laisser décider quelqu'un d'autre quand le propriétaire a
    quitté son écran, les deux règles ont divergé: le lancement passait, et
    l'annonce était jetée ici. Celui qui cliquait voyait son écran de chargement,
    tous les autres voyaient dix secondes de noir.

    Le repli quand le worker ne répond pas est l'ancienne règle, et pas
    « laisser passer »: un worker muet est un worker qui redémarre, et ce n'est
    pas le moment d'ouvrir la porte à toutes les pages.
    """
    rooms, people, journal, salle = await _pour(sid)
    session = await sio.get_session(sid)
    seat = rooms.seat_of(sid)
    verdict = await may_decide(rooms.settings.worker_control, seat) if seat is not None else None
    if verdict is False:
        return
    if verdict is None:
        boss = people.owner(salle)
        if boss is not None and session.get("login") != boss[0]:
            return
    try:
        index = int(data.get("jeu", -1))
        slot = int(data.get("sauvegarde", 0))
    except (TypeError, ValueError):
        return
    if not 0 <= slot < len(SAVES):
        return
    library, _ = await rooms.library()
    if not 0 <= index < len(library):
        return
    game = library[index].name
    # Ce chemin ne passe pas par la préparation et ne nomme personne au
    # worker: la sauvegarde que le jeu prendra n'est pas connue ici.
    lancement = rooms.lance(_joueur(session), session["name"], jeu_joue(library[index]), None)
    journal.write(
        "changement",
        **_who(sid, session),
        jeu=game,
        sauvegarde=SAVES[slot],
        salle=_room_now(rooms, people),
    )
    # À tout le monde SAUF celui qui a cliqué: sa page a déjà posé l'écran, tout
    # de suite et sans attendre le salon. Le lui renvoyer ne ferait que remettre
    # à zéro son compteur d'images, donc allonger son attente.
    await sio.emit(
        "booting",
        {
            "game": game,
            "save": annonce_de(slot, str(session["name"])),
            "saveSlot": slot,
            "lancement": lancement,
        },
        room=piece(salle),
        skip_sid=sid,
    )


async def _refus_tot(
    sid: str, salle: int, settings: Settings, session: dict[str, Any], game: Game, save: int
) -> str | None:
    """Ce que `begin` refuse déjà, avant d'ouvrir une préparation, ou rien.

    Pour une personne qui a un dossier personnel, et un jeu dont le salon
    compose le dossier: la même personne joue déjà ce jeu dans une autre salle
    (`DEJA_EN_JEU`), ou une « nouvelle partie » trouverait le plafond
    (`PLAFOND`). Le reste attend le lancement, qui sait tout sous le verrou.
    """
    login = session.get("login") or ""
    if save == 1 or not login or dossier_personnel(login) is None:
        return None
    jeu = await to_thread.run_sync(dossier_de, settings, game.console, game.key)
    if jeu is None:
        return None
    if ailleurs := await deja_en_jeu(_salons(sid), salle, settings, login, jeu):
        return DEJA_EN_JEU.format(n=ailleurs)
    if save != 0:
        return None
    # Un dossier de jeu qui ne se liste pas ne compte pas pour vide: le salon
    # n'y voit ni le plafond ni les numéros (relecture du 8 décembre 2026).
    try:
        compte = len(await to_thread.run_sync(vivantes, login, jeu))
    except DossierIllisible:
        return DOSSIER_INCONNU
    return PLAFOND if compte >= PLAFOND_SAUVEGARDES else None


async def _choisir(
    sid: str, salle: int, settings: Settings, login: str, game: Game, pending: Any
) -> Choix:
    """Le choix de sauvegarde qui part au worker; lève `ValueError` avec la phrase d'un refus.

    Appelée sous le verrou de la personne (contrats.md §3.4). « tout débloqué »
    est commun. Sans identité, ou pour une adresse sans dossier personnel, le
    code d'aujourd'hui, n°1: le worker joue la partie neuve commune. Sinon, la
    même personne ne joue pas déjà ce jeu dans une autre salle, une reprise
    part avec son numéro, et une « nouvelle partie » prend le numéro suivant:
    `0` quand rien n'existe encore, `0-<n>` sinon.
    """
    if pending.save == 1:
        return Choix(1, None)
    if not login or dossier_personnel(login) is None:
        return Choix(pending.save, 1)
    jeu = await to_thread.run_sync(dossier_de, settings, game.console, game.key)
    ailleurs = (
        await deja_en_jeu(_salons(sid), salle, settings, login, jeu) if jeu is not None else None
    )
    if ailleurs is not None:
        raise ValueError(DEJA_EN_JEU.format(n=ailleurs))
    if pending.save == 2:
        return Choix(2, pending.numero)
    try:
        numero = await to_thread.run_sync(numero_de_nouvelle_partie, login, jeu)
    except NouvellePartieRefusee as refus:
        raise ValueError(REFUS_NOUVELLE[refus.raison]) from refus
    return Choix(0, numero)


def allowed_devices(console: str, guide: GameGuide | None) -> list[int]:
    """Les appareils qu'une préparation propose, d'après le manifeste.

    Le guide d'un jeu restreint une console qui offre plusieurs appareils, la
    Wii aujourd'hui. Il ne change rien à une console qui n'en a qu'un : une
    Switch présente toujours la manette Pro, une GameCube sa manette.
    """
    devices = list(CONSOLES.devices(console))
    return list(guide.allowed) if guide and len(devices) > 1 else devices


@sio.event
async def preparation(sid: str, data: object = None) -> dict[str, str | bool]:
    """Chaque joueur confirme son choix ; l'initiateur lance quand tous sont prêts.

    Trois raccourcis depuis l'audit P6 du 22 novembre 2026, où lancer un jeu seul
    demandait sept gestes et trois confirmations de la même décision:

    - `begin` avec `direct`: seul à jouer, sur un jeu qui ne propose qu'un
      appareil, le choix de la sauvegarde lance le jeu (`Preparation.directe`);
    - `launch` avec `pad`: le chef confirme son propre appareil en lançant;
    - `launch` avec `sans_attendre`: après `ATTENTE_SANS`, le chef lance sans
      les joueurs qui n'ont pas confirmé. Ils gardent leur place.
    """
    from nel3ab_control.api.controllers.preparation import Participant, Preparation
    from nel3ab_control.worker import launch_prepared

    if not isinstance(data, dict) or data.get("action") not in (
        "begin",
        "choose",
        "cancel",
        "launch",
    ):
        return {"error": "Demande de préparation invalide."}
    action = data["action"]
    rooms, people, journal, salle = await _pour(sid)
    session = await sio.get_session(sid)
    now = monotonic()
    # Quatre actions bornées, chacune avec la cadence existante. Le 6 septembre,
    # Chromium a confirmé « prêt » puis « lancer » dans la même demi-seconde :
    # le bouton actif était refusé parce qu'il partageait le compteur du précédent.
    # On permet cet enchaînement, tout en refusant les répétitions de chaque action.
    rate_key = f"last_preparation_{action}"
    if too_soon(session.get(rate_key), now, ROOM_EVERY):
        return {"error": "Attends un instant avant de confirmer à nouveau."}
    await sio.save_session(sid, {**session, rate_key: now})
    async with rooms.preparing:
        await rooms.synchronise()
        room = await rooms.describe(people)
        port = rooms.seat_of(sid)
        seat = next((s for s in room.seats if s.port == port), None)
        if seat is None or seat.claim is None:
            return {"error": "Attends que ta place soit attribuée, puis réessaie."}
        place, attribution = seat.port, seat.claim

        async def lancer(pending: Preparation, pads: list[int]) -> None:
            """Le lancement lui-même, après que la préparation a dit oui.

            Une seule copie pour les deux chemins: le bouton « Lancer » et le
            lancement direct d'un joueur seul. Deux copies auraient fini par ne
            plus annoncer la même chose aux autres.
            """
            # Le jeu tel que la bibliothèque le porte MAINTENANT: par sa
            # clé, sa position a pu changer depuis le début.
            game = next((g for g in room.library if pending.names(g)), None)
            if game is None:
                raise ValueError(
                    "Ce jeu n'est plus dans la bibliothèque de la salle. Rouvre le menu."
                )
            if pending.save == 1 and not await rooms.unlocked_available(game.index):
                raise ValueError(
                    "La sauvegarde tout débloqué n'est plus disponible. "
                    "Choisis un autre emplacement."
                )
            # L'identité vient de la SESSION, que le proxy a établie, et
            # pas de ce que la page raconte: c'est elle qui décide dans
            # quel dossier la partie sera écrite. Vide quand aucun proxy
            # n'est devant, et le worker retombe alors sur la partie neuve.
            login = session["login"] or ""
            # Le verrou de la personne, de « déjà en jeu » jusqu'au journal
            # (contrats.md §3.4): deux salles de la même personne ne
            # choisissent pas le même numéro au même instant.
            verrou = _salons(sid).verrou(empreinte(login)) if login else nullcontext()
            async with verrou:
                choix = await _choisir(sid, salle, rooms.settings, login, game, pending)
                # La clé part au worker, qui la résout contre SA bibliothèque.
                # Un worker qui n'en publie pas encore reçoit la position.
                if not await launch_prepared(
                    rooms.settings.worker_control,
                    place,
                    attribution,
                    game.index,
                    choix,
                    pads,
                    [s.claim or "-" for s in room.seats],
                    login,
                    key=game.key,
                ):
                    raise ValueError(
                        "La salle n'a pas accepté le lancement. La préparation reste ouverte."
                    )
                # Au journal des parties, APRÈS l'accord du worker: un
                # lancement refusé n'a choisi la sauvegarde de personne.
                # Le journal sous `_joueur` (rien pour une page de banc), le
                # refus « déjà en jeu » sous l'identité que le worker a reçue.
                lancement = rooms.lance(
                    _joueur(session),
                    session["name"],
                    jeu_joue(game),
                    pending.save,
                    choix.numero,
                    personne=login or None,
                )
            journal.write(
                "changement",
                **_who(sid, session),
                jeu=game.name,
                sauvegarde=SAVES[pending.save],
                salle=_room_now(rooms, people),
            )
            annonce = {
                "game": game.name,
                "save": annonce_de(pending.save, str(session["name"])),
                "saveSlot": pending.save,
                # Celui qui a lancé lit « ma sauvegarde », les autres « la
                # sauvegarde de … »: la page compare avec sa propre place.
                "starter": pending.starter,
                "pads": {p.claim: p.pad for p in pending.players},
                **({"soloStarter": sid} if CONSOLES.solo(game.console) else {}),
                # L'identifiant de CE lancement: la salle le publie
                # (`demarrage_rate`) si le worker revient sur son menu sans
                # le démarrer, et chaque page qui l'attend le dit.
                "lancement": lancement,
            }
            # Aux autres, le message d'avant les numéros: ni le nom ni le
            # numéro d'une sauvegarde ne partent vers une autre page (réponse
            # 6 du propriétaire, contrats.md §3.5). À la page de qui lance, le
            # même, plus le numéro quand la partie s'écrit dans SA sauvegarde:
            # sa relance Wii reprend celle qu'elle vient de créer.
            await sio.emit("booting", annonce, room=piece(salle), skip_sid=sid)
            personnelle = choix.personnel and bool(login) and dossier_personnel(login) is not None
            await sio.emit(
                "booting",
                {**annonce, **({"saveNumero": choix.numero} if personnelle else {})},
                to=sid,
            )
            rooms.preparation = None

        try:
            if action == "begin":
                if await may_decide(rooms.settings.worker_control, seat.port) is not True:
                    raise ValueError("Cette manette ne peut pas changer le jeu maintenant.")
                index = data.get("game")
                key = data.get("key")
                save = data.get("save", 0)
                # Trois emplacements depuis le 12 septembre 2026: la partie neuve,
                # celle où tout est débloqué, et celle de la personne qui lance.
                if type(save) is not int or save not in (0, 1, 2):
                    raise ValueError("Le jeu ou la sauvegarde est invalide.")
                # Le numéro de la sauvegarde reprise (contrats.md §3.3): absent,
                # le n°1. Présent, un entier de 2 à 99 avec `save: 2` seulement;
                # `numero: 1` n'est pas une écriture du n°1, et `save: 0` n'en
                # porte jamais, puisque le salon le choisit au lancement.
                numero = 1
                if "numero" in data:
                    numero = data["numero"]
                    if type(numero) is not int or not 2 <= numero <= NUMERO_MAX or save != 2:
                        raise ValueError("Le jeu ou la sauvegarde est invalide.")
                # Le jeu par sa CLÉ depuis le 21 novembre 2026 (ADR D23): le nom
                # de fichier désigne encore ce jeu si la liste a changé depuis
                # que la page l'a lue. La position reste comprise pour une page
                # ouverte avant la mise à jour, qui ne sait pas l'envoyer.
                if key is not None:
                    if not isinstance(key, str):
                        raise ValueError("Le jeu ou la sauvegarde est invalide.")
                    game = next((g for g in room.library if g.key == key), None)
                    if game is None:
                        raise ValueError(
                            "Ce jeu n'est plus dans la bibliothèque de la salle. Rouvre le menu."
                        )
                elif type(index) is int:
                    game = next((g for g in room.library if g.index == index), None)
                else:
                    raise ValueError("Le jeu ou la sauvegarde est invalide.")
                # La GameCube passe par ici depuis le 12 septembre 2026. Elle se
                # lançait en deux pressions, sans passer par le salon, et ce
                # raccourci coûtait l'identité: seul le salon certifie qui
                # lance, donc « ta sauvegarde » retombait en silence sur la
                # partie neuve pour ces jeux-là.
                #
                # Un disque dont la console est INCONNUE reste dehors: on ne
                # sait pas quel appareil lui présenter, et une préparation qui
                # propose une manette au hasard déciderait à la place du joueur.
                # Les consoles préparables sont celles que le manifeste dit
                # jouables (ADR D22): une console décrite sans adaptateur, comme
                # la Xbox 360, reste dehors avec le disque muet.
                if game is None or game.console not in CONSOLES.preparable():
                    raise ValueError(
                        "Cette préparation demande de savoir de quelle console est le disque."
                    )
                if save == 1 and not await rooms.unlocked_available(game.index):
                    raise ValueError(
                        "Aucune sauvegarde tout débloqué importée n'est disponible pour ce jeu."
                    )
                # « ma sauvegarde » sans sauvegarde: une page d'avant la
                # proposait à toute identité, et le worker aurait créé un
                # dossier vide en silence (ADR D83).
                if save == 2 and (
                    pourquoi := await reprise_refusee(
                        rooms.settings, session.get("login"), game, numero
                    )
                ):
                    raise ValueError(pourquoi)
                # Les refus des sauvegardes numérotées, dits tôt: la même
                # personne sur le même jeu dans une autre salle, et le plafond
                # d'une « nouvelle partie ». `lancer` les revérifie sous le
                # verrou de la personne: une préparation reste ouverte des minutes.
                if pourquoi := await _refus_tot(sid, salle, rooms.settings, session, game, save):
                    raise ValueError(pourquoi)
                if rooms.preparation is not None:
                    raise ValueError("Une préparation est déjà ouverte.")
                solo = CONSOLES.solo(game.console)
                rooms.preparation = Preparation(
                    game=game.index,
                    key=game.key,
                    save=save,
                    starter=seat.claim,
                    # Les appareils qu'on peut présenter au jeu, lus dans le
                    # manifeste. Une GameCube n'en a qu'un: la préparation lui
                    # sert à choisir la sauvegarde et à confirmer, pas à choisir
                    # une manette. Le guide d'un jeu ne peut que RESTREINDRE une
                    # console qui en a plusieurs, la Wii aujourd'hui.
                    allowed=allowed_devices(game.console, game.guide),
                    players=[
                        Participant(port=s.port, name=s.player, claim=s.claim)
                        for s in room.seats
                        if s.claim and (not solo or s.claim == seat.claim)
                    ],
                )
                pending = rooms.preparation
                if save == 2:
                    pending.reprend(numero, session.get("login") or None)
                if data.get("direct") is True and pending.directe():
                    pending.choose(seat.claim, pending.allowed[0], True)
                    try:
                        await lancer(pending, pending.launch(seat.claim))
                    except ValueError:
                        # Le jeu n'a pas pu partir: la préparation reste
                        # ouverte, et elle se montre avec son bouton, comme
                        # avant ce raccourci. Ce qui l'a refusé s'y redira.
                        await broadcast(rooms, people, journal, bool(session.get("banc")))
                        raise
                    await broadcast(rooms, people, journal, bool(session.get("banc")))
                    return {"ok": True, "lance": True}
            else:
                pending = rooms.preparation
                if pending is None or data.get("id") != pending.id:
                    raise ValueError(
                        "Cette préparation est terminée. Rouvre le jeu depuis le menu."
                    )
                if action == "choose":
                    pad = data.get("pad")
                    ready = data.get("ready")
                    if type(pad) is not int or type(ready) is not bool:
                        raise ValueError("Choisis un type de manette puis confirme.")
                    pending.choose(seat.claim, pad, ready)
                elif action == "cancel":
                    if seat.claim != pending.starter:
                        raise ValueError("Seule la personne qui prépare peut annuler le lancement.")
                    rooms.preparation = None
                elif action == "launch":
                    pad = data.get("pad")
                    sans_attendre = data.get("sans_attendre")
                    if (pad is not None and type(pad) is not int) or (
                        sans_attendre is not None and type(sans_attendre) is not bool
                    ):
                        raise ValueError("Choisis un type de manette puis confirme.")
                    pads = pending.launch(seat.claim, pad=pad, sans_attendre=sans_attendre is True)
                    await lancer(pending, pads)
                else:
                    raise ValueError("Cette action de préparation est inconnue.")
        except ValueError as error:
            return {"error": str(error)}
        await broadcast(rooms, people, journal, bool(session.get("banc")))
    return {"ok": True}


@sio.event
async def close_game(sid: str, data: object = None) -> dict[str, str | bool]:
    """Le chef peut fermer le jeu même après avoir rendu sa manette.

    Cette autorisation porte sur son identité authentifiée, jamais sur un nom
    envoyé par la page. Sans identité, la règle habituelle du worker s'applique
    à une attribution vérifiée. Le port privé ne peut pas être appelé par le web.
    """
    from nel3ab_control.worker import read_seats, stop_game

    rooms, people, journal, salle = await _pour(sid)
    session = await sio.get_session(sid)
    now = monotonic()
    if too_soon(session.get("last_close_game"), now, ROOM_EVERY):
        return {"error": "Attends un instant avant de réessayer."}
    await sio.save_session(sid, {**session, "last_close_game": now})
    async with rooms.preparing:
        observed = await read_seats(rooms.settings.worker_control)
        if observed is None:
            return {"error": "Le jeu ne répond pas. Réessaie dans un instant."}
        rooms.observe_seats(observed)
        boss = people.owner(salle)
        seat = rooms.seat_of(sid)
        allowed = (
            session.get("login") == boss[0]
            if boss is not None
            else seat is not None and await may_decide(rooms.settings.worker_control, seat) is True
        )
        if not allowed:
            return {"error": "Seul le chef de la salle peut fermer le jeu."}
        _, running = await rooms.library()
        if not isinstance(data, dict) or running is None or data.get("game") != running.index:
            return {"error": "Le jeu a changé. Rouvre le menu avant de le fermer."}
        if not await stop_game(rooms.settings.worker_control, [r or "-" for r in observed]):
            return {"error": "La fermeture n'a pas été acceptée. Réessaie."}
        rooms.preparation = None
        rooms.tablee.arrete()
        journal.write("fermeture", **_who(sid, session), jeu=running.name)
        await broadcast(rooms, people, journal)
        return {"ok": True}
