"""Le relevé, contre un faux `/proc` et un faux `/sys`.

Sans GPU, sans émulateur et sans droits: la machine est un dossier temporaire
dont chaque fichier imite le format réel (voir `echantillons/`). Deux relevés
successifs, avec des compteurs qui avancent d'une quantité connue, prouvent les
écarts au dixième près.
"""

import json
import os
from datetime import UTC
from pathlib import Path
from unittest.mock import Mock

import pytest

from nel3ab_control.boite_noire import releve
from nel3ab_control.boite_noire.declencheur import Declencheur, Suiveur
from nel3ab_control.boite_noire.releve import Racines, Releveur
from nel3ab_control.boite_noire.service import BoiteNoire
from nel3ab_control.journal import Journal
from nel3ab_control.settings import Settings

ECHANTILLONS = Path(__file__).parent / "echantillons"
DOCKER_ID = "c0" * 32
DOCKER_JELLYFIN = "d1" * 32
RYUJINX, RENDU, AUTRE_FIL = 4242, 4250, 4251
WORKER, TIERS, SOI = 900, 700, 1
#: Le compacteur de mémoire du noyau, un service qui dort, et un processus qui
#: naît entre deux relevés: ce que `autres` doit voir ou taire.
KCOMPACTD, DORMEUR, NOUVEAU, CRON = 101, 300, 5000, 310


def _ecrire(chemin: Path, texte: str) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(texte, encoding="utf-8")


def _stat(
    pid: int, nom: str, tics: int, coeur: int = 0, etat: str = "S", naissance: int = 0
) -> str:
    # utime au rang 11, stime au rang 12, naissance au rang 19, cœur au rang 36
    # après la parenthèse.
    champs = (
        [etat]
        + ["0"] * 10
        + [str(tics), "0"]
        + ["0"] * 6
        + [str(naissance)]
        + ["0"] * 16
        + [str(coeur)]
    )
    return f"{pid} ({nom}) " + " ".join(champs) + "\n"


