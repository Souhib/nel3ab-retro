//! Wire types shared across the whole system.
//!
//! # Why this crate exists
//!
//! The browser normalises every controller (DualSense, Xbox, GameCube adapter,
//! keyboard) into ONE canonical GameCube state and sends only that. The worker
//! writes it straight into Dolphin's named pipe. Nothing between the two ever
//! inspects an SDL name, an evdev index or a `js*` node — which is the entire
//! class of bug this design exists to delete.
//!
//! # Design rule
//!
//! Invalid states are unrepresentable. [`PlayerSlot`] cannot hold `0` or `5`;
//! [`Stick`] cannot hold an out-of-range axis. A caller therefore cannot pass a
//! bad slot *at all* — the compiler refuses it, so no test has to catch it.

#![forbid(unsafe_code)]

pub mod switch;

use thiserror::Error;

/// Number of bytes an [`InputFrame`] occupies on the wire.
///
/// Layout (little-endian): `buttons(2) | slot(1) | main_x(2) main_y(2) |
/// c_x(2) c_y(2) | l(1) r(1)`.
pub const WIRE_LEN: usize = 13;

/// The GameCube has exactly four controller ports.
pub const MAX_PLAYERS: u8 = 4;

/// Anything that can go wrong decoding a frame produced by a client.
///
/// Every variant is reachable from hostile or buggy input — a browser is not a
/// trusted peer.
#[derive(Debug, Error, PartialEq, Eq)]
pub enum ProtocolError {
    /// The buffer was not exactly [`WIRE_LEN`] bytes.
    #[error("frame must be exactly {expected} bytes, got {got}")]
    WrongLength {
        /// Bytes we require.
        expected: usize,
        /// Bytes the caller supplied.
        got: usize,
    },

    /// The slot byte was outside `1..=4`.
    #[error("player slot must be 1..={MAX_PLAYERS}, got {got}")]
    InvalidSlot {
        /// The rejected value.
        got: u8,
    },

    /// The command byte named nothing this version knows.
    ///
    /// Rejected rather than ignored, for the reason the button bits are: a
    /// client asking for something we do not implement is either older, newer,
    /// or hostile, and silence hides all three.
    #[error("unknown command {opcode}")]
    UnknownCommand {
        /// The byte that named nothing.
        opcode: u8,
    },

    /// Unknown bits were set in the button mask.
    ///
    /// Rejected rather than masked off: a client setting bits we don't define is
    /// either a version mismatch or an attack, and silently dropping them would
    /// hide both.
    #[error("unknown button bits set: {bits:#06x}")]
    UnknownButtons {
        /// The offending bits, with the known ones cleared.
        bits: u16,
    },

    /// A game key that no file name in a library can be. See [`GameKey`].
    #[error("invalid game key: {reason}")]
    InvalidGameKey {
        /// What made it impossible, in words a log reader can act on.
        reason: &'static str,
    },

    /// Un numéro de sauvegarde hors de `1..=99`. Voir [`SaveNumber`].
    #[error("un numéro de sauvegarde va de 1 à {}, pas {got}", SaveNumber::LAST)]
    InvalidSaveNumber {
        /// La valeur refusée.
        got: u8,
    },

    /// Un champ « sauvegarde » qui n'est aucune des cinq formes. Voir
    /// [`SaveChoice::parse`].
    #[error("champ « sauvegarde » refusé: {reason}")]
    InvalidSaveChoice {
        /// Ce qui l'a fait refuser, pour qui lit le journal.
        reason: &'static str,
    },
}

/// A game, named by its file name in the room's library (ADR D23).
///
/// # Why a name and not a position
///
/// A position in a sorted list names a different game as soon as a file that
/// sorts before it is added. The library is read once per worker today, but an
/// import that adds files while rooms run would shift every position a page or
/// the lobby is holding. The file name is already what a room REMEMBERS its
/// choice by (`chosen-rom`) and what Dolphin saves are keyed on, and the scan
/// keeps one game per file name.
///
/// # Why it still cannot name a path
///
/// The worker compares a key for EQUALITY with the names its own scan found and
/// never joins it to a directory. This type also refuses everything a path
/// needs: a separator, `.` and `..`, an empty name. So `../x` or `/etc/shadow`
/// cannot even be held, and the equality would not match them anyway. Two
/// locks for one door, because the first can be forgotten by a later caller.
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct GameKey(String);

impl GameKey {
    /// The longest file name Linux accepts, in bytes (`NAME_MAX`).
    pub const MAX_BYTES: usize = 255;

    /// Accepts what a file name in a library can be, and nothing a path needs.
    ///
    /// Control characters are refused too. A real file could carry one, but a
    /// key travels into logs and onto other people's screens, and no library
    /// seen here has one.
    ///
    /// # Errors
    /// [`ProtocolError::InvalidGameKey`], naming what was wrong.
    pub fn new(raw: &str) -> Result<Self, ProtocolError> {
        let refused = |reason| Err(ProtocolError::InvalidGameKey { reason });
        if raw.is_empty() {
            return refused("empty");
        }
        if raw.len() > Self::MAX_BYTES {
            return refused("longer than a file name");
        }
        if raw == "." || raw == ".." {
            return refused("a directory, not a file");
        }
        if raw.contains('/') {
            return refused("a path separator");
        }
        if raw.chars().any(char::is_control) {
            return refused("a control character");
        }
        Ok(Self(raw.to_owned()))
    }

    /// The file name it carries.
    #[must_use]
    pub fn as_str(&self) -> &str {
        &self.0
    }
}

/// Le numéro d'une sauvegarde personnelle, de 1 à 99 (sauvegardes multiples,
/// `contrats.md` §1 et §2).
///
/// Le n°1 est la sauvegarde que chacun avait avant les numéros, dans le
/// dossier `joueur-<clé>` d'aujourd'hui; le n°n, de 2 à 99, vit à côté sous
/// `joueur-<clé>-s<n>`. Le 0 et le 100 ne peuvent pas s'écrire: un appelant
/// ne peut donc pas en passer un, et aucun essai n'a à le prouver plus loin.
///
/// Pourquoi 99: un numéro a au plus deux chiffres, une archive en a dix-neuf
/// (des nanosecondes), et le salon ne réutilise jamais un numéro. Au-delà, il
/// refuse « nouvelle partie » avec sa raison.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct SaveNumber(u8);

