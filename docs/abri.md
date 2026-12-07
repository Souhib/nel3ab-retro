# Copie chiffrée des sauvegardes

Depuis le 21 novembre 2026, les sauvegardes des joueurs ont une copie hors de la
machine, sur le NAS de la maison. Avant cette date, elles n'existaient qu'en un
seul exemplaire, sur le disque de lgf.

## Ce qui tourne

| | |
|---|---|
| Script | `tools/abri.sh` |
| Chaque heure | `nel3ab-abri.timer` lance une copie |
| Chaque nuit à 4 h 30 | `nel3ab-abri-entretien.timer` copie, applique la rétention et relit un seizième des données envoyées |
| Dépôt | `/mnt/nas/nel3ab-abri/restic`, chiffré par restic |
| Mot de passe | `~/.config/nel3ab-abri/mot-de-passe`, lisible du seul compte `souhib` |
| Dernière issue | `~/.local/state/nel3ab-abri/etat.json` : début, fin, code de sortie, et `base_lbp`, la copie de la base LittleBigPlanet (plus bas) |
| Test | `just abri-test`, contre un faux dossier personnel et un dépôt jetable |

**Le mot de passe doit exister ailleurs que sur lgf.** Sans lui, la copie du NAS
est illisible, y compris pour nous. Si le disque de lgf meurt, le fichier du mot
de passe meurt avec lui. Recopiez son contenu dans un gestionnaire de mots de
passe :

```sh
cat ~/.config/nel3ab-abri/mot-de-passe
```

## Ce qui est copié, et ce qui ne l'est pas

Copié :

- `~/.local/state/nel3ab` : sauvegardes personnelles Dolphin, dossiers des
  salles, emplacements Switch et Switch 2, pseudos et liaisons de manettes.
- `~/.config/nel3ab` : configuration des moteurs, et les comptes
  LittleBigPlanet de chaque personne (`lbp/comptes/`).
- `~/.local/share/nel3ab/switch/template` et `~/.local/share/nel3ab/switch2`.
- `~/.local/share/nel3ab/lbp` : les fichiers figés de l'atelier LittleBigPlanet,
  le binaire de RPCN, le correctif de production et les profils modèles. Les
  refaire demanderait les sources du labo.

Exclu :

- Les fichiers vivants de PostgreSQL, `~/.local/state/nel3ab/lbp/postgres` :
  une base copiée pendant qu'elle tourne peut ne pas repartir. La copie
  `pg_dump` de la base part à leur place (plus bas). Le reste de
  `~/.local/state/nel3ab/lbp` part : le magasin des niveaux (1,7 Go, qu'il
  faudrait sinon retélécharger), les copies de la base, les journaux.
- Tout fichier `rpcn.yml` : une salle LittleBigPlanet en ligne y écrit le mot
  de passe dérivé de la personne le temps d'une partie, et une salle tuée
  peut le laisser jusqu'au départ suivant de la même personne à ce jeu. Le
  compte lui-même est dans `~/.config/nel3ab/lbp/comptes`, copié.
- Les caches de shaders (`.cache`, `mesa_shader_cache`, `cache` et `mesa` des
  emplacements). Ils se reconstruisent en jouant.
- Les dossiers d'essai `test-switch2-*` et `nx2-lab`.
- Les binaires gardés dans `deployments`.
- Les enregistrements de profileur `perf.data`.
- Les ROM (76 Go dans `~/roms`) et les mises à jour Switch. Elles se récupèrent
  à leur source.

Les tubes nommés (`*.fifo`, `full.h264`) sont enregistrés comme des tubes, sans
être lus.

## La base LittleBigPlanet

Depuis l'atelier LittleBigPlanet (ADR D81, pas encore en service), la base de
Refresh vit dans PostgreSQL, sous `~/.local/state/nel3ab/lbp/postgres`, que la
copie laisse de côté. À sa place :

- l'unité `nel3ab-lbp` écrit une copie `pg_dump` dans
  `~/.local/state/nel3ab/lbp/sauvegarde/` à chaque arrêt ;
- tant que l'unité tourne, chaque passage demande d'abord une copie de plus,
  sans rien arrêter (`python3 -m moteurs.rpcs3.lbp.services sauvegarder`), qui
  part avec ce passage. Les services en gardent cinq ; la rétention du NAS
  garde les autres.

`etat.json` dit ce que la copie de la base a donné, dans `base_lbp` :

| `base_lbp` | Ce que ça veut dire |
|---|---|
| `non demandée` | le passage s'est arrêté avant d'y arriver (mot de passe, NAS, sources) |
| `unité arrêtée` | l'unité ne tourne pas : la copie du dernier arrêt suffit, rien n'est demandé |
| `copiée` | une copie neuve est partie avec ce passage |
| `ratée` | la copie de la base a échoué ; les sauvegardes des joueurs sont parties quand même, et le passage finit sur le code 23 |

Les codes propres au script ne recouvrent pas ceux de restic (1 erreur,
3 fichier illisible) : 20 mot de passe absent ou trop ouvert, 21 NAS absent,
22 sources toutes absentes, 23 copie faite alors que celle de la base
LittleBigPlanet a échoué. Sur 23, systemd marque le passage en échec alors que
la copie NAS a été faite : lire `base_lbp` et le journal du passage
(`journalctl -u nel3ab-abri`).

Restaurer la base depuis une copie `pg_dump` n'a jamais été essayé.

## Rétention

48 copies heure par heure, puis 31 jours, 13 semaines et 24 mois. Une partie
abîmée un samedi et remarquée le mardi garde sa version du vendredi.

## Restaurer

Toujours dans un dossier à part, jamais par-dessus les sauvegardes en place :

```sh
export RESTIC_REPOSITORY=/mnt/nas/nel3ab-abri/restic
export RESTIC_PASSWORD_FILE=~/.config/nel3ab-abri/mot-de-passe
restic snapshots                      # la liste des copies, avec leur heure
restic ls latest | grep personal-saves | head
restic restore <copie> --target /tmp/restauration \
    --include ~/.local/state/nel3ab/personal-saves/<jeu>
```

Comparer ensuite avec `diff -r`, arrêter la salle concernée, puis remettre le
dossier à sa place. Sur une autre machine, il suffit de restic, du NAS et du mot
de passe.

## Limites connues

- Le partage du NAS s'appelle « Public ». Personne ne peut lire la copie, mais
  n'importe quel appareil de la maison peut l'effacer.
- Une copie prise pendant qu'un jeu écrit sa sauvegarde peut contenir un fichier
  à moitié écrit. La copie de l'heure suivante en aura une version entière, et la
  rétention garde les deux.
- Le montage NFS est « hard » : si le NAS ne répond plus, la copie attend au lieu
  d'échouer. Elle est abandonnée au bout de deux heures (quatre pour
  l'entretien).
