#!/usr/bin/env bash
# Lance PCSX2 DANS le conteneur de la salle PS2, sous le Sway de supervise.py.
# Ce que le lanceur fait autour du moteur est dans commun.sh.
#
# Le garde arrête PCSX2 sur « ReportErrorAsync: Startup Error », la ligne que
# chaque démarrage raté a écrite au labo 0,06 à 0,3 s après le départ, juste
# avant sa boîte modale. Pas sur toute erreur: une boîte pendant une partie
# n'a pas été vue, et arrêter la partie perdrait plus qu'elle.
set -euo pipefail
source "$(dirname "$0")/commun.sh"
pcsx2=${NEL3AB_PCSX2:-/emulator/usr/bin/pcsx2-qt}
manettes_sdl
qt_x11
tourner "$run_data/pcsx2-run.log"
captures
recu pcsx2 "$pcsx2" \
    --empreinte ini="$run_data/pcsx2/PCSX2/inis/PCSX2.ini" \
    --empreinte bios="${NEL3AB_BIOS_FICHIER:-/bios/bios.bin}"
lancer pcsx2-horodate.log --motif 'ReportErrorAsync: Startup Error' -- "$pcsx2" "$@"