impl SaveNumber {
    /// Le n°1, la sauvegarde d'avant les numéros.
    pub const FIRST: Self = Self(1);

    /// Le plus grand numéro.
    pub const LAST: u8 = 99;

    /// Un numéro, refusé hors de `1..=99`.
    ///
    /// # Errors
    /// [`ProtocolError::InvalidSaveNumber`] pour `0` et au-delà de
    /// [`SaveNumber::LAST`].
    pub const fn new(raw: u8) -> Result<Self, ProtocolError> {
        if raw == 0 || raw > Self::LAST {
            return Err(ProtocolError::InvalidSaveNumber { got: raw });
        }
        Ok(Self(raw))
    }

    /// Le numéro, de 1 à 99.
    #[must_use]
    pub const fn get(self) -> u8 {
        self.0
    }

    /// Lit un numéro écrit en chiffres ASCII, sans zéro devant ni signe.
    ///
    /// Écrit octet par octet plutôt que par `str::parse`: `parse::<u8>` accepte
    /// `+2` et `02` (vérifié avec rustc le 7 décembre 2026), et une valeur ne
    /// doit avoir qu'une écriture.
    const fn read(digits: &str) -> Option<Self> {
        match digits.as_bytes() {
            [first @ b'1'..=b'9'] => Some(Self(*first - b'0')),
            [first @ b'1'..=b'9', second @ b'0'..=b'9'] => {
                Some(Self((*first - b'0') * 10 + (*second - b'0')))
            }
            _ => None,
        }
    }
}

/// Ce qu'un lancement fait de la sauvegarde: le champ « sauvegarde » de la
/// ligne de lancement, de l'ordre d'ouverture et de `chosen-save`.
///
/// # Les cinq écritures (`contrats.md` §2.1)
///
/// | Texte   | Choix                          |
/// |---------|--------------------------------|
/// | `0`     | `New(1)`: nouvelle partie au n°1, ou la partie neuve commune sans personne |
/// | `1`     | `Unlocked`: tout débloqué, commun |
/// | `2`     | `Resume(1)`: reprendre le n°1 |
/// | `0-<n>` | `New(n)`, n de 2 à 99 |
/// | `2-<n>` | `Resume(n)`, n de 2 à 99 |
///
/// Chaque valeur n'a qu'une écriture: `2-1`, `02`, `+2` ou `2-07` sont
/// refusés. Les trois premières sont les codes d'avant les numéros, octet pour
/// octet: un salon d'avant n'envoie qu'elles, et un worker d'avant refuse les
/// deux nouvelles au lieu de les lire de travers.
///
/// « Tout débloqué n°3 » ne peut pas s'écrire: la variante ne porte pas de
/// numéro. Un numéro de 2 à 99 exige une personne, et ce n'est PAS le type
/// qui le dit, parce que la personne voyage à part. Chaque lecteur le
/// vérifie avec [`SaveChoice::needs_person`].
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum SaveChoice {
    /// Une nouvelle partie, au numéro que le salon a choisi.
    New(SaveNumber),
    /// L'import « tout débloqué », commun à la salle.
    Unlocked,
    /// Reprendre la sauvegarde de ce numéro.
    Resume(SaveNumber),
}

impl SaveChoice {
    /// Le code d'avant les numéros: `0`, `1` ou `2`.
    #[must_use]
    pub const fn code(self) -> u8 {
        match self {
            Self::New(_) => 0,
            Self::Unlocked => 1,
            Self::Resume(_) => 2,
        }
    }

    /// Le numéro de la sauvegarde personnelle, absent pour « tout débloqué ».
    #[must_use]
    pub const fn number(self) -> Option<SaveNumber> {
        match self {
            Self::New(number) | Self::Resume(number) => Some(number),
            Self::Unlocked => None,
        }
    }

    /// Vrai pour un numéro de 2 à 99, qui n'existe que pour une personne.
    ///
    /// Sans personne, le n°1 retombe sur la partie neuve commune, comme avant
    /// les numéros. Un n°3 n'a pas de repli: « reprendre n°3 » jouerait en
    /// silence la partie neuve de tout le monde.
    #[must_use]
    pub const fn needs_person(self) -> bool {
        match self.number() {
            Some(number) => number.get() > SaveNumber::FIRST.get(),
            None => false,
        }
    }

    /// Lit le champ, strictement: une des cinq écritures, rien d'autre.
    ///
    /// Aucun blanc n'est retiré: la ligne de lancement se découpe aux blancs,
    /// et l'ordre d'ouverture et `chosen-save` portent le champ tel quel.
    ///
    /// # Errors
    /// [`ProtocolError::InvalidSaveChoice`], avec la raison.
    pub fn parse(field: &str) -> Result<Self, ProtocolError> {
        let refused = |reason| Err(ProtocolError::InvalidSaveChoice { reason });
        let (code, digits) = match field.split_once('-') {
            Some((code, digits)) => (code, Some(digits)),
            None => (field, None),
        };
        let build = match code {
            "0" => Self::New,
            "2" => Self::Resume,
            "1" if digits.is_none() => return Ok(Self::Unlocked),
            "1" => return refused("tout débloqué ne porte pas de numéro"),
            _ => return refused("le code n'est ni 0, ni 1, ni 2"),
        };
        let Some(digits) = digits else {
            return Ok(build(SaveNumber::FIRST));
        };
        match SaveNumber::read(digits) {
            None => refused("un numéro s'écrit de 2 à 99, en chiffres, sans zéro devant"),
            Some(SaveNumber::FIRST) => refused("le n°1 s'écrit sans numéro"),
            Some(number) => Ok(build(number)),
        }
    }
}

/// La seule écriture de chaque choix, celle que [`SaveChoice::parse`] relit.
impl std::fmt::Display for SaveChoice {
    fn fmt(&self, out: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self.number() {
            Some(number) if number != SaveNumber::FIRST => {
                write!(out, "{}-{}", self.code(), number.get())
            }
            _ => write!(out, "{}", self.code()),
        }
    }
}

