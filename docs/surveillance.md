# Surveillance de Nel3ab

`nel3ab-sante.timer` lance les contrôles chaque minute sur lgf. Ils continuent
quand toutes les salles sont fermées. Ils écrivent leur dernier relevé dans
`/var/lib/nel3ab-sante/etat.json` et journalisent une alerte au deuxième échec
consécutif d'un contrôle. Le retour à la normale est consigné dès qu'il est vu.

| Contrôle | Ce qu'il vérifie |
| --- | --- |
| Catalogue local et HTTPS | Le salon répond avec une liste non vide. Comparer les deux valeurs permet de cibler le salon ou le trajet par DNS, TLS et Caddy. |
| Salles | L'API répond et une salle annoncée ouverte joint son worker. Une salle fermée peut rester fermée. |
| Disques des ROM et des sauvegardes | L'espace disponible dépasse 32 Gio et le système de fichiers dispose encore d'entrées libres. Le plus gros jeu installé le 10 décembre occupait 25,6 Go. |
| Boîte noire | Un fichier de relevés a été écrit dans les trois dernières minutes. Elle écrit normalement chaque minute au repos. |
| Copie NAS | Le dernier reçu est réussi et date de moins de 2 h 10. Le code 23 indique que la copie des sauvegardes a réussi et que celle de la base LittleBigPlanet a échoué. |

```bash
systemctl list-timers nel3ab-sante.timer
cat /var/lib/nel3ab-sante/etat.json
journalctl -u nel3ab-sante.service -p warning
journalctl -u nel3ab-sante.service --since today
```

La sonde HTTPS part de lgf par le domaine utilisé dans le tailnet. Une panne
qui éteint lgf ou coupe son accès aux autres appareils demande un observateur
sur un autre hôte. Les alertes actuelles vont dans le journal local. Aucun jeu
n'est lancé par la sonde. Les mesures en partie et les traces pour enquêter
sur un gel restent dans la boîte noire. [Architecture](adr/0001-architecture.md)

## Ralentissements par place

Depuis le changement du 23 décembre 2026, la boîte noire ajoute
une ligne par mesure difficile en cours de jeu. Pour lire ces lignes sur lgf
après mise en service, choisir le jour à l'heure de Paris.

```bash
jour=$(TZ=Europe/Paris date +%F)
jq -c 'select(.quoi == "ralentissement")' \
  "$HOME/.local/state/nel3ab/boite-noire/releves/$jour.jsonl"
```

Chaque ligne donne la salle, la place et la fin de la fenêtre côté salon.
Les pages cachées, même pendant une partie de la fenêtre, les bancs et les
chargements reconnus par la boîte noire sont exclus. Un trou de 250 ms,
des commandes lentes au 95e centile ou moins de 90 % de la cadence que
permettent le jeu et l'écran suffisent. Plusieurs indices peuvent coexister.

- Comparer `arrivees_ms`, `attente_ms` et `affichage_ms`. Le premier mesure
  les arrivées de cette fenêtre, le deuxième l'attente encore en cours et
  le troisième le plus long arrêt de l'image affichée.
- Si `navigateur_ms` est élevé, le navigateur lui-même a tardé à rafraîchir
  l'écran. `commandes_p95_ms` donne le délai aller-retour sous lequel passent
  95 % des commandes mesurées. `demi` indique le flux léger.
- `liaison.pics` conserve le maximum de chaque compteur de la connexion
  qui a envoyé le plus d'octets entre deux relevés. Ce peut être une autre
  connexion que la vidéo. Les pics peuvent venir de tours différents.
  `liaison.trajets` décrit les trajets Tailscale observés pendant la fenêtre.
  En cas d'attribution ambiguë à une place, le tour est écarté. Une mesure
  absente reste inconnue. Aucun compte ni adresse ne figure sur cette ligne.
- Comparer les places et les pics d'attente du conteneur dans
  `pics_attente_salle_ms`. Une attente en entrée-sortie peut aussi venir
  d'une page mémoire déplacée. Pour vérifier le débit de la capture et les
  événements communs aux joueurs, lire aussi `just chronologie`.

Dans Mario Kart, un jeu qui réclame deux manettes peut continuer à envoyer
la même image à 60 images/s. Le journal du conteneur Switch indique
`neutral_seats` quand le superviseur rebranche une manette au repos.
Vérifier ensuite `Hid RefreshSeats` et la fin des demandes répétées
`ControllerApplet`. Le joueur restant peut avoir à valider « Resume ».
