//! Quelle console un disque demande, lue sur le disque.
//!
//! # Pourquoi le demander plutôt que le déduire
//!
//! La tentation était de ranger les jeux Wii dans `roms/wii` et d'en conclure la
//! console. Ça marche jusqu'au jour où quelqu'un déplace un fichier, et alors ça
//! échoue en silence: la salle proposerait des sauvegardes de carte mémoire à un
//! jeu Wii, qui n'en a pas. Un nom de dossier est une convention; le disque, lui,
//! est l'autorité.
//!
//! `dolphin-tool header` répond sur les deux, et la différence est franche: un
//! disque Wii porte un **Title ID**, un disque `GameCube` n'en a pas. C'est
//! l'outil de Dolphin qui le dit, donc le même code qui bootera le jeu.
//!
//! # Trois réponses et pas deux
//!
//! On ne sait pas toujours. Un outil qui n'a pas pu démarrer ne prouve rien, et
//! répondre « GameCube » par défaut ferait exactement le mensonge qu'on cherche
//! à éviter. [`Console::Unknown`] existe pour ça, et ce qui en dépend choisit la
//! prudence plutôt que le confort.

use std::path::{Path, PathBuf};
use std::process::Command;

use crate::library::Rom;

/// Ce qu'un disque est, et où il rangera sa partie.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Disc {
    /// La console qui le demande.
    pub console: Console,
    /// L'identifiant de titre, seize chiffres hexadécimaux, pour un disque Wii.
    ///
    /// C'est lui qui donne le chemin de la sauvegarde dans la console:
    /// `Wii/title/00010004/524d4350/data` pour Mario Kart Wii en PAL. Il vient
    /// de l'outil, jamais d'un calcul sur le code de jeu: la moitié haute change
    /// selon le type de titre, et la deviner marcherait sur les disques essayés
    /// puis se tromperait sur le premier qui sort du lot.
    pub title: Option<String>,
}

/// Ce qu'un disque demande.
///
/// Chaque variante, sauf [`Console::Unknown`], a exactement une entrée dans
/// `consoles/consoles.json` à la racine du dépôt (ADR D22), et chaque capacité
/// ci-dessous y est écrite aussi. Le test `the_manifest_and_the_enum_agree` relit
/// le fichier et refuse le moindre écart, dans les deux sens. Les capacités
/// restent des `const fn` plutôt qu'une lecture du fichier au démarrage: un
/// manifeste illisible ne peut alors pas arrêter une salle, il arrête la porte.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Console {
    /// Une carte mémoire, donc deux emplacements de sauvegarde possibles.
    GameCube,
    /// La NAND de la console, donc une seule partie et pas de choix à proposer.
    Wii,
    /// Registered Switch application, launched by the separate Ryubing adapter.
    Switch,
    /// Registered Switch 2 application, launched by its experimental adapter.
    Switch2,
    /// Inscrite par fiche (titre de 8 chiffres hexadécimaux lu dans le
    /// `default.xex` du disque), lancée par l'adaptateur Xenia Edge.
    Xbox360,
    /// Un `.iso` inscrit par fiche, avec le titre du `SYSTEM.CNF` de son
    /// disque (`SLES_549.45`), lancé par l'adaptateur PCSX2. Décrite le
    /// 2 décembre 2026, jouable depuis le 3: voir [`Console::playable`].
    PlayStation2,
    /// Un `.iso` déchiffré inscrit par fiche, avec le `TITLE_ID` de son
    /// `PARAM.SFO` (`BLES01951`), lancé par l'adaptateur RPCS3.
    PlayStation3,
    /// Un DOSSIER extrait, nommé par son titre (`CUSA20499`) et inscrit par
    /// la fiche posée à côté de lui, lancé par l'adaptateur shadPS4.
    PlayStation4,
    /// Le disque n'a pas répondu. Voir le module: ce n'est pas « GameCube ».
    Unknown,
}

/// Comment l'état d'une manette traverse le fil pour cette console.
///
/// C'était le premier des cinq sens de l'ancien `is_switch()`. Il décide du
/// format que la socket de manette accepte, et de l'appareil annoncé à la page.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum InputFrame {
    /// La trame GameCube de treize octets, écrite dans les tubes de Dolphin.
    Dolphin,
    /// La trame de manette Pro, relayée aux manettes virtuelles d'un adaptateur.
    Pro,
}

impl InputFrame {
    /// Le nom écrit dans le manifeste.
    #[must_use]
    pub const fn code(self) -> &'static str {
        match self {
            Self::Dolphin => "dolphin",
            Self::Pro => "pro",
        }
    }

    /// L'appareil présenté à chaque place, quand ce format n'en connaît qu'un.
    ///
    /// Le code 4 est la manette Pro, pour les quatre places. Une console Dolphin
    /// présente l'appareil choisi par la préparation, donc rien d'imposé ici.
    #[must_use]
    pub const fn device(self) -> Option<u8> {
        match self {
            Self::Dolphin => None,
            Self::Pro => Some(4),
        }
    }
}

/// L'adaptateur externe qui fait tourner une console hors du worker.
///
/// Le deuxième sens de l'ancien `is_switch()`: le chemin `External` plutôt que
/// Dolphin dans le processus.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Adapter {
    /// Le script par défaut, relatif à la racine du dépôt.
    pub script: &'static str,
    /// La variable d'environnement qui remplace ce script.
    pub script_env: &'static str,
    /// La variable qui nomme la configuration privée de l'adaptateur, d'où
    /// vient la racine de ses sauvegardes.
    pub config_env: &'static str,
}

impl Adapter {
    /// Le script que le worker lance pour cette salle: celui que nomme la
    /// variable `script_env` quand elle est posée, sinon `script` sous la racine
    /// du dépôt.
    ///
    /// Une fonction plutôt qu'une ligne du binaire, pour que le chemin que le
    /// worker écrit dans son journal soit, par construction, celui qu'il lance.
    #[must_use]
    pub fn script_path(&self, replacement: Option<std::ffi::OsString>, root: &Path) -> PathBuf {
        replacement.map_or_else(|| root.join(self.script), PathBuf::from)
    }
}

/// Le verrou de machine qu'une console partage avec d'autres.
///
/// Le troisième sens de l'ancien `is_switch()`. Séparé exprès: une console
/// rétro servie par un adaptateur ne doit pas passer sous le verrou Switch
/// parce qu'elle parle la même trame de manette.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LockGroup {
    /// « Une seule Switch sur la machine », décidé le 12 septembre 2026.
    Switch,
}

impl LockGroup {
    /// Le nom écrit dans le manifeste.
    #[must_use]
    pub const fn code(self) -> &'static str {
        match self {
            Self::Switch => "switch",
        }
    }
}

/// Où se trouve l'image d'un jeu. Le quatrième sens de l'ancien `is_switch()`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ArtSource {
    /// La bannière du disque, extraite par `dolphin-tool`.
    Banner,
    /// L'image posée à plat dans la sauvegarde d'un jeu Wii.
    WiiSave,
    /// Le PNG posé à côté du jeu, `<fichier>.nel3ab.png`.
    Sidecar,
}