/// What a seated player can ask for besides moving their pad.
///
/// It travels on the SAME channel as [`InputFrame`], and the two are told apart
/// by length: thirteen bytes is a pad, two is a command. That is unambiguous
/// because a pad frame is always exactly [`WIRE_LEN`], never nearly it — so a
/// reader needs no mode, no header and no state to know which it is holding.
///
/// **Only somebody holding a controller can send one**, and that is a
/// consequence of the channel rather than a check: the input socket does not
/// exist until a port has been claimed. Deciding what the room plays belongs to
/// the people playing, and nothing had to be written to make that true.
/// Deliberately NOT `#[non_exhaustive]`, unlike the errors above. That
/// attribute buys source compatibility for crates outside this workspace, and
/// there are none — every reader of this type ships in the same commit. What it
/// would cost is the thing worth keeping: adding a command must make every place
/// that handles commands stop compiling until it says what to do with it, rather
/// than fall into a wildcard that ignores it in silence.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Command {
    /// Boot the game at this position in the room's library.
    ///
    /// A POSITION, never a path. A position can only ever name something the
    /// worker itself found, so no client can ask for a file outside the library
    /// however it words the request. The check that would reject a bad path is a
    /// check that can be forgotten; a `u8` index cannot express one.
    ///
    /// Kept for a page opened before 2026-11-21. A current page names the game
    /// by its [`GameKey`] in a text frame instead (ADR D23): a position names a
    /// different game once a file that sorts before it is added.
    SwitchRom {
        /// Where in the room's library, counting from zero.
        index: u8,
    },
    /// Laquelle des deux sauvegardes le prochain jeu doit utiliser.
    ///
    /// Un message à part plutôt qu'un argument de `SwitchRom`, et c'est
    /// délibéré: la page l'envoie AVANT de demander le jeu, donc le worker
    /// connaît déjà le choix quand il s'arrête pour redémarrer. Le mettre dans
    /// `SwitchRom` aurait demandé un troisième octet, et les messages de ce
    /// canal se reconnaissent à leur longueur.
    ChooseSave {
        /// Le code de l'emplacement. Voir `nel3ab_emulator::saves::Slot`.
        slot: u8,
    },
    /// Quelle manette le prochain jeu Wii doit présenter.
    ///
    /// # Pourquoi il faut choisir
    ///
    /// Une manette GameCube et une Wiimote peuvent lire le MÊME tuyau, et c'est
    /// ce qui rend une Wiimote possible sans changer un octet du protocole. Mais
    /// un jeu qui voit les deux compte deux manettes pour une personne: à deux
    /// joueurs, le premier occupe deux places et le second n'entre jamais.
    /// Mesuré sur Mario Kart Wii.
    ///
    /// Le choix ne concerne que les jeux Wii. Un jeu GameCube n'a pas de Wiimote
    /// et garde sa manette quoi qu'on demande.
    ChoosePad {
        /// `0` GameCube, `1` Wiimote avec Nunchuk, `2` guitare,
        /// `3` Wiimote seule. Voir
        /// `nel3ab_emulator::config::PadKind`.
        kind: u8,
    },
    /// Ce que la personne veut au bout de SA Wiimote, tout de suite.
    ///
    /// # Ce qui la distingue des deux commandes du dessus
    ///
    /// `ChooseSave` et `ChoosePad` sont RETENUES: elles ne décident de rien tant
    /// que personne ne demande un jeu, et c'est le redémarrage qui les applique.
    /// Celle-ci AGIT à la réception. Rien ne redémarre, rien ne s'arrête, et la
    /// partie des autres ne bouge pas.
    ///
    /// C'est possible parce qu'une extension n'est pas un appareil. Dolphin
    /// échange l'extension d'une Wiimote émulée à 200 Hz, comme on débranche un
    /// Nunchuk pour brancher une guitare sans éteindre la console. Un appareil,
    /// lui — une manette GameCube contre une Wiimote — ne se remplace pas à
    /// chaud, et reste sur `ChoosePad`.
    ///
    /// # Pourquoi la place n'est pas dans le message
    ///
    /// La place est celle de la socket qui l'envoie, décidée par le worker.
    /// L'écrire ici laisserait quelqu'un changer la manette de son voisin.
    ChooseExtension {
        /// `0` le Nunchuk, `1` la guitare, `2` aucune extension. Voir
        /// `nel3ab_emulator::config::Extension`.
        kind: u8,
    },
}

/// Un aller-retour sur le canal des manettes, pour que la page mesure sa propre
/// latence.
///
/// # Pourquoi la page ne peut pas la calculer autrement
///
/// Le worker mesure déjà le temps entre une commande reçue et l'image qui la
/// reflète: 0,14 ms au p50 sur soixante heures de journal. Ce chiffre est vrai
/// et ne dit rien au joueur, parce que le sien contient en plus le réseau dans
/// les deux sens, le décodage et l'affichage.
///
/// La page ne peut pas non plus déduire un délai d'une horodate: les deux
/// horloges ne sont pas synchronisées, et l'instant de capture porté par chaque
/// image est une ancre sur l'horloge du worker, pas un retard. Confondre les
/// deux avait déjà produit un affichage de moins quinze secondes.
///
/// Un aller-retour, lui, se mesure sur une seule horloge et ne suppose rien.
///
/// # Le jeton
///
/// Huit octets opaques, choisis par la page et rendus tels quels. Le worker n'y
/// regarde rien: c'est la page qui sait à quoi elle les a associés, et lui
/// donner un rôle ici créerait un état à tenir des deux côtés pour rien.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Echo(pub [u8; 8]);

impl Echo {
    /// Octets sur le fil: la marque, puis le jeton.
    pub const LEN: usize = 9;

    /// La marque qui distingue un aller-retour des autres messages.
    ///
    /// Les messages de ce canal se reconnaissent à leur LONGUEUR, et neuf
    /// octets n'est celle d'aucun autre. La marque est donc une ceinture: elle
    /// coûte un octet et empêche qu'un futur message de neuf octets soit lu
    /// comme un aller-retour.
    const TAG: u8 = 0xE0;

    /// Sérialise en exactement [`Echo::LEN`] octets.
    #[must_use]
    pub const fn encode(self) -> [u8; Self::LEN] {
        let token = self.0;
        [
            Self::TAG,
            token[0],
            token[1],
            token[2],
            token[3],
            token[4],
            token[5],
            token[6],
            token[7],
        ]
    }

