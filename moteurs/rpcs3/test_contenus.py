"""L'outil qui installe les contenus d'un titre PS3 dans son partage: chaque refus, et le jumeau.

Sans Docker ni RPCS3: un faux `docker` joue ce que le vrai a fait au labo le
4 décembre 2026 (essais/contenus-ps3), un RPCS3.log et le dossier installé,
sortie 127. Des paquets fabriqués ici, avec l'en-tête en clair des vrais: aucun
essai ne lit ~/roms ni n'écrit sous ~/.local/state/nel3ab.

Ce que ces essais ne prouvent pas: que RPCS3 installe vraiment un paquet (la
preuve du labo), ni qu'un jeu lise ce qui est installé (une partie).
"""

import contextlib
import fcntl
import hashlib
import io
import json
import os
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from moteurs.rpcs3 import adaptateur, contenus, essai
from moteurs.socle.lancement import DEPOT

images = essai.images

#: Les content ID des essais (en-têtes des paquets du propriétaire, lus le 4 décembre 2026).
BO2_DLC = "EP0002-BLES01717_00-CODBLACKOPS2DLC2"
BO2_MAJ = "EP0002-BLES01717_00-CODBLOPS2PATCH09"
BO1_DLC = "EP0002-BLES01031_00-CODBLACKOPSDLC02"
LBP1_DLC = "EP9000-BCES00141_00-PLITTLEBIG000001"
#: Le paquet que le propriétaire a reçu avec les autres et qu'aucune salle n'installe:
#: type de publication 0x0000, content ID d'éditeur EP9000 pour un jeu d'Activision.
FAUX_CORRECTIF = "EP9000-BLES01717_00-GAMEDATA00000000"
#: Ce que RPCS3 0.0.44-20683 écrit, au labo du 4 décembre 2026, en tête de journal
#: et pour un paquet installé (le titre du paquet de LittleBigPlanet tient sur deux lignes).
ENTETE_DU_JOURNAL = "\ufeffRPCS3 v0.0.44-20683-26c0f450 Alpha | master\nArchitecture: x64\n"
SUCCES = (
    "·S 0:00:00.123793 GUI: Successfully installed /paquet/paquet.pkg "
    "(title_id={titre}, title=LittleBigPlanet™\nDownloadable Content, version=01.00).\n"
)
#: Le refus de la mise à jour 1.19 de Black Ops II sans la 1.09, au labo.
REFUS_DE_VERSION = (
    "·E 0:00:00.086572 {PKG Installer} PKG: A target app version is required (01.09), "
    "but no PARAM.SFO was found for BLES01717. (path='/run-data/home/.config/rpcs3/dev_hdd0/"
    "game/BLES01717/PARAM.SFO', error=Not found)\n"
    "·E 0:00:00.091540 GUI: Cannot install /paquet/paquet.pkg.\n"
)


def paquet(
    chemin: Path,
    cid: str = BO2_DLC,
    publication: int = 0x8000,
    plateforme: int = 1,
    drm: int = 2,
    type_de_contenu: int = 4,
    dossier: str | None = None,
    taille: int | None = None,
    drapeaux: int = 0x8,
) -> Path:
    """Un paquet PS3 dont seul l'en-tête en clair est vrai (PKGHeader, unpkg.h:103-118).

    Les métadonnées suivent à 0xC0: DRM (1), type de contenu (2), et le dossier
    d'installation (0xA) quand `dossier` est donné, précédé de 8 octets comme
    dans les paquets de LittleBigPlanet.
    """
    meta = (
        struct.pack(">III", 1, 4, drm)
        + struct.pack(">III", 2, 4, type_de_contenu)
        + struct.pack(">III", 3, 4, drapeaux)
    )
    nombre = 3
    if dossier is not None:
        valeur = bytes(8) + dossier.encode() + bytes(0x20 - len(dossier))
        meta += struct.pack(">II", 0xA, len(valeur)) + valeur
        nombre += 1
    donnees = b"donnees chiffrees du paquet" * 4
    total = 0xC0 + len(meta) + len(donnees)
    entete = (
        b"\x7fPKG"
        + struct.pack(">HHIII", publication, plateforme, 0xC0, nombre, len(meta))
        + struct.pack(">I", 3)
        + struct.pack(">QQQ", total if taille is None else taille, 0xC0 + len(meta), len(donnees))
        + cid.encode().ljust(0x30, b"\0")
    )
    entete = entete.ljust(0xC0, b"\0")
    chemin.write_bytes(entete + meta + donnees)
    return chemin


