"""Les manettes d'un moteur dans sa commande Docker (`controller_devices`, ADR D85).

Ce que la commande entière devient pour chaque console est figé par les fichiers dorés
(`docker/dore/`, `just salles-dore`), et la copie de switch-room.py est comparée à
celle-ci par test_differentiel.py. Ici, la règle elle-même et ses jumeaux.
"""

import unittest

from moteurs.socle.lancement import EngineLaunch, controller_devices

NOEUDS = ["/dev/input/event12", "/dev/input/event13", "/dev/input/event9", "/dev/input/event10"]


class Manettes(unittest.TestCase):
    def test_par_defaut_chaque_noeud_garde_son_chemin(self):
        """La Switch, la PS2 et la PS3: rien ne change (RPCS3 se débranche par le mode de
        son nœud, Ryubing lit `seats` lui-même)."""
        plan = EngineLaunch([], [], ["moteur"], 4)
        self.assertEqual(
            controller_devices(NOEUDS, plan, "1000", "1000"),
            [argument for noeud in NOEUDS for argument in ("--device", noeud)],
        )
        une = EngineLaunch([], [], ["moteur"], 1)
        self.assertEqual(controller_devices(NOEUDS, une, "1000", "1000"), ["--device", NOEUDS[0]])

    def test_par_liens_chaque_noeud_entre_sous_dev_nel3ab_avec_un_dev_input_a_part(self):
        """Le même nœud, sous un autre chemin, dans l'ordre des places; un /dev/input vide au
        compte du moteur, où le suiveur pose ses liens; et la variable que lit le lanceur,
        posée par la même décision. Aucune capacité ni règle de périphérique en plus."""
        plan = EngineLaunch([], [], ["moteur"], 4, manettes_par_liens=True)
        args = controller_devices(NOEUDS, plan, "1001", "1002")
        self.assertEqual(
            args,
            [
                "--device",
                "/dev/input/event12:/dev/nel3ab/p1",
                "--device",
                "/dev/input/event13:/dev/nel3ab/p2",
                "--device",
                "/dev/input/event9:/dev/nel3ab/p3",
                "--device",
                "/dev/input/event10:/dev/nel3ab/p4",
                "--tmpfs",
                "/dev/input:uid=1001,gid=1002,mode=0755",
                "-e",
                "NEL3AB_MANETTES_PAR_LIENS=1",
            ],
        )
        for interdit in ("--privileged", "--cap-add", "--device-cgroup-rule", "-v"):
            self.assertNotIn(interdit, args)


if __name__ == "__main__":
    unittest.main()
