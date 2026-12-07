"""Ce que Refresh sert après l'import, relu par ses API (`proposition.md` §3.9, « Vérifié après »).

    /usr/bin/python3 -m moteurs.rpcs3.lbp.verifier --plan PLAN [--config CONFIG] \\
        [--sortie RAPPORT] [--chiffres ~/.local/share/nel3ab/lbp/chiffres-archive.json]

Pour l'opérateur, les services de l'unité en marche. Aucune salle ne charge ce
module, et il n'écrit rien dans Refresh : il lit.

1. Les niveaux d'`archive` par l'API v3 (`levels/byUser`, page par page, sans
   connexion) : leur nombre, et pour chaque niveau du plan publié par sa racine,
   le titre, la racine, le jeu, le team pick, `isReUpload` et
   `originalPublisher`. Un niveau du plan absent, un niveau d'`archive` hors
   du plan : nommés.
2. Les rôles : TOUS les utilisateurs de Refresh doivent être au rôle ordinaire
   (0), lus par `users/newest` (tous, page par page, sans connexion), et la liste
   doit être entière (son total annoncé, `archive` et `nel3ab-import` dedans).
   Avec `UseTicketVerification` à faux, n'importe quel moteur peut se présenter
   sous n'importe quel nom ; en lecture seule, Trusted et au-dessus écrivent
   encore, et un administrateur passe tout. Un seul rôle non nul après l'import
   rend la vérification fausse, quel que soit l'utilisateur.
3. Ce que voit un jeton de chaque jeu : `slots/mmpicks` par l'API du jeu,
   connecté comme `archive` avec le ticket du titre. Refresh filtre par jeu
   (`FilterByGameVersion`) : LBP1 voit les niveaux LBP1, LBP2 voit LBP1 et
   LBP2, LBP3 voit les trois. Le labo serveur l'a vu sur 62 niveaux (20, 40, et
   une page de 50 pleine) ; ici, le total que Refresh annonce est comparé au
   nombre attendu.

4. Avec `--chiffres` (ADR D84) : les chiffres de l'archive arrivés dans les
   statistiques de chaque niveau titulaire, lus dans la même liste : cœurs,
   pouces haut et bas, parties uniques, chacun au moins celui du fichier. Notre
   Refresh les ajoute quand son travail de fond recalcule un niveau, 500 niveaux
   par minute : un niveau encore en dessous est nommé, et la vérification est
   fausse. La relancer quelques minutes après le départ de l'unité.

Les services de l'unité ne se redémarrent pas d'ici : un 429 fait attendre la
fin du blocage (180 s pour les listes) puis reprendre, `ESSAIS_429` fois au plus.
"""

import argparse
import json
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path
from typing import Any

from moteurs.rpcs3.lbp import commun, importer

#: `LevelListEndpointLimits.BlockDuration` (180 s), plus une marge.
ATTENTE_429_S = 185.0
ESSAIS_429 = 4
#: Ce qu'un jeton de chaque jeu doit voir (`LevelEnumerableExtensions.FilterByGameVersion`).
VUS_PAR = {"lbp1": ("lbp1",), "lbp2": ("lbp1", "lbp2"), "lbp3": ("lbp1", "lbp2", "lbp3")}


