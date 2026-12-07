#!/usr/bin/env bash
# Les fichiers de `deploy/` sont-ils ceux que la machine a installés ? Rend 0
# si oui, 1 sinon, et nomme chaque écart.
#
# C'est la première boucle de `deploy-check` (justfile), sortie ici le
# 7 décembre 2026 pour être éprouvée avec ses unités optionnelles
# (deploy/unites-optionnelles): `NEL3AB_RACINE_ESSAI` remplace la racine `/`
# des copies installées, et rien d'autre (control/tests/test_unites_optionnelles.py).
#
# Pour chaque fichier du dépôt:
# - installé: il doit être identique, optionnel ou non;
# - absent et optionnel: il est dit, sans rougir;
# - absent et ordinaire: rouge, comme depuis le 13 septembre 2026.
# Un nom de la liste des optionnelles sans fichier dans `deploy/` est rouge: une
# liste qui garde un nom retiré cacherait le jour où il reviendrait autrement.
#
# Lancé depuis la racine du dépôt, par son propriétaire, sans sudo sauf pour
# lire une règle sudo, lisible de root seul.
set -uo pipefail
cd "$(dirname "$0")/.."
racine="${NEL3AB_RACINE_ESSAI:-}"
faux=0

optionnelles=$(sed -e 's/#.*//' -e 's/[[:space:]]//g' deploy/unites-optionnelles | grep -v '^$' || true)
for nom in $optionnelles; do
    if [ ! -e "deploy/$nom" ]; then
        echo "  optionnelle sans fichier au dépôt: $nom"; faux=1
    fi
done
est_optionnelle() {
    [ -n "$optionnelles" ] && grep -qxF -- "$1" <<< "$optionnelles"
}

for unit in deploy/*.service deploy/*.timer deploy/Caddyfile deploy/*.sudoers; do
    case "$unit" in
        *.service|*.timer) installe="$racine/etc/systemd/system/$(basename "$unit")" ;;
        *Caddyfile) installe="$racine/etc/caddy/Caddyfile" ;;
        *.sudoers) installe="$racine/etc/sudoers.d/$(basename "$unit" .sudoers)" ;;
    esac
    if [ ! -e "$installe" ]; then
        if est_optionnelle "$(basename "$unit")"; then
            echo "  optionnelle, pas installée: $(basename "$unit")"
        else
            echo "  absente de la machine: $(basename "$unit")"; faux=1
        fi
        continue
    fi
    # Une règle sudo est lisible de root seul, par construction. La lire
    # avec sudo plutôt que la déclarer non vérifiable: un contrôle qui passe
    # sans rien regarder est pire que pas de contrôle du tout.
    if [ -r "$installe" ]; then
        ecart=$(diff "$unit" "$installe" || true)
    elif sudo -n cat "$installe" >/dev/null 2>&1; then
        ecart=$(sudo -n cat "$installe" | diff "$unit" - || true)
    else
        echo "  illisible sans droits: $(basename "$unit")"; faux=1; continue
    fi
    if [ -n "$ecart" ]; then
        echo "  diverge: $(basename "$unit")"
        echo "$ecart" | sed 's/^/      /'
        faux=1
    fi
done
exit "$faux"
