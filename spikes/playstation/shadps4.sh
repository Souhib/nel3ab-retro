#!/usr/bin/env bash
# Lance shadPS4 DANS le conteneur de la salle PS4, sous le Sway de supervise.py.
# Ce que le lanceur fait autour du moteur est dans commun.sh.
#
# Aucun motif d'arrêt: shadPS4 sort de lui-même sur un jeu absent ou abîmé
# (133, une assertion), et la salle ne pose jamais SHADPS4_ENABLE_IPC, avec
# lequel il se figeait sans fenêtre (labo, essai h8). Un jeu qui demande à
# redémarrer le fait sortir sur 0: la salle se termine (accepté).
#
# Les manettes des places libres sont débranchées pour le jeu (ADR D85), par un
# lien que le suiveur de la sonde pose ou retire dans le /dev/input du moteur:
# Cuphead a fait entrer Mugman, puis affiché « WIRELESS CONTROLLER
# DISCONNECTED » quand sa place s'est vidée, et repris seul à son retour (labo
# du 7 décembre 2026). Le suiveur est en place avant le moteur, ou la partie
# ne part pas (`manettes_par_liens`).
set -euo pipefail
source "$(dirname "$0")/commun.sh"
shadps4=${NEL3AB_SHADPS4:-/emulator/usr/bin/shadps4}
utilisateur="${XDG_DATA_HOME:-$HOME/.local/share}/shadPS4"
manettes_sdl
manettes_par_liens
tourner "$utilisateur/log/shad_log.txt"
tourner "$utilisateur/log/shadps4.log"
captures
recu shadps4 "$shadps4" \
    --empreinte config="$utilisateur/config.json" \
    --empreinte joueurs="$utilisateur/users.json"
lancer shadps4-horodate.log -- "$shadps4" "$@"
