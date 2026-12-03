#!/usr/bin/env bash
# Lance RPCS3 DANS le conteneur de la salle PS3, sous le Sway de supervise.py.
# Ce que le lanceur fait autour du moteur est dans commun.sh.
#
# RPCS3 lit ses manettes par evdev, au nom exact que salle.yml donne à chaque
# joueur: il n'a pas besoin de SDL_JOYSTICK_DEVICE. Il écrit son journal dans
# $XDG_CACHE_HOME/rpcs3/RPCS3.log, pas sur sa sortie: le garde suit ce fichier
# et arrête RPCS3 sur une ligne fatale (« ·F », la fenêtre « Fatal Error » qui
# ne se ferme jamais, labo j1) ou un démarrage raté (« Booting ... with cli
# argument failed », essai d1). Il vérifie aussi le mode de shaders appliqué.
set -euo pipefail
source "$(dirname "$0")/commun.sh"
rpcs3=${NEL3AB_RPCS3:-/emulator/usr/bin/rpcs3}
reglages="${XDG_CONFIG_HOME:-$HOME/.config}/rpcs3"
cache="${XDG_CACHE_HOME:-$HOME/.cache}/rpcs3"
qt_x11
tourner "$cache/RPCS3.log"
captures
recu rpcs3 "$rpcs3" \
    --texte config="$reglages/config.yml" \
    --ligne firmware="$reglages/dev_flash/vsh/etc/version.txt" \
    --empreinte manettes="$reglages/input_configs/global/salle.yml"
# Le mode de shaders APPLIQUÉ, lu dans le journal sur toute la partie: l'adaptateur
# écrit le multi-threaded à chaque départ (D10), l'interpréteur a bloqué la carte
# partagée 6 fois sur 6 (D72). Un autre mode est signalé, sans arrêter la partie:
# voir « POURQUOI des réglages vérifiés » dans garde.py.
lancer rpcs3-horodate.log --suivre "$cache/RPCS3.log" \
    --motif '^·F ' --motif "with cli argument failed" \
    --reglage "Shader Mode" '^  Shader Mode: (.*)$' "Async Recompiler (multi-threaded)" \
    --reglage-delai "${NEL3AB_RPCS3_MODE_S:-60}" -- "$rpcs3" "$@"
