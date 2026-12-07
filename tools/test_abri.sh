#!/usr/bin/env bash
# Éprouve `tools/abri.sh` contre un faux HOME et un dépôt jetable.
#
# Le test passe par les sources et les exclusions PAR DÉFAUT du script, en
# déplaçant HOME: une liste de sources fournie par le test prouverait la
# mécanique de restic, pas ce que la machine copie vraiment.
#
# Chaque refus a son jumeau: un mot de passe absent, lisible par d'autres, un
# dépôt sans parent, un mauvais mot de passe, un paquet abîmé. Une copie qui
# réussit doit se RESTAURER à l'identique; un fichier présent dans le dépôt ne
# prouve rien tant qu'on ne l'a pas relu.
#
# Un faux `systemctl` et le faux `docker` des services LittleBigPlanet
# (moteurs/rpcs3/lbp/essai_docker.py) sont en tête du PATH: la copie ne lit
# jamais l'état de la vraie unité nel3ab-lbp ni le vrai Docker. Le faux
# systemctl ne répond qu'à la question que pose abri.sh, et sort en 64 sinon.
set -euo pipefail

script="$(cd "$(dirname "$0")" && pwd)/abri.sh"
depot="$(cd "$(dirname "$0")/.." && pwd)"
racine=$(mktemp -d)
trap 'chmod -R u+w "$racine" 2>/dev/null; rm -rf "$racine"' EXIT
export HOME="$racine/home"
etat="$HOME/.local/state/nel3ab-abri/etat.json"
echecs=0

faux="$racine/faux"
mkdir -p "$faux"
echo inactive > "$racine/lbp-etat"
cat > "$faux/systemctl" <<FIN
#!/bin/sh
echo "\$*" >> "$racine/systemctl-appels"
if [ "\$*" = "show nel3ab-lbp.service -p ActiveState --value" ]; then cat "$racine/lbp-etat"; exit 0; fi
echo "faux systemctl: appel inattendu: \$*" >&2
exit 64
FIN
chmod 755 "$faux/systemctl"
# PostgreSQL de l'unité tourne pour le faux docker; c'est le faux systemctl qui dit
# si l'unité est active.
(cd "$depot" && /usr/bin/python3 -B -c '
import sys
from pathlib import Path
from moteurs.rpcs3.lbp import essai_docker
etat = essai_docker.etat_neuf()
etat["conteneurs"]["nel3ab-lbp-postgres"] = {
    "etat": "running", "etiquettes": {"nel3ab.lbp": "service"}, "argv": [],
    "adresses": {"nel3ab-lbp-base": "10.213.63.10"}, "volumes": {}, "journal": "",
}
essai_docker.ecrire_programmes(Path(sys.argv[1]), etat)
' "$faux")
export PATH="$faux:$PATH" NEL3AB_LBP_FAUX_ETAT="$faux/etat.json"
faux_docker() {  # faux_docker <expression python sur `etat`>
    python3 -c 'import json,sys; etat=json.load(open(sys.argv[1])); print(eval(sys.argv[2]))' \
        "$NEL3AB_LBP_FAUX_ETAT" "$1"
}

attendu() {  # attendu <code> <libellé> <commande...>
    local voulu="$1" libelle="$2"; shift 2
    local obtenu=0
    "$@" >"$racine/sortie" 2>&1 || obtenu=$?
    if [ "$obtenu" -ne "$voulu" ]; then
        echo "ÉCHEC: $libelle: code $obtenu au lieu de $voulu"
        sed 's/^/    /' "$racine/sortie" | tail -15
        echecs=$((echecs + 1))
    else
        echo "ok: $libelle"
    fi
}
vrai() {  # vrai <libellé> <test...>
    local libelle="$1"; shift
    if "$@"; then echo "ok: $libelle"; else echo "ÉCHEC: $libelle"; echecs=$((echecs + 1)); fi
}
code_ecrit() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["code"])' "$etat"; }
base_ecrite() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["base_lbp"])' "$etat"; }

