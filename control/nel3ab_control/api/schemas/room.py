"""What a room looks like on the wire."""

from typing import Literal

from pydantic import BaseModel, Field, PrivateAttr

from nel3ab_control.api.controllers.preparation import Preparation
from nel3ab_control.api.schemas.player import Person
from nel3ab_control.api.schemas.salle import DernierJeu
from nel3ab_control.consoles import CONSOLES
from nel3ab_control.demarrages import Demarrage


class GameGuide(BaseModel):
    players: int | None = Field(default=None, ge=1, le=8)
    multiplayer: str = ""
    devices: list[str] = Field(default_factory=list)
    checked: str | None = None
    allowed: list[int]
    source: str
    note: str
    actions: dict[str, dict[str, str]]


class Game(BaseModel):
    """One game the room can run."""

    guide: GameGuide | None = None

    index: int = Field(
        description=(
            "Its position in the worker's library. Valid only for the library it "
            "came with: a file that sorts earlier moves every position after it."
        )
    )
    key: str | None = Field(
        default=None,
        description=(
            "La clé du jeu: son nom de fichier, ce qu'une page envoie pour le lancer "
            "(ADR D23). Elle désigne encore ce jeu quand la liste a changé. Nulle "
            "pour un worker d'avant le 21 novembre 2026, qui ne la publiait pas."
        ),
    )
    name: str = Field(description="What to call it on screen.")
    maker: str | None = Field(
        default=None,
        description=(
            "Qui l'a fait, tel que le disque le dit lui-même. Nul quand le "
            "disque n'a pas donné sa jaquette."
        ),
    )
    about: str | None = Field(
        default=None,
        description=(
            "La phrase que l'éditeur a écrite sur le disque. Peut contenir un "
            "retour à la ligne: ces textes ont été mis en page sur deux lignes."
        ),
    )
    console: str = Field(
        default="?",
        description=(
            "Quelle console ce disque demande, lue sur le disque ou sur sa fiche: "
            + ", ".join(f"« {one.code} »" for one in CONSOLES.consoles)
            + " (consoles/consoles.json), ou « ? » quand le disque n'a pas répondu. "
            "La page s'en sert pour ne pas proposer un choix qui ne déciderait rien: "
            "un jeu Wii n'a pas de carte mémoire, donc pas deux emplacements de "
            "sauvegarde. « ? » n'est pas « gc »: proposer un choix qui ne fait rien "
            "est pire que ne pas le proposer."
        ),
    )
    demarrage: Demarrage | None = Field(
        default=None,
        description=(
            "Combien de temps ce jeu met d'habitude à démarrer dans les salles de "
            "cette machine, du lancement accepté à la première image offerte. Rien "
            "avant cinq démarrages réussis: la page garde alors ses constantes et "
            "ne dit pas « d'habitude »."
        ),
    )
    art: bool = Field(
        default=False,
        description=(
            "Vrai quand le worker sert une image pour ce jeu, à /art/{index}.png. "
            "Un booléen plutôt qu'une adresse: le chemin appartient au worker, "
            "et le recopier ici en ferait une deuxième vérité à tenir à jour."
        ),
    )


class Seat(BaseModel):
    """One of the room's pads, and who claims it."""

    port: int = Field(ge=1, le=4)
    player: str | None = Field(
        default=None, description="The name of whoever claims it, if anybody."
    )
    held: bool | None = Field(
        default=None, description="Occupation lue chez le worker, ou inconnue sur un ancien worker."
    )
    claim: str | None = Field(
        default=None,
        description="Repère de l'attribution actuelle. Ce n'est ni un nom ni un secret.",
    )
    premiere: bool | None = Field(
        default=None,
        description=(
            "Vrai quand la personne qui tient cette prise n'avait jamais tenu de "
            "place dans cette salle, d'après le journal des parties. Gardé tant "
            "qu'elle tient la prise. Rien quand le salon ne sait pas: sans "
            "identité, page de banc ou journal illisible. La page retombe alors "
            "sur sa propre mémoire."
        ),
    )


class PartieVue(BaseModel):
    """Où en est le worker de la salle, d'après ses propres jalons (ADR D43)."""

    lance: bool | None = Field(
        default=None,
        description=(
            "Vrai quand l'émulateur ou l'adaptateur a démarré, faux quand le "
            "worker dit qu'il ne l'est pas encore (ou qu'il sert son menu). Rien "
            "pour un worker qui ne publie pas ce jalon: on ne sait pas, ce qui "
            "n'est pas « pas lancé »."
        ),
    )
    image: bool | None = Field(
        default=None,
        description=(
            "Vrai quand le worker a OFFERT sa première image aux pages. Cela "
            "prouve que la salle envoie l'image, pas qu'une page la voit: la page "
            "garde son propre compte d'images peintes. Rien sans le jalon."
        ),
    )
    depuis_s: int | None = Field(
        default=None,
        ge=0,
        description=(
            "Depuis combien de secondes ce worker a démarré son jeu ou son menu, "
            "à l'heure murale de la machine. Rien sans le jalon."
        ),
    )


