"""Le choix de sauvegarde d'un lancement: un code, et un numéro (contrats.md §2).

Le champ « sauvegarde » de la ligne de lancement et de l'ordre d'ouverture
vaut `0`, `1`, `2`, `0-<n>` ou `2-<n>`, n de 2 à 99:

| Texte   | Code | Numéro | Sens                                             |
|---------|------|--------|--------------------------------------------------|
| `0`     | 0    | 1      | nouvelle partie au n°1; sans personne, la commune |
| `1`     | 1    | aucun  | tout débloqué, commun                             |
| `2`     | 2    | 1      | reprendre le n°1                                  |
| `0-<n>` | 0    | n      | nouvelle partie au n°n                            |
| `2-<n>` | 2    | n      | reprendre le n°n                                  |

Le salon n'en lit aucun: il les écrit. Chaque valeur n'a qu'une écriture, et
un choix qui ne s'écrit pas ne se construit pas (règle 3 de CLAUDE.md): le
code 1 ne porte jamais de numéro, les codes 0 et 2 en portent un de 1 à 99. Un
worker d'avant refuse les deux formes nouvelles (`parse::<u8>`): le salon voit
alors un refus, jamais une partie sur la mauvaise sauvegarde.

Les vecteurs `core/crates/protocol/save-field-vectors.json`, lus aussi par le
worker, tiennent les deux langues ensemble.
"""

from dataclasses import dataclass

from nel3ab_control.personnes import numero_valide

#: Les trois codes d'aujourd'hui: nouvelle partie, tout débloqué, reprendre.
NOUVELLE, DEBLOQUE, REPRISE = 0, 1, 2


@dataclass(frozen=True)
class Choix:
    """Un choix de sauvegarde qui s'écrit, et lui seul.

    `numero` vaut rien pour « tout débloqué », de 1 à 99 sinon. Un entier
    strict: `True` vaut 1 pour Python, et le salon ne doit pas l'écrire « 1 ».
    """

    code: int
    numero: int | None

    def __post_init__(self) -> None:
        if type(self.code) is not int or self.code not in (NOUVELLE, DEBLOQUE, REPRISE):
            raise ValueError(f"code de sauvegarde inconnu: {self.code!r}")
        if self.code == DEBLOQUE:
            if self.numero is not None:
                raise ValueError("« tout débloqué » ne porte pas de numéro")
        elif not numero_valide(self.numero):
            raise ValueError(f"numéro de sauvegarde hors de 1 à 99: {self.numero!r}")

    @property
    def personnel(self) -> bool:
        """Le choix vise une sauvegarde de qui lance: nouvelle partie ou reprise."""
        return self.code != DEBLOQUE

    def texte(self) -> str:
        """Le champ tel que le worker le lit: le n°1 s'écrit comme aujourd'hui."""
        if self.numero is None or self.numero == 1:
            return str(self.code)
        return f"{self.code}-{self.numero}"


def du_code(code: int, numero: int = 1) -> Choix:
    """Le choix d'un code d'aujourd'hui: le n°1 pour 0 et 2, aucun pour 1."""
    return Choix(code, None if code == DEBLOQUE else numero)
