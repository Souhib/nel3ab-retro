#!/usr/bin/env bash
# Copie chiffrée des sauvegardes de jeu hors de la machine, sur le NAS.
#
# Jusqu'au 21 novembre 2026, les progressions des joueurs n'existaient qu'en un
# seul exemplaire, sur le disque de lgf. Un disque mort emportait tout.
#
# POURQUOI restic. Le partage du NAS s'appelle « Public »: une copie lisible y
# serait lisible par toute la maison. restic chiffre tout ce qu'il écrit, ne
# recopie pas un fichier déjà envoyé (les neuf gigaoctets des emplacements
# Switch se partagent l'essentiel de leurs fichiers système), et sait relire
# ses propres données pour prouver qu'elles se restaurent (`restic check
# --read-data-subset`). Un tar chiffré par gpg aurait été restaurable sans
# outil particulier, mais il aurait recopié neuf gigaoctets à chaque passage.
#
# Un enregistrement de profileur (`perf.data`) n'est pas une sauvegarde, et
# certains appartiennent à root: le premier passage réel, le 21 novembre, a
# échoué sur l'un d'eux après avoir pourtant écrit son instantané.
#
# CE QUI EST COPIÉ: les sauvegardes (`~/.local/state/nel3ab`), la configuration
# (`~/.config/nel3ab`), le gabarit Switch et l'état Switch 2. CE QUI NE L'EST PAS:
# les caches de shaders (dont le `Cache/` de Dolphin dans chaque salle, gardé
# depuis le 28 novembre 2026, ADR D60), les dossiers d'essai `test-switch2-*`,
# les binaires des déploiements, et les ROM elles-mêmes (76 Go, qui se
# récupèrent à leur source). Pour les salles PlayStation (2 décembre 2026):
# le partage d'un titre PS3 entre ses salles (`<titre>/partage-rpcs3`:
# l'installation que le jeu fait, 4,7 Go pour Naruto, la compilation de RPCS3 et
# le cache de Mesa, refaits par la première partie), l'installation et le
# firmware que gardent encore les emplacements PS3 d'avant ce partage
# (dev_hdd0/game, dev_flash, 195 Mo), et les caches de PCSX2 et de shadPS4.
# Leurs sauvegardes restent copiées: dev_hdd0/home pour la PS3, les cartes
# mémoire pour la PS2, xdg/shadPS4/home pour la PS4.
#
# Depuis le 5 décembre 2026, dev_hdd0/game d'un emplacement PS3 n'est plus exclu
# en entier: ce qu'il contient l'est, sauf les dossiers qu'un jeu écrit pour une
# personne, `<titre>_USER*` (BCES00850_USER1 pour LittleBigPlanet 2), qui portent
# sa progression (moteurs/rpcs3, DOSSIER_D_UN_JOUEUR). restic annule l'exclusion
# d'un chemin par un motif en « ! » placé après, mais jamais celle d'un dossier
# parent: c'est pourquoi le motif vise `game/*` et pas `game`. Ceux qui restent ou
# sont mis de côté dans le partage ne sont à personne, et `**/partage-rpcs3` les
# exclut.
#
# Le serveur LittleBigPlanet (7 décembre 2026, décision 9 du propriétaire): les
# fichiers vivants de PostgreSQL (`lbp/postgres`) ne partent pas, parce qu'une
# base copiée en marche peut ne pas repartir; la copie `pg_dump` que l'unité
# écrit à chaque arrêt (`lbp/sauvegarde`) part, avec le magasin des niveaux
# (`lbp/niveaux`, 1,7 Go qu'il faudrait sinon retélécharger) et le reste de
# `lbp/`. Le motif vise le seul dossier `postgres`, pas `lbp/`: ses voisins
# restent copiés (moteurs/rpcs3/lbp/services.py).
#
# Tant que l'unité `nel3ab-lbp` tourne, la copie de la base du dernier arrêt
# peut avoir des semaines: avant chaque passage, ce script demande donc aux
# services une copie `pg_dump` sans rien arrêter (`services.py sauvegarder`, les
# contrôles et la rétention de l'arrêt), qui part avec ce passage. Son échec
# n'arrête pas la copie NAS: les sauvegardes des joueurs partent quand même, et
# le passage finit sur 23, que l'état nomme (`base_lbp`). Unité arrêtée ou
# absente: rien n'est demandé, la copie du dernier arrêt suffit.
#
# Les fichiers figés de l'atelier LittleBigPlanet (`~/.local/share/nel3ab/lbp`:
# le binaire de RPCN, le correctif de production et les profils modèles) sont
# copiés: les refaire demande les sources du labo. Aucun `rpcn.yml` ne part:
# l'adaptateur y écrit le mot de passe dérivé d'une personne le temps d'une
# partie. Une salle tuée le laisse dans l'emplacement, ou dans l'archive qu'une
# « partie neuve » en fait sous history/, jusqu'au départ suivant de la même
# personne à ce jeu. Le compte lui-même est dans `~/.config/nel3ab/lbp/comptes`,
# copié.
#
# Les tubes nommés (`*.fifo`) sont enregistrés comme des tubes, sans être lus:
# un lecteur qui en ouvre un reste bloqué tant que personne n'écrit dedans.
#
# Variables, toutes remplaçables pour les tests (`just abri-test`):
#   NEL3AB_ABRI_DEPOT       le dépôt restic
#   NEL3AB_ABRI_SECRET      le fichier du mot de passe, lisible de son seul
#                           propriétaire
#   NEL3AB_ABRI_SOURCES     les dossiers copiés, séparés par « : »
#   NEL3AB_ABRI_ELAGUER     « oui » pour appliquer la rétention après la copie
#   NEL3AB_ABRI_VERIFIER    « oui » pour relire une part des données envoyées
#   NEL3AB_ABRI_PART        la part relue par la vérification, 1/16 par défaut
#   NEL3AB_ABRI_ETAT        le fichier où le dernier passage écrit son issue
#
# Codes de sortie: ceux de restic (1 erreur, 3 fichier illisible) passent tels
# quels; ce script rend 20 pour un mot de passe absent ou trop ouvert, 21 pour
# un NAS absent, 22 pour des sources toutes absentes, 23 pour une copie faite
# alors que celle de la base LittleBigPlanet a échoué. Ils ne recouvrent pas
# ceux de restic: le 21 novembre, un 3 du script et un 3 de restic se
# confondaient dans le journal.
set -euo pipefail