class LancementVu(BaseModel):
    """Qui a lancé le jeu qui tourne, et dans quelle sauvegarde il écrit."""

    par: Person = Field(
        description=(
            "Qui a lancé: son pseudo, et son repère quand il a une identité. "
            "Jamais son adresse ni son empreinte. `moi` est vrai pour sa page."
        )
    )
    sauvegarde: Literal["lanceur", "commune", "neuve", "inconnue"] = Field(
        description=(
            "« lanceur »: la sauvegarde personnelle de qui a lancé; « commune »: "
            "tout débloqué, à tout le monde; « neuve »: la partie neuve partagée "
            "(lancement sans identité); « inconnue »: lancé par un chemin qui ne "
            "dit pas la sauvegarde."
        )
    )
    numero: int | None = Field(
        default=None,
        ge=1,
        le=99,
        description=(
            "Le numéro de la sauvegarde où le jeu écrit, de 1 à 99, quand c'est "
            "« lanceur ». Seulement sur la page de qui a lancé (`par.moi`): les "
            "autres ne voient ni le nom ni le numéro d'une sauvegarde (réponse 6 "
            "du propriétaire). Une page rechargée y relit la sauvegarde qu'une "
            "relance doit reprendre. Rien partout ailleurs."
        ),
    )
    #: Le numéro, gardé hors de ce qui part: `Room.vue_par` le pose dans
    #: `numero` pour la page de qui a lancé, et pour elle seule.
    _numero: int | None = PrivateAttr(default=None)


class Room(BaseModel):
    """The room, as a page needs to render it."""

    preparation: Preparation | None = None
    name: str
    game: Game | None = Field(default=None, description="What is loaded right now.")
    library: list[Game]
    dernier_jeu: DernierJeu | None = Field(
        default=None,
        description=(
            "Le dernier jeu que cette salle a lancé, lu dans son dossier "
            "(`chosen-rom`), titré par la bibliothèque du worker. Il reste le "
            "même quand la salle revient sur son menu. Rien quand elle n'a "
            "jamais lancé de jeu, ou quand ce jeu n'est plus dans sa bibliothèque."
        ),
    )
    seats: list[Seat]
    partie: PartieVue | None = Field(
        default=None,
        description=(
            "Les jalons du worker à sa dernière réponse: moteur lancé, première "
            "image partie, depuis quand. Rien quand il n'a pas répondu cette "
            "fois (il redémarre): les jalons du jeu d'avant ne valent pas pour "
            "celui qui démarre."
        ),
    )
    lancement: LancementVu | None = Field(
        default=None,
        description=(
            "Qui a lancé le jeu qui tourne et sur quelle sauvegarde, pour une page "
            "qui arrive ou recharge pendant la partie. Rien quand le salon ne l'a "
            "pas vu (le jeu tournait avant son redémarrage, ou a changé ensuite "
            "sans passer par lui): la page dit alors « sauvegarde inconnue »."
        ),
    )
    owner: Person | None = Field(
        default=None,
        description=(
            "Le chef choisi après une reprise, sinon le premier arrivé encore connecté. Nul quand "
            "personne n'a d'identité, et la salle retombe alors sur sa règle "
            "d'avant, où tenir une manette suffit."
        ),
    )
    people: list[Person] = Field(
        default_factory=list,
        description=(
            "Tout le monde dans la salle, spectateurs compris. Les places ne "
            "disent que ceux qui jouent, et une salle où quelqu'un regarde sans "
            "manette avait l'air vide."
        ),
    )
    ask_lasts: float = Field(
        default=10.0,
        description=(
            "Combien de secondes une demande de manette attend une réponse. "
            "Publié pour que le compte à rebours de la page soit le vrai, et "
            "non un nombre recopié qui finirait par ne plus correspondre."
        ),
    )
    media_url: str = Field(
        description=(
            "Where the browser opens its own video, sound and pad sockets. Empty "
            "means the page's own origin."
        )
    )
    demarrage_rate: str | None = Field(
        default=None,
        description=(
            "L'identifiant du dernier lancement (`lancement` de l'annonce "
            "`booting`) que le worker n'a pas démarré: son nouveau processus, "
            "parti après l'accord, sert son menu ou un autre jeu (un refus du "
            "worker, ou un plantage avant la première image). La page qui attend "
            "ce lancement le dit et propose de choisir un jeu. Ne dit pas "
            "pourquoi: le worker ne publie pas la raison. Rien jusqu'à un tel "
            "échec, et de nouveau rien au lancement suivant."
        ),
    )
    numero_prepare: int | None = Field(
        default=None,
        ge=1,
        le=99,
        description=(
            "Le numéro de la sauvegarde que la préparation ouverte reprend "
            "(« ma sauvegarde », `save` 2), seulement sur la page de qui la "
            "prépare: elle y nomme sa sauvegarde. Rien pour les autres pages, "
            "pour une nouvelle partie (le salon choisit son numéro au lancement) "
            "et sans préparation. La préparation elle-même ne le porte jamais."
        ),
    )
    #: (repère de qui prépare, numéro repris), hors de ce qui part: voir `vue_par`.
    _preparation_de: tuple[str, int] | None = PrivateAttr(default=None)

    def vue_par(self, repere: str | None) -> "Room":
        """La même salle, telle que la voit la personne de ce repère.

        Seul `moi` change d'une page à l'autre. Le reste est décrit une fois,
        puis recopié: décrire la salle pour chaque page redemanderait la
        bibliothèque au worker autant de fois qu'il y a de pages.
        """

        def marque(person: Person) -> Person:
            return person.model_copy(update={"moi": repere is not None and person.id == repere})

        lancement = None
        if self.lancement:
            par = marque(self.lancement.par)
            # Le numéro de la sauvegarde, à la page de qui a lancé seulement.
            lancement = self.lancement.model_copy(
                update={"par": par, "numero": self.lancement._numero if par.moi else None}
            )
        prepare = self._preparation_de
        return self.model_copy(
            update={
                "owner": marque(self.owner) if self.owner else None,
                "people": [marque(person) for person in self.people],
                "lancement": lancement,
                "numero_prepare": prepare[1]
                if prepare is not None and repere is not None and prepare[0] == repere
                else None,
            }
        )