class Verification:
    def __init__(self, reseau: commun.Transport, dormir: Callable[[float], None] = time.sleep):
        self.reseau = reseau
        self.dormir = dormir
        self.attentes = 0

    def demander(
        self, methode: str, chemin: str, corps: bytes | None = None, entetes: dict | None = None
    ) -> commun.Reponse:
        for _ in range(ESSAIS_429 + 1):
            reponse = self.reseau.http(methode, chemin, corps, entetes)
            if reponse.status != 429:
                return reponse
            self.attentes += 1
            self.dormir(ATTENTE_429_S)
        raise importer.ImportRateError(f"{chemin}: 429 après {ESSAIS_429} attentes")

    def utilisateurs(self) -> tuple[dict[str, Any], int | None]:
        """Chaque utilisateur de Refresh et son rôle, et le total que Refresh annonce.

        `users/newest` (`NewestUsersCategory`) les donne tous, sans connexion, tant que
        `PermitShowingOnlineUsers` reste vrai, son défaut. Faux, la liste répond 404 :
        la vérification s'arrête au lieu de juger sur une liste vide."""
        trouves: dict[str, Any] = {}
        debut, total = 0, None
        while True:
            reponse = self.demander(
                "GET", f"/api/v3/users/newest?skip={debut + 1}&count={importer.PAGE}"
            )
            corps = importer.json_de(reponse)
            if reponse.status != 200 or not isinstance(corps, dict):
                raise importer.ImportRateError(f"liste des utilisateurs: {reponse.status}")
            page = corps.get("data") or []
            for utilisateur in page:
                trouves[str(utilisateur["username"])] = utilisateur.get("role")
            total = (corps.get("listInfo") or {}).get("totalItems")
            debut += importer.PAGE
            if len(page) < importer.PAGE or (isinstance(total, int) and debut >= total):
                return trouves, total

    def role(self, nom: str) -> int | None:
        reponse = self.demander("GET", f"/api/v3/users/name/{urllib.parse.quote(nom)}")
        donnees = (importer.json_de(reponse) or {}).get("data") or {}
        return donnees.get("role") if reponse.status == 200 else None

    def mmpicks(self, jeu: str) -> int:
        """Le total des team picks que voit un joueur : connecté comme `nel3ab-import`, qui n'a rien
        publié. Connecté comme `archive`, ses propres sous-niveaux apparaîtraient en plus."""
        cookie = importer.jeton_jeu(self.reseau, jeu, importer.IMPORT)
        reponse = self.demander(
            "GET",
            "/lbp/slots/mmpicks?pageStart=1&pageSize=1",
            None,
            {"Cookie": cookie, "User-Agent": commun.USER_AGENTS[jeu]},
        )
        if reponse.status != 200:
            raise importer.ImportRateError(f"mmpicks en {jeu}: {reponse.status}")
        total = ET.fromstring(reponse.corps).get("total")  # noqa: S314 -- notre Refresh
        return int(total) if total is not None else -1


#: Les chiffres du fichier et leur nom dans un niveau de l'API v3 (`ApiGameLevelResponse`).
CHIFFRES_API = {
    "hearts": "hearts",
    "yay": "yayRatings",
    "boo": "booRatings",
    "uniquePlays": "uniquePlays",
}


def chiffres_en_dessous(publie: dict, attendus: dict) -> list[str]:
    """Les chiffres de l'archive qu'un niveau publié n'atteint pas."""
    return [
        cle
        for cle, champ in CHIFFRES_API.items()
        if not isinstance(publie.get(champ), int) or publie[champ] < attendus[cle]
    ]


def ecarts_de_chiffres(publie: dict, racine: str, chiffres: dict | None) -> list[str]:
    if chiffres is None:
        return []
    if racine not in chiffres:
        return ["absent du fichier"]
    return chiffres_en_dessous(publie, chiffres[racine])