depot="${NEL3AB_ABRI_DEPOT:-/mnt/nas/nel3ab-abri/restic}"
secret="${NEL3AB_ABRI_SECRET:-$HOME/.config/nel3ab-abri/mot-de-passe}"
sources="${NEL3AB_ABRI_SOURCES:-$HOME/.local/state/nel3ab:$HOME/.config/nel3ab:$HOME/.local/share/nel3ab/switch/template:$HOME/.local/share/nel3ab/switch2:$HOME/.local/share/nel3ab/lbp}"
# La racine du dépôt de ce script: `python3 -m moteurs.rpcs3.lbp.services` s'y lance.
depot_code="$(cd "$(dirname "$0")/.." && pwd)"

etat="${NEL3AB_ABRI_ETAT:-$HOME/.local/state/nel3ab-abri/etat.json}"

# Une copie qui échoue en silence pendant des semaines ne protège rien. Chaque
# passage écrit donc son issue, réussie ou non, là où le salon peut la lire.
debut=$(date -u +%FT%TZ)
# La copie de la base LittleBigPlanet demandée avant le passage: « non demandée »
# tant que le script n'y est pas arrivé, « unité arrêtée », « copiée » ou « ratée ».
base_lbp="non demandée"
issue() {
    local code=$?
    mkdir -p "$(dirname "$etat")"
    printf '{"debut":"%s","fin":"%s","code":%d,"base_lbp":"%s"}\n' \
        "$debut" "$(date -u +%FT%TZ)" "$code" "$base_lbp" > "$etat.tmp"
    mv "$etat.tmp" "$etat"
}
trap issue EXIT

# Un mot de passe que d'autres comptes peuvent lire ne protège plus la copie:
# mieux vaut refuser de partir que chiffrer avec une clé publique.
if [ ! -f "$secret" ]; then
    echo "abri: mot de passe absent: $secret" >&2
    exit 20
