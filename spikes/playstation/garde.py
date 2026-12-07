#!/usr/bin/env python3
"""Le garde d'un moteur PlayStation: sortie horodatée, arrêt sur une ligne qui bloque la salle.

    python3 garde.py --journal F --pid N --etat F [--motif RE]... [--avertir RE]...
        [--suivre F] [--reglage NOM RE ATTENDU ECART MANQUE]... [--reglage-delai S]
        [--reglage-delai-de NOM S]... [--suiveur-des-places PID DEPART]

Lit la sortie du moteur sur l'entrée standard. Chaque ligne repart telle quelle
vers la sortie (le journal du conteneur, que `keep_crash` garde quand le moteur
ne finit pas sur 0), et s'écrit dans `--journal` précédée de l'heure UTC et de
l'horloge monotone du conteneur, comme spikes/xbox360/horodate.py.

POURQUOI un garde. Au labo, le 2 décembre 2026, un démarrage raté de PCSX2 a
ouvert une boîte modale dans 15 essais sur 15, et celui de RPCS3 une fenêtre
« Fatal Error » d'un autre processus: aucune ne se ferme seule, et la salle
restait figée jusqu'à son arrêt forcé (30 s, code 137). Le garde lit la ligne
qui l'annonce (`--motif`, dans la sortie ou dans le fichier `--suivre`, car
RPCS3 écrit dans son propre journal), écrit pourquoi dans `--etat`, puis
arrête le moteur.

POURQUOI SIGVTALRM. Le moteur sort alors sur 154 (128 + 26), un code qu'aucun
autre ne donne: PCSX2 0, 1, 134 ou 137 au labo, RPCS3 0 ou 134, shadPS4 0, 133
ou 255, Docker 125 à 127, python3 1 ou 2, un arrêt forcé 137. Son action par
défaut termine le processus sans fichier core, et aucun des trois moteurs ne la
capte (pas vérifié dans leurs sources: s'il survit 5 s, SIGKILL suit, et
`--etat` le dit).

POURQUOI des avertissements. Une ligne d'un `--avertir` qui n'est pas d'un
`--motif` est notée dans `--etat`, sans arrêter le moteur. Au labo, la boîte
« Failed to write MEC file » de PCSX2 est passée sans trace dans 5 essais sur 5,
cachée sous le jeu, et chaque arrêt de la salle a été forcé ensuite. Une boîte
pendant une partie ne justifie pas de l'arrêter: elle doit seulement se lire
après coup. Chaque texte n'est noté qu'une fois, compté depuis le début du
motif: l'heure que PCSX2 met devant (« [    0.3383] ») ne fait pas un nouveau
texte. Au-delà de `AVERTISSEMENTS_MAX` textes, le garde dit qu'il en a omis.

POURQUOI des réglages vérifiés. Un `--reglage NOM RE ATTENDU ECART MANQUE`
lit la valeur que le moteur dit APPLIQUER (le groupe de RE), à chaque ligne
qui la donne et sur toute la partie, et la compare à ATTENDU. RPCS3 écrit sa
configuration appliquée dans son journal 0,088 à 0,137 s après son départ (40
journaux du labo, 2 et 3 décembre 2026), et une partie que le jeu relance
l'écrit de nouveau. Une autre valeur, ou aucune ligne dans les
`--reglage-delai` secondes du départ ou avant la fin du moteur, est notée dans
`--etat` (avec `reglage`, `lu` et `attendu`) et dite sur une ligne de la
sortie, une fois par valeur, que ECART (une autre valeur) ou MANQUE (aucune
ligne) termine: ce que ça risque, et sous quelle décision. Le moteur n'est PAS
arrêté. Ce que ça coûte, pour le mode de shaders de RPCS3: l'interpréteur a
bloqué la carte partagée dans 6 essais sur 6 en 17 minutes (ADR D72), chaque
blocage tenait les autres clients de la carte jusqu'à 2 s,
et au labo l'encodeur VAAPI qui jouait le voisin est mort dans 2 des 3
blocages qui remplissaient la carte. Ce qu'un arrêt coûterait: chaque partie
PS3 refusée dès qu'une ligne change de forme (une mise à jour de RPCS3 qui
renomme la valeur ou le champ), alors qu'un garde n'arrête un moteur que
devant une boîte que personne ne peut fermer, sa pratique depuis le 2 décembre
2026. Depuis le 3 décembre (ADR D74), la boîte noire nomme chaque blocage de la
carte avec sa salle: avec cet avertissement, on sait si le blocage d'une salle
PS3 tombait sous un autre mode que le sien. Depuis le 4 décembre 2026 (ADR
D75), rpcs3.sh vérifie de la même façon le fichier de réglages du jeu que
RPCS3 dit appliquer, quand la salle en a écrit un: un autre chemin, ou aucune
ligne, est dit, et la partie continue avec ce que RPCS3 a choisi.
`--reglage-delai-de NOM S` donne à un seul réglage son propre délai: la
connexion à RPCN d'une salle LittleBigPlanet en ligne vient bien après la
configuration au premier départ d'un emplacement, qui compile (1:08 et 3:08 au
labo final du 7 décembre 2026), quand le mode de shaders se lit en 0,1 s.

POURQUOI le suiveur des places. `--suiveur-des-places PID DEPART` nomme le
suiveur de manettes_branchees.py (ADR D85) que le lanceur a mis en place, par son
numéro et son heure de départ (le champ 22 de /proc/PID/stat, qui distingue un
numéro resservi). Un suiveur qui finit avant le moteur ne suit plus `seats`: tué
par un signal, il laisse les nœuds ou les liens comme ils étaient, et une place
prise ensuite n'aurait pas de manette pour le jeu; sorti sur une exception, il a
tout rebranché, et le jeu revoit les quatre manettes d'avant D85. Le garde le
note dans `--etat` et le dit sur la sortie, une fois; la partie continue. Le
suiveur ne finit de lui-même qu'APRÈS le moteur (il attend sa fin), et le garde
regarde le moteur après le suiveur: la fin d'une partie ne donne pas d'alerte.
Relecture du 7 décembre 2026: avant, ce cas ne laissait aucune trace.

`--etat` n'existe que si le garde a quelque chose à dire. `avertissements`
liste les lignes notées (heure UTC, ligne entière, source); `signal`, `ligne`,
`source` et `utc` au premier niveau ne sont là que si le garde a arrêté le
moteur.

Le garde ne lève jamais d'exception sur une ligne illisible: il remplace les
octets invalides, et un journal qu'il ne peut pas écrire n'arrête pas la partie.
Une écriture refusée (disque plein, erreur du disque) l'abandonne pour le reste
de la partie, le dit une fois sur la sortie, et le garde continue de relayer:
s'il mourait, le moteur prendrait SIGPIPE à sa ligne suivante et la salle
finirait sur 141, un code qu'aucune règle n'attend (relecture du 2 décembre
2026, journal lié à /dev/full).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import signal
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

#: Le temps laissé au moteur pour finir sur SIGVTALRM avant SIGKILL.
DELAI_AVANT_KILL = 5.0
#: Le rythme de lecture du fichier suivi, et de la recherche du processus.
PAS = 0.1
#: Les textes d'avertissement distincts que `--etat` garde. Il se réécrit entier
#: à chaque nouveau texte: la borne le garde à quelques Kio même si un moteur
#: variait le sien à chaque ligne. Le labo en a vu un par départ (5 sur 5).
AVERTISSEMENTS_MAX = 16


def maintenant_utc() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class Garde:
    def __init__(
        self,
        pid: int,
        etat: Path,
        motifs: list[re.Pattern[str]],
        avertir: list[re.Pattern[str]] | None = None,
        reglages: list[tuple[str, re.Pattern[str], str, str, str]] | None = None,
    ) -> None:
        self.pid = pid
        self.etat = etat
        self.motifs = motifs
        self.avertir = avertir or []
        self.reglages = reglages or []
        #: Les réglages dont une ligne a dit la valeur appliquée.
        self.reglages_lus: set[str] = set()
        self.verrou = threading.Lock()
        self.declenche = False
        #: Ce que `--etat` dit, réécrit entier sous le verrou: la sortie et le
        #: fichier suivi peuvent écrire en même temps.
        self.contenu: dict = {}
        self.vus: set[str] = set()

    def vivant(self) -> bool:
        """Le moteur tourne encore. Un zombie n'est plus un moteur: son parent
        (supervise.py, ou le test) ne le relève qu'après la fin de ce garde, qui
        tient la sortie standard ouverte; l'attendre bloquerait les deux."""
        try:
            stat = Path(f"/proc/{self.pid}/stat").read_text()
        except FileNotFoundError:
            return False
        except OSError:
            stat = ""
        # Le champ après le nom entre parenthèses, qui peut contenir des espaces.
        return stat.rpartition(")")[2].split()[:1] != ["Z"]

    def lire(self, ligne: str, source: str) -> None:
        if any(motif.search(ligne) for motif in self.motifs):
            self.arreter(ligne, source)
            return
        for nom, motif, attendu, ecart, _manque in self.reglages:
            trouve = motif.search(ligne)
            if trouve:
                lu = trouve.group(1).strip()
                with self.verrou:
                    self.reglages_lus.add(nom)
                if lu != attendu:
                    self.mauvais_reglage(nom, lu, attendu, ecart, ligne, source)
                return
        for motif in self.avertir:
            trouve = motif.search(ligne)
            if trouve:
                self.noter(ligne[trouve.start() :], ligne, source)
                return

    def noter(self, texte: str, ligne: str, source: str, **plus: object) -> bool:
        """Un avertissement, une fois par texte, sans toucher au moteur.

        Rend vrai s'il est noté pour la première fois."""
        with self.verrou:
            if texte in self.vus:
                return False
            if len(self.vus) >= AVERTISSEMENTS_MAX:
                if not self.contenu.get("avertissements_omis"):
                    self.contenu["avertissements_omis"] = True
                    self.publier()
                return False
            self.vus.add(texte)
            self.contenu.setdefault("avertissements", []).append(
                {"utc": maintenant_utc(), "ligne": ligne, "source": source, **plus}
            )
            self.publier()
            return True

    def mauvais_reglage(
        self, nom: str, lu: str, attendu: str, ecart: str, ligne: str, source: str
    ) -> None:
        """Une valeur appliquée qui n'est pas l'attendue: notée, et dite sur la sortie."""
        if self.noter(f"{nom}: {lu}", ligne, source, reglage=nom, lu=lu, attendu=attendu):
            self.dire(f"garde: RPCS3 applique « {nom}: {lu} » au lieu de « {attendu} »: {ecart}")

    def reglages_manquants(self, quand: str, noms: frozenset[str] | None = None) -> None:
        """Les réglages (tous, ou ceux de `noms`) dont aucune ligne n'a dit la valeur
        appliquée `quand`."""
        if self.declenche:
            return
        for nom, _motif, attendu, _ecart, manque in self.reglages:
            if noms is not None and nom not in noms:
                continue
            with self.verrou:
                lu = nom in self.reglages_lus
            ligne = f"aucune ligne « {nom} » {quand}"
            if not lu and self.noter(
                f"{nom}: aucune ligne", ligne, "garde", reglage=nom, lu=None, attendu=attendu
            ):
                self.dire(f"garde: RPCS3 n'a écrit aucune ligne « {nom} » {quand}: {manque}")

    def suiveur_parti(self, pid: int) -> None:
        """Le suiveur des places a fini avant le moteur: noté, et dit une fois."""
        texte = "le suiveur des places s'est arrêté avant le moteur"
        if self.noter(texte, texte, "garde", suiveur=pid):
            self.dire(
                f"garde: {texte}: prendre ou quitter une place ne change plus rien pour le "
                "jeu, les manettes restent comme il les a laissées (ADR D85, voir "
                "manettes-branchees.err)"
            )

    def dire(self, texte: str) -> None:
        """Une ligne sur la sortie du moteur: le journal du conteneur la garde, la
        capture de la boîte noire et `plantages/` aussi."""
        with self.verrou:
            sys.stdout.write(texte + "\n")
            sys.stdout.flush()

    def arreter(self, ligne: str, source: str) -> None:
        with self.verrou:
            if self.declenche:
                return
            self.declenche = True
        recu = {
            "utc": maintenant_utc(),
            "ligne": ligne,
            "source": source,
            "signal": "SIGVTALRM",
        }
        self.ecrire(recu)
        sys.stdout.write(f"garde: moteur arrêté sur « {ligne} » ({source})\n")
        sys.stdout.flush()
        try:
            os.kill(self.pid, signal.SIGVTALRM)
        except ProcessLookupError:
            return
        limite = time.monotonic() + DELAI_AVANT_KILL
        while self.vivant() and time.monotonic() < limite:
            time.sleep(PAS)
        if self.vivant():
            self.ecrire({**recu, "signal": "SIGKILL"})
            with contextlib.suppress(ProcessLookupError):
                os.kill(self.pid, signal.SIGKILL)

    def ecrire(self, recu: dict) -> None:
        """L'arrêt au premier niveau, à côté des avertissements déjà notés."""
        with self.verrou:
            self.contenu.update(recu)
            self.publier()

    def publier(self) -> None:
        """Réécrit `--etat`; l'appelant tient le verrou."""
        try:
            self.etat.write_text(json.dumps(self.contenu, ensure_ascii=False) + "\n")
        except OSError as erreur:
            sys.stdout.write(f"garde: état non écrit ({erreur})\n")


