# jitmon : ce que la compilation .NET coûte aux fils de Ryubing

Ryubing est écrit en C#. La première fois qu'une de ses méthodes sert, le
runtime .NET la compile en code machine, sur le fil qui l'appelle, et ce fil
attend. Ryubing embarque `QuickJit=false` : chaque méthode est compilée
optimisée d'emblée, ce qui est plus lent à compiler. Le 28 novembre 2026,
l'audit a attribué un gel de 506 ms de Smash en plein match à ces compilations,
d'après le profil de la boîte noire (ADR D60).

`jitmon` note chaque compilation d'au moins 1 ms, avec son fil, sa durée, son
niveau (`Optimized`, `QuickJitted`, `OptimizedTier1`…) et la méthode, puis le
total par fil et par niveau. Il note aussi chaque arrêt du runtime
(`GCSuspendEEStart` → `GCRestartEEStop`) et sa raison : un ramasse-miettes, ou
le runtime qui s'arrête pour changer du code compilé.

## Comment il voit l'émulateur

Comme `gcmon`, il tourne dans le conteneur du moteur (`docker exec`) et se
connecte à la prise de diagnostic que le runtime publie dans le `/tmp` du
conteneur. Deux sessions EventPipe : le mot-clé JIT (0x10) au niveau Verbose,
et le mot-clé GC (0x1) au niveau Informational. Le mot-clé GC au niveau Verbose
noierait la session sous les `AllocationTick`.

Il écarte les autres outils de mesure (`gcmon`, un second `jitmon`) : lancés
ensemble le 28 novembre, `jitmon` et `gcmon` se voyaient l'un l'autre et
refusaient tous les deux de choisir.

Le niveau d'une méthode est lu dans l'événement, pas déduit du réglage. C'est
ce qui prouve qu'un réglage atteint le runtime : avec `DOTNET_TC_QuickJit=1`,
les méthodes de Ryubing doivent arriver en `QuickJitted`.

## L'horloge

`qpc_ns` est l'heure EventPipe de l'événement ; sous Linux, le runtime la lit
à `CLOCK_MONOTONIC`, en nanosecondes, la même horloge que `full-trace.txt` de
la capture. Pour le vérifier plutôt que le supposer, chaque ligne porte
`recu_ns`, l'heure `CLOCK_MONOTONIC` à laquelle `jitmon` a reçu l'événement :
l'écart est toujours positif, de 9 ms à 17 s sous charge (le runtime envoie ses
événements par paquets). `analyse-jit.py` refuse une phase où il ne l'est pas.

## Construire et lancer

    dotnet publish -c Release -r linux-x64 --self-contained \
        -p:PublishSingleFile=true -p:InvariantGlobalization=true -o bin
    docker cp bin/jitmon MOTEUR:/tmp/jitmon
    docker exec MOTEUR /tmp/jitmon 380 > jit.jsonl

## Ce qui l'éprouve

Le 28 novembre 2026, sur un programme témoin qui compile, sur un fil nommé
« Temoin », six méthodes de taille croissante et chronomètre leur premier appel
(compilation comprise) et le second (sans) :

- les durées de `jitmon` collent au premier appel à 0,1 ms près : 5,603 ms
  contre 5,612, 20,100 contre 20,137, 75,657 contre 75,691 ;
- le second appel ne donne aucune compilation ;
- avec la configuration de Ryubing (`QuickJit=false` dans le projet), les
  méthodes du fil principal arrivent en `Optimized` ; avec
  `DOTNET_TC_QuickJit=1`, en `QuickJitted`. La variable l'emporte sur la
  configuration embarquée, comme le dit le code du runtime
  (`configuration.cpp:108-124`, `eeconfig.cpp:640-643`, dotnet/dotnet
  95017c711e, .NET 10.0.12, la version de Ryubing 1.3.3) ;
- lancé à côté d'un `gcmon`, il choisit le témoin.

## La campagne et sa lecture

- `campagne-jit.sh SORTIE "A B B A" DUREE` (avec `REPO`, `JITMON` et `CALME`) :
  des phases du banc de stabilité sur Smash, cache réel copié, `jitmon` dans
  chaque conteneur, le calme de la machine toutes les 10 s. Le bras B ajoute
  `DOTNET_TC_QuickJit=1`. La boîte noire est arrêtée pendant la campagne,
  seulement si aucune salle de production ne tourne, et relancée à toute
  sortie ; une salle de production qui s'ouvre arrête la campagne. Exécuter
  une copie figée.
- `analyse-jit.py CAMPAGNE [--apres S] [--trou MS]` : par phase, après le
  démarrage, les compilations par fil et par niveau, les trous d'image, ce qui
  compilait pendant chacun, et les arrêts du runtime.

Les résultats et leur lecture sont dans le carnet de bord, au 28 novembre.
