"""Le nom sous lequel le worker range les affaires d'une personne, recalculé ici.

# Pourquoi le salon le recalcule

Le worker range la sauvegarde personnelle d'un jeu dans un dossier
`joueur-<lisible>-<empreinte>`, calculé en Rust par `saves::person_key`
(`core/crates/emulator/src/saves.rs`). Les adaptateurs Switch reçoivent ce nom
tout fait et le vérifient par leur motif `SLOT`. Le salon, lui, doit retrouver
ces dossiers pour montrer à chacun ses sauvegardes, sans démarrer de salle.

Un calcul recopié dans une autre langue peut diverger sans bruit: le profil
paraîtrait alors vide, ou pire, montrerait le dossier d'un autre. Les deux
calculs sont donc tenus par les MÊMES vecteurs, rangés dans
`core/crates/emulator/person-key-vectors.json`. Un essai Rust et un essai Python
les relisent; changer l'un des deux calculs fait échouer l'un des deux essais.

# Trois pièges que les vecteurs épinglent

- le nettoyage ne garde que les lettres et chiffres ASCII. `é` devient un tiret,
  alors que `str.isalnum` le garderait;
- l'empreinte porte sur l'adresse coupée de ses blancs au sens de Rust
  (`str::trim`, propriété Unicode White_Space). `str.strip` de Python coupe en
  plus les séparateurs `\\x1c` à `\\x1f`, que Rust garde;
- une adresse sans aucune lettre ni chiffre n'a pas de dossier personnel: le
  worker retombe alors sur la partie neuve commune.

# Les sauvegardes numérotées (contrats.md §1, 8 décembre 2026)

Une personne peut avoir plusieurs sauvegardes d'un même jeu. Le n°1 garde le
nom d'aujourd'hui, `joueur-<clé>`, à l'octet près: rien ne bouge sur le disque.
Les n°2 à 99 s'appellent `joueur-<clé>-s<n>`, à côté, sans zéro devant. Les
mêmes vecteurs les épinglent (`numerotes`). Une clé réelle finit par 64 chiffres
hexadécimaux et `s` n'en est pas un: le suffixe ne se confond jamais avec elle.
Les archives que le worker range dans `history` s'écrivent
`<dossier>-<chiffres>`: `joueur-<clé>-<chiffres>` est une version du n°1,
`joueur-<clé>-s<n>-<chiffres>` une version du n°n.
"""

import hashlib
import re

#: Ce que `key` rend quand il ne reste rien de lisible, comme en Rust.
SANS_NOM = "sans-nom"

#: Les caractères que `str::trim` de Rust retire: la propriété Unicode
#: White_Space, telle que la documentation de `char::is_whitespace` l'énumère.
#: Écrite en entier plutôt que déduite de `str.isspace`, qui en compte quatre de
#: plus (les séparateurs U+001C à U+001F).
#: Par points de code et non par caractères: seize d'entre eux sont des espaces
#: qu'aucun œil ne distingue d'un espace ordinaire dans le source.
BLANCS_RUST = frozenset(
    chr(point)
    for point in (
        *range(0x09, 0x0E),
        0x20,
        0x85,
        0xA0,
        0x1680,
        *range(0x2000, 0x200B),
        0x2028,
        0x2029,
        0x202F,
        0x205F,
        0x3000,
    )
)

#: La longueur du préfixe lisible, en caractères, comme `take(24)` en Rust.
PREFIXE = 24


def cle(texte: str) -> str:
    """Le nettoyage de `saves::key`: lettres et chiffres ASCII, le reste en tirets.

    Les tirets ne s'accumulent pas et ne restent pas aux bords. Un texte qui ne
    garde rien rend `sans-nom`.
    """
    sortie: list[str] = []
    for caractere in texte:
        if caractere.isascii() and caractere.isalnum():
            sortie.append(caractere.lower())
        elif not sortie or sortie[-1] != "-":
            sortie.append("-")
    nettoye = "".join(sortie).strip("-")
    return nettoye or SANS_NOM


def coupe_comme_rust(texte: str) -> str:
    """`str::trim` de Rust: les blancs Unicode des deux bords, et eux seuls."""
    debut, fin = 0, len(texte)
    while debut < fin and texte[debut] in BLANCS_RUST:
        debut += 1
    while fin > debut and texte[fin - 1] in BLANCS_RUST:
        fin -= 1
    return texte[debut:fin]


