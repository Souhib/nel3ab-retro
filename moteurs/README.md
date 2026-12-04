# Le gestionnaire de moteurs des salles externes

Les salles Switch, Switch 2, Xbox 360, PlayStation 2, 3 et 4 lancent un
émulateur dans Docker par un script Python, celui que nomme `form.script` dans
`consoles/consoles.json` (`docker/<console>-room.py`). Les trois premiers
scripts recopiaient le même cycle de vie. Ce dossier le rassemble, en deux
parties:

- `socle/` : ce que chaque moteur partage. Le nom et le verrou de
  l'emplacement de sauvegarde (`emplacement.py`), le plan d'un moteur et ses
  manettes (`lancement.py`), le cycle de la salle (`salle.py` : manettes,
  moteur, capture, arrêt), et la table des consoles externes (`consoles.py`).
- `<moteur>/` : ce qui est propre à un émulateur. Sa fiche `moteur.json`, puis,
  console par console, son module `adaptateur.py`.

Les trois PlayStation sont nées sur le socle le 2 décembre 2026, sans ancien
script ni phase de canari: `docker/ps2-room.py`, `ps3-room.py` et `ps4-room.py`
appellent seulement `principal`, et leurs moteurs sont `pcsx2/`, `rpcs3/` et
`shadps4/`. Ce que le socle leur ajoute: `socle/disque.py` lit le disque ou le
dossier du jeu avant tout conteneur (aucun des trois moteurs ne refuse
proprement un mauvais jeu dans une salle sans écran), et `lancement.py` donne
le chemin du jeu dans le conteneur, l'intervalle des captures et le drapeau de
MangoHud. Leurs lanceurs de conteneur sont dans `spikes/playstation/`.
`installer.py` copie la racine extraite d'un moteur après avoir vérifié les
empreintes que sa fiche épingle (`paquet`), pour le propriétaire seulement.
`rpcs3/contenus.py` installe la mise à jour et les contenus d'un titre PS3
dans son partage (ADR D76), pour le propriétaire seulement aussi; les
salles n'en lisent que le reçu.

La migration se fait une console à la fois, dans l'ordre Xbox 360, Switch 2,
puis Switch. Tant qu'une console n'a pas basculé, son script d'origine reste
celui que le worker lance, et le socle garde des copies de son code
(`serve`, `pad_command`...) que `socle/test_differentiel.py` tient égales de
deux façons: chaque scénario doré rejoué avec le `serve` du socle, et l'arbre
syntaxique de chaque fonction recopiée, `serve` compris, hors la seule ligne
qui calcule `launch` autrement.

## Les règles, et ce qui les vérifie

| Règle | Pourquoi | Vérifiée par |
|---|---|---|
| Une salle ne lit jamais `consoles/consoles.json` ni rien sous `control/` | Un manifeste faux arrêterait toutes les salles externes, alors que l'ADR D22 veut qu'il arrête la porte | `socle/test_regles.py`, et `socle/test_consoles.py` qui compare la table au manifeste dans les deux sens |
| La bibliothèque standard seulement | Le worker lance `python3` par le PATH de son unité, pas le venv du salon | `socle/test_regles.py` (import sous `/usr/bin/python3 -I -S`) |
| Aucun import dans le corps d'une fonction | Un import paresseux lirait, au moment de l'arrêt, une version plus récente de l'arbre principal | ruff PLC0415 dans `just moteurs-test`, et `socle/test_regles.py` |
| Une migration ne change aucune commande Docker | C'est ce qui permet de basculer sans reconstruire le worker | `just salles-dore` (`docker/test_salles_dore.py`), rejoué aussi sous un autre compte |
| L'hôte ne suit aucun lien dans un emplacement | Le conteneur le monte en écriture sous le compte de l'hôte: un lien qu'il y laisse ferait écrire ou copier un fichier de l'hôte à sa place (22 novembre 2026) | `socle/test_liens.py`, `docker/test_switch_liens.py`, et l'arbre des quatre fonctions de `socle/emplacement.py` comparé à `docker/switch-room.py` |
| Un refus arrive avant toute commande Docker | Un moteur qui découvre seul un mauvais jeu, un BIOS ou un firmware absent ouvre une boîte que personne ne ferme (PCSX2, RPCS3, labo du 2 décembre 2026) | `docker/test_salles_dore.py` (chaque scénario `-refus-` sans aucune commande), les `test_adaptateur.py` (C4) |
| Une variable d'un seul moteur reste dans son module | `engine_environment` sert toutes les salles du socle: une variable de shadPS4 y changerait la Xbox 360 | le mutant « socle: XDG_DATA_HOME de shadPS4 dans engine_environment » du banc doré |
| La forme d'un titre suit les vecteurs partagés | `TITRE` est la troisième copie de la forme, après le worker et le salon | `socle/test_titres.py`, qui lit `consoles/titres-vecteurs.json` |
| Une enveloppe se vérifie avec son moteur et sa fiche | Importer l'enveloppe seule ne charge ni l'un ni l'autre: un module cassé passerait | `charger(code)` dans `socle/salle.py`, appelé par `principal` et par `deploy/salles-adaptateurs.sh` |

## Les commandes

| | |
|---|---|
| `just moteurs-test` | les essais de ce dossier, ruff et le format, sans Docker ni carte |
| `just salles-dore` | les commandes Docker de chaque console comparées au doré |
| `just salles-dore-ecrire` | réécrit le doré, seulement quand rien d'autre n'est modifié |
| `just playstation-test` | les trois moteurs PlayStation, le lecteur de disque, l'installation et les lanceurs de conteneur, avec de faux moteurs |
