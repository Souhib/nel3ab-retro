#!/usr/bin/env bash
# Lance RPCS3 DANS le conteneur de la salle PS3, sous le Sway de supervise.py.
# Ce que le lanceur fait autour du moteur est dans commun.sh.
#
# RPCS3 lit ses manettes par evdev, au nom exact que salle.yml donne à chaque
# joueur: il n'a pas besoin de SDL_JOYSTICK_DEVICE. Il écrit son journal dans
# $XDG_CACHE_HOME/rpcs3/RPCS3.log, pas sur sa sortie: le garde suit ce fichier
# et arrête RPCS3 sur une ligne fatale (« ·F », la fenêtre « Fatal Error » qui
# ne se ferme jamais, labo j1) ou un démarrage raté (« Booting ... with cli
# argument failed », essai d1). Il vérifie aussi le mode de shaders appliqué,
# et les réglages du jeu que l'adaptateur a écrits (ADR D75).
set -euo pipefail
source "$(dirname "$0")/commun.sh"
rpcs3=${NEL3AB_RPCS3:-/emulator/usr/bin/rpcs3}
reglages="${XDG_CONFIG_HOME:-$HOME/.config}/rpcs3"
cache="${XDG_CACHE_HOME:-$HOME/.cache}/rpcs3"
qt_x11
tourner "$cache/RPCS3.log"
captures
textes=(--texte config="$reglages/config.yml")
# Le mode de shaders APPLIQUÉ, lu dans le journal sur toute la partie: l'adaptateur
# écrit le multi-threaded à chaque départ (D10), l'interpréteur a bloqué la carte
# partagée 6 fois sur 6 (D72). Un autre mode est signalé, sans arrêter la partie:
# voir « POURQUOI des réglages vérifiés » dans garde.py.
verifies=(--reglage "Shader Mode" '^  Shader Mode: (.*)$' "Async Recompiler (multi-threaded)"
    "risque de blocage de la carte graphique partagée (ADR D72)"
    "le mode de shaders appliqué n'est pas vérifié (ADR D72)")
# Les réglages du jeu, quand l'adaptateur en a écrit (D75): le reçu garde leur
# texte, et le garde lit que RPCS3 applique CE fichier, au départ (« Applying
# custom config: ») comme au passage à un autre programme (« Applying
# continuous config: », exitspawn). Un `<jeu>.yml` passerait avant lui
# (System.cpp:1813-1817 de la 26c0f450): un autre chemin est signalé aussi.
jeu=${NEL3AB_RPCS3_REGLAGES_DU_JEU:-}
if [ -n "$jeu" ]; then
    textes+=(--texte jeu="$jeu")
    verifies+=(--reglage "Applying custom config" ' SYS: Applying (?:custom|continuous) config: (.*)$' "$jeu"
        "les réglages du jeu ne sont pas ceux que la salle a écrits (ADR D75)"
        "les réglages du jeu que la salle a écrits ne sont pas vérifiés (ADR D75)")
fi
recu rpcs3 "$rpcs3" "${textes[@]}" \
    --ligne firmware="$reglages/dev_flash/vsh/etc/version.txt" \
    --empreinte manettes="$reglages/input_configs/global/salle.yml"
lancer rpcs3-horodate.log --suivre "$cache/RPCS3.log" \
    --motif '^·F ' --motif "with cli argument failed" "${verifies[@]}" \
    --reglage-delai "${NEL3AB_RPCS3_MODE_S:-60}" -- "$rpcs3" "$@"
