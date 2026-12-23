"""La boucle de la boîte noire: relever, écouter les pages, capturer.

Une seule règle domine toutes les autres: la boîte noire ne doit JAMAIS s'arrêter
ni ralentir une partie. Une exception dans un tour est journalisée, comptée, et le
tour suivant a lieu. Les captures tournent sur un fil à part, pour que les relevés
continuent pendant les dix secondes d'un profil. Une chute demandée pendant qu'une
autre capture tourne attend au plus `ATTENTE_MAX`; une capture périodique, elle,
est sautée, puisque la suivante viendra.

# Les blocages de la carte graphique

Depuis le 3 décembre 2026, la boucle lit aussi le noyau (`noyau.py`): chaque
blocage de la carte et chaque rafale de défauts de page s'écrit dans les relevés
(« carte graphique »), avec le processus nommé et sa salle. Un blocage demande
une capture « reset-gpu », qui a sa PROPRE pause et sa propre attente: une
capture de chute ne fait jamais taire un blocage, ni l'inverse. Le 2 décembre,
le blocage de 13:42:43 tombait cinq secondes après celui de 13:42:38: les deux
s'écrivent, et le second se lit dans la capture du premier, qui garde les lignes
du noyau jusqu'à sa fin.
"""

import logging
import signal
import subprocess  # lancer le perf roulant est le travail de ce module
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

import httpx

from nel3ab_control.boite_noire.capture import Capteur
from nel3ab_control.boite_noire.conservation import balayer_captures
from nel3ab_control.boite_noire.declencheur import Chute, Declencheur, Suiveur
from nel3ab_control.boite_noire.liaisons import Liaisons, Places
from nel3ab_control.boite_noire.manette_en_attente import SuiviManettes
from nel3ab_control.boite_noire.noyau import (
    Episode,
    Lecteur,
    LigneNoyau,
    SuiveurNoyau,
    attribuer,
    delais_du_module,
    en_clair,
)
from nel3ab_control.boite_noire.ralentissements import Ralentissements
from nel3ab_control.boite_noire.releve import Racines, Releveur
from nel3ab_control.boite_noire.resume import DELAI, Partie, Resumeur
from nel3ab_control.boite_noire.roulant import Roulant
from nel3ab_control.identity import TAILSCALED
from nel3ab_control.journal import Journal, _zone
from nel3ab_control.settings import Settings

_log = logging.getLogger(__name__)

#: Combien de temps une chute peut attendre qu'une capture en cours se termine.
#: Au-delà, la mesure prise ne dirait plus rien de la chute qui l'a demandée.
ATTENTE_MAX = timedelta(seconds=60)

#: La raison d'une capture demandée par un blocage de la carte graphique: le nom
#: de son dossier finit ainsi. « reset GPU » à l'écran.
RAISON_RESET = "reset-gpu"


class _Releve(Protocol):
    def moteur_en_cours(self) -> bool: ...

    def prendre(self, avec_allocateur: bool = True) -> dict[str, Any]: ...


class _Soumission(Protocol):
    """Ce que la boucle demande à un exécuteur: soumettre, et savoir si c'est fini."""

    def submit(self, fn: Callable[..., Any], /, *args: Any) -> Future[Any]: ...


class _Capture(Protocol):
    def capturer(
        self,
        raison: str,
        moteur: dict[str, Any],
        quand: datetime,
        details: dict[str, Any],
        avant: Any = None,
    ) -> Any: ...


@dataclass
class _Vue:
    """Une partie en cours, ou finie et pas encore résumée."""

    salle: int
    moteur: str
    debut: datetime
    dernier: datetime
    noyau: str | None


