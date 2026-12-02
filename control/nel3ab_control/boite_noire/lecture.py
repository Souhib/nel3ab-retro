"""Ce que la machine dit d'elle-même, lu dans ses fichiers texte.

Des fonctions pures: un texte entre, des nombres sortent. Rien ici n'ouvre de
fichier, pour que chaque format se teste sur un extrait réel de cette machine
(`tests/boite_noire/echantillons`) plutôt que sur la machine elle-même.

Un format inconnu rend `None` ou un dictionnaire vide, jamais une exception. La
boîte noire tourne pendant les parties, et une ligne qu'elle ne sait pas lire ne
doit ni l'arrêter ni gêner le jeu. Ce qui manque se voit dans le relevé, par
l'absence de la valeur.
"""

import json
import re
from typing import Any

#: Les unités qu'écrit l'allocateur de la mémoire vidéo, ramenées au Mio.
_EN_MIO = {"KiB": 1 / 1024, "MiB": 1.0, "GiB": 1024.0}


def temps_cpu(texte: str) -> dict[str, tuple[int, int]]:
    """Par cœur, le temps total et le temps inoccupé, en tics depuis le démarrage.

    L'attente de disque compte comme inoccupée: un cœur qui attend le disque ne
    calcule pas.
    """
    resultat: dict[str, tuple[int, int]] = {}
    for ligne in texte.splitlines():
        if not ligne.startswith("cpu"):
            continue
        champs = ligne.split()
        try:
            valeurs = [int(valeur) for valeur in champs[1:9]]
        except ValueError:
            continue
        if len(valeurs) < 5:
            continue
        resultat[champs[0]] = (sum(valeurs), valeurs[3] + valeurs[4])
    return resultat


def occupation(
    avant: dict[str, tuple[int, int]], apres: dict[str, tuple[int, int]]
) -> dict[str, float]:
    """L'occupation de chaque cœur entre deux lectures, en pour cent."""
    resultat: dict[str, float] = {}
    for coeur, (total, repos) in apres.items():
        if coeur not in avant:
            continue
        total_avant, repos_avant = avant[coeur]
        ecoule = total - total_avant
        if ecoule <= 0:
            continue
        resultat[coeur] = round(100 * (ecoule - (repos - repos_avant)) / ecoule, 1)
    return resultat


def frequences(cpuinfo: str) -> list[int]:
    """La fréquence de chaque cœur, en MHz, dans l'ordre de `/proc/cpuinfo`."""
    return [int(float(valeur)) for valeur in re.findall(r"^cpu MHz\s*:\s*([\d.]+)", cpuinfo, re.M)]


def pression(texte: str) -> dict[str, float]:
    """La part des dix dernières secondes passée à attendre, `some` et `full`."""
    resultat: dict[str, float] = {}
    for ligne in texte.splitlines():
        trouve = re.match(r"^(some|full)\s+avg10=([\d.]+)", ligne)
        if trouve:
            resultat[trouve.group(1)] = float(trouve.group(2))
    return resultat


def pression_totale(texte: str) -> dict[str, int]:
    """Le temps passé à attendre depuis le démarrage, `some` et `full`, en microsecondes.

    Les moyennes sur dix secondes de `pression` lissent un trou de 200 ms au point de
    le cacher; l'écart de `total=` entre deux relevés dit combien de millisecondes
    la machine, ou le conteneur, a attendu pendant le relevé.
    """
    resultat: dict[str, int] = {}
    for ligne in texte.splitlines():
        trouve = re.match(r"^(some|full)\s.*\btotal=(\d+)\b", ligne)
        if trouve:
            resultat[trouve.group(1)] = int(trouve.group(2))
    return resultat


