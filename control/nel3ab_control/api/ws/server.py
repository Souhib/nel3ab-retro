"""Lobby events: who arrived, who left, who took which pad.

Socket.IO rather than a bare WebSocket, because this is the layer where
reconnection, rooms and broadcast are the whole job and are worth not writing
again — the same reasoning, and the same library, as the owner's other services.

No Redis client manager here, unlike Majlisna: there is one process. A manager
exists to share state between several, and adding one would mean running Redis to
serve a room that fits in a dictionary.
"""

import logging

import anyio
import socketio

from nel3ab_control.api.controllers.people import PeopleController
from nel3ab_control.api.controllers.rooms import RoomController
from nel3ab_control.journal import Journal
from nel3ab_control.worker import tell_owner

sio = socketio.AsyncServer(
    async_mode="asgi",
    # Posée par `create_app` depuis les réglages: voir `allow_origins`. Le
    # commentaire d'avant disait « vide: même origine seulement ». C'était le
    # contraire: pour python-socketio, une liste vide DÉSACTIVE le contrôle, et
    # n'importe quel site ouvert dans le navigateur d'un membre du tailnet
    # ouvrait une session que le service identifiait, par `whois` sur l'adresse
    # du membre, comme le membre lui-même. Une garde qui n'existait pas, avec un
    # commentaire qui disait qu'elle existait. Trouvé par l'audit du 5 septembre
    # 2026, vérifié avec une origine forgée.
    cors_allowed_origins=["https://nel3ab.app"],
    ping_interval=15,
    ping_timeout=10,
    logger=False,
    engineio_logger=False,
)

socketio_app = socketio.ASGIApp(sio, socketio_path="/socket.io")


def allow_origins(origins: list[str]) -> None:
    """Les origines admises, depuis les réglages, jamais vides.

    Refuse une liste vide plutôt que de la passer: vide, c'est « tout le monde »
    chez python-socketio, et c'est exactement le défaut qu'on ferme.
    """
    if not origins:
        raise ValueError("NEL3AB_ORIGINS ne peut pas être vide: vide veut dire tout le monde")
    sio.eio.cors_allowed_origins = list(origins)


def piece(salle: int) -> str:
    """La « pièce » Socket.IO d'une salle, où sa diffusion est confinée.

    Une par salle, et c'est indispensable depuis qu'il y en a trois: une pièce
    unique aurait montré à chacun les places, les noms et les lancements des
    autres salles, et le chef de l'une aurait été désigné par la présence d'un
    joueur de l'autre.
    """
    return f"salle-{salle}"


#: La pièce de la salle 1, pour les appelants qui ne disent pas encore la leur.
ROOM = piece(1)


async def follow_seats(state) -> None:
    """Rafraîchit aussi les pages qui regardent sans socket de manette.

    Une seconde est un choix de fraîcheur : au plus une lecture locale par
    seconde, plus la bibliothèque, puis une diffusion si les places ou le jeu
    changent. La fermeture doit aussi parvenir aux seuls spectateurs. Aucun travail
    quand le salon est vide, aucun appel sur le chemin d'une image.
    """
    # Import local : ces événements utilisent le serveur une fois construit.
    from nel3ab_control.api.ws.recovery import expire

    #: Par salle: le jeu qui tourne et le lancement que le worker n'a pas
    #: démarré. Un lancement raté ne change pas le jeu (la salle était et reste
    #: sur son menu): sans le second, aucune page n'apprenait l'échec.
    known_game: dict[int, tuple[int | None, str | None]] = {}
    while True:
        await anyio.sleep(1)
        try:
            # Chaque salle éveillée, et elles seules: une salle que personne n'a
            # ouverte n'a pas de worker, donc l'interroger reviendrait à frapper
            # une fois par seconde à une porte qui n'existe pas.
            for salle, rooms in state.salons.eveilles():
                ici = state.people.live(salle)
                await expire(rooms, state.people)
                if not ici:
                    continue
                changed = await rooms.synchronise()
                _, running = await rooms.library()
                current = (running.index if running else None, rooms.demarrage_rate)
                if changed or current != known_game.get(salle):
                    await broadcast(rooms, state.people, state.journal)
                known_game[salle] = current
        except Exception:
            logging.getLogger(__name__).exception("la lecture des places n'a pas abouti")


async def broadcast(
    rooms: RoomController,
    people: PeopleController,
    journal: Journal,
    banc: bool = False,
) -> None:
    """Dit à tout le monde à quoi la salle ressemble maintenant.

    Et au worker aussi, mais seulement quand la place du propriétaire CHANGE: le
    worker n'a pas besoin de savoir que quelqu'un a changé de pseudo, et lui
    ouvrir une socket à chaque événement du salon serait le défaut qu'on vient de
    corriger dans l'autre sens.

    La salle est celle du contrôleur, et plus un paramètre à côté de lui: les
    deux pouvaient se contredire, et un appel qui oubliait le paramètre diffusait
    la salle 1.
    """
    salle = rooms.numero
    room = await rooms.describe(people)
    seat = room.owner.seat if room.owner and room.owner.seat else 0
    if seat != rooms.told_owner and await tell_owner(rooms.settings.worker_control, seat):
        rooms.told_owner = seat
    # Au journal aussi, et sur le COUPLE (nom, place): qui décide peut changer
    # sans que la place bouge, quand le premier arrivé part et que le suivant est
    # déjà assis au même endroit. Ne comparer que la place raterait ce cas-là.
    now = (room.owner.name if room.owner else None, seat)
    if now != rooms.noted_owner:
        rooms.noted_owner = now
        # Marquée du drapeau de la page qui vient de parler. Un changement de
        # propriétaire est un fait de la salle, mais celui que provoque un
        # pilote d'essai reste du bruit d'essai: sans ce drapeau, une soirée de
        # mise au point noie les vraies sous douze lignes qui ne disent rien.
        journal.write("propriétaire", pseudo=now[0], place=seat or None, banc=banc)
    # Une copie PAR PAGE, et plus une seule pour la pièce entière: `moi` dit à
    # chaque page laquelle des personnes elle est, depuis que l'état ne porte
    # plus d'adresse (audit du 20 novembre 2026). Les destinataires sont les
    # présents de cette salle, ceux-là mêmes que `connect` fait entrer dans sa
    # pièce Socket.IO, et dans le même ordre.
    #
    # Le coût, mesuré le 21 novembre 2026 sur lgf, sur une salle inventée de 60
    # jeux et 8 présents (15 Ko de JSON): 71 µs par page pour la copie et sa mise
    # à plat, soit 0,57 ms par diffusion à 8 pages. S'y ajoute l'encodage
    # Socket.IO, fait une fois par page au lieu d'une fois en tout, non mesuré à
    # part. Une diffusion suit un geste humain ou un changement de places, pas
    # une image.
    for sid in sorted(people.live(salle)):
        vue = room.vue_par(people.repere(people.login_of(sid)))
        # En mode JSON, comme la route HTTP: `dernier_jeu.quand` est une date, que
        # l'encodeur de Socket.IO refuse. Le 26 novembre 2026, ce refus fermait la
        # porte à chaque page d'une salle qui avait déjà lancé un jeu.
        await sio.emit("room", vue.model_dump(mode="json"), to=sid)
