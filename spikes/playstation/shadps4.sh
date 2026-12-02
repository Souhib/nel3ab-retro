#!/usr/bin/env bash
# Lance shadPS4 DANS le conteneur de la salle PS4, sous le Sway de supervise.py.
# Ce que le lanceur fait autour du moteur est dans commun.sh.
#
# Aucun motif d'arrêt: shadPS4 sort de lui-même sur un jeu absent ou abîmé
# (133, une assertion), et la salle ne pose jamais SHADPS4_ENABLE_IPC, avec
# lequel il se figeait sans fenêtre (labo, essai h8). Un jeu qui demande à
# redémarrer le fait sortir sur 0: la salle se termine (accepté).
set -euo pipefail
source "$(dirname "$0")/commun.sh"
shadps4=${NEL3AB_SHADPS4:-/emulator/usr/bin/shadps4}
utilisateur="${XDG_DATA_HOME:-$HOME/.local/share}/shadPS4"
manettes_sdl
tourner "$utilisateur/log/shad_log.txt"
tourner "$utilisateur/log/shadps4.log"
captures
recu shadps4 "$shadps4" \
    --empreinte config="$utilisateur/config.json" \
    --empreinte joueurs="$utilisateur/users.json"
lancer shadps4-horodate.log -- "$shadps4" "$@"