etat_dir="$HOME/.local/state/nel3ab"
mkdir -p "$etat_dir/personal-saves/jeu-a" "$etat_dir/salles/1/.cache/mesa_shader_cache" \
    "$etat_dir/salles/1/Cache/Shaders" "$etat_dir/salles/1/GC/EUR/Card A" \
    "$etat_dir/test-switch2-AbCdEf" "$etat_dir/switch/0100aa/cache" \
    "$etat_dir/switch/0100aa/joueur-a/data" "$etat_dir/switch2/0400bb/cache" \
    "$etat_dir/deployments/20260101T000000Z" "$HOME/.config/nel3ab" \
    "$HOME/.local/share/nel3ab/switch/template/system" "$HOME/.local/share/nel3ab/nx2-lab"
head -c 200000 /dev/urandom > "$etat_dir/personal-saves/jeu-a/carte.gci"
head -c 50000 /dev/urandom > "$etat_dir/switch/0100aa/joueur-a/data/save.bin"
echo '{"pseudo":"test"}' > "$etat_dir/people.json"
echo '{}' > "$HOME/.config/nel3ab/switch.json"
echo gabarit > "$HOME/.local/share/nel3ab/switch/template/system/prod.keys.absent"
head -c 10000 /dev/urandom > "$etat_dir/salles/1/.cache/mesa_shader_cache/x"
# Le cache de Dolphin (ADR D60), et son jumeau : une carte mémoire de la même
# salle, qui doit rester copiée.
head -c 10000 /dev/urandom > "$etat_dir/salles/1/Cache/Shaders/Vulkan-specialized-ps-GALE01.cache"
head -c 10000 /dev/urandom > "$etat_dir/salles/1/Cache/GALE01.uidcache"
head -c 8000 /dev/urandom > "$etat_dir/salles/1/GC/EUR/Card A/01-GALE-SuperSmashBros0110290334.gci"
head -c 10000 /dev/urandom > "$etat_dir/test-switch2-AbCdEf/gros"
head -c 10000 /dev/urandom > "$etat_dir/switch/0100aa/cache/x"
head -c 10000 /dev/urandom > "$etat_dir/switch2/0400bb/cache/x"
head -c 10000 /dev/urandom > "$etat_dir/deployments/20260101T000000Z/nel3ab-worker"
echo garde > "$etat_dir/deployments/20260101T000000Z/manifest.json"
head -c 10000 /dev/urandom > "$HOME/.local/share/nel3ab/nx2-lab/hors-champ"
mkdir -p "$etat_dir/diagnostics/banc"
head -c 10000 /dev/urandom > "$etat_dir/diagnostics/banc/perf.data"
chmod 000 "$etat_dir/diagnostics/banc/perf.data"
# Les salles PlayStation: ce qui se refait est exclu, chaque sauvegarde reste.
ps3="$etat_dir/ps3/bles01951/neuve/home/.config/rpcs3"
ps2="$etat_dir/ps2/sles_549.45/neuve/pcsx2/PCSX2"
ps4="$etat_dir/ps4/cusa20499/neuve/xdg/shadPS4"
mkdir -p "$ps3/dev_hdd0/game/BLES01951/USRDIR" "$ps3/dev_flash/vsh/etc" \
    "$ps3/dev_hdd0/home/00000001/savedata/BLES01764-NARUTO_STORM3-" \
    "$ps2/cache" "$ps2/memcards" "$ps4/cache" "$ps4/home/1000/savedata/CUSA20499"
