"""What the room is, assembled from what the worker knows and what pages claim.

The split matters and is stated in ADR D12: the worker is the only thing that
knows which pad is really held, because it is the one applying the buttons. This
controller knows what each page TOLD it, which is what lets a seat carry a name.
The two can disagree for a second after a reconnection, and the page believes the
worker.
"""

import secrets
import time
from collections.abc import Container
from datetime import UTC, datetime
from time import monotonic

import httpx
from anyio import Lock

from nel3ab_control.api.controllers.people import PeopleController
from nel3ab_control.api.controllers.preparation import Preparation
from nel3ab_control.api.controllers.recovery import Recovery
from nel3ab_control.api.controllers.tablee import Tablee
from nel3ab_control.api.schemas.error import NoSuchSeat, SeatTaken, WorkerUnreachable
from nel3ab_control.api.schemas.player import Person
from nel3ab_control.api.schemas.room import Game, LancementVu, PartieVue, Room, Seat
from nel3ab_control.api.schemas.salle import DernierJeu
from nel3ab_control.consoles import CONSOLES
from nel3ab_control.demarrages import Demarrages
from nel3ab_control.game_controls import guide_for
from nel3ab_control.parties import Fin, JeuJoue, Parties
from nel3ab_control.session_salle import JeuRetenu, jeu_retenu
from nel3ab_control.settings import Settings
from nel3ab_control.worker import read_seats

#: What a GameCube has, and therefore the most a room can ever serve.
PADS_MAX = 4

#: Combien de temps une demande de manette attend une réponse, en secondes.
#:
#: Dix. Assez pour lever les yeux de la partie et décider, trop court pour qu'on
#: ait oublié la question. La page compte à rebours, et ce nombre-ci est ce qui
#: rend ce compte vrai plutôt que décoratif.
ASK_LASTS = 10.0