class BoiteNoire:
    """Un tour de boucle à la fois; `tour` rend combien de secondes attendre."""

    def __init__(
        self,
        reglages: Settings,
        releveur: _Releve,
        capteur: _Capture,
        journal: Journal,
        suiveur: Suiveur,
        declencheur: Declencheur,
        executeur: _Soumission,
        horloge: Callable[[], float] = time.monotonic,
        murale: Callable[[], datetime] | None = None,
        roulant: Roulant | None = None,
        resumeur: Resumeur | None = None,
        noyau: SuiveurNoyau | None = None,
        lecteur: Lecteur | None = None,
        liaisons: Liaisons | None = None,
        manettes: SuiviManettes | None = None,
    ) -> None:
        self._reglages = reglages
        self._liaisons = liaisons
        self._ralentissements = Ralentissements()
        self._manettes = manettes
        self._releveur = releveur
        self._capteur = capteur
        self._journal = journal
        self._suiveur = suiveur
        self._declencheur = declencheur
        self._executeur = executeur
        self._roulant = roulant
        self._horloge = horloge
        zone = _zone(reglages.journal_zone)
        self._murale = murale or (lambda: datetime.now(tz=zone))
        self._dernier_allocateur = float("-inf")
        # Pas de capture périodique au démarrage du service: dix minutes de partie
        # d'abord. Le premier banc, le 14 septembre 2026, en déclenchait une à chaque
        # redémarrage, et elle a fait sauter la capture d'une vraie chute.
        self._dernier_profil = horloge()
        self._attente: tuple[Chute, dict[str, Any] | None, datetime] | None = None
        self._jour_balaye: str | None = None
        self._en_cours: Future[Any] | None = None
        self._resumeur = resumeur
        #: Les parties en cours, par pid du moteur, et celles finies à résumer.
        self._vues: dict[int, _Vue] = {}
        self._finies: list[_Vue] = []
        self._noyau = noyau
        self._lecteur = lecteur or (Lecteur() if noyau is not None else None)
        #: Les moteurs du relevé précédent: ceux d'avant une ligne du noyau.
        self._precedents: list[dict[str, Any]] = []
        #: La dernière capture « reset-gpu » demandée, par salle (`None` hors
        #: salle). À part des pauses du déclencheur: voir l'en-tête du module.
        self._derniers_resets: dict[int | None, datetime] = {}
        #: Les captures de blocage qui attendent la fin d'une autre, par salle.
        self._attentes_reset: dict[
            int | None, tuple[dict[str, Any] | None, dict[str, Any], datetime]
        ] = {}

    def tour(self) -> float:
        maintenant = self._murale()
        t = self._horloge()
        # Le noyau AVANT le relevé: une ligne lue ici a été reçue avant lui, et un
        # moteur que ce relevé voit, né avant la ligne, est le processus qu'elle
        # nomme (`noyau.attribuer`).
        lues, etats = self._noyau.nouvelles(maintenant) if self._noyau else ([], [])
        # Jamais pendant une partie, sauf si on le demande. Mesuré le 14 septembre 2026 sur
        # Mario Tennis à quatre: chaque lecture de `amdgpu_vram_mm` et `amdgpu_gem_info`
        # coupait l'image une centaine de millisecondes. Une lecture toutes les deux
        # secondes a fait 48 trous de plus de 33 ms en une minute, zéro sans la boîte noire.
        permis = (
            not self._releveur.moteur_en_cours() or self._reglages.boite_noire_debugfs_en_partie
        )
        avec_allocateur = (
            permis and t - self._dernier_allocateur >= self._reglages.boite_noire_allocateur_s
        )
        if avec_allocateur:
            self._dernier_allocateur = t
        ligne = self._releveur.prendre(avec_allocateur=avec_allocateur)
        self._relever_liaisons(ligne, maintenant)
        if self._noyau is not None:
            # Écrit à chaque relevé: un trou dans le suivi se voit sur la ligne
            # même qui en souffre, et son coût se lit à côté du sien.
            ligne["noyau_suivi"] = self._noyau.suivi
            cout = self._noyau.cout_ms()
            if cout is not None:
                ligne.setdefault("boite_noire", {})["noyau_ms"] = cout
        self._journal.write("relevé", when=maintenant, **ligne)
        for etat in etats:
            self._journal.write(str(etat.pop("quoi")), when=maintenant, **etat)

        moteurs = [moteur for moteur in ligne.get("moteurs") or [] if isinstance(moteur, dict)]
        self._ralentissements.relever(maintenant, ligne.get("liaisons", []), moteurs)
        for lue in self._suiveur.nouvelles(maintenant):
            if self._declencheur.lire(lue):
                incident = self._ralentissements.lire(lue)
                if incident is not None:
                    self._journal.write("ralentissement", when=maintenant, **incident)
            if self._liaisons is not None:
                self._liaisons.lire(lue)
        if self._manettes is not None:
            for alerte in self._manettes.tour(moteurs):
                self._journal.write(
                    "manette manquante", when=maintenant, salle=alerte.salle, place=2
                )
        self._suivre_parties(maintenant, ligne.get("noyau"), moteurs)
        self._lire_noyau(lues, maintenant, moteurs, ligne.get("voisins_gpu") or {})
        # Le `perf` roulant suit la partie en cours et s'arrête avec elle: une
        # machine au repos n'a rien à profiler, et un `perf` oublié écrit un jour.
        if self._roulant is not None:
            premier = next(
                (
                    moteur
                    for moteur in moteurs
                    if moteur.get("fils") and self._roulant_permis(moteur)
                ),
                None,
            )
            if premier is None:
                self._roulant.arreter()
            else:
                self._roulant.suivre(premier)
        self._reprendre(maintenant, moteurs)
        for chute in self._declencheur.evaluer(maintenant):
            if chute.cause == "démarrage":
                # Le chargement d'un jeu: écrit, sans capture. Le 27 novembre 2026,
                # sa capture « gel » de 33 s a fait taire le vrai gel de 00:36:14.
                self._journal.write("démarrage", when=maintenant, chute=asdict(chute))
                continue
            moteur = self._moteur_de(chute.salle, moteurs)
            if moteur is None and self._tourne(chute.salle, moteurs):
                # Le moteur de la salle est là mais pas encore mesuré: le premier
                # relevé d'une partie n'a pas d'écarts. Le 21 novembre 2026, une
                # chute est tombée sur ce relevé; notée « impossible », elle a quand
                # même fait taire le déclencheur cinq minutes, et le gel de l'image
                # survenu quatre secondes plus tard n'a été capturé qu'à la sixième
                # minute. Elle attend donc le relevé suivant, comme une chute qui
                # arrive pendant une autre capture.
                self._attente = (chute, None, maintenant)
                self._journal.write(
                    "capture différée",
                    when=maintenant,
                    raison="chute",
                    chute=asdict(chute),
                    pourquoi="moteur pas encore mesuré",
                )
                continue
            self._demander("chute", moteur, maintenant, chute)
        periode = self._reglages.boite_noire_periode_profil_s
        attend = self._attente is not None or bool(self._attentes_reset)
        if moteurs and not attend and t - self._dernier_profil >= periode:
            moteur = self._moteur_de(None, moteurs)
            if moteur is not None and self._demander("periodique", moteur, maintenant, None):
                self._dernier_profil = t

        jour = maintenant.date().isoformat()
        if jour != self._jour_balaye:
            self._jour_balaye = jour
            balayer_captures(
                self._reglages.boite_noire_dir / "captures",
                self._reglages.boite_noire_jours,
                maintenant.date(),
            )
        self._precedents = moteurs
        pas = self._reglages
        return pas.boite_noire_pas_partie_s if moteurs else pas.boite_noire_pas_repos_s

    def _relever_liaisons(self, ligne: dict[str, Any], maintenant: datetime) -> None:
        """La liaison de chaque joueur, dans le relevé qui la date, avec son coût.

        Un échec s'écrit dans le relevé et ne le perd pas: le reste de la ligne
        dit la machine, et une liaison illisible ne doit pas la faire taire.
        """
        if self._liaisons is None:
            return
        debut = self._horloge()
        # Toute exception, comme la boucle du service: voir l'en-tête du module.
        try:
            ligne["liaisons"] = self._liaisons.prendre(maintenant)
        except Exception as erreur:
            ligne["liaisons_erreur"] = type(erreur).__name__
        cout = round((self._horloge() - debut) * 1000, 1)
        ligne.setdefault("boite_noire", {})["liaisons_ms"] = cout

    def _lire_noyau(
        self,
        lues: list[LigneNoyau],
        maintenant: datetime,
        moteurs: list[dict[str, Any]],
        voisins: dict[str, Any],
    ) -> None:
        """Écrit chaque épisode fermé, avec sa salle, et capture chaque blocage."""
        if self._lecteur is None:
            return
        episodes = [episode for ligne in lues for episode in self._lecteur.lire(ligne)]
        episodes += self._lecteur.fermer(maintenant)
        for episode in episodes:
            for processus in [episode.processus, *episode.defauts]:
                if processus and isinstance(processus.get("pid"), int):
                    processus.update(
                        attribuer(processus, episode.recu_s, moteurs, self._precedents, voisins)
                    )
            champs = episode.vers_journal()
            champs["texte"] = en_clair(champs)
            self._journal.write("carte graphique", when=episode.quand, **champs)
            if episode.genre == "blocage":
                self._reset(episode, champs, maintenant, moteurs)

    def _reset(
        self,
        episode: Episode,
        champs: dict[str, Any],
        maintenant: datetime,
        moteurs: list[dict[str, Any]],
    ) -> None:
        """La capture d'un blocage: celle de sa salle, ou de la machine hors salle."""
        processus = episode.processus or {}
        salle = processus.get("salle")
        salle = salle if isinstance(salle, int) and not isinstance(salle, bool) else None
        details = {
            "cause": "reset GPU",
            "texte": champs["texte"],
            "anneau": episode.anneau,
            "processus": episode.processus,
            "noyau_quand": episode.quand.isoformat(timespec="microseconds"),
        }
        retard = maintenant - episode.quand
        if retard > ATTENTE_MAX:
            # Lu après une reprise du suiveur: la machine d'il y a une minute n'est
            # plus là pour être profilée. L'épisode est écrit, lignes comprises.
            self._journal.write(
                "capture sautée",
                when=maintenant,
                raison=RAISON_RESET,
                details=details,
                pourquoi=f"blocage lu {retard.total_seconds():.0f} s après",
            )
            return
        derniere = self._derniers_resets.get(salle)
        pause = timedelta(seconds=self._reglages.boite_noire_pause_reset_s)
        if derniere is not None and maintenant - derniere < pause:
            self._journal.write(
                "capture sautée",
                when=maintenant,
                raison=RAISON_RESET,
                details=details,
                pourquoi=f"pause après la capture de {derniere:%H:%M:%S}",
            )
            return
        if salle in self._attentes_reset:
            self._journal.write(
                "capture sautée",
                when=maintenant,
                raison=RAISON_RESET,
                details=details,
                pourquoi="une capture de ce blocage attend déjà",
            )
            return
        moteur = self._moteur_du_reset(salle, moteurs)
        if moteur is None and salle is not None and self._tourne(salle, moteurs):
            # Le premier relevé d'une partie: comme une chute, il attend ses fils.
            self._attentes_reset[salle] = (None, details, maintenant)
            self._journal.write(
                "capture différée",
                when=maintenant,
                raison=RAISON_RESET,
                details=details,
                pourquoi="moteur pas encore mesuré",
            )
            return
        if moteur is None:
            self._journal.write(
                "capture impossible",
                when=maintenant,
                raison=RAISON_RESET,
                details=details,
                pourquoi="aucune partie mesurée",
            )
            return
        self._demander_reset(salle, moteur, maintenant, details)

    def _moteur_du_reset(
        self, salle: int | None, moteurs: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        """Le moteur que la capture d'un blocage profile.

        Celui de sa salle, ou celui du relevé d'avant quand il a fini avec le
        blocage. Hors salle, le premier moteur mesuré, SANS sa salle: la capture
        garde alors les journaux de toutes les salles, qui ont pu le subir.
        """
        if salle is not None:
            return self._moteur_de(salle, moteurs) or next(
                (
                    moteur
                    for moteur in self._precedents
                    if moteur.get("salle") == salle
                    and moteur.get("fils")
                    and not self._tourne(salle, moteurs)
                ),
                None,
            )
        premier = self._moteur_de(None, moteurs)
        return {**premier, "salle": None} if premier is not None else None

    def _demander_reset(
        self,
        salle: int | None,
        moteur: dict[str, Any],
        quand: datetime,
        details: dict[str, Any],
    ) -> None:
        if self._occupe():
            self._attentes_reset[salle] = (moteur, details, quand)
            self._journal.write(
                "capture différée", when=quand, raison=RAISON_RESET, details=details
            )
            return
        # Le tampon du `perf` roulant, quand il suit ce moteur: il tient les
        # secondes du blocage lui-même.
        roulant = self._roulant
        avant = (
            roulant.vider if roulant is not None and roulant.suivi() == moteur.get("pid") else None
        )
        self._en_cours = self._executeur.submit(
            self._capteur.capturer, RAISON_RESET, moteur, quand, details, avant
        )
        # La pause part de la capture DEMANDÉE, jamais d'une capture impossible
        # ou abandonnée: un échec ne doit pas faire taire le blocage suivant.
        self._derniers_resets[salle] = quand
        self._journal.write(
            "capture", when=quand, raison=RAISON_RESET, salle=salle, details=details
        )

    def _suivre_parties(
        self, maintenant: datetime, noyau: object, moteurs: list[dict[str, Any]]
    ) -> None:
        """Note le début et la fin de chaque partie, et en fait résumer les finies.

        Une partie est la vie d'un moteur d'une salle, d'un relevé à l'autre: elle
        commence au premier relevé qui le voit, et finit au dernier. Son résumé
        attend `DELAI` après la fin, et part sur l'exécuteur des captures: lire le
        journal du worker ne doit pas retenir la boucle. Une boîte noire qui
        redémarre en pleine partie la voit commencer à son redémarrage.
        """
        vivants: dict[int, dict[str, Any]] = {}
        for moteur in moteurs:
            pid, salle = moteur.get("pid"), moteur.get("salle")
            if isinstance(pid, int) and isinstance(salle, int) and not isinstance(salle, bool):
                vivants[pid] = moteur
        lu = noyau if isinstance(noyau, str) and noyau else None
        for pid, moteur in vivants.items():
            vue = self._vues.get(pid)
            if vue is None:
                self._vues[pid] = _Vue(
                    moteur["salle"], str(moteur.get("moteur")), maintenant, maintenant, lu
                )
            else:
                vue.dernier = maintenant
                vue.noyau = vue.noyau or lu
        for pid in [pid for pid in self._vues if pid not in vivants]:
            self._finies.append(self._vues.pop(pid))
        if self._resumeur is None:
            self._finies.clear()
            return
        for vue in [vue for vue in self._finies if maintenant - vue.dernier >= DELAI]:
            self._finies.remove(vue)
            suivante = min(
                (
                    autre.debut
                    for autre in [*self._vues.values(), *self._finies]
                    if autre.salle == vue.salle and autre.debut > vue.dernier
                ),
                default=None,
            )
            partie = Partie(vue.salle, vue.moteur, vue.debut, vue.dernier, vue.noyau, suivante)
            self._executeur.submit(self._resumeur.resumer, partie)

    def moteur_en_cours(self) -> bool:
        """Un émulateur tourne-t-il? Ce que la veille regarde au repos."""
        return self._releveur.moteur_en_cours()

    def _occupe(self) -> bool:
        return self._en_cours is not None and not self._en_cours.done()

    def _reprendre(self, maintenant: datetime, moteurs: list[dict[str, Any]]) -> None:
        """Lance la capture mise en attente, quand la précédente est finie et que
        le moteur de sa salle est mesuré: un blocage d'abord, puis une chute."""
        if self._occupe():
            return
        for salle, (moteur, details, quand) in list(self._attentes_reset.items()):
            if maintenant - quand > ATTENTE_MAX:
                del self._attentes_reset[salle]
                self._journal.write(
                    "capture abandonnée", when=maintenant, raison=RAISON_RESET, details=details
                )
                continue
            moteur = moteur or self._moteur_du_reset(salle, moteurs)
            if moteur is None:
                continue
            del self._attentes_reset[salle]
            self._demander_reset(salle, moteur, maintenant, details)
            return
        if self._attente is None:
            return
        chute, moteur, quand = self._attente
        if maintenant - quand > ATTENTE_MAX:
            self._attente = None
            self._journal.write(
                "capture abandonnée", when=maintenant, raison="chute", chute=asdict(chute)
            )
            return
        if moteur is None:
            moteur = self._moteur_de(chute.salle, moteurs)
            if moteur is None:
                return
        self._attente = None
        self._demander("chute", moteur, maintenant, chute)

    def _tourne(self, salle: int | None, moteurs: list[dict[str, Any]]) -> bool:
        """Vrai si un moteur de cette salle tourne, mesuré ou pas encore."""
        return any(salle is None or moteur.get("salle") == salle for moteur in moteurs)

    def _moteur_de(self, salle: int | None, moteurs: list[dict[str, Any]]) -> dict[str, Any] | None:
        """Le moteur de cette salle, ou le premier qui a des fils mesurés."""
        avec_fils = [moteur for moteur in moteurs if moteur.get("fils")]
        if salle is not None:
            return next((moteur for moteur in avec_fils if moteur.get("salle") == salle), None)
        return avec_fils[0] if avec_fils else None

    def _roulant_permis(self, moteur: dict[str, Any]) -> bool:
        """Faux pour un moteur de `boite_noire_roulant_sauf`.

        Le moteur Switch 2 y est: le perf roulant lui coûte 2,5 à 3,0 % sur le fil
        qui borne sa cadence (mesuré les 12 et 14 novembre 2026).
        """
        return moteur.get("moteur") not in self._reglages.boite_noire_roulant_sauf

    def _demander(
        self, raison: str, moteur: dict[str, Any] | None, quand: datetime, chute: Chute | None
    ) -> bool:
        details = asdict(chute) if chute else {}
        if moteur is None:
            self._journal.write("capture impossible", when=quand, raison=raison, chute=details)
            return False
        if self._occupe():
            if chute is not None:
                # Une chute se garde pour plus tard, une capture périodique se saute:
                # la prochaine viendra dans dix minutes, la chute ne reviendra peut-être pas.
                self._attente = (chute, moteur, quand)
                self._journal.write("capture différée", when=quand, raison=raison, chute=details)
            else:
                self._journal.write("capture sautée", when=quand, raison=raison, chute=details)
            return False
        # Le tampon ne part QU'avec une chute de salle: une capture périodique décrit
        # une machine qui va bien, et un gel de page aussi (voir `Chute.portee`).
        de_salle = chute is not None and chute.portee == "salle"
        avec_tampon = de_salle and self._roulant is not None and self._roulant_permis(moteur)
        avant = self._roulant.vider if (avec_tampon and self._roulant is not None) else None
        self._en_cours = self._executeur.submit(
            self._capteur.capturer, raison, moteur, quand, details, avant
        )
        self._journal.write(
            "capture", when=quand, raison=raison, salle=moteur.get("salle"), chute=details
        )
        return True


class _Arret(Protocol):
    def wait(self, timeout: float | None = None) -> bool: ...


def attendre(
    arret: _Arret,
    pas: float,
    veille: float,
    reveil: Callable[[], bool],
    horloge: Callable[[], float] = time.monotonic,
) -> bool:
    """Attend `pas` secondes, moins si `reveil` dit qu'un émulateur a démarré.

    Rend vrai quand le service doit s'arrêter. `reveil` n'est appelé qu'entre deux
    veilles, jamais à la fin du pas: pendant une partie, où le pas (deux secondes)
    ne dépasse pas la veille, il ne coûte donc rien de plus.
    """
    fin = horloge() + pas
    while True:
        reste = fin - horloge()
        if reste <= 0:
            return False
        if arret.wait(min(veille, reste)):
            return True
        if horloge() >= fin:
            return False
        if reveil():
            return False


def _lancer_roulant(argv: list[str]) -> "subprocess.Popen[bytes]":
    """Le `perf` roulant, détaché de la sortie du service.

    Sa sortie va dans un FICHIER et pas au néant. Le 17 septembre 2026, ce `perf`
    est mort à chaque démarrage et son silence a coûté une heure: un enregistreur
    qu'on croit armé est pire que pas d'enregistreur.
    """
    trace = Path(argv[argv.index("-o") + 1]).with_name("roulant.log")
    trace.parent.mkdir(parents=True, exist_ok=True)
    # En AJOUT: en écrasement, le message du `perf` qui vient de mourir est effacé
    # par celui qui le remplace, et le fichier est vide quand on vient le lire.
    sortie = trace.open("a", encoding="utf-8")
    return subprocess.Popen(  # noqa: S603 - programme fixe, arguments en tableau, pas de shell
        argv, stdout=sortie, stderr=subprocess.STDOUT
    )


def journaliser() -> None:
    """Le journal du service, sans les requêtes de `httpx`.

    `httpx` écrit chaque requête au niveau INFO, adresse comprise. Le
    6 décembre 2026, la première question à tailscaled après la mise en service
    a écrit l'adresse Tailscale d'un pair dans le journal du système, alors que
    la boîte noire n'écrit ni adresse ni compte (`liaisons.py`).
    """
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    for nom in ("httpx", "httpcore"):
        logging.getLogger(nom).setLevel(logging.WARNING)


def declencheur_depuis(reglages: Settings) -> Declencheur:
    """Le déclencheur que le service utilise, avec les seuils des réglages.

    Une fonction à part pour que le câblage ait son essai: la règle était juste
    le 11 novembre 2026, et c'est le seuil qu'on lui donnait qui ne l'était pas.
    """
    return Declencheur(
        seuil=reglages.boite_noire_seuil_images,
        seuil_gel_ms=reglages.boite_noire_seuil_gel_ms,
        plafonds=reglages.boite_noire_plafonds,
        plafonds_console=reglages.boite_noire_plafonds_console,
        part_plafond=reglages.boite_noire_part_plafond,
        pause_gel=timedelta(seconds=reglages.boite_noire_pause_gel_s),
        seuil_creux_ms=reglages.boite_noire_seuil_creux_ms,
    )


def noyau_depuis(reglages: Settings) -> SuiveurNoyau | None:
    """Le suiveur du noyau que le service lance, ou rien si le réglage l'éteint."""
    if not reglages.boite_noire_noyau:
        return None
    return SuiveurNoyau(reglages.boite_noire_dir / "noyau-suivi.log")


def main() -> None:  # pragma: no cover - la boucle réelle, prouvée par son unité en service
    """Le service: jusqu'à `SIGTERM`, sans jamais laisser une exception l'arrêter."""
    journaliser()
    reglages = Settings()
    zone = _zone(reglages.journal_zone)
    racines = Racines()
    releves = reglages.boite_noire_dir / "releves"
    sondes_manettes = ThreadPoolExecutor(max_workers=1, thread_name_prefix="manettes")
    # Réutiliser le client local. Si tailscaled tarde, garder le relevé TCP
    # sans trajet plutôt que de perdre le tour entier de deux secondes.
    routes = (
        httpx.Client(transport=httpx.HTTPTransport(uds=TAILSCALED), timeout=0.1)
        if reglages.boite_noire_liaisons
        else None
    )
    boite = BoiteNoire(
        reglages,
        Releveur(racines),
        Capteur(
            reglages.boite_noire_dir / "captures",
            racines,
            journal_salon=reglages.journal_dir,
            secondes=reglages.boite_noire_capture_s,
            debugfs=reglages.boite_noire_debugfs_en_partie,
        ),
        Journal(releves, reglages.boite_noire_jours, reglages.journal_zone),
        Suiveur(reglages.journal_dir, zone),
        declencheur_depuis(reglages),
        ThreadPoolExecutor(max_workers=1, thread_name_prefix="capture"),
        roulant=Roulant(reglages.boite_noire_dir / "roulant", lanceur=_lancer_roulant)
        if reglages.boite_noire_roulant
        else None,
        # Un résumé par partie, gardé sans limite: voir `resume`.
        resumeur=Resumeur(reglages.boite_noire_dir / "parties", reglages.journal_dir, zone),
        noyau=(noyau := noyau_depuis(reglages)),
        lecteur=Lecteur(delais_du_module()),
        manettes=SuiviManettes(reglages.boite_noire_dir, reglages.salles_dir, sondes_manettes),
        liaisons=Liaisons(Places(), port=reglages.boite_noire_liaisons_port, routes=routes)
        if reglages.boite_noire_liaisons
        else None,
    )
    arret = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: arret.set())
    signal.signal(signal.SIGINT, lambda *_: arret.set())
    erreurs: dict[str, int] = {}
    pas = 0.0
    veille = reglages.boite_noire_veille_s
    while not attendre(arret, pas, veille, boite.moteur_en_cours):
        try:
            pas = boite.tour()
        # Toute exception, et c'est voulu: une boîte noire qui s'arrête ne voit plus rien.
        except Exception as erreur:
            genre = type(erreur).__name__
            erreurs[genre] = erreurs.get(genre, 0) + 1
            if erreurs[genre] == 1:
                _log.exception("un tour a échoué; la boîte noire continue")
            pas = reglages.boite_noire_pas_repos_s
    if routes is not None:
        routes.close()
    sondes_manettes.shutdown(cancel_futures=True)
    if noyau is not None:
        noyau.arreter()
