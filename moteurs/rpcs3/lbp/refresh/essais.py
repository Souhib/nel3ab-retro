"""Les essais C# de notre Refresh et leurs mutants, dans le conteneur du SDK (ADR D84).

    /usr/bin/python3 -B -m moteurs.rpcs3.lbp.refresh.essais [--archive A] [--cache DOSSIER] \\
        [--mutants M1,M12] [--sans-suite] [--sans-mutants]

À lancer à chaque changement de la retouche (`0001-chiffres-de-l-archive.patch`), de ses essais
(`0002-essais.patch`), des vecteurs partagés (`vecteurs-chiffres.json`) ou de ce fichier. Hors de
la porte `local`: il faut Docker, le SDK et PostgreSQL par empreinte déjà sur la machine, et le
réseau pour la restauration NuGet. Le 7 décembre 2026: 19 min 18 s en tout, dont la suite
entière (583 essais) en 2 min 10 s, et de 13 s à 2 min 16 s d'essais par mutant (un mutant qui
fait taire le travail de fond attend la borne de 90 s de son essai).

1. La source: l'archive de la révision 4060ec45 (`--archive`, ou téléchargée une fois dans le
   cache et refusée si son SHA-256 n'est pas `construire.ARCHIVE_SHA256`), vérifiée et retouchée
   par les fonctions de `construire.py`, puis les essais (`0002-essais.patch`, `patch --fuzz=0`).
2. La restauration NuGet de la solution, sans l'audit (comme le Dockerfile), dans le conteneur du
   SDK sur le réseau par défaut: la seule étape qui a le réseau. Les paquets restent dans le cache.
3. Un PostgreSQL d'essai (l'image de l'atelier), en `--network none`. Les essais tournent dans le
   SDK, dans l'espace réseau de ce PostgreSQL (`--network container:`): aucun réseau Docker, aucune
   sortie. `NEL3AB_ESSAI_PG` dit le serveur aux essais (`ContainerPool` de `0002-essais.patch`),
   `NEL3AB_VECTEURS_CHIFFRES` les vecteurs partagés avec `services.lire_chiffres`,
   `NEL3AB_LICENCE` un fichier qui tient le `LicenseText` que `preparer.py` écrit (`LICENCE`), que
   les essais du texte d'accueil lisent.
4. La suite entière de Refresh (`--sans-suite` la saute): verte, et chacun des essais nel3ab
   (ESSAIS_NEL3AB) lu « Passed » dans le rapport TRX.
5. Chaque mutant de MUTANTS (`--sans-mutants` les saute), un à la fois sur la même source: les
   essais nel3ab doivent échouer, sans erreur de compilation, et au moins sur les essais qu'il
   nomme. Le fichier est rendu tel quel après chaque mutant, même interrompu.

Chaque conteneur: `--pull=never`, `--cap-drop=ALL`, `no-new-privileges`, le compte de la machine,
une limite de mémoire et de processus, et l'étiquette ETIQUETTE dont la valeur nomme ce passage
(pid, départ du processus, hasard). Ils sont retirés à la fin, même sur une erreur ou un signal;
un passage tué (SIGKILL) laisse les siens, que le passage suivant retire s'ils nomment un
processus disparu. Rien n'est écrit hors du cache, qui garde les journaux, les rapports TRX et
`rapport.json` de chaque passage.

Sortie: 0 tout est vert et chaque mutant tué; 1 un essai rouge ou un mutant vivant; 10 refusé
avant tout conteneur; 11 une commande a échoué.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from moteurs.rpcs3.lbp import preparer
from moteurs.rpcs3.lbp.refresh import construire

ICI = Path(__file__).resolve().parent
ROUGE, REFUS, ECHEC = 1, 10, 11

ESSAIS = ICI / "0002-essais.patch"
VECTEURS = ICI / "vecteurs-chiffres.json"
CACHE = Path.home() / ".cache/nel3ab/refresh-essais"
ARCHIVE_URL = f"{construire.DEPOT_AMONT}/archive/{construire.REVISION}.tar.gz"
#: Le PostgreSQL des services de l'atelier (`services.IMAGES["postgres"]`), déjà sur la machine.
POSTGRES = "postgres@sha256:266d3c257594e195b309ae9d1805e54c788f1d7b375f56bf6c367aac6c917e7b"
PREFIXE = "nel3ab-refresh-essais"
ETIQUETTE = "nel3ab.refresh-essais"
SERVEUR_PG = "Host=127.0.0.1;Port=5432;Username=refresh;Maximum Pool Size=20"
PROJET = "RefreshTests.GameServer/RefreshTests.GameServer.csproj"
FILTRE_NEL3AB = "FullyQualifiedName~Nel3ab"
TRX = "{http://microsoft.com/schemas/VisualStudio/TeamTest/2010}"

#: Les essais nel3ab de `0002-essais.patch`: chacun doit être lu « Passed ».
ESSAIS_NEL3AB = (
    "ArchiveCountersAreAddedAndRanked",
    "WithoutTheVariableRefreshIsUpstream",
    "APlayAfterTheArchiveCountsOnceAfterRecalculation",
    "ALevelAbsentFromTheFileKeepsUpstreamCounts",
    "TheStatisticsJobRecalculatesOnceWhenTheArchiveArrivesAndWhenItLeaves",
    "Lbp1ShowsTheArchiveStarRating",
    "AFileThatCannotBeUsedStopsTheStartup",
    "ARatingAfterTheArchiveKeepsTheArchiveThumbs",
    "CoolLevelsFollowTheArchive",
    "TheSharedVectorsGetTheAnswerNel3abExpects",
    "TheDefaultProviderGivesTheArchiveToEveryContext",
    "TheRealServerReadsTheVariableAndGivesTheArchiveToItsJob",
    "WithoutTheVariableTheRealServerIsUpstream",
    "AFileTheRealServerRefusesStopsItBeforeItsDatabase",
    "TheEulaIsOurLicenseTextThenRefreshNotices",
    "TheEulaKeepsTheDiscordLinesWhenSet",
)

STATISTIQUES = "Refresh.Database/GameDatabaseContext.Statistics.cs"
ARCHIVE_CS = "Refresh.Database/Nel3ab/ArchiveLevelStatistics.cs"
FOURNISSEUR = "Refresh.Database/GameDatabaseProvider.cs"
SERVEUR = "Refresh.GameServer/RefreshGameServer.cs"
REPONSE = "Refresh.Interfaces.Game/Types/Levels/GameMinimalLevelResponse.cs"
ACCUEIL = "Refresh.Interfaces.Game/Endpoints/Handshake/WelcomeEndpoints.cs"
#: La ligne de l'exploitant et la ligne vide avant elle, telles que l'amont les écrit: la retouche
#: les retire (décision du propriétaire du 7 décembre 2026, ADR D84), M17 les remet.
EXPLOITANT_CS = (
    "        builder.AppendLine();\n"
    '        builder.AppendLine($"{config.InstanceName} is operated by {contact.AdminName}, who '
    'you can email at {contact.EmailAddress}.");\n'
)
#: La première ligne du commentaire que la retouche met à leur place.
EXPLOITANT_NEL3AB = (
    "        // nel3ab: upstream's « {InstanceName} is operated by {AdminName}, "
    "who you can email at\n"
)
#: La ligne Discord de l'exploitant, que la retouche garde: M18 la retire avec l'autre.
DISCORD_CS = (
    "        if (contact.AdminDiscordUsername != null)\n"
    '            builder.AppendLine($"Alternatively, you can also contact '
    '{contact.AdminDiscordUsername} on Discord.");\n'
)
REFUS_CS = (
    "            this.Logger.LogCritical(RefreshContext.Startup, \"nel3ab: chiffres de l'archive "
    'refusés, Refresh ne démarre pas: " + ex.Message);\n'
    "            this.Logger.Dispose();\n"
)


class Mutant(NamedTuple):
    """Un défaut de la retouche: des remplacements dans un fichier (chaque texte remplacé y est
    une seule fois), et les essais qui doivent le voir."""

    ident: str
    but: str
    fichier: str
    remplacements: tuple[tuple[str, str], ...]
    attendus: tuple[str, ...]


#: M1 à M11: ceux du labo du 7 décembre 2026 (`refresh-archive/outils/mutants_cs.py`). M12 à M16:
#: le câblage que la relecture du même jour a trouvé sans essai (le fournisseur par défaut, la
#: variable, la sortie sur un fichier refusé) et la note après l'archive. M17 et M18: le texte
#: d'accueil, la ligne de l'exploitant remise, ou la ligne Discord retirée avec elle.
MUTANTS = (
    Mutant(
        "M1",
        "la base n'est pas ajoutée (comptes)",
        STATISTIQUES,
        (("        this.AddArchiveCounts(level); // nel3ab\n", ""),),
        ("ArchiveCountersAreAddedAndRanked",),
    ),
    Mutant(
        "M2",
        "sans fichier, une version qui n'est pas celle de l'amont",
        STATISTIQUES,
        (
            (
                "this._archive?.StatisticsVersion ?? LevelStatisticsVersion;",
                "this._archive?.StatisticsVersion ?? LevelStatisticsVersion + 1;",
            ),
        ),
        ("WithoutTheVariableRefreshIsUpstream",),
    ),
    Mutant(
        "M3",
        "le plus grand des deux au lieu de la somme",
        STATISTIQUES,
        (("(int)Math.Min((long)live + archived, int.MaxValue)", "Math.Max(live, archived)"),),
        ("APlayAfterTheArchiveCountsOnceAfterRecalculation",),
    ),
    Mutant(
        "M4",
        "un niveau absent du fichier reçoit les chiffres d'un autre",
        ARCHIVE_CS,
        (
            (
                "public ArchiveLevelCounts? Get(string rootResource) => "
                "this._levels.GetValueOrDefault(rootResource);",
                "public ArchiveLevelCounts? Get(string rootResource) => "
                "this._levels.GetValueOrDefault(rootResource) ?? this._levels.Values.First();",
            ),
        ),
        ("ALevelAbsentFromTheFileKeepsUpstreamCounts",),
    ),
    Mutant(
        "M5",
        "un fichier illisible devient un repli muet",
        ARCHIVE_CS,
        (
            (
                "        return Load(path);\n    }",
                "        try { return Load(path); } catch (ArchiveStatisticsException) "
                "{ return null; }\n    }",
            ),
        ),
        ("AFileThatCannotBeUsedStopsTheStartup",),
    ),
    Mutant(
        "M6",
        "un compte négatif accepté",
        ARCHIVE_CS,
        (
            (
                "value.TryGetInt32(out int count) && count >= 0,",
                "value.TryGetInt32(out int count),",
            ),
        ),
        ("AFileThatCannotBeUsedStopsTheStartup", "TheSharedVectorsGetTheAnswerNel3abExpects"),
    ),
    Mutant(
        "M7",
        "le travail de fond attend la version de l'amont",
        STATISTIQUES,
        (
            (
                "l.Statistics.Version != version);",
                "l.Statistics.Version != LevelStatisticsVersion);",
            ),
        ),
        ("TheStatisticsJobRecalculatesOnceWhenTheArchiveArrivesAndWhenItLeaves",),
    ),
    Mutant(
        "M8",
        "les étoiles de LBP1 calculées comme l'amont",
        REPONSE,
        (
            (
                "AverageStarRating = dataContext.Database.CalculateAverageStarRating(old), "
                "// nel3ab",
                "AverageStarRating = old.CalculateAverageStarRating(),",
            ),
        ),
        ("Lbp1ShowsTheArchiveStarRating",),
    ),
    Mutant(
        "M9",
        "les pouces de l'archive oubliés",
        STATISTIQUES,
        (("        this.AddArchiveRatings(level); // nel3ab\n", ""),),
        ("ArchiveCountersAreAddedAndRanked",),
    ),
    Mutant(
        "M10",
        "la version de l'amont écrite après un recalcul avec le fichier",
        STATISTIQUES,
        (
            (
                "        level.Statistics.Version = this.CurrentLevelStatisticsVersion; // nel3ab",
                "        level.Statistics.Version = LevelStatisticsVersion;",
            ),
        ),
        ("ArchiveCountersAreAddedAndRanked",),
    ),
    Mutant(
        "M11",
        "un niveau de plus en plus: la racine non vérifiée",
        ARCHIVE_CS,
        (("Require(IsSha1(level.Name), ", "Require(true, "),),
        ("AFileThatCannotBeUsedStopsTheStartup", "TheSharedVectorsGetTheAnswerNel3abExpects"),
    ),
    Mutant(
        "M12",
        "le fournisseur ne donne pas l'archive à ses contextes (relecture: ligne 59)",
        FOURNISSEUR,
        (
            (
                "return new GameDatabaseContext(this.Logger, this._time, this._dbConfig, "
                "this._archive);",
                "return new GameDatabaseContext(this.Logger, this._time, this._dbConfig);",
            ),
        ),
        (
            "TheDefaultProviderGivesTheArchiveToEveryContext",
            "TheRealServerReadsTheVariableAndGivesTheArchiveToItsJob",
        ),
    ),
    Mutant(
        "M13",
        "un fichier refusé ne fait pas sortir Refresh (le catch sans Environment.Exit)",
        SERVEUR,
        ((REFUS_CS + "            Environment.Exit(1);\n", REFUS_CS),),
        ("AFileTheRealServerRefusesStopsItBeforeItsDatabase",),
    ),
    Mutant(
        "M14",
        "le fournisseur par défaut du serveur sans l'archive",
        SERVEUR,
        (
            (
                "databaseProvider ??= () => new GameDatabaseProvider(this.Logger, "
                "this._configStore.Database, archive);",
                "databaseProvider ??= () => new GameDatabaseProvider(this.Logger, "
                "this._configStore.Database);",
            ),
        ),
        ("TheRealServerReadsTheVariableAndGivesTheArchiveToItsJob",),
    ),
    Mutant(
        "M15",
        "le serveur ne lit pas la variable",
        SERVEUR,
        (
            (
                "archive = ArchiveLevelStatistics.FromEnvironment("
                "Environment.GetEnvironmentVariable);",
                "archive = ArchiveLevelStatistics.FromEnvironment(_ => null);",
            ),
        ),
        (
            "TheRealServerReadsTheVariableAndGivesTheArchiveToItsJob",
            "AFileTheRealServerRefusesStopsItBeforeItsDatabase",
        ),
    ),
    Mutant(
        "M16",
        "les pouces de l'archive ajoutés au seul recalcul complet: une note les efface",
        STATISTIQUES,
        (
            ("        this.AddArchiveRatings(level); // nel3ab\n", ""),
            (
                "        this.RecalculateLevelRatingStatisticsInternal(level);\n"
                "        this.RecalculateLevelRecurringLabels(level);\n",
                "        this.RecalculateLevelRatingStatisticsInternal(level);\n"
                "        this.AddArchiveRatings(level);\n"
                "        level.Statistics.Karma = level.Statistics.YayCount - "
                "level.Statistics.BooCount;\n"
                "        this.RecalculateLevelRecurringLabels(level);\n",
            ),
        ),
        ("ARatingAfterTheArchiveKeepsTheArchiveThumbs",),
    ),
    Mutant(
        "M17",
        "la ligne de l'exploitant remise dans le texte d'accueil",
        ACCUEIL,
        ((EXPLOITANT_NEL3AB, EXPLOITANT_CS + EXPLOITANT_NEL3AB),),
        ("TheEulaIsOurLicenseTextThenRefreshNotices", "TheEulaKeepsTheDiscordLinesWhenSet"),
    ),
    Mutant(
        "M18",
        "la ligne Discord de l'exploitant retirée avec la sienne",
        ACCUEIL,
        ((DISCORD_CS, ""),),
        ("TheEulaKeepsTheDiscordLinesWhenSet",),
    ),
)


class RefusError(Exception):
    """Une entrée qui ne permet pas de lancer les essais."""


class EchecError(Exception):
    """Une commande qui a échoué."""


class InterrompuError(Exception):
    """SIGTERM ou SIGHUP: les conteneurs du passage sont retirés avant de sortir."""


Executer = Callable[..., subprocess.CompletedProcess]


def executer(argv: list[str], **options) -> subprocess.CompletedProcess:
    return subprocess.run(argv, check=False, **options)  # noqa: S603 -- tableau, sans shell


def depart_du_processus(pid: int, proc: Path = Path("/proc")) -> int | None:
    """Le départ d'un processus (champ 22 de `stat`), ou None s'il n'existe pas: un pid seul peut
    être repris par un autre processus."""
    try:
        stat = (proc / str(pid) / "stat").read_text()
    except OSError:
        return None
    try:
        return int(stat[stat.rindex(")") + 2 :].split()[19])
    except (ValueError, IndexError):
        return None


def nom_du_passage(pid: int, depart: int, hasard: str) -> str:
    return f"{pid}-{depart}-{hasard}"


def passage_vivant(valeur: str, proc: Path = Path("/proc")) -> bool:
    """La valeur d'étiquette d'un passage nomme-t-elle un processus encore là (même pid, même
    départ)? Une valeur illisible est tenue pour vivante: on ne retire pas ce qu'on ne sait pas
    nommer."""
    morceaux = valeur.split("-")
    if len(morceaux) != 3 or not morceaux[0].isdigit() or not morceaux[1].isdigit():
        return True
    return depart_du_processus(int(morceaux[0]), proc) == int(morceaux[1])


def options_communes(passage: str) -> list[str]:
    return [
        "--pull=never",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        f"--user={os.getuid()}:{os.getgid()}",
        f"--label={ETIQUETTE}={passage}",
    ]


def options_dotnet(source: Path, nuget: Path, lecture_seule: bool) -> list[str]:
    return [
        "--env=HOME=/tmp/maison",
        "--env=DOTNET_CLI_TELEMETRY_OPTOUT=1",
        "--env=DOTNET_NOLOGO=1",
        "--env=NUGET_PACKAGES=/nuget",
        "--tmpfs=/tmp:rw,exec,size=4g,mode=1777",
        f"--volume={source}:/build",
        f"--volume={nuget}:/nuget{':ro' if lecture_seule else ''}",
        "--workdir=/build",
    ]


def argv_restauration(passage: str, source: Path, nuget: Path) -> list[str]:
    """La seule commande qui a le réseau (celui par défaut): pas de `--network`."""
    return [
        "docker",
        "run",
        "--rm",
        f"--name={PREFIXE}-restauration-{passage}",
        *options_communes(passage),
        "--cpus=4",
        "--memory=4g",
        "--pids-limit=4096",
        *options_dotnet(source, nuget, lecture_seule=False),
        construire.SDK,
        "dotnet",
        "restore",
        "Refresh.sln",
        "-p:NuGetAudit=false",
    ]


def argv_postgres(passage: str, donnees: Path) -> list[str]:
    return [
        "docker",
        "run",
        "--detach",
        f"--name={PREFIXE}-pg-{passage}",
        *options_communes(passage),
        "--network=none",
        "--memory=3g",
        "--pids-limit=1024",
        "--shm-size=512m",
        "--env=POSTGRES_HOST_AUTH_METHOD=trust",
        "--env=POSTGRES_USER=refresh",
        "--env=PGDATA=/var/lib/postgresql/data/pgdata",
        f"--volume={donnees}:/var/lib/postgresql/data",
        POSTGRES,
        "-c",
        "max_connections=600",
        "-c",
        "fsync=off",
        "-c",
        "synchronous_commit=off",
    ]


def argv_essais(
    passage: str, nom: str, source: Path, nuget: Path, licence: Path, filtre: str | None
) -> list[str]:
    """Dans l'espace réseau du PostgreSQL d'essai, lui-même sans réseau. `licence`: le fichier qui
    tient `preparer.LICENCE`."""
    argv = [
        "docker",
        "run",
        "--rm",
        f"--name={PREFIXE}-essais-{nom}-{passage}",
        *options_communes(passage),
        f"--network=container:{PREFIXE}-pg-{passage}",
        "--cpus=4",
        "--memory=8g",
        "--pids-limit=4096",
        *options_dotnet(source, nuget, lecture_seule=True),
        f"--env=NEL3AB_ESSAI_PG={SERVEUR_PG}",
        "--env=NEL3AB_VECTEURS_CHIFFRES=/vecteurs/vecteurs-chiffres.json",
        f"--volume={VECTEURS}:/vecteurs/vecteurs-chiffres.json:ro",
        "--env=NEL3AB_LICENCE=/licence/licence.txt",
        f"--volume={licence}:/licence/licence.txt:ro",
        construire.SDK,
        "dotnet",
        "test",
        PROJET,
        "-c",
        "Release",
        "--no-restore",
        f"--logger=trx;LogFileName=/build/resultats-{nom}.trx",
        "--logger=console;verbosity=normal",
    ]
    if filtre is not None:
        argv.append(f"--filter={filtre}")
    return argv


class Resultats(NamedTuple):
    """Les noms par issue, et le nombre de résultats par issue: un essai paramétré, ou le même nom
    dans deux classes, donne plusieurs résultats sous un nom."""

    passes: frozenset[str]
    echoues: frozenset[str]
    sautes: frozenset[str]
    nombres: dict[str, int]


def lire_trx(texte: str) -> Resultats:
    """Les noms des essais par issue, tels que `dotnet test` les a écrits."""
    racine = ET.fromstring(texte)  # noqa: S314 -- écrit par dotnet test dans notre conteneur
    par_issue: dict[str, set[str]] = {"Passed": set(), "Failed": set(), "NotExecuted": set()}
    nombres = dict.fromkeys(par_issue, 0)
    for resultat in racine.iter(f"{TRX}UnitTestResult"):
        issue = resultat.get("outcome") or ""
        if issue not in par_issue:
            raise RefusError(f"issue inconnue dans le rapport TRX: {issue!r}")
        par_issue[issue].add(resultat.get("testName") or "")
        nombres[issue] += 1
    return Resultats(
        frozenset(par_issue["Passed"]),
        frozenset(par_issue["Failed"]),
        frozenset(par_issue["NotExecuted"]),
        nombres,
    )


def appliquer_mutant(source: Path, mutant: Mutant) -> str:
    """Écrit le mutant; rend le texte d'origine, que l'appelant remet."""
    chemin = source / mutant.fichier
    origine = chemin.read_text(encoding="utf-8")
    texte = origine
    for avant, apres in mutant.remplacements:
        if (vus := texte.count(avant)) != 1:
            raise RefusError(f"{mutant.ident}: le texte à remplacer est là {vus} fois")
        texte = texte.replace(avant, apres)
    chemin.write_text(texte, encoding="utf-8")
    return origine


def verdict_suite(code: int, resultats: Resultats | None) -> dict:
    manquants = sorted(set(ESSAIS_NEL3AB) - (resultats.passes if resultats else frozenset()))
    return {
        "code": code,
        "passes": resultats.nombres["Passed"] if resultats else 0,
        "echoues": sorted(resultats.echoues) if resultats else [],
        "sautes": sorted(resultats.sautes) if resultats else [],
        "nel3ab_non_passes": manquants,
        "vert": code == 0 and resultats is not None and not resultats.echoues and not manquants,
    }


def verdict_mutant(mutant: Mutant, code: int, resultats: Resultats | None, journal: str) -> dict:
    """Tué: les essais échouent sur leurs assertions (pas à la compilation), dont ceux qu'il
    nomme."""
    compilation = "error CS" in journal or resultats is None
    echoues = sorted(resultats.echoues) if resultats else []
    manquent = sorted(set(mutant.attendus) - set(echoues))
    return {
        "id": mutant.ident,
        "but": mutant.but,
        "code": code,
        "erreur_de_compilation": compilation,
        "echoues": echoues,
        "attendus_non_vus": manquent,
        "tue": code != 0 and not compilation and not manquent,
    }


class Passage:
    """Un passage: ses conteneurs, nommés et étiquetés par `nom`, et son dossier."""

    def __init__(self, dossier: Path, nuget: Path, lancer: Executer = executer) -> None:
        self.dossier = dossier
        self.nuget = nuget
        self.lancer = lancer
        pid = os.getpid()
        self.nom = nom_du_passage(pid, depart_du_processus(pid) or 0, secrets.token_hex(3))
        self.source = dossier / "source"
        #: `preparer.LICENCE`, pour les essais du texte d'accueil (`NEL3AB_LICENCE`).
        self.licence = dossier / "licence.txt"

    def docker(self, argv: list[str], journal: str, delai: float | None = None) -> int:
        with open(self.dossier / journal, "ab") as sortie:
            sortie.write(f"$ {' '.join(argv)}\n".encode())
            sortie.flush()
            try:
                fini = self.lancer(argv, stdout=sortie, stderr=subprocess.STDOUT, timeout=delai)
            except subprocess.TimeoutExpired as depasse:
                raise EchecError(f"{argv[:3]} dépasse {delai} s, voir {journal}") from depasse
        return fini.returncode

    def retirer_orphelins(self) -> list[str]:
        """Les conteneurs d'un passage dont le processus n'est plus là."""
        fini = self.lancer(
            [
                "docker",
                "ps",
                "--all",
                f"--filter=label={ETIQUETTE}",
                "--format",
                f'{{{{.Names}}}} {{{{.Label "{ETIQUETTE}"}}}}',
            ],
            capture_output=True,
            text=True,
        )
        if fini.returncode != 0:
            raise EchecError(f"docker ps a échoué ({fini.returncode})")
        orphelins = []
        for ligne in fini.stdout.splitlines():
            nom, _, valeur = ligne.partition(" ")
            if nom and not passage_vivant(valeur):
                orphelins.append(nom)
        if orphelins:
            self.lancer(["docker", "rm", "--force", *orphelins], capture_output=True)
        return orphelins

    def retirer(self) -> None:
        fini = self.lancer(
            ["docker", "ps", "--all", "--quiet", f"--filter=label={ETIQUETTE}={self.nom}"],
            capture_output=True,
            text=True,
        )
        if ids := fini.stdout.split():
            self.lancer(["docker", "rm", "--force", *ids], capture_output=True)

    def postgres(self) -> None:
        donnees = self.dossier / "pg"
        donnees.mkdir(mode=0o700)
        if self.docker(argv_postgres(self.nom, donnees), "postgres.log", 120) != 0:
            raise EchecError("le PostgreSQL d'essai ne démarre pas, voir postgres.log")
        pret = [
            "docker",
            "exec",
            f"{PREFIXE}-pg-{self.nom}",
            "pg_isready",
            "--host=127.0.0.1",
            "--username=refresh",
        ]
        for _ in range(120):
            if self.lancer(pret, capture_output=True).returncode == 0:
                return
            time.sleep(0.5)
        raise EchecError("le PostgreSQL d'essai ne répond pas en 60 s")

    def tester(self, nom: str, filtre: str | None) -> tuple[int, Resultats | None, str]:
        journal = f"essais-{nom}.log"
        trx = self.source / f"resultats-{nom}.trx"
        trx.unlink(missing_ok=True)
        code = self.docker(
            argv_essais(self.nom, nom, self.source, self.nuget, self.licence, filtre),
            journal,
            3600,
        )
        texte = (self.dossier / journal).read_text(encoding="utf-8", errors="replace")
        if not trx.exists():
            return code, None, texte
        shutil.copyfile(trx, self.dossier / trx.name)
        return code, lire_trx(trx.read_text(encoding="utf-8")), texte


def archive_verifiee(chemin: Path | None, cache: Path) -> Path:
    """L'archive donnée, ou celle du cache, téléchargée une fois; refusée si son SHA-256 n'est pas
    celui de la révision."""
    if chemin is None:
        chemin = cache / f"refresh-{construire.REVISION[:8]}.tar.gz"
        if not chemin.exists():
            with (
                tempfile.NamedTemporaryFile(dir=cache, delete=False) as provisoire,
                urllib.request.urlopen(ARCHIVE_URL, timeout=120) as reponse,  # noqa: S310 -- https fixe
            ):
                shutil.copyfileobj(reponse, provisoire)
            Path(provisoire.name).rename(chemin)
    lu = hashlib.sha256(chemin.read_bytes()).hexdigest()
    if lu != construire.ARCHIVE_SHA256:
        raise RefusError(f"{chemin}: SHA-256 {lu}, pas {construire.ARCHIVE_SHA256}")
    return chemin


def interrompre(_signal: int, _cadre: object) -> None:
    raise InterrompuError


def principal(arguments: list[str], lancer: Executer = executer) -> int:
    lecteur = argparse.ArgumentParser(prog="python3 -m moteurs.rpcs3.lbp.refresh.essais")
    lecteur.add_argument("--archive", type=Path)
    lecteur.add_argument("--cache", type=Path, default=CACHE)
    lecteur.add_argument("--mutants", help="ceux-là seulement, séparés par des virgules")
    lecteur.add_argument("--sans-suite", action="store_true")
    lecteur.add_argument("--sans-mutants", action="store_true")
    lu = lecteur.parse_args(arguments)
    choisis = MUTANTS
    if lu.mutants:
        voulus = lu.mutants.split(",")
        if inconnus := sorted(set(voulus) - {m.ident for m in MUTANTS}):
            sys.stderr.write(f"mutants inconnus: {', '.join(inconnus)}\n")
            return REFUS
        choisis = tuple(m for m in MUTANTS if m.ident in voulus)
    if lu.sans_mutants:
        choisis = ()
    avant = {nom: signal.signal(nom, interrompre) for nom in (signal.SIGTERM, signal.SIGHUP)}
    try:
        return passer(lu, choisis, lancer)
    finally:
        for nom, traitant in avant.items():
            signal.signal(nom, traitant)


def passer(lu: argparse.Namespace, choisis: tuple[Mutant, ...], lancer: Executer) -> int:
    """Un passage entier; ses conteneurs retirés quoi qu'il arrive."""

    lu.cache.mkdir(parents=True, exist_ok=True)
    nuget = lu.cache / "nuget"
    nuget.mkdir(exist_ok=True)
    (lu.cache / "passages").mkdir(exist_ok=True)
    dossier = Path(
        tempfile.mkdtemp(
            prefix=time.strftime("%Y%m%dT%H%M%SZ-", time.gmtime()), dir=lu.cache / "passages"
        )
    )
    passage = Passage(dossier, nuget, lancer)
    rapport: dict = {"passage": passage.nom, "dossier": str(dossier), "mutants": []}
    debut = time.monotonic()
    try:
        archive = archive_verifiee(lu.archive, lu.cache)
        prepare = construire.preparer(archive, dossier, False, lancer)
        prepare.joinpath("source").rename(passage.source)
        prepare.rmdir()
        construire.appliquer_correctif(passage.source, ESSAIS, lancer)
        passage.licence.write_text(preparer.LICENCE, encoding="utf-8")
        rapport["orphelins_retires"] = passage.retirer_orphelins()
        if (
            passage.docker(
                argv_restauration(passage.nom, passage.source, nuget), "restauration.log", 1800
            )
            != 0
        ):
            raise EchecError("la restauration NuGet a échoué, voir restauration.log")
        passage.postgres()
        if not lu.sans_suite:
            code, resultats, _ = passage.tester("suite", None)
            rapport["suite"] = verdict_suite(code, resultats)
        code, resultats, _ = passage.tester("nel3ab", FILTRE_NEL3AB)
        rapport["nel3ab"] = verdict_suite(code, resultats)
        for mutant in choisis:
            origine = appliquer_mutant(passage.source, mutant)
            try:
                code, resultats, journal = passage.tester(f"mutant-{mutant.ident}", FILTRE_NEL3AB)
            finally:
                (passage.source / mutant.fichier).write_text(origine, encoding="utf-8")
            rapport["mutants"].append(verdict_mutant(mutant, code, resultats, journal))
            sys.stdout.write(json.dumps(rapport["mutants"][-1], ensure_ascii=False) + "\n")
            sys.stdout.flush()
    except RefusError as refus:
        sys.stderr.write(f"essais refusés: {refus}\n")
        return REFUS
    except (EchecError, construire.RefusError, construire.EchecError, OSError) as echec:
        sys.stderr.write(f"essais arrêtés: {echec}\n")
        return ECHEC
    except (InterrompuError, KeyboardInterrupt):
        sys.stderr.write("essais interrompus: conteneurs retirés\n")
        return ECHEC
    finally:
        passage.retirer()
        shutil.rmtree(dossier / "pg", ignore_errors=True)
        shutil.rmtree(passage.source, ignore_errors=True)
        rapport["duree_s"] = round(time.monotonic() - debut, 1)
        (dossier / "rapport.json").write_text(
            json.dumps(rapport, ensure_ascii=False, indent=1) + "\n"
        )
    vivants = [m["id"] for m in rapport["mutants"] if not m["tue"]]
    verts = rapport["nel3ab"]["vert"] and rapport.get("suite", {"vert": True})["vert"]
    resume = {
        "suite": rapport.get("suite", "sautée"),
        "nel3ab": rapport["nel3ab"],
        "mutants_tues": [m["id"] for m in rapport["mutants"] if m["tue"]],
        "mutants_vivants": vivants,
        "duree_s": rapport["duree_s"],
        "rapport": str(dossier / "rapport.json"),
    }
    sys.stdout.write(json.dumps(resume, ensure_ascii=False, indent=1) + "\n")
    return 0 if verts and not vivants else ROUGE


if __name__ == "__main__":
    sys.exit(principal(sys.argv[1:]))