head -c 10000 /dev/urandom > "$ps3/dev_hdd0/game/BLES01951/USRDIR/data.cpk"
head -c 1000 /dev/urandom > "$ps3/dev_flash/vsh/etc/version.txt"
head -c 8000 /dev/urandom > "$ps3/dev_hdd0/home/00000001/savedata/BLES01764-NARUTO_STORM3-/STORM3.S"
head -c 10000 /dev/urandom > "$ps2/cache/x"
head -c 8000 /dev/urandom > "$ps2/memcards/Mcd001.ps2"
head -c 10000 /dev/urandom > "$ps4/cache/x"
head -c 8000 /dev/urandom > "$ps4/home/1000/savedata/CUSA20499/memory.dat"
# Le partage d'un titre PS3 entre ses salles (moteurs/rpcs3): son installation,
# ses caches et son verrou se refont; la sauvegarde de l'emplacement voisin reste.
partage="$etat_dir/ps3/bles01951/partage-rpcs3"
mkdir -p "$partage/game/BLES01951/USRDIR" "$partage/cache/BLES01951" "$partage/mesa_shader_cache/ab"
head -c 10000 /dev/urandom > "$partage/game/BLES01951/USRDIR/data.cpk"
head -c 10000 /dev/urandom > "$partage/cache/BLES01951/ppu.obj.gz"
head -c 10000 /dev/urandom > "$partage/mesa_shader_cache/ab/cd"
: > "$partage/ecrivain.lock"
# Ce que LittleBigPlanet 2 écrit pour une personne (5 décembre 2026): son dossier
# BCES00850_USER1 de dev_hdd0/game est copié, dans l'emplacement et dans l'archive
# d'une partie neuve (`history`). Les jumeaux, dans le même dev_hdd0/game:
# l'installation du jeu, le paquet que RPCS3 installe depuis le disque (NPEA00243) et
# un contenu, qui se refont; et les dossiers de personne restés dans le partage ou mis
# de côté par la salle, qui ne sont à personne.
lbp2="$etat_dir/ps3/bces00850"
for jeu in "$lbp2/joueur-a/home/.config/rpcs3/dev_hdd0/game" \
           "$lbp2/history/joueur-a-1796428800000000000/home/.config/rpcs3/dev_hdd0/game"; do
    mkdir -p "$jeu/BCES00850_USER1/USRDIR" "$jeu/BCES00850/USRDIR" "$jeu/NPEA00243/USRDIR" \
        "$jeu/BCES00850DLC0/USRDIR"
    head -c 300 /dev/urandom > "$jeu/BCES00850_USER1/PARAM.SFO"
    head -c 5000 /dev/urandom > "$jeu/BCES00850_USER1/USRDIR/littlefart3"
    head -c 10000 /dev/urandom > "$jeu/BCES00850/USRDIR/data.farc"
    head -c 10000 /dev/urandom > "$jeu/NPEA00243/USRDIR/voiceover.fsb"
    head -c 10000 /dev/urandom > "$jeu/BCES00850DLC0/USRDIR/costume.edat"
done
mkdir -p "$lbp2/partage-rpcs3/game/BCES00850_USER1/USRDIR" \
    "$lbp2/partage-rpcs3/mis-de-cote/20261205T000000-1796428800000000000/BCES00850_USER1/USRDIR"
# La copie privée d'une salle (5 décembre 2026 au soir): son reçu et les journaux de
# RPCS3 sous home/.cache de l'emplacement, et le registre des dossiers prêtés au
# partage. Tout se refait depuis les paquets du propriétaire: rien ne part au NAS.
mkdir -p "$lbp2/joueur-a/home/.cache/contenus-prives/journaux-contenus"
echo '{"format": 1}' > "$lbp2/joueur-a/home/.cache/contenus-prives/recu.json"
head -c 5000 /dev/urandom \
    > "$lbp2/joueur-a/home/.cache/contenus-prives/journaux-contenus/2026-12-05T18-00-00Z-x.log"
echo '{"format": 1}' > "$lbp2/partage-rpcs3/prets.json"
head -c 5000 /dev/urandom > "$lbp2/partage-rpcs3/game/BCES00850_USER1/USRDIR/bigfart1"
head -c 5000 /dev/urandom \
    > "$lbp2/partage-rpcs3/mis-de-cote/20261205T000000-1796428800000000000/BCES00850_USER1/USRDIR/bigfart1"
# La disposition C d'un LittleBigPlanet (5 décembre 2026 la nuit, ADR D77): le dossier
# du titre de l'emplacement fait de liens vers le partage, qui ne mènent nulle part hors
# du conteneur, la copie d'EBOOT.BIN, le PARAM.SFO que RPCS3 a réécrit, le output privé et
# son dl de 100 Mio, creux. Rien n'en part au NAS, pas même un lien; le dossier de la
# personne, à côté dans le même dev_hdd0/game, part.
c="$etat_dir/ps3/bces01663/joueur-c/home/.config/rpcs3/dev_hdd0/game"
mkdir -p "$c/BCES01663/USRDIR/output/dad_cache" "$c/BCES01663_USER1/USRDIR"
ln -s /partage-rpcs3/game/BCES01663/ICON0.PNG "$c/BCES01663/ICON0.PNG"
ln -s /partage-rpcs3/game/BCES01663/USRDIR/hash.dat "$c/BCES01663/USRDIR/hash.dat"
ln -s /partage-rpcs3/game/BCES01663/USRDIR/output/brg_patch.map \
    "$c/BCES01663/USRDIR/output/brg_patch.map"