def ecrit(chemin: Path, octets: bytes) -> Path:
    chemin.write_bytes(octets)
    return chemin


def licences(racine: Path, *cids: str) -> Path:
    dossier = racine / "licences"
    dossier.mkdir(exist_ok=True)
    for cid in cids:
        (dossier / f"{cid}.rap").write_bytes(bytes(16))
    return dossier


def configuration(racine: Path, **changes) -> dict:
    moteur = racine / "moteur"
    (moteur / "usr/bin").mkdir(parents=True, exist_ok=True)
    (moteur / "usr/bin/rpcs3").write_bytes(b"faux moteur")
    (racine / "state").mkdir(exist_ok=True)
    return {
        "image": "sha256:essai",
        "engine": str(moteur),
        "state": str(racine / "state"),
        "licences": str(licences(racine, BO2_DLC, LBP1_DLC)),
        **changes,
    }


def montages(argv: list[str]) -> dict[str, str]:
    """Chaque `-v source:cible[:ro]` d'une commande, par cible."""
    trouves = {}
    for n, valeur in enumerate(argv):
        if valeur == "-v":
            source, cible, *_ro = argv[n + 1].split(":")
            trouves[cible] = source
    return trouves


#: Un RPCS3 qui n'écrit aucun journal (tué avant, ou exécutable introuvable).
SANS_JOURNAL = object()


class FauxDocker:
    """`docker` tel que le labo l'a vu: `ps` et `inspect` des conteneurs qui tournent,
    `run` qui écrit le journal de RPCS3 et le dossier installé dans les montages,
    puis sort sur 127 (le plantage de RPCS3 au démontage, après --installpkg)."""

    def __init__(self, journal: str | None = None, sortie: int = 127, conteneurs=(), ps: int = 0):
        self.journal = journal
        self.sortie = sortie
        self.conteneurs = list(conteneurs)
        #: La sortie de `docker ps`: 1 quand dockerd ne répond pas.
        self.ps = ps
        self.appels: list[list[str]] = []

    def __call__(self, argv: list[str], delai: float | None = None):
        self.appels.append(list(argv))
        sortie, texte = 0, ""
        if argv[:2] == ["docker", "ps"]:
            texte = "".join(f"{nom}\n" for nom, _etiquettes, _montages in self.conteneurs)
            sortie = self.ps
        elif argv[:2] == ["docker", "inspect"]:
            texte = "".join(
                f"{nom}\t{json.dumps(etiquettes)}\t"
                f"{json.dumps([{'Source': s, 'Destination': '/x'} for s in sources])}\n"
                for nom, etiquettes, sources in self.conteneurs
                if nom in argv
            )
        elif argv[:2] == ["docker", "run"]:
            sortie = self.installer(argv)
        return subprocess.CompletedProcess(argv, sortie, texte, "")

    def installer(self, argv: list[str]) -> int:
        vus = montages(argv)
        travail = Path(vus["/run-data"])
        jeu = Path(vus["/run-data/home/.config/rpcs3/dev_hdd0/game"])
        paquet_lu = contenus.lire_entete(Path(vus["/paquet/paquet.pkg"]))
        if self.journal is None:
            texte = ENTETE_DU_JOURNAL + SUCCES.format(titre=paquet_lu.titre)
            (jeu / paquet_lu.dossier / "USRDIR").mkdir(parents=True, exist_ok=True)
            (jeu / paquet_lu.dossier / "PARAM.SFO").write_bytes(b"PSF\x00")
        elif self.journal is SANS_JOURNAL:
            return self.sortie
        else:
            texte = self.journal
        (travail / "home/.cache/rpcs3").mkdir(parents=True, exist_ok=True)
        (travail / "home/.cache/rpcs3/RPCS3.log").write_text(texte)
        return self.sortie

    def runs(self) -> list[list[str]]:
        return [argv for argv in self.appels if argv[:2] == ["docker", "run"]]


def titre(racine: Path, nom: str = "bles01717") -> Path:
    return racine / "state" / nom


