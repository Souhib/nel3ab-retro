"""Les places tenues d'une salle, telles que le journal des parties les raconte.

Le contrôleur de salle tient QUI a quelle prise; ce module tient depuis QUAND,
pendant quel jeu, lancé par qui et dans quelle sauvegarde. Il écrit au journal
des parties (`nel3ab_control.parties`) un début et une fin pour chaque place.

Il est appelé par le contrôleur de salle à chaque changement de ses places, et
seulement par lui: c'est le seul qui les change, donc le seul endroit où une
fin de place ne peut pas être oubliée par un nouveau chemin.

# La sauvegarde de qui

Décision de Souhib, 21 novembre 2026: quand plusieurs personnes jouent, la
sauvegarde appartient à celle qui a lancé le jeu, sauf « tout débloqué », commune
à tout le monde. Chaque début de place retient donc le dernier lancement de CE
jeu dans cette salle. Un jeu qui tournait avant le salon n'a pas de lancement
connu: sa place le dit (`lance` vaut rien, la sauvegarde est inconnue), plutôt
que d'en inventer un.

# Qui regardait (D12, décision du 24 novembre 2026)

Le carnet commun dit à chacun avec qui il a joué et qui regardait. Une place
tenue le dit déjà; un spectateur n'en tient pas. Une session qui annonce
« aucune manette » ouvre donc un REGARD, écrit comme une place sans prise
(`regard_debut`, `regard_fin`), coupé aux mêmes moments: changement de jeu,
départ, fermeture, ou la place qu'elle prend. Sans identité, rien n'est écrit,
comme pour une place.

Chaque début porte le pseudo du moment: le carnet affiche le pseudo actuel
quand la personne en a choisi un, et celui-là sinon.
"""

import secrets
from collections.abc import Callable, Container
from dataclasses import dataclass
from time import monotonic

from nel3ab_control.parties import EMPLACEMENTS, Fin, JeuJoue, Parties, Sauvegarde, sauvegarde_de
from nel3ab_control.personnes import empreinte


@dataclass(frozen=True)
class Lancement:
    """Qui a lancé un jeu dans cette salle, et dans quelle sauvegarde."""

    #: L'empreinte de l'adresse de qui a lancé, ou rien sans identité.
    par: str | None
    pseudo: str
    jeu: JeuJoue
    sauvegarde: Sauvegarde
    #: L'adresse de qui a lancé, en mémoire seulement: jamais écrite au journal
    #: ni publiée. Elle sert à calculer son repère pour la salle (`Room.lancement`).
    login: str | None = None
    #: Combien de changements de jeu la salle avait vus à ce lancement.
    vus: int = 0
    #: Le numéro de la sauvegarde du lanceur, quand c'est elle (contrats.md §3.7).
    #: Écrit au journal des parties, jamais publié: les autres ne voient ni le
    #: nom ni le numéro d'une sauvegarde (réponse 6 du propriétaire).
    numero: int | None = None
    #: Quand le worker a pris ce lancement, sur l'horloge de la tablée.
    depuis: float = 0.0
    #: L'empreinte de la personne dont le worker écrit la sauvegarde, ou rien
    #: (« tout débloqué », la partie neuve commune, un chemin qui ne nomme
    #: personne). En mémoire seulement, pour « déjà en jeu »: le worker prend
    #: le verrou de cette personne. Ce n'est pas `par`: une page de banc lance
    #: sous l'identité du proxy sans écrire au journal des parties (`_joueur`),
    #: et le refus doit la voir quand même (labo Switch du 8 décembre 2026).
    personne: str | None = None

    def ligne(self) -> dict[str, str | None]:
        return {"empreinte": self.par, "pseudo": self.pseudo}


#: Combien de secondes un lancement que le worker a pris compte encore comme
#: « en route » tant que la bibliothèque de la salle ne montre pas son jeu.
#:
#: Le worker sort pour changer de jeu, systemd le relance deux secondes plus
#: tard (`RestartSec=2`), et le salon relit sa bibliothèque à chaque
#: diffusion: le nouveau jeu s'y lit en quelques secondes. Une minute laisse
#: une large marge sans qu'un worker mort bloque pour toujours le même jeu à
#: la même personne dans une autre salle. Un choix, pas une mesure: le verrou
#: du worker reste la règle (contrats.md §6.1), le salon n'en dit que la raison.
EN_ROUTE = 60.0


