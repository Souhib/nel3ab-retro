#!/usr/bin/env bash
# Met en service ce que le dépôt décrit: les unités, la porte Caddy, les
# anciennes portes `.ts.net`, puis vérifie.
#
#   sudo bash deploy/mettre-en-service.sh
#
# Depuis le dossier de production (`/home/souhib/nel3ab-retro`), sur `main`.
#
# Ce qu'il coupe: le salon redémarre (une partie en cours garde son image, son
# son et sa manette, et perd les noms quelques secondes), et Caddy redémarre
# (moins d'une seconde: il n'a pas de rechargement, voir son unité). Aucune
# salle n'est arrêtée.
#
# Ce qu'il refuse: un Caddyfile que `caddy validate` rejette, avant d'avoir
# rien copié. L'ancien Caddyfile est gardé à côté, daté.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "à lancer avec sudo" >&2
    exit 2
fi
cd "$(dirname "$0")/.."
proprietaire=$(stat -c %U .)
jour=$(date -u +%Y%m%dT%H%M%SZ)

echo "1. Le Caddyfile du dépôt se valide"
(
    set -a
    # shellcheck disable=SC1091
    . "/home/$proprietaire/.config/nel3ab/cloudflare.env"
    set +a
    caddy validate --config deploy/Caddyfile >/dev/null
)

echo "2. Unités et Caddyfile installés"
cp /etc/caddy/Caddyfile "/etc/caddy/Caddyfile.avant-$jour"
install -m 644 deploy/Caddyfile /etc/caddy/Caddyfile
install -m 644 deploy/nel3ab-control.service /etc/systemd/system/nel3ab-control.service
# L'unité des salles: une salle déjà ouverte garde l'ancienne jusqu'à sa
# fermeture, la suivante démarre avec celle-ci (dossier et réglage Xbox 360
# depuis le 21 novembre 2026).
install -m 644 deploy/nel3ab-worker@.service /etc/systemd/system/nel3ab-worker@.service
install -m 644 deploy/nel3ab-sante.{service,timer} /etc/systemd/system/
systemctl daemon-reload

echo "3. Le salon s'importe avec l'interpréteur que systemd va lancer"
# Avant tout redémarrage: le 21 novembre 2026, un environnement Python d'un
# autre projet, sans la dépendance du matin, a fait échouer dix-huit
# démarrages du salon. Refusé ici, rien n'est redémarré.
sudo -u "$proprietaire" bash deploy/salon-importable.sh

echo "4. Salon, boîte noire et Caddy redémarrés"
systemctl restart nel3ab-control nel3ab-boite-noire nel3ab-caddy
systemctl enable --now nel3ab-sante.timer

echo "5. Les anciennes portes .ts.net renvoient vers nel3ab.app"
tailscale serve --https=8443 off >/dev/null 2>&1 || true
tailscale serve --https=8444 off >/dev/null 2>&1 || true
tailscale serve --bg --https=8443 http://127.0.0.1:8098 >/dev/null
tailscale serve --bg --https=8444 http://127.0.0.1:8097 >/dev/null

echo "6. Ce qui répond"
for essai in 1 2 3 4 5 6 7 8 9 10; do
    curl -fs -o /dev/null http://127.0.0.1:8200/importer && break
    sleep 1
done
for chemin in / /importer /profil /api/imports/droits; do
    printf '   salon %-22s %s\n' "$chemin" "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:8200$chemin")"
done
# Par la vraie porte de tailscaled, avec le nom qu'il relaie: un essai direct
# sur 127.0.0.1 passait le 21 novembre 2026 pendant que la porte rendait une
# page vide.
sudo -u "$proprietaire" bash deploy/anciennes-portes.sh || true

echo "7. Le dépôt et la machine disent la même chose"
sudo -u "$proprietaire" env PATH="/home/$proprietaire/.cargo/bin:$PATH" just deploy-check