class Machine:
    """Une fausse lgf, dont on fait avancer les compteurs entre deux relevés."""

    def __init__(self, racine: Path) -> None:
        self.r = Racines(
            proc=racine / "proc",
            carte=racine / "carte",
            hwmon=racine / "hwmon",
            dri=racine / "dri",
            cgroup=racine / "cgroup",
            docker=racine / "docker",
            kfd=racine / "kfd",
            block=racine / "block",
        )
        #: Ce que la machine attend le disque par pas, en microsecondes.
        self.attente_io_us = 0
        #: L'état du second fil de Ryujinx, `D` quand il dort sur le disque.
        self.etat_autre_fil = "S"
        #: Un fil de `bash` qui dort sur le disque, dans le conteneur de Jellyfin.
        self.bash_bloque = False
        #: La naissance du processus qui porte le pid `DORMEUR`: la changer, c'est
        #: donner ce pid à un autre processus.
        self.naissance_dormeur = 1234
        # Le disque entier, son volume LVM, une boucle et une partition: seuls
        # les deux premiers sont des disques pour `/sys/block`.
        for nom in ("nvme0n1", "dm-0", "loop0"):
            (self.r.block / nom).mkdir(parents=True)
        _ecrire(self.r.block / "dm-0" / "dm" / "name", "ubuntu--vg-ubuntu--lv\n")
        self.kfd = self.r.kfd
        p = self.r.proc
        _ecrire(p / "cpuinfo", (ECHANTILLONS / "cpuinfo.txt").read_text())
        _ecrire(p / "loadavg", "3.10 3.33 3.19 3/900 12345\n")
        _ecrire(p / "meminfo", (ECHANTILLONS / "meminfo.txt").read_text())
        for genre in ("cpu", "memory", "io"):
            _ecrire(p / "pressure" / genre, "some avg10=1.95 avg60=1.40 avg300=1.25 total=1\n")
        _ecrire(p / "sys/kernel/pid_max", "4194304\n")
        # Ryujinx dans son conteneur, avec deux fils.
        _ecrire(p / str(RYUJINX) / "comm", "Ryujinx\n")
        _ecrire(p / str(RYUJINX) / "cgroup", f"0::/system.slice/docker-{DOCKER_ID}.scope\n")
        _ecrire(p / str(WORKER) / "comm", "nel3ab-worker\n")
        _ecrire(p / str(TIERS) / "comm", "bash\n")
        _ecrire(p / str(SOI) / "comm", "python3\n")
        # Le jeu, monté dans le conteneur comme le fait la salle Switch: un
        # fichier creux de 32 Mio, que personne n'a lu.
        self.jeu = racine / "roms" / "Jeu.nsp"
        self.jeu.parent.mkdir(parents=True)
        with self.jeu.open("wb") as fichier:
            fichier.truncate(32 * 1024 * 1024)
        _ecrire(
            p / str(RYUJINX) / "cmdline",
            "/emulator/publish/Ryujinx\0--no-gui\0/game/input.nsp\0",
        )
        _ecrire(
            self.r.docker / DOCKER_ID / "config.v2.json",
            json.dumps(
                {
                    "Name": "/nel3ab-switch-room-switch-kjwatM",
                    "Config": {
                        "Labels": {"nel3ab.room-root": "/home/souhib/.local/state/nel3ab/salles/1"}
                    },
                    "MountPoints": {
                        "/game/input.nsp": {
                            "Source": str(self.jeu),
                            "Destination": "/game/input.nsp",
                        }
                    },
                }
            ),
        )
        _ecrire(self.r.docker / DOCKER_JELLYFIN / "config.v2.json", '{"Name": "/jellyfin"}')
        c = self.r.carte
        _ecrire(c / "gpu_busy_percent", "42\n")
        _ecrire(c / "pp_dpm_sclk", "0: 500Mhz \n1: 700Mhz *\n2: 2765Mhz \n")
        _ecrire(c / "pp_dpm_mclk", "0: 96Mhz \n3: 1094Mhz *\n")
        _ecrire(c / "pp_power_profile_mode", " 0 BOOTUP_DEFAULT :\n 3          VIDEO*:\n")
        _ecrire(c / "power_dpm_force_performance_level", "auto\n")
        _ecrire(c / "mem_info_vram_used", str(667 * 1_048_576) + "\n")
        _ecrire(c / "mem_info_gtt_used", str(116 * 1_048_576) + "\n")
        _ecrire(self.r.hwmon / "hwmon0" / "name", "k10temp\n")
        _ecrire(self.r.hwmon / "hwmon0" / "temp1_input", "81250\n")
        _ecrire(self.r.hwmon / "hwmon0" / "temp1_label", "Tctl\n")
        _ecrire(self.r.hwmon / "hwmon1" / "name", "amdgpu\n")
        _ecrire(self.r.hwmon / "hwmon1" / "power1_average", "23000000\n")
        _ecrire(self.r.hwmon / "hwmon1" / "freq1_input", "696000000\n")
        _ecrire(self.r.hwmon / "hwmon1" / "freq1_label", "sclk\n")
        _ecrire(
            self.r.dri / "amdgpu_vram_mm", (ECHANTILLONS / "amdgpu_vram_mm_7.0.txt").read_text()
        )
        _ecrire(
            self.r.dri / "amdgpu_gem_info",
            f"pid  {RYUJINX} command Ryujinx:\n\t\t0x1:  4096 byte VRAM VISIBLE\n"
            f"\t\t0x2:  4096 byte GTT\npid  {WORKER} command nel3ab-worker:\n"
            "\t\t0x1:  65536 byte VRAM\n",
        )
        self.avancer(0)

    def avancer(self, pas: int) -> None:
        """Fait avancer tous les compteurs: `pas` fois une quantité connue."""
        p = self.r.proc
        # Le cœur 0 passe 100 tics par pas dont 25 au repos: 75 % occupé.
        _ecrire(
            p / "stat",
            f"cpu  {100 * pas} 0 0 {1000 + 25 * pas} 0 0 0 0 0 0\n"
            f"cpu0 {75 * pas} 0 0 {25 * pas} 0 0 0 0 0 0\n",
        )
        _ecrire(p / str(RYUJINX) / "stat", _stat(RYUJINX, "Ryujinx", 180 * pas))
        _ecrire(p / "pressure" / "io", f"some avg10=0.00 total={1 + self.attente_io_us * pas}\n")
        # Le disque: par pas d'une seconde, 100 lectures de 0,5 ms pour 1 Mio,
        # 10 écritures de 3 ms pour 100 Kio, occupé 400 ms, file moyenne 0,8.
        disque = (
            f"{100 * pas} 0 {2048 * pas} {50 * pas} {10 * pas} 0 {200 * pas} {30 * pas} "
            f"2 {400 * pas} {800 * pas} 0 0 0 0 0 0"
        )
        _ecrire(
            p / "diskstats",
            f" 259       0 nvme0n1 {disque}\n"
            f" 259       3 nvme0n1p3 {disque}\n"
            f" 252       0 dm-0 {disque}\n"
            f"   7       0 loop0 {5 * pas} 0 {10 * pas} 0 0 0 0 0 0 0 0 0 0 0 0 0 0\n",
        )
        # Le NAS: 20 opérations par pas, une retransmise, 30 Kio lus.
        _ecrire(
            p / "self" / "mountstats",
            "device /dev/mapper/ubuntu--vg-ubuntu--lv mounted on / with fstype ext4\n"
            "device nas.home:/Public mounted on /mnt/nas with fstype nfs statvers=1.1\n"
            f"\tbytes:\t0 0 0 0 {1024 * 30 * pas} 0 0 0\n"
            "\tper-op statistics\n"
            f"\t        READ: {20 * pas} {21 * pas} 0 0 0 {4 * pas} {100 * pas} {120 * pas} 0\n",
        )
        _ecrire(
            p / "net" / "snmp",
            f"Tcp: RtoAlgorithm OutSegs RetransSegs\nTcp: 1 {1000 * pas} {5 * pas}\n",
        )
        conteneur = self.r.cgroup / f"system.slice/docker-{DOCKER_ID}.scope"
        io = f"rbytes={1024 * 40 * pas} wbytes=0 rios={8 * pas} wios=0 dbytes=0 dios=0"
        _ecrire(conteneur / "io.stat", f"259:0 {io}\n252:0 {io}\n")
        _ecrire(
            conteneur / "io.pressure",
            f"some avg10=0.00 total={30000 * pas}\nfull avg10=0.00 total={25000 * pas}\n",
        )
        _ecrire(conteneur / "memory.pressure", "some avg10=0.00 total=0\nfull avg10=0.00 total=0\n")
        _ecrire(
            conteneur / "memory.stat",
            f"anon {512 * 1_048_576}\nfile {256 * 1_048_576}\nfile_mapped {128 * 1_048_576}\n"
            f"workingset_refault_file {7 * pas}\npgmajfault {3 * pas}\n",
        )
        _ecrire(
            p / str(TIERS) / "task" / str(TIERS) / "stat",
            _stat(TIERS, "bash", 0, etat="D" if self.bash_bloque else "S"),
        )
        _ecrire(p / str(TIERS) / "cgroup", f"0::/system.slice/docker-{DOCKER_JELLYFIN}.scope\n")
        _ecrire(
            p / str(RYUJINX) / "task" / str(RENDU) / "stat",
            _stat(RENDU, "GUI.RenderLoop", 93 * pas, 5),
        )
        _ecrire(
            p / str(RYUJINX) / "task" / str(RENDU) / "status",
            f"voluntary_ctxt_switches:\t{293 * pas}\nnonvoluntary_ctxt_switches:\t{8 * pas}\n",
        )
        _ecrire(
            p / str(RYUJINX) / "task" / str(AUTRE_FIL) / "stat",
            _stat(AUTRE_FIL, "GPU.MainThread", 55 * pas, 2, etat=self.etat_autre_fil),
        )
        _ecrire(p / str(RYUJINX) / "task" / str(AUTRE_FIL) / "status", "")
        _ecrire(p / str(RYUJINX) / "io", f"read_bytes: {1024 * 10 * pas}\nwrite_bytes: 0\n")
        _ecrire(p / str(WORKER) / "stat", _stat(WORKER, "nel3ab-worker", 9 * pas))
        _ecrire(p / str(TIERS) / "stat", _stat(TIERS, "bash", 1000 * pas))
        _ecrire(p / str(SOI) / "stat", _stat(SOI, "python3", 1 * pas))
        # Le compacteur du noyau prend 80 % d'un cœur; le dormeur, rien, sauf
        # quand un autre processus a repris son pid avec 5 000 tics de vie.
        _ecrire(p / str(KCOMPACTD) / "stat", _stat(KCOMPACTD, "kcompactd0", 80 * pas))
        _ecrire(p / str(KCOMPACTD) / "cgroup", "0::/\n")
        _ecrire(
            p / str(DORMEUR) / "stat",
            _stat(
                DORMEUR,
                "sshd",
                5000 if self.naissance_dormeur != 1234 else 0,
                naissance=self.naissance_dormeur,
            ),
        )
        _ecrire(p / str(DORMEUR) / "cgroup", "0::/system.slice/ssh.service\n")
        # Un tic par pas: 1 % d'un cœur en une seconde, 0,5 % en deux.
        _ecrire(p / str(CRON) / "stat", _stat(CRON, "cron", pas))
        _ecrire(
            p / "net/dev",
            "Inter-|   Receive\n face |bytes\n"
            f"  enp6s0: {1024 * 50 * pas} 0 0 0 0 0 0 0 {1024 * 20 * pas} 0 0 0 0 0 0 0\n"
            f" veth1234: {999 * pas} 0 0 0 0 0 0 0 {999 * pas} 0 0 0 0 0 0 0\n",
        )
        _ecrire(
            self.r.cgroup / f"system.slice/docker-{DOCKER_ID}.scope" / "cpu.stat",
            f"usage_usec {1_800_000 * pas}\nnr_throttled {2 * pas}\nthrottled_usec {5000 * pas}\n",
        )