    /// Lit un aller-retour produit par une page.
    ///
    /// # Errors
    /// [`ProtocolError::WrongLength`] ou [`ProtocolError::UnknownCommand`].
    pub const fn decode(buf: &[u8]) -> Result<Self, ProtocolError> {
        if buf.len() != Self::LEN {
            return Err(ProtocolError::WrongLength {
                expected: Self::LEN,
                got: buf.len(),
            });
        }
        if buf[0] != Self::TAG {
            return Err(ProtocolError::UnknownCommand { opcode: buf[0] });
        }
        Ok(Self([
            buf[1], buf[2], buf[3], buf[4], buf[5], buf[6], buf[7], buf[8],
        ]))
    }
}

/// « Je reste »: un octet sur la socket de manette (D16, ADR D43).
///
/// La salle ferme après une demi-heure sans geste de jeu (`nap.rs`), et elle le
/// dit cinq minutes avant. Jusqu'ici, seule une trame de manette NON NEUTRE
/// remettait le compte à zéro: pour rester, il fallait appuyer sur une touche
/// du jeu, donc agir sur la partie. Ce message compte comme un geste sans rien
/// envoyer au jeu.
///
/// Un octet: aucun autre message de ce canal n'a cette longueur (commande 2,
/// aller-retour 9, manette GameCube 13, manette Pro 15). La marque est la
/// voisine de celle de l'aller-retour, et pour la même raison qu'elle: un futur
/// message d'un octet ne doit pas être lu comme celui-ci.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Reste;

impl Reste {
    /// Octets sur le fil: la marque seule.
    pub const LEN: usize = 1;

    /// La marque, voisine de celle de [`Echo`].
    const TAG: u8 = 0xE1;

    /// Sérialise en exactement [`Reste::LEN`] octet.
    #[must_use]
    pub const fn encode(self) -> [u8; Self::LEN] {
        [Self::TAG]
    }

    /// Lit un « je reste » envoyé par une page.
    ///
    /// # Errors
    /// [`ProtocolError::WrongLength`] ou [`ProtocolError::UnknownCommand`].
    pub const fn decode(buf: &[u8]) -> Result<Self, ProtocolError> {
        if buf.len() != Self::LEN {
            return Err(ProtocolError::WrongLength {
                expected: Self::LEN,
                got: buf.len(),
            });
        }
        if buf[0] != Self::TAG {
            return Err(ProtocolError::UnknownCommand { opcode: buf[0] });
        }
        Ok(Self)
    }
}

impl Command {
    /// Bytes a command occupies on the wire: the opcode, then its argument.
    pub const LEN: usize = 2;

    /// The opcode for [`Command::SwitchRom`].
    const SWITCH_ROM: u8 = 1;

    /// L'opcode pour [`Command::ChooseSave`].
    const CHOOSE_SAVE: u8 = 2;

    /// L'opcode pour [`Command::ChoosePad`].
    const CHOOSE_PAD: u8 = 3;

    /// L'opcode pour [`Command::ChooseExtension`].
    const CHOOSE_EXTENSION: u8 = 4;

    /// Serialises to exactly [`Command::LEN`] bytes.
    #[must_use]
    pub const fn encode(self) -> [u8; Self::LEN] {
        match self {
            Self::SwitchRom { index } => [Self::SWITCH_ROM, index],
            Self::ChooseSave { slot } => [Self::CHOOSE_SAVE, slot],
            Self::ChoosePad { kind } => [Self::CHOOSE_PAD, kind],
            Self::ChooseExtension { kind } => [Self::CHOOSE_EXTENSION, kind],
        }
    }

    /// Parses a command produced by a client.
    ///
    /// # Errors
    /// [`ProtocolError::WrongLength`] or [`ProtocolError::UnknownCommand`].
    pub const fn decode(buf: &[u8]) -> Result<Self, ProtocolError> {
        if buf.len() != Self::LEN {
            return Err(ProtocolError::WrongLength {
                expected: Self::LEN,
                got: buf.len(),
            });
        }
        match buf[0] {
            Self::SWITCH_ROM => Ok(Self::SwitchRom { index: buf[1] }),
            Self::CHOOSE_SAVE => Ok(Self::ChooseSave { slot: buf[1] }),
            Self::CHOOSE_PAD => Ok(Self::ChoosePad { kind: buf[1] }),
            Self::CHOOSE_EXTENSION => Ok(Self::ChooseExtension { kind: buf[1] }),
            opcode => Err(ProtocolError::UnknownCommand { opcode }),
        }
    }
}

/// A controller port, guaranteed to be within `1..=4`.
///
/// Constructed only through [`PlayerSlot::new`], so an out-of-range slot cannot
/// exist anywhere downstream.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct PlayerSlot(u8);

impl PlayerSlot {
    /// Creates a slot, rejecting anything outside `1..=4`.
    ///
    /// # Errors
    /// [`ProtocolError::InvalidSlot`] when `raw` is `0` or `> 4`.
    pub const fn new(raw: u8) -> Result<Self, ProtocolError> {
        if raw == 0 || raw > MAX_PLAYERS {
            return Err(ProtocolError::InvalidSlot { got: raw });
        }
        Ok(Self(raw))
    }

    /// The port number, `1..=4`.
    #[must_use]
    pub const fn get(self) -> u8 {
        self.0
    }

    /// Zero-based index, for addressing `GCPad1..4` or an array of four.
    #[must_use]
    pub const fn index(self) -> usize {
        (self.0 - 1) as usize
    }
}

/// Analogue stick position, each axis in `-32767..=32767`.
///
/// The browser clamps to the unit circle (the Gamepad API guarantees it), so a
/// magnitude above full deflection is a malformed client, not a strong push.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Stick {
    /// Horizontal axis; positive is right.
    pub x: i16,
    /// Vertical axis; positive is up.
    pub y: i16,
}

impl Stick {
    /// Centre position.
    pub const NEUTRAL: Self = Self { x: 0, y: 0 };

    /// Builds a stick, clamping `i16::MIN` to `-32767`.
    ///
    /// `i16::MIN` (-32768) has no positive counterpart, so letting it through
    /// makes negation asymmetric — a real source of one-off drift when the
    /// value is later scaled.
    #[must_use]
    pub const fn new(x: i16, y: i16) -> Self {
        Self {
            x: if x == i16::MIN { -32767 } else { x },
            y: if y == i16::MIN { -32767 } else { y },
        }
    }
}

/// GameCube button mask.
///
/// Bit values are part of the wire format and MUST NOT be reordered — a client
/// built against an older layout would silently press the wrong button.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Buttons(u16);

