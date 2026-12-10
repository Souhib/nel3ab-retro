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
