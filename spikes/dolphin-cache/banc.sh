#!/usr/bin/env bash
# Banc du cache de Dolphin : ce que coûte une partie qui part d'un cache vide
# (ce qu'étaient toutes les parties avant le 28 novembre 2026) contre une
# partie qui relit le sien. ADR D60.
#
#   banc.sh SORTIE ROM [SECONDES]
#
# Une graine d'abord : une partie à froid qui remplit le cache de Dolphin et
# celui de Mesa. Puis A B B A, chaque phase sur une COPIE neuve de la graine :
#   A : la graine sans son Cache/ (Mesa chaud, Dolphin vide) ;
#   B : la graine entière.
# Seule différence entre les bras : le dossier Cache/. Mesure par phase : le
# temps processeur du conteneur (cgroup), la charge du reste de la machine
# pendant la phase, et ce que le journal de Dolphin dit avoir relu.
# Les réglages graphiques sont ceux de la salle (worker/src/main.rs) ; le son
# part dans « No Audio Output » au lieu du tube de la salle, que personne ne
# lirait ici. CALME=chemin d'un contrôle en lecture seule, lancé avant chaque
# phase (facultatif).
# Aucune salle vivante : un dossier jetable, un conteneur à son nom, pas de
# port. Lancer détaché (setsid) et ne jamais modifier ce fichier pendant qu'il
# tourne : en lancer une copie figée.
set -euo pipefail
SORTIE=$1; ROM=$2; DUREE=${3:-75}
ICI=$(cd "$(dirname "$0")" && pwd)
DEPOT=$(cd "$ICI/../.." && pwd)
LANCEUR=$DEPOT/docker/dolphin-in-docker.sh
export NEL3AB_CONTAINER=nel3ab-dolphin-banc-cache
mkdir -p "$SORTIE"
TRAVAIL=$(mktemp -d "${TMPDIR:-/tmp}/banc-cache-XXXXXX")
nettoyer() { docker rm -f "$NEL3AB_CONTAINER" >/dev/null 2>&1 || true; rm -rf "$TRAVAIL"; }
trap nettoyer EXIT

journal() {
  mkdir -p "$1/Config" "$1/Logs"
  cat > "$1/Config/Logger.ini" <<'INI'
[Options]
Verbosity = 4
WriteToConsole = False
WriteToFile = True
WriteToWindow = False
[Logs]
Video = True
COMMON = True
INI
}

occupe() { awk '/^cpu /{print $2+$3+$4+$6+$7+$8+$9, $5}' /proc/stat; }

partie() { # partie NOM DOSSIER
  local nom=$1 dir=$2
  rm -f "$dir/Logs/dolphin.log"
  # Le dossier Cache/, comme la salle le crée désormais (process.rs).
  mkdir -p "$dir/Cache"
  read -r o1 i1 < <(occupe)
  local t0; t0=$(date +%s.%N)
  "$LANCEUR" --platform headless --user "$dir" --video_backend Vulkan --exec "$ROM" \
    --config "Graphics.Settings.ShaderCompilationMode=2" \
    --config "Graphics.Settings.WaitForShadersBeforeStarting=False" \
    --config "Graphics.Hacks.SkipDuplicateXFBs=False" \
    --config "Graphics.Settings.InternalResolution=2" \
    --config "Dolphin.DSP.Backend=No Audio Output" \
    > "$SORTIE/$nom.sortie" 2>&1 &
  local client=$!
  local id=""
  for _ in $(seq 1 100); do
    id=$(docker inspect -f '{{.Id}}' "$NEL3AB_CONTAINER" 2>/dev/null || true)
    [ -n "$id" ] && break; sleep 0.1
  done
  [ -n "$id" ] || { echo "$nom : pas de conteneur" >&2; return 1; }
  local stat=/sys/fs/cgroup/system.slice/docker-$id.scope/cpu.stat
  local fin; fin=$(echo "$t0 + $DUREE" | bc)
  while [ "$(echo "$(date +%s.%N) < $fin" | bc)" = 1 ]; do sleep 0.5; done
  local cpu; cpu=$(awk '/^usage_usec/{print $2}' "$stat")
  read -r o2 i2 < <(occupe)
  kill -TERM "$client"; wait "$client" || true
  local ticks; ticks=$(getconf CLK_TCK)
  local machine; machine=$(echo "scale=2; ($o2 - $o1) / $ticks" | bc)
  local conteneur; conteneur=$(echo "scale=2; $cpu / 1000000" | bc)
  local log="$dir/Logs/dolphin.log"
  local relus; relus=$(grep -a -o 'Loaded [0-9]* cached shaders from [^ ]*' "$log" | awk '{n+=$2} END{print n+0}')
  local uids; uids=$(grep -a -o 'Read [0-9]* pipeline UIDs' "$log" | awk '{print $2}' | head -1)
  local erreurs; erreurs=$(grep -a -c 'CreateDir: failed' "$log" || true)
  printf '%s conteneur_s=%s machine_s=%s autres_s=%s shaders_relus=%s pipelines_relus=%s createdir_echecs=%s\n' \
    "$nom" "$conteneur" "$machine" "$(echo "$machine - $conteneur" | bc)" "$relus" "${uids:-?}" "$erreurs" \
    | tee -a "$SORTIE/resultats.txt"
  cp "$log" "$SORTIE/$nom.dolphin.log"
}

graine=$TRAVAIL/graine
journal "$graine"
partie graine "$graine"
du -s --block-size=1K "$graine/Cache" "$graine/.cache" > "$SORTIE/graine.tailles" 2>&1 || true
for phase in A1 B1 B2 A2; do
  dir=$TRAVAIL/$phase
  cp -a "$graine" "$dir"
  case $phase in A*) rm -rf "$dir/Cache" ;; esac
  # Le contrôle du calme, en lecture seule, si on en donne un (CALME=chemin).
  if [ -n "${CALME:-}" ]; then "$CALME" > "$SORTIE/$phase.calme-avant" 2>&1 || true; fi
  partie "$phase" "$dir"
  rm -rf "$dir"
done
echo fini >> "$SORTIE/resultats.txt"
