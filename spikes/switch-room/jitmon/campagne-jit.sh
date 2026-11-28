#!/usr/bin/env bash
# Campagne A/B de la compilation .NET de Ryubing sur Smash (28 novembre 2026).
# A : la salle d'aujourd'hui (ramasse-miettes serveur, ADR D56).
# B : la même, avec DOTNET_TC_QuickJit=1, qui l'emporte sur le QuickJit=false
#     que Ryubing embarque (configuration.cpp:108-124, dotnet/dotnet 95017c71).
#     JSON_B dans l'environnement remplace ce bras : la seconde campagne du
#     28 novembre y a ajouté DOTNET_TC_QuickJitForLoops=1.
# Chaque phase : phase.sh du banc de stabilité (salle privée, cache réel
# copié), jitmon passif dans le conteneur (compilations et arrêts du runtime),
# le calme de la machine toutes les 10 s. Une salle de production qui s'ouvre arrête la campagne.
# Exécuter une COPIE figée (bash relit un script par position d'octet).
#
# campagne-jit.sh SORTIE "A B B A" DUREE   (avec REPO, JITMON, CALME)
set -uo pipefail
SORTIE=$1; ORDRE=$2; DUREE=${3:-420}
REPO=${REPO:?une copie de travail avec crochets.patch posé et son worker construit}
BANC=$REPO/spikes/switch-room/banc-stabilite
JITMON=${JITMON:?le binaire publié de jitmon}
CALME=${CALME:?le contrôle du calme, en lecture seule}
ROM="$HOME/roms/switch/Super Smash Bros. Ultimate.nsp"; TITRE=01006a800016e000
GRAINE=$HOME/.local/state/nel3ab/switch/$TITRE
JSON_A='{"banc_env": {}}'
JSON_B=${JSON_B:-'{"banc_env": {"DOTNET_TC_QuickJit": "1"}}'}
mkdir -p "$SORTIE"
journal(){ echo "$(date -u +%FT%T) $*" | tee -a "$SORTIE/campagne.txt"; }
production(){
  # Une salle de banc monte sa racine /tmp/nel3ab-banc-*, jamais l'état réel.
  for n in $(docker ps --format '{{.Names}}'); do
    m=$(docker inspect -f '{{range .Mounts}}{{.Source}} {{end}}' "$n" 2>/dev/null)
    case "$m" in *"/tmp/nel3ab-banc-"*) continue ;; esac
    if echo "$m" | grep -q '/.local/state/nel3ab/'; then echo "$n"; return 0; fi
  done
  return 1
}

# La boîte noire profile tout émulateur qui tourne : arrêtée pendant la campagne,
# seulement si aucune salle de production ne tourne, et relancée à toute sortie.
BN_ETAIT=$(systemctl is-active nel3ab-boite-noire.service || true)
relancer_bn(){ [ "$BN_ETAIT" = active ] && sudo -n systemctl start nel3ab-boite-noire.service; journal "boîte noire : $(systemctl is-active nel3ab-boite-noire.service || true) (avant : $BN_ETAIT)"; }
trap relancer_bn EXIT
if p=$(production); then journal "REFUS : la salle de production $p tourne"; exit 2; fi
[ "$BN_ETAIT" = active ] && sudo -n systemctl stop nel3ab-boite-noire.service
journal "boîte noire : $(systemctl is-active nel3ab-boite-noire.service || true)"

n=0
for bras in $ORDRE; do
  n=$((n+1)); ETIQ="$bras$n"
  case $bras in A) JSON=$JSON_A;; B) JSON=$JSON_B;; *) journal "bras inconnu $bras"; exit 2;; esac
  OUT="$SORTIE/$ETIQ"; mkdir -p "$OUT"
  if p=$(production); then journal "ARRÊT : la salle de production $p s'est ouverte"; exit 3; fi
  "$CALME" > "$OUT/calme-avant.txt" 2>&1
  journal "phase $ETIQ $JSON"
  MAJ=1 setsid bash "$BANC/phase.sh" "$ETIQ" "$REPO" "$ROM" "$TITRE" "$DUREE" "$SORTIE" "$GRAINE" "$JSON" \
    > "$OUT/phase.out" 2>&1 < /dev/null &
  P=$!
  MOTEUR=""
  for i in $(seq 1 240); do
    MOTEUR=$(grep -h '^moteur=' "$OUT/garde.txt" 2>/dev/null | head -1 | cut -d= -f2)
    [ -n "$MOTEUR" ] && break; sleep 0.5
  done
  if [ -z "$MOTEUR" ]; then journal "phase $ETIQ : pas de moteur"; wait "$P"; continue; fi
  journal "moteur $MOTEUR"
  docker cp "$JITMON" "$MOTEUR:/tmp/jitmon" >/dev/null
  # Le calme toutes les 10 s, et une salle de production qui s'ouvre arrête tout.
  ( while kill -0 "$P" 2>/dev/null; do
      "$CALME" | tr '\n' ' '; echo
      if p=$(production); then echo "PRODUCTION $p"; pkill -TERM -s "$P" 2>/dev/null; kill -TERM "$P"; fi
      sleep 8
    done ) > "$OUT/calme.txt" 2>&1 &
  G=$!
  # jitmon attend que l'émulateur ait publié sa prise (code 3 avant). Un seul
  # outil : lancés ensemble, jitmon et gcmon se voyaient et refusaient tous
  # les deux (essai à blanc du 28 novembre) ; jitmon note aussi les arrêts.
  MDUREE=$((DUREE - 40))
  for i in $(seq 1 60); do
    docker exec "$MOTEUR" /tmp/jitmon "$MDUREE" > "$OUT/jit.jsonl" 2> "$OUT/jit.err"; code=$?
    [ "$code" != 3 ] && break; sleep 2
  done
  echo "jitmon code $code essais $i" >> "$OUT/outils.txt"
  wait "$P"; journal "phase $ETIQ code $?"
  wait
  kill "$G" 2>/dev/null; wait "$G" 2>/dev/null
  bash "$BANC/nettoyer.sh" >> "$OUT/nettoyer.txt" 2>&1 || true
  if grep -q PRODUCTION "$OUT/calme.txt"; then journal "ARRÊT : salle de production pendant $ETIQ"; exit 3; fi
done
journal "fin"