impl Buttons {
    /// The `A` button.
    pub const A: Self = Self(1 << 0);
    /// The `B` button.
    pub const B: Self = Self(1 << 1);
    /// The `X` button.
    pub const X: Self = Self(1 << 2);
    /// The `Y` button.
    pub const Y: Self = Self(1 << 3);
    /// The `Z` shoulder button.
    pub const Z: Self = Self(1 << 4);
    /// Digital `L` click.
    pub const L: Self = Self(1 << 5);
    /// Digital `R` click.
    pub const R: Self = Self(1 << 6);
    /// `Start`/`Pause`.
    pub const START: Self = Self(1 << 7);
    /// D-pad up.
    pub const D_UP: Self = Self(1 << 8);
    /// D-pad down.
    pub const D_DOWN: Self = Self(1 << 9);
    /// D-pad left.
    pub const D_LEFT: Self = Self(1 << 10);
    /// D-pad right.
    pub const D_RIGHT: Self = Self(1 << 11);

    /// Every bit this version understands.
    pub const KNOWN: Self = Self(0b0000_1111_1111_1111);

    /// No button held.
    pub const NONE: Self = Self(0);

    /// Builds a mask, rejecting undefined bits.
    ///
    /// # Errors
    /// [`ProtocolError::UnknownButtons`] if any bit outside [`Buttons::KNOWN`] is set.
    pub const fn from_bits(bits: u16) -> Result<Self, ProtocolError> {
        let unknown = bits & !Self::KNOWN.0;
        if unknown != 0 {
            return Err(ProtocolError::UnknownButtons { bits: unknown });
        }
        Ok(Self(bits))
    }

    /// The raw mask.
    #[must_use]
    pub const fn bits(self) -> u16 {
        self.0
    }

    /// True when every button in `other` is held.
    #[must_use]
    pub const fn contains(self, other: Self) -> bool {
        self.0 & other.0 == other.0
    }

    /// Union of two masks.
    #[must_use]
    pub const fn union(self, other: Self) -> Self {
        Self(self.0 | other.0)
    }
}

/// One controller state for one player, at one instant.
///
/// This is the ONLY thing a client is allowed to send on the input channel.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct InputFrame {
    /// Which port this state drives.
    pub slot: PlayerSlot,
    /// Buttons currently held.
    pub buttons: Buttons,
    /// Main analogue stick.
    pub main: Stick,
    /// C-stick.
    pub c: Stick,
    /// Analogue `L`, `0..=255`.
    pub l: u8,
    /// Analogue `R`, `0..=255`.
    pub r: u8,
}

impl InputFrame {
    /// A neutral frame — nothing held, sticks centred.
    #[must_use]
    pub const fn neutral(slot: PlayerSlot) -> Self {
        Self {
            slot,
            buttons: Buttons::NONE,
            main: Stick::NEUTRAL,
            c: Stick::NEUTRAL,
            l: 0,
            r: 0,
        }
    }

    /// Personne ne touche à rien: aucun bouton, sticks au centre, gâchettes
    /// relâchées.
    ///
    /// Sert à distinguer « quelqu'un joue » de « une page est ouverte ». La page
    /// envoie une trame à chaque tour, même immobile, donc l'arrivée d'une trame
    /// ne prouve la présence de personne.
    #[must_use]
    pub const fn is_neutral(&self) -> bool {
        self.buttons.bits() == 0
            && self.main.x == 0
            && self.main.y == 0
            && self.c.x == 0
            && self.c.y == 0
            && self.l == 0
            && self.r == 0
    }

    /// Serialises to exactly [`WIRE_LEN`] bytes.
    #[must_use]
    pub fn encode(&self) -> [u8; WIRE_LEN] {
        let mut out = [0u8; WIRE_LEN];
        out[0..2].copy_from_slice(&self.buttons.bits().to_le_bytes());
        out[2] = self.slot.get();
        out[3..5].copy_from_slice(&self.main.x.to_le_bytes());
        out[5..7].copy_from_slice(&self.main.y.to_le_bytes());
        out[7..9].copy_from_slice(&self.c.x.to_le_bytes());
        out[9..11].copy_from_slice(&self.c.y.to_le_bytes());
        out[11] = self.l;
        out[12] = self.r;
        out
    }

    /// Parses a frame produced by a client.
    ///
    /// # Errors
    /// See [`ProtocolError`] — wrong length, bad slot, or undefined button bits.
    pub fn decode(buf: &[u8]) -> Result<Self, ProtocolError> {
        let bytes: [u8; WIRE_LEN] = buf.try_into().map_err(|_| ProtocolError::WrongLength {
            expected: WIRE_LEN,
            got: buf.len(),
        })?;

        // Helper keeps the endianness in ONE place; a per-field `try_into` would
        // be four more places to get it wrong.
        let le16 = |a: usize| i16::from_le_bytes([bytes[a], bytes[a + 1]]);

        Ok(Self {
            buttons: Buttons::from_bits(u16::from_le_bytes([bytes[0], bytes[1]]))?,
            slot: PlayerSlot::new(bytes[2])?,
            main: Stick::new(le16(3), le16(5)),
            c: Stick::new(le16(7), le16(9)),
            l: bytes[11],
            r: bytes[12],
        })
    }
}

#[cfg(test)]
#[allow(
    clippy::unwrap_used,
    reason = "a panic IS the failure signal in a test"
)]
mod tests {
    use super::*;
    use proptest::prelude::*;
    use rstest::rstest;

    /// What real libraries hold: spaces, parentheses, accents, a capital
    /// extension, and the longest name Linux accepts.
    #[rstest]
    #[case("Mario Party 4 (Europe) (En,Fr,De,Es,It) (Rev 2).rvz")]
    #[case("Zelda \"Ocarina\".nup")]
    #[case("Pokémon Colosseum.ISO")]
    #[case("..hidden.iso")]
    #[case(&"a".repeat(GameKey::MAX_BYTES))]
    fn a_file_name_is_a_key(#[case] name: &str) {
        assert_eq!(GameKey::new(name).unwrap().as_str(), name);
    }

