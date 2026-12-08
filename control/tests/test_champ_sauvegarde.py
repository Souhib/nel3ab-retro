"""Le champ « sauvegarde » que le salon écrit, tenu par les vecteurs du worker.

`core/crates/protocol/save-field-vectors.json` (contrats.md §2.6) lie les deux
langues sans lancer de processus: le worker lit chaque texte, le salon écrit
chacun. Ici, le côté du salon:

- le choix construit à partir de (`code`, `numero`) écrit `texte`, et chaque
  combinaison refusée lève;
- `launch_prepared` envoie à un faux port de contrôle EXACTEMENT chaque
  `lignes[*].texte`, et rien pour une ligne refusée;
- `OrdreOuverture.texte()` rend exactement chaque `ordres[*].texte`, et un
  ordre refusé ne se construit pas.
"""

import json
from pathlib import Path

import anyio
import pytest
from anyio.abc import SocketAttribute, SocketStream

from nel3ab_control.choix import Choix
from nel3ab_control.session_salle import OrdreOuverture
from nel3ab_control.worker import launch_prepared

RACINE = Path(__file__).resolve().parents[2]
VECTEURS = json.loads(
    (RACINE / "core/crates/protocol/save-field-vectors.json").read_text(encoding="utf-8")
)
ACCEPTES = VECTEURS["champs"]["acceptes"]
REFUSES = VECTEURS["champs"]["refuses"]
COMBINAISONS = VECTEURS["champs"]["combinaisons_refusees"]
LIGNES = VECTEURS["lignes"]
LIGNES_REFUSEES = VECTEURS["lignes_refusees"]
ORDRES = VECTEURS["ordres"]
ORDRES_REFUSES = VECTEURS["ordres_refuses"]


def test_les_vecteurs_ne_sont_pas_vides() -> None:
    """Une boucle sur une liste vide passe sans rien vérifier."""
    assert len(ACCEPTES) >= 9
    assert len(REFUSES) >= 30
    assert len(COMBINAISONS) >= 9
    assert len(LIGNES) >= 3 and len(LIGNES_REFUSEES) >= 1
    assert len(ORDRES) >= 2 and len(ORDRES_REFUSES) >= 2


@pytest.mark.parametrize("champ", ACCEPTES, ids=lambda champ: champ["texte"])
def test_chaque_choix_accepte_s_ecrit_en_son_texte(champ: dict) -> None:
    assert Choix(champ["code"], champ["numero"]).texte() == champ["texte"]


@pytest.mark.parametrize("combinaison", COMBINAISONS, ids=lambda c: f"{c['code']}-{c['numero']!r}")
def test_chaque_combinaison_refusee_leve(combinaison: dict) -> None:
    """(1, 1), (0, 0), (2, 100), (0, rien), (3, 1), un booléen: aucun ne s'écrit."""
    with pytest.raises(ValueError, match=r"hors de 1 à 99|ne porte pas|inconnu"):
        Choix(combinaison["code"], combinaison["numero"])


def test_aucun_choix_ne_s_ecrit_comme_un_texte_refuse() -> None:
    """Le jumeau des textes refusés: aucun choix constructible ne les écrit, ni
    `02`, ni `2-1`, ni `+2`. Chaque valeur n'a qu'une écriture."""
    ecrits = {
        Choix(code, None if code == 1 else numero).texte()
        for code in (0, 1, 2)
        for numero in range(1, 100)
    }
    assert {champ["texte"] for champ in ACCEPTES} <= ecrits
    assert ecrits.isdisjoint(REFUSES)
    assert len(ecrits) == 1 + 2 * 99


async def entendu(appel: dict) -> tuple[bool, list[bytes]]:
    """Ce qu'un vrai port de contrôle entend de `launch_prepared`, jusqu'à la fin de ligne."""
    lignes: list[bytes] = []

    async def port(stream: SocketStream) -> None:
        async with stream:
            recu = b""
            while not recu.endswith(b"\n"):
                morceau = await stream.receive(4096)
                if not morceau:
                    break
                recu += morceau
            lignes.append(recu)
            await stream.send(b"ok\n")

    async with await anyio.create_tcp_listener(local_host="127.0.0.1", local_port=0) as serveur:
        numero = serveur.extra(SocketAttribute.local_address)[1]  # noqa: S610
        async with anyio.create_task_group() as groupe:
            groupe.start_soon(serveur.serve, port)
            await anyio.sleep(0.05)
            dit = await launch_prepared(f"127.0.0.1:{numero}", **appel)
            await anyio.sleep(0.05)
            groupe.cancel_scope.cancel()
    return dit, lignes