def suivre(garde: Garde, chemin: Path) -> None:
    """Lit `chemin` ligne à ligne tant que le moteur vit, dès qu'il existe."""
    while not chemin.exists():
        if not garde.vivant():
            return
        time.sleep(PAS)
    with chemin.open("rb") as fichier:
        reste = b""
        while True:
            bloc = fichier.read()
            if bloc:
                reste += bloc
                *lignes, reste = reste.split(b"\n")
                for brute in lignes:
                    # RPCS3 ouvre son journal par une marque d'ordre des octets.
                    texte = brute.decode("utf-8", "replace").lstrip("﻿").rstrip("\r")
                    garde.lire(texte, str(chemin))
            elif not garde.vivant():
                return
            else:
                time.sleep(PAS)


def depart_du_processus(pid: int) -> int | None:
    """L'heure de départ de `pid` (champ 22 de /proc/PID/stat, en tops d'horloge), ou None
    s'il n'existe plus ou n'est plus qu'un zombie."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    champs = stat.rpartition(")")[2].split()
    if champs[:1] == ["Z"]:
        return None
    return int(champs[19])


def veiller_le_suiveur(garde: Garde, pid: int, depart: int) -> None:
    """Le suiveur des places tant que le moteur vit: dit une fois s'il part avant lui.

    Le suiveur d'abord, le moteur ensuite: un suiveur qui finit normalement a vu le
    moteur fini, et le garde le voit fini aussi."""
    while True:
        if depart_du_processus(pid) != depart:
            if garde.vivant():
                garde.suiveur_parti(pid)
            return
        if not garde.vivant():
            return
        time.sleep(PAS)


def principal() -> int:
    analyse = argparse.ArgumentParser()
    analyse.add_argument("--journal", type=Path, required=True)
    analyse.add_argument("--pid", type=int, required=True)
    analyse.add_argument("--etat", type=Path, required=True)
    analyse.add_argument("--motif", action="append", default=[])
    analyse.add_argument("--avertir", action="append", default=[])
    analyse.add_argument("--suivre", type=Path)
    analyse.add_argument(
        "--reglage",
        nargs=5,
        action="append",
        default=[],
        metavar=("NOM", "RE", "ATTENDU", "ECART", "MANQUE"),
    )
    analyse.add_argument("--reglage-delai", type=float, default=60.0)
    analyse.add_argument(
        "--reglage-delai-de", nargs=2, action="append", default=[], metavar=("NOM", "S")
    )
    analyse.add_argument(
        "--suiveur-des-places", nargs=2, type=int, metavar=("PID", "DEPART"), default=None
    )
    options = analyse.parse_args()
    noms = {nom for nom, *_ in options.reglage}
    delais = dict.fromkeys(noms, options.reglage_delai)
    for nom, secondes in options.reglage_delai_de:
        if nom not in noms:
            analyse.error(f"--reglage-delai-de {nom}: aucun --reglage de ce nom")
        delais[nom] = float(secondes)
    garde = Garde(
        options.pid,
        options.etat,
        [re.compile(m) for m in options.motif],
        [re.compile(m) for m in options.avertir],
        [
            (nom, re.compile(motif), attendu, ecart, manque)
            for nom, motif, attendu, ecart, manque in options.reglage
        ],
    )
    suiveur = None
    if options.suivre is not None:
        suiveur = threading.Thread(target=suivre, args=(garde, options.suivre), daemon=True)
        suiveur.start()
    if options.suiveur_des_places is not None:
        threading.Thread(
            target=veiller_le_suiveur, args=(garde, *options.suiveur_des_places), daemon=True
        ).start()
    minuteries = []
    for delai in sorted(set(delais.values())):
        concernes = frozenset(nom for nom, son_delai in delais.items() if son_delai == delai)
        minuterie = threading.Timer(
            delai, garde.reglages_manquants, args=(f"en {delai:g} s", concernes)
        )
        minuterie.daemon = True
        minuterie.start()
        minuteries.append(minuterie)
    try:
        journal = options.journal.open("a", buffering=1, encoding="utf-8", errors="replace")
    except OSError as erreur:
        sys.stdout.write(f"garde: journal horodaté non écrit ({erreur})\n")
        journal = None
    for brute in sys.stdin.buffer:
        texte = brute.decode("utf-8", "replace").rstrip("\n")
        maintenant = maintenant_utc()
        if journal is not None:
            try:
                journal.write(f"{maintenant} {time.monotonic():.3f} {texte}\n")
            except OSError as erreur:
                sys.stdout.write(f"garde: journal horodaté abandonné ({erreur})\n")
                # La fermeture vide le tampon de la ligne refusée, et échoue pareil.
                with contextlib.suppress(OSError):
                    journal.close()
                journal = None
        garde.dire(texte)
        garde.lire(texte, "sortie")
    # La sortie est fermée: le moteur s'arrête. Le fil qui suit le fichier finit
    # quand le processus a disparu; on lui laisse lire ses dernières lignes.
    if suiveur is not None:
        suiveur.join(timeout=DELAI_AVANT_KILL)
    for minuterie in minuteries:
        minuterie.cancel()
    if garde.reglages:
        garde.reglages_manquants("avant la fin du moteur")
    return 0


if __name__ == "__main__":
    sys.exit(principal())