def verifier(
    plan: list[dict], verification: Verification, chiffres: dict | None = None
) -> dict[str, Any]:
    titulaires = [n for n in plan if n["meme_racine_que"] is None]
    serveur = importer.lister(f"byUser?u={importer.ARCHIVE}", verification.demander)
    par_racine = {n["rootLevelHash"]: n for n in serveur}
    for n in importer.sous_niveaux(plan, verification.demander):
        par_racine.setdefault(n["rootLevelHash"], n)
    racines_du_plan = {n["racine"] for n in titulaires}
    lignes, absents = [], []
    for n in titulaires:
        publie = par_racine.get(n["racine"])
        if publie is None:
            absents.append(n["id_archive"])
            continue
        lignes.append(
            {
                "chiffres": ecarts_de_chiffres(publie, n["racine"], chiffres),
                "titre": publie.get("title") == n["titre"],
                "jeu": publie.get("gameVersion") == commun.VERSIONS[n["jeu"]],
                "team_pick": bool(publie.get("teamPicked")),
                "reupload": bool(publie.get("isReUpload")),
                "createur": publie.get("originalPublisher") == n["auteur"],
                "id_archive": n["id_archive"],
                "jeu_du_plan": n["jeu"],
                "sous_niveau": n["sous_niveau"],
            }
        )
    rapport: dict[str, Any] = {
        "attendus": len(titulaires),
        "meme_racine": len(plan) - len(titulaires),
        "niveaux_d_archive": len(serveur),
        "presents": len(lignes),
        "absents": absents,
        "hors_plan": sorted(
            int(n["levelId"]) for n in serveur if n["rootLevelHash"] not in racines_du_plan
        ),
    }
    for cle in ("titre", "jeu", "team_pick", "reupload", "createur"):
        rapport[f"{cle}_faux"] = [ligne["id_archive"] for ligne in lignes if not ligne[cle]]
    rapport["roles"] = {nom: verification.role(nom) for nom in (importer.ARCHIVE, importer.IMPORT)}
    tous, total = verification.utilisateurs()
    rapport["utilisateurs"] = {"lus": len(tous), "annonces": total}
    rapport["roles_non_nuls"] = {nom: role for nom, role in sorted(tous.items()) if role != 0}
    liste_entiere = total == len(tous) and importer.ARCHIVE in tous and importer.IMPORT in tous
    choisis = {
        jeu: sum(
            1
            for ligne in lignes
            if ligne["jeu_du_plan"] == jeu and ligne["team_pick"] and not ligne["sous_niveau"]
        )
        for jeu in commun.TITRES
    }
    rapport["jetons"] = {
        jeu: {"vus": verification.mmpicks(jeu), "attendus": sum(choisis[j] for j in VUS_PAR[jeu])}
        for jeu in commun.TITRES
    }
    if chiffres is not None:
        rapport["chiffres_en_dessous"] = {
            ligne["id_archive"]: ligne["chiffres"] for ligne in lignes if ligne["chiffres"]
        }
    rapport["attentes_429"] = verification.attentes
    rapport["bon"] = (
        not absents
        and not rapport["hors_plan"]
        and all(
            not rapport[f"{cle}_faux"]
            for cle in ("titre", "jeu", "team_pick", "reupload", "createur")
        )
        and all(role == 0 for role in rapport["roles"].values())
        and liste_entiere
        and not rapport["roles_non_nuls"]
        and all(v["vus"] == v["attendus"] for v in rapport["jetons"].values())
        and not rapport.get("chiffres_en_dessous")
    )
    return rapport


def principal(arguments: list[str]) -> int:
    analyse = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    analyse.add_argument("--plan", type=Path, required=True)
    analyse.add_argument("--config", type=Path, default=commun.CONFIG)
    analyse.add_argument("--sortie", type=Path)
    analyse.add_argument("--chiffres", type=Path)
    options = analyse.parse_args(arguments)
    try:
        plan, _ = importer.lire_plan(options.plan)
        config = commun.lire_config(options.config)
        chiffres = None
        if options.chiffres is not None:
            chiffres = json.loads(commun.lire_sans_lien(options.chiffres))["levels"]
    except (importer.PlanError, commun.ConfigError, OSError, ValueError, KeyError) as refus:
        sys.stderr.write(f"vérification refusée: {refus}\n")
        return commun.REFUS
    try:
        with commun.Relais(config.relais, config.comptes.parent / "relais-verifier.err") as reseau:
            rapport = verifier(plan, Verification(reseau), chiffres)
    except (importer.ImportRateError, commun.RelaisError) as rate:
        sys.stderr.write(f"vérification arrêtée: {rate}\n")
        return commun.RATE
    texte = json.dumps(rapport, ensure_ascii=False, indent=1)
    if options.sortie is not None:
        commun.ecrire_prive(options.sortie.parent, options.sortie.name, texte.encode())
    sys.stdout.write(texte + "\n")
    return 0 if rapport["bon"] else commun.RATE


if __name__ == "__main__":
    sys.exit(principal(sys.argv[1:]))