def installer(config: dict, dossier: Path, *paquets: Path, docker: FauxDocker | None = None):
    """`installer` avec un faux docker: (le faux, la sortie JSON lue, l'erreur levée)."""
    docker = FauxDocker() if docker is None else docker
    sortie = io.StringIO()
    erreur = None
    try:
        with contextlib.redirect_stdout(sortie):
            contenus.installer(config, dossier, list(paquets), executer=docker)
    except (contenus.RefusError, contenus.InstallationRateeError, ValueError, OSError) as leve:
        erreur = leve
    lignes = [json.loads(ligne) for ligne in sortie.getvalue().splitlines()]
    return docker, lignes, erreur


def recu(dossier: Path) -> dict:
    return json.loads((dossier / "partage-rpcs3/contenus.json").read_text())


class EnTete(unittest.TestCase):
    def test_un_contenu_de_black_ops_ii_va_dans_le_dossier_de_son_titre(self):
        with tempfile.TemporaryDirectory() as temporaire:
            lu = contenus.lire_entete(paquet(Path(temporaire) / "dlc.pkg"))
        self.assertEqual(
            (lu.content_id, lu.titre, lu.dossier, lu.drm, lu.type_de_contenu),
            (BO2_DLC, "BLES01717", "BLES01717", 2, 4),
        )

    def test_un_contenu_de_littlebigplanet_va_dans_le_dossier_que_son_paquet_nomme(self):
        """Les 49 contenus de LittleBigPlanet du propriétaire nomment BCES00141DLC0
        (métadonnée 0xA); RPCS3 l'a créé au labo, pas BCES00141."""
        with tempfile.TemporaryDirectory() as temporaire:
            lu = contenus.lire_entete(
                paquet(Path(temporaire) / "lbp.pkg", LBP1_DLC, dossier="BCES00141DLC0")
            )
        self.assertEqual((lu.titre, lu.dossier), ("BCES00141", "BCES00141DLC0"))