class RoomController:
    """The single room, in memory.

    In memory because there is one machine, one GPU and one emulator: a database
    would be a second source of truth for state that dies with the process
    anyway. When a second room appears, this is what changes.
    """

    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient,
        numero: int = 1,
        parties: Parties | None = None,
        demarrages: Demarrages | None = None,
    ) -> None:
        self._settings = settings
        self._client = client
        #: Le numéro de LA salle que ce contrôleur décrit, fixé à la naissance.
        #:
        #: Tenu ici plutôt que passé à `describe`: le 20 novembre 2026, l'audit a
        #: trouvé `describe(people)` appelé sans numéro, qui valait alors 1. Le
        #: contrôleur de la salle 2 décrivait donc les présents et le chef de la
        #: salle 1. Un numéro que le contrôleur porte ne peut plus être oublié par
        #: un appelant, et `Salons.poser` refuse un contrôleur posé ailleurs que
        #: dans sa salle.
        self.numero = numero
        #: Depuis quand chaque place est tenue, et sa trace au journal des
        #: parties. Appelée à CHAQUE changement des places ci-dessous: c'est ce
        #: contrôleur qui les change, donc c'est ici qu'une fin de place ne
        #: peut pas être oubliée par un chemin ajouté plus tard. Le salon passe
        #: son journal commun; à défaut, celui des réglages.
        self.tablee = Tablee(
            numero, parties or Parties(settings.parties_dir, settings.journal_zone)
        )
        #: Port -> la SESSION qui l'a annoncé, pas le nom de qui la tient.
        #:
        #: Par session, parce qu'un nom n'est pas unique: la même personne peut
        #: ouvrir la salle sur deux appareils. Avec des places rangées par nom,
        #: fermer un onglet libérait la place de l'autre appareil, et deux
        #: appareils d'une même personne se confondaient en une seule ligne.
        self._claims: dict[int, str] = {}
        self._players = PADS_MAX
        #: La dernière bibliothèque obtenue, gardée pour survivre à un worker qui
        #: redémarre. Voir `library`.
        self._known: tuple[list[Game], Game | None] | None = None
        #: Les jalons de la DERNIÈRE réponse, et seulement d'elle: rien quand le
        #: worker n'a pas répondu. Voir `PartieVue`.
        self._partie: PartieVue | None = None
        #: L'identifiant du dernier lancement accepté (`lance`), et celui du
        #: lancement que le nouveau worker n'a pas démarré, publié aux pages
        #: (`Room.demarrage_rate`) jusqu'au lancement suivant.
        self._lancement_id: str | None = None
        self._rate: str | None = None
        #: Session -> le nom sous lequel elle s'est assise, pour l'afficher.
        self._named: dict[str, str] = {}
        #: La dernière place annoncée au worker, pour ne pas le rappeler pour
        #: rien. Publique parce que c'est le salon qui la tient à jour.
        self.told_owner = 0
        #: Le propriétaire déjà inscrit au journal, pour n'y écrire que les
        #: changements. Sans ça, chaque diffusion répéterait la même ligne.
        self.noted_owner: tuple[str | None, int] = (None, 0)
        #: Port -> (session qui demande, instant de la demande).
        #:
        #: Gardé ici plutôt que passé par les pages: sans ça, celui qui demande
        #: devrait envoyer l'identifiant de socket de celui à qui il demande, et
        #: une page apprendrait comment adresser une autre page. Le serveur sait
        #: déjà qui tient quoi; il n'a pas besoin qu'on le lui dise.
        self._asks: dict[int, tuple[str, float]] = {}
        self._receipts: dict[str, str] = {}
        # Une absence de nom ne prouve pas que la personne regarde. Seule une
        # annonce explicite « aucune manette » permet de la classer spectateur.
        self._watching: set[str] = set()
        #: Les sessions qui ont dit avoir ouvert leur menu (D15).
        self._au_menu: set[str] = set()
        self._worker_seats: list[str | None] | None = None
        self._syncing = Lock()
        self.preparation: Preparation | None = None
        self.preparing = Lock()
        self.recovery: Recovery | None = None
        self.recovering = Lock()
        # Cinq cibles possibles : chef (0), puis quatre ports. Un refus sur une
        # autre cible ne doit pas annuler la protection de la première.
        self.recovery_refused: dict[int, tuple[str, float]] = {}
        #: L'heure murale, pour lire les jalons du worker, qui sont murales.
        self._horloge_murale = time.time
        #: Les durées de démarrage, communes aux salles quand le salon les passe.
        self.demarrages = demarrages or Demarrages(settings.demarrages_file)

    async def unlocked_available(self, index: int) -> bool:
        """The worker checks import receipts and real payloads, including after removal."""
        try:
            response = await self._client.get(f"{self._settings.worker_url}/saves", timeout=2.0)
            response.raise_for_status()
            saves = response.json()
        except (httpx.HTTPError, ValueError):
            return False
        return isinstance(saves, list) and 0 <= index < len(saves) and saves[index] is True

    async def synchronise(self) -> bool:
        """Rattache les noms aux attributions actuelles, jamais au numéro seul.

        Les réponses sont ordonnées sous ce verrou. Une réponse ancienne ne
        doit pas remettre le nom de la personne qui occupait le port avant.
        """
        async with self._syncing:
            observed = await read_seats(self._settings.worker_control)
            if observed is None:
                # Un délai dépassé n'est pas quatre places libres. Garder la
                # dernière lecture jusqu'à une réponse complète, y compris au
                # redémarrage : ses nouveaux repères invalideront les anciens.
                return False
            return self.observe_seats(observed)

    def observe_seats(self, observed: list[str | None]) -> bool:
        """Applique une lecture complète et déjà validée du worker."""
        changed = observed != self._worker_seats
        self._worker_seats = list(observed)
        for port, sid in list(self._claims.items()):
            receipt = self._receipts.get(sid)
            if receipt is None or receipt != observed[port - 1]:
                self.release(sid, self.tablee.perdue(sid))
                changed = True
        if changed:
            # Le compteur d'attribution contient une génération de processus.
            # Réaffirmer le chef couvre donc aussi un worker redémarré.
            self.told_owner = -1
        return changed

    @property
    def demarrage_rate(self) -> str | None:
        """L'identifiant du lancement que le worker n'a pas démarré, ou rien (`library`)."""
        return self._rate

    @property
    def settings(self) -> Settings:
        """Les réglages, pour qui doit joindre le worker."""
        return self._settings

    async def library(self) -> tuple[list[Game], Game | None]:
        """Every game the worker found, and the one it is running.

        Garde la dernière réponse et s'en sert quand le worker ne répond pas.

        Ce n'est pas de la prudence générale, c'est un cas précis et fréquent:
        **changer de jeu redémarre le worker**, et chaque page se reconnecte au
        salon pendant ce redémarrage. Sans ce repli, chaque connexion, chaque
        départ et chaque changement de pseudo faisait échouer la diffusion, la
        salle ne disait plus qui était là, et le journal se remplissait de traces.

        Le premier appel n'a rien à garder: là, un worker injoignable reste une
        erreur, parce qu'une salle qui n'a jamais su quels jeux elle a n'est pas
        une salle qui a perdu le contact.
        """
        try:
            response = await self._client.get(f"{self._settings.worker_url}/roms", timeout=2.0)
            response.raise_for_status()
        except httpx.HTTPError as error:
            # Le jeu d'avant reste affiché, mais pas ses jalons: pendant une
            # relance, ils diraient « image partie » d'un jeu qui ne tourne plus.
            self._partie = None
            if self._known is not None:
                return self._known
            raise WorkerUnreachable(self._settings.worker_url) from error

        payload = response.json()
        self._partie = partie_vue(payload, self._horloge_murale())
        # Le worker décrivait ses jeux par un simple nom; il en dit maintenant
        # quatre choses. On accepte encore l'ancienne forme parce que le worker
        # et ce service se redémarrent séparément, et qu'une salle muette
        # pendant les cinq secondes de décalage est une salle en panne.
        games = [_game(index, entry) for index, entry in enumerate(payload.get("roms", []))]
        current = payload.get("current")
        # `0 <=` et pas seulement `<`: un index négatif compte depuis la fin en
        # Python, donc `current = -1` désignait le dernier jeu de la liste au
        # lieu de ne désigner personne.
        running = games[current] if isinstance(current, int) and 0 <= current < len(games) else None
        # How many pads the room has, from the only thing that knows: the worker
        # is what tells Dolphin which ports hold a controller when it boots. It
        # was configured here as well, which made two settings that had to agree
        # and nothing that made them.
        players = payload.get("players")
        self._players = (
            players if isinstance(players, int) and 1 <= players <= PADS_MAX else PADS_MAX
        )
        # Le chrono des démarrages (D05): la première image du jeu attendu.
        # « ailleurs »: le nouveau worker, parti après l'accord du lancement,
        # sert son menu ou un autre jeu. Les pages qui attendent ce lancement
        # l'apprennent par `Room.demarrage_rate` (labos du 8 décembre 2026).
        issue = self.demarrages.vu(
            self.numero,
            running.key if running else None,
            _instant_ms(payload.get("depuis_ms")),
            _instant_ms(payload.get("image_ms")),
        )
        if issue == "ailleurs":
            self._rate = self._lancement_id
        games = [
            game.model_copy(update={"demarrage": habitude})
            if (habitude := self.demarrages.habituel(game.key))
            else game
            for game in games
        ]
        running = next((game for game in games if running and game.index == running.index), None)
        self._known = (games, running)
        self.tablee.jeu(jeu_joue(running) if running else None)
        return games, running

    def lance(
        self,
        login: str | None,
        pseudo: str,
        jeu: JeuJoue,
        emplacement: int | None,
        numero: int | None = None,
        personne: str | None = None,
    ) -> str:
        """Le worker vient d'accepter ce lancement: au journal des parties, et au chrono.

        Une seule entrée pour les deux chemins de lancement du salon, pour
        qu'aucun n'oublie de démarrer la mesure du démarrage (D05). `numero`:
        celui de la sauvegarde de qui lance; `personne`: l'identité reçue par
        le worker, quand elle n'est pas `login` (`Tablee.lance`).

        Rend l'identifiant de CE lancement, que l'annonce `booting` porte: la
        salle le publie (`demarrage_rate`) si le nouveau worker revient sur son
        menu sans le démarrer, et une page ne confond pas deux lancements.
        """
        self.tablee.lance(login, pseudo, jeu, emplacement, numero, personne)
        self.demarrages.lance(self.numero, jeu.cle, jeu.console)
        self._lancement_id = secrets.token_hex(6)
        self._rate = None
        return self._lancement_id

    def dernier_jeu(self, library: list[Game]) -> DernierJeu | None:
        """Le dernier jeu lancé dans CETTE salle, d'après son dossier.

        Le dossier plutôt que la mémoire du salon: le worker y écrit son choix
        avant de sortir (`chosen-rom`), donc il survit à un redémarrage du salon
        comme à celui de la salle. Lu sans suivre de lien (ADR D36), quelques
        centaines d'octets par diffusion; titré par la bibliothèque déjà lue.
        """
        return _dernier(jeu_retenu(self._settings.salles_dir, self.numero), library)

    def _lancement_vu(self, people: PeopleController | None) -> LancementVu | None:
        """Le lancement du jeu qui tourne, tel que toutes les pages le lisent.

        Le repère est calculé ici, pour la page, depuis l'adresse gardée en
        mémoire par la tablée: l'adresse elle-même ne sort jamais.
        """
        lancement = self.tablee.lancement_courant()
        if lancement is None:
            return None
        vu = LancementVu(
            par=Person(
                name=lancement.pseudo or "quelqu'un",
                id=people.repere(lancement.login) if people and lancement.login else None,
                seat=None,
                seat_pending=False,
            ),
            sauvegarde=lancement.sauvegarde.value,
        )
        # Le numéro reste privé ici: `Room.vue_par` le pose pour la page de
        # qui a lancé, et pour elle seule (réponse 6 du propriétaire).
        vu._numero = lancement.numero
        return vu

    def known_game(self) -> str | None:
        """Le jeu qui tourne, d'après la DERNIÈRE réponse du worker.

        Sans l'appeler. Le journal en a besoin à chaque événement, et une trace
        qui ajoute un aller-retour réseau au chemin d'un joueur est une trace qui
        coûte ce qu'elle prétend mesurer.
        """
        if self._known is None:
            return None
        _games, running = self._known
        return running.name if running else None

    def known_console(self) -> str | None:
        """La console du jeu qui tourne, d'après la même réponse que `known_game`."""
        if self._known is None:
            return None
        _games, running = self._known
        return running.console if running else None

    def seats(self) -> list[Seat]:
        """Every pad, with the name of whoever claims it.

        Uses the count the worker last reported. Before the first `library()`
        call there is nothing to have reported, so it describes a full room of
        four: showing a pad that turns out not to exist is a wrong label for a
        second, and hiding one that does is a player who cannot sit down.
        """
        return [
            Seat(
                port=port,
                player=self._named.get(self._claims.get(port) or ""),
                held=self._worker_seats[port - 1] is not None
                if self._worker_seats is not None
                else None,
                claim=self._worker_seats[port - 1] if self._worker_seats is not None else None,
                premiere=self.tablee.premiere(self._claims.get(port)),
            )
            for port in range(1, self._players + 1)
        ]

    def real(self, port: int) -> bool:
        """Vrai quand ce numéro est une place de cette salle.

        Une seule définition de « une place existe », ici, parce que c'est ici
        que les places sont retenues. La répéter chez chaque appelant serait une
        deuxième définition à tenir d'accord, et le 19 août 2026 un appelant
        l'avait déjà oubliée: le gestionnaire `seat` passait `int(port)` sans
        borne, et retenir la place 1 099 511 627 776 marchait.
        """
        return 1 <= port <= self._players

    def claim(
        self,
        port: int,
        session: str,
        name: str,
        receipt: str | None = None,
        login: str | None = None,
    ) -> None:
        """Records that a SESSION says it holds a pad.

        `login` est l'identité de la session, pour le journal des parties. Rien
        pour une page sans identité ou une page de banc: elle tient sa place,
        mais aucune partie n'est écrite à son nom.

        Refuses a pad another session claims. Re-claiming one's own is not an
        error: a page that reconnects says the same thing again, and treating
        that as a conflict would lock a player out of the seat they are sitting
        in.

        Refuse aussi une place qui n'existe pas. Sans ce refus, le dictionnaire
        des places accepte n'importe quel entier et grossit sans borne, ce qui
        est une fuite mémoire qu'une page suffit à provoquer.
        """
        if not self.real(port):
            raise NoSuchSeat(port)
        self._watching.discard(session)
        verified = self._worker_seats is not None
        if verified and (receipt is None or receipt != self._worker_seats[port - 1]):
            raise SeatTaken(port)
        held = self._claims.get(port)
        if held is not None and held != session:
            raise SeatTaken(port)
        # Une session tient UNE place. Sans cette ligne, une page qui recharge et
        # à qui le worker donne un autre port occupait les deux, et son nom
        # s'affichait sous deux numéros — rapporté le 5 septembre 2026 comme
        # « mon nom apparaît sous joueur 1 alors que je suis 2 ».
        #
        # C'est le worker qui attribue les ports, jamais nous: cette table n'est
        # qu'une copie de sa décision, et une copie qui garde deux valeurs pour
        # une seule vérité finit toujours par montrer la mauvaise.
        self._claims = {at: who for at, who in self._claims.items() if who != session or at == port}
        self._claims[port] = session
        self._named[session] = name
        if receipt is not None:
            self._receipts[session] = receipt
        # Le regard finit quand la place est ACCORDÉE, pas à la demande: une
        # place refusée laisse la page devant l'image, et son regard continue.
        self.tablee.ne_regarde_plus(session, Fin.QUITTEE)
        self.tablee.assis(session, login, port, name)

    def release(self, session: str, raison: Fin) -> None:
        """Forgets every pad THIS session claimed.

        Cette session-là et pas toutes celles du même nom: fermer un onglet ne
        doit pas libérer la manette que la même personne tient sur son autre
        machine.

        La raison est OBLIGATOIRE: c'est elle que le journal des parties écrit
        à la fin de la place, et une valeur par défaut aurait fait dire
        « déconnectée » à un changement de jeu sans que rien ne le montre.
        """
        self._rend(session, raison)
        self.tablee.ne_regarde_plus(session, raison)

    def _rend(self, session: str, raison: Fin) -> None:
        """Tout ce que `release` oublie, sauf le regard au journal des parties."""
        self.tablee.leve(session, raison)
        self._claims = {port: who for port, who in self._claims.items() if who != session}
        self._named.pop(session, None)
        self._receipts.pop(session, None)
        self._watching.discard(session)
        self._au_menu.discard(session)

    def watch(self, session: str, login: str | None = None, pseudo: str = "") -> bool:
        """Rend la place et confirme le mode spectateur, même à la première annonce.

        `login` ouvre un regard au journal des parties (D12): le carnet commun
        dit qui regardait. Une annonce répétée garde le regard ouvert.
        """
        changed = session not in self._watching or self.seat_of(session) is not None
        self._rend(session, Fin.QUITTEE)
        self._watching.add(session)
        self.tablee.regarde(session, login, pseudo)
        return changed

    def forget_absent(self, live: Container[str]) -> list[int]:
        """Rend les places dont la session n'est plus là. Dit lesquelles.

        # Pourquoi ça ne peut pas attendre la déconnexion

        Une page qui recharge ouvre sa nouvelle socket AVANT que l'ancienne soit
        déclarée partie. Le worker, lui, a déjà réattribué le port: il ne compte
        que les tuyaux vivants. Pendant cette fenêtre, la nouvelle annonce
        tombait sur une place que l'ancienne tenait encore, `SeatTaken` était
        levée, et personne ne rattrapait rien — le gestionnaire mourait avant de
        prévenir la salle, qui restait donc sur l'affichage d'avant.

        Rendre d'abord ce qui est mort transforme ce conflit en non-événement.

        # Ce que ça ne fait PAS

        Rendre une place que quelqu'un tient encore. C'est le jumeau qui compte:
        un balayage qui viderait tout passerait l'essai du dessus et arracherait
        la manette de quelqu'un en train de jouer.
        """
        gone = [at for at, who in self._claims.items() if who not in live]
        self.tablee.oublie_regards(live)
        self._watching = {sid for sid in self._watching if sid in live}
        for at in gone:
            self.release(self._claims[at], Fin.DECONNECTEE)
        return gone

    def rename(self, session: str, now: str) -> None:
        """Une place suit son occupant quand il change de pseudo.

        Sans ça, changer de pseudo laisserait une manette retenue au nom de
        quelqu'un qui n'existe plus.
        """
        if session in self._named:
            self._named[session] = now

    def holder_of(self, port: int) -> str | None:
        """La session qui tient cette place."""
        return self._claims.get(port)

    def asked(self, port: int, asker: str, now: float | None = None) -> None:
        """Retient qui demande cette place, en attendant la réponse."""
        self._asks[port] = (asker, monotonic() if now is None else now)

    def take_ask(self, port: int, now: float | None = None) -> str | None:
        """Rend qui demandait, et oublie la demande. Rien si elle a expiré.

        Une demande sans réponse s'éteint au bout de `ASK_LASTS`. Sans ça, un
        « oui » tapé cinq minutes plus tard téléporterait une manette au milieu
        d'une partie, et celui qui avait demandé aurait oublié depuis longtemps
        qu'il avait demandé.

        Le temps est **monotone** et pas l'heure: régler l'horloge de la machine
        ne doit pas faire expirer ou ressusciter une demande.
        """
        found = self._asks.pop(port, None)
        if found is None:
            return None
        asker, when = found
        elapsed = (monotonic() if now is None else now) - when
        return None if elapsed > ASK_LASTS else asker

    def free(self, port: int) -> None:
        """Libère une place, parce que celui qui la tenait la cède."""
        session = self._claims.pop(port, None)
        if session is not None:
            self.tablee.leve(session, Fin.REMPLACEE)
            self._au_menu.discard(session)

    def menu(self, session: str, ouvert: bool) -> bool:
        """Cette session dit avoir ouvert ou refermé son menu. Rend si ça change.

        La marque tombe aussi quand la session part ou perd sa place (`release`,
        `free`): une page qui se ferme sans refermer son menu ne doit pas laisser
        « au menu » sur quelqu'un qui joue sur un autre appareil.
        """
        avant = session in self._au_menu
        if ouvert:
            self._au_menu.add(session)
        else:
            self._au_menu.discard(session)
        return avant != ouvert

    def seat_of(self, session: str) -> int | None:
        """La place que cette session tient, s'il y en a une."""
        for port, who in self._claims.items():
            if who == session:
                return port
        return None

    def announced(self, session: str, port: int | None, receipt: str | None) -> bool:
        """Une réaffirmation identique n'est pas un nouveau geste à journaliser."""
        if port is None:
            return session in self._watching and receipt is None
        return self.seat_of(session) == port and self._receipts.get(session) == receipt

    def _tenues(self, people: PeopleController | None) -> tuple[dict[str, int], dict[str, bool]]:
        """La place de chaque personne de cette salle, et qui attend encore la sienne.

        La place d'une personne se trouve par ses SESSIONS: le nom ne suffit
        pas, deux appareils d'une même personne portent le même. Une personne
        attend sa place tant qu'une de ses sessions n'a ni place ni annonce
        « aucune manette ».
        """
        sessions = people.sessions(self.numero) if people else {}
        held = {
            login_or_name: port
            for login_or_name, siennes in sessions.items()
            for session in siennes
            if (port := self.seat_of(session)) is not None
        }
        pending = {
            identity: identity not in held and any(sid not in self._watching for sid in siennes)
            for identity, siennes in sessions.items()
        }
        return held, pending

    def place_du_chef(self, people: PeopleController) -> int | None:
        """La manette que tient qui choisit le jeu, ou rien.

        Par ses sessions, comme `Room.owner.seat`, jamais par son pseudo: deux
        personnes au même pseudo n'ont pas la même manette, et l'accueil pose
        la couronne sur la bonne (30 novembre 2026).
        """
        boss = people.owner(self.numero)
        if boss is None:
            return None
        held, _ = self._tenues(people)
        return held.get(boss[0] or boss[1])

    def regardent(self, people: PeopleController) -> list[str]:
        """Les pseudos de ceux qui regardent sans manette, une fois par personne.

        Sans aucune question au worker: c'est ce que l'accueil lit pour chaque
        salle à chaque liste. Quelqu'un qui attend encore sa manette n'est pas
        un spectateur; un pseudo vide se dit « quelqu'un », jamais l'adresse.
        """
        held, pending = self._tenues(people)
        return [
            name or "quelqu'un"
            for login, name in people.present(self.numero)
            if (login or name) not in held and not pending.get(login or name, True)
        ]

    async def describe(self, people: PeopleController | None = None) -> Room:
        """Toute la salle, telle qu'une page a besoin de la dessiner.

        Les présents sont tenus ensemble pour toutes les salles, donc ils sont lus
        sous le numéro de CE contrôleur: sans lui, les joueurs d'une salle
        apparaîtraient dans la liste d'une autre, et son chef pourrait être
        désigné par quelqu'un qui n'y est même pas.
        """
        salle = self.numero
        library, running = await self.library()
        seats = self.seats()
        present = people.present(salle) if people else []
        boss = people.owner(salle) if people else None
        held, pending = self._tenues(people)
        au_menu = {
            identity: any(sid in self._au_menu for sid in siennes)
            for identity, siennes in (people.sessions(salle) if people else {}).items()
        }
        if self.preparation and not self.preparation.synchronise(
            [(seat.port, seat.claim, seat.player) for seat in seats if seat.claim is not None],
            solo=any(
                self.preparation.names(game) and CONSOLES.solo(game.console) for game in library
            ),
        ):
            self.preparation = None
        room = Room(
            preparation=self.preparation,
            name=self._settings.room_name,
            game=running,
            library=library,
            dernier_jeu=self.dernier_jeu(library),
            partie=self._partie,
            lancement=self._lancement_vu(people),
            seats=seats,
            # Un repère, jamais l'adresse: cet état part vers toutes les pages.
            # `moi` reste faux ici; `Room.vue_par` le pose pour chaque page.
            owner=(
                Person(
                    name=boss[1],
                    id=people.repere(boss[0]) if people else None,
                    seat=held.get(boss[0] or boss[1]),
                    seat_pending=pending.get(boss[0] or boss[1], True),
                    au_menu=au_menu.get(boss[0] or boss[1], False),
                )
                if boss
                else None
            ),
            people=[
                Person(
                    name=name,
                    id=people.repere(login) if people else None,
                    seat=held.get(login or name),
                    seat_pending=pending.get(login or name, True),
                    au_menu=au_menu.get(login or name, False),
                )
                for login, name in present
            ],
            ask_lasts=ASK_LASTS,
            media_url=self._settings.worker_public_url,
            demarrage_rate=self._rate,
        )
        # Le numéro que la préparation reprend, pour la seule page de qui la
        # prépare (`Room.vue_par`): ni la préparation ni la salle publiées ne
        # le portent (contrats.md §3.6).
        prepare = self.preparation
        if prepare is not None and prepare.save == 2 and prepare.par and people:
            repere = people.repere(prepare.par)
            room._preparation_de = (repere, prepare.numero) if repere else None
        return room


