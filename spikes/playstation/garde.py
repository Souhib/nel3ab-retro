#!/usr/bin/env python3
"""Le garde d'un moteur PlayStation: sortie horodatée, arrêt sur une ligne qui bloque la salle.

    python3 garde.py --journal F --pid N --etat F [--motif RE]... [--avertir RE]...
        [--suivre F]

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
    ) -> None:
        self.pid = pid
        self.etat = etat
        self.motifs = motifs
        self.avertir = avertir or []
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
        for motif in self.avertir:
            trouve = motif.search(ligne)
            if trouve:
                self.noter(ligne[trouve.start() :], ligne, source)
                return

    def noter(self, texte: str, ligne: str, source: str) -> None:
        """Un avertissement, une fois par texte, sans toucher au moteur."""
        with self.verrou:
            if texte in self.vus:
                return
            if len(self.vus) >= AVERTISSEMENTS_MAX:
                if not self.contenu.get("avertissements_omis"):
                    self.contenu["avertissements_omis"] = True
                    self.publier()
                return
            self.vus.add(texte)
            self.contenu.setdefault("avertissements", []).append(
                {"utc": maintenant_utc(), "ligne": ligne, "source": source}
            )
            self.publier()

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


def principal() -> int:
    analyse = argparse.ArgumentParser()
    analyse.add_argument("--journal", type=Path, required=True)
    analyse.add_argument("--pid", type=int, required=True)
    analyse.add_argument("--etat", type=Path, required=True)
    analyse.add_argument("--motif", action="append", default=[])
    analyse.add_argument("--avertir", action="append", default=[])
    analyse.add_argument("--suivre", type=Path)
    options = analyse.parse_args()
    garde = Garde(
        options.pid,
        options.etat,
        [re.compile(m) for m in options.motif],
        [re.compile(m) for m in options.avertir],
    )
    suiveur = None
    if options.suivre is not None:
        suiveur = threading.Thread(target=suivre, args=(garde, options.suivre), daemon=True)
        suiveur.start()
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
        sys.stdout.write(texte + "\n")
        sys.stdout.flush()
        garde.lire(texte, "sortie")
    # La sortie est fermée: le moteur s'arrête. Le fil qui suit le fichier finit
    # quand le processus a disparu; on lui laisse lire ses dernières lignes.
    if suiveur is not None:
        suiveur.join(timeout=DELAI_AVANT_KILL)
    return 0


if __name__ == "__main__":
    sys.exit(principal())