class Horloge:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


def _deux_releves(tmp_path: Path) -> tuple[Machine, dict, dict]:
    machine = Machine(tmp_path)
    horloge = Horloge()
    releveur = Releveur(machine.r, horloge=horloge, soi=SOI, tics_par_seconde=100)
    premier = releveur.prendre()
    machine.avancer(1)
    horloge.t += 1.0
    return machine, premier, releveur.prendre()


def test_le_premier_releve_se_dit_premier_et_n_invente_pas_d_ecarts(tmp_path: Path) -> None:
    _, premier, _ = _deux_releves(tmp_path)

    assert premier["premier"] is True
    assert "occupation" not in premier["cpu"]
    assert "fils" not in premier["moteurs"][0]


def test_le_moteur_se_rattache_a_son_conteneur_et_a_sa_salle(tmp_path: Path) -> None:
    _, _, second = _deux_releves(tmp_path)

    (moteur,) = second["moteurs"]
    assert moteur["pid"] == RYUJINX
    assert moteur["moteur"] == "switch"
    assert moteur["conteneur"] == "nel3ab-switch-room-switch-kjwatM"
    assert moteur["salle"] == 1
    assert moteur["objets_gpu"] == {"objets": 2, "octets": 8192, "vram": 1, "gtt": 1}


def test_les_fils_du_moteur_se_rangent_du_plus_occupe_au_moins_occupe(tmp_path: Path) -> None:
    _, _, second = _deux_releves(tmp_path)

    rendu, gpu = second["moteurs"][0]["fils"]
    assert rendu == {
        "nom": "GUI.RenderLoop",
        "tid": RENDU,
        "cpu_pct": 93.0,
        "coeur": 5,
        "preemptions_s": 8.0,
        "attentes_s": 293.0,
    }
    assert gpu["nom"] == "GPU.MainThread"
    assert gpu["cpu_pct"] == 55.0


def test_les_ecarts_se_calculent_sur_l_intervalle_reel(tmp_path: Path) -> None:
    _, _, second = _deux_releves(tmp_path)
    (moteur,) = second["moteurs"]

    assert second["intervalle_s"] == 1.0
    assert second["cpu"]["occupation"]["cpu0"] == 75.0
    assert moteur["cpu_pct"] == 180.0
    assert moteur["cgroup"] == {"cpu_pct": 180.0, "brides": 2, "bride_ms": 5.0}
    assert moteur["disque_kio_s"] == [10.0, 0.0]
    assert second["reseau_kio_s"] == {"enp6s0": [50.0, 20.0]}
    assert second["entourage"]["nel3ab-worker"] == {
        "processus": 1,
        "objets_gpu": 1,
        "cpu_pct": 9.0,
    }


def test_un_processus_etranger_n_entre_pas_dans_le_releve(tmp_path: Path) -> None:
    """Le jumeau: `bash` brûle 1000 % dans la fausse machine et n'apparaît nulle part."""
    _, _, second = _deux_releves(tmp_path)

    assert [moteur["pid"] for moteur in second["moteurs"]] == [RYUJINX]
    assert set(second["entourage"]) == {"nel3ab-worker"}


@pytest.mark.parametrize(
    ("comm", "suivi"),
    [
        # Le serveur X que Sway démarre pour Xenia depuis le 21 novembre 2026
        # (`NEL3AB_SWAY_X11`): l'image de la salle Xbox 360 passe par lui.
        ("Xwayland", True),
        ("sway", True),
        # Les jumeaux: un autre serveur X, et un nom voisin, ne sont pas suivis.
        ("Xorg", False),
        ("Xwayland-test", False),
    ],
)
def test_l_entourage_suit_le_serveur_x_de_la_salle_xbox_360(
    tmp_path: Path, comm: str, suivi: bool
) -> None:
    machine = Machine(tmp_path)
    proche = 800
    _ecrire(machine.r.proc / str(proche) / "comm", f"{comm}\n")
    _ecrire(machine.r.proc / str(proche) / "stat", _stat(proche, comm, 0))
    horloge = Horloge()
    releveur = Releveur(machine.r, horloge=horloge, soi=SOI, tics_par_seconde=100)
    releveur.prendre()
    _ecrire(machine.r.proc / str(proche) / "stat", _stat(proche, comm, 12))
    machine.avancer(1)
    horloge.t += 1.0

    entourage = releveur.prendre()["entourage"]

    assert (comm in entourage) is suivi, entourage
    assert entourage.get(comm, {}).get("cpu_pct") == (12.0 if suivi else None)
    assert "nel3ab-worker" in entourage, "le reste de l'entourage est toujours là"


@pytest.mark.parametrize(
    ("comm", "role"),
    [
        ("eden-cli", "switch2"),
        # Xenia Edge, registered on 2026-11-21 when the Xbox 360 became playable.
        ("xenia_edge", "x360"),
        # The PlayStation engines, registered on 2026-12-02: shadPS4 renames its
        # main thread during the game, so both names must protect it.
        ("pcsx2-qt", "ps2"),
        ("rpcs3", "ps3"),
        ("shadps4", "ps4"),
        ("shadPS4:Main", "ps4"),
    ],
)
def test_an_adapter_engine_is_an_active_game_and_never_reads_the_gpu_allocator(
    tmp_path: Path, comm: str, role: str
) -> None:
    """A real scanner must protect an Eden or Xenia game, not only a mocked engine list."""
    machine = Machine(tmp_path / "machine")
    _ecrire(machine.r.proc / str(RYUJINX) / "comm", f"{comm}\n")
    clock = Horloge()
    reader = Releveur(machine.r, horloge=clock, soi=SOI, tics_par_seconde=100)
    assert reader.moteur_en_cours()
    settings = Settings(
        worker_url="http://127.0.0.1:1",
        worker_control="127.0.0.1:1",
        journal_dir=tmp_path / "sessions",
        boite_noire_dir=tmp_path / "blackbox",
    )
    journal = Journal(settings.boite_noire_dir / "releves", 7, "UTC")
    blackbox = BoiteNoire(
        settings,
        reader,
        Mock(),
        journal,
        Suiveur(settings.journal_dir, UTC),
        Declencheur(),
        Mock(),
        horloge=clock,
    )
    assert blackbox.tour() == settings.boite_noire_pas_partie_s
    log = next((settings.boite_noire_dir / "releves").glob("*.jsonl"))
    line = json.loads(log.read_text().splitlines()[0])
    assert "allocateur_vram" not in line
    assert line["moteurs"][0]["moteur"] == role
    assert line["moteurs"][0]["salle"] == 1
    # The negative twin: a shell left in the same container is not a game.
    _ecrire(machine.r.proc / str(RYUJINX) / "comm", "bash\n")
    clock.t += 61
    assert not reader.moteur_en_cours()
    assert blackbox.tour() == settings.boite_noire_pas_repos_s
    assert "allocateur_vram" in json.loads(log.read_text().splitlines()[-1])