def _dernier(retenu: JeuRetenu | None, library: list[Game]) -> DernierJeu | None:
    """Le jeu retenu, titré par la bibliothèque, ou rien s'il n'y est plus."""
    if retenu is None:
        return None
    jeu = next((game for game in library if game.key == retenu.cle), None)
    if jeu is None or jeu.key is None:
        return None
    return DernierJeu(
        cle=jeu.key, titre=jeu.name, quand=datetime.fromtimestamp(retenu.choisi, tz=UTC)
    )


def _instant_ms(brut: object) -> int | None:
    """Une heure murale en millisecondes publiée par le worker, ou rien."""
    return brut if type(brut) is int and brut > 0 else None


def partie_vue(payload: object, maintenant: float) -> PartieVue:
    """Les jalons d'une réponse `/roms`, ou trois « on ne sait pas ».

    Un worker d'avant le 23 novembre 2026 ne publie pas `depuis_ms`: tout est
    rien, jamais faux. Avec lui, l'absence de `moteur` ou de `image_ms` veut
    dire « pas encore ».
    """
    if not isinstance(payload, dict) or (depuis := _instant_ms(payload.get("depuis_ms"))) is None:
        return PartieVue()
    age = maintenant - depuis / 1000
    return PartieVue(
        lance=payload.get("moteur") == "lance",
        image=_instant_ms(payload.get("image_ms")) is not None,
        depuis_s=int(age) if age >= 0 else None,
    )