fi
if [ "$(stat -c %a "$secret")" != 600 ]; then
    echo "abri: $secret doit être en 600, il est en $(stat -c %a "$secret")" >&2
    exit 20
fi

export RESTIC_REPOSITORY="$depot"
export RESTIC_PASSWORD_FILE="$secret"

# Le NAS est monté à la demande (autofs). Un point de montage absent ne doit
# pas faire écrire le dépôt sur le disque local, qui est justement celui qu'on
# protège: on exige que le parent du dépôt existe déjà.
if [ ! -d "$(dirname "$depot")" ]; then
    echo "abri: le dossier parent du dépôt n'existe pas: $(dirname "$depot")" >&2
    exit 21
fi
if [ ! -f "$depot/config" ]; then
    restic init --repository-version 2
fi

IFS=: read -r -a dossiers <<< "$sources"
presents=()
for dossier in "${dossiers[@]}"; do
    [ -e "$dossier" ] && presents+=("$dossier")
done
if [ "${#presents[@]}" -eq 0 ]; then
    echo "abri: aucune source présente dans $sources" >&2
    exit 22
fi

# L'état lu comme systemd le dit, le mot entier: `is-active` rend 3 aussi bien
# pour « inactive » que pour « activating » (CLAUDE.md, règle 4).
if [ "$(systemctl show nel3ab-lbp.service -p ActiveState --value)" = active ]; then
    if (cd "$depot_code" && /usr/bin/python3 -B -m moteurs.rpcs3.lbp.services sauvegarder); then
        base_lbp="copiée"
    else
        base_lbp="ratée"
        echo "abri: la copie de la base LittleBigPlanet a échoué; la copie NAS part quand même" >&2
    fi
else
    base_lbp="unité arrêtée"
fi

restic --retry-lock 30m backup --one-file-system --tag nel3ab --host lgf \
    --exclude '**/.cache' \
    --exclude '**/mesa_shader_cache' \
    --exclude '**/radv_builtin_shaders' \
    --exclude '**/perf.data*' \
    --exclude "$HOME/.local/state/nel3ab/test-switch2-*" \
    --exclude "$HOME/.local/state/nel3ab/switch/*/cache" \
    --exclude "$HOME/.local/state/nel3ab/switch/*/mesa" \
    --exclude "$HOME/.local/state/nel3ab/switch2/*/cache" \
    --exclude "$HOME/.local/state/nel3ab/salles/*/Cache" \
    --exclude '**/home/.config/rpcs3/dev_hdd0/game/*' \
    --exclude '!**/home/.config/rpcs3/dev_hdd0/game/[A-Z][A-Z][A-Z][A-Z][0-9][0-9][0-9][0-9][0-9]_USER*' \
    --exclude '**/home/.config/rpcs3/dev_flash' \
    --exclude '**/home/.config/rpcs3/dev_flash.copie' \
    --exclude '**/partage-rpcs3' \
    --exclude '**/pcsx2/PCSX2/cache' \
    --exclude '**/xdg/shadPS4/cache' \
    --exclude "$HOME/.local/state/nel3ab/deployments/*/nel3ab-worker" \
    --exclude "$HOME/.local/state/nel3ab/lbp/postgres" \
    --exclude '**/rpcn.yml' \
    "${presents[@]}"

# La rétention: deux jours heure par heure, un mois jour par jour, trois mois
# semaine par semaine, deux ans mois par mois. Une partie abîmée le samedi et
# remarquée le mardi doit encore avoir sa version du vendredi.
if [ "${NEL3AB_ABRI_ELAGUER:-non}" = oui ]; then
    restic --retry-lock 30m forget --tag nel3ab --host lgf --prune \
        --keep-hourly 48 --keep-daily 31 --keep-weekly 13 --keep-monthly 24
fi
# Relire une part des données envoyées, pas seulement l'index: un dépôt dont
# l'index est sain peut encore porter des paquets illisibles.
if [ "${NEL3AB_ABRI_VERIFIER:-non}" = oui ]; then
    restic --retry-lock 30m check --read-data-subset="${NEL3AB_ABRI_PART:-1/16}"
fi
if [ "$base_lbp" = ratée ]; then
    exit 23
fi