#: Ce que `/proc/vmstat` dit de la mémoire qui fait attendre un processus: les
#: compactions et les réclamations DIRECTES (faites par le processus qui alloue,
#: pas par le noyau en arrière-plan), les défauts de page lus sur le disque, les
#: pages relues du swap, et les grandes pages refusées. Entre le démarrage du
#: 17 novembre 2026 et le 27, la machine avait fait 56 369 compactions directes,
#: 15 953 réclamations directes et relu 488 907 pages du swap, et aucun relevé
#: ne disait si l'une d'elles était tombée pendant un trou (constat MACH-6).
#:
#: Depuis le 2 décembre 2026, aussi ce que le noyau fait EN ARRIÈRE-PLAN: les pages
#: qu'il déplace (`pgmigrate_success`, surtout le compactage de `kcompactd`), ses
#: réveils pour compacter, les pages qu'il examine pour cela, et ce que `kswapd`
#: examine et libère. Un fil qui touche une page en cours de déplacement attend
#: dans le noyau, et cette attente se compte comme du disque: un compactage forcé
#: a déplacé 614 000 puis 342 000 pages, et un programme qui touchait sa mémoire
#: a attendu 73 puis 26 ms « de disque » sans lire ni écrire un octet (0 ms dans
#: les deux phases sans compactage, alternées). Le 1er décembre, pendant deux gels
#: de Smash, la salle avait ainsi attendu 135 et 502 ms sans lire ni écrire. Ces
#: compteurs n'étaient pas relevés: depuis le démarrage du 17 novembre, la machine
#: avait déplacé 225 millions de pages, sans qu'aucun relevé ne dise quand.
VMSTAT_GARDES = (
    "compact_stall",
    "allocstall_normal",
    "allocstall_movable",
    "pgmajfault",
    "pswpin",
    "thp_fault_fallback",
    "pgmigrate_success",
    "compact_daemon_wake",
    "compact_migrate_scanned",
    "pgscan_kswapd",
    "pgsteal_kswapd",
)


def vmstat(texte: str) -> dict[str, int]:
    """Les compteurs de `VMSTAT_GARDES` présents dans `/proc/vmstat`."""
    resultat: dict[str, int] = {}
    for ligne in texte.splitlines():
        champs = ligne.split()
        if len(champs) == 2 and champs[0] in VMSTAT_GARDES and champs[1].isdigit():
            resultat[champs[0]] = int(champs[1])
    return resultat