def jeu_joue(game: Game) -> JeuJoue:
    """Le jeu tel que le journal des parties le nomme.

    Le seul endroit qui traduit un jeu de la bibliothèque en jeu du journal. Sa
    clé est son nom de fichier (ADR D23); un worker qui ne la publie pas laisse
    le titre seul désigner le jeu (voir `JeuJoue.identite`).
    """
    return JeuJoue(cle=game.key, console=game.console, titre=game.name)


def _game(index: int, entry: object) -> Game:
    """Un jeu, tel que le worker le décrit.

    Deux formes acceptées: un nom seul, qui est ce que le worker disait avant
    d'apprendre à lire les jaquettes, et un objet qui porte aussi ce que le
    disque dit de lui-même.
    """
    if isinstance(entry, str):
        return Game(index=index, name=entry)
    if isinstance(entry, dict):
        key = entry.get("key")
        return Game(
            index=index,
            # Un texte ou rien: un worker d'avant le 21 novembre 2026 n'en
            # publie pas, et la page retombe alors sur la position.
            key=key if isinstance(key, str) and key else None,
            name=str(entry.get("name", "")),
            guide=guide_for(str(entry.get("name", "")), str(entry.get("console", "?"))),
            maker=entry.get("maker"),
            about=entry.get("about"),
            art=bool(entry.get("art", False)),
            console=str(entry.get("console", "?")),
        )
    return Game(index=index, name=str(entry))