impl ArtSource {
    /// Le nom écrit dans le manifeste.
    #[must_use]
    pub const fn code(self) -> &'static str {
        match self {
            Self::Banner => "banner",
            Self::WiiSave => "wii-save",
            Self::Sidecar => "sidecar",
        }
    }
}

/// Comment un fichier devient un jeu de cette console.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Registration {
    /// Son extension Dolphin, puis `dolphin-tool header`. Voir le module.
    DolphinHeader,
    /// Une fiche `<fichier>.nel3ab.json` à côté du jeu, écrite à la main ou par
    /// l'import du salon. Voir [`crate::switch`].
    Sidecar,
    /// Aucune: le balayage n'inscrit rien sous cette console.
    None,
}

impl Registration {
    /// Le nom écrit dans le manifeste.
    #[must_use]
    pub const fn code(self) -> &'static str {
        match self {
            Self::DolphinHeader => "dolphin-header",
            Self::Sidecar => "sidecar",
            Self::None => "none",
        }
    }
}

impl Console {
    /// Les consoles du manifeste, dans son ordre. [`Console::Unknown`] n'y est
    /// pas: c'est une réponse de l'outil, pas une console.
    pub const KNOWN: [Self; 8] = [
        Self::GameCube,
        Self::Wii,
        Self::Switch,
        Self::Switch2,
        Self::Xbox360,
        Self::PlayStation2,
        Self::PlayStation3,
        Self::PlayStation4,
    ];

