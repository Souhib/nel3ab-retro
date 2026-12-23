# Jouer à la Switch dans la salle

**Plusieurs sauvegardes par jeu, 8 décembre 2026.** Sur la branche
`integration/sauvegardes-multiples`, pas encore sur `main` ni installée :
jusqu'à cinq sauvegardes par personne et par titre, `joueur-<clé>-s<n>` à côté
de la n°1 (section « Plusieurs sauvegardes par jeu », ADR D86).

**Audit de la Switch 1, 27 novembre 2026.** Les sections datées de ce jour
(ce que le worker écrit, la lecture d'une soirée côté page, l'appui court, les
compilations d'une partie, les réglages du moteur, la capture et les manettes)
décrivent des corrections fusionnées sur la branche `integration/switch1`.
Elles ne sont pas encore sur `main` ni installées, et aucune n'a tourné avec
le vrai émulateur. Le récit est au carnet, « 27 novembre : l'audit de la
Switch 1, et ses quatre chantiers ».

**Noms et lancement changés le 22 novembre 2026.** Les trois sauvegardes
s'appellent maintenant « nouvelle partie », « tout débloqué » et « ma
sauvegarde » (avant: « partie neuve » et « reprendre »). Les autres joueurs
lisent « la sauvegarde de Bo ». Le lancement est décrit plus bas, au
paragraphe de la préparation.

**Complément installé le 10 novembre 2026.** Pour un compte connecté,
« nouvelle partie » crée sa partie personnelle et conserve la précédente dans
l'historique. « Ma sauvegarde » rouvre cette progression dans n'importe quelle salle.
L'identité du compte décide du dossier, jamais le pseudo.
« Tout débloqué » reste un emplacement partagé ; il n'apparaît que si un reçu
d'import et les fichiers qu'il nomme sont présents. La même règle couvre
GameCube, Wii, Switch et Switch 2. Un dossier `debloquee` rempli en jouant
ne devient pas automatiquement un import complet.

La progression Zelda de Souhib a été copiée dans son compte après fermeture,
avec ses fichiers vérifiés et l'original conservé. Pour la continuer, choisir
« ma sauvegarde ». Un clic sur « nouvelle partie » crée désormais un nouveau départ.
Neuf imports existants sont déclarés disponibles ; Zelda et les jeux dont
l'import complet n'est pas établi gardent seulement les choix ordinaires.
Pour Dolphin, les parties personnelles suivent le compte entre salles ;
l'import partagé reste celui qui est installé dans la salle choisie.

L'import Switch qualifié prend l'option `--unlocked` de
`docker/switch-saves.py … import`. L'import Wii qualifié prend le dernier
argument `true` de `just wii-save-import export dossier true`. L'import
GameCube vers `debloquee` écrit son reçu avec `just save-import`.
Un import manuel déjà vérifié peut être déclaré avec
`python3 tools/save-unlocked.py dossier/debloquee fichier-relatif --source provenance`.
Cette déclaration décrit un contenu vérifié ; elle ne déduit pas les objectifs
de chaque jeu à partir de ses octets. Les empreintes au moment de l'import
servent à sa provenance ; le jeu peut ensuite mettre ses records à jour.


Pour Zelda Switch 2, une copie préchauffée du cache est comparée au cache
actuel sur quatre passages alternés le 10 novembre. Aucun gain répété n'est
retenu ; elle n'est pas installée. Les 30 images/s régulières et les freezes
de nouveaux décors restent à résoudre. Le [plan courant](plan-60fps-switch2-2026-11-08.md)
précise les mesures et les prochaines vérifications.

État au **11 septembre 2026**. Les choix et leurs expériences restent dans
l'[étude Switch](etude-switch-2026-09-07.md) ; les travaux communs à la salle
sont indexés dans l'[état du projet](etat-du-projet.md).

La Switch apparaît dans le même catalogue que la GameCube et la Wii. Le chef
choisit un jeu et son emplacement de sauvegarde.

Depuis le 22 novembre 2026, le lancement tient en un geste par personne. Seul
à jouer, le chef lance le jeu en choisissant la sauvegarde: la Switch ne
propose qu'un appareil, la manette Pro, et il n'y a rien d'autre à choisir. À
plusieurs, chaque autre joueur assis reçoit l'écran de préparation : tester sa
manette, charger ou enregistrer son profil, puis choisir « Je suis prêt ». Le
chef n'a pas ce bouton : il lance avec son propre choix, « Lancer le jeu », dès
que les autres ont confirmé. Si un joueur ne répond pas, le chef peut « Lancer
sans attendre » vingt secondes après l'arrivée du dernier absent ; l'absent
garde sa place avec l'appareil choisi, ou le premier proposé. Une personne qui
regarde ne bloque pas le lancement. Avant cette date, le chef confirmait aussi
« Je suis prêt » et un absent bloquait tout le monde.

Les profils Switch sont personnels, synchronisés comme les touches clavier.
Une perte du salon conserve les modifications en attente dans le navigateur.
Le chargement d'un profil nommé reste manuel : la préférence par jeu du
configurateur Dolphin n'est pas encore proposée pour la Switch.
Le clavier, une manette physique et les commandes tactiles produisent une
manette Pro. Home, Capture, le mouvement et les Joy-Con séparés ne sont pas
raccordés. Mario Tennis dispose d'une fiche de commandes ; les options internes
au jeu peuvent modifier R et ZR.

« Fermer le jeu » dans le rayon salle laisse le catalogue ouvert. Le worker
attend la fermeture de l'émulateur et la copie des sauvegardes. La réattribution
des manettes suit sa reconnexion ; si un lancement arrive pendant cette courte
fenêtre, le salon demande explicitement de réessayer.

## Jeux et données privées

Le fichier privé `~/.config/nel3ab/switch.json` désigne les chemins et valeurs suivants :

| Champ | Contenu |
|---|---|
| `image` | Identifiant de l'image Docker validée |
| `engine` | Dossier contenant `publish/Ryujinx` |
| `template` | Configuration système privée de Ryubing |
| `state` | Racine des sauvegardes par jeu et emplacement |
| `updates` | Dossier privé des mises à jour et contenus additionnels, monté en lecture seule |

L'unité du worker fournit `NEL3AB_SWITCH_CONFIG`. Les fichiers du jeu restent
hors du dépôt. Le catalogue n'accepte un NSP ou XCI qu'avec un fichier voisin
`<nom-du-jeu>.xci.nel3ab.json`, ou son équivalent NSP :

```json
{"console":"switch","name":"Mario Tennis Aces","title":"0100BDE00862A000"}
```

Écrite à la main, cette inscription suit une vérification du jeu lancé. Le
dépôt de jeux du salon l'écrit aussi, depuis le 21 novembre 2026, après avoir
lu l'identifiant dans l'en-tête NCA déchiffré avec la clé de la console ; sa
fiche porte alors un champ `inscription` qui le dit, et ne suit aucun
lancement d'essai ([Déposer un jeu](importer.md#la-switch)). Une extension NSP seule
peut désigner une mise à jour. Les sauvegardes sont rangées par identifiant de
jeu, jamais par position dans le menu. Ajouter une inscription n'installe ni
firmware ni mise à jour. Les procédures et les versions modifiées de Ryubing et
du capturateur restent décrites dans
[l'étude](etude-switch-2026-09-07.md) et `spikes/switch-room/README.md`.

L'inscription accepte aussi `maker` (éditeur, 128 octets maximum) et `about`
(présentation courte, 1 024 octets maximum). Une image locale voisine,
`<nom-du-jeu>.xci.nel3ab.png`, alimente la même route de jaquette que les autres
consoles. Le PNG doit être complet, mesurer au plus 1 024 × 1 024 pixels et peser
au plus 1 Mio. Un fichier absent ou invalide laisse le jeu visible sans image.
La salle ne lance pas Dolphin et ne contacte pas un site externe pour cette lecture.

Pour Mario Tennis, l'image vient de la
[fiche Nintendo](https://www.nintendo.com/us/store/products/mario-tennis-aces-switch/),
récupérée le 9 septembre 2026 en 640 × 360 pixels, soit 497 170 octets.
L'adresse d'origine est conservée dans l'inscription privée du jeu. Elle est
servie par nel3ab avec l'éditeur et une courte description ; les trois menus
gardent l'image entière dans leur cadre.

## Copies et restauration

Chaque jeu possède deux dossiers indépendants : `neuve` pour la progression,
`debloquee` pour une partie importée. La progression continue d'une visite à
l'autre. Une copie locale de son système de fichiers utilisateur est faite avant
le lancement et après l'arrêt. Ces copies protègent d'une mauvaise importation,
pas de la perte du disque de la machine.

Fermer le jeu avant toute modification. Le verrou de l'emplacement refuse les
imports et restaurations tant que l'émulateur l'utilise.

```sh
python3 docker/switch-saves.py ~/.config/nel3ab/switch.json 0100bde00862a000 neuve list
python3 docker/switch-saves.py ~/.config/nel3ab/switch.json 0100bde00862a000 neuve backup
python3 docker/switch-saves.py ~/.config/nel3ab/switch.json 0100bde00862a000 neuve restore NOM_DE_LA_COPIE
```

Une sauvegarde complète s'importe dans `debloquee`, pour un jeu dont une
sauvegarde a déjà été ouverte dans le jeu lui-même :

```sh
python3 docker/switch-saves.py ~/.config/nel3ab/switch.json TITRE debloquee prepare
# lancer et fermer cet emplacement une fois, pour que le jeu crée sa sauvegarde
python3 docker/switch-saves.py ~/.config/nel3ab/switch.json TITRE debloquee import /chemin/sauvegarde.zip \
  --source ADRESSE --note "ce que l'auteur annonce"
```

La liste `RULES` de `docker/switch-saves.py` dit, jeu par jeu, quels fichiers
de l'archive sont pris : des noms précis, ou tout un dossier. Un jeu absent de
cette liste est refusé. L'outil retrouve la sauvegarde du joueur par ses
métadonnées (`ExtraData0` : programme et type), car le modèle apporte aussi le
conteneur de Mario Tennis dans chaque emplacement. Il refuse une archive dont un
chemin sort de ses dossiers, borne les tailles, copie l'emplacement avant
d'écrire, remplace entièrement les deux banques `0` et `1`, et retient l'origine,
l'empreinte et les fichiers pris dans `import.json`.

La restauration conserve aussi l'état remplacé. Ne pas supprimer les fichiers
`ExtraData` ou les dossiers `0` et `1` : les index du système les référencent.
La création d'un emplacement vierge conserve cette structure et vide seulement
les fichiers de progression.

## Plusieurs sauvegardes par jeu (depuis le 8 décembre 2026, ADR D86)

Sur la branche `integration/sauvegardes-multiples`, ni fusionnée ni en
service au 8 décembre. Le labo Switch du 8 décembre (Mario Kart 8 Deluxe, sur
une copie figée de la branche, salles de labo) a vu `-s2` naître du gabarit
avec le n°1 intact, chaque sauvegarde reprise avec son propre Mii, un worker
relancé revenir sur `-s2`, et le plafond refusé (ADR D86, « review and
labs »). Aucune salle de production n'en a encore joué une.

Une salle Switch qui plantait au départ sur `JSONDecodeError` en lisant
`devices.json` (une course ancienne entre l'aide des manettes et la salle,
vue par ce labo sur une machine chargée) ne le fait plus sur cette branche :
le fichier paraît entier, et la salle l'attend entier.

Une personne connue peut avoir jusqu'à cinq sauvegardes vivantes d'un même
titre. La n°1 garde le nom d'avant, `joueur-<clé>` ; les suivantes
s'appellent `joueur-<clé>-s2`, `joueur-<clé>-s3`, jusqu'à 99, à côté d'elle
dans `<state>/<titre>/`. Chacune est un emplacement entier, né du gabarit
comme la n°1, avec ses copies `backups/`, et chacune reçoit les listes du
titre (mise à jour et contenus) à chaque départ. Les caches partagés `cache`
et `mesa` restent ceux du titre.

- « nouvelle partie » crée la sauvegarde suivante et ne range plus l'ancienne
  dans `history`. Le salon choisit le numéro au lancement : un de plus que le
  plus grand déjà vu, vivant ou rangé. Un numéro ne revient jamais.
- La fiche du jeu montre chaque sauvegarde sous son nom, la plus récemment
  écrite d'abord. Les noms se changent dans le carnet (`/profil`), jamais dans
  la salle, et les autres joueurs ne les voient pas.
- Une personne ne joue qu'une sauvegarde d'un titre à la fois : le verrou
  `.personal-locks/joueur-<clé>` porte toujours le nom du n°1. Une autre
  personne joue le même titre en même temps.

Les commandes de `switch-saves.py` prennent le nom d'une sauvegarde
numérotée comme celui de toute autre :

```sh
python3 docker/switch-saves.py ~/.config/nel3ab/switch.json 0100bde00862a000 joueur-<clé>-s2 list
python3 docker/switch-saves.py ~/.config/nel3ab/switch.json 0100bde00862a000 joueur-<clé>-s2 backup
```

**Le plafond de cinq.** À cinq sauvegardes vivantes d'un titre, « nouvelle
partie » est grisée dans la fiche, et le salon la refuse. Reprendre une des
cinq marche toujours. Tant que « Ranger » n'existe pas (deuxième étape),
libérer une place se fait à la main, sans salle de cette personne ouverte sur
ce titre : déplacer le dossier dans l'historique du titre, sous le nom que le
worker donnerait.

```sh
cd <state>/<titre>
mkdir -p history
mv joueur-<clé>-s3 "history/joueur-<clé>-s3-$(date +%s%N)"
```

`history/` n'existe pas tant que rien n'y a été rangé, et « nouvelle partie »
n'y range plus rien : sans le `mkdir -p`, le `mv` échoue (relecture du
8 décembre 2026, défaut 11).

Le numéro 3 ne resservira pas, et le nom choisi reste attaché à lui. Chaque
sauvegarde Switch pèse environ 455 Mo même vide (labo Switch du 8 décembre
2026, 455,1 à 458,0 Mo par emplacement, presque tout la copie du gabarit ;
452 Mo mesurés le 20 novembre) : cinq font environ 2,3 Go par personne et
par titre. La copie du gabarit prend environ 0,3 s quand il vient d'être lu
(0,28 à 0,30 s, sept fois, cache chaud) ; à froid, ce n'est pas mesuré.

## Mario Tennis : sauvegarde communautaire

Une sauvegarde annoncée « Complete + Online Skins Unlocked » provient de
[l'index NX_Saves](https://github.com/Viren070/NX_Saves/blob/main/index.md).
L'archive contient seulement `save.dat` et `save7.dat`. Son empreinte SHA-256 est
`aa1c8f76aa60bc263ad6612433d6abb85bb05c867ebfec6b9d6f22f2867c1685`.

Le 9 septembre 2026, l'importation dans un emplacement isolé se charge avec la
version 1.0.0 du jeu : Mario niveau 99, carte d'aventure ouverte et six raquettes
visibles. Après raccordement de la mise à jour 3.1.0, les quatre personnages du double
et les courts d'aventure ont aussi été ouverts. Toutes les tenues et chaque défi
n'ont pas été inspectés. Cela confirme
la compatibilité observée, pas l'affirmation exhaustive « 100 % » de l'auteur.

```sh
python3 docker/switch-saves.py ~/.config/nel3ab/switch.json 0100bde00862a000 debloquee prepare
python3 docker/switch-saves.py ~/.config/nel3ab/switch.json 0100bde00862a000 debloquee import /chemin/sauvegarde.zip
```

L'importateur ne prend que ces deux noms pour ce jeu.

## Looney Tunes : Wacky World of Sports

Le jeu fourni est inscrit sous `0100D3601D4B4000`. Le 9 septembre 2026, son XCI
et sa mise à jour NSP `65536` démarrent ensemble dans une salle isolée.
L'émulateur annonce la version `0.1.0.27382`. La mise à jour reste dans le dossier
privé `updates` et sa sélection est conservée dans chacun des deux emplacements.
La jaquette vient de la
[fiche Nintendo](https://www.nintendo.com/en-gb/Games/Nintendo-Switch-games/Looney-Tunes-Wacky-World-of-Sports-2648344.html),
en 512 × 288 pixels, soit 735 445 octets.

À l'écran titre, appuyer sur **L et R ensemble**. Dans Sports Mode, choisir
**Classic**, puis **4P** pour quatre personnes. Motion demande des mouvements que
la salle ne transmet pas. Chaque personne choisit son équipe et son personnage.
L'essai traverse ce parcours avec quatre navigateurs et déplace les quatre
personnages dans un match de basket. Il ne vérifie pas les quatre sports ni toutes
leurs commandes. Les neuf portraits de base sont proposés dès la partie neuve.

Aucune sauvegarde Switch complète et vérifiable n'a été trouvée dans les sources
consultées. L'index NX_Saves ne contient pas ce titre à la date de la recherche.
Une page annonçant une sauvegarde PC du contenu additionnel ne prouve pas sa
compatibilité avec la Switch. Aucun fichier de cette origine n'est importé.
Les deux emplacements commencent donc sans progression ; le nom générique
« débloquée » du menu ne signifie pas qu'un 100 % a été installé pour ce jeu.

## Contenus additionnels

Ryubing lit, pour chaque jeu, un fichier `data/games/<titre>/dlc.json` dans
l'emplacement. Chaque entrée désigne un NSP et la partie de données (NCA) qu'il
contient, avec son identifiant de titre. Les NSP vont dans un dossier du
dossier privé `updates`, puis :

```sh
python3 docker/switch-dlc.py ~/.config/nel3ab/switch.json TITRE DOSSIER
```

L'outil lit l'en-tête de chaque NCA avec la clé d'en-tête de la console
(`template/system/prod.keys`), au lieu de croire le nom du fichier. Il refuse un
NSP qui n'a pas exactement une partie de données, ou dont le titre n'appartient
pas au jeu : le titre d'un contenu additionnel est celui du jeu plus `0x1000`,
puis son numéro. Au lancement, l'adaptateur refuse de démarrer si un fichier listé
manque : Ryubing se contenterait d'un avertissement, et Smash démarrerait sans
ses combattants. Le journal du moteur annonce chaque contenu chargé
(`AddAocItem: Found AddOnContent`).

### Les listes du titre (depuis le 8 décembre 2026)

Un titre tient ses deux listes à côté de ses emplacements :
`<state>/<titre>/dlc.json`, les contenus additionnels, et
`<state>/<titre>/updates.json`, la mise à jour choisie. À chaque départ,
emplacement verrouillé et avant tout conteneur, la salle copie celles qui
existent dans `data/games/<titre>/` de l'emplacement (`contenus_du_titre` de
`docker/switch-room.py`). Tous les emplacements du titre les reçoivent donc :
`neuve`, `debloquee` et chaque emplacement personnel, présent ou futur. Une
liste changée au titre atteint chaque emplacement à son départ suivant ; une
partie en cours garde celle de son départ, et la salle n'a plus besoin d'être
fermée pour la changer.

Un seul écrivain par fichier : `switch-dlc.py` écrit `dlc.json` du titre, entier
puis renommé ; le propriétaire écrit `updates.json` du titre à la main, comme
avant celui des deux emplacements, par exemple :

```json
{"selected": "/run-data/updates/super-smash-bros-ultimate-v2031616.nsp", "paths": ["/run-data/updates/super-smash-bros-ultimate-v2031616.nsp"]}
```

La salle seule écrit la copie de l'emplacement. Aucun conteneur ne monte le
dossier du titre, et aucun lien n'y est suivi : un lien à la place d'une liste,
ou sur le chemin de la copie, arrête la salle avant tout conteneur (ADR D36).
Les listes du titre et le chemin de chaque copie sont lus avant la première
écriture : une salle refusée ne pose aucune liste, ni d'un côté ni de l'autre.
Pour monter les mises à jour, la salle relit les copies de l'emplacement de la
même façon, sans suivre de lien (depuis le 8 décembre 2026 ; avant, elle les
lisait par leur chemin).

**Retirer une liste.** Un titre sans liste laisse la copie de chaque
emplacement telle qu'elle est : c'est ce qui garde jouable un titre dont les
listes ne sont pas encore remontées au niveau du titre. Effacer
`<state>/<titre>/dlc.json` ne retire donc PAS les contenus des emplacements.
La salle le dit à chaque départ, dans le journal du worker :
`{"listes_gardees_sans_titre": ["dlc.json"]}`. Pour retirer les contenus
additionnels de tous les emplacements, le titre garde sa liste et la vide :

```json
[]
```

Pour retirer la mise à jour de tous les emplacements, `updates.json` du titre
ne choisit rien :

```json
{"selected": "", "paths": []}
```

Chaque emplacement prend la liste vide à son départ suivant, et la salle ne
monte alors plus le dossier des mises à jour pour elle.

Jusqu'au 7 décembre 2026, `switch-dlc.py` écrivait la liste dans `neuve` et
`debloquee` seulement, et la mise à jour se choisissait dans ces deux
emplacements. Un emplacement personnel, copié du gabarit, n'avait ni l'une ni
l'autre : ce soir-là, les trois emplacements personnels de Smash de la machine
démarraient la v1.0.0 sans contenu additionnel, quand `debloquee` démarrait la
v13.0.5 avec ses 99 (carnet, « trois défauts des sauvegardes »).

## Mario Kart 8 Deluxe

Inscrit sous `0100152000022000`, avec la mise à jour 4.0.0 (`1441792`) et le
Booster Course Pass (`0100152000023001`, dans `updates/mario-kart-8-deluxe-dlc`).
Ce contenu additionnel n'est qu'une licence : les circuits sont dans la mise à
jour. Le 11 septembre 2026, en 1.0.0, l'essai à deux joueurs allait jusqu'au
choix de la cylindrée, sans écran de choix des manettes. Au premier lancement,
le jeu demande un Mii.

L'import ne prend que `userdata.dat`, le fichier de progression. En 1.0.0, les
fantômes et replays d'une version plus récente faisaient planter le jeu 54 s
après le démarrage. Dans `debloquee`, la sauvegarde « Unlocked Perfect + Wave
1,2,3,4,5 + Amiibo » d'octobre 2023, de
[l'index NX_Saves](https://github.com/Viren070/NX_Saves/blob/main/index.md),
se charge en 4.0.0 : Mirror et 200cc ouverts, coupes d'or, personnages du
Booster Course Pass, et la deuxième page de douze coupes, Golden Dash Cup
comprise avec son trophée d'or. Les coupes de la dernière vague n'ont pas été
regardées une par une.

## Mario Party Superstars

Inscrit sous `01006FE013472000`, avec la mise à jour 1.1.1 (`131072`). Le jeu
montre une manette par place occupée. Il associe chaque joueur à un profil de la
console, et Ryubing n'en a qu'un : pour le joueur 2, descendre sur « OK! » et
appuyer sur A. Une place vide plus de 5 s pendant la préparation rouvre l'écran
des manettes, comme une manette débranchée sur console. À l'inverse, choisir
« 1 » joueur avec deux places prises peut bloquer sur « OK! » : le jeu demande
une manette et en reçoit deux.

`debloquee` contient une sauvegarde « LV99 with all pages and stickers »,
exportée avec JKSV et partagée sur MEGA en réponse à
[une question GameBanana](https://gamebanana.com/questions/92518) (janvier 2026).
Le 11 septembre 2026, le panneau du joueur (X sur la place) affiche Mario Party
niveau 99, 3 235 pièces et 86 heures de jeu. L'importateur ne prend que
`hs_save_data`. Pages et autocollants n'ont pas été parcourus un par un. Choisir
le tuyau du mode Mario Party sur la place lance à chaque fois son ouverture :
ce n'est pas un retour au début de partie.

## Super Mario Party Jamboree

Inscrit sous `0100965017338000`, avec la mise à jour 2.3.0 (`458752`). Le
11 septembre 2026, le jeu passe son introduction et son écran titre (L et R
ensemble), puis le choix du personnage mène à la Party Plaza. Aucune partie à
plusieurs n'a été jouée. Aucune sauvegarde complète vérifiable : l'index
NX_Saves ne contient pas ce jeu. Souhib a fourni un export Checkpoint du
23 octobre 2024 (`bqSaveData`, `bqSaveData2`) : avec lui, le choix des
personnages en propose 22, Pauline et Ninji compris, et la place propose la
montgolfière. Cet import de septembre a été conservé à part le 23 décembre.

Depuis le 23 décembre 2026, « Tout débloqué » propose la
[sauvegarde de Sea_Proposal6197](https://www.reddit.com/r/MARIOPARTY/comments/1gdgv0e/jamboree_100_save_file/)
([les deux fichiers de progression](https://drive.google.com/drive/folders/1eoXZ8tPLEDbFJVN53ourR_s2SEPW2uTW)).
En salle privée sur la version 2.3.0, les 22 personnages étaient présents,
Pauline et Ninji compris. Après la montgolfière, choisir Mario Party puis
les règles classiques. Les sept plateaux sont accessibles, y compris
Western Land, Mario's Rainbow Castle et King Bowser's Keep. L'auteur
annonce le rang 50 et l'histoire terminée. Les collections et les succès
sont partiels. L'import exclut les photos.

## Super Smash Bros. Ultimate

Inscrit sous `01006A800016E000`, avec la mise à jour 13.0.5 (`2031616`) et 99
contenus additionnels dans `updates/super-smash-bros-ultimate-dlc`, nommés par
leur titre. Ils comprennent les onze Challenger Packs, Piranha Plant, les
costumes Mii et les packs d'esprits. Ce sont des licences de quelques
kilo-octets : les combattants eux-mêmes sont dans la mise à jour. Sur une partie
neuve, le jeu annonce Piranha Plant, Joker et les autres combattants
additionnels, puis une centaine d'objets à valider. Le raccourci « X Skip »
ne réagissait pas le 11 septembre : c'était l'inversion de X et Y décrite
ci-dessous, pas le jeu.

Le cache de shaders des deux emplacements part d'un cache partagé sur
[Ryujinx-Shader-Cache](https://github.com/Lone-Wolf-Co/Ryujinx-Shader-Cache)
(10 395 shaders, fichiers `guest` et `shared`), recompilé pour cette carte dans
une sonde, puis complété par cinq combats. Ryubing le charge en 13 s. Les caches
précédents sont gardés à côté, dans `cache-shader-avant-2026-09-11`. Le détail
des mesures est dans le carnet (« les petits gels de Smash »).

`debloquee` contient la sauvegarde « All Spirits July 15 2021 » de
[l'index NX_Saves](https://github.com/Viren070/NX_Saves/blob/main/index.md),
dossier `__user__` seulement. Le dossier `__bcat__` voisin contient les
événements en ligne, pas la progression. Avec cette sauvegarde, l'écran des
combattants montre les 89, contenus additionnels compris, et toutes les arènes.
Le joueur 2 rejoint avec A. Aucun combat n'a été lancé.

## D'où viennent les gels

Mesuré le 12 septembre 2026 avec un moteur à marqueurs, sur deux enregistrements
de 200 s : **chacun des 32 trous d'image vient du jeu émulé qui n'a pas produit
l'image**. Au moment du trou, le moteur n'a rien présenté (`NEL3AB_PRESENT`
absent), le compositeur émulé a trouvé sa file vide à chaque tic de 16,67 ms, et
notre chaîne n'a rien perdu : 11 878 images livrées pour 11 877 présentées, avec
0,3 ms entre la présentation et l'horodatage du paquet. Rien n'attend non plus :
au plus 4,6 ms d'attente du répartiteur, aucun fil en attente disque, aucune
lecture, pression du cgroup plate, GPU entre 3 et 9 %.

Deux familles se partagent les trous. Les petits, de 50 à 83 ms : le fil
principal du jeu calcule 76 à 146 ms, et la traduction de code à la demande en
explique plus de la moitié dans trois cas sur huit (29 à 63 ms, contre 0 à 42 ms
dans les fenêtres témoins décalées). Les gros, de 117 à 367 ms : le fil de
décompression de ressources du jeu travaille 185 à 264 ms, avec 5 000 à 7 700
défauts de page mineurs contre 707 dans douze fenêtres calmes, et aucune
traduction. Ce sont donc des chargements du jeu lui-même.

Ce qui n'est pas en cause, vérifié : notre correctif du tampon affiché (un seul
refus d'acquisition en 200 s), la vérification d'intégrité des fichiers, le
partage du GPU avec l'encodeur, et la capture. Le déversement d'un rapport de jeu
dans le journal coïncide avec des trous en fin de match sur trois enregistrements
(122 lignes d'un coup), mais aucun trou de combat mesuré avec marqueurs ne
contient de ligne de journal.

Ce qu'on ne peut pas savoir ici : si une vraie Switch produirait ces images. Il
faudrait une console pour comparer.

## Ce que le worker écrit toutes les dix secondes

Depuis le 27 novembre 2026, sur `integration/switch1`, le worker d'une salle
Switch écrit la ligne « salle externe ». Elle remplace la ligne « de la
commande aux manettes à l'image suivante ». `just sessions <jour>` montre les
fenêtres qui méritent un regard, et `--tout` déplie chaque champ.

- `full_gap_*_ms`, `half_gap_*_ms`, `sound_gap_*_ms` : l'écart entre deux
  paquets à l'entrée du worker. Un trou ici vient de la capture ou du jeu.
- `full_age_*_ms` : l'heure d'arrivée moins l'heure de capture, sur
  CLOCK_MONOTONIC. Il couvre l'encodage, la FIFO et `capture.py`.
- `full_bytes_*` et `full_keys` : la taille des images et le nombre
  d'images-clés.
- `wait_max_ms`, `write_max_ms`, et le tableau `viewers` : l'attente d'une
  image dans la file d'un spectateur, et la durée de son écriture. Une écriture
  longue veut dire que ce spectateur ne lit plus.
- `dropped_now`, `half_dropped_now`, `sound_refused_now` : les images jetées
  et les morceaux de son refusés dans la fenêtre.
- `pad_gaps_over_17_ms`, `pad_gaps_over_50_ms`, `pad_gap_max_ms`, et le
  tableau `seats` : les trous entre deux trames de manette reçues, par place.
- `pads_sent`, `pads_repeated`, `pads_rescued`, `pads_deferred`,
  `pads_send_*_ms` : ce que le worker envoie à `pads.py`.
- `pad_change_to_frame_*` : d'un changement de manette à l'image suivante.
  C'est une borne basse de notre transport, pas la réaction du jeu.
- `producers_refused` : les paquets d'une seconde capture refusés. Un seul
  producteur par flux ; il cède sa place en se fermant ou après 3 s de silence.

Un champ absent n'a pas été mesuré. Il ne vaut pas zéro.

Lecture d'une fenêtre où la page voit un trou : un écart à l'entrée désigne la
capture ou le jeu ; une écriture longue désigne la liaison du spectateur ; une
entrée régulière et une écriture courte renvoient au réseau ou au navigateur,
que `ss -tin` et l'alternance Wi-Fi contre câble départagent.

## Lire une soirée Switch 1 côté page (depuis le 27 novembre 2026)

Le relevé de dix secondes de chaque page porte de quoi séparer le navigateur
de la liaison :

- `arrêt` : le plus long temps sans nouvelle image peinte, en ms. C'est ce que
  l'œil a vu.
- `rattrapées` et `débordées` : les images jetées après leur heure, et celles
  jetées par une file pleine.
- `marge` : la règle de marge en service, « lisse » ou « ancienne ».
- `écranMax` et `manette.pompe` : le plus long intervalle entre deux images
  d'écran et entre deux tours de la pompe des manettes. Grands ensemble, c'est
  le fil principal du navigateur.
- `écarts` : les écarts d'arrivée au-dessus de 100 ms, le plus grand et quand
  (en ms avant le relevé). Grands avec un `écranMax` normal, c'est la liaison.
- `séjour` : l'attente d'une image décodée dans la file, p50 et p95.
- `manette.retour` : la queue des aller-retours, p95 et max.
- `son.file`, `son.rendu`, `son.écart`, `son.calage`. Ce sont la file réelle du
  son et ce que la page en a coupé pour revenir à son avance. `son.rendu` est
  nul sans `?son=rendre`, où la coupe est éteinte. Viennent ensuite le son
  derrière l'image, et le calage quand l'option est allumée.

Un champ nul n'a pas été mesuré dans la fenêtre. Ce n'est jamais un zéro.

Pour comparer les deux règles de marge à l'aveugle, ouvrir la salle avec
`?marge=ancienne` dans une phase, sans le paramètre dans la suivante, et
alterner. Le relevé dit quelle règle tournait. Pour comparer la coupe du son,
ouvrir la salle avec `?son=rendre` dans une phase, sans ce paramètre dans la
suivante, et alterner. Les deux paramètres se combinent :
`?marge=ancienne&son=rendre`.

## X et Y

Les manettes virtuelles se présentent comme des manettes Xbox 360. SDL lit
alors le code `BTN_X` (0x133, aussi nommé `BTN_NORTH`) comme le bouton X Xbox,
à gauche, et `BTN_Y` (0x134) comme le Y Xbox, en haut. Le profil Ryubing associe
le X Switch au bouton du haut. `pads.py` envoie donc le X de la page sous
`BTN_Y`. Jusqu'au 11 septembre 2026, il l'envoyait sous `BTN_NORTH`, et le X de
la page arrivait au jeu comme Y : Mario Party ouvrait son panneau X sur Y.
`just switch-controls-test` lit les codes du noyau, pas ce que le jeu reçoit :
une modification de ces boutons se vérifie aussi dans un jeu qui affiche X.

## Un appui court tient une image

Depuis le 27 novembre 2026, sur `integration/switch1`, le fil des manettes tient
chaque bouton 20 ms dans son nouvel état. Un appui et son relâchement arrivés
dans la même rafale, après un trou de liaison, atteignent donc tous les deux la
manette virtuelle. Un appui plus court que 20 ms est allongé jusqu'à 20 ms. Les
sticks ne sont jamais retenus. Le worker envoie toujours un état à `pads.py`
pour chaque trame reçue : la garde d'une seconde de `pads.py` en a besoin pour
garder un bouton tenu. Un appui ou un relâchement rendu attend lui aussi que le
front d'avant du même bouton ait tenu 20 ms. Deux fronts perdus du même bouton,
avant que le premier soit dit, n'en font qu'un. `just switch-controls-test` n'a
pas encore tourné sur ce changement.

## Caches de shaders et de traduction

Un jeu garde deux caches : celui de Ryubing (`data/games/<titre>/cache`, shaders
traduits et fonctions traduites à l'avance) et celui du pilote graphique
(`home/.cache/mesa_shader_cache`). Ils ne contiennent aucune progression : juste
le travail de préparation, identique pour les deux emplacements. Ils sont donc
partagés par jeu, dans `<state>/<titre>/cache` et `<state>/<titre>/mesa`, montés
dans l'emplacement au lancement. Le premier lancement après cette mise en place
recopie le plus rempli des deux emplacements, une seule fois : 442 Mo et 125 Mo
en 2,9 s pour Smash le 11 septembre 2026.

Supprimer ces dossiers ne perd aucune sauvegarde ; le jeu les refabrique en
jouant, au prix de quelques gels le temps de recompiler.

### Compter les compilations d'une partie

Depuis le 27 novembre 2026, sur `integration/switch1`. Après une partie,
`tools/compilations-switch.py` dit, pour chaque fenêtre de 5 s de la capture,
combien d'entrées le pilote Mesa a ajoutées à son cache, si le moteur a écrit
« GPU processing thread is too slow » ou « Background pipeline compile missed
on draw », et si le fil de décompression du jeu travaillait. Son essai tourne
dans `just check` (recette `outils-test`).

Les entrées viennent de fichiers qu'on a déjà :

- le journal du worker : `journalctl -u nel3ab-worker@1 --since … --until …
  -o short-iso-precise` ;
- le cache Mesa du titre : `~/.local/state/nel3ab/switch/<titre>/mesa` ;
- le cache de programmes de Ryubing :
  `~/.local/state/nel3ab/switch/<titre>/cache/shader/shared.toc` ;
- le journal de Ryubing de l'emplacement, dans `home/.config/Ryujinx/Logs` ;
- une copie horodatée par Docker, celle d'une capture de la boîte noire
  (`emulateur.log`), pour l'heure du moteur (`--heures-docker`) ;
- les relevés de la boîte noire du jour.

Une fenêtre est « compilation » quand une entrée Mesa y tombe. Elle est
« chargement » quand un relevé qui la chevauche voit le fil `<ResInflateThre`
à 15 % d'un cœur ou plus ; ce seuil vient d'une seule partie. Les
avertissements de Ryubing ne sortent qu'une fois par programme : ils ne
comptent pas les compilations. `shared.toc` n'a pas d'heure par programme :
l'outil en donne le nombre au départ et à la fin, et la fenêtre de sa dernière
écriture.

Le 26 novembre, pour Smash : 120 entrées dans 8 fenêtres, 7 dans la fenêtre du
gel de 545 ms (finie à 23:36:11 UTC) avec les deux avertissements, et 69
programmes nouveaux. Les trous de fin de match (23:39:06) sont des chargements
sans compilation.

L'outil a été écrit quand la salle copiait encore son journal sans
`--timestamps` : l'heure du moteur venait de la copie de la boîte noire, ou du
nom du journal à la seconde près. Depuis la même branche, `emulator.log` porte
l'heure de Docker (voir plus bas) ; sa lecture par l'outil n'est pas encore
essayée sur une vraie partie.

## Réglages du moteur, capture et manettes (27 novembre 2026)

Sur `integration/switch1`, pas encore installé.

### Réglages du moteur

Ryubing sans fenêtre ne lit pas Config.json. D'après le code amont lu par
l'audit, il n'en reprend que les manettes. La salle lui passe trois réglages en
ligne de commande, lus dans `switch.json` (ADR D52) :

| Clé de switch.json | Option | Valeurs acceptées | Défaut |
|---|---|---|---|
| `vsync_mode` | `--vsync-mode` | Switch, Unbounded | Switch |
| `backend_threading` | `--backend-threading` | Auto, Off, On | Auto |
| `memory_manager_mode` | `--memory-manager-mode` | SoftwarePageTable, HostMapped, HostMappedUnsafe | HostMapped |

Les majuscules comptent. Une autre valeur arrête la salle avant tout
conteneur. Custom est refusé tant que la salle ne règle pas
`--custom-refresh-rate`. Sur Vulkan, Auto donne déjà le fil de rendu. Pour
vérifier un réglage, lire la ligne du moteur :
`grep -m4 -E 'Backend Threading|Memory Manager|VSync' <emplacement>/emulator.log`.

L'exemple de cpuset est « 0-2,6-8 » : trois cœurs et leurs jumeaux qui
partagent un cache L3 sur le Ryzen 5 3600. L'épinglage reste éteint par défaut
et n'est pas mesuré.

### Démarrage de la capture

Le premier paquet de chaque enregistreur est la copie de ce que Sway montre
déjà. Il n'est pas envoyé au worker. La capture demande aussitôt une
image-clé, et l'envoi reprend à la première image IDR. Jusqu'au second paquet,
la capture tolère 90 s sans paquet depuis le départ de l'enregistreur.
Ensuite, 30 s sans paquet la font échouer, comme avant. Un enregistreur
suspendu (état T) est signalé en moins d'une seconde. Le son garde 30 s dès le
départ (ADR D53).

### Relances de la capture

La salle relance une capture terminée, sauf dans deux cas :

- trois échecs en une minute : « Capture failed three times in one minute » ;
- une fois une image du jeu montrée, trois échecs de suite sans image entre
  eux : « Capture failed three times in a row without a game picture between
  them ».

La capture sort avec le code 3 quand elle n'a envoyé aucune image du jeu, et
avec 4 après une panne qui suit une image du jeu. Un autre code (1 pour une
exception de `python3`, 125 à 127 pour `docker exec`, 128 et plus pour un
signal) casse la série sans compter. Avant la première image, seule la règle de
la minute compte : un premier lancement peut rester plusieurs minutes sans
image.

À l'arrêt, wf-recorder reçoit SIGINT, puis SIGKILL au bout de 0,5 s. parec
garde 5 s. Les demandes d'image-clé du worker sont relevées toutes les 20 ms.
Le demi-format s'arrête après 100 ms sans spectateur.

### Journaux de l'emplacement

`emulator.log` est copié avec `--timestamps` : chaque ligne commence par
l'heure de Docker, au format `2026-11-26T23:32:32.134054552Z`.

`pads.log` ne contient plus une ligne par vibration. Chaque manette qui vibre
écrit une ligne par seconde : `rumble` (la manette), `events` (événements
reçus), `played` (lectures), `changes` (changements du niveau envoyé), `level`
(dernier niveau), `magnitude` (dernier effet), `seconds` (durée mesurée de la
fenêtre, plus longue qu'une seconde si la boucle a calé ; absente quand la fin
n'est pas connue). Pour compter les vibrations, additionner `events`, pas les
lignes. `level` est le niveau envoyé à la page : sous 3 (768 sur 65535), il
vaut 0 depuis le 30 novembre 2026 (`pad_rumble.FLOOR`, ADR D67), parce que
Ryubing envoie sa valeur neutre, (557, 0) ou (0, 98), quand le jeu ne
demande rien. `magnitude` garde l'effet tel que Ryubing l'a chargé. Un champ `journal_dropped` dit combien de lignes ont été perdues parce
que Docker ne lisait plus. La ligne `rumble_available` reste écrite à chaque
changement.

## Vérifier une modification

`just` inclut les tests de sauvegardes et de capture. `just switch-controls-test`
parcourt les seize boutons, les axes, les profils et quatre périphériques Linux
jetables. Il demande aussi une vibration depuis chaque périphérique, vérifie le
navigateur destinataire, puis refuse volontairement la livraison : les boutons
doivent continuer de répondre. Les droits du conteneur et le récepteur du worker
sont ceux de la salle installée. Pour le parcours avec les vrais jeux :

```sh
NEL3AB_TEST_SWITCH_CONFIG=~/.config/nel3ab/switch.json \
  just switch-room-test '/chemin/Mario Tennis Aces.xci'
```

Le pilote copie la configuration dans un dossier temporaire, donne des ports
privés au worker et au salon, et utilise ses propres sauvegardes. Il traverse les
trois consoles avec quatre navigateurs, ajoute un spectateur réduit à 5 Mbit/s,
puis décode le son du clip. Les parties Wii et GameCube de cet essai demandent
Mario Kart Wii et Melee dans les bibliothèques locales. Il vérifie les chemins du
logiciel ; il ne remplace pas une soirée avec quatre personnes sur leurs réseaux.