def pages_sales_mio(meminfo: str) -> dict[str, int]:
    """Les pages modifiées pas encore écrites (`Dirty`), et celles en écriture.

    Une écriture NFS bloquée retient aussi les écritures locales: le 25 novembre
    2026, 62 fils dormaient sur un montage NFS. Ces deux nombres le disent.
    """
    sales = re.search(r"^Dirty:\s+(\d+)\s+kB", meminfo, re.M)
    ecriture = re.search(r"^Writeback:\s+(\d+)\s+kB", meminfo, re.M)
    if not sales or not ecriture:
        return {}
    return {"sales": int(sales.group(1)) // 1024, "ecriture": int(ecriture.group(1)) // 1024}


def attente_en_file_ns(schedstat: str) -> int | None:
    """Le temps qu'un fil a passé prêt à tourner sans cœur, en nanosecondes.

    C'est le second champ de `/proc/<tid>/schedstat` (`run_delay`), et il se lit
    avec `kernel.sched_schedstats` à 0: vérifié le 27 novembre 2026 sur la boîte
    noire elle-même, dont le premier champ égalait utime + stime et le second
    avançait. Le carnet disait le contraire le 12 septembre.
    """
    champs = schedstat.split()
    if len(champs) < 3 or not champs[1].isdigit():
        return None
    return int(champs[1])


def memoire_disponible_mio(meminfo: str) -> int | None:
    """Ce que le noyau peut encore donner sans évincer, en Mio."""
    trouve = re.search(r"^MemAvailable:\s+(\d+)\s+kB", meminfo, re.M)
    return int(trouve.group(1)) // 1024 if trouve else None


def reseau(texte: str) -> dict[str, tuple[int, int]]:
    """Par interface, les octets reçus et envoyés depuis le démarrage."""
    resultat: dict[str, tuple[int, int]] = {}
    for ligne in texte.splitlines():
        nom, deux_points, reste = ligne.partition(":")
        champs = reste.split()
        if not deux_points or len(champs) < 9:
            continue
        try:
            resultat[nom.strip()] = (int(champs[0]), int(champs[8]))
        except ValueError:
            continue
    return resultat


def niveau_actif(texte: str) -> str | None:
    """Le palier d'horloge en cours dans `pp_dpm_sclk` ou `pp_dpm_mclk`, « 700Mhz ».

    Le palier s'appelle par un numéro, SAUF au repos sous le noyau 7.0, où il
    s'écrit `S: 0Mhz *`, « S » pour veille. Relevé sur cette machine le 14 septembre
    2026; la première version n'acceptait qu'un numéro et rendait `None` au repos.
    """
    for ligne in texte.splitlines():
        if ligne.rstrip().endswith("*"):
            trouve = re.match(r"^\s*\w+:\s*(\S+)", ligne)
            return trouve.group(1) if trouve else None
    return None


def profil_actif(texte: str) -> str | None:
    """Le profil d'énergie que le pilote a choisi, « VIDEO » ou « 3D_FULL_SCREEN »."""
    trouve = re.search(r"^\s*\d+\s+([A-Z0-9_]+)\s*\*", texte, re.M)
    return trouve.group(1) if trouve else None


def allocateur_vram(texte: str) -> dict[str, Any]:
    """L'état de l'allocateur de la mémoire vidéo, tel que `amdgpu_vram_mm` l'écrit.

    Les blocs libres sont ce qui a ralenti Mario Tennis sous le noyau 6.8, qui les
    parcourait en liste. Le 7.0 sépare en plus la mémoire déjà effacée
    (`clear_free`): ses nombres de blocs ne se comparent pas à ceux du 6.8, et la
    présence de cette valeur dit sous quel format le relevé a été pris.
    """
    resultat: dict[str, Any] = {}
    trouve = re.search(
        r"total:\s*(\d+)MiB,\s*free:\s*(\d+)MiB(?:,\s*clear_free:\s*(\d+)MiB)?", texte
    )
    if trouve:
        resultat["total_mio"] = int(trouve.group(1))
        resultat["libre_mio"] = int(trouve.group(2))
        if trouve.group(3) is not None:
            resultat["libre_efface_mio"] = int(trouve.group(3))
    blocs: dict[int, int] = {}
    libres_mio = 0.0
    for ordre, taille, unite, nombre in re.findall(
        r"^order-\s*(\d+)\s+free:\s*([\d.]+)\s*([KMG]iB),\s*blocks:\s*(\d+)", texte, re.M
    ):
        blocs[int(ordre)] = int(nombre)
        libres_mio += float(taille) * _EN_MIO[unite]
    if blocs:
        resultat["blocs_libres"] = sum(blocs.values())
        resultat["blocs_par_ordre"] = {str(ordre): blocs[ordre] for ordre in sorted(blocs)}
    return resultat


def objets_gpu(texte: str) -> dict[int, dict[str, int]]:
    """Par processus, les objets GPU qu'il tient, d'après `amdgpu_gem_info`.

    Un même processus apparaît une fois par fichier ouvert sur le GPU: ses objets
    s'additionnent. Le placement est le premier mot après la taille, `VRAM` ou
    `GTT`; `CPU_ACCESS_REQUIRED` plus loin sur la ligne n'en est pas un.
    """
    resultat: dict[int, dict[str, int]] = {}
    courant: dict[str, int] | None = None
    for ligne in texte.splitlines():
        processus = re.match(r"^pid\s+(\d+)\s+command\s", ligne)
        if processus:
            courant = resultat.setdefault(
                int(processus.group(1)), {"objets": 0, "octets": 0, "vram": 0, "gtt": 0}
            )
            continue
        objet = re.match(r"^\s+0x[0-9a-f]+:\s+(\d+)\s+byte\s+(\w+)", ligne)
        if objet and courant is not None:
            courant["objets"] += 1
            courant["octets"] += int(objet.group(1))
            if objet.group(2) == "VRAM":
                courant["vram"] += 1
            elif objet.group(2) == "GTT":
                courant["gtt"] += 1
    return resultat


def fil(stat: str, status: str = "") -> dict[str, Any] | None:
    """Un fil d'exécution: son nom, son temps processeur, son cœur, ses préemptions.

    Le nom est entre les PREMIÈRE et DERNIÈRE parenthèses: Ryujinx nomme ses fils
    « <MainThread> » ou « GUI.RenderLoop », et un nom peut contenir une parenthèse.
    Les préemptions forcées disent qu'un fil voulait calculer et qu'on lui a pris
    son cœur; les attentes, qu'il a rendu la main de lui-même.
    """
    try:
        nom = stat[stat.index("(") + 1 : stat.rindex(")")]
        champs = stat[stat.rindex(")") + 2 :].split()
        tics = int(champs[11]) + int(champs[12])
        coeur = int(champs[36])
    except (ValueError, IndexError):
        return None
    forcees = re.search(r"^nonvoluntary_ctxt_switches:\s+(\d+)", status, re.M)
    rendues = re.search(r"^voluntary_ctxt_switches:\s+(\d+)", status, re.M)
    return {
        "nom": nom,
        "tics": tics,
        "coeur": coeur,
        # L'état à l'instant de la lecture: « D » dort sur le disque, sans
        # pouvoir être réveillé (30 novembre 2026).
        "etat": champs[0][:1] if champs else "",
        "preemptions": int(forcees.group(1)) if forcees else 0,
        "attentes": int(rendues.group(1)) if rendues else 0,
    }


def processus(stat: str) -> tuple[str, int, int] | None:
    """Le nom, le temps processeur en tics et l'instant de naissance d'un processus.

    L'instant de naissance (`starttime`, vingt-deuxième champ) distingue deux
    processus qui ont porté le même pid: un pid réutilisé ne prouve pas que
    c'est le même processus, même sous le même nom.
    """
    try:
        nom = stat[stat.index("(") + 1 : stat.rindex(")")]
        champs = stat[stat.rindex(")") + 2 :].split()
        return nom, int(champs[11]) + int(champs[12]), int(champs[19])
    except (ValueError, IndexError):
        return None


def parent(stat: str) -> int | None:
    """Le pid du parent, quatrième champ de `/proc/<pid>/stat`, après le nom."""
    try:
        return int(stat[stat.rindex(")") + 2 :].split()[1])
    except (ValueError, IndexError):
        return None


def io_processus(texte: str) -> tuple[int, int] | None:
    """Les octets qu'un processus a lus et écrits sur le disque, d'après `/proc/<pid>/io`."""
    lus = re.search(r"^read_bytes:\s+(\d+)", texte, re.M)
    ecrits = re.search(r"^write_bytes:\s+(\d+)", texte, re.M)
    if not lus or not ecrits:
        return None
    return int(lus.group(1)), int(ecrits.group(1))


def cgroup_du_processus(texte: str) -> str | None:
    """Le chemin du cgroup unifié d'un processus, « /system.slice/docker-….scope »."""
    trouve = re.search(r"^0::(/\S*)", texte, re.M)
    return trouve.group(1) if trouve else None


def conteneur_du_cgroup(texte: str) -> str | None:
    """L'identifiant Docker d'un processus, lu dans son `/proc/<pid>/cgroup`."""
    trouve = re.search(r"docker-([0-9a-f]{64})\.scope", texte)
    return trouve.group(1) if trouve else None


def cpu_stat(texte: str) -> dict[str, int]:
    """Les compteurs d'un `cpu.stat` de cgroup, dont le bridage (`nr_throttled`)."""
    resultat: dict[str, int] = {}
    for ligne in texte.splitlines():
        champs = ligne.split()
        if len(champs) == 2 and champs[1].isdigit():
            resultat[champs[0]] = int(champs[1])
    return resultat


def etat_du_fil(stat: str) -> str | None:
    """L'état d'un fil (`R`, `S`, `D`…), troisième champ de son `stat`, après le nom."""
    try:
        return stat[stat.rindex(")") + 2 :].split()[0][:1] or None
    except (ValueError, IndexError):
        return None


#: Ce qu'un disque entier compte dans `/proc/diskstats`, par rang après le nom.
#: Les secteurs y font toujours 512 octets, quel que soit le disque.
_DISKSTATS = {
    "lectures": 0,
    "secteurs_lus": 2,
    "ms_lecture": 3,
    "ecritures": 4,
    "secteurs_ecrits": 6,
    "ms_ecriture": 7,
    "en_cours": 8,
    "ms_occupe": 9,
    "ms_pondere": 10,
}


def disques(texte: str) -> dict[str, dict[str, Any]]:
    """Par périphérique, ses compteurs cumulés de `/proc/diskstats` et son numéro.

    Le numéro (`259:0`) est celui qu'écrivent les `io.stat` des cgroups: c'est par
    lui qu'un conteneur se rattache au disque qu'il a lu (30 novembre 2026).
    """
    resultat: dict[str, dict[str, Any]] = {}
    for ligne in texte.splitlines():
        champs = ligne.split()
        if len(champs) < 14:
            continue
        try:
            valeurs = [int(valeur) for valeur in champs[3:14]]
        except ValueError:
            continue
        un: dict[str, Any] = {cle: valeurs[rang] for cle, rang in _DISKSTATS.items()}
        un["numero"] = f"{champs[0]}:{champs[1]}"
        resultat[champs[2]] = un
    return resultat


def io_cgroup(texte: str) -> dict[str, dict[str, int]]:
    """Par numéro de périphérique, ce qu'un cgroup a lu et écrit (`io.stat`)."""
    resultat: dict[str, dict[str, int]] = {}
    for ligne in texte.splitlines():
        champs = ligne.split()
        if not champs or ":" not in champs[0]:
            continue
        compteurs: dict[str, int] = {}
        for champ in champs[1:]:
            cle, _, valeur = champ.partition("=")
            if cle in ("rbytes", "wbytes", "rios", "wios") and valeur.isdigit():
                compteurs[cle] = int(valeur)
        if len(compteurs) == 4:
            resultat[champs[0]] = compteurs
    return resultat


#: Ce qu'on garde du `memory.stat` d'un conteneur: sa mémoire propre, son cache
#: de fichiers, ce qui en est projeté (l'émulateur, ses bibliothèques), et les
#: deux compteurs qui disent qu'il relit le disque: les pages de fichier
#: évincées puis relues, et les défauts de page lus sur le disque.
MEMOIRE_CGROUP = ("anon", "file", "file_mapped", "workingset_refault_file", "pgmajfault")


def memoire_cgroup(texte: str) -> dict[str, int]:
    """Les compteurs de `MEMOIRE_CGROUP` présents dans un `memory.stat`."""
    resultat: dict[str, int] = {}
    for ligne in texte.splitlines():
        champs = ligne.split()
        if len(champs) == 2 and champs[0] in MEMOIRE_CGROUP and champs[1].isdigit():
            resultat[champs[0]] = int(champs[1])
    return resultat


def montages_nfs(texte: str) -> dict[str, dict[str, int]]:
    """Par montage NFS de `/proc/self/mountstats`, ses compteurs cumulés.

    Chaque opération (`READ:`, `WRITE:`, `GETATTR:`…) écrit: nombre, transmissions,
    délais dépassés, octets envoyés et reçus, puis le temps cumulé en file, en
    aller-retour et d'exécution, en millisecondes. Ils s'additionnent sur toutes
    les opérations; la ligne `bytes:` dit ce qui est passé sur le réseau
    (5e et 6e champs: lus et écrits auprès du serveur). Le NAS est monté avec
    `fsc`: ce qu'il sert peut aussi s'écrire sur le disque local.
    """
    resultat: dict[str, dict[str, int]] = {}
    courant: dict[str, int] | None = None
    for ligne in texte.splitlines():
        if ligne.startswith("device "):
            trouve = re.search(r" mounted on (\S+) with fstype nfs4?\b", ligne)
            courant = None
            if trouve:
                courant = resultat.setdefault(
                    trouve.group(1),
                    {
                        "ops": 0,
                        "transmissions": 0,
                        "delais": 0,
                        "ms_file": 0,
                        "ms_aller_retour": 0,
                        "ms_execution": 0,
                    },
                )
            continue
        if courant is None:
            continue
        champs = ligne.split()
        if not champs:
            continue
        if champs[0] == "bytes:" and len(champs) >= 7:
            try:
                courant["octets_lus"] = int(champs[5])
                courant["octets_ecrits"] = int(champs[6])
            except ValueError:
                pass
            continue
        if champs[0].endswith(":") and champs[0][:-1].isupper() and len(champs) >= 9:
            try:
                nombres = [int(valeur) for valeur in champs[1:9]]
            except ValueError:
                continue
            courant["ops"] += nombres[0]
            courant["transmissions"] += nombres[1]
            courant["delais"] += nombres[2]
            courant["ms_file"] += nombres[5]
            courant["ms_aller_retour"] += nombres[6]
            courant["ms_execution"] += nombres[7]
    return resultat


def tcp(texte: str) -> dict[str, int]:
    """Les segments TCP envoyés et retransmis depuis le démarrage (`/proc/net/snmp`)."""
    lignes = [ligne.split() for ligne in texte.splitlines() if ligne.startswith("Tcp:")]
    if len(lignes) < 2 or len(lignes[0]) != len(lignes[1]):
        return {}
    valeurs = dict(zip(lignes[0][1:], lignes[1][1:], strict=True))
    try:
        return {"envoyes": int(valeurs["OutSegs"]), "retransmis": int(valeurs["RetransSegs"])}
    except (KeyError, ValueError):
        return {}


def memoire_cache_mio(meminfo: str) -> dict[str, int]:
    """Le cache de fichiers (`Cached`) et le swap occupé, en Mio."""
    resultat: dict[str, int] = {}
    cache = re.search(r"^Cached:\s+(\d+)\s+kB", meminfo, re.M)
    if cache:
        resultat["cache_mio"] = int(cache.group(1)) // 1024
    total = re.search(r"^SwapTotal:\s+(\d+)\s+kB", meminfo, re.M)
    libre = re.search(r"^SwapFree:\s+(\d+)\s+kB", meminfo, re.M)
    if total and libre:
        resultat["swap_mio"] = (int(total.group(1)) - int(libre.group(1))) // 1024
    return resultat


def ligne_de_commande(texte: str) -> list[str]:
    """Les arguments d'un `/proc/<pid>/cmdline`, séparés par des octets nuls."""
    return [argument for argument in texte.split("\0") if argument]


def conteneur(config: str) -> dict[str, Any] | None:
    """Le nom d'un conteneur et sa salle, d'après son `config.v2.json`.

    La salle se lit de deux façons, parce que les deux moteurs ne se nomment pas
    pareil: Dolphin porte `nel3ab-dolphin-N`, la Switch porte l'étiquette
    `nel3ab.room-root`, qui pointe dans `…/salles/N/`. Un conteneur qui n'est à
    aucune salle garde son nom et une salle `None`.
    """
    try:
        donnees = json.loads(config)
    except ValueError:
        return None
    if not isinstance(donnees, dict):
        return None
    nom = str(donnees.get("Name") or "").lstrip("/")
    reglages = donnees.get("Config")
    etiquettes = reglages.get("Labels") if isinstance(reglages, dict) else None
    salle = None
    # Où chaque chemin du conteneur se trouve sur la machine: par lui, le
    # fichier du jeu que l'émulateur a reçu se retrouve (30 novembre 2026).
    montages: dict[str, str] = {}
    points = donnees.get("MountPoints")
    if isinstance(points, dict):
        for point in points.values():
            if isinstance(point, dict):
                source, cible = point.get("Source"), point.get("Destination")
                if isinstance(source, str) and isinstance(cible, str) and source and cible:
                    montages[cible] = source
    dolphin = re.fullmatch(r"nel3ab-dolphin-(\d+)", nom)
    if dolphin:
        salle = int(dolphin.group(1))
    elif isinstance(etiquettes, dict):
        racine = re.search(r"/salles/(\d+)(?:/|$)", str(etiquettes.get("nel3ab.room-root") or ""))
        if racine:
            salle = int(racine.group(1))
    return {"nom": nom, "salle": salle, "montages": montages}