    /// Ce qu'on en écrit sur le fil et dans le cache.
    #[must_use]
    pub const fn code(self) -> &'static str {
        match self {
            Self::GameCube => "gc",
            Self::Wii => "wii",
            Self::Switch => "switch",
            Self::Switch2 => "switch2",
            Self::Xbox360 => "x360",
            Self::PlayStation2 => "ps2",
            Self::PlayStation3 => "ps3",
            Self::PlayStation4 => "ps4",
            Self::Unknown => "?",
        }
    }

    /// La console qu'un code du manifeste nomme. `?` n'en nomme aucune.
    #[must_use]
    pub fn from_code(code: &str) -> Option<Self> {
        Self::KNOWN
            .into_iter()
            .find(|console| console.code() == code)
    }

    /// Le format des trames de manette de cette console.
    ///
    /// Un disque inconnu garde la trame Dolphin, puisque c'est Dolphin qui le
    /// lancera: c'était le comportement d'avant la séparation.
    #[must_use]
    pub const fn input_frame(self) -> InputFrame {
        match self {
            Self::Switch
            | Self::Switch2
            | Self::Xbox360
            | Self::PlayStation2
            | Self::PlayStation3
            | Self::PlayStation4 => InputFrame::Pro,
            Self::GameCube | Self::Wii | Self::Unknown => InputFrame::Dolphin,
        }
    }

    /// L'adaptateur externe, ou rien quand Dolphin tourne dans le worker.
    #[must_use]
    pub const fn adapter(self) -> Option<Adapter> {
        match self {
            Self::Switch => Some(Adapter {
                script: "docker/switch-room.py",
                script_env: "NEL3AB_SWITCH_ADAPTER",
                config_env: "NEL3AB_SWITCH_CONFIG",
            }),
            Self::Switch2 => Some(Adapter {
                script: "docker/switch2-room.py",
                script_env: "NEL3AB_SWITCH2_ADAPTER",
                config_env: "NEL3AB_SWITCH2_CONFIG",
            }),
            Self::Xbox360 => Some(Adapter {
                script: "docker/xbox360-room.py",
                script_env: "NEL3AB_XBOX360_ADAPTER",
                config_env: "NEL3AB_XBOX360_CONFIG",
            }),
            Self::PlayStation2 => Some(Adapter {
                script: "docker/ps2-room.py",
                script_env: "NEL3AB_PS2_ADAPTER",
                config_env: "NEL3AB_PS2_CONFIG",
            }),
            Self::PlayStation3 => Some(Adapter {
                script: "docker/ps3-room.py",
                script_env: "NEL3AB_PS3_ADAPTER",
                config_env: "NEL3AB_PS3_CONFIG",
            }),
            Self::PlayStation4 => Some(Adapter {
                script: "docker/ps4-room.py",
                script_env: "NEL3AB_PS4_ADAPTER",
                config_env: "NEL3AB_PS4_CONFIG",
            }),
            Self::GameCube | Self::Wii | Self::Unknown => None,
        }
    }

    /// Le verrou de machine que cette console prend avant de démarrer.
    ///
    /// Aucun pour les trois PlayStation, comme la Xbox 360 (manifeste, `lock`):
    /// deux salles PlayStation ensemble n'ont pas été mesurées, et aucun verrou
    /// n'a été décidé le 2 décembre 2026.
    #[must_use]
    pub const fn lock_group(self) -> Option<LockGroup> {
        match self {
            Self::Switch | Self::Switch2 => Some(LockGroup::Switch),
            Self::GameCube
            | Self::Wii
            | Self::Xbox360
            | Self::PlayStation2
            | Self::PlayStation3
            | Self::PlayStation4
            | Self::Unknown => None,
        }
    }

    /// Où trouver l'image d'un jeu de cette console.
    #[must_use]
    pub const fn art_source(self) -> ArtSource {
        match self {
            Self::Switch
            | Self::Switch2
            | Self::Xbox360
            | Self::PlayStation2
            | Self::PlayStation3
            | Self::PlayStation4 => ArtSource::Sidecar,
            Self::Wii => ArtSource::WiiSave,
            Self::GameCube | Self::Unknown => ArtSource::Banner,
        }
    }

    /// Comment un fichier devient un jeu de cette console.
    #[must_use]
    pub const fn registration(self) -> Registration {
        match self {
            Self::GameCube | Self::Wii => Registration::DolphinHeader,
            Self::Switch
            | Self::Switch2
            | Self::Xbox360
            | Self::PlayStation2
            | Self::PlayStation3
            | Self::PlayStation4 => Registration::Sidecar,
            Self::Unknown => Registration::None,
        }
    }

    /// Les extensions qu'un fichier de cette console peut porter.
    #[must_use]
    pub const fn extensions(self) -> &'static [&'static str] {
        match self {
            Self::GameCube | Self::Wii => &crate::library::PLAYABLE,
            Self::Switch => &["xci", "nsp"],
            Self::Switch2 => &["nup"],
            // Un disque entier seulement: un `default.xex` seul n'a pas le reste
            // de son jeu, et Xenia ne lancerait rien. Pour la PS2 et la PS3,
            // une image d'un seul fichier: un `.bin` et son `.cue` en font
            // deux, et la salle n'en monte qu'un.
            Self::Xbox360 | Self::PlayStation2 | Self::PlayStation3 => &["iso"],
            // Un jeu PS4 est un dossier: voir `folder_games`.
            Self::PlayStation4 | Self::Unknown => &[],
        }
    }

    /// Vrai quand un jeu de cette console est un DOSSIER, et pas un fichier.
    ///
    /// Le manifeste le dit par le conteneur « folder » (`containers`). La PS4
    /// seule au 2 décembre 2026: shadPS4 lance un jeu extrait (`eboot.bin`
    /// et `sce_sys/`), dossier nommé par son titre. Un dossier n'est un jeu que
    /// par sa fiche, et seulement pour une console qui répond vrai ici
    /// ([`crate::switch::registered`]).
    #[must_use]
    pub const fn folder_games(self) -> bool {
        match self {
            Self::PlayStation4 => true,
            Self::GameCube
            | Self::Wii
            | Self::Switch
            | Self::Switch2
            | Self::Xbox360
            | Self::PlayStation2
            | Self::PlayStation3
            | Self::Unknown => false,
        }
    }

    /// Le dossier de `~/roms` où cette console range ses jeux, par convention.
    ///
    /// Une convention et pas une preuve: le disque reste l'autorité (voir le
    /// module). Il sert aux dossiers par défaut quand `NEL3AB_ROM_DIR` manque.
    #[must_use]
    pub const fn folder(self) -> Option<&'static str> {
        match self {
            Self::GameCube => Some("gc"),
            Self::Wii => Some("wii"),
            Self::Switch => Some("switch"),
            Self::Switch2 => Some("switch2"),
            Self::Xbox360 => Some("xbox360"),
            Self::PlayStation2 => Some("ps2"),
            Self::PlayStation3 => Some("ps3"),
            Self::PlayStation4 => Some("ps4"),
            Self::Unknown => None,
        }
    }

    /// Faux quand la salle doit refuser de lancer un jeu de cette console.
    ///
    /// Un disque inconnu reste jouable: Dolphin le lance depuis toujours, par le
    /// chemin en deux pressions de la page. Plus aucune console connue n'est
    /// refusée depuis le 3 décembre 2026. La dernière était la PS2, décrite le
    /// 2 décembre sans BIOS, et jouable le lendemain après une partie à deux au
    /// labo (manifeste, `why.playable`). La fonction reste pour la prochaine
    /// console décrite avant d'être jouable, comme la Xbox 360 avant le
    /// 21 novembre 2026.
    ///
    /// Un `match` entier plutôt que `matches!`: une console ajoutée sans son
    /// bras ne compile pas, au lieu de devenir jouable ou non sans bruit.
    #[must_use]
    pub const fn playable(self) -> bool {
        match self {
            Self::GameCube
            | Self::Wii
            | Self::Switch
            | Self::Switch2
            | Self::Xbox360
            | Self::PlayStation2
            | Self::PlayStation3
            | Self::PlayStation4
            | Self::Unknown => true,
        }
    }

    /// Vrai pour un identifiant de titre que cette console peut porter.
    ///
    /// Une Switch écrit 16 chiffres hexadécimaux, dont les trois derniers à zéro
    /// pour un jeu de base (une mise à jour finit par 800). Une Xbox 360 en écrit
    /// 8, lus dans l'en-tête d'exécution de son `default.xex`. Une PS2 écrit le
    /// nom de démarrage de son `SYSTEM.CNF` (`SLES_549.45`); une PS3 et une PS4
    /// quatre lettres et cinq chiffres (`BLES01951`, `CUSA20499`), une forme
    /// qu'elles partagent: seule la fiche les sépare (décidé le 2 décembre
    /// 2026). Les consoles de Dolphin n'en ont pas: le disque répond lui-même.
    ///
    /// Octet par octet et en ASCII seulement: un chiffre pleine chasse ou une
    /// lettre accentuée ne passe jamais, et le titre entier doit suivre la
    /// forme, sans fin de ligne. Le même titre nomme un dossier de sauvegarde.
    #[must_use]
    pub fn valid_title(self, title: &str) -> bool {
        let hex =
            |length: usize| title.len() == length && title.bytes().all(|c| c.is_ascii_hexdigit());
        match self {
            Self::Switch | Self::Switch2 => hex(16) && title.ends_with("000"),
            Self::Xbox360 => hex(8),
            Self::PlayStation2 => follows(title, b"AAAA_999.99"),
            Self::PlayStation3 | Self::PlayStation4 => follows(title, b"AAAA99999"),
            Self::GameCube | Self::Wii | Self::Unknown => false,
        }
    }

    /// Vrai pour une console que la page doit dire à l'essai.
    ///
    /// La Switch 2 seule depuis le 4 décembre 2026. Les trois PlayStation
    /// l'étaient depuis leur entrée le 2 décembre 2026 (les premières salles
    /// servies par `moteurs/socle`); elles ont perdu la mention le 4, à la
    /// demande du propriétaire, après la preuve du labo et celle d'une vraie
    /// salle du 3. La Xbox 360 l'a perdue le 22 novembre 2026, après une partie
    /// de Sonic de douze minutes et demie sans gel sous X11. Ce qui reste à
    /// prouver pour chacune est dans le manifeste (`why.experimental`), pas ici.
    #[must_use]
    pub const fn experimental(self) -> bool {
        match self {
            Self::Switch2 => true,
            Self::GameCube
            | Self::Wii
            | Self::Switch
            | Self::Xbox360
            | Self::PlayStation2
            | Self::PlayStation3
            | Self::PlayStation4
            | Self::Unknown => false,
        }
    }

    /// The validated room limit, bounded again by the operator's configuration.
    ///
    /// The initial Switch 2 integration validates one player and spectators.
    /// This is a limit of our adapter, not a claim about the physical console.
    /// The three PlayStation rooms open four seats (manifest, `why.players`):
    /// RPCS3 reads up to seven pads and shadPS4 opens four users; only two
    /// seats were tried in the lab on 2 December 2026. The PS2 seats 3 and 4
    /// on a multitap on port 1: seats 1 and 2 were proven that way on
    /// 3 December 2026 with a two-player game, and seats 3 and 4 were never
    /// tried, since each game accepts the multitap or not.
    #[must_use]
    pub const fn player_limit(self) -> u8 {
        match self {
            Self::Switch2 => 1,
            Self::GameCube
            | Self::Wii
            | Self::Switch
            | Self::Xbox360
            | Self::PlayStation2
            | Self::PlayStation3
            | Self::PlayStation4
            | Self::Unknown => 4,
        }
    }

    /// Ce que le disque a répondu, tel que `dolphin-tool header` l'écrit.
    ///
    /// La ligne `Title ID` n'existe que pour un volume Wii. Chercher CETTE ligne
    /// plutôt que compter les autres: une version de l'outil qui ajouterait un
    /// champ ne doit pas changer la réponse.
    #[must_use]
    pub fn from_header(said: &str) -> Self {
        Disc::from_header(said).console
    }
}

/// Vrai quand `title` suit `pattern` octet pour octet: `A` une lettre ASCII,
/// `9` un chiffre ASCII, tout autre octet lui-même.
///
/// Sur les octets et pas sur les caractères: une lettre accentuée ou un
/// chiffre pleine chasse occupe plusieurs octets dont aucun n'est ASCII, donc
/// il échoue à sa place au lieu de passer pour un caractère de la forme.
fn follows(title: &str, pattern: &[u8]) -> bool {
    title.len() == pattern.len()
        && title
            .bytes()
            .zip(pattern)
            .all(|(byte, &wanted)| match wanted {
                b'A' => byte.is_ascii_alphabetic(),
                b'9' => byte.is_ascii_digit(),
                literal => byte == literal,
            })
}