class Refus(unittest.TestCase):
    """Chaque refus arrive avant toute commande Docker, sans rien créer sous l'état."""

    def refuse(self, construire, message: str, **changes):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            config = configuration(racine, **changes)
            chemin = construire(racine)
            docker, _lignes, erreur = installer(config, titre(racine), chemin)
            self.assertIsInstance(erreur, contenus.RefusError, erreur)
            self.assertIn(message, str(erreur))
            self.assertEqual(docker.appels, [])
            self.assertEqual(list((racine / "state").iterdir()), [])

    def test_chaque_paquet_refuse_par_son_en_tete(self):
        for nom, construire, message in (
            ("pas un paquet", lambda r: ecrit(r / "x.pkg", b"PK\x03\x04 une archive"), "PKG"),
            (
                "le faux correctif: publication 0x0000",
                lambda r: paquet(r / "fix.pkg", FAUX_CORRECTIF, publication=0, drm=3),
                "0x0000",
            ),
            ("paquet PSP", lambda r: paquet(r / "psp.pkg", plateforme=2), "plateforme"),
            (
                "content ID hors forme",
                lambda r: paquet(r / "x.pkg", "EP0002-BLES01717_00-COURT"),
                "content ID",
            ),
            (
                "taille annoncée fausse",
                lambda r: paquet(r / "x.pkg", taille=1 << 30),
                "taille",
            ),
            ("thème", lambda r: paquet(r / "x.pkg", type_de_contenu=9), "type de contenu 9"),
            ("licence", lambda r: paquet(r / "x.pkg", type_de_contenu=0xB), "type de contenu 11"),
            ("DRM réseau", lambda r: paquet(r / "x.pkg", drm=1), "DRM 1"),
            # Libre (DRM 3), pour que seule l'appartenance au titre le refuse: un contenu
            # payant tomberait aussi sur sa licence, que le dossier ne donne qu'au titre.
            (
                "Black Ops (BLES01031) pour Black Ops II",
                lambda r: paquet(r / "x.pkg", BO1_DLC, drm=3),
                "est un contenu de BLES01031, pas de BLES01717",
            ),
            (
                "dossier d'un autre titre",
                lambda r: paquet(r / "x.pkg", dossier="NPEB00001"),
                "NPEB00001",
            ),
            (
                "dossier qui remonte",
                lambda r: paquet(r / "x.pkg", dossier="../BLES01717"),
                "../BLES01717",
            ),
            (
                "contenu payant sans sa licence",
                lambda r: paquet(r / "x.pkg", "EP0002-BLES01717_00-CODBLACKOPS2DLC3"),
                "CODBLACKOPS2DLC3.rap",
            ),
            (
                "deux-points dans le chemin",
                lambda r: paquet(r / "a:b.pkg"),
                "a:b.pkg",
            ),
        ):
            with self.subTest(refus=nom):
                self.refuse(construire, message)

    def test_un_contenu_payant_sans_dossier_de_licences_est_refuse(self):
        self.refuse(lambda r: paquet(r / "dlc.pkg"), "licences", licences=None)

    def test_un_titre_hors_de_l_etat_ou_en_majuscules_est_refuse(self):
        for nom, dossier in (
            ("hors de l'état", lambda r: r / "ailleurs/bles01717"),
            ("majuscules", lambda r: r / "state/BLES01717"),
            ("pas un titre", lambda r: r / "state/neuve"),
        ):
            with self.subTest(titre=nom), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                docker, _lignes, erreur = installer(
                    configuration(racine), dossier(racine), paquet(racine / "dlc.pkg")
                )
                self.assertIsInstance(erreur, contenus.RefusError, erreur)
                self.assertEqual(docker.appels, [])

    def test_le_jumeau_les_memes_paquets_bien_formes_passent_la_verification(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            config = configuration(racine)
            lus = contenus.verifier(
                config,
                titre(racine),
                [
                    paquet(racine / "dlc.pkg"),
                    paquet(racine / "maj.pkg", BO2_MAJ, drm=3),
                ],
            )
            self.assertEqual([p.content_id for p in lus], [BO2_DLC, BO2_MAJ])
            lbp = contenus.verifier(
                config,
                titre(racine, "bces00611"),
                [paquet(racine / "lbp.pkg", LBP1_DLC, dossier="BCES00141DLC0")],
            )
            self.assertEqual([p.dossier for p in lbp], ["BCES00141DLC0"])
            self.assertEqual(list((racine / "state").iterdir()), [])


class Installation(unittest.TestCase):
    def test_un_paquet_installe_ecrit_le_recu_que_la_salle_lit(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            config = configuration(racine)
            chemin = paquet(racine / "dlc.pkg")
            docker, lignes, erreur = installer(config, titre(racine), chemin)
            self.assertIsNone(erreur)
            partage = titre(racine) / "partage-rpcs3"
            lu = recu(titre(racine))
            self.assertEqual(lu["format"], 1)
            self.assertEqual(lu["titre"], "BLES01717")
            (entree,) = lu["contenus"]
            self.assertEqual(entree["content_id"], BO2_DLC)
            self.assertEqual(entree["dossier"], "BLES01717")
            self.assertEqual(entree["drm"], 2)
            self.assertEqual(entree["sha256"], hashlib.sha256(chemin.read_bytes()).hexdigest())
            self.assertEqual(entree["octets"], chemin.stat().st_size)
            self.assertEqual(entree["paquet"], "dlc.pkg")
            self.assertEqual(entree["rpcs3"], "0.0.44-20683-26c0f450")
            self.assertEqual(entree["sortie"], 127)
            self.assertIn("Successfully installed /paquet/paquet.pkg", entree["ligne"])
            self.assertRegex(entree["installe_le"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
            journal = partage / entree["journal"]
            self.assertTrue(journal.is_file() and not journal.is_symlink())
            self.assertIn("Successfully installed", journal.read_text())
            # La salle lit ce reçu tel quel: le format est celui de l'adaptateur.
            self.assertEqual(
                adaptateur.lire_recu(partage, "BLES01717"),
                [adaptateur.Contenu(BO2_DLC, "BLES01717", "BLES01717", 2)],
            )
            self.assertEqual(lignes[-1]["installe"], BO2_DLC)
            # Le dossier de travail de RPCS3 part; le verrou du partage est rendu.
            self.assertFalse((partage / "installation").exists())
            with open(partage / "ecrivain.lock", "a") as verrou:
                fcntl.flock(verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)
            (run,) = docker.runs()
            self.verifier_le_conteneur(run, racine, chemin)

    def verifier_le_conteneur(self, argv: list[str], racine: Path, chemin: Path):
        """Le conteneur d'une salle, sans manette ni carte: aucun réseau, aucun privilège,
        le compte de l'hôte, le paquet en lecture seule, le seul dev_hdd0/game du partage."""
        for attendu in (
            "--network",
            "none",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pids-limit=512",
            "--rm",
        ):
            self.assertIn(attendu, argv)
        self.assertEqual(argv[argv.index("--user") + 1], f"{os.getuid()}:{os.getgid()}")
        self.assertNotIn("--device", argv)
        self.assertFalse(any(a.startswith("--device") for a in argv))
        volumes = [argv[n + 1] for n, a in enumerate(argv) if a == "-v"]
        partage = racine / "state/bles01717/partage-rpcs3"
        self.assertEqual(
            volumes,
            [
                f"{racine / 'moteur'}:/emulator:ro",
                f"{partage / 'installation'}:/run-data",
                f"{partage / 'game'}:/run-data/home/.config/rpcs3/dev_hdd0/game",
                f"{chemin}:/paquet/paquet.pkg:ro",
            ],
        )
        image = argv.index("sha256:essai")
        self.assertEqual(
            argv[image + 1 :],
            ["/emulator/usr/bin/rpcs3", "--headless", "--installpkg", "/paquet/paquet.pkg"],
        )

    def test_rpcs3_refuse_la_mise_a_jour_sans_la_precedente(self):
        """La 1.19 de Black Ops II demande la 1.09 (labo du 4 décembre 2026): RPCS3
        n'écrit rien et le dit dans son journal. Pas de reçu, la raison est nommée."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            docker = FauxDocker(journal=ENTETE_DU_JOURNAL + REFUS_DE_VERSION)
            _docker, lignes, erreur = installer(
                configuration(racine),
                titre(racine),
                paquet(racine / "maj.pkg", BO2_MAJ, drm=3),
                docker=docker,
            )
            self.assertIsInstance(erreur, contenus.InstallationRateeError, erreur)
            self.assertIn("01.09", str(erreur))
            self.assertFalse((titre(racine) / "partage-rpcs3/contenus.json").exists())
            self.assertEqual(lignes, [])

    def test_seule_la_ligne_de_rpcs3_dit_qu_un_paquet_est_installe(self):
        """Sortie 0 ou 127 (le plantage de RPCS3 au démontage, mesuré au labo, aussi le
        code de Docker pour une commande introuvable): la ligne « Successfully installed »
        décide. Un autre code refuse même avec la ligne; aucune ligne refuse avec 127."""
        succes = ENTETE_DU_JOURNAL + SUCCES.format(titre="BLES01717")
        for cas, (sortie, journal, installe) in enumerate(
            (
                (127, None, True),
                (0, None, True),
                (125, None, False),
                (137, None, False),
                (127, ENTETE_DU_JOURNAL, False),
                (127, "", False),
                (127, SANS_JOURNAL, False),
                (127, succes.replace("/paquet/paquet.pkg", "/paquet/autre.pkg"), False),
            )
        ):
            with (
                self.subTest(cas=cas, sortie=sortie),
                tempfile.TemporaryDirectory() as temporaire,
            ):
                racine = Path(temporaire)
                docker = FauxDocker(journal=journal, sortie=sortie)
                _docker, _lignes, erreur = installer(
                    configuration(racine), titre(racine), paquet(racine / "dlc.pkg"), docker=docker
                )
                fait = (titre(racine) / "partage-rpcs3/contenus.json").exists()
                self.assertEqual(fait, installe, erreur)
                if not installe:
                    self.assertIsInstance(erreur, contenus.InstallationRateeError)

    def test_une_salle_ps3_qui_tourne_refuse_l_installation(self):
        """Une salle qui monte l'état PS3 ou le moteur RPCS3 de la configuration, ou un
        conteneur qui monte le partage: refus avant le verrou et avant `docker run`. Le
        jumeau, Jellyfin, ne monte rien de tout cela."""
        for nom, etiquettes, sources, refuse in (
            ("salle PS3", {"nel3ab.room-root": "/s/salles/1"}, ["@state/bles01951/neuve"], True),
            ("salle sur le moteur", {"nel3ab.room-root": "/s/salles/2"}, ["@moteur"], True),
            ("labo sur le partage", {}, ["@state/bles01717/partage-rpcs3/game"], True),
            ("salle Switch", {"nel3ab.room-root": "/s/salles/3"}, ["/state/switch/x"], False),
            ("jellyfin", {"com.docker.compose.service": "jellyfin"}, ["/media"], False),
        ):
            with self.subTest(conteneur=nom), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                sources = [s.replace("@", f"{racine}/") for s in sources]
                docker = FauxDocker(conteneurs=[(nom.replace(" ", "-"), etiquettes, sources)])
                _docker, _lignes, erreur = installer(
                    configuration(racine), titre(racine), paquet(racine / "dlc.pkg"), docker=docker
                )
                self.assertEqual(docker.runs() == [], refuse, erreur)
                if refuse:
                    self.assertIsInstance(erreur, contenus.RefusError)
                    self.assertIn(nom.replace(" ", "-"), str(erreur))

    def test_sans_reponse_de_docker_aucune_salle_n_est_prouvee_absente(self):
        """`docker ps` en échec ne liste rien: ce silence n'est pas « aucune salle »."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            docker = FauxDocker(ps=1)
            _docker, _lignes, erreur = installer(
                configuration(racine), titre(racine), paquet(racine / "dlc.pkg"), docker=docker
            )
            self.assertIsInstance(erreur, contenus.RefusError, erreur)
            self.assertIn("docker ps", str(erreur))
            self.assertEqual(docker.runs(), [])

    def test_un_partage_tenu_par_une_salle_refuse_l_installation(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            partage = titre(racine) / "partage-rpcs3"
            partage.mkdir(parents=True)
            with open(partage / "ecrivain.lock", "a") as verrou:
                fcntl.flock(verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)
                docker, _lignes, erreur = installer(
                    configuration(racine), titre(racine), paquet(racine / "dlc.pkg")
                )
            self.assertIsInstance(erreur, contenus.RefusError)
            self.assertIn("ecrivain.lock", str(erreur))
            self.assertEqual(docker.runs(), [])

    def test_un_contenu_deja_installe_a_l_identique_ne_repart_pas(self):
        """Relancer la commande après un refus ne réinstalle pas ce qui l'est déjà; un
        autre paquet du même content ID remplace son entrée, les autres restent."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            config = configuration(racine)
            dlc = paquet(racine / "dlc.pkg")
            maj = paquet(racine / "maj.pkg", BO2_MAJ, drm=3)
            installer(config, titre(racine), maj, dlc)
            docker, lignes, erreur = installer(config, titre(racine), dlc)
            self.assertIsNone(erreur)
            self.assertEqual(docker.runs(), [])
            self.assertEqual(lignes, [{"deja_installe": BO2_DLC, "dossier": "BLES01717"}])
            autre = paquet(racine / "dlc-bis.pkg")
            with autre.open("r+b") as fichier:
                fichier.seek(-1, os.SEEK_END)
                fichier.write(b"!")
            docker, _lignes, erreur = installer(config, titre(racine), autre)
            self.assertIsNone(erreur)
            self.assertEqual(len(docker.runs()), 1)
            entrees = recu(titre(racine))["contenus"]
            self.assertEqual([e["content_id"] for e in entrees], [BO2_MAJ, BO2_DLC])
            self.assertEqual(entrees[1]["paquet"], "dlc-bis.pkg")

    def test_un_paquet_rate_arrete_la_suite_et_garde_ce_qui_est_fait(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            config = configuration(racine)
            dlc3 = "EP0002-BLES01717_00-CODBLACKOPS2DLC3"
            licences(racine, dlc3)
            journaux = iter([None, ENTETE_DU_JOURNAL + REFUS_DE_VERSION])
            docker = FauxDocker()
            original = docker.installer

            def installer_tour_a_tour(argv):
                docker.journal = next(journaux)
                return original(argv)

            docker.installer = installer_tour_a_tour
            _docker, _lignes, erreur = installer(
                config,
                titre(racine),
                paquet(racine / "dlc.pkg"),
                paquet(racine / "maj.pkg", BO2_MAJ, drm=3),
                paquet(racine / "dlc3.pkg", dlc3),
                docker=docker,
            )
            self.assertIsInstance(erreur, contenus.InstallationRateeError)
            self.assertEqual(len(docker.runs()), 2)
            self.assertEqual([e["content_id"] for e in recu(titre(racine))["contenus"]], [BO2_DLC])

    def test_l_hote_ne_suit_aucun_lien_du_partage(self):
        """Le partage est écrit par des conteneurs: un lien à la place du reçu, de son
        fichier partiel, du dossier de travail ou du partage lui-même est refusé, et le
        fichier de l'hôte ne change pas."""
        for lieu in ("contenus.json", "contenus.json.partiel", "installation", "partage-rpcs3"):
            with self.subTest(lien=lieu), tempfile.TemporaryDirectory() as temporaire:
                racine = Path(temporaire)
                config = configuration(racine)
                hote = racine / "hote"
                hote.mkdir()
                (hote / "fichier").write_text("à l'hôte")
                partage = titre(racine) / "partage-rpcs3"
                if lieu == "partage-rpcs3":
                    titre(racine).mkdir(parents=True)
                    partage.symlink_to(hote)
                else:
                    partage.mkdir(parents=True)
                    (partage / lieu).symlink_to(
                        hote if lieu == "installation" else hote / "fichier"
                    )
                _docker, _lignes, erreur = installer(
                    config, titre(racine), paquet(racine / "x.pkg")
                )
                self.assertIsInstance(erreur, OSError, erreur)
                self.assertIn("aucun lien", str(erreur))
                self.assertEqual(sorted(p.name for p in hote.iterdir()), ["fichier"])
                self.assertEqual((hote / "fichier").read_text(), "à l'hôte")

    def test_le_dossier_de_travail_d_une_installation_coupee_est_refait(self):
        """Une installation coupée a laissé son journal, et le dossier qu'elle avait
        commencé: seul un journal neuf peut dire que CE paquet est installé."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            (titre(racine) / "partage-rpcs3/game/BLES01717").mkdir(parents=True)
            travail = titre(racine) / "partage-rpcs3/installation/home/.cache/rpcs3"
            travail.mkdir(parents=True)
            (travail / "RPCS3.log").write_text(ENTETE_DU_JOURNAL + SUCCES.format(titre="BLES01717"))
            docker = FauxDocker(journal=SANS_JOURNAL)
            _docker, _lignes, erreur = installer(
                configuration(racine), titre(racine), paquet(racine / "dlc.pkg"), docker=docker
            )
            # Le journal d'hier ne fait pas passer un paquet que RPCS3 n'a pas installé.
            self.assertIsInstance(erreur, contenus.InstallationRateeError)
            self.assertFalse((titre(racine) / "partage-rpcs3/contenus.json").exists())


#: Les drapeaux de la mise à jour 1.19 de Black Ops II (métadonnée 3, journal de RPCS3
#: au labo: « EBOOT, HDD_MC, PATCH, RENAME_DIRECTORY, DISC_BOUND »), et d'un contenu (HDD_MC).
MISE_A_JOUR = 0x85A


def maj(racine: Path, nom: str = "maj.pkg") -> Path:
    return paquet(racine / nom, BO2_MAJ, drm=3, drapeaux=MISE_A_JOUR)


class OrdreDesMisesAJour(unittest.TestCase):
    """Au labo le 4 décembre 2026, RPCS3 a refusé la 1.19 de Black Ops II seule (elle vise
    la 1.09), puis l'a acceptée une fois un contenu installé: le PARAM.SFO du contenu n'a
    pas d'APP_VER, et RPCS3 laisse passer sans comparer (unpkg.cpp:723-790). L'outil
    refuse cet ordre, sauf si le propriétaire le demande."""

    def test_une_mise_a_jour_sur_un_contenu_deja_installe_est_refusee(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            config = configuration(racine)
            installer(config, titre(racine), paquet(racine / "dlc.pkg"))
            docker, _lignes, erreur = installer(config, titre(racine), maj(racine))
            self.assertIsInstance(erreur, contenus.RefusError, erreur)
            self.assertIn("APP_VER", str(erreur))
            self.assertEqual(docker.runs(), [])

    def test_une_mise_a_jour_apres_un_contenu_du_meme_appel_est_refusee_avant_tout(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            docker, _lignes, erreur = installer(
                configuration(racine), titre(racine), paquet(racine / "dlc.pkg"), maj(racine)
            )
            self.assertIsInstance(erreur, contenus.RefusError, erreur)
            self.assertIn("avant les contenus", str(erreur))
            self.assertEqual(docker.appels, [])

    def test_jumeau_la_mise_a_jour_d_abord_puis_le_contenu_passe(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            docker, _lignes, erreur = installer(
                configuration(racine), titre(racine), maj(racine), paquet(racine / "dlc.pkg")
            )
            self.assertIsNone(erreur)
            self.assertEqual(len(docker.runs()), 2)

    def test_jumeau_sur_une_mise_a_jour_deja_installee_la_suivante_passe(self):
        """Un PARAM.SFO qui porte un APP_VER: RPCS3 compare lui-même les versions."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            jeu = titre(racine) / "partage-rpcs3/game/BLES01717"
            jeu.mkdir(parents=True)
            (jeu / "PARAM.SFO").write_bytes(
                images.psf({"TITLE_ID": "BLES01717", "CATEGORY": "GD", "APP_VER": "01.09"})
            )
            docker, _lignes, erreur = installer(configuration(racine), titre(racine), maj(racine))
            self.assertIsNone(erreur)
            self.assertEqual(len(docker.runs()), 1)

    def test_le_proprietaire_peut_passer_outre_et_le_recu_le_garde(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            config = configuration(racine)
            installer(config, titre(racine), paquet(racine / "dlc.pkg"))
            with contextlib.redirect_stdout(io.StringIO()):
                contenus.installer(
                    config,
                    titre(racine),
                    [maj(racine)],
                    executer=FauxDocker(),
                    sans_controle_de_version=True,
                )
            entrees = recu(titre(racine))["contenus"]
            self.assertEqual(entrees[-1]["content_id"], BO2_MAJ)
            self.assertIs(entrees[-1]["controle_de_version"], False)
            self.assertIs(entrees[0]["controle_de_version"], True)


class Principal(unittest.TestCase):
    def test_lance_comme_le_proprietaire_un_refus_sort_sur_10(self):
        """Un vrai sous-processus `python3 -m`, comme la recette de docs/playstation.md."""
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            config = racine / "ps3.json"
            config.write_text(json.dumps(configuration(racine)))
            faux = paquet(racine / "fix.pkg", FAUX_CORRECTIF, publication=0, drm=3)
            fini = subprocess.run(  # noqa: S603 -- l'interpréteur système, un module du dépôt
                [
                    "/usr/bin/python3",
                    "-B",
                    "-m",
                    "moteurs.rpcs3.contenus",
                    "verifier",
                    "--config",
                    str(config),
                    "--titre",
                    str(titre(racine)),
                    str(faux),
                ],
                cwd=DEPOT,
                env={"PATH": "/usr/bin:/bin", "HOME": temporaire},
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(fini.returncode, 10, fini.stderr)
        self.assertIn("0x0000", fini.stderr)
        self.assertEqual(fini.stdout, "")

    def test_une_configuration_absente_est_un_refus(self):
        with (
            tempfile.TemporaryDirectory() as temporaire,
            contextlib.redirect_stderr(io.StringIO()) as erreur,
        ):
            code = contenus.principal(
                [
                    "verifier",
                    "--config",
                    str(Path(temporaire) / "absente.json"),
                    "--titre",
                    str(Path(temporaire) / "state/bles01717"),
                    str(Path(temporaire) / "dlc.pkg"),
                ]
            )
        self.assertEqual(code, 10)
        self.assertIn("absente.json", erreur.getvalue())

    def test_le_jumeau_verifie_et_sort_sur_0(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            config = racine / "ps3.json"
            config.write_text(json.dumps(configuration(racine)))
            with contextlib.redirect_stdout(io.StringIO()) as sortie:
                code = contenus.principal(
                    [
                        "verifier",
                        "--config",
                        str(config),
                        "--titre",
                        str(titre(racine)),
                        str(paquet(racine / "dlc.pkg")),
                    ]
                )
        self.assertEqual(code, 0)
        (ligne,) = [json.loads(x) for x in sortie.getvalue().splitlines()]
        self.assertEqual(ligne["content_id"], BO2_DLC)
        self.assertEqual(ligne["dossier"], "BLES01717")


if __name__ == "__main__":
    unittest.main()
