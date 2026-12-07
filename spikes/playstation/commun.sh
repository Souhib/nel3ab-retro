# Ce que les trois lanceurs PlayStation font autour de leur moteur, DANS le conteneur.
# Lu par `source` depuis pcsx2.sh, rpcs3.sh et shadps4.sh, jamais lancé seul.
#
# Cinq choses, pour qu'une partie se relise après coup et qu'une salle ne reste
# jamais figée:
#  - l'ordre des manettes: SDL suit l'ordre de SDL_JOYSTICK_DEVICE, quels que
#    soient les numéros d'événement (labo du 2 décembre 2026: la liste permutée
#    P3:P1:P4:P2 a donné SDL-0..3 = P3, P1, P4, P2, pour PCSX2 et shadPS4);
#  - le journal propre du moteur, rangé sous son heure avant chaque départ:
#    chaque moteur le réécrit en démarrant, et le 30 novembre 2026 deux relances
#    de Smash ont effacé ce que la précédente avait écrit. Le journal horodaté du
#    garde aussi (`lancer`): ouvert en ajout, il grossissait à chaque départ;
#  - des captures d'écran à intervalle fixe si la salle en demande, en PNG, avec
#    les erreurs de grim gardées (le 21 novembre 2026, grim refusait le JPEG en
#    silence);
#  - un reçu par départ (recu.py): exécutable, réglages, affichage, manettes;
#  - un garde (garde.py) qui horodate la sortie et arrête un moteur qui ouvre
#    une boîte qu'aucun joueur ne peut fermer. Il sort alors sur 154.
#
# Et une pour que le jeu ne compte que les joueurs assis: le suiveur des places
# (manettes_branchees.py, dans le /probe de chaque salle) débranche pour le
# moteur la manette d'une place libre (ADR D85), pour RPCS3 et shadPS4.
#
# `exec` garde le numéro de processus du lanceur pour le moteur: supervise.py
# ferme la fenêtre de CE processus par Sway, et la boîte noire le reconnaît à
# son nom.
pads_dir=${NEL3AB_PADS_DIR:-/pads}
run_data=${NEL3AB_RUN_DATA:-/run-data}
ici=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# Les outils que `serve` monte dans chaque conteneur de salle externe (TOOLS de
# moteurs/socle/lancement.py, spikes/switch-room).
sonde=${NEL3AB_PROBE_DIR:-/probe}
# Les journaux d'un moteur gardés dans l'emplacement: 0,4 à 2,4 Mo chacun au
# labo (RPCS3.log 1,7 à 2,4 Mo, shad_log.txt 0,4 à 1,1 Mo), donc 20 Mo au plus.
# Huit départs couvrent une soirée et ses relances. Le journal horodaté de PCSX2
# a fait 9,4 Mo pour 335 s de jeu avec ses journaux de manette (essai x02), que
# la salle n'allume plus que sur demande: sa taille sans eux n'est pas mesurée.
garder=8
mkdir -p "$run_data/captures" "$run_data/journaux"

# SDL_JOYSTICK_DEVICE dans l'ordre des places, que seul le conteneur connaît:
# pads.py écrit devices.json après le départ de la salle.
manettes_sdl() {
    SDL_JOYSTICK_DEVICE=$(python3 -c 'import json, sys; print(":".join(json.load(open(sys.argv[1]))))' "$pads_dir/devices.json")
    export SDL_JOYSTICK_DEVICE
    export SDL_JOYSTICK_DISABLE_UDEV=1
}

# Un moteur Qt sous Xwayland: runtime.sh exporte QT_QPA_PLATFORM=wayland après
# l'environnement du conteneur, seul le lanceur peut le changer (labo: `env
# QT_QPA_PLATFORM=xcb XDG_SESSION_TYPE=x11` devant RPCS3 et PCSX2).
qt_x11() {
    if [ "${NEL3AB_SWAY_X11:-0}" = 1 ]; then
        : "${DISPLAY:?Xwayland demandé: DISPLAY doit venir de supervise.py (NEL3AB_SWAY_X11=1)}"
        export QT_QPA_PLATFORM=xcb XDG_SESSION_TYPE=x11
    fi
}

# Range le journal d'hier sous l'heure de sa dernière écriture, et ne garde que
# les $garder plus récents de ce nom. Les nanosecondes: deux départs dans la
# même seconde ne s'écrasent pas.
tourner() {
    local journal=$1 nom anciens
    [ -f "$journal" ] || return 0
    nom=$(basename "$journal")
    mv -- "$journal" "$run_data/journaux/$(date -u -r "$journal" +%Y%m%dT%H%M%S.%NZ)-$nom"
    mapfile -t anciens < <(find "$run_data/journaux" -maxdepth 1 -type f -name "*-$nom" | sort)
    if [ "${#anciens[@]}" -gt "$garder" ]; then
        rm -f -- "${anciens[@]:0:${#anciens[@]}-$garder}"
    fi
}