impl Disc {
    /// Ce que le disque a répondu, avec le titre quand il en a un.
    #[must_use]
    pub fn from_header(said: &str) -> Self {
        let field = |name: &str| {
            said.lines()
                .find_map(|line| line.trim().strip_prefix(name))
                .map(|rest| rest.trim().to_owned())
                .filter(|found| !found.is_empty())
        };
        if let Some(title) = field("Title ID:") {
            return Self {
                console: Console::Wii,
                title: Some(title),
            };
        }
        Self {
            console: if field("Game ID:").is_some() {
                Console::GameCube
            } else {
                Console::Unknown
            },
            title: None,
        }
    }

    /// Ce qu'on garde en cache, et qu'on relira au démarrage suivant.
    #[must_use]
    fn code(&self) -> String {
        match (self.console, &self.title) {
            (Console::Wii, Some(title)) => format!("wii:{title}"),
            (console, _) => console.code().to_owned(),
        }
    }

    /// Ce que le cache dit, ou RIEN quand on ne sait pas le lire.
    ///
    /// Rien plutôt qu'« inconnu », et la différence a mordu tout de suite: une
    /// version précédente écrivait `wii` sans l'identifiant du titre. Relire ça
    /// comme « console inconnue » faisait ranger la partie d'un jeu Wii dans une
    /// carte mémoire, en silence, et le cache gardait l'erreur pour toujours.
    /// Une entrée qu'on ne sait pas lire est une entrée à redemander.
    fn from_code(kept: &str) -> Option<Self> {
        let kept = kept.trim();
        if let Some(title) = kept.strip_prefix("wii:") {
            return (!title.is_empty()).then(|| Self {
                console: Console::Wii,
                title: Some(title.to_owned()),
            });
        }
        (kept == "gc").then_some(Self {
            console: Console::GameCube,
            title: None,
        })
    }
}

/// La console de chaque jeu, dans le même ordre que la bibliothèque.
///
/// Gardée en cache à côté des jaquettes, et pour la même raison: c'est un
/// conteneur par disque, et une salle qui redémarre trois fois par soirée les
/// paierait trois fois.
#[must_use]
pub fn discs(roms: &[Rom], tool: &Path, cache: &Path) -> Vec<Disc> {
    roms.iter().map(|rom| disc_of(rom, tool, cache)).collect()
}

/// Les consoles seules, quand le titre n'intéresse pas l'appelant.
#[must_use]
pub fn consoles(roms: &[Rom], tool: &Path, cache: &Path) -> Vec<Console> {
    discs(roms, tool, cache)
        .into_iter()
        .map(|disc| disc.console)
        .collect()
}

fn disc_of(rom: &Rom, tool: &Path, cache: &Path) -> Disc {
    if let Some(game) = crate::switch::registered(&rom.path) {
        return Disc {
            console: game.console,
            title: Some(game.title),
        };
    }
    let kept = cache_file(rom, cache);
    if let Ok(said) = std::fs::read_to_string(&kept)
        && let Some(found) = Disc::from_code(&said)
    {
        return found;
    }
    let Ok(output) = Command::new(tool)
        .arg("header")
        .arg("-i")
        .arg(&rom.path)
        .output()
    else {
        tracing::info!(rom = %rom.name, "la console de ce disque reste inconnue");
        return Disc {
            console: Console::Unknown,
            title: None,
        };
    };
    let found = Disc::from_header(&String::from_utf8_lossy(&output.stdout));
    // On ne garde que ce qui est SU. Écrire « inconnu » figerait un échec
    // passager de Docker pour toutes les soirées suivantes.
    if found.console != Console::Unknown
        && let Err(error) = std::fs::write(&kept, found.code())
    {
        tracing::warn!(?kept, %error, "la console a été lue mais pas gardée");
    }
    found
}

