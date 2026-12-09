"""Un contrôleur par salle, et l'adresse qui va avec.

Le salon n'en connaissait qu'une, par une adresse écrite dans son unité. Le
12 septembre 2026, cette adresse est restée sur l'ancienne salle unique après la
bascule: le salon rendait 503 sur toute la salle, donc plus de places, plus de
noms, plus d'annonce de démarrage. Une adresse écrite à la main pour une salle
parmi trois est une erreur qui attend son heure.

Ici, l'adresse se DÉDUIT du numéro, comme les ports du modèle d'unité et comme
le routage du proxy. Il n'y a plus qu'un seul endroit où le savoir.

Chaque salle garde son contrôleur: il tient ses places, ses reçus et sa dernière
bibliothèque, qui ne veulent rien dire pour la salle d'à côté.
"""

import httpx
from anyio import Lock, create_task_group

from nel3ab_control.api.controllers.rooms import RoomController
from nel3ab_control.api.controllers.salles import SALLES, SalleInconnue, adresse, controle
from nel3ab_control.demarrages import Demarrages
from nel3ab_control.parties import Parties
from nel3ab_control.settings import Settings
from nel3ab_control.worker import tient_verrou


class Salons:
    """Les contrôleurs de salle, un par numéro, créés au premier besoin."""

    def __init__(
        self, settings: Settings, client: httpx.AsyncClient, parties: Parties | None = None
    ) -> None:
        self._settings = settings
        self._client = client
        #: Le journal des parties, UN pour toutes les salles: il retient en
        #: mémoire où chacun s'est déjà assis.
        self.parties = parties or Parties(settings.parties_dir, settings.journal_zone)
        #: Les durées de démarrage, UNES pour toutes les salles: un jeu démarre
        #: à la même vitesse dans la salle 1 et dans la salle 3.
        self.demarrages = Demarrages(settings.demarrages_file)
        self._par_numero: dict[int, RoomController] = {}
        #: Un verrou par personne, commun aux salles. Voir `verrou`.
        self._verrous: dict[str, Lock] = {}

    def pour(self, numero: int) -> RoomController:
        """Le contrôleur de cette salle.

        Le MÊME à chaque appel, et c'est tout l'intérêt: un contrôleur neuf
        oublierait qui tient quelle manette, donc chaque page en ferait repartir
        les places de zéro.
        """
        if numero not in SALLES:
            raise SalleInconnue(numero)
        if numero not in self._par_numero:
            self._par_numero[numero] = RoomController(
                self._reglages(numero), self._client, numero, self.parties, self.demarrages
            )
        return self._par_numero[numero]

    def poser(self, numero: int, controleur: RoomController) -> None:
        """Utilise CE contrôleur pour cette salle.

        Existe pour les essais, qui montent un worker de papier et doivent que
        le salon parle au leur: sans ce point d'entrée, ils posaient leur
        contrôleur à côté du registre, le salon en fabriquait un autre, et les
        deux regardaient des salles différentes sans que rien ne le dise. C'est
        exactement la panne qu'on vient de corriger, en plus discret.

        Refuse un contrôleur né pour une autre salle. Il décrirait les présents
        de son propre numéro sous celui-ci, c'est-à-dire les gens d'une autre
        salle, sans que rien ne le montre.
        """
        if numero not in SALLES:
            raise SalleInconnue(numero)
        if controleur.numero != numero:
            raise ValueError(
                f"ce contrôleur décrit la salle {controleur.numero}, pas la salle {numero}"
            )
        self._par_numero[numero] = controleur

    def _reglages(self, numero: int) -> Settings:
        """Les réglages du salon, pointés sur CETTE salle."""
        return self._settings.model_copy(
            update={"worker_url": adresse(numero), "worker_control": controle(numero)}
        )

    def fermee(self, numero: int) -> None:
        """Cette salle vient d'être fermée: ses places ouvertes se terminent.

        Sans fabriquer de contrôleur pour une salle que personne n'a ouverte:
        il n'y aurait aucune place à fermer, et le contrôleur ferait interroger
        un worker éteint une fois par seconde.
        """
        controleur = self._par_numero.get(numero)
        if controleur is not None:
            controleur.tablee.fermee()

    def eveilles(self) -> list[tuple[int, RoomController]]:
        """Les salles dont quelqu'un s'est déjà occupé, par numéro croissant.

        Seulement celles-là: fabriquer un contrôleur pour une salle que personne
        n'a ouverte ferait interroger un worker qui n'existe pas, une fois par
        seconde, pour rien.
        """
        return sorted(self._par_numero.items())

    async def salle_tenant_verrou(self, sauf: int, dev: int, ino: int) -> int | None:
        """Interroge les workers sans réveiller les contrôleurs après un redémarrage."""
        trouve = None

        async def lire(numero: int, port: str) -> None:
            nonlocal trouve
            if await tient_verrou(port, dev, ino):
                trouve = numero
                groupe.cancel_scope.cancel()

        async with create_task_group() as groupe:
            for numero in SALLES:
                if numero == sauf:
                    continue
                connue = self._par_numero.get(numero)
                port = connue.settings.worker_control if connue is not None else controle(numero)
                groupe.start_soon(lire, numero, port)
        return trouve

    def verrou(self, empreinte: str) -> Lock:
        """Le verrou de cette personne, le même pour toutes les salles (contrats.md §3.4).

        Tenu par un lancement de la vérification « déjà en jeu » jusqu'à
        `RoomController.lance`, en passant par le choix du numéro et l'ordre au
        worker. Sans lui, deux salles d'une même personne choisiraient le même
        numéro au même instant: chacune lit le disque avant que l'autre l'ait
        dit au salon. Par empreinte, jamais par pseudo: deux personnes au même
        pseudo ne s'attendent pas. Un verrou par personne venue: quelques
        dizaines d'objets pour la vie du salon.
        """
        if empreinte not in self._verrous:
            self._verrous[empreinte] = Lock()
        return self._verrous[empreinte]