head -c 300 /dev/urandom > "$c/BCES01663/PARAM.SFO"
head -c 10000 /dev/urandom > "$c/BCES01663/USRDIR/EBOOT.BIN"
truncate -s 100M "$c/BCES01663/USRDIR/output/dl"
head -c 5000 /dev/urandom > "$c/BCES01663_USER1/USRDIR/littlefart5"
# Le compte RPCN d'une partie LittleBigPlanet (7 décembre 2026): rpcn.yml porte le mot de
# passe dérivé le temps de la partie, et une salle tuée le laisse. Il ne part jamais, ni de
# l'emplacement ni d'une archive; config.yml, son voisin, part.
printf 'Version: 2\nPassword: "%s"\n' "$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')" \
    > "$etat_dir/ps3/bces01663/joueur-c/home/.config/rpcs3/rpcn.yml"
echo 'Video:' > "$etat_dir/ps3/bces01663/joueur-c/home/.config/rpcs3/config.yml"
cp "$etat_dir/ps3/bces01663/joueur-c/home/.config/rpcs3/rpcn.yml" \
    "$lbp2/history/joueur-a-1796428800000000000/home/.config/rpcs3/rpcn.yml"
# Les fichiers figés de l'atelier: les modèles et le correctif partent.
mkdir -p "$HOME/.local/share/nel3ab/lbp/modeles/BCES01663" "$HOME/.local/share/nel3ab/lbp/correctif"
echo '{"fichiers": {}}' > "$HOME/.local/share/nel3ab/lbp/modeles/BCES01663/manifeste.json"
head -c 6000 /dev/urandom > "$HOME/.local/share/nel3ab/lbp/correctif/imported_patch.yml"
# Le serveur LittleBigPlanet (décision 9, 7 décembre 2026): les fichiers vivants
# de PostgreSQL restent sur la machine; la copie pg_dump, le magasin des niveaux et
# les réglages de Refresh, ses voisins, partent.
lbp="$etat_dir/lbp"
mkdir -p "$lbp/postgres/pgdata/base/16384" "$lbp/sauvegarde" \
    "$lbp/niveaux/dry23r5/5d/df" "$lbp/refresh"
head -c 8192 /dev/urandom > "$lbp/postgres/pgdata/base/16384/2619"
echo 17 > "$lbp/postgres/pgdata/PG_VERSION"
{ printf 'PGDMP'; head -c 4000 /dev/urandom; } > "$lbp/sauvegarde/refresh-20261207T010000Z.dump"
head -c 6000 /dev/urandom > "$lbp/niveaux/dry23r5/5d/df/5ddf8aed22e965fc01baedf388254e01ec98b4f7"
echo '{"ReadOnlyMode": true}' > "$lbp/refresh/refreshGameServer.json"
# Un tube que personne n'écrit: le lire bloquerait la copie pour toujours.
mkfifo "$etat_dir/salles/1/rumble.fifo"

export NEL3AB_ABRI_DEPOT="$racine/nas/restic"
secret="$HOME/.config/nel3ab-abri/mot-de-passe"

# Refus 1: pas de mot de passe. L'issue est écrite quand même.
mkdir -p "$racine/nas"
attendu 20 "refuse sans mot de passe" timeout 60 "$script"
vrai "l'échec sans mot de passe est écrit dans l'état" [ "$(code_ecrit)" = 20 ]

# Refus 2: un mot de passe lisible par d'autres comptes.
mkdir -p "$(dirname "$secret")"
head -c 32 /dev/urandom | base64 > "$secret"
chmod 644 "$secret"
attendu 20 "refuse un mot de passe en 644" timeout 60 "$script"
chmod 600 "$secret"

# Refus 3: le parent du dépôt n'existe pas (NAS non monté).
NEL3AB_ABRI_DEPOT="$racine/nas-absent/restic" attendu 21 "refuse un dépôt sans parent" timeout 60 "$script"
vrai "aucun dépôt n'est créé à sa place" [ ! -e "$racine/nas-absent" ]

# La copie. Le délai attrape un tube lu par erreur.
attendu 0 "première copie" timeout 120 "$script"
vrai "la réussite est écrite dans l'état" [ "$(code_ecrit)" = 0 ]
export RESTIC_REPOSITORY="$NEL3AB_ABRI_DEPOT" RESTIC_PASSWORD_FILE="$secret"
premier=$(restic snapshots --json | python3 -c 'import json,sys; print(json.load(sys.stdin)[-1]["short_id"])')