captures() {
    local intervalle=${NEL3AB_CAPTURES_S:-0}
    if [ "$intervalle" -gt 0 ]; then
        (
            while sleep "$intervalle"; do
                grim -t png -l 3 "$run_data/captures/$(date -u +%Y%m%dT%H%M%SZ).png" \
                    2>> "$run_data/captures/grim.log" || true
            done
        ) &
    fi
}

# manettes_branchees <noeuds|liens> [options du suiveur]...
# Le suiveur des places (ADR D85) rend la main quand il est en place, puis suit
# la partie jusqu'à la fin de CE processus, que `exec` garde pour le moteur. Sa
# trace est rangée comme les journaux du moteur; ses erreurs restent dans
# l'emplacement, jamais dans /dev/null, et ne sont jamais rangées: chaque départ
# y ajoute les siennes. Rend le code du suiveur: à l'appelant de dire ce qu'un
# refus coûte. En place, il écrit « PID DEPART » de son fils, gardé dans
# `suiveur`: `lancer` le donne au garde, qui dit si ce fils finit avant le
# moteur (relecture du 7 décembre 2026: un suiveur tué ne laissait aucune trace).
suiveur=
manettes_branchees() {
    local mode=$1
    shift
    tourner "$run_data/manettes-branchees.jsonl"
    suiveur=$(python3 "$sonde/manettes_branchees.py" "$mode" --pid $$ \
        --trace "$run_data/manettes-branchees.jsonl" "$@" \
        2>> "$run_data/manettes-branchees.err")
}

# Les manettes d'un moteur SDL (shadPS4), débranchées par lien quand la salle
# les a passées sous /dev/nel3ab (NEL3AB_MANETTES_PAR_LIENS, que `serve` pose
# avec cette forme des `--device`). Sans le suiveur, le /dev/input du moteur
# resterait vide et le jeu n'aurait aucune manette: le départ est refusé, sur
# 150, un code qu'aucun moteur ni outil autour ne donne (shadPS4 0, 133 ou
# 255, python3 1 ou 2, Docker 125 à 127, le garde 154, un arrêt forcé 137), et
# qu'aucun signal ne donne non plus: 128 + 22 est SIGTTOU, qui suspend un
# processus sans le terminer.
MANETTES_REFUSEES=150
manettes_par_liens() {
    if [ "${NEL3AB_MANETTES_PAR_LIENS:-0}" != 1 ]; then
        return 0
    fi
    if ! manettes_branchees liens; then
        echo "manettes branchées: les liens des places ne sont pas posés, la partie ne part pas (voir manettes-branchees.err)" >&2
        exit "$MANETTES_REFUSEES"
    fi
}

# Le reçu ne doit jamais empêcher une partie: son erreur va dans l'emplacement.
recu() {
    python3 "$ici/recu.py" "$run_data/demarrages.jsonl" "$@" 2>> "$run_data/demarrages.err" || true
}

# lancer <journal horodaté> [options du garde]... -- <moteur> <arguments>...
lancer() {
    local horodate=$1 garde=() fifo
    shift
    while [ "$1" != -- ]; do
        garde+=("$1")
        shift
    done
    shift
    tourner "$run_data/$horodate"
    fifo=$(mktemp -u "${XDG_RUNTIME_DIR:-/tmp}/moteur-sortie.XXXXXX")
    mkfifo "$fifo"
    rm -f "$run_data/garde.json"
    # Le suiveur des places, s'il est en place: deux nombres, rien d'autre ne passe
    # au garde (un garde qui refuserait ses arguments laisserait le moteur sans
    # lecteur de sa sortie).
    if [[ $suiveur =~ ^[0-9]+\ [0-9]+$ ]]; then
        garde+=(--suiveur-des-places ${suiveur% *} ${suiveur#* })
    fi
    python3 "$ici/garde.py" --journal "$run_data/$horodate" --pid $$ \
        --etat "$run_data/garde.json" "${garde[@]}" < "$fifo" &
    if [ "${NEL3AB_MANGOHUD:-0}" = 1 ]; then
        # Par le lanceur officiel de l'image, qui précharge la bibliothèque pour
        # tout le processus: MANGOHUD=1 seul a fait planter RPCS3 (labo, j1 et
        # j4). La configuration de la salle: une ligne toutes les 100 ms.
        mkdir -p "$run_data/performance"
        export MANGOHUD_CONFIG="no_display,autostart_log=1,log_interval=100,output_folder=$run_data/performance"
        exec "${NEL3AB_MANGOHUD_LANCEUR:-/usr/bin/mangohud}" "$@" > "$fifo" 2>&1
    fi
    exec "$@" > "$fifo" 2>&1
}
