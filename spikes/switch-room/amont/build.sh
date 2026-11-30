#!/usr/bin/env bash
# Construit Ryubing amont avec les correctifs de la salle, dans
# <dossier>/publish, et note l'empreinte de l'exécutable. Source, SDK et cache
# NuGet restent hors du dépôt, dans SWITCH_LAB. NEL3AB_LATENCY_PROBE_BUILD=1
# ajoute les marqueurs de latence : pour une sonde, jamais pour la salle.
# Le correctif du tampon affiché est toujours construit : il ne change rien tant
# que NEL3AB_HOLD_FRONT_BUFFER ne vaut pas 1, ce que `hold_front_buffer` de
# switch.json décide pour la salle.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
lab=${SWITCH_LAB:-/tmp/nel3ab-switch-lab}
out=${1:?usage: build.sh <dossier de sortie>}
# RYUBING_COMMIT et RYUBING_VERSION choisissent l'amont. Par défaut : 475615f
# (Canary-1.3.351), celui que la salle a reçu le 10 septembre 2026.
commit=${RYUBING_COMMIT:-475615f0431b4995b03c930c5089d20f6f3570e0}
version=${RYUBING_VERSION:-1.3.3}
# Le runtime .NET embarqué est épinglé : le moteur 475615f-f embarque 10.0.12,
# et un SDK plus récent en embarquerait un autre. Sans épingle, passer à un
# autre amont changerait aussi le runtime, deux changements dans une mesure.
runtime=${DOTNET_RUNTIME:-10.0.12}
source_dir="$lab/ryubing-amont-$commit"
# L'amont exige le SDK .NET 10 (global.json). dotnet-install.sh --channel 10.0
# l'installe dans un dossier privé, sans toucher au système.
dotnet_bin=${DOTNET:-$lab/dotnet10/dotnet}
if [ -e "$out/publish" ]; then
  echo "$out/publish existe déjà : jamais d'écrasement d'un moteur, choisir un autre dossier." >&2
  exit 1
fi
if [ ! -d "$source_dir/.git" ]; then
  git clone --filter=blob:none https://git.ryujinx.app/projects/Ryubing.git "$source_dir"
fi
# Ce dossier n'appartient qu'à ce script : il repart toujours de l'amont nu.
git -C "$source_dir" checkout -q --detach --force "$commit"
git -C "$source_dir" reset -q --hard "$commit"
git -C "$source_dir" clean -q -fd
# ryubing-seats.patch ne branche que les places occupées quand NEL3AB_SEATS_FILE
# est donné, ce que fait l'adaptateur de la salle.
patches=(ryubing-headless-stop.patch ryubing-audio-queue.patch ryubing-hold-front-buffer.patch ryubing-seats.patch)
if [ "${NEL3AB_LATENCY_PROBE_BUILD:-}" = 1 ]; then patches+=(ryubing-latency-probe.patch ryubing-skip-probe.patch ryubing-jit-probe.patch); fi
# NEL3AB_STABILITE_BUILD=1 : les sondes et les deux essais du banc de stabilité
# (27 novembre 2026), dans cet ordre, chacun éteint tant que sa variable ne vaut
# pas 1 : NEL3AB_ASYNC_SHADERS, NEL3AB_SHADER_PROBE, NEL3AB_PIPELINE_NOOPT,
# NEL3AB_CALL_PROBE, NEL3AB_REMAP_CIBLE. Pour un banc, jamais pour la salle ; ni avec la sonde de
# latence, la combinaison n'a pas été construite.
if [ "${NEL3AB_STABILITE_BUILD:-}" = 1 ]; then
  [ "${NEL3AB_LATENCY_PROBE_BUILD:-}" = 1 ] && { echo 'NEL3AB_STABILITE_BUILD et NEL3AB_LATENCY_PROBE_BUILD : une seule à la fois.' >&2; exit 1; }
  patches+=(ryubing-async-shaders.patch ryubing-shader-probe.patch ryubing-pipeline-noopt.patch ryubing-call-probe.patch ryubing-remap-cible.patch ryubing-render-probe.patch)
fi
for patch in "${patches[@]}"; do git -C "$source_dir" apply "$here/$patch"; done
NUGET_PACKAGES="$lab/nuget" DOTNET_CLI_TELEMETRY_OPTOUT=1 "$dotnet_bin" publish \
  "$source_dir/src/Ryujinx/Ryujinx.csproj" -c Release -r linux-x64 --self-contained true \
  -p:PublishTrimmed=false -p:Version="$version" -p:RuntimeFrameworkVersion="$runtime" -o "$out/publish"
# L'empreinte, parce que le numéro de version ne distingue pas les correctifs.
sha256sum "$out/publish/Ryujinx" > "$out/SHA256SUMS"