restaure="$racine/restaure"
restic restore latest --target "$restaure" >/dev/null
r="$restaure$HOME"
for f in .local/state/nel3ab/personal-saves/jeu-a/carte.gci \
         .local/state/nel3ab/switch/0100aa/joueur-a/data/save.bin \
         ".local/state/nel3ab/salles/1/GC/EUR/Card A/01-GALE-SuperSmashBros0110290334.gci" \
         .local/state/nel3ab/people.json .config/nel3ab/switch.json \
         .local/state/nel3ab/deployments/20260101T000000Z/manifest.json \
         .local/state/nel3ab/ps3/bles01951/neuve/home/.config/rpcs3/dev_hdd0/home/00000001/savedata/BLES01764-NARUTO_STORM3-/STORM3.S \
         .local/state/nel3ab/ps2/sles_549.45/neuve/pcsx2/PCSX2/memcards/Mcd001.ps2 \
         .local/state/nel3ab/ps4/cusa20499/neuve/xdg/shadPS4/home/1000/savedata/CUSA20499/memory.dat \
         .local/state/nel3ab/ps3/bces00850/joueur-a/home/.config/rpcs3/dev_hdd0/game/BCES00850_USER1/PARAM.SFO \
         .local/state/nel3ab/ps3/bces00850/joueur-a/home/.config/rpcs3/dev_hdd0/game/BCES00850_USER1/USRDIR/littlefart3 \
         .local/state/nel3ab/ps3/bces00850/history/joueur-a-1796428800000000000/home/.config/rpcs3/dev_hdd0/game/BCES00850_USER1/USRDIR/littlefart3 \
         .local/state/nel3ab/ps3/bces01663/joueur-c/home/.config/rpcs3/dev_hdd0/game/BCES01663_USER1/USRDIR/littlefart5 \
         .local/state/nel3ab/lbp/sauvegarde/refresh-20261207T010000Z.dump \
         .local/state/nel3ab/lbp/niveaux/dry23r5/5d/df/5ddf8aed22e965fc01baedf388254e01ec98b4f7 \
         .local/state/nel3ab/lbp/refresh/refreshGameServer.json \
         .local/state/nel3ab/ps3/bces01663/joueur-c/home/.config/rpcs3/config.yml \
         .local/share/nel3ab/lbp/modeles/BCES01663/manifeste.json \
         .local/share/nel3ab/lbp/correctif/imported_patch.yml \
         .local/share/nel3ab/switch/template/system/prod.keys.absent; do
    vrai "restauré à l'identique: $f" cmp -s "$HOME/$f" "$r/$f"