def test_le_gpu_et_les_capteurs_se_lisent(tmp_path: Path) -> None:
    _, _, second = _deux_releves(tmp_path)

    assert second["gpu"] == {
        "occupe_pct": 42,
        "horloge": "700Mhz",
        "horloge_memoire": "1094Mhz",
        "profil": "VIDEO",
        "niveau": "auto",
        "vram_mio": 667,
        "gtt_mio": 116,
    }
    assert second["capteurs"] == {
        "k10temp/Tctl": 81.2,
        "amdgpu/power1_w": 23.0,
        "amdgpu/sclk_mhz": 696.0,
    }
    assert second["allocateur_vram"]["libre_efface_mio"] == 895


def test_la_boite_noire_dit_ce_qu_elle_a_coute(tmp_path: Path) -> None:
    _, _, second = _deux_releves(tmp_path)

    assert second["boite_noire"]["cpu_pct"] == 1.0
    assert second["boite_noire"]["duree_ms"] == 0.0


def test_un_debugfs_illisible_retire_l_allocateur_sans_casser_le_releve(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    (machine.r.dri / "amdgpu_vram_mm").unlink()
    (machine.r.dri / "amdgpu_gem_info").unlink()

    ligne = Releveur(machine.r, horloge=Horloge(), soi=SOI, tics_par_seconde=100).prendre()

    assert "allocateur_vram" not in ligne
    assert "objets_gpu" not in ligne["moteurs"][0]
    assert ligne["gpu"]["horloge"] == "700Mhz"


def test_un_moteur_qui_disparait_entre_deux_releves_ne_casse_rien(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    horloge = Horloge()
    releveur = Releveur(machine.r, horloge=horloge, soi=SOI, tics_par_seconde=100)
    releveur.prendre()

    (machine.r.proc / str(RYUJINX) / "stat").unlink()
    horloge.t += 1.0
    second = releveur.prendre()

    assert second["moteurs"] == []
    assert releveur.moteur_en_cours() is True  # le `comm` reste: le processus finit de mourir


def test_sans_emulateur_il_n_y_a_pas_de_moteur_en_cours(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    (machine.r.proc / str(RYUJINX) / "comm").write_text("bash\n")

    assert Releveur(machine.r, horloge=Horloge(), soi=SOI).moteur_en_cours() is False


def test_sans_allocateur_le_releve_ne_lit_pas_le_debugfs(tmp_path: Path) -> None:
    """La lecture coûteuse est à la demande; le reste du relevé ne change pas."""
    machine = Machine(tmp_path)
    releveur = Releveur(machine.r, horloge=Horloge(), soi=SOI, tics_par_seconde=100)

    ligne = releveur.prendre(avec_allocateur=False)

    assert "allocateur_vram" not in ligne
    assert "objets_gpu" not in ligne["moteurs"][0]
    assert ligne["gpu"]["horloge"] == "700Mhz"
    assert "allocateur_vram" in releveur.prendre(avec_allocateur=True)


def test_un_moteur_lance_entre_deux_releves_est_vu_au_suivant(tmp_path: Path) -> None:
    """Le cache des noms ne doit pas rendre aveugle à une partie qui commence."""
    machine = Machine(tmp_path)
    (machine.r.proc / str(RYUJINX) / "comm").write_text("bash\n")
    horloge = Horloge()
    releveur = Releveur(machine.r, horloge=horloge, soi=SOI, tics_par_seconde=100)
    assert releveur.prendre()["moteurs"] == []

    nouveau = machine.r.proc / "5555"
    (nouveau / "task").mkdir(parents=True)
    (nouveau / "comm").write_text("dolphin-emu-nog\n")
    (nouveau / "stat").write_text(_stat(5555, "dolphin-emu-nog", 10))
    horloge.t += 2.0

    assert [moteur["moteur"] for moteur in releveur.prendre()["moteurs"]] == ["dolphin"]


def test_un_processus_qui_change_de_nom_sans_changer_de_pid_est_vu_sous_trente_secondes(
    tmp_path: Path,
) -> None:
    """Le jumeau du cache: un `exec` garde le pid, et le nom finit par être relu."""
    machine = Machine(tmp_path)
    (machine.r.proc / str(RYUJINX) / "comm").write_text("bash\n")
    horloge = Horloge()
    releveur = Releveur(machine.r, horloge=horloge, soi=SOI, tics_par_seconde=100)
    releveur.prendre()

    (machine.r.proc / str(RYUJINX) / "comm").write_text("Ryujinx\n")
    horloge.t += 2.0
    assert releveur.prendre()["moteurs"] == []
    horloge.t += 30.0
    assert [moteur["pid"] for moteur in releveur.prendre()["moteurs"]] == [RYUJINX]


# --- Le temps volé -------------------------------------------------------------
#
# Le 26 novembre 2026, rien dans un relevé ne disait si un fil de Ryujinx avait
# attendu un cœur, ni si la machine avait compacté sa mémoire pendant un trou: un
# gel causé par la machine ressemblait à un gel du jeu.


def _voler(machine: Machine, file_ns: int, compact: int, pression_us: int) -> None:
    """Les compteurs du temps volé, à une valeur connue."""
    p = machine.r.proc
    _ecrire(
        p / str(RYUJINX) / "task" / str(RENDU) / "schedstat",
        f"{93 * 10_000_000} {file_ns} 4242\n",
    )
    _ecrire(
        p / "vmstat",
        f"nr_free_pages 1423206\npswpin 488907\nallocstall_normal 300\n"
        f"allocstall_movable 15653\npgmajfault 19387135\ncompact_stall {compact}\n"
        "thp_fault_fallback 3966\n"
        f"pgmigrate_success {1000 * compact}\ncompact_daemon_wake {2 * compact}\n"
        f"compact_migrate_scanned {5000 * compact}\npgscan_kswapd {100 * compact}\n"
        f"pgsteal_kswapd {90 * compact}\nnr_dirty 12\n",
    )
    for genre in ("cpu", "memory", "io"):
        _ecrire(
            p / "pressure" / genre,
            f"some avg10=1.95 avg60=1.40 avg300=1.25 total={pression_us}\n"
            f"full avg10=0.00 avg60=0.00 avg300=0.00 total={pression_us // 2}\n",
        )
    _ecrire(
        machine.r.cgroup / f"system.slice/docker-{DOCKER_ID}.scope" / "cpu.pressure",
        f"some avg10=0.01 avg60=0.35 avg300=0.47 total={2 * pression_us}\n"
        f"full avg10=0.01 avg60=0.33 avg300=0.42 total={pression_us}\n",
    )


def _deux_releves_voles(tmp_path: Path) -> tuple[Machine, dict, dict]:
    """Deux relevés à deux secondes d'écart, avec le temps volé qui avance."""
    machine = Machine(tmp_path)
    _voler(machine, file_ns=1_000_000_000, compact=10, pression_us=4_000_000)
    horloge = Horloge()
    releveur = Releveur(machine.r, horloge=horloge, soi=SOI, tics_par_seconde=100)
    premier = releveur.prendre()
    machine.avancer(1)
    _voler(machine, file_ns=1_050_000_000, compact=13, pression_us=4_250_000)
    horloge.t += 2.0
    return machine, premier, releveur.prendre()


def test_l_attente_en_file_d_un_fil_se_dit_en_ms_par_seconde(tmp_path: Path) -> None:
    """50 ms d'attente en deux secondes: 25 ms par seconde."""
    _, _, second = _deux_releves_voles(tmp_path)

    rendu = next(fil for fil in second["moteurs"][0]["fils"] if fil["tid"] == RENDU)
    assert rendu["file_ms_s"] == 25.0


def test_un_fil_sans_schedstat_lisible_n_a_pas_d_attente_en_file(tmp_path: Path) -> None:
    """Le jumeau: le second fil n'a pas de `schedstat`, et un champ absent n'est pas 0."""
    machine, _, second = _deux_releves_voles(tmp_path)
    gpu = next(fil for fil in second["moteurs"][0]["fils"] if fil["tid"] == AUTRE_FIL)
    assert "file_ms_s" not in gpu

    # Et un `schedstat` qui devient illisible ne rend pas zéro non plus.
    _ecrire(machine.r.proc / str(RYUJINX) / "task" / str(RENDU) / "schedstat", "illisible\n")
    horloge = Horloge()
    releveur = Releveur(machine.r, horloge=horloge, soi=SOI, tics_par_seconde=100)
    releveur.prendre()
    horloge.t += 2.0
    rendu = next(f for f in releveur.prendre()["moteurs"][0]["fils"] if f["tid"] == RENDU)
    assert "file_ms_s" not in rendu


def test_les_compactions_de_la_memoire_se_comptent_par_releve(tmp_path: Path) -> None:
    _, premier, second = _deux_releves_voles(tmp_path)

    assert "vmstat" not in premier
    assert second["vmstat"] == {
        "compact_stall": 3,
        "allocstall_normal": 0,
        "allocstall_movable": 0,
        "pgmajfault": 0,
        "pswpin": 0,
        "thp_fault_fallback": 0,
        # Ce que le noyau fait en arrière-plan (2 décembre 2026): les pages qu'il
        # déplace, ses réveils pour compacter, et ce que kswapd examine et libère.
        "pgmigrate_success": 3000,
        "compact_daemon_wake": 6,
        "compact_migrate_scanned": 15000,
        "pgscan_kswapd": 300,
        "pgsteal_kswapd": 270,
    }


def test_la_pression_se_dit_en_ms_attendues_pendant_le_releve(tmp_path: Path) -> None:
    """`total=` compte des microsecondes depuis le démarrage: 250 000 µs de plus
    font 250 ms d'attente pendant le relevé, pour la machine comme pour le
    conteneur du moteur."""
    _, _, second = _deux_releves_voles(tmp_path)

    assert second["pression_ms"] == {
        "cpu": {"some": 250.0, "full": 125.0},
        "memory": {"some": 250.0, "full": 125.0},
        "io": {"some": 250.0, "full": 125.0},
    }
    assert second["moteurs"][0]["cgroup_pression_ms"] == {"some": 500.0, "full": 250.0}


def test_sans_ces_fichiers_le_releve_ne_dit_rien_du_temps_vole(tmp_path: Path) -> None:
    """Le jumeau des trois précédents: la machine des autres essais n'a ni vmstat ni
    schedstat ni `cpu.pressure` de conteneur, et sa pression n'a qu'une ligne
    `some`, dont le total ne bouge pas. Le zéro de `some` est mesuré; `full`, qui
    n'est pas écrit, reste absent."""
    _, _, second = _deux_releves(tmp_path)

    assert "vmstat" not in second
    assert second["pression_ms"] == {genre: {"some": 0.0} for genre in ("cpu", "memory", "io")}
    assert "cgroup_pression_ms" not in second["moteurs"][0]
    assert all("file_ms_s" not in fil for fil in second["moteurs"][0]["fils"])


def test_un_compteur_lu_seulement_au_second_releve_n_a_pas_d_ecart(tmp_path: Path) -> None:
    """Le jumeau des écarts: un compteur que la première lecture n'a pas vu n'a pas
    d'écart. Compter depuis zéro rendrait ici 56 369 compactions et une pression
    de toute la vie de la machine en deux secondes."""
    machine = Machine(tmp_path)
    horloge = Horloge()
    releveur = Releveur(machine.r, horloge=horloge, soi=SOI, tics_par_seconde=100)
    _ecrire(machine.r.proc / "vmstat", "pswpin 488907\n")
    releveur.prendre()
    machine.avancer(1)
    _voler(machine, file_ns=1_050_000_000, compact=56369, pression_us=4_250_000)
    horloge.t += 2.0

    second = releveur.prendre()

    assert second["vmstat"] == {"pswpin": 0}
    # La ligne `full` n'existait pas à la première lecture: seul `some` a un écart.
    assert second["pression_ms"] == {genre: {"some": 4250.0} for genre in ("cpu", "memory", "io")}
    assert "cgroup_pression_ms" not in second["moteurs"][0]
    rendu = next(fil for fil in second["moteurs"][0]["fils"] if fil["tid"] == RENDU)
    assert "file_ms_s" not in rendu


# --- Qui d'autre prend le processeur -------------------------------------------
#
# Le 1er décembre 2026, pendant le second gel de Smash, un cœur est monté à 80 %
# pendant dix secondes alors que le moteur calculait moins, et aucun relevé ne
# disait qui le prenait.


def test_les_autres_processus_se_disent_par_nom_avec_leur_conteneur(tmp_path: Path) -> None:
    """Le compacteur du noyau à 80 %, le `bash` du conteneur Jellyfin; ni le moteur,
    ni le worker, ni la boîte noire, que le relevé suit ailleurs, ni le service
    qui dort."""
    _, premier, second = _deux_releves(tmp_path)

    assert "autres" not in premier
    assert second["autres"] == [
        {"nom": "bash", "cpu_pct": 1000.0, "processus": 1, "conteneur": "jellyfin"},
        {"nom": "kcompactd0", "cpu_pct": 80.0, "processus": 1},
        {"nom": "cron", "cpu_pct": 1.0, "processus": 1},
    ]


def test_un_processus_sous_un_pour_cent_d_un_coeur_n_y_est_pas(tmp_path: Path) -> None:
    """En deux secondes, `cron` prend un tic: 0,5 % d'un cœur, sous le seuil; le
    compacteur, 40 %, y reste."""
    _, _, second = _deux_releves_voles(tmp_path)

    noms = [autre["nom"] for autre in second["autres"]]
    assert "cron" not in noms
    assert "kcompactd0" in noms


def test_un_pid_repris_par_un_autre_processus_n_a_pas_d_ecart(tmp_path: Path) -> None:
    """Le jumeau: `sshd` meurt et un autre processus du même nom reprend son pid
    avec 5 000 tics de vie. Compter l'écart lui donnerait 5 000 % d'un cœur."""
    machine = Machine(tmp_path)
    horloge = Horloge()
    releveur = Releveur(machine.r, horloge=horloge, soi=SOI, tics_par_seconde=100)
    releveur.prendre()
    machine.naissance_dormeur = 99999
    machine.avancer(1)
    horloge.t += 1.0

    second = releveur.prendre()

    assert "sshd" not in [autre["nom"] for autre in second["autres"]]
    assert "kcompactd0" in [autre["nom"] for autre in second["autres"]]


def test_un_processus_ne_pendant_le_releve_n_a_pas_d_ecart(tmp_path: Path) -> None:
    """Le second jumeau: un processus absent de la première lecture n'y est pas,
    quel que soit le temps qu'il a déjà pris."""
    machine = Machine(tmp_path)
    horloge = Horloge()
    releveur = Releveur(machine.r, horloge=horloge, soi=SOI, tics_par_seconde=100)
    releveur.prendre()
    _ecrire(machine.r.proc / str(NOUVEAU) / "stat", _stat(NOUVEAU, "qbittorrent", 900))
    machine.avancer(1)
    horloge.t += 1.0

    second = releveur.prendre()

    assert "qbittorrent" not in [autre["nom"] for autre in second["autres"]]


def test_les_pages_sales_se_relevent_a_chaque_releve(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    _ecrire(machine.r.proc / "meminfo", (ECHANTILLONS / "meminfo_sale.txt").read_text())

    ligne = Releveur(machine.r, horloge=Horloge(), soi=SOI, tics_par_seconde=100).prendre()

    assert ligne["pages_sales_mio"] == {"sales": 114, "ecriture": 0}


# --- Le noyau -------------------------------------------------------------------
#
# Le noyau 7.0.0-44 a été installé le 26 novembre 2026 et attend un redémarrage.
# Deux phases de part et d'autre de ce redémarrage ne se distingueraient pas: un
# autre amdgpu et un autre ordonnanceur, et rien dans le relevé ne le disait.


def test_chaque_releve_note_son_noyau(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    _ecrire(machine.r.proc / "sys/kernel/osrelease", "7.0.0-43-generic\n")
    horloge = Horloge()
    releveur = Releveur(machine.r, horloge=horloge, soi=SOI, tics_par_seconde=100)

    premier = releveur.prendre()
    machine.avancer(1)
    horloge.t += 2.0
    second = releveur.prendre()

    assert (premier["noyau"], second["noyau"]) == ("7.0.0-43-generic", "7.0.0-43-generic")


def test_un_noyau_illisible_reste_absent(tmp_path: Path) -> None:
    """Le jumeau: sans `osrelease`, pas de champ, et pas un noyau inventé."""
    _, premier, second = _deux_releves(tmp_path)

    assert "noyau" not in premier
    assert "noyau" not in second


# --- Les voisins de la carte ---------------------------------------------------
#
# ollama (ROCm, /dev/kfd) et Jellyfin (VAAPI sur renderD128) peuvent prendre la
# carte d'une partie. Le 22 novembre 2026, de 15:25 à 15:27 UTC, elle était
# occupée à 93-98 % sans aucun moteur nel3ab, et rien ne disait par qui.

JELLYFIN, FFMPEG, FFMPEG_ORPHELIN, OLLAMA = 5000, 5001, 5002, 1234


def _stat_de(pid: int, nom: str, parent: int, tics: int = 0) -> str:
    """Une ligne `stat` dont le parent (rang 4) est connu."""
    champs = ["S", str(parent)] + ["0"] * 9 + [str(tics), "0"] + ["0"] * 23 + ["0"]
    return f"{pid} ({nom}) " + " ".join(champs) + "\n"


def _voisins(machine: Machine, avec_kfd: bool = True, tics: int = 0) -> None:
    p = machine.r.proc
    _ecrire(p / str(JELLYFIN) / "comm", "jellyfin\n")
    _ecrire(p / str(JELLYFIN) / "stat", _stat_de(JELLYFIN, "jellyfin", 1))
    _ecrire(p / str(FFMPEG) / "comm", "ffmpeg\n")
    _ecrire(p / str(FFMPEG) / "stat", _stat_de(FFMPEG, "ffmpeg", JELLYFIN, tics))
    # Le jumeau: un ffmpeg lancé à la main, enfant d'un shell, n'est pas Jellyfin.
    _ecrire(p / str(FFMPEG_ORPHELIN) / "comm", "ffmpeg\n")
    _ecrire(p / str(FFMPEG_ORPHELIN) / "stat", _stat_de(FFMPEG_ORPHELIN, "ffmpeg", TIERS, tics))
    _ecrire(p / str(OLLAMA) / "comm", "ollama\n")
    if avec_kfd:
        (machine.kfd / str(OLLAMA)).mkdir(parents=True)


def test_ollama_par_rocm_et_le_ffmpeg_de_jellyfin_apparaissent(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    _voisins(machine)
    horloge = Horloge()
    releveur = Releveur(machine.r, horloge=horloge, soi=SOI, tics_par_seconde=100)
    releveur.prendre()
    _ecrire(machine.r.proc / str(FFMPEG) / "stat", _stat_de(FFMPEG, "ffmpeg", JELLYFIN, 150))
    machine.avancer(1)
    horloge.t += 2.0

    second = releveur.prendre()

    assert second["voisins_gpu"] == {
        "kfd": [{"pid": OLLAMA, "nom": "ollama"}],
        "jellyfin_ffmpeg": [{"pid": FFMPEG, "cpu_pct": 75.0}],
    }
    # Un voisin n'est pas de l'entourage d'une salle.
    assert "jellyfin/ffmpeg" not in second["entourage"]
    assert "ffmpeg" not in second["entourage"]


def test_sans_voisin_les_listes_sont_vides_et_presentes(tmp_path: Path) -> None:
    """Le jumeau: dossier KFD vide, pas de transcodage. Vide se dit `[]`."""
    machine = Machine(tmp_path)
    machine.kfd.mkdir()

    ligne = Releveur(machine.r, horloge=Horloge(), soi=SOI, tics_par_seconde=100).prendre()

    assert ligne["voisins_gpu"] == {"kfd": [], "jellyfin_ffmpeg": []}


def test_sans_pilote_kfd_la_liste_kfd_est_absente(tmp_path: Path) -> None:
    """Le second jumeau: un dossier illisible ne se dit pas vide."""
    machine = Machine(tmp_path)

    ligne = Releveur(machine.r, horloge=Horloge(), soi=SOI, tics_par_seconde=100).prendre()

    assert ligne["voisins_gpu"] == {"jellyfin_ffmpeg": []}


def test_les_voisins_ne_se_lisent_jamais_dans_fdinfo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Les statistiques du pilote par descripteur (`fdinfo`) n'ont pas de coût mesuré:
    le relevé ne les ouvre pas, ni les descripteurs eux-mêmes, toutes les deux
    secondes. Les détenteurs de la carte se lisent à la capture seulement."""
    machine = Machine(tmp_path)
    _voisins(machine)
    lus: list[str] = []
    vrai = releve._lire

    def espion(chemin: Path) -> str | None:
        lus.append(str(chemin))
        return vrai(chemin)

    monkeypatch.setattr(releve, "_lire", espion)
    releveur = Releveur(machine.r, horloge=Horloge(), soi=SOI, tics_par_seconde=100)
    ligne = releveur.prendre()

    assert ligne["voisins_gpu"]["jellyfin_ffmpeg"] == [{"pid": FFMPEG}]
    assert lus, "l'espion voit les lectures"
    assert not [c for c in lus if {"fd", "fdinfo"} & set(Path(c).parts)], lus


def test_un_pid_disparu_est_oublie(tmp_path: Path) -> None:
    import shutil

    machine = Machine(tmp_path)
    horloge = Horloge()
    releveur = Releveur(machine.r, horloge=horloge, soi=SOI, tics_par_seconde=100)
    assert releveur.moteur_en_cours() is True

    shutil.rmtree(machine.r.proc / str(RYUJINX))
    horloge.t += 2.0
    assert releveur.moteur_en_cours() is False


# -- 30 novembre 2026 : le disque, le NAS, le conteneur, qui attend, le jeu ------


def test_le_disque_entier_se_releve_et_pas_ses_partitions_ni_ses_boucles(tmp_path: Path) -> None:
    _, _, second = _deux_releves(tmp_path)

    assert set(second["disques"]) == {"nvme0n1", "dm-0"}
    assert second["disques"]["nvme0n1"] == {
        "en_cours": 2,
        "lectures_s": 100.0,
        "ecritures_s": 10.0,
        "lu_kio_s": 1024.0,
        "ecrit_kio_s": 100.0,
        "occupe_pct": 40.0,
        "file": 0.8,
        "lecture_ms": 0.5,
        "ecriture_ms": 3.0,
    }
    assert second["disques"]["dm-0"]["lvm"] == "ubuntu--vg-ubuntu--lv"


def test_un_disque_sans_lecture_n_a_pas_de_latence_de_lecture(tmp_path: Path) -> None:
    """Le jumeau: zéro voudrait dire « lu en zéro milliseconde », pas « rien lu »."""
    machine = Machine(tmp_path)
    horloge = Horloge()
    releveur = Releveur(machine.r, horloge=horloge, soi=SOI, tics_par_seconde=100)
    releveur.prendre()
    horloge.t += 1.0
    second = releveur.prendre()

    assert second["disques"]["nvme0n1"]["lectures_s"] == 0.0
    assert "lecture_ms" not in second["disques"]["nvme0n1"]
    assert "ecriture_ms" not in second["disques"]["nvme0n1"]


def test_le_nas_et_tcp_se_relevent(tmp_path: Path) -> None:
    _, _, second = _deux_releves(tmp_path)

    assert second["nfs"] == {
        "/mnt/nas": {
            "ops_s": 20.0,
            "lu_kio_s": 30.0,
            "ecrit_kio_s": 0.0,
            "file_ms": 0.2,
            "aller_retour_ms": 5.0,
            "execution_ms": 6.0,
            "delais": 0,
            "retransmissions": 1,
        }
    }
    assert second["tcp"] == {"segments_s": 1000.0, "retransmis_s": 5.0}


def test_le_conteneur_du_moteur_dit_son_disque_son_attente_et_sa_memoire(tmp_path: Path) -> None:
    _, _, second = _deux_releves(tmp_path)
    (moteur,) = second["moteurs"]

    # Nommés par `/proc/diskstats`: le volume et le disque comptent chacun.
    assert moteur["disque"]["nvme0n1"] == {
        "lu_kio_s": 40.0,
        "ecrit_kio_s": 0.0,
        "lectures_s": 8.0,
        "ecritures_s": 0.0,
    }
    assert set(moteur["disque"]) == {"nvme0n1", "dm-0"}
    assert moteur["disque_attente_ms"] == {"some": 30.0, "full": 25.0}
    assert moteur["memoire_attente_ms"] == {"some": 0.0, "full": 0.0}
    assert moteur["memoire"] == {
        "propre_mio": 512,
        "cache_mio": 256,
        "projete_mio": 128,
        "relues": 7,
        "defauts_majeurs": 3,
    }


def test_un_fil_du_moteur_qui_dort_sur_le_disque_se_nomme(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    horloge = Horloge()
    releveur = Releveur(machine.r, horloge=horloge, soi=SOI, tics_par_seconde=100)
    premier = releveur.prendre()
    machine.etat_autre_fil = "D"
    machine.avancer(1)
    horloge.t += 1.0
    second = releveur.prendre()

    assert second["moteurs"][0]["fils_bloques"] == ["GPU.MainThread"]
    # Le jumeau: endormi autrement (« S »), il ne s'y trouve pas.
    assert "fils_bloques" not in premier["moteurs"][0]


def _avec_attente(tmp_path: Path, attente_us: int, bash_bloque: bool = True) -> tuple:
    machine = Machine(tmp_path)
    machine.attente_io_us = attente_us
    machine.bash_bloque = bash_bloque
    machine.etat_autre_fil = "D"
    horloge = Horloge()
    releveur = Releveur(machine.r, horloge=horloge, soi=SOI, tics_par_seconde=100)
    releveur.prendre()
    return machine, horloge, releveur


def test_une_attente_du_disque_fait_chercher_qui_attend(tmp_path: Path) -> None:
    machine, horloge, releveur = _avec_attente(tmp_path, 50_000)
    machine.avancer(1)
    horloge.t += 2.0
    second = releveur.prendre()

    attente = second["en_attente_disque"]
    assert attente["fils"] == 2
    par_nom = {un["processus"]: un for un in attente["processus"]}
    assert par_nom["bash"] == {
        "processus": "bash",
        "fils": ["bash"],
        "nombre": 1,
        "conteneur": "jellyfin",
    }
    assert par_nom["Ryujinx"]["conteneur"] == "nel3ab-switch-room-switch-kjwatM"
    assert par_nom["Ryujinx"]["fils"] == ["GPU.MainThread"]
    assert attente["balayage_ms"] >= 0


def test_sous_le_seuil_personne_n_est_cherche(tmp_path: Path) -> None:
    """Le jumeau: 30 ms d'attente en 2 s, la machine au repos en fait 2 à 4."""
    machine, horloge, releveur = _avec_attente(tmp_path, 30_000)
    machine.avancer(1)
    horloge.t += 2.0

    assert "en_attente_disque" not in releveur.prendre()


def test_un_releve_de_repos_d_une_minute_ne_balaie_pas_pour_l_attente_ordinaire(
    tmp_path: Path,
) -> None:
    """70 ms en 60 s, l'attente ordinaire de la machine au repos: 1,2 ms par seconde.

    Le jumeau: les mêmes 70 ms en 2 s, en partie, font chercher qui attend.
    """
    machine, horloge, releveur = _avec_attente(tmp_path, 70_000)
    machine.avancer(1)
    horloge.t += 60.0
    assert "en_attente_disque" not in releveur.prendre()
    machine.avancer(2)
    horloge.t += 2.0
    assert "en_attente_disque" in releveur.prendre()


def test_un_balayage_au_plus_toutes_les_dix_secondes(tmp_path: Path) -> None:
    machine, horloge, releveur = _avec_attente(tmp_path, 50_000)
    vus = []
    for pas in range(1, 8):
        machine.avancer(pas)
        horloge.t += 2.0
        vus.append("en_attente_disque" in releveur.prendre())
    # À 102 s, puis à 112 s: les relevés de 104 à 110 s ne balaient pas.
    assert vus == [True, False, False, False, False, True, False]


def test_le_fichier_du_jeu_se_dit_en_memoire_sans_etre_lu(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    horloge = Horloge()
    releveur = Releveur(machine.r, horloge=horloge, soi=SOI, tics_par_seconde=100)
    premier = releveur.prendre()
    # Personne ne l'a lu: rien en mémoire, et le relevé ne l'a pas lu non plus.
    assert premier["moteurs"][0]["jeu"] == {"fichier": "Jeu.nsp", "en_memoire_pct": 0.0}
    with machine.jeu.open("rb") as fichier:
        os.posix_fadvise(fichier.fileno(), 0, 0, os.POSIX_FADV_RANDOM)
        fichier.read(8 * 1024 * 1024)
    machine.avancer(1)
    horloge.t += releve.JEU_EN_MEMOIRE_S - 1
    # Le jumeau de la cadence: juste avant l'échéance, pas de nouvelle lecture.
    assert "jeu" not in releveur.prendre()["moteurs"][0]
    machine.avancer(2)
    horloge.t += 1.0
    part = releveur.prendre()["moteurs"][0]["jeu"]["en_memoire_pct"]
    assert 25.0 <= part < 35.0


def test_un_fichier_hors_des_montages_ou_trop_petit_n_est_pas_le_jeu(tmp_path: Path) -> None:
    assert releve.vers_l_hote("/emulator/publish/Ryujinx", {"/game/input.nsp": "/r/j.nsp"}) is None
    assert releve.vers_l_hote("relatif", {"/": "/x"}) is None
    assert releve.vers_l_hote("/game/input.nsp", {"/game/input.nsp": "/r/j.nsp"}) == Path(
        "/r/j.nsp"
    )
    # Le montage le plus long l'emporte: un dossier monté dans un autre.
    assert releve.vers_l_hote("/data/jeux/a.iso", {"/data": "/srv", "/data/jeux": "/roms"}) == Path(
        "/roms/a.iso"
    )
    petit = tmp_path / "petit.sav"
    petit.write_bytes(b"x" * 1024)
    machine = Machine(tmp_path / "m")
    _ecrire(
        machine.r.proc / str(RYUJINX) / "cmdline",
        "/emulator/publish/Ryujinx\0/game/input.nsp\0",
    )
    _ecrire(
        machine.r.docker / DOCKER_ID / "config.v2.json",
        json.dumps(
            {
                "Name": "/nel3ab-switch-room-switch-kjwatM",
                "MountPoints": {
                    "/game/input.nsp": {"Source": str(petit), "Destination": "/game/input.nsp"}
                },
            }
        ),
    )
    releveur = Releveur(machine.r, horloge=Horloge(), soi=SOI, tics_par_seconde=100)
    assert "jeu" not in releveur.prendre()["moteurs"][0]


def test_la_part_en_memoire_d_un_fichier(tmp_path: Path) -> None:
    lu = tmp_path / "lu.bin"
    lu.write_bytes(os.urandom(64 * 1024))
    lu.read_bytes()
    assert releve.en_memoire_pct(lu) == 100.0
    vide = tmp_path / "vide.bin"
    vide.write_bytes(b"")
    assert releve.en_memoire_pct(vide) is None
    assert releve.en_memoire_pct(tmp_path / "absent.bin") is None