def empreinte(login: str) -> str:
    """L'empreinte SHA-256 de l'adresse, celle qui termine le dossier personnel.

    Sert aussi de nom au journal des parties de cette personne. C'est une
    pseudonymisation, pas un secret: quiconque connaît l'adresse la recalcule.
    Les dossiers de sauvegarde la portent déjà, avec un préfixe lisible en plus.
    """
    return hashlib.sha256(coupe_comme_rust(login).encode("utf-8")).hexdigest()


def cle_personne(login: str) -> str | None:
    """`saves::person_key`, ou rien quand l'adresse n'a rien de lisible.

    Rien plutôt que `sans-nom`: c'est le cas où le worker ne compose pas de
    dossier personnel du tout (`folder_for` le refuse), donc il n'y a rien à
    chercher sur le disque.
    """
    lisible = cle(login)
    if lisible == SANS_NOM:
        return None
    return f"{lisible[:PREFIXE]}-{empreinte(login)}"


#: Les numéros qu'une sauvegarde peut porter. Deux chiffres au plus: une
#: archive en porte dix-neuf (des nanosecondes), et personne ne commence 98
#: parties d'un même jeu (proposition §3.2).
NUMERO_MIN = 1
NUMERO_MAX = 99

#: Le suffixe d'un n°2 à 99, et lui seul: des chiffres ASCII (`[0-9]`, jamais
#: `\d`, qui prendrait « ٢ »), sans zéro devant ni signe.
_SUFFIXE = re.compile(r"-s([2-9]|[1-9][0-9])")

#: Le reste d'un nom d'archive après le dossier n°1 de la personne: le suffixe
#: d'un numéro s'il y en a un, puis les chiffres que `personal::begin` ajoute.
_ARCHIVE = re.compile(r"(?:-s([2-9]|[1-9][0-9]))?-([0-9]+)")


def numero_valide(numero: object) -> bool:
    """Un entier de 1 à 99, et pas un booléen (`True` vaut 1 pour Python)."""
    return type(numero) is int and NUMERO_MIN <= numero <= NUMERO_MAX


def dossier_personnel(login: str, numero: int = 1) -> str | None:
    """Le nom du dossier personnel, ou rien sans clé.

    `joueur-<clé>` pour le n°1, `joueur-<clé>-s<n>` pour le n°2 à 99. Un numéro
    hors de 1 à 99 lève `ValueError`: il ne s'écrit pas (règle 3 de CLAUDE.md,
    comme le type du worker). Sans clé, aucun numéro n'a de dossier: le worker
    refuse un numéro de 2 à 99 sans personne, et retombe sur la partie neuve
    commune pour le n°1.
    """
    if not numero_valide(numero):
        raise ValueError(f"numéro de sauvegarde hors de 1 à 99: {numero!r}")
    trouve = cle_personne(login)
    if trouve is None:
        return None
    return f"joueur-{trouve}" if numero == 1 else f"joueur-{trouve}-s{numero}"


def numero_du_dossier(login: str, nom: str) -> int | None:
    """Le numéro de la sauvegarde de cette personne que ce nom de dossier désigne, ou rien.

    Rien pour le dossier d'une autre personne, pour un nom que le worker
    n'écrit jamais (`-s1`, `-s01`, `-s100`, `-S2`, `-s2-s3`...), et pour une
    personne sans clé. Lit le nom seulement: c'est à l'appelant de vérifier
    qu'il désigne un vrai dossier.
    """
    base = dossier_personnel(login)
    if base is None or not nom.startswith(base):
        return None
    reste = nom[len(base) :]
    if reste == "":
        return 1
    trouve = _SUFFIXE.fullmatch(reste)
    return int(trouve.group(1)) if trouve else None


def numero_d_archive(login: str, nom: str) -> int | None:
    """Le numéro dont ce nom, rangé dans `history`, est une version, ou rien.

    `joueur-<clé>-<chiffres>` vaut 1, `joueur-<clé>-s<n>-<chiffres>` vaut n;
    tout autre nom ne compte pas. Ancré sur le nom exact du n°1 de la
    personne, comme `_versions` du carnet: l'archive d'une autre personne ne
    compte jamais.
    """
    base = dossier_personnel(login)
    if base is None or not nom.startswith(base):
        return None
    trouve = _ARCHIVE.fullmatch(nom[len(base) :])
    if trouve is None:
        return None
    return int(trouve.group(1)) if trouve.group(1) else 1
