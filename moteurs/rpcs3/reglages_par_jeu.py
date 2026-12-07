"""La base de réglages par jeu de RPCS3, filtrée pour les salles PS3, refaite depuis son original.

    /usr/bin/python3 -m moteurs.rpcs3.reglages_par_jeu ORIGINAL TELECHARGE_LE

Réécrit `moteurs/rpcs3/reglages-par-jeu.json`, le seul fichier que la salle lit
(`adaptateur.BASE`), depuis l'original téléchargé de `SOURCE` et rangé à côté,
octet pour octet (`config-database-<date>.json`): son sha256 est son identité,
et `test_reglages_par_jeu.py` refait la base filtrée depuis lui. TELECHARGE_LE
est l'heure UTC du téléchargement, que l'original ne dit pas (`AAAA-MM-JJTHH:MM:SSZ`).
Un outil du propriétaire: aucune salle ne charge ce module (socle/test_regles.py).

POURQUOI cette base. RPCS3 publie des réglages par jeu, relus par ses
testeurs: la base que son interface télécharge (avec une mise à jour, ou par
son menu « Download config database ») dans `GuiConfigs/config_database.dat`,
et qu'elle applique au démarrage d'un jeu après `config.yml`. Avec `--no-gui`,
RPCS3 0.0.44-20683 ne la télécharge jamais: il lit seulement ce fichier s'il
est là (main_application.cpp:505-531 et config_database.cpp:61-85 de la
26c0f450), et aucun emplacement n'en a. Le 4 décembre 2026, le journal de la
partie de Black Ops II du propriétaire disait « Cannot find database config
for: 'BLES01717' »: la salle jouait sans les trois réglages que tout joueur
de l'interface reçoit pour ce jeu.

POURQUOI filtrée. La salle impose deux clés dans `config.yml`
(`adaptateur.CLES_IMPOSEES`): Renderer: Vulkan, et Shader Mode: Async
Recompiler (multi-threaded), parce que les modes avec interpréteur ont bloqué
la carte graphique partagée 6 fois sur 6 le 2 décembre 2026 (ADR D72, D10).
Depuis le 7 décembre 2026, aussi les six clés de la section Net qu'une salle
LittleBigPlanet en ligne écrit (ADR D81); la base du 30 novembre n'en nommait
aucune, et aucune entrée n'a changé. Depuis le soir du même jour, « Keep pads
connected: false » (ADR D85), que la base ne nommait pas non plus.
Les réglages d'un jeu s'appliquent APRÈS `config.yml` et les déferaient: la
base du 30 novembre 2026 donne un Shader Mode à 36 entrées (28 « Legacy
Recompiler (single-threaded) », 8 « Async Recompiler with Shader
Interpreter ») et Renderer: OpenGL à 6. Ce que chaque entrée a perdu est
écrit dans la base (`retires`, `vides`).

La règle (`REGLE`): chaque ligne dont la clé est l'une des clés imposées part,
à toute profondeur et dans toute section; un en-tête qui n'a plus rien sous
lui part aussi: RPCS3 écrit une erreur pour une section vide (« node node is
not a map », Utilities/Config.cpp:488), et la validation stricte de
l'interface refuserait l'entrée entière (Config.cpp:513); une entrée qui n'a
plus rien quitte la base. Ensuite, aucune
entrée ne doit plus contenir le nom d'une clé imposée, même ailleurs que comme
clé: sinon l'outil refuse, et quelqu'un lit l'entrée.

Vérifié le 4 décembre 2026 contre la source de la 26c0f450 (system_config.h):
chaque clé de chaque entrée de la base du 30 novembre y existe, donc aucune
n'est écartée par la validation stricte de l'interface (`validate`,
config_database.cpp:203). Les valeurs n'ont été lues que pour les cinq titres
de la bibliothèque qui ont une entrée.

POURQUOI des titres exclus (`EXCLUS`, ADR D75 amendé le 4 décembre 2026). La
base garde ce que RPCS3 conseille, sauf pour un titre dont l'entrée a été
essayée dans une salle et n'a pas tenu. Un titre exclu quitte la base filtrée
avec sa raison datée (`exclus`), et la salle ne lui écrit aucun fichier.
Black Ops II est le seul: `POURQUOI_EXCLUS` donne les nombres du labo. Une
exclusion qui ne nomme aucune entrée de l'original est refusée, pour qu'une
série mal écrite n'exclue rien en silence.
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from moteurs.rpcs3.adaptateur import BASE, CLES_IMPOSEES

#: L'adresse que l'interface de RPCS3 0.0.44 appelle (config_database.cpp:91).
SOURCE = "https://api.rpcs3.net/config/?api=v1"
#: Le format de TELECHARGE_LE et de l'heure de la base.
HEURE = "%Y-%m-%dT%H:%M:%SZ"
REGLE = (
    "Chaque ligne dont la clé est l'une de "
    + ", ".join(f"« {cle} »" for cle in CLES_IMPOSEES)
    + " part, à toute profondeur et dans toute section; un en-tête qui n'a plus rien sous lui "
    "part aussi; une entrée qui n'a plus rien quitte la base (« vides »). Aucune entrée "
    "gardée ne contient plus ces noms, ni comme clé ni ailleurs."
)
#: Les séries que la base filtrée n'a plus, décision du propriétaire du 4 décembre 2026:
#: les sept qui portent l'entrée de Black Ops II dans l'original du 30 novembre, le
#: même texte (« SPU Block Size: Safe », « Accurate ZCULL stats: false », « Relaxed
#: ZCULL Sync: false »), relevées dans l'original par `test_reglages_par_jeu.py`.
EXCLUS = (
    "BLES01717",
    "BLES01718",
    "BLES01719",
    "BLES01720",
    "BLUS31011",
    "BLUS31140",
    "NPUB31054",
)
POURQUOI_EXCLUS = (
    "Black Ops II garde les réglages de RPCS3 par défaut, décision du propriétaire du "
    "4 décembre 2026. Au labo ce jour-là (essais/bo2/rapport.md, caches chauds, phases "
    "de 3 minutes alternées), son entrée n'a rien gagné en cadence au-delà du bruit "
    "(p99 d'environ 33 ms dans les deux bras), elle a ajouté 2,1 points d'occupation de "
    "la carte (36,5 % contre 34,5 %, test de permutation p = 0,005), et les deux seuls "
    "blocages du jeu de l'essai (« Hang detected », image figée 36,6 s puis 32,7 s) sont "
    "tombés dans le bras qui l'appliquait : 2 sur 8 phases contre 0 sur 9 sans elle "
    "(Fisher unilatéral p = 0,21, cause non prouvée)."
)
POURQUOI = (
    "La salle PS3 impose « Renderer: Vulkan » et « Shader Mode: Async Recompiler "
    "(multi-threaded) » dans config.yml (ADR D72, D10): les modes avec interpréteur ont "
    "bloqué la carte graphique partagée 6 fois sur 6 le 2 décembre 2026. Une salle "
    "LittleBigPlanet en ligne impose aussi les six clés de sa section Net (ADR D81): une "
    "entrée qui les changerait la ferait partir hors ligne. « Keep pads connected: false » "
    "aussi (ADR D85): vrai, une place libre resterait une manette branchée pour le jeu. "
    "RPCS3 applique "
    "custom_configs/config_<titre>.yml après config.yml: une entrée qui garderait ces clés "
    "déferait la règle."
)


def cle(ligne: str) -> str | None:
    """La clé d'une ligne « Clé: valeur » ou « Clé: », None pour un élément de liste ou un blanc."""
    texte = ligne.strip()
    if not texte or texte.startswith("-") or ":" not in texte:
        return None
    return texte.split(":", 1)[0].strip()