    /// The negative twin: nothing a path needs, and nothing a file name in a
    /// directory cannot be.
    #[rstest]
    #[case("", "empty")]
    #[case(".", "a directory, not a file")]
    #[case("..", "a directory, not a file")]
    #[case("../x", "a path separator")]
    #[case("/etc/shadow", "a path separator")]
    #[case("gc/Melee.rvz", "a path separator")]
    #[case("Melee\n.rvz", "a control character")]
    #[case("Melee\0.rvz", "a control character")]
    #[case(&"a".repeat(GameKey::MAX_BYTES + 1), "longer than a file name")]
    fn a_path_is_not_a_key(#[case] raw: &str, #[case] reason: &'static str) {
        assert_eq!(
            GameKey::new(raw),
            Err(ProtocolError::InvalidGameKey { reason })
        );
    }

    // ── PlayerSlot ────────────────────────────────────────────────────────
    #[rstest]
    #[case(1)]
    #[case(4)]
    fn slot_accepts_the_four_real_ports(#[case] raw: u8) {
        // Act
        let slot = PlayerSlot::new(raw).unwrap();
        // Assert
        assert_eq!(slot.get(), raw);
        assert_eq!(slot.index(), usize::from(raw) - 1);
    }

    /// Negative twin of the test above: the boundaries on BOTH sides must fail,
    /// otherwise "accepts 1..=4" could pass while accepting 0..=255.
    #[rstest]
    #[case(0)]
    #[case(5)]
    #[case(u8::MAX)]
    fn slot_rejects_everything_outside_the_four_ports(#[case] raw: u8) {
        assert_eq!(
            PlayerSlot::new(raw),
            Err(ProtocolError::InvalidSlot { got: raw })
        );
    }

    // ── Command ───────────────────────────────────────────────────────────
    #[test]
    fn a_command_survives_the_wire() {
        // Les quatre, et pas seulement la première. Une commande ajoutée sans
        // son aller-retour est une commande dont personne ne sait si elle
        // revient telle qu'elle est partie.
        for argument in [0, 1, 255] {
            for sent in [
                Command::SwitchRom { index: argument },
                Command::ChooseSave { slot: argument },
                Command::ChoosePad { kind: argument },
                Command::ChooseExtension { kind: argument },
            ] {
                assert_eq!(Command::decode(&sent.encode()), Ok(sent));
            }
        }
    }

    /// Deux commandes ne partagent pas d'opcode.
    ///
    /// Le jumeau qui manquait: sans lui, réutiliser un numéro donnerait une
    /// commande qui s'encode et se décode en une AUTRE, ce que l'aller-retour
    /// du dessus ne verrait pas — il ne compare que ce qui revient.
    #[test]
    fn no_two_commands_share_an_opcode() {
        let opcodes: Vec<u8> = [
            Command::SwitchRom { index: 0 },
            Command::ChooseSave { slot: 0 },
            Command::ChoosePad { kind: 0 },
            Command::ChooseExtension { kind: 0 },
        ]
        .iter()
        .map(|one| one.encode()[0])
        .collect();
        let mut seen = opcodes.clone();
        seen.sort_unstable();
        seen.dedup();
        assert_eq!(seen.len(), opcodes.len(), "{opcodes:?}");
    }

    /// The negative twins. A command channel that accepts anything is a command
    /// channel that will one day do something nobody asked for.
    #[rstest]
    #[case(&[0, 0], ProtocolError::UnknownCommand { opcode: 0 })]
    #[case(&[5, 0], ProtocolError::UnknownCommand { opcode: 5 })]
    #[case(&[255, 9], ProtocolError::UnknownCommand { opcode: 255 })]
    fn an_unnamed_command_is_refused_rather_than_ignored(
        #[case] bytes: &[u8],
        #[case] expected: ProtocolError,
    ) {
        assert_eq!(Command::decode(bytes), Err(expected));
    }

    /// And it cannot be confused with a pad frame, in either direction: that is
    /// the whole basis for sharing one channel between the two.
    #[test]
    fn a_command_is_never_the_length_of_a_pad_frame() {
        assert_ne!(Command::LEN, WIRE_LEN);
        assert_eq!(
            Command::decode(&[0; WIRE_LEN]),
            Err(ProtocolError::WrongLength {
                expected: Command::LEN,
                got: WIRE_LEN
            })
        );
    }

    // ── Buttons ───────────────────────────────────────────────────────────
    #[test]
    fn buttons_reject_undefined_bits_instead_of_masking_them() {
        // Prepare — bit 12 is not assigned in this version.
        let bits = Buttons::A.bits() | (1 << 12);
        // Act
        let result = Buttons::from_bits(bits);
        // Assert — the UNKNOWN bits are reported, not the whole mask.
        assert_eq!(result, Err(ProtocolError::UnknownButtons { bits: 1 << 12 }));
    }

    /// Une trame neutre est celle où personne ne touche à rien.
    ///
    /// C'est ce qui distingue « quelqu'un joue » de « une page est ouverte », et
    /// donc ce qui permet de rendre une salle qu'un absent garderait sinon.
    #[test]
    fn a_neutral_frame_is_nobody_touching_anything() {
        let slot = PlayerSlot::new(1).unwrap();
        assert!(InputFrame::neutral(slot).is_neutral());
    }

    #[rstest]
    #[case::bouton(InputFrame { buttons: Buttons::A, ..InputFrame::neutral(PlayerSlot::new(1).unwrap()) })]
    #[case::stick(InputFrame { main: Stick::new(1, 0), ..InputFrame::neutral(PlayerSlot::new(1).unwrap()) })]
    #[case::stick_c(InputFrame { c: Stick::new(0, -1), ..InputFrame::neutral(PlayerSlot::new(1).unwrap()) })]
    #[case::gachette(InputFrame { l: 1, ..InputFrame::neutral(PlayerSlot::new(1).unwrap()) })]
    fn anything_held_at_all_is_not_neutral(#[case] frame: InputFrame) {
        // Les jumeaux, et ils comptent un par un: un test qui n'en vérifierait
        // qu'un laisserait une commande entière invisible, et quelqu'un qui ne
        // joue QUE du stick passerait pour absent.
        assert!(!frame.is_neutral());
    }

    #[test]
    fn button_bit_values_are_frozen() {
        // The wire format is a contract with already-deployed clients: changing a
        // value here silently remaps every player's buttons. Red-first: flip any
        // constant and this fails.
        assert_eq!(Buttons::A.bits(), 0x0001);
        assert_eq!(Buttons::START.bits(), 0x0080);
        assert_eq!(Buttons::D_RIGHT.bits(), 0x0800);
        assert_eq!(Buttons::KNOWN.bits(), 0x0FFF);
    }

