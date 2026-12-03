"""Un faux `journalctl -k -f -o json`, strict comme le vrai sur ce que la boîte noire demande.

Lancé comme programme, jamais importé par le service. Il lit son journal dans le
fichier JSONL de `FAUX_JOURNAL` (des entrées réelles de `journalctl -o json`), et
le suit comme le vrai suit le journal du système: chaque entrée ajoutée sort sur
sa ligne, tout de suite. Ce qu'il copie du vrai, vérifié sur lgf le 3 décembre 2026:

- sans `-n`, `-f` rend d'abord les dix dernières entrées; avec `-n 0`, aucune;
- `--after-cursor=C` rend toutes les entrées après C, `-n` ou pas, et un curseur
  inconnu le fait sortir sur 1 avec « Failed to seek to cursor: Invalid argument »;
- `-k` ne rend que les entrées du noyau (`_TRANSPORT=kernel`);
- une option qu'il ne connaît pas le fait sortir sur 1.

Il écrit dans `FAUX_RELAIS` combien d'entrées il a rendues, après chaque envoi:
un essai attend ce compte au lieu de dormir.
"""

import json
import os
import sys
import time
from pathlib import Path

CONNUES = ("-k", "-f", "-o", "json", "--no-pager")


def refuser(message: str) -> None:
    sys.stderr.write(message + "\n")
    sys.stderr.flush()
    sys.exit(1)


def principal() -> None:
    arguments = sys.argv[1:]
    if tuple(arguments[: len(CONNUES)]) != CONNUES:
        refuser(f"journalctl: unrecognized arguments {arguments!r}")
    reste = arguments[len(CONNUES) :]
    curseur = None
    garder = 10
    if reste == ["-n", "0"]:
        garder = 0
    elif len(reste) == 1 and reste[0].startswith("--after-cursor="):
        curseur = reste[0].split("=", 1)[1]
    elif reste:
        refuser(f"journalctl: unrecognized option '{reste[0]}'")
    journal = Path(os.environ["FAUX_JOURNAL"])
    relais = Path(os.environ["FAUX_RELAIS"])
    position = 0
    rendues = 0

    def nouvelles() -> list[dict]:
        nonlocal position
        with journal.open("rb") as fichier:
            fichier.seek(position)
            morceau = fichier.read()
        complet = morceau[: morceau.rfind(b"\n") + 1]
        position += len(complet)
        entrees = [json.loads(ligne) for ligne in complet.splitlines() if ligne.strip()]
        return [un for un in entrees if un.get("_TRANSPORT") == "kernel"]

    def rendre(entrees: list[dict]) -> None:
        nonlocal rendues
        for entree in entrees:
            sys.stdout.write(json.dumps(entree, ensure_ascii=False) + "\n")
        sys.stdout.flush()
        rendues += len(entrees)
        relais.write_text(str(rendues))

    historique = nouvelles()
    if curseur is not None:
        rangs = [rang for rang, un in enumerate(historique) if un.get("__CURSOR") == curseur]
        if not rangs:
            refuser("Failed to seek to cursor: Invalid argument")
        rendre(historique[rangs[0] + 1 :])
    else:
        rendre(historique[len(historique) - garder :] if garder else [])
    while True:
        time.sleep(0.01)
        arrivees = nouvelles()
        if arrivees:
            rendre(arrivees)


if __name__ == "__main__":
    principal()