def profondeur(ligne: str) -> int:
    return len(ligne) - len(ligne.lstrip(" "))


def en_tete(ligne: str) -> bool:
    """« Video: » ou « Vulkan: »: une clé sans valeur, qui ouvre une section."""
    return cle(ligne) is not None and ligne.rstrip().endswith(":")


def sans_en_tetes_vides(lignes: list[str]) -> list[str]:
    """Retire chaque en-tête que rien de plus profond ne suit, jusqu'à ce qu'il n'en reste aucun."""
    while True:
        for numero, ligne in enumerate(lignes):
            if not en_tete(ligne):
                continue
            suivante = next((autre for autre in lignes[numero + 1 :] if autre.strip()), None)
            if suivante is None or profondeur(suivante) <= profondeur(ligne):
                lignes = lignes[:numero] + lignes[numero + 1 :]
                break
        else:
            return lignes


def filtrer(config: str) -> tuple[str | None, list[str]]:
    """L'entrée sans les clés imposées (None s'il n'en reste rien), et ce qu'elle a perdu.

    Ce qui est perdu se lit « Section/Clé: valeur », par exemple
    « Video/Shader Mode: Legacy Recompiler (single-threaded) ».
    """
    if "\t" in config or "\r" in config:
        raise ValueError(f"entrée hors de la forme connue (tabulation ou retour): {config!r}")
    gardees: list[str] = []
    retirees: list[str] = []
    #: Les en-têtes ouverts au-dessus de la ligne lue: (profondeur, nom).
    ouverts: list[tuple[int, str]] = []
    for ligne in config.split("\n"):
        nom = cle(ligne)
        if nom is not None:
            while ouverts and ouverts[-1][0] >= profondeur(ligne):
                ouverts.pop()
        if nom in CLES_IMPOSEES:
            if not ligne.split(":", 1)[1].strip():
                raise ValueError(f"« {nom} » ouvre une section, la règle ne sait pas la retirer")
            retirees.append("/".join([*(n for _, n in ouverts), ligne.strip()]))
            continue
        gardees.append(ligne)
        if en_tete(ligne):
            ouverts.append((profondeur(ligne), nom))
    texte = "\n".join(sans_en_tetes_vides(gardees))
    if any(imposee in texte for imposee in CLES_IMPOSEES):
        raise ValueError(f"une clé imposée reste dans l'entrée filtrée: {texte!r}")
    return (texte if texte.strip() else None), retirees