@dataclass(frozen=True)
class PlaceOuverte:
    """Une place dont le début est écrit et la fin pas encore."""

    id: str
    login: str
    port: int
    jeu: JeuJoue | None
    #: Sur l'horloge monotone: régler l'heure de la machine ne change pas une durée.
    depuis: float
    #: Le numéro du dernier ordre de changement de jeu au moment du début.
    generation: int
    #: Le pseudo au moment du début, écrit dans la ligne.
    pseudo: str = ""
    #: Un regard: la session regarde sans tenir de prise (`port` ne compte pas).
    regard: bool = False


class Tablee:
    """Les places ouvertes d'UNE salle, et leur trace durable."""

    def __init__(
        self, salle: int, parties: Parties, horloge: Callable[[], float] = monotonic
    ) -> None:
        self.salle = salle
        self._parties = parties
        self._horloge = horloge
        #: Session -> sa place ouverte. Une session tient une place au plus.
        self._ouvertes: dict[str, PlaceOuverte] = {}
        #: Session -> son regard ouvert, tant qu'elle regarde sans place.
        self._regards: dict[str, PlaceOuverte] = {}
        #: Session -> « est-ce sa première fois dans cette salle », pour l'état
        #: public. Gardé tant que la session tient sa place.
        self._premieres: dict[str, bool] = {}
        #: Le jeu qui tourne, d'après la dernière bibliothèque lue.
        self._jeu: JeuJoue | None = None
        self._jeu_connu = False
        #: Le dernier lancement de chaque jeu dans cette salle, par identité du jeu.
        self._lancements: dict[str, Lancement] = {}
        #: Compte les ordres de changement de jeu (lancer, fermer). Une place
        #: perdue après un tel ordre a perdu son jeu, pas sa prise.
        self._generation = 0
        #: Compte les changements de jeu VUS dans la bibliothèque, quel que soit
        #: le chemin qui les a faits. Voir `lancement_courant`.
        self._changements = 0
        #: Le dernier lancement, quel que soit son jeu. Voir `lancement_actif`.
        self._dernier: Lancement | None = None

    @property
    def parties(self) -> Parties:
        return self._parties

    def premiere(self, session: str | None) -> bool | None:
        """Vrai si cette session tient sa première place dans cette salle.

        Rien quand on ne sait pas: pas d'identité, une page de banc, ou un
        journal illisible. La page retombe alors sur sa propre mémoire.
        """
        if session is None:
            return None
        return self._premieres.get(session)

    def assis(self, session: str, login: str | None, port: int, pseudo: str = "") -> None:
        """Une session tient cette prise. Écrit un début si la place est nouvelle.

        Sans identité, rien n'est écrit: il n'y a pas de fichier à qui
        l'attribuer, et la session n'a pas de première fois connue.
        """
        ouverte = self._ouvertes.get(session)
        if ouverte is not None and ouverte.port == port:
            return
        if ouverte is not None:
            self.leve(session, Fin.QUITTEE)
        if login is None:
            self._premieres.pop(session, None)
            return
        deja = self._parties.deja_assis(login, self.salle)
        if deja is None:
            self._premieres.pop(session, None)
        else:
            self._premieres[session] = not deja
        self._commence(session, login, port, self._jeu, pseudo)

    def regarde(self, session: str, login: str | None, pseudo: str = "") -> None:
        """Une session regarde sans place. Écrit un début de regard s'il est nouveau.

        Une page redit « aucune manette » à chaque reconnexion de sa socket:
        un regard déjà ouvert continue, il ne recommence pas.
        """
        if login is None or session in self._regards:
            return
        self._regards[session] = self._ouvre(login, None, self._jeu, pseudo, regard=True)

    def oublie_regards(self, vivantes: Container[str]) -> None:
        """Termine le regard des sessions qui ne sont plus là."""
        for session in [session for session in self._regards if session not in vivantes]:
            self.ne_regarde_plus(session, Fin.DECONNECTEE)

    def ne_regarde_plus(self, session: str, raison: Fin) -> None:
        """Le regard de cette session se termine. Rien si elle ne regardait pas."""
        ouvert = self._regards.pop(session, None)
        if ouvert is not None:
            self._termine(ouvert, raison)

    def leve(self, session: str, raison: Fin) -> None:
        """La place de cette session se termine. Rien si elle n'en tenait pas."""
        self._premieres.pop(session, None)
        ouverte = self._ouvertes.pop(session, None)
        if ouverte is not None:
            self._termine(ouverte, raison)

    def perdue(self, session: str) -> Fin:
        """Pourquoi le worker a repris la prise de cette session.

        Après un ordre de changement de jeu, c'est le jeu qui a changé: le
        worker redémarre et redonne toutes les prises. Sans ordre, quelqu'un
        d'autre a eu cette prise.
        """
        ouverte = self._ouvertes.get(session)
        if ouverte is not None and ouverte.generation < self._generation:
            return Fin.JEU_CHANGE
        return Fin.REMPLACEE

    def jeu(self, courant: JeuJoue | None) -> None:
        """Le jeu qui tourne, lu à chaque bibliothèque. Un changement coupe les places.

        Chaque place ouverte sur un autre jeu se termine (« jeu changé ») et
        reprend aussitôt sur le nouveau, sans changer de prise ni de première
        fois. Le premier jeu lu remplace aussi un jeu inconnu: une place prise
        avant la première bibliothèque n'était pas « sur le menu ».
        """
        if self._jeu_connu and courant == self._jeu:
            return
        self._jeu, self._jeu_connu = courant, True
        self._changements += 1
        for session, ouverte in list(self._ouvertes.items()):
            if ouverte.jeu == courant:
                continue
            del self._ouvertes[session]
            self._termine(ouverte, Fin.JEU_CHANGE)
            self._commence(session, ouverte.login, ouverte.port, courant, ouverte.pseudo)
        for session, ouvert in list(self._regards.items()):
            if ouvert.jeu == courant:
                continue
            self._termine(ouvert, Fin.JEU_CHANGE)
            self._regards[session] = self._ouvre(
                ouvert.login, None, courant, ouvert.pseudo, regard=True
            )

    def lance(
        self,
        login: str | None,
        pseudo: str,
        jeu: JeuJoue,
        emplacement: int | None,
        numero: int | None = None,
        personne: str | None = None,
    ) -> None:
        """Quelqu'un a lancé ce jeu, et le worker a pris l'ordre.

        `emplacement` est le code de la préparation, ou rien pour un lancement
        qui ne passe pas par elle et ne nomme donc personne au worker. La ligne
        `lancement` va au fichier de qui lance, s'il a une identité. `numero`
        est celui de la sauvegarde de qui lance: la ligne `lancement` et les
        débuts de place qui suivent le portent quand la partie s'écrit dans SA
        sauvegarde. Rien, ou une sauvegarde qui n'est pas la sienne: le n°1,
        comme une ligne d'avant les numéros.

        `personne` est l'identité que le worker a reçue sur la ligne, `login`
        par défaut. Elle diffère pour une page de banc: `login` vaut rien (rien
        au journal), et la partie s'écrit pourtant dans la sauvegarde de la
        personne du proxy.
        """
        sauvegarde = sauvegarde_de(emplacement, login)
        numero = (numero or 1) if sauvegarde is Sauvegarde.LANCEUR else None
        personne = login if personne is None else personne
        verrou = sauvegarde_de(emplacement, personne) is Sauvegarde.LANCEUR
        self._generation += 1
        lancement = Lancement(
            par=empreinte(login) if login else None,
            pseudo=pseudo,
            jeu=jeu,
            sauvegarde=sauvegarde,
            login=login,
            vus=self._changements,
            numero=numero,
            depuis=self._horloge(),
            personne=empreinte(personne) if personne and verrou else None,
        )
        self._lancements[jeu.identite()] = lancement
        self._dernier = lancement
        if login is not None:
            self._parties.ecrire(
                login,
                "lancement",
                salle=self.salle,
                jeu=jeu.ligne(),
                emplacement=EMPLACEMENTS[emplacement] if emplacement is not None else None,
                sauvegarde=sauvegarde.value,
                **({"numero": numero} if numero is not None else {}),
            )

    def lancement_courant(self) -> Lancement | None:
        """Qui a lancé le jeu qui tourne, et dans quelle sauvegarde, ou rien.

        Rien quand aucun jeu ne tourne, quand le salon n'a vu aucun lancement de
        ce jeu (il tournait avant le redémarrage du salon), et quand le jeu a
        changé plus d'une fois depuis ce lancement: revenu ensuite par un chemin
        qui ne passe pas par le salon, il n'a pas été lancé par cette personne.
        Un lancement attend UN changement, celui vers son jeu, ou aucun quand on
        relance le jeu qui tourne déjà.
        """
        if not self._jeu_connu or self._jeu is None:
            return None
        lancement = self._lancements.get(self._jeu.identite())
        if lancement is None or self._changements - lancement.vus > 1:
            return None
        return lancement

    def lancement_actif(self) -> Lancement | None:
        """Le lancement qui tient, ou va tenir, le jeu de cette salle.

        `lancement_courant`, ou le dernier lancement que le worker a pris quand
        la bibliothèque ne montre pas encore son jeu: le worker redémarre. Sans
        ce second cas, une autre salle de la même personne lancerait le même jeu
        dans les secondes qui suivent sans que le salon le voie, et choisirait
        le même numéro (contrats.md §3.4, §6.1). Un lancement en route le reste
        au plus `EN_ROUTE` secondes, et jusqu'au premier changement de jeu vu
        après lui.
        """
        courant = self.lancement_courant()
        if courant is not None:
            return courant
        dernier = self._dernier
        if (
            dernier is None
            or dernier.vus != self._changements
            or self._horloge() - dernier.depuis > EN_ROUTE
        ):
            return None
        return dernier

    def arrete(self) -> None:
        """Le jeu a été fermé: les prises que le worker reprend ont perdu leur jeu."""
        self._generation += 1

    def fermee(self) -> None:
        """La salle ferme: toutes ses places se terminent."""
        for session in list(self._ouvertes):
            self.leve(session, Fin.SALLE_FERMEE)
        for session in list(self._regards):
            self.ne_regarde_plus(session, Fin.SALLE_FERMEE)
        self._jeu, self._jeu_connu = None, False

    def ouvertes(self, login: str) -> dict[str, float]:
        """Les places ouvertes de cette personne: leur `id`, et leurs secondes."""
        maintenant = self._horloge()
        return {
            ouverte.id: max(0.0, maintenant - ouverte.depuis)
            for ouverte in self._ouvertes.values()
            if ouverte.login == login
        }

    def toutes(self) -> dict[str, float]:
        """Chaque place et chaque regard ouverts, de tout le monde: `id` et secondes.

        Pour le carnet commun: la place d'un autre, encore tenue, recouvre la
        mienne. Les `id` sont des jetons tirés au hasard, sans adresse.
        """
        maintenant = self._horloge()
        return {
            ouverte.id: max(0.0, maintenant - ouverte.depuis)
            for ouverte in (*self._ouvertes.values(), *self._regards.values())
        }

    def _commence(
        self, session: str, login: str, port: int, jeu: JeuJoue | None, pseudo: str
    ) -> None:
        self._ouvertes[session] = self._ouvre(login, port, jeu, pseudo)
        self._parties.assis(login, self.salle)

    def _ouvre(
        self, login: str, port: int | None, jeu: JeuJoue | None, pseudo: str, regard: bool = False
    ) -> PlaceOuverte:
        """Écrit le début d'une place, ou d'un regard quand `port` est rien."""
        lancement = self._lancements.get(jeu.identite()) if jeu else None
        ouverte = PlaceOuverte(
            id=secrets.token_hex(8),
            login=login,
            port=port or 0,
            jeu=jeu,
            depuis=self._horloge(),
            generation=self._generation,
            pseudo=pseudo,
            regard=regard,
        )
        if regard:
            self._parties.ecrire(
                login,
                "regard_debut",
                id=ouverte.id,
                salle=self.salle,
                jeu=jeu.ligne() if jeu else None,
                pseudo=pseudo,
            )
            return ouverte
        self._parties.ecrire(
            login,
            "place_debut",
            id=ouverte.id,
            salle=self.salle,
            place=port,
            jeu=jeu.ligne() if jeu else None,
            lance=lancement.ligne() if lancement else None,
            sauvegarde=(lancement.sauvegarde if lancement else Sauvegarde.INCONNUE).value,
            pseudo=pseudo,
            **({"numero": lancement.numero} if lancement and lancement.numero else {}),
        )
        return ouverte

    def _termine(self, ouverte: PlaceOuverte, raison: Fin) -> None:
        self._parties.ecrire(
            ouverte.login,
            "regard_fin" if ouverte.regard else "place_fin",
            id=ouverte.id,
            salle=self.salle,
            secondes=round(max(0.0, self._horloge() - ouverte.depuis), 1),
            raison=raison.value,
        )