/// Le fichier de cache d'un jeu: son nom et sa taille, comme pour les jaquettes.
fn cache_file(rom: &Rom, cache: &Path) -> PathBuf {
    let size = std::fs::metadata(&rom.path).map_or(0, |found| found.len());
    let stem: String = rom
        .file
        .chars()
        .map(|letter| {
            if letter.is_alphanumeric() {
                letter
            } else {
                '-'
            }
        })
        .collect();
    cache.join(format!("{stem}-{size}.console"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_external_room_script_is_the_override_when_set() {
        // Le worker l'écrit dans son journal avant de le lancer (3 décembre
        // 2026): le chemin ÉCRIT doit être le chemin LANCÉ, variable comprise.
        let ps3 = Console::PlayStation3.adapter();
        let root = Path::new("/srv/nel3ab");

        assert_eq!(
            ps3.map(|adapter| adapter.script_path(None, root)),
            Some(PathBuf::from("/srv/nel3ab/docker/ps3-room.py"))
        );
        assert_eq!(
            ps3.map(|adapter| adapter.script_path(Some("/tmp/essai/ps3-room.py".into()), root)),
            Some(PathBuf::from("/tmp/essai/ps3-room.py")),
            "la variable de la console l'emporte sur le dépôt"
        );
    }

    #[test]
    fn each_external_console_resolves_its_own_script() {
        // Le jumeau: deux consoles ne partagent jamais un script par défaut.
        let root = Path::new("/srv/nel3ab");
        let scripts: Vec<PathBuf> = Console::KNOWN
            .into_iter()
            .filter_map(Console::adapter)
            .map(|adapter| adapter.script_path(None, root))
            .collect();
        let distincts: std::collections::BTreeSet<&PathBuf> = scripts.iter().collect();
        assert_eq!(scripts.len(), 6);
        assert_eq!(distincts.len(), scripts.len());
        assert!(scripts.contains(&PathBuf::from("/srv/nel3ab/docker/switch-room.py")));
    }

    /// Ce que l'outil écrit vraiment, relevé le 30 août 2026 sur les deux
    /// disques de cette collection.
    const WII: &str = "Block Size: 131072\nInternal Name: MarioKartWii\nRevision: 0\nGame ID: RMCP01\nTitle ID: 00010004524d4350\nRegion: PAL\n";
    const GAMECUBE: &str = "Block Size: 131072\nInternal Name: MarioParty4\nRevision: 2\nGame ID: GMPP01\nRegion: PAL\n";

    #[test]
    fn the_title_travels_with_the_console() {
        // C'est lui qui donne le chemin de la sauvegarde dans la console. Le
        // déduire du code de jeu marcherait sur les disques essayés puis se
        // tromperait: la moitié haute change selon le type de titre.
        let read = Disc::from_header(WII);

        assert_eq!(read.console, Console::Wii);
        assert_eq!(read.title.as_deref(), Some("00010004524d4350"));
    }

    #[test]
    fn a_gamecube_disc_has_no_title_to_carry() {
        // Le jumeau: un lecteur qui rendrait toujours un titre ferait chercher un
        // dossier de console à un jeu qui n'en a pas.
        assert_eq!(Disc::from_header(GAMECUBE).title, None);
    }

    #[test]
    fn what_is_cached_is_what_comes_back() {
        // Le cache est relu au démarrage suivant. S'il perdait le titre, la
        // sauvegarde d'un jeu Wii repartirait au mauvais endroit après un simple
        // redémarrage, et rien ne le dirait.
        for said in [WII, GAMECUBE] {
            let read = Disc::from_header(said);
            assert_eq!(
                Disc::from_code(&read.code()),
                Some(read.clone()),
                "pour {said:?}"
            );
        }
    }

    #[test]
    fn a_cache_entry_we_cannot_read_is_one_to_ask_again() {
        // Le défaut du 30 août 2026: une version précédente écrivait `wii` sans
        // l'identifiant du titre. Le relire comme « console inconnue » faisait
        // ranger la partie d'un jeu Wii dans une carte mémoire, en silence, et le
        // cache gardait l'erreur pour toujours.
        for stale in ["", "wii", "wii:", "n'importe quoi"] {
            assert_eq!(
                Disc::from_code(stale),
                None,
                "« {stale} » doit être redemandé"
            );
        }
    }

    #[test]
    fn a_title_id_means_wii() {
        assert_eq!(Console::from_header(WII), Console::Wii);
    }

    #[test]
    fn no_title_id_means_gamecube() {
        // Le jumeau, et il porte la règle: c'est l'ABSENCE de cette ligne qui
        // distingue, donc un lecteur qui répondrait toujours « Wii » passerait le
        // test au-dessus sans rien distinguer.
        assert_eq!(Console::from_header(GAMECUBE), Console::GameCube);
    }

    #[test]
    fn silence_is_not_a_gamecube() {
        // Un outil qui n'a pas pu démarrer ne prouve rien. Répondre « GameCube »
        // ferait proposer des sauvegardes de carte mémoire à un jeu Wii, qui n'en
        // a pas: exactement le mensonge que ce module existe pour éviter.
        assert_eq!(Console::from_header(""), Console::Unknown);
        assert_eq!(
            Console::from_header("docker: cannot connect to the daemon"),
            Console::Unknown
        );
    }

    #[test]
    fn a_field_added_later_changes_nothing() {
        // La règle cherche UNE ligne nommée, elle ne compte pas les autres: une
        // version de l'outil qui en ajoute ne doit pas changer le verdict.
        let richer = format!("{GAMECUBE}Disc Number: 0\nApploader Date: 2004/03/03\n");
        assert_eq!(Console::from_header(&richer), Console::GameCube);
    }

    /// Le manifeste que le dépôt porte, relu à chaque compilation des tests.
    const MANIFEST: &str = include_str!("../../../../consoles/consoles.json");

    /// Tout ce qui sépare le manifeste de ce que ce crate décide, nommé.
    ///
    /// Une liste plutôt qu'un `assert` par champ: le jumeau négatif ci-dessous
    /// doit pouvoir exiger QUELLE divergence a été vue, et un test qui s'arrête
    /// au premier écart ne dirait rien des suivants.
    fn disagreements(manifest: &serde_json::Value) -> Vec<String> {
        let mut found = Vec::new();
        let Some(entries) = manifest["consoles"].as_array() else {
            return vec!["le manifeste n'a pas de liste « consoles »".into()];
        };
        let codes: Vec<&str> = entries.iter().filter_map(|e| e["code"].as_str()).collect();
        let known: Vec<&str> = Console::KNOWN.iter().map(|c| c.code()).collect();
        if codes != known {
            found.push(format!(
                "consoles du manifeste {codes:?}, du crate {known:?}"
            ));
        }
        for entry in entries {
            let code = entry["code"].as_str().unwrap_or("");
            let Some(console) = Console::from_code(code) else {
                found.push(format!("{code}: aucune variante de Console"));
                continue;
            };
            for (what, manifest, crate_says) in compared(console, entry) {
                if manifest != crate_says {
                    found.push(format!(
                        "{code}.{what}: manifeste {manifest}, crate {crate_says}"
                    ));
                }
            }
        }
        found
    }

    /// Chaque champ du manifeste, à côté de ce que le crate décide, écrits tous
    /// deux en JSON pour que la comparaison ne dépende d'aucun format choisi ici.
    fn compared(console: Console, entry: &serde_json::Value) -> Vec<(String, String, String)> {
        let json = |value: serde_json::Value| value.to_string();
        let adapter = console.adapter();
        let form = &entry["form"];
        let mut pairs = vec![
            (
                "players",
                json(entry["players"].clone()),
                json(console.player_limit().into()),
            ),
            (
                "input",
                json(entry["input"].clone()),
                json(console.input_frame().code().into()),
            ),
            (
                "form.kind",
                json(form["kind"].clone()),
                json(
                    if adapter.is_some() {
                        "external"
                    } else {
                        "internal"
                    }
                    .into(),
                ),
            ),
            (
                "form.script",
                json(form["script"].clone()),
                json(adapter.map(|a| a.script).into()),
            ),
            (
                "form.script_env",
                json(form["script_env"].clone()),
                json(adapter.map(|a| a.script_env).into()),
            ),
            (
                "form.config_env",
                json(form["config_env"].clone()),
                json(adapter.map(|a| a.config_env).into()),
            ),
            (
                "lock",
                json(entry["lock"].clone()),
                json(console.lock_group().map(LockGroup::code).into()),
            ),
            (
                "art",
                json(entry["art"].clone()),
                json(console.art_source().code().into()),
            ),
            (
                "registration",
                json(entry["registration"].clone()),
                json(console.registration().code().into()),
            ),
            (
                "extensions",
                json(entry["extensions"].clone()),
                json(console.extensions().into()),
            ),
            (
                "folder",
                json(entry["folder"].clone()),
                json(console.folder().into()),
            ),
            (
                "playable",
                json(entry["playable"].clone()),
                json(console.playable().into()),
            ),
            (
                "experimental",
                json(entry["experimental"].clone()),
                json(console.experimental().into()),
            ),
        ];
        // Le seul conteneur que le crate lit: « folder », un jeu qui est un
        // dossier (ADR D22, la PS4 au 2 décembre 2026). « god » (la Xbox 360)
        // n'est lu par rien ici, donc pas comparé: le comparer obligerait le
        // crate à décrire une forme qu'aucun de ses chemins ne sait ouvrir.
        let folder_listed = entry["containers"]
            .as_array()
            .is_some_and(|listed| listed.iter().any(|it| it == "folder"));
        pairs.push((
            "containers.folder",
            json(folder_listed.into()),
            json(console.folder_games().into()),
        ));
        // L'appareil imposé par la trame Pro est la liste entière du manifeste.
        if let Some(device) = console.input_frame().device() {
            pairs.push((
                "devices",
                json(entry["devices"].clone()),
                json(vec![device].into()),
            ));
        }
        pairs
            .into_iter()
            .map(|(what, manifest, crate_says)| (what.to_owned(), manifest, crate_says))
            .collect()
    }

    #[test]
    fn the_manifest_and_the_enum_agree() -> Result<(), Box<dyn std::error::Error>> {
        let manifest: serde_json::Value = serde_json::from_str(MANIFEST)?;
        assert_eq!(disagreements(&manifest), Vec::<String>::new());
        Ok(())
    }

    /// Le jumeau: un contrôle qui ne verrait rien passerait aussi le test du
    /// dessus. Une console ajoutée au seul manifeste, et un verrou changé au seul
    /// manifeste, doivent chacun être nommés.
    #[test]
    fn a_console_or_a_capability_changed_on_one_side_is_named()
    -> Result<(), Box<dyn std::error::Error>> {
        let mut extra: serde_json::Value = serde_json::from_str(MANIFEST)?;
        if let Some(entries) = extra["consoles"].as_array_mut() {
            entries.push(serde_json::json!({"code": "fake", "players": 4}));
        }
        let found = disagreements(&extra);
        assert!(
            found
                .iter()
                .any(|it| it == "fake: aucune variante de Console"),
            "{found:?}"
        );

        let mut unlocked: serde_json::Value = serde_json::from_str(MANIFEST)?;
        unlocked["consoles"][3]["lock"] = serde_json::Value::Null;
        let found = disagreements(&unlocked);
        assert_eq!(
            found,
            ["switch2.lock: manifeste null, crate \"switch\""],
            "seul le verrou de la Switch 2 diffère"
        );

        // La mention « expérimental » de la Xbox 360 remise au seul manifeste:
        // le comparateur doit la nommer, sinon le test du dessus ne garde pas
        // ce champ.
        let marked: serde_json::Value = {
            let mut it: serde_json::Value = serde_json::from_str(MANIFEST)?;
            it["consoles"][4]["experimental"] = serde_json::Value::Bool(true);
            it
        };
        assert_eq!(
            disagreements(&marked),
            ["x360.experimental: manifeste true, crate false"]
        );

        // La même mention remise à la seule PS3 du manifeste, cherchée par son
        // code: le 4 décembre 2026, les trois PlayStation l'ont perdue, et le
        // comparateur doit nommer celle qu'on lui rendrait d'un seul côté.
        let mut ps3: serde_json::Value = serde_json::from_str(MANIFEST)?;
        entry_of(&mut ps3, "ps3")?["experimental"] = serde_json::Value::Bool(true);
        assert_eq!(
            disagreements(&ps3),
            ["ps3.experimental: manifeste true, crate false"]
        );
        Ok(())
    }

    /// Une entrée du manifeste, cherchée par son code et pas par sa place: un
    /// jumeau écrit avec un indice changerait de console le jour d'un ajout.
    fn entry_of<'m>(
        manifest: &'m mut serde_json::Value,
        code: &str,
    ) -> Result<&'m mut serde_json::Value, Box<dyn std::error::Error>> {
        manifest["consoles"]
            .as_array_mut()
            .ok_or("le manifeste n'a pas de liste « consoles »")?
            .iter_mut()
            .find(|entry| entry["code"] == code)
            .ok_or_else(|| format!("{code} absente du manifeste").into())
    }

    /// Le jumeau du conteneur « folder », dans les deux sens. Sans lui, la
    /// comparaison ajoutée pourrait lire un champ vide des deux côtés et
    /// passer: un dossier PS4 inscrit sans que le manifeste le dise, ou une
    /// Xbox 360 à qui le seul manifeste prêterait des jeux en dossier.
    #[test]
    fn a_folder_container_changed_on_one_side_is_named() -> Result<(), Box<dyn std::error::Error>> {
        let mut without: serde_json::Value = serde_json::from_str(MANIFEST)?;
        entry_of(&mut without, "ps4")?["containers"] = serde_json::json!([]);
        assert_eq!(
            disagreements(&without),
            ["ps4.containers.folder: manifeste false, crate true"]
        );

        let mut with: serde_json::Value = serde_json::from_str(MANIFEST)?;
        entry_of(&mut with, "x360")?["containers"] = serde_json::json!(["god", "folder"]);
        assert_eq!(
            disagreements(&with),
            ["x360.containers.folder: manifeste true, crate false"]
        );
        Ok(())
    }

    /// Les consoles que la page dit à l'essai: la Switch 2 seule depuis le
    /// 4 décembre 2026. Les trois PlayStation l'étaient depuis leur entrée le
    /// 2 décembre 2026; elles perdent la mention le 4, à la demande du
    /// propriétaire, après la preuve du labo et celle d'une vraie salle du
    /// 3 décembre. La Xbox 360 l'a perdue le 22 novembre 2026. La Switch 2 la
    /// garde: c'est le jumeau qui prouve que la mention existe encore, et pas
    /// qu'elle est tombée pour tout le monde.
    #[test]
    fn only_the_switch_2_is_still_marked() {
        let marked: Vec<&str> = Console::KNOWN
            .into_iter()
            .filter(|console| console.experimental())
            .map(Console::code)
            .collect();
        assert_eq!(marked, ["switch2"]);
        for console in [
            Console::PlayStation2,
            Console::PlayStation3,
            Console::PlayStation4,
            Console::Xbox360,
            Console::Switch,
        ] {
            assert!(!console.experimental(), "{console:?}");
        }
        assert!(Console::Switch2.experimental());
        // Un disque muet n'est pas une console: aucune mention.
        assert!(!Console::Unknown.experimental());
    }

    /// La PS2 est jouable depuis le 3 décembre 2026: Budokai Tenkaichi 3 joué à
    /// deux au labo par l'adaptateur (manifeste, `why.playable`). Elle était
    /// décrite et pas jouable depuis le 2 décembre; la PS3 et la PS4 l'étaient
    /// déjà. Aucune console connue n'est plus refusée.
    #[test]
    fn the_playstation_2_is_playable_since_its_proof() {
        let playable: Vec<(&str, bool)> = ["ps2", "ps3", "ps4"]
            .into_iter()
            .map(|code| {
                (
                    code,
                    Console::from_code(code).is_some_and(Console::playable),
                )
            })
            .collect();
        assert_eq!(playable, [("ps2", true), ("ps3", true), ("ps4", true)]);
        assert!(Console::KNOWN.into_iter().all(Console::playable));
        // Elle passe par son adaptateur, avec sa forme de titre.
        let ps2 = Console::from_code("ps2");
        assert_eq!(
            ps2.and_then(Console::adapter).map(|adapter| adapter.script),
            Some("docker/ps2-room.py")
        );
        assert!(ps2.is_some_and(|console| console.valid_title("SLES_549.45")));
    }

    /// Le jumeau: plus aucune console ne rend `playable()` faux, mais le champ
    /// reste gardé. Un manifeste qui remettrait la PS2 à faux sans le crate (ou
    /// l'inverse) est nommé, au lieu d'ouvrir une salle que la page grise.
    #[test]
    fn a_playable_value_changed_on_one_side_is_named() -> Result<(), Box<dyn std::error::Error>> {
        let mut closed: serde_json::Value = serde_json::from_str(MANIFEST)?;
        entry_of(&mut closed, "ps2")?["playable"] = serde_json::Value::Bool(false);
        assert_eq!(
            disagreements(&closed),
            ["ps2.playable: manifeste false, crate true"]
        );
        Ok(())
    }

    /// Les cinq sens de l'ancien `is_switch()`, tenus séparément. Le cas qui a
    /// motivé la séparation: une console qui parle la trame Pro ne prend pas
    /// pour autant le verrou Switch.
    #[test]
    fn the_pro_frame_does_not_bring_the_switch_lock() {
        assert_eq!(Console::Xbox360.input_frame(), InputFrame::Pro);
        assert_eq!(Console::Xbox360.lock_group(), None);
        // Le jumeau: les deux Switch le prennent toujours.
        assert_eq!(Console::Switch.lock_group(), Some(LockGroup::Switch));
        assert_eq!(Console::Switch2.lock_group(), Some(LockGroup::Switch));
        // Un disque inconnu reste sur le chemin Dolphin, comme avant.
        assert_eq!(Console::Unknown.input_frame(), InputFrame::Dolphin);
        assert_eq!(Console::Unknown.adapter(), None);
        assert!(Console::Unknown.playable());
        assert!(Console::Xbox360.playable());
        assert_eq!(Console::from_code("?"), None);
        // Les trois PlayStation parlent la trame Pro sans prendre le verrou
        // (manifeste, `lock` nul: deux salles PlayStation ensemble n'ont pas
        // été mesurées, et aucun verrou n'a été décidé le 2 décembre 2026).
        for code in ["ps2", "ps3", "ps4"] {
            let console = Console::from_code(code);
            assert_eq!(
                console.map(Console::input_frame),
                Some(InputFrame::Pro),
                "{code}"
            );
            assert_eq!(console.map(Console::lock_group), Some(None), "{code}");
        }
    }

    /// Chaque console a la forme de titre de sa propre famille. Le worker
    /// exigeait 16 chiffres pour tout adaptateur: un titre Xbox 360 (8 chiffres,
    /// celui de Sonic est 534507D6) aurait été refusé, et un titre Switch accepté
    /// pour une Xbox 360.
    #[test]
    fn each_console_accepts_only_its_own_title_shape() {
        assert!(Console::Xbox360.valid_title("534507D6"));
        assert!(Console::Xbox360.valid_title("534507d6"));
        assert!(!Console::Xbox360.valid_title("0100BDE00862A000"));
        assert!(!Console::Xbox360.valid_title("534507G6"));
        assert!(!Console::Xbox360.valid_title("534507D"));
        assert!(Console::Switch.valid_title("0100BDE00862A000"));
        assert!(!Console::Switch.valid_title("0100BDE00862A800"));
        assert!(!Console::Switch.valid_title("534507D6"));
        assert!(Console::Switch2.valid_title("0400486024DEC000"));
        assert!(!Console::GameCube.valid_title("534507D6"));
        assert!(!Console::Unknown.valid_title("0100BDE00862A000"));
        assert!(!Console::Switch.valid_title("BLES01951"));
        assert!(!Console::Xbox360.valid_title("BLES01951"));
        assert!(!Console::Xbox360.valid_title("SLES_549.45"));
    }

    /// Les formes décidées le 2 décembre 2026, en ASCII seulement et sur
    /// tout le titre. Chaque ligne nomme la console par son code: une console
    /// absente du crate rend `None`, et la ligne échoue sur son nom.
    #[test]
    fn each_playstation_accepts_only_its_own_title_shape() {
        for (code, title, valid) in [
            ("ps2", "SLES_549.45", true),
            ("ps2", "slus_200.62", true),
            // La forme de PCSX2, avec un tiret: pas celle que l'import écrit.
            ("ps2", "SLES-54945", false),
            ("ps2", "SLES_549.45\n", false),
            ("ps2", "SLES_549,45", false),
            ("ps2", "SLES_5４9.45", false),
            ("ps2", "ÉLE_549.45", false),
            ("ps2", "BLES01951", false),
            ("ps2", "0100BDE00862A000", false),
            ("ps3", "BLES01951", true),
            ("ps3", "bles01951", true),
            ("ps3", "SLES_549.45", false),
            ("ps3", "534507D6", false),
            ("ps3", "BLES0195", false),
            ("ps3", "BLES0195١", false),
            ("ps3", "BLES01951 ", false),
            ("ps4", "CUSA20499", true),
            ("ps4", "cusa20499", true),
            ("ps4", "CUSA20499-UPDATE", false),
            ("ps4", "../CUSA2049", false),
            ("ps4", "CUSA204990", false),
            ("ps4", "SLES_549.45", false),
        ] {
            let said = Console::from_code(code).map(|console| console.valid_title(title));
            assert_eq!(said, Some(valid), "{code} {title:?}");
        }
    }

    /// Les titres que le salon relit aussi (`control/tests/test_titres.py`).
    ///
    /// Le salon écrit la même règle en Python (`nel3ab_control.consoles`), pour
    /// garder le titre d'un jeu au catalogue, relier une sauvegarde à son jeu et
    /// refuser un doublon. Une règle recopiée diverge sans bruit: le 22 novembre
    /// 2026, le salon exigeait encore 16 chiffres et jetait le titre de Sonic.
    const TITLE_VECTORS: &str = include_str!("../../../../consoles/titres-vecteurs.json");

    /// Chaque vecteur que `valid_title` ne suit pas, nommé. « ? » est la réponse
    /// d'un disque muet: `Console::Unknown`, que `from_code` ne rend jamais.
    fn title_disagreements(vectors: &serde_json::Value) -> Vec<String> {
        let Some(list) = vectors["vecteurs"].as_array() else {
            return vec!["le fichier n'a pas de liste « vecteurs »".into()];
        };
        let mut found = Vec::new();
        for vector in list {
            let code = vector["console"].as_str().unwrap_or("");
            let (Some(title), Some(valid)) = (vector["titre"].as_str(), vector["valide"].as_bool())
            else {
                found.push(format!("{vector}: « titre » ou « valide » absent"));
                continue;
            };
            let console = if code == "?" {
                Console::Unknown
            } else if let Some(console) = Console::from_code(code) {
                console
            } else {
                found.push(format!("{code}: aucune variante de Console"));
                continue;
            };
            let said = console.valid_title(title);
            if said != valid {
                found.push(format!("{code} {title:?}: vecteur {valid}, crate {said}"));
            }
        }
        found
    }

    #[test]
    fn the_title_vectors_shared_with_the_salon_hold() -> Result<(), Box<dyn std::error::Error>> {
        let vectors: serde_json::Value = serde_json::from_str(TITLE_VECTORS)?;
        let list = vectors["vecteurs"].as_array().ok_or("vecteurs absents")?;
        // Une boucle sur une liste lue commence par affirmer que la liste n'est
        // pas vide: sinon elle passe sans rien vérifier.
        assert!(list.len() >= 20, "{} vecteurs seulement", list.len());
        // Chaque console a ses vecteurs, et chacune qui porte un titre en a un
        // accepté: un fichier qui l'oublierait ne la lierait plus au salon.
        for console in Console::KNOWN {
            let mine: Vec<&serde_json::Value> = list
                .iter()
                .filter(|v| v["console"].as_str() == Some(console.code()))
                .collect();
            assert!(!mine.is_empty(), "{}: aucun vecteur", console.code());
            let accepted = mine.iter().any(|v| v["valide"].as_bool() == Some(true));
            assert_eq!(
                accepted,
                console.registration() == Registration::Sidecar,
                "{}: un titre accepté si et seulement si la console s'inscrit par fiche",
                console.code()
            );
        }
        assert_eq!(title_disagreements(&vectors), Vec::<String>::new());
        Ok(())
    }

    /// Le jumeau: un contrôle qui ne verrait rien passerait aussi le test du
    /// dessus. Un vecteur changé au seul fichier est nommé, et lui seul.
    #[test]
    fn a_title_vector_changed_on_one_side_is_named() -> Result<(), Box<dyn std::error::Error>> {
        let mut vectors: serde_json::Value = serde_json::from_str(TITLE_VECTORS)?;
        let list = vectors["vecteurs"]
            .as_array_mut()
            .ok_or("vecteurs absents")?;
        let sonic = list
            .iter_mut()
            .find(|v| v["console"] == "x360" && v["titre"] == "534507D6")
            .ok_or("le vecteur de Sonic manque")?;
        sonic["valide"] = serde_json::Value::Bool(false);
        assert_eq!(
            title_disagreements(&vectors),
            ["x360 \"534507D6\": vecteur false, crate true"]
        );
        Ok(())
    }

    #[test]
    fn registered_switch2_reaches_the_catalogue_without_a_dolphin_header()
    -> Result<(), Box<dyn std::error::Error>> {
        let dir = tempfile::tempdir()?;
        let path = dir.path().join("zelda.nup");
        std::fs::write(&path, b"NUP registration fixture")?;
        std::fs::write(
            dir.path().join("unregistered.nup"),
            b"not a registered game",
        )?;
        assert!(crate::library::scan(dir.path()).is_empty());
        std::fs::write(
            dir.path().join("zelda.nup.nel3ab.json"),
            r#"{"console":"switch2","name":"Ocarina of Time","title":"0400486024DEC000"}"#,
        )?;
        let library = crate::library::scan(dir.path());
        assert_eq!(library.len(), 1);
        let discs = super::discs(&library, Path::new("/unavailable/dolphin-tool"), dir.path());
        assert_eq!(discs[0].console, Console::Switch2);
        assert_eq!(discs[0].title.as_deref(), Some("0400486024dec000"));
        let catalogue: serde_json::Value = serde_json::from_str(&crate::library::catalogue_json(
            &library,
            &[],
            &[discs[0].console],
            Some(0),
            1,
        ))?;
        assert_eq!(catalogue["roms"][0]["console"], "switch2");
        assert_eq!(catalogue["players"], 1);
        // Le titre inscrit voyage, en minuscules comme les dossiers de
        // sauvegarde qui portent son nom.
        assert_eq!(catalogue["roms"][0]["title_id"], "0400486024dec000");
        Ok(())
    }

    /// Un `dolphin-tool` de remplacement qui laisse une trace à chaque appel et
    /// répond comme pour un disque GameCube.
    fn tracing_tool(dir: &Path) -> Result<(PathBuf, PathBuf), Box<dyn std::error::Error>> {
        use std::os::unix::fs::PermissionsExt as _;
        let trace = dir.join("appels-de-l-outil");
        let tool = dir.join("dolphin-tool");
        std::fs::write(
            &tool,
            format!(
                "#!/bin/sh\necho \"$3\" >> '{}'\nprintf 'Game ID: GMPP01\\nRegion: PAL\\n'\n",
                trace.display()
            ),
        )?;
        std::fs::set_permissions(&tool, std::fs::Permissions::from_mode(0o755))?;
        Ok((tool, trace))
    }

    /// Un `.iso` PS2 ou PS3 suivi de sa fiche est un jeu de cette console, et
    /// `dolphin-tool` n'est jamais appelé pour lui: l'extension est partagée
    /// avec la GameCube, la Wii et la Xbox 360, et seule la fiche décide
    /// (décidé le 2 décembre 2026). Un dossier PS4 suivi de la sienne aussi.
    /// Le jumeau: un `.iso` sans fiche reste sur le chemin de Dolphin, et la
    /// trace prouve que l'outil de remplacement aurait vu un appel.
    #[test]
    fn a_registered_playstation_game_never_asks_dolphin() -> Result<(), Box<dyn std::error::Error>>
    {
        let dir = tempfile::tempdir()?;
        let games = dir.path().join("jeux");
        std::fs::create_dir(&games)?;
        let (tool, trace) = tracing_tool(dir.path())?;
        std::fs::write(games.join("Budokai.iso"), b"PS2 disc fixture")?;
        std::fs::write(
            games.join("Budokai.iso.nel3ab.json"),
            r#"{"console":"ps2","name":"Budokai Tenkaichi 3","title":"SLES_549.45"}"#,
        )?;
        std::fs::write(games.join("Naruto.iso"), b"PS3 disc fixture")?;
        std::fs::write(
            games.join("Naruto.iso.nel3ab.json"),
            r#"{"console":"ps3","name":"Naruto Storm 3","title":"BLES01951"}"#,
        )?;
        std::fs::create_dir(games.join("CUSA20499"))?;
        std::fs::write(
            games.join("CUSA20499.nel3ab.json"),
            r#"{"console":"ps4","name":"Cuphead","title":"CUSA20499"}"#,
        )?;
        std::fs::write(games.join("Melee.iso"), b"GameCube disc fixture")?;

        let library = crate::library::scan(&games);
        let found: Vec<(&str, String)> = library
            .iter()
            .map(|rom| rom.file.as_str())
            .zip(
                super::discs(&library, &tool, dir.path())
                    .into_iter()
                    .map(|disc| {
                        format!(
                            "{} {}",
                            disc.console.code(),
                            disc.title.as_deref().unwrap_or("-")
                        )
                    }),
            )
            .collect();

        assert_eq!(
            found,
            [
                ("Budokai.iso", "ps2 sles_549.45".to_owned()),
                ("CUSA20499", "ps4 cusa20499".to_owned()),
                ("Melee.iso", "gc -".to_owned()),
                ("Naruto.iso", "ps3 bles01951".to_owned()),
            ]
        );
        let asked = std::fs::read_to_string(&trace)?;
        assert_eq!(
            asked.lines().collect::<Vec<_>>(),
            [games.join("Melee.iso").to_string_lossy()],
            "l'outil n'est appelé que pour le disque sans fiche"
        );
        let consoles: Vec<Console> = super::consoles(&library, &tool, dir.path());
        let catalogue: serde_json::Value = serde_json::from_str(&crate::library::catalogue_json(
            &library,
            &[],
            &consoles,
            None,
            4,
        ))?;
        assert_eq!(catalogue["roms"][1]["console"], "ps4");
        assert_eq!(catalogue["roms"][1]["key"], "CUSA20499");
        assert_eq!(catalogue["roms"][1]["title_id"], "cusa20499");
        assert_eq!(catalogue["roms"][3]["title_id"], "bles01951");
        Ok(())
    }
}