def construire(octets: bytes, original: str, telecharge_le: str) -> dict:
    """La base filtrée, depuis les octets de l'original et le nom de son fichier."""
    datetime.strptime(telecharge_le, HEURE)  # refuse une autre forme
    brut = json.loads(octets)
    if brut.get("return_code") != 0 or not isinstance(brut.get("games"), dict):
        raise ValueError("l'original n'est pas une base de RPCS3 (return_code 0, games)")
    if absents := [serie for serie in EXCLUS if serie not in brut["games"]]:
        raise ValueError(f"exclusions absentes de l'original, donc sans effet: {absents}")
    jeux: dict[str, str] = {}
    retires: dict[str, list[str]] = {}
    vides: list[str] = []
    for serie, entree in brut["games"].items():
        config = entree.get("config") if isinstance(entree, dict) else None
        if not isinstance(config, str):
            raise ValueError(f"{serie}: pas de texte « config »")
        texte, retirees = filtrer(config)
        if retirees:
            retires[serie] = retirees
        if texte is None:
            vides.append(serie)
        elif serie not in EXCLUS:
            jeux[serie] = texte
    return {
        "source": SOURCE,
        "original": original,
        "original_sha256": hashlib.sha256(octets).hexdigest(),
        "telecharge_le": telecharge_le,
        "horodatage": brut["timestamp"],
        "horodatage_utc": datetime.fromtimestamp(brut["timestamp"], UTC).strftime(HEURE),
        "entrees_de_l_original": len(brut["games"]),
        "regle": REGLE,
        "pourquoi": POURQUOI,
        "retires": retires,
        "vides": vides,
        "exclus": {"titres": sorted(EXCLUS), "pourquoi": POURQUOI_EXCLUS},
        "jeux": jeux,
    }


def texte(base: dict) -> str:
    """La base telle qu'elle est rangée: une clé par ligne, lisible dans un diff."""
    return json.dumps(base, indent=1, ensure_ascii=False) + "\n"


def principal(arguments: list[str]) -> int:
    if len(arguments) != 2:
        sys.stderr.write(__doc__.split("\n\n")[1] + "\n")
        return 2
    original = Path(arguments[0]).resolve()
    if original.parent != BASE.parent:
        sys.stderr.write(f"l'original doit être rangé à côté de la base, dans {BASE.parent}\n")
        return 2
    base = construire(original.read_bytes(), original.name, arguments[1])
    BASE.write_text(texte(base), encoding="utf-8")
    sys.stdout.write(
        f"{BASE.name}: {len(base['jeux'])} entrées gardées sur "
        f"{base['entrees_de_l_original']}, {len(base['retires'])} amputées, "
        f"{len(base['vides'])} vidées, {len(base['exclus']['titres'])} exclues\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(principal(sys.argv[1:]))
