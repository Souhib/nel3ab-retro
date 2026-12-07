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
#
# Les manettes des places libres sont débranchées pour le jeu (ADR D85): le
# suiveur de la sonde passe leur nœud en 0000 une fois que RPCS3 les a liées,
# et le rouvre dès que la place est prise. LittleBigPlanet 1 fait alors entrer
# un Sackboy par joueur assis, et non quatre (labo du 7 décembre 2026).
set -euo pipefail
source "$(dirname "$0")/commun.sh"
rpcs3=${NEL3AB_RPCS3:-/emulator/usr/bin/rpcs3}
reglages="${XDG_CONFIG_HOME:-$HOME/.config}/rpcs3"
cache="${XDG_CACHE_HOME:-$HOME/.cache}/rpcs3"
qt_x11
tourner "$cache/RPCS3.log"
# Après le rangement du journal d'hier: le suiveur lit les liaisons de CE départ.
# Un journal d'hier sans ligne d'arrêt (départ tué) lui donnerait l'`Init` et les
# quatre « connected » d'hier: il débrancherait les places libres avant le nouvel
# `Init`, et elles ne se lieraient plus de la partie (relecture du 7 décembre 2026).
# S'il refuse (devices.json illisible, nœud absent), les quatre manettes restent
# branchées, comme avant D85, et la partie part: une ligne sur la sortie de la
# salle le dit, comme shadps4.sh et xenia.sh, et sa raison est dans
# manettes-branchees.err.
if ! manettes_branchees noeuds --journal-moteur "$cache/RPCS3.log"; then
    echo "manettes branchées: le suiveur des places a refusé, les quatre manettes restent branchées pour le jeu (voir manettes-branchees.err)" >&2
fi
captures
textes=(--texte config="$reglages/config.yml")
# Le mode de shaders APPLIQUÉ, lu dans le journal sur toute la partie: l'adaptateur
# écrit le multi-threaded à chaque départ (D10), l'interpréteur a bloqué la carte
# partagée 6 fois sur 6 (D72). Un autre mode est signalé, sans arrêter la partie:
# voir « POURQUOI des réglages vérifiés » dans garde.py.
verifies=(--reglage "Shader Mode" '^  Shader Mode: (.*)$' "Async Recompiler (multi-threaded)"
    "risque de blocage de la carte graphique partagée (ADR D72)"
    "le mode de shaders appliqué n'est pas vérifié (ADR D72)")