    // ── Stick ─────────────────────────────────────────────────────────────
    #[test]
    fn stick_clamps_i16_min_so_negation_stays_symmetric() {
        let s = Stick::new(i16::MIN, i16::MIN);
        assert_eq!(
            s,
            Stick {
                x: -32767,
                y: -32767
            }
        );
    }

    // ── Wire format ───────────────────────────────────────────────────────
    #[test]
    fn encode_produces_the_documented_layout() {
        // Prepare
        let frame = InputFrame {
            slot: PlayerSlot::new(2).unwrap(),
            buttons: Buttons::A.union(Buttons::START),
            main: Stick::new(-1, 256),
            c: Stick::new(2, -3),
            l: 7,
            r: 255,
        };
        // Act
        let wire = frame.encode();
        // Assert — byte-exact, so a field reorder cannot pass unnoticed.
        assert_eq!(wire.len(), WIRE_LEN);
        assert_eq!(&wire[0..2], &0x0081u16.to_le_bytes());
        assert_eq!(wire[2], 2);
        assert_eq!(wire[11], 7);
        assert_eq!(wire[12], 255);
    }

    #[rstest]
    #[case(WIRE_LEN - 1)]
    #[case(WIRE_LEN + 1)]
    #[case(0)]
    fn decode_rejects_any_length_but_the_exact_one(#[case] len: usize) {
        let result = InputFrame::decode(&vec![0u8; len]);
        assert_eq!(
            result,
            Err(ProtocolError::WrongLength {
                expected: WIRE_LEN,
                got: len
            })
        );
    }

    #[test]
    fn decode_rejects_a_zero_slot_from_a_well_formed_buffer() {
        // A truncation test alone would not catch this: the buffer is the right
        // size and the buttons are valid — only the slot is wrong.
        let mut wire = InputFrame::neutral(PlayerSlot::new(1).unwrap()).encode();
        wire[2] = 0;
        assert_eq!(
            InputFrame::decode(&wire),
            Err(ProtocolError::InvalidSlot { got: 0 })
        );
    }

    proptest! {
        /// Round-trip over the WHOLE valid input space, including values no
        /// hand-written case would think to try.
        #[test]
        fn encode_decode_round_trips(
            slot in 1u8..=MAX_PLAYERS,
            bits in 0u16..=0x0FFF,
            mx in i16::MIN + 1..=i16::MAX, my in i16::MIN + 1..=i16::MAX,
            cx in i16::MIN + 1..=i16::MAX, cy in i16::MIN + 1..=i16::MAX,
            l in 0u8..=255, r in 0u8..=255,
        ) {
            let original = InputFrame {
                slot: PlayerSlot::new(slot).unwrap(),
                buttons: Buttons::from_bits(bits).unwrap(),
                main: Stick::new(mx, my),
                c: Stick::new(cx, cy),
                l, r,
            };
            prop_assert_eq!(InputFrame::decode(&original.encode()).unwrap(), original);
        }

        /// No client-supplied buffer may ever panic the worker — it must return
        /// an error or a valid frame, never abort the session.
        #[test]
        fn decode_never_panics_on_arbitrary_bytes(raw in prop::collection::vec(any::<u8>(), 0..64)) {
            let _ = InputFrame::decode(&raw);
        }
    }

    #[test]
    fn an_echo_comes_back_exactly_as_it_went() {
        let token = [1, 2, 3, 4, 250, 251, 252, 253];

        assert_eq!(Echo::decode(&Echo(token).encode()), Ok(Echo(token)));
    }

    #[test]
    fn staying_is_one_byte_and_comes_back_as_itself() {
        assert_eq!(Reste.encode(), [0xE1]);
        assert_eq!(Reste::decode(&Reste.encode()), Ok(Reste));
    }

    #[test]
    fn another_single_byte_is_not_staying() {
        // Le jumeau: un octet inconnu, ou la marque de l'aller-retour seule.
        assert_eq!(
            Reste::decode(&[0x42]),
            Err(ProtocolError::UnknownCommand { opcode: 0x42 })
        );
        assert_eq!(
            Reste::decode(&[Echo::TAG]),
            Err(ProtocolError::UnknownCommand { opcode: Echo::TAG })
        );
        assert!(matches!(
            Reste::decode(&[0xE1, 0xE1]),
            Err(ProtocolError::WrongLength {
                expected: 1,
                got: 2
            })
        ));
    }

    #[test]
    fn staying_has_a_length_no_other_message_of_the_channel_has() {
        for other in [Echo::LEN, Command::LEN, WIRE_LEN, crate::switch::SWITCH_LEN] {
            assert_ne!(Reste::LEN, other);
        }
    }

    #[test]
    fn an_echo_is_not_confused_with_the_two_other_messages_of_this_channel() {
        // Les messages de ce canal se reconnaissent à leur longueur, donc trois
        // longueurs différentes est la seule chose qui les sépare vraiment.
        assert_ne!(Echo::LEN, Command::LEN);
        assert_ne!(Echo::LEN, WIRE_LEN);
    }

    #[rstest]
    #[case(0)]
    #[case(8)]
    #[case(10)]
    #[case(13)]
    fn an_echo_of_the_wrong_length_is_refused(#[case] len: usize) {
        let mut buf = vec![Echo::TAG; len];
        if let Some(first) = buf.first_mut() {
            *first = Echo::TAG;
        }

        assert!(matches!(
            Echo::decode(&buf),
            Err(ProtocolError::WrongLength { .. })
        ));
    }

    /// Le jumeau de la marque. Sans lui, une lecture qui ignorerait le premier
    /// octet passerait tous les tests au-dessus.
    #[test]
    fn nine_bytes_that_do_not_carry_the_mark_are_not_an_echo() {
        let mut wrong = Echo([0; 8]).encode();
        wrong[0] = 0x11;

        assert!(matches!(
            Echo::decode(&wrong),
            Err(ProtocolError::UnknownCommand { opcode: 0x11 })
        ));
    }

    #[test]
    fn choosing_a_save_survives_the_wire() {
        for slot in [0_u8, 1] {
            let sent = Command::ChooseSave { slot };
            assert_eq!(Command::decode(&sent.encode()), Ok(sent));
        }
    }