@pytest.mark.parametrize("ligne", LIGNES, ids=lambda ligne: ligne["note"])
async def test_launch_prepared_envoie_exactement_chaque_ligne(ligne: dict) -> None:
    """La plus longue ligne légale (869 octets) comprise: le salon ne la coupe pas."""
    dit, entendues = await entendu(
        {
            "seat": ligne["place"],
            "claim": ligne["recu"],
            "game": 0,
            "save": Choix(ligne["code"], ligne["numero"]),
            "pads": ligne["manettes"],
            "expected": ligne["attendus"],
            "person": ligne["personne"],
            "key": ligne["cle"],
        }
    )
    assert dit is True
    assert entendues == [ligne["texte"].encode()]


@pytest.mark.parametrize("ligne", LIGNES_REFUSEES, ids=lambda ligne: ligne["pourquoi"])
async def test_une_ligne_refusee_ne_part_pas(ligne: dict) -> None:
    """Un numéro sans personne: le worker refuserait la ligne, le salon ne l'envoie
    pas. Les champs viennent du texte du vecteur lui-même."""
    mots = ligne["texte"].split()
    assert mots[0] == "launch" and mots[-1] == "-", "précondition: une ligne sans personne"
    code, _, numero = mots[4].partition("-")
    appel = {
        "seat": int(mots[1]),
        "claim": mots[2],
        "game": int(mots[3]),
        "save": Choix(int(code), int(numero)),
        "pads": [int(p) for p in mots[5:9]],
        "expected": mots[9:13],
        "person": "",
        "key": None,
    }
    assert await entendu(appel) == (False, [])
    # Le jumeau: la même ligne, avec une personne, part.
    dit, entendues = await entendu({**appel, "person": "ana@labo.invalid"})
    assert dit is True
    assert entendues[0].split()[4] == mots[4].encode()


@pytest.mark.parametrize("ordre", ORDRES, ids=lambda ordre: ordre["texte"].split("\n")[2])
def test_l_ordre_d_ouverture_s_ecrit_comme_le_vecteur(ordre: dict) -> None:
    ecrit = OrdreOuverture(
        cle=ordre["cle"],
        sauvegarde=Choix(ordre["code"], ordre["numero"]),
        personne=ordre["personne"] or "",
    ).texte()
    assert ecrit == ordre["texte"].encode()
    if "octets" in ordre:
        assert len(ecrit) == ordre["octets"]


def test_un_ordre_refuse_ne_se_construit_pas() -> None:
    """Un numéro sans personne lève; une valeur refusée (`2-1`) ne s'écrit par
    aucun choix. Les deux viennent des vecteurs."""
    (sans_personne,) = [o for o in ORDRES_REFUSES if o["pourquoi"] == "un numéro sans personne"]
    _, cle, champ, personne, _ = sans_personne["texte"].split("\n")
    assert personne == "-"
    code, _, numero = champ.partition("-")
    with pytest.raises(ValueError, match="demande une personne"):
        OrdreOuverture(cle=cle, sauvegarde=Choix(int(code), int(numero)), personne="")
    # Le jumeau: le même ordre, avec une personne, s'écrit.
    assert OrdreOuverture(cle=cle, sauvegarde=Choix(2, 3), personne="ana@labo.invalid").texte()

    (refusee,) = [o for o in ORDRES_REFUSES if o["pourquoi"] == "une valeur refusée"]
    champ_refuse = refusee["texte"].split("\n")[2]
    assert champ_refuse in REFUSES
    assert all(
        Choix(code, None if code == 1 else n).texte() != champ_refuse
        for code in (0, 1, 2)
        for n in range(1, 100)
    )
