#!/usr/bin/env bash
# Lance PCSX2 DANS le conteneur de la salle PS2, sous le Sway de supervise.py.
# Ce que le lanceur fait autour du moteur est dans commun.sh.
#
# Le garde arrête PCSX2 sur « ReportErrorAsync: Startup Error », la ligne que
# chaque démarrage raté a écrite au labo 0,06 à 0,3 s après le départ, juste
# avant sa boîte modale. Pas sur toute erreur: arrêter la partie perdrait plus
# qu'une boîte. Toute autre ligne « ReportErrorAsync: » (une boîte, écrite par
# Host::ReportErrorAsync de pcsx2-qt/QtHost.cpp, v2.9.206) est notée une fois
# dans garde.json, et la partie continue: au labo, la boîte « Failed to write
# MEC file » est passée sans trace dans 5 essais sur 5.
#
# Le reçu prend aussi l'empreinte du NVM, du MEC, du ROM1 et du ROM2 que PCSX2
# va lire à côté du BIOS (son nom, une autre extension): un support vide est un
# module absent (e3b0c442...), un fichier absent est noté null.
set -euo pipefail
source "$(dirname "$0")/commun.sh"
pcsx2=${NEL3AB_PCSX2:-/emulator/usr/bin/pcsx2-qt}
bios=${NEL3AB_BIOS_FICHIER:-/bios/bios.bin}
manettes_sdl
qt_x11
tourner "$run_data/pcsx2-run.log"
captures
recu pcsx2 "$pcsx2" \
    --empreinte ini="$run_data/pcsx2/PCSX2/inis/PCSX2.ini" \
    --empreinte bios="$bios" \
    --empreinte nvm="${bios%.*}.nvm" \
    --empreinte mec="${bios%.*}.mec" \
    --empreinte rom1="${bios%.*}.rom1" \
    --empreinte rom2="${bios%.*}.rom2"
lancer pcsx2-horodate.log --motif 'ReportErrorAsync: Startup Error' \
    --avertir 'ReportErrorAsync: ' -- "$pcsx2" "$@"