    /// Le jumeau, et il porte tout le sujet: deux ordres qui se confondraient
    /// feraient changer de jeu quand on voulait changer de sauvegarde.
    /// La manette voyage comme la sauvegarde: son propre message, avant le jeu.
    #[test]
    fn choosing_a_pad_survives_the_wire() {
        for kind in [0_u8, 1] {
            let sent = Command::ChoosePad { kind };
            assert_eq!(Command::decode(&sent.encode()), Ok(sent));
        }
        // Et elle ne se confond avec aucune autre: trois commandes, trois
        // opcodes, et un décodeur qui les distingue est ce qui empêche une
        // demande de jeu de devenir une demande de manette.
        assert_ne!(
            Command::ChoosePad { kind: 1 }.encode(),
            Command::ChooseSave { slot: 1 }.encode()
        );
        assert_ne!(
            Command::ChoosePad { kind: 1 }.encode(),
            Command::SwitchRom { index: 1 }.encode()
        );
    }

    #[test]
    fn choosing_a_save_is_not_choosing_a_game() {
        let save = Command::ChooseSave { slot: 1 };
        let game = Command::SwitchRom { index: 1 };

        assert_ne!(save.encode(), game.encode());
        assert_eq!(save.encode().len(), game.encode().len());
    }

    /// Chaque choix qui peut s'écrire, tous les 199.
    fn every_save_choice() -> Vec<SaveChoice> {
        let numbers: Vec<_> = (1..=SaveNumber::LAST)
            .map(|raw| SaveNumber::new(raw).unwrap())
            .collect();
        let mut every: Vec<_> = numbers.iter().map(|n| SaveChoice::New(*n)).collect();
        every.push(SaveChoice::Unlocked);
        every.extend(numbers.iter().map(|n| SaveChoice::Resume(*n)));
        every
    }

    #[test]
    fn a_save_number_is_one_to_ninety_nine() {
        assert_eq!(SaveNumber::new(1).unwrap(), SaveNumber::FIRST);
        assert_eq!(SaveNumber::new(99).unwrap().get(), 99);
        // Le jumeau: le 0 et le 100 ne peuvent pas s'écrire.
        for raw in [0, 100, 255] {
            assert_eq!(
                SaveNumber::new(raw),
                Err(ProtocolError::InvalidSaveNumber { got: raw })
            );
        }
    }

    /// L'aller-retour, sur chaque valeur acceptée, et une écriture par valeur.
    #[test]
    fn every_save_choice_reads_back_from_its_one_writing() {
        let every = every_save_choice();
        assert_eq!(every.len(), 199);
        let mut texts = std::collections::HashSet::new();
        for choice in every {
            let text = choice.to_string();
            assert_eq!(SaveChoice::parse(&text), Ok(choice), "{text}");
            assert!(texts.insert(text.clone()), "deux choix écrits {text}");
        }
    }

    /// Les trois codes d'avant les numéros, octet pour octet: un salon d'avant
    /// n'envoie qu'eux, et ils gardent leur sens.
    #[test]
    fn the_three_codes_of_before_keep_their_meaning() {
        let first = SaveNumber::FIRST;
        assert_eq!(SaveChoice::parse("0"), Ok(SaveChoice::New(first)));
        assert_eq!(SaveChoice::parse("1"), Ok(SaveChoice::Unlocked));
        assert_eq!(SaveChoice::parse("2"), Ok(SaveChoice::Resume(first)));
        for (choice, code) in [
            (SaveChoice::New(first), 0),
            (SaveChoice::Unlocked, 1),
            (SaveChoice::Resume(first), 2),
        ] {
            assert_eq!(choice.to_string(), code.to_string());
            assert_eq!(choice.code(), code);
            assert!(!choice.needs_person(), "{choice}");
        }
    }

    /// Un numéro de 2 à 99 exige une personne; le n°1 et tout débloqué, non.
    #[test]
    fn only_a_number_from_two_needs_a_person() {
        for choice in every_save_choice() {
            let numbered = choice.number().is_some_and(|n| n.get() >= 2);
            assert_eq!(choice.needs_person(), numbered, "{choice}");
        }
    }

    proptest! {
        /// Une seule écriture par valeur, au-delà des vecteurs: tout texte
        /// accepté est exactement celui que son choix écrit.
        #[test]
        fn an_accepted_field_is_its_choice_written_back(text in "[0-9+ \\-]{0,5}") {
            if let Ok(choice) = SaveChoice::parse(&text) {
                prop_assert_eq!(choice.to_string(), text);
            }
        }
    }

    /// Les vecteurs que le salon lit aussi (`control/`, contrats.md §2.6).
    fn save_field_vectors() -> serde_json::Value {
        serde_json::from_str(include_str!("../save-field-vectors.json")).unwrap()
    }

    /// Une liste lue commence par affirmer qu'elle n'est pas vide: sinon la
    /// boucle qui suit passe sans rien vérifier.
    fn listed<'a>(
        vectors: &'a serde_json::Value,
        path: &[&str],
        at_least: usize,
    ) -> &'a Vec<serde_json::Value> {
        let list = path
            .iter()
            .fold(vectors, |inside, key| &inside[*key])
            .as_array()
            .unwrap_or_else(|| panic!("{path:?} absent"));
        assert!(list.len() >= at_least, "{path:?}: {} seulement", list.len());
        list
    }

    /// Chaque `acceptes` se lit en son choix et s'écrit en son texte.
    #[test]
    fn the_accepted_save_fields_of_the_shared_vectors() {
        let vectors = save_field_vectors();
        for accepted in listed(&vectors, &["champs", "acceptes"], 9) {
            let text = accepted["texte"].as_str().unwrap();
            let choice = SaveChoice::parse(text).unwrap();
            assert_eq!(
                u64::from(choice.code()),
                accepted["code"].as_u64().unwrap(),
                "{text}"
            );
            assert_eq!(
                choice.number().map(|n| u64::from(n.get())),
                accepted["numero"].as_u64(),
                "{text}"
            );
            assert_eq!(choice.to_string(), text);
        }
    }

    /// Chaque `refuses` est refusé.
    #[test]
    fn the_refused_save_fields_of_the_shared_vectors() {
        let vectors = save_field_vectors();
        for refused in listed(&vectors, &["champs", "refuses"], 31) {
            let text = refused.as_str().unwrap();
            assert!(
                matches!(
                    SaveChoice::parse(text),
                    Err(ProtocolError::InvalidSaveChoice { .. })
                ),
                "accepté: {text:?}"
            );
        }
    }
}