done
vrai "unité arrêtée: la copie a demandé son état" grep -qxF "show nel3ab-lbp.service -p ActiveState --value" "$racine/systemctl-appels"
vrai "unité arrêtée: aucune copie de la base demandée" [ "$(faux_docker 'len(etat["appels"])')" = 0 ]
vrai "unité arrêtée: l'état le dit" [ "$(base_ecrite)" = "unité arrêtée" ]
for f in .local/state/nel3ab/salles/1/.cache/mesa_shader_cache/x \
         .local/state/nel3ab/salles/1/Cache/Shaders/Vulkan-specialized-ps-GALE01.cache \
         .local/state/nel3ab/salles/1/Cache/GALE01.uidcache \
         .local/state/nel3ab/test-switch2-AbCdEf/gros \
         .local/state/nel3ab/switch/0100aa/cache/x \
         .local/state/nel3ab/switch2/0400bb/cache/x \
         .local/state/nel3ab/deployments/20260101T000000Z/nel3ab-worker \
         .local/share/nel3ab/nx2-lab/hors-champ \
         .local/state/nel3ab/diagnostics/banc/perf.data \
         .local/state/nel3ab/ps3/bles01951/neuve/home/.config/rpcs3/dev_hdd0/game/BLES01951/USRDIR/data.cpk \
         .local/state/nel3ab/ps3/bles01951/neuve/home/.config/rpcs3/dev_flash/vsh/etc/version.txt \
         .local/state/nel3ab/ps2/sles_549.45/neuve/pcsx2/PCSX2/cache/x \
         .local/state/nel3ab/ps4/cusa20499/neuve/xdg/shadPS4/cache/x \
         .local/state/nel3ab/ps3/bles01951/partage-rpcs3/game/BLES01951/USRDIR/data.cpk \
         .local/state/nel3ab/ps3/bles01951/partage-rpcs3/cache/BLES01951/ppu.obj.gz \
         .local/state/nel3ab/ps3/bles01951/partage-rpcs3/ecrivain.lock \
         .local/state/nel3ab/ps3/bces00850/joueur-a/home/.config/rpcs3/dev_hdd0/game/BCES00850/USRDIR/data.farc \
         .local/state/nel3ab/ps3/bces00850/joueur-a/home/.config/rpcs3/dev_hdd0/game/NPEA00243/USRDIR/voiceover.fsb \
         .local/state/nel3ab/ps3/bces00850/joueur-a/home/.config/rpcs3/dev_hdd0/game/BCES00850DLC0/USRDIR/costume.edat \
         .local/state/nel3ab/ps3/bces00850/history/joueur-a-1796428800000000000/home/.config/rpcs3/dev_hdd0/game/BCES00850/USRDIR/data.farc \
         .local/state/nel3ab/ps3/bces00850/partage-rpcs3/game/BCES00850_USER1/USRDIR/bigfart1 \
         .local/state/nel3ab/ps3/bces00850/partage-rpcs3/prets.json \
         .local/state/nel3ab/ps3/bces00850/joueur-a/home/.cache/contenus-prives/recu.json \
         .local/state/nel3ab/ps3/bces00850/joueur-a/home/.cache/contenus-prives/journaux-contenus/2026-12-05T18-00-00Z-x.log \
         .local/state/nel3ab/ps3/bces00850/partage-rpcs3/mis-de-cote/20261205T000000-1796428800000000000/BCES00850_USER1/USRDIR/bigfart1 \
         .local/state/nel3ab/lbp/postgres/pgdata/base/16384/2619 \
         .local/state/nel3ab/lbp/postgres/pgdata/PG_VERSION \
         .local/state/nel3ab/ps3/bces01663/joueur-c/home/.config/rpcs3/rpcn.yml \
         .local/state/nel3ab/ps3/bces00850/history/joueur-a-1796428800000000000/home/.config/rpcs3/rpcn.yml; do
    vrai "exclu: $f" [ ! -e "$r/$f" ]
done
vrai "exclu en entier: le dossier vivant de PostgreSQL" [ ! -e "$r/.local/state/nel3ab/lbp/postgres" ]
for f in BCES01663/ICON0.PNG BCES01663/PARAM.SFO BCES01663/USRDIR/EBOOT.BIN \
         BCES01663/USRDIR/hash.dat BCES01663/USRDIR/output/brg_patch.map \
         BCES01663/USRDIR/output/dl; do
    l="$r/.local/state/nel3ab/ps3/bces01663/joueur-c/home/.config/rpcs3/dev_hdd0/game/$f"
    # `-e` suit un lien, et un lien restauré qui ne mène nulle part passerait pour absent.
    vrai "exclu, lien compris: disposition C $f" test ! -e "$l" -a ! -L "$l"
done
vrai "le tube est restauré comme un tube" [ -p "$r/.local/state/nel3ab/salles/1/rumble.fifo" ]

# Une deuxième version, puis la première doit rester lisible.
cp "$etat_dir/personal-saves/jeu-a/carte.gci" "$racine/ancienne.gci"
head -c 200000 /dev/urandom > "$etat_dir/personal-saves/jeu-a/carte.gci"
attendu 0 "deuxième copie" timeout 120 "$script"
restic restore "$premier" --target "$racine/avant" \
    --include "$HOME/.local/state/nel3ab/personal-saves" >/dev/null
vrai "la version précédente reste restaurable" \
    cmp -s "$racine/ancienne.gci" "$racine/avant$HOME/.local/state/nel3ab/personal-saves/jeu-a/carte.gci"

# La base LittleBigPlanet pendant que l'unité tourne (décision 9): une copie pg_dump
# demandée aux services avant le passage, sans rien arrêter, et emportée par lui.
echo active > "$racine/lbp-etat"
avant_base=$(ls "$lbp/sauvegarde")
attendu 0 "unité en marche: la copie de la base part avec le passage" timeout 120 "$script"
nouvelle=$(comm -13 <(echo "$avant_base") <(ls "$lbp/sauvegarde"))
vrai "une copie de la base de plus, au format de pg_dump" \
    bash -c "[ -n '$nouvelle' ] && [ \"\$(head -c 5 '$lbp/sauvegarde/$nouvelle')\" = PGDMP ]"