# « Keep pads connected: false », le défaut de RPCS3 (system_config.h:304 de la
# 26c0f450): le débranchement de D85 n'existe que par lui. Vrai, RPCS3 garde une
# manette « connectée » pour le jeu quand son nœud devient illisible
# (PadHandler.cpp:883-894): les places libres resteraient branchées, et
# LittleBigPlanet ferait entrer quatre Sackboy. L'adaptateur l'écrit dans
# config.yml et le retire de tout réglage par jeu (CLES_IMPOSEES); le garde le
# vérifie encore, second filet si un fichier venait le défaire. Signalé sans
# arrêter la partie, comme le mode de shaders: c'est ce qui se passait avant D85.
verifies+=(--reglage "Keep pads connected" '^  Keep pads connected: (.*)$' "false"
    "les manettes des places libres restent branchées pour le jeu (ADR D85)"
    "le débranchement des places libres n'est pas vérifié (ADR D85)")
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
# Une salle LittleBigPlanet en ligne (ADR D81), que l'adaptateur annonce par
# NEL3AB_RPCS3_EN_LIGNE=1: le correctif appliqué, puis la connexion à RPCN, dits
# sans arrêter la partie. Dans les journaux des labos lbp-niveaux (serveur, menus,
# ps4; 6 décembre 2026, relus le 7), chaque entrée appliquée a sa ligne « PAT:
# Applied patch », 47 fois deux; seule celle qui n'est pas « Patchwork Combined
# Patch » porte l'adresse du serveur local, entre 0,28 et 3,3 s après le départ.
# Sans elle, le jeu cherche le serveur de Sony et aucune requête n'arrive au
# nôtre (jumeau n3). Le groupe lu est un texte fixe: aucun nom de compte ne passe
# par ce que le garde peut noter. « rpcn: You are now logged in RPCN » est venu
# dans 46 salles: 42 entre 9,4 et 21,7 s, puis 54,5 s, 1:48, 4:01 et 4:21, des
# premiers départs qui compilaient; au labo final du 7 décembre 2026, 1:08 et 3:08
# aux premiers départs de deux emplacements qui compilaient ensemble. La connexion
# a donc son propre délai, 300 s (NEL3AB_RPCS3_RPCN_S), et non les 60 s du mode de
# shaders: au-delà, la ligne « aucune » peut encore venir d'un départ très lent, et
# elle le dit. Un échec dit son nom tout de suite: « RPCN login attempt failed » (le
# même compte dans une autre salle, d2), « Failed to discover ethernet or ip
# address » (pas de route, n4) ou « Connection to RPCN Failed! » (RPCN arrêté,
# connexion refusée: services arrêtés pendant que le réseau du jeu reste, y1 du
# labo final; au labo final bis du 7 décembre 2026, la ligne est venue 3,06 s
# après la tentative, et la garde l'a lue dans la même seconde, C1).
# Un RPCN joignable mais muet (`docker pause`, C3 du labo final bis) ne donne
# aucune de ces lignes: la connexion TCP réussit, la poignée de main ne vient
# jamais, et RPCS3 se fige tout entier, 3 fois sur 3. Le socle arrête ensuite la
# salle sur « Capture failed three times » environ 210 s après le gel, plus 30 s
# d'arrêt. La ligne « aucune » de 300 s n'apparaît donc que si le gel vient après
# environ 60 s de partie.
if [ "${NEL3AB_RPCS3_EN_LIGNE:-0}" = 1 ]; then
    verifies+=(--reglage "Correctif" "PAT: (Applied patch) \(hash='PPU-[0-9a-f]+', description='(?!Patchwork Combined Patch')" "Applied patch"
        "le correctif du serveur local n'est pas vérifié (ADR D81)"
        "le correctif du serveur local n'est pas appliqué: le jeu ne joindra pas le serveur local (ADR D81)")
    verifies+=(--reglage "RPCN" '(?:rpcn|NPHandler): (You are now logged in RPCN|RPCN login attempt failed|Failed to discover ethernet or ip address|Connection to RPCN Failed)' "You are now logged in RPCN"
        "la connexion à RPCN a échoué: la salle joue hors ligne (ADR D81)"
        "aucune connexion à RPCN lue: la salle joue hors ligne, ou son premier départ compile encore (ADR D81)")
    verifies+=(--reglage-delai-de "RPCN" "${NEL3AB_RPCS3_RPCN_S:-300}")
fi
recu rpcs3 "$rpcs3" "${textes[@]}" \
    --ligne firmware="$reglages/dev_flash/vsh/etc/version.txt" \
    --empreinte manettes="$reglages/input_configs/global/salle.yml"
# Une place que l'`Init` de RPCS3 n'a pas liée (« evdev add_device in
# bindPadToDevice failed », jumeau rouge E0 du labo du mécanisme): un nœud du
# suiveur encore en 0000 à cet instant. Elle n'aura pas de manette de la partie,
# même prise ensuite. Noté dans garde.json, la partie continue. « add_motion_device
# in bindPadToDevice failed » vient à chaque départ (pas de capteur de mouvement):
# le motif ne le prend pas.
lancer rpcs3-horodate.log --suivre "$cache/RPCS3.log" \
    --motif '^·F ' --motif "with cli argument failed" "${verifies[@]}" \
    --avertir 'evdev add_device in bindPadToDevice failed for device .*' \
    --reglage-delai "${NEL3AB_RPCS3_MODE_S:-60}" -- "$rpcs3" "$@"