restic restore latest --target "$racine/avec-base" \
    --include "$HOME/.local/state/nel3ab/lbp/sauvegarde" >/dev/null
vrai "cette copie de la base est dans l'instantané du passage" \
    cmp -s "$lbp/sauvegarde/$nouvelle" "$racine/avec-base$lbp/sauvegarde/$nouvelle"
vrai "l'état dit la base copiée" [ "$(base_ecrite)" = "copiée" ]
vrai "rien n'a été arrêté ni lancé" \
    [ "$(faux_docker 'sum(a[1] in ("stop", "rm", "run", "restart") for a in etat["appels"])')" = 0 ]
# Le jumeau: pg_dump échoue. La copie NAS part quand même, et le passage finit sur 23.
python3 -c 'import json,sys; e=json.load(open(sys.argv[1])); e["copie"]="echec"; json.dump(e, open(sys.argv[1], "w"))' \
    "$NEL3AB_LBP_FAUX_ETAT"
instantanes() { restic snapshots --json | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))'; }
avant_instantanes=$(instantanes)
attendu 23 "une copie de la base ratée n'arrête pas la copie NAS" timeout 120 "$script"
vrai "un instantané de plus malgré l'échec" [ "$(instantanes)" = $((avant_instantanes + 1)) ]
vrai "l'état dit la base ratée, sur le code 23" bash -c "[ '$(base_ecrite)' = ratée ] && [ '$(code_ecrit)' = 23 ]"
vrai "aucune copie partielle de la base ne reste" [ -z "$(find "$lbp/sauvegarde" -name '*.partiel')" ]
echo inactive > "$racine/lbp-etat"

# Refus 4: une sauvegarde illisible fait échouer le passage (code 3 de
# restic), même si l'instantané est écrit. Un profileur illisible, lui, est
# exclu au-dessus et ne fait rien échouer.
head -c 100 /dev/urandom > "$etat_dir/personal-saves/jeu-a/illisible.gci"
chmod 000 "$etat_dir/personal-saves/jeu-a/illisible.gci"
attendu 3 "une sauvegarde illisible fait échouer le passage" timeout 120 "$script"
vrai "l'échec de lecture est écrit dans l'état" [ "$(code_ecrit)" = 3 ]
rm -f "$etat_dir/personal-saves/jeu-a/illisible.gci"

# Refus 5: un mauvais mot de passe n'ouvre pas le dépôt.
mauvais="$racine/mauvais"; head -c 32 /dev/urandom | base64 > "$mauvais"; chmod 600 "$mauvais"
attendu 1 "un mauvais mot de passe n'ouvre rien" env RESTIC_PASSWORD_FILE="$mauvais" restic snapshots
vrai "le mot de passe n'apparaît nulle part en clair dans le dépôt" \
    bash -c "! grep -rqF -- \"\$(cat '$secret')\" '$NEL3AB_ABRI_DEPOT'"
vrai "une sauvegarde n'apparaît nulle part en clair dans le dépôt" \
    bash -c "! grep -rqF -- 'pseudo' '$NEL3AB_ABRI_DEPOT'"

# Entretien complet: rétention et relecture de toutes les données.
NEL3AB_ABRI_ELAGUER=oui NEL3AB_ABRI_VERIFIER=oui NEL3AB_ABRI_PART=1/1 \
    attendu 0 "rétention et relecture d'un dépôt sain" timeout 300 "$script"

# Refus 6: un paquet abîmé doit faire échouer la relecture.
paquet=$(find "$NEL3AB_ABRI_DEPOT/data" -type f | head -1)
chmod u+w "$paquet"
printf 'abime' | dd of="$paquet" bs=1 seek=100 conv=notrunc status=none
NEL3AB_ABRI_VERIFIER=oui NEL3AB_ABRI_PART=1/1 \
    attendu 1 "la relecture voit un paquet abîmé" timeout 300 "$script"
vrai "l'échec de relecture est écrit dans l'état" [ "$(code_ecrit)" = 1 ]

if [ "$echecs" -ne 0 ]; then echo "$echecs échec(s)"; exit 1; fi
echo "la copie chiffrée se restaure, exclut les caches et refuse ce qu'elle doit refuser"
