//! The session worker binary.
//!
//! # Architectural rule (mirrors "NO logic in routes")
//!
//! **This binary contains orchestration ONLY.** Every behaviour lives in a
//! library crate, so it can be tested without spawning a process, a GPU or a
//! network. If a function here does more than wire two crates together, it
//! belongs in a crate instead.
//!
//! What it wires, as of M3:
//!
//! ```text
//! emulator ──frame──▶ encoder::vulkan ──NV12──▶ encoder::av ──H.264──▶ transport ──▶ browser
//!    ▲                                                                                  │
//!    └────────────────────────── InputFrame ────────────────────────────────────────────┘
//! ```

#![forbid(unsafe_code)]

use std::net::SocketAddr;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, Instant};

use anyhow::{Context as _, Result, bail};
use nel3ab_emulator::lifecycle::Health;
use nel3ab_emulator::nap::{self, Nap, tell_docker};
use nel3ab_emulator::rumble::RumbleTap;
use nel3ab_emulator::saves;
use nel3ab_emulator::{
    CHUNK_BYTES, DolphinConfig, Rom, Session, SlotSet, SoundTap, VideoBackend, catalogue_json,
    scan_libraries,
};
use nel3ab_encoder::av::Encoder;
use nel3ab_encoder::frame_source::{FrameListener, FrameSource};
use nel3ab_encoder::protocol::FrameDescriptor;
use nel3ab_encoder::va::DEFAULT_RENDER_NODE;
use nel3ab_encoder::vulkan::Context;
use nel3ab_encoder::vulkan::convert::{Converter, Ownership, Source};
use nel3ab_encoder::vulkan::image::{ImportedFrame, Nv12Target};
use nel3ab_protocol::{PlayerSlot, SaveChoice, SaveNumber};
use nel3ab_telemetry::Timings;
use nel3ab_transport::{BrowserServer, OwnerSeat, Packet};
use tracing_subscriber::EnvFilter;

/// The page served at `/`. Compiled in rather than read at run time: a worker
/// that could not find its own UI at start-up is a worker that fails in a way
/// nobody sees until a player opens a tab.
///
/// Built by `just front` from `front/`, which writes this file directly and
/// inlines the script and the styles into it. The file is committed so a build
/// of the worker never needs node, and `just front-check` fails when it no
/// longer matches the sources beside it.
const PAGE: &str = include_str!("page/index.html");

/// Constant quantiser. Fixed for now — rate control is a later decision, and one
/// that wants a real network to react to before it is written.
const QP: u32 = 26;

/// A wait past which the emulator is not merely late but stopped.
///
/// Fifteen frames. A busy frame overruns its 16.7 ms budget often enough that a
/// tighter threshold would name every hiccup; a quarter of a second is a hole
/// nobody can miss on screen.
const STALL: Duration = Duration::from_millis(250);

fn main() -> Result<()> {
    init_tracing();
    let shutdown = nel3ab_emulator::lifecycle::Shutdown::listen()?;
    tracing::info!(
        version = env!("CARGO_PKG_VERSION"),
        "nel3ab worker starting"
    );

    let settings = Settings::from_environment()?;
    if run(&settings, &shutdown.flag())? {
        tracing::info!("la salle est fermée, le service ne doit pas la relancer");
        std::process::exit(FERMEE);
    }
    Ok(())
}

/// Le code de sortie qui dit au service « ne me relance pas ».
///
/// Le worker sort AUSSI à chaque changement de jeu, et il veut être relancé
/// dessus: c'est le mécanisme depuis le début. Les deux sorties se ressemblent
/// et n'ont pas du tout les mêmes suites, donc c'est le code qui les distingue.
/// L'unité le nomme dans `RestartPreventExitStatus`.
const FERMEE: i32 = 42;

/// Everything the worker needs, and where each piece comes from.
struct Settings {
    rom: PathBuf,
    /// Where this machine keeps its games.
    /// Les dossiers où sont les jeux, dans l'ordre où on les balaie.
    ///
    /// Plusieurs, séparés par `:` comme un `PATH`, parce qu'une console par
    /// dossier est la façon dont ces collections se rangent. Un dossier qui
    /// n'existe pas est un dossier vide, pas une erreur: la salle démarre avec
    /// ce qu'elle trouve.
    rom_dirs: Vec<PathBuf>,
    dolphin: PathBuf,
    /// Où trouver `dolphin-tool`, qui sait ouvrir un disque compressé.
    ///
    /// Séparé de `dolphin` parce que ce n'est pas le même programme et qu'il ne
    /// se lance pas pareil: l'émulateur monte un répertoire de session et une
    /// carte graphique, l'outil ne veut qu'un fichier et un dossier de sortie.
    dolphin_tool: PathBuf,
    /// Où les jaquettes déjà lues sont gardées.
    ///
    /// Hors du répertoire de session, qui est effacé au redémarrage: ce cache
    /// n'a d'intérêt que s'il survit, puisque changer de jeu redémarre le worker.
    art_dir: PathBuf,
    session_dir: PathBuf,
    /// Où écrire la bibliothèque pour le salon, qui la lit sans salle ouverte
    /// (ADR D24). Par défaut DANS le répertoire de session, jamais à côté: un
    /// essai qui donne un répertoire jetable n'écrit donc rien hors de lui.
    library_file: PathBuf,
    personal_save_root: PathBuf,
    /// Le fichier qui tient LA place de la Switch, pour toute la machine.
    ///
    /// Partagé par toutes les salles, contrairement au répertoire de session.
    /// Voir `lock::take_switch`, qui porte la raison complète.
    switch_lock: PathBuf,
    bind: SocketAddr,
    render_node: PathBuf,
    /// Où le plan de contrôle dit qui décide du jeu.
    ///
    /// Un autre port que celui des pages, et ce n'est pas un détail: le proxy
    /// envoie `/` au serveur de pages, donc tout chemin qu'il sert est joignable
    /// depuis un navigateur. Celui-ci n'est relayé par rien, donc seul un
    /// processus de la machine peut l'atteindre.
    control_bind: SocketAddr,
    /// How many ports this room serves.
    ///
    /// Fixed for the session because Dolphin reads which ports hold a controller
    /// when it boots. It is not four by default, and that is deliberate: an
    /// unserved port holding a phantom pad changes what the GAME does — a
    /// four-player title can open four split-screen viewports for one player.
    /// A room for friends says so; a room for one should look like one console
    /// with one controller in it.
    players: PlayerSlot,
    /// Un clip à rejouer à la place de Dolphin, pour le banc de liaison.
    ///
    /// Jamais posé par une salle: seul `just banc-liaison` le donne, à un worker
    /// qu'il lance lui-même sur des ports et un dossier jetables.
    banc_clip: Option<PathBuf>,
}

impl Settings {
    /// Read from the environment, with the values lgf actually uses as
    /// defaults. A config file belongs with the control plane in M4; inventing
    /// one now would be a format to migrate later for no gain today.
    fn from_environment() -> Result<Self> {
        let home = std::env::var("HOME").unwrap_or_else(|_| "/root".to_owned());
        let repo = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let session_dir = env_path("NEL3AB_SESSION_DIR").unwrap_or_else(|| {
            env_path("HOME")
                .unwrap_or_else(|| PathBuf::from("."))
                .join(".local/state/nel3ab/session")
        });
        Ok(Self {
            library_file: env_path("NEL3AB_CATALOGUE")
                .unwrap_or_else(|| session_dir.join("catalogue.json")),
            personal_save_root: env_path("NEL3AB_PERSONAL_SAVE_ROOT").unwrap_or_else(|| {
                env_path("NEL3AB_SESSION_DIR")
                    .unwrap_or_else(|| PathBuf::from(&home).join(".local/state/nel3ab/session"))
                    .join("personal-saves")
            }),
            switch_lock: env_path("NEL3AB_SWITCH_LOCK")
                .unwrap_or_else(|| PathBuf::from(&home).join(".local/state/nel3ab/switch.lock")),
            rom: env_path("NEL3AB_ROM")
                .unwrap_or_else(|| PathBuf::from(&home).join("roms/gc/Super Smash Bros Melee.rvz")),
            rom_dirs: env_dirs("NEL3AB_ROM_DIR").unwrap_or_else(|| {
                vec![
                    PathBuf::from(&home).join("roms/gc"),
                    PathBuf::from(&home).join("roms/wii"),
                ]
            }),
            dolphin: env_path("NEL3AB_DOLPHIN")
                .unwrap_or_else(|| repo.join("docker/dolphin-in-docker.sh")),
            dolphin_tool: env_path("NEL3AB_DOLPHIN_TOOL")
                .unwrap_or_else(|| repo.join("docker/dolphin-tool-in-docker.sh")),
            art_dir: env_path("NEL3AB_ART_DIR").unwrap_or_else(|| {
                env_path("XDG_CACHE_HOME")
                    .unwrap_or_else(|| PathBuf::from(&home).join(".cache"))
                    .join("nel3ab/banners")
            }),
            // PAS dans /tmp, et c'est le constat le plus grave de l'audit du
            // 18 août 2026.
            //
            // Dolphin écrit ses CARTES MÉMOIRE ici. La règle de ménage de cette
            // machine commence par un `D` majuscule, ce qui veut dire « vider le
            // contenu au démarrage »: chaque redémarrage effaçait les coupes
            // débloquées et les records de tout le monde, sans que rien ne le
            // dise. On l'aurait découvert à la partie suivante, sans pouvoir le
            // relier à un redémarrage de la veille.
            //
            // Le dossier d'état est le même que celui des pseudos et du journal
            // des séances, pour la même raison: ce qui appartient aux joueurs
            // doit leur survivre.
            session_dir,
            // Loopback, not every interface, and this is a security decision
            // rather than a default left in place.
            //
            // On `0.0.0.0` the room was reachable three ways: through the
            // Tailscale proxy, directly from any tailnet peer, and directly from
            // the whole home network — the firewall carries `ALLOW IN from
            // 192.168.1.0/24`, so a guest's phone on the Wi-Fi could watch and
            // take a controller. Bound here, the proxy is the only way in.
            //
            // It costs nothing anybody was using: the direct port is plain HTTP,
            // and without TLS the browser refuses the Gamepad API, so nobody
            // could play through it. Local tests and the benchmark reach
            // `localhost` and are unaffected.
            //
            // What it BUYS is worth more than what it closes. Tailscale's proxy
            // hands the worker `Tailscale-User-Login`, the authenticated identity
            // of the peer — measured, not assumed. That header is only evidence
            // if nothing else can write it, which is exactly what binding here
            // guarantees. M4's accounts start from a name we already have.
            //
            // Measured before choosing this: the proxy costs 0.10 ms per frame
            // at the median (0.23 at p99, noise floor 0.014, paired comparison
            // of the same frame on both paths), and both play machines reach the
            // tailnet directly over the LAN rather than through a relay —
            // sub-millisecond on Ethernet, and on Wi-Fi inside the link's own
            // 5-to-64 ms variance. The proxy is not what anybody is feeling.
            bind: std::env::var("NEL3AB_BIND")
                .unwrap_or_else(|_| "127.0.0.1:8100".to_owned())
                .parse()
                .context("NEL3AB_BIND is not a socket address")?,
            render_node: env_path("NEL3AB_RENDER_NODE")
                .unwrap_or_else(|| PathBuf::from(DEFAULT_RENDER_NODE)),
            control_bind: std::env::var("NEL3AB_CONTROL_BIND")
                .unwrap_or_else(|_| "127.0.0.1:8101".to_owned())
                .parse()
                .context("NEL3AB_CONTROL_BIND is not a socket address")?,
            players: players_from_environment()?,
            banc_clip: env_path("NEL3AB_BANC_CLIP"),
        })
    }
}

/// Reads `NEL3AB_PLAYERS`, refusing anything a room cannot be.
///
/// A bad value stops the worker rather than being rounded into range: a room
/// silently serving one port when four were asked for is a bug discovered by
/// three people who cannot play.
fn players_from_environment() -> Result<PlayerSlot> {
    let Some(raw) = std::env::var_os("NEL3AB_PLAYERS") else {
        // Four, which is what "a room" means here. It was one for a while, on
        // the theory that an unserved port holding a phantom pad changes what
        // the game does — and the cost of that caution was a player locked out
        // of his own room by the single seat, twice over: once by his second
        // machine, once by a ghost the proxy was holding open. A phantom pad is
        // a game that behaves oddly; a full room is a game nobody can play.
        return PlayerSlot::new(4).map_err(|error| anyhow::anyhow!("{error}"));
    };
    let text = raw.to_string_lossy();
    let count: u8 = text
        .trim()
        .parse()
        .with_context(|| format!("NEL3AB_PLAYERS is not a number: {text}"))?;
    PlayerSlot::new(count).map_err(|error| anyhow::anyhow!("NEL3AB_PLAYERS: {error}"))
}

/// Where the room remembers which game it was told to boot.
///
/// Dans le dossier de session. Ce commentaire disait que le choix était oublié
/// au redémarrage de la machine, et que c'était la bonne façon de faire: une
/// salle qui revient repart sur son jeu par défaut. **La décision est
/// inversée**, parce que le dossier de session a quitté `/tmp` le 18 août 2026
/// pour que les cartes mémoire survivent, et que le choix vit dedans.
///
/// Ce qu'on perd: une machine qui redémarre revient sur le dernier jeu joué
/// plutôt que sur celui d'origine. Ce qu'on gagne: personne ne perd sa
/// progression. Le second vaut largement le premier, et revenir sur le dernier
/// jeu est en réalité ce qu'une salle devrait faire.
const CHOICE: &str = "chosen-rom";

/// Et le choix de sauvegarde, à côté, pour la même raison.
///
/// Il porte le texte même du champ « sauvegarde » de la ligne de lancement
/// (`0`, `1`, `2`, `0-<n>` ou `2-<n>`, sauvegardes multiples), et se relit
/// par la même lecture. Un seul fichier plutôt qu'un second pour le numéro:
/// deux fichiers écrits l'un après l'autre peuvent se contredire après une
/// coupure entre les deux, un seul ne le peut pas. Un worker d'avant écrivait
/// `0`, `1` ou `2`: ses sessions se relisent telles quelles.
const SAVE_CHOICE: &str = "chosen-save";

/// Qui a lancé, pour l'emplacement de sauvegarde personnel.
///
/// À côté du code d'emplacement plutôt que dedans: le code voyage sur le fil,
/// une identité non. Celle-ci vient du salon, qui est le seul à la certifier, et
/// ne sert qu'à composer un nom de dossier.
const SAVE_PERSON: &str = "chosen-person";
/// La manette retenue, écrite à côté du jeu et de la sauvegarde.
const PAD_CHOICE: &str = "chosen-pad";

/// Où vivent les deux sauvegardes de chaque jeu.
///
/// À côté de la session et pas dedans: le répertoire de session porte la
/// configuration de Dolphin, ses tubes nommés et ses caches, c'est-à-dire des
/// choses qu'on peut effacer sans rien perdre. Une sauvegarde ne l'est pas.
const SAVES: &str = "saves";

/// Un choix retenu dans le dossier de session, s'il est un fichier ordinaire.
///
/// Sans suivre de lien ni attendre un tube (ADR D36) : le conteneur écrit ce
/// dossier, et un tube laissé à `chosen-pad` bloquait le démarrage du worker
/// alors que le salon avait déjà répondu (relecture finale du 25 novembre
/// 2026). Quatre Kio couvrent un nom de fichier et une adresse ; au-delà, ou
/// pour autre chose qu'un fichier, le choix retombe sur son défaut.
fn kept(session_dir: &Path, name: &str) -> Option<String> {
    nel3ab_emulator::session_file::read_text(session_dir, name, KEPT_MAX)
}

/// La limite de [`kept`], que `remember_choice` relit aussi avant d'écrire :
/// une remise doit rendre ce que CE lecteur lisait, et une limite différente
/// remettrait comme absent un fichier qu'il lisait.
const KEPT_MAX: usize = 4096;

/// Which game to boot: what a player last asked for, or the default.
///
/// Remembered by FILE NAME rather than position, because a position only means
/// something while the directory is unchanged. Dropping a new game in would
/// otherwise silently boot a different one after a restart.
///
/// By file name and not by the name on screen: that one is cleaned of the
/// cataloguing dumps carry, and those rules are allowed to improve. A room must
/// not forget what it was playing because a title lost a parenthesis.
///
/// A name that no longer matches anything falls back to the default instead of
/// stopping the worker. The disk is not ours to depend on, and a room that
/// refuses to start because a file was renamed is worse than one that starts
/// with the usual game.
fn chosen_rom(session_dir: &Path, usual: &Path, library: &[Rom]) -> PathBuf {
    let Some(remembered) = kept(session_dir, CHOICE) else {
        return usual.to_path_buf();
    };
    let remembered = remembered.trim();
    library
        .iter()
        .find(|rom| rom.file == remembered)
        .map_or_else(
            || {
                tracing::warn!(
                    remembered,
                    "the remembered game is gone; booting the usual one"
                );
                usual.to_path_buf()
            },
            |rom| rom.path.clone(),
        )
}

/// Ce qu'un démarrage ouvre: le jeu, qui l'a lancé, et sa sauvegarde.
#[derive(Debug, PartialEq, Eq)]
struct Start {
    /// La salle arrive sur son menu.
    idle: bool,
    /// Le jeu retenu, ou le jeu par défaut.
    rom: PathBuf,
    /// Qui a lancé, voir [`chosen_person`].
    person: Option<String>,
    /// La sauvegarde, ou rien quand elle ne s'ouvre pas: `idle` est alors
    /// vrai, et la salle reste sur son menu.
    save: Option<ChosenSave>,
}

/// La sauvegarde qu'un démarrage ouvre.
#[derive(Debug, Clone, PartialEq, Eq)]
struct ChosenSave {
    /// Le choix retenu, lu dans `chosen-save`.
    choice: SaveChoice,
    /// Son dossier pour qui l'a lancé, par [`saves::folder_for`].
    folder: String,
}

/// Le jeu de ce démarrage, sa sauvegarde, et si la salle arrive sur son menu.
///
/// Une salle ouverte directement sur un jeu (D17): l'ordre du salon passe par
/// `remember_choice` AVANT de lire l'état et le jeu retenus, comme un
/// lancement. Dans l'autre ordre, la salle lirait le marqueur « sans jeu » que
/// le salon a posé en l'ouvrant, et l'ordre ne servirait qu'au démarrage
/// suivant. Une fonction à part plutôt que trois lignes de `run`, pour qu'un
/// essai tienne cet ordre: `run` démarre Docker.
///
/// Une sauvegarde qui ne s'ouvre pas laisse la salle sur son menu, retenu
/// pour les départs suivants: un `chosen-save` refusé par la lecture, ou un
/// numéro de 2 à 99 sans personne. Avant les numéros, un code illisible
/// retombait sur la partie neuve. Seul le worker écrit ce fichier, à partir
/// d'un choix déjà validé: une valeur refusée est un fichier abîmé, et
/// deviner pourrait ouvrir le n°1 à la place du n°3.
fn starting_game(session_dir: &Path, usual: &Path, library: &[Rom]) -> Result<Start> {
    open_on_order(library, session_dir);
    let mut idle = nel3ab_emulator::playback::Playback::read(session_dir)?
        == nel3ab_emulator::playback::Playback::Idle;
    let person = chosen_person(session_dir);
    let save = match chosen_save(session_dir, person.as_deref()) {
        Ok(save) => Some(save),
        Err(why) => {
            if !idle {
                tracing::warn!(
                    why,
                    "la sauvegarde retenue ne s'ouvre pas: la salle reste sur son menu"
                );
                nel3ab_emulator::playback::Playback::Idle.store(session_dir)?;
                idle = true;
            }
            None
        }
    };
    Ok(Start {
        idle,
        rom: chosen_rom(session_dir, usual, library),
        person,
        save,
    })
}

/// Quelle manette la salle présente, pour un disque donné.
///
/// Un jeu GameCube garde la sienne quoi qu'on ait demandé: il n'a pas de
/// Wiimote, et la question ne se pose pas. Pour un jeu Wii, c'est le choix
/// retenu, et il faut en choisir UNE: un jeu qui voit les deux compte deux
/// manettes pour une personne, et le deuxième joueur n'entre jamais.
fn chosen_pad(session_dir: &Path, disc: &nel3ab_emulator::Disc) -> nel3ab_emulator::PadKind {
    if disc.console != nel3ab_emulator::Console::Wii {
        return nel3ab_emulator::PadKind::GameCube;
    }
    let code = kept(session_dir, PAD_CHOICE)
        .and_then(|kept| kept.trim().parse::<u8>().ok())
        .unwrap_or(0);
    nel3ab_emulator::PadKind::from_code(code)
}

/// Qui a lancé la partie en cours, si quelqu'un est nommé.
///
/// Rien plutôt qu'une chaîne vide: « personne ne l'a lancée » et « elle a été
/// lancée par quelqu'un sans nom » ne sont pas la même chose, et le second
/// n'existe pas. Sans personne, l'emplacement personnel retombe sur la partie
/// neuve, ce qui n'efface rien.
fn chosen_person(session_dir: &Path) -> Option<String> {
    let named = kept(session_dir, SAVE_PERSON)?;
    let trimmed = named.trim();
    (!trimmed.is_empty()).then(|| trimmed.to_owned())
}

/// Le choix de sauvegarde retenu et son dossier, ou pourquoi il ne s'ouvre pas.
///
/// Absent, c'est `0`, le défaut d'avant les numéros: une partie neuve, ou le
/// n°1 de qui a lancé. Présent, il se lit comme le champ de la ligne de
/// lancement, sans retirer de blanc: le worker l'écrit sans. Un nom présent
/// que [`kept`] ne peut pas lire fait refuser le démarrage.
fn chosen_save(session_dir: &Path, person: Option<&str>) -> Result<ChosenSave, &'static str> {
    let choice = match kept(session_dir, SAVE_CHOICE) {
        Some(text) => SaveChoice::parse(&text).map_err(|_| "chosen-save est abîmé")?,
        None => match std::fs::symlink_metadata(session_dir.join(SAVE_CHOICE)) {
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
                SaveChoice::New(SaveNumber::FIRST)
            }
            _ => return Err("chosen-save est illisible"),
        },
    };
    let folder =
        saves::folder_for(choice, person).ok_or("un numéro de sauvegarde sans personne")?;
    Ok(ChosenSave { choice, folder })
}

/// Dit pourquoi une sauvegarde personnelle ne s'ouvre pas. La salle reste sur
/// son menu, et les pages y voient le menu: c'est la réponse qu'elles ont.
fn say_why_not(begun: &nel3ab_emulator::personal::Begun, choice: SaveChoice) {
    let numero = choice.number().map_or(0, SaveNumber::get);
    match begun {
        nel3ab_emulator::personal::Begun::Busy => tracing::info!(
            numero,
            "une autre salle joue déjà une sauvegarde de cette personne à ce jeu: \
             cette salle reste sur son menu"
        ),
        nel3ab_emulator::personal::Begun::Absent => tracing::warn!(
            numero,
            "cette sauvegarde n'existe pas, et la reprendre ne la crée pas: \
             la salle reste sur son menu"
        ),
        nel3ab_emulator::personal::Begun::Held(_) => {}
    }
}

/// Prépare les sauvegardes du jeu qu'on s'apprête à lancer.
///
/// Fait pointer les dossiers de carte de Dolphin vers l'emplacement choisi, de
/// sorte que tout ce que le jeu écrit y atterrisse directement. Voir
/// [`nel3ab_emulator::saves`].
///
/// Un jeu Wii sur une sauvegarde personnelle reçoit plutôt sa propre NAND,
/// dans l'emplacement: le réglage rendu ici, que l'appelant passe à Dolphin
/// (voir [`nel3ab_emulator::nand`]). Un lien vers le montage de la personne
/// mettait `/tmp` et les données du titre sur deux montages, et aucune partie
/// Wii personnelle ne s'écrivait (EXDEV, 8 décembre 2026).
///
/// Un échec remonte à la salle. Une partie personnelle ne peut pas démarrer
/// sans ce réglage ou sans sa carte: Dolphin pourrait écrire ailleurs.
fn prepare_saves(
    session_dir: &Path,
    rom: &Path,
    disc: &nel3ab_emulator::Disc,
    save: &ChosenSave,
) -> Result<Option<nel3ab_emulator::ConfigOverride>, nel3ab_emulator::EmulatorError> {
    let file = rom
        .file_name()
        .map_or_else(String::new, |name| name.to_string_lossy().into_owned());
    // Sous le dossier de session, et c'est structurel plutôt que rangé par
    // goût. Le conteneur ne monte que ce dossier: un emplacement posé à côté
    // donnait un lien qui pointait, depuis le conteneur, vers rien. Dolphin
    // suit un lien mort sans le dire, n'annonce aucune erreur, et le jeu
    // repart sur « Data has been created » à chaque démarrage. Trouvé le 30
    // août 2026, après avoir soupçonné le nom du fichier puis le code
    // d'éditeur. Ici, le lien ne PEUT plus sortir du montage.
    let dir = saves::slot_dir(&session_dir.join(SAVES), &file, &save.folder);
    // Deux consoles, deux endroits. Une GameCube écrit dans une carte mémoire,
    // une Wii dans sa propre mémoire, sous l'identifiant du titre. Le disque dit
    // lequel, et un disque muet retombe sur la carte: c'est ce qu'on faisait
    // avant de savoir poser la question, et ça ne casse rien pour un jeu Wii
    // dont la partie ira simplement dans la console sans passer par nous.
    //
    // Une sauvegarde personnelle est montée à part (`personal::mount`). Pour un
    // jeu Wii, la NAND entière la suit: le titre n'y sert pas, donc un disque
    // muet y a aussi sa partie.
    let personal = save.folder.starts_with("joueur-");
    let nand = match (disc.console, disc.title.as_deref(), personal) {
        (nel3ab_emulator::Console::Wii, _, true) => {
            nel3ab_emulator::nand::root_override(&dir).map(Some)
        }
        (nel3ab_emulator::Console::Wii, Some(title), false) => {
            saves::point_nand_at(session_dir, title, &dir).map(|()| None)
        }
        _ => saves::point_card_at(session_dir, &dir).map(|()| None),
    }?;
    tracing::info!(
        slot = save.folder,
        choice = %save.choice,
        path = %dir.display(),
        nand = nand.is_some(),
        "les sauvegardes de ce jeu sont en place"
    );
    Ok(nand)
}

/// What a byte count over a period is worth on a link, in megabits per second.
fn megabits(bytes: u64, over: Duration) -> f64 {
    let seconds = over.as_secs_f64();
    if seconds <= 0.0 {
        return 0.0;
    }
    #[expect(
        clippy::cast_precision_loss,
        reason = "a session would have to send an exabyte before an f64 loses a \
                  whole byte here, and the value is a rate for a human to read"
    )]
    let bits = (bytes * 8) as f64;
    bits / seconds / 1_000_000.0
}

fn env_path(name: &str) -> Option<PathBuf> {
    std::env::var_os(name).map(PathBuf::from)
}

/// Une LISTE de dossiers, séparés par `:` comme un `PATH`.
///
/// Le même séparateur que le shell, parce que c'est celui que quelqu'un qui
/// écrit une unité systemd a déjà dans les doigts. Une valeur sans deux-points
/// reste donc un seul dossier, et l'ancien réglage continue de marcher.
fn env_dirs(name: &str) -> Option<Vec<PathBuf>> {
    let raw = std::env::var_os(name)?;
    let dirs: Vec<PathBuf> = std::env::split_paths(&raw)
        .filter(|part| !part.as_os_str().is_empty())
        .collect();
    (!dirs.is_empty()).then_some(dirs)
}

/// Un DÉLAI en secondes, pour qu'un essai n'ait pas à attendre une demi-heure.
///
/// Une valeur illisible ou nulle est ignorée plutôt que fatale: une salle qui
/// refuserait de démarrer à cause d'un réglage de confort serait cassée par une
/// économie. Le défaut du dépôt reprend alors la main.
fn env_secs(name: &str) -> Option<Duration> {
    let raw = std::env::var(name).ok()?;
    let seconds: u64 = raw.trim().parse().ok()?;
    (seconds > 0).then(|| Duration::from_secs(seconds))
}

/// Le garde qui arrête le fil d'inactivité quand la salle se termine.
///
/// Un `Drop` plutôt qu'un drapeau posé à la main: `run` sort par cinq chemins
/// différents, dont un `?`, et celui qu'on oublierait laisserait le fil regarder
/// une salle qui n'existe plus.
struct IdleWatch {
    over: Arc<std::sync::atomic::AtomicBool>,
    thread: Option<std::thread::JoinHandle<()>>,
}

impl Drop for IdleWatch {
    fn drop(&mut self) {
        self.over.store(true, std::sync::atomic::Ordering::Relaxed);
        if let Some(thread) = self.thread.take() {
            drop(thread.join());
        }
    }
}

/// Surveille l'inactivité de la salle et demande sa fermeture le moment venu.
///
/// Un fil et pas la boucle principale, pour la même raison que la sieste: les
/// boucles bloquent sur l'image suivante, et une salle gelée n'en produit plus.
/// Un cinquième de seconde entre deux regards, assez court pour que le garde
/// n'ajoute rien de visible au changement de jeu.
fn watch_idle(
    server: &Arc<BrowserServer>,
    stopping: &Arc<std::sync::atomic::AtomicBool>,
    playing: bool,
) -> Result<IdleWatch> {
    let limits = nap::Limits {
        after: env_secs("NEL3AB_CLOSE_AFTER_SECS").unwrap_or(nap::CLOSE_AFTER),
        warn: env_secs("NEL3AB_WARN_BEFORE_SECS").unwrap_or(nap::WARN_BEFORE),
        empty: env_secs("NEL3AB_EMPTY_AFTER_SECS").unwrap_or(nap::EMPTY_AFTER),
    };
    let over = Arc::new(std::sync::atomic::AtomicBool::new(false));
    let thread = {
        let server = Arc::clone(server);
        let stopping = Arc::clone(stopping);
        let over = Arc::clone(&over);
        std::thread::Builder::new()
            .name("idle".to_owned())
            .spawn(move || {
                let mut idle = nap::Idle::new();
                // Tant que personne n'a joué, l'ouverture de la salle fait
                // office de dernier geste: une salle ouverte et jamais touchée
                // doit se fermer comme les autres.
                let opened = Instant::now();
                while !over.load(std::sync::atomic::Ordering::Relaxed)
                    && !stopping.load(std::sync::atomic::Ordering::Relaxed)
                {
                    std::thread::sleep(Duration::from_millis(200));
                    let busy = nap::Busy {
                        watching: server.watchers() + server.half_watchers(),
                        holding: server.pads_held(),
                        wanted: server.rom_wanted(),
                    };
                    let decision = idle.saw(
                        busy,
                        playing,
                        server.last_action().unwrap_or(opened),
                        Instant::now(),
                        limits,
                    );
                    // Recopié à CHAQUE tour, et pas seulement quand la règle
                    // parle: c'est une valeur que les pages affichent, donc un
                    // geste doit l'effacer aussi vite qu'une échéance la pose.
                    server.set_closing_in(idle.closing_in());
                    match decision {
                        Some(nap::Step::Warn) => tracing::info!(
                            secondes = limits.after.as_secs(),
                            "personne n'a joué: la salle fermera bientôt"
                        ),
                        Some(nap::Step::Close) => {
                            if server.close_idle() {
                                tracing::info!(
                                    secondes = limits.after.as_secs(),
                                    "personne n'a joué: la salle se ferme"
                                );
                            } else {
                                tracing::info!(
                                    "fermeture pour inactivité refusée: un jeu est en route"
                                );
                            }
                        }
                        None => {}
                    }
                }
            })?
    };
    Ok(IdleWatch {
        over,
        thread: Some(thread),
    })
}

/// Chaque spectateur, un par un, et seulement ceux qui souffrent.
///
/// # Pourquoi une ligne par personne
///
/// La ligne du dessus est une somme, et une somme dit « la salle va
/// bien » tant que la MOYENNE va bien. Le 2026-09-04 quelqu'un a
/// rapporté un ami qui ramait pendant qu'elle affichait zéro image
/// jetée: c'était vrai, et ça ne parlait pas de lui.
///
/// # Pourquoi un ÉCART et pas un cumul
///
/// Un cumul ne dit jamais si ça se passe maintenant. Celui qui a
/// souffert une fois il y a une heure garderait son nombre pour la
/// soirée, et on chercherait une panne éteinte.
///
/// # Pourquoi seulement ceux qui souffrent
///
/// Une ligne par spectateur toutes les dix secondes noierait le
/// journal d'un « tout va bien » que la ligne du dessus dit déjà.
/// Les DEUX flux. Le demi-format est celui des liaisons les plus
/// étroites, donc de ceux qui ont le plus de chances de souffrir; ne
/// relever que le grand format laissait justement ceux-là invisibles.
fn report_viewers(
    server: &BrowserServer,
    before: &mut std::collections::HashMap<u64, (u64, u64, u64)>,
) {
    let everyone = server
        .viewer_health()
        .into_iter()
        .map(|one| ("plein", one))
        .chain(
            server
                .half_viewer_health()
                .into_iter()
                .map(|one| ("demi", one)),
        );
    for (stream, one) in everyone {
        let before = before.get(&one.tag).copied().unwrap_or((0, 0, 0));
        let lost = one.dropped.saturating_sub(before.0);
        let breaks = one.breaks.saturating_sub(before.1);
        let missed = one.starved.saturating_sub(before.2);
        if lost > 0 || breaks > 0 || missed > 0 || one.resyncing {
            tracing::warn!(
                viewer = one.tag,
                stream,
                dropped_now = lost,
                breaks_now = breaks,
                // Ce qu'il a vraiment manqué: `dropped` ne compte que le
                // refus initial, et un gel d'une seconde à soixante
                // images se lirait « une image jetée » sans celui-ci.
                missed_now = missed,
                // Les cumuls aussi: « il en a perdu trois » se lit
                // autrement selon qu'il est là depuis dix secondes ou
                // depuis deux heures.
                dropped = one.dropped,
                missed = one.starved,
                delivered = one.delivered,
                waiting_for_key = one.resyncing,
                // La file qu'il a maintenant: deux pour une liaison qui
                // suit, jusqu'à huit après des chaînes cassées.
                depth = one.depth,
                "ce spectateur ne suit pas"
            );
        }
    }
    *before = server
        .viewer_health()
        .into_iter()
        .chain(server.half_viewer_health())
        .map(|one| (one.tag, (one.dropped, one.breaks, one.starved)))
        .collect();
}

/// Ce que les relevés de dix secondes d'une salle externe gardent d'un appel
/// au suivant: les cumuls dont la ligne donne aussi l'écart.
#[derive(Debug, Default, Clone, Copy)]
struct ExternalBefore {
    dropped: u64,
    half_dropped: u64,
    sound_refused: u64,
}

/// La ligne de dix secondes d'une salle externe (la Switch): « salle externe ».
///
/// Jusqu'au 27 novembre 2026, une salle Switch n'écrivait que son chiffre de
/// manettes et, au besoin, « ce spectateur ne suit pas ». La page voyait un
/// trou de 117 à 166 ms dans chaque fenêtre de dix secondes quand la capture
/// n'en montrait que 17 à 21, et rien ne disait où il naissait (audit WK-1,
/// CAP-2). Cette ligne donne chaque étage du worker: l'arrivée et l'âge des
/// paquets à l'entrée, l'attente en file et l'écriture de chaque spectateur,
/// les pertes, et l'arrivée des trames de chaque manette.
///
/// Un autre nom que « streaming »: le lecteur des séances et son contrat lisent
/// la ligne de la salle Dolphin, et deux lignes du même nom qui ne portent pas
/// les mêmes champs ont déjà cassé ce contrat (ligne « banc: débit »).
///
/// Une valeur que rien n'a mesurée est ABSENTE de la ligne, jamais un zéro.
fn report_external(
    server: &BrowserServer,
    ingress: &nel3ab_transport::ingress::Ingress,
    console: nel3ab_emulator::Console,
    before: &mut ExternalBefore,
) {
    use nel3ab_transport::external::{seats_json, viewers_json, worst_seat, worst_viewer};
    // Une fenêtre vide si son verrou était empoisonné, et la ligne le dit.
    let (flows, flows_read) = ingress.report().map_or_else(
        || (nel3ab_transport::ingress::IngressReport::default(), false),
        |report| (report, true),
    );
    let (full, half, sound) = (flows.full, flows.half, flows.sound);
    let pads = ingress.pads_report();
    let writes = server.take_writes();
    let arrivals = server.take_pad_arrivals();
    let (wait_max, write_max) = worst_viewer(&writes);
    let (over_17, over_50, pad_gap_max) = worst_seat(&arrivals);
    let pressed = ingress.reaction();
    let measured =
        |summary: Option<nel3ab_telemetry::Summary>,
         pick: fn(&nel3ab_telemetry::Summary) -> f64| { summary.as_ref().map(pick) };
    let p50 = |s: &nel3ab_telemetry::Summary| s.p50;
    let p95 = |s: &nel3ab_telemetry::Summary| s.p95;
    let max = |s: &nel3ab_telemetry::Summary| s.max;
    let changes = (pressed.samples > 0).then_some(pressed);
    let send = pads.and_then(|pads| pads.send);
    let total = |pick: fn(&nel3ab_transport::ingress::SeatPads) -> u64| {
        pads.map(|pads| pads.seats.iter().map(pick).sum::<u64>())
    };
    let now = ExternalBefore {
        dropped: server.dropped(),
        half_dropped: server.half_dropped(),
        sound_refused: server.sound_refused(),
    };
    tracing::info!(
        console = ?console,
        // Faux seulement si le verrou des fenêtres d'entrée était empoisonné:
        // la ligne le dit plutôt que de publier une fenêtre vide pour calme.
        ingress_read = flows_read,
        full_packets = full.packets,
        full_gap_p50_ms = measured(full.gap, p50),
        full_gap_p95_ms = measured(full.gap, p95),
        full_gap_max_ms = measured(full.gap, max),
        full_age_p50_ms = measured(full.age, p50),
        full_age_p95_ms = measured(full.age, p95),
        full_age_max_ms = measured(full.age, max),
        full_bytes_p50 = full.bytes.map(|s| s.p50),
        full_bytes_p95 = full.bytes.map(|s| s.p95),
        full_bytes_max = full.bytes.map(|s| s.max),
        full_keys = full.keys,
        half_packets = half.packets,
        half_gap_p50_ms = measured(half.gap, p50),
        half_gap_p95_ms = measured(half.gap, p95),
        half_gap_max_ms = measured(half.gap, max),
        half_age_p50_ms = measured(half.age, p50),
        half_age_p95_ms = measured(half.age, p95),
        half_age_max_ms = measured(half.age, max),
        half_bytes_p50 = half.bytes.map(|s| s.p50),
        half_bytes_p95 = half.bytes.map(|s| s.p95),
        half_bytes_max = half.bytes.map(|s| s.max),
        half_keys = half.keys,
        sound_packets = sound.packets,
        sound_gap_p50_ms = measured(sound.gap, p50),
        sound_gap_p95_ms = measured(sound.gap, p95),
        sound_gap_max_ms = measured(sound.gap, max),
        sound_age_p50_ms = measured(sound.age, p50),
        sound_age_p95_ms = measured(sound.age, p95),
        sound_age_max_ms = measured(sound.age, max),
        watchers = server.watchers(),
        half_watchers = server.half_watchers(),
        dropped = now.dropped,
        dropped_now = now.dropped.saturating_sub(before.dropped),
        half_dropped = now.half_dropped,
        half_dropped_now = now.half_dropped.saturating_sub(before.half_dropped),
        sound_refused = now.sound_refused,
        sound_refused_now = now.sound_refused.saturating_sub(before.sound_refused),
        producers_refused = ingress.producers_refused(),
        wait_max_ms = wait_max,
        write_max_ms = write_max,
        pad_gaps_over_17_ms = over_17,
        pad_gaps_over_50_ms = over_50,
        pad_gap_max_ms = pad_gap_max,
        pads_sent = total(|seat| seat.sent),
        pads_repeated = total(|seat| seat.repeated),
        pads_rescued = total(|seat| seat.kept.rescued),
        pads_deferred = total(|seat| seat.kept.deferred),
        pads_send_p95_ms = measured(send, p95),
        pads_send_max_ms = measured(send, max),
        pad_change_to_frame_samples = pressed.samples,
        pad_change_to_frame_p50_ms = measured(changes, p50),
        pad_change_to_frame_p95_ms = measured(changes, p95),
        pad_change_to_frame_max_ms = measured(changes, max),
        viewers = %viewers_json(&writes),
        seats = %pads.map_or_else(String::new, |pads| seats_json(&arrivals, &pads)),
        "salle externe"
    );
    *before = now;
}

/// Le fil qui envoie le son du clip, ou rien quand le banc le coupe.
fn rejouer_le_son(
    server: &Arc<BrowserServer>,
    stopping: &Arc<std::sync::atomic::AtomicBool>,
    clip: &Path,
    with_sound: bool,
) -> Result<std::thread::JoinHandle<()>> {
    let sound = if with_sound {
        Some(nel3ab_encoder::replay::ClipSound::open(clip, CHUNK_BYTES)?)
    } else {
        None
    };
    let server = Arc::clone(server);
    let stopping = Arc::clone(stopping);
    let started = Instant::now();
    Ok(std::thread::spawn(move || {
        let Some(mut sound) = sound else { return };
        let mut chunk = Vec::new();
        while !stopping.load(std::sync::atomic::Ordering::Relaxed) {
            match sound.next_into(&mut chunk) {
                Ok(true) => {
                    let at = u64::try_from(started.elapsed().as_micros()).unwrap_or(u64::MAX);
                    let _heard = server.send_sound(at, &chunk);
                }
                Ok(false) | Err(_) => break,
            }
        }
    }))
}

/// Rejoue un clip à la place de Dolphin, pour le banc de liaison.
///
/// Le banc comparait des fenêtres prises sur l'écran de démonstration d'un jeu,
/// dont le débit changeait d'une minute à l'autre: deux sur trois ne mesuraient
/// rien (carnet, 23 septembre 2026). Ici les images viennent d'un clip lu en
/// boucle, donc chaque passage envoie les mêmes images, et elles traversent le
/// MÊME encodeur qu'une salle: une image-clé demandée après une chaîne cassée
/// part à l'image suivante, comme en partie.
///
/// Le son du clip part aussi, par la socket du son comme dans une salle, sauf si
/// `NEL3AB_BANC_SON=0`: c'est ce qui mesure ce que le son coûte à l'image
/// (proposition d'amendement de D10). Ce qui manque, et c'est dit: pas de
/// manette, pas de demi-format, et aucune conversion par le shader. Le banc mesure
/// la liaison, pas la salle.
fn servir_un_clip(
    settings: &Settings,
    stopping: &Arc<std::sync::atomic::AtomicBool>,
    clip: &Path,
) -> Result<bool> {
    let owner: OwnerSeat = Arc::new(Mutex::new(None));
    let server = Arc::new(BrowserServer::start_with_input(
        settings.bind,
        PAGE,
        "[]".into(),
        Arc::from(Vec::new()),
        settings.players,
        &owner,
        nel3ab_transport::browser::InputKind::Dolphin,
    )?);
    server.half_offered(false);
    let _idle_watch = watch_idle(&server, stopping, true)?;
    let mut source = nel3ab_encoder::replay::Clip::open(clip)
        .with_context(|| format!("rejouer {}", clip.display()))?;
    let (width, height) = source.size();
    let mut encoder = Encoder::open(&settings.render_node, width, height, QP, 60, 3)?;
    let with_sound = std::env::var("NEL3AB_BANC_SON").map_or(true, |value| value != "0");
    let sounding = rejouer_le_son(&server, stopping, clip, with_sound)?;
    tracing::info!(
        address = %server.address(),
        clip = %clip.display(),
        width,
        height,
        with_sound,
        "banc: un clip rejoué à la place de Dolphin"
    );

    let started = Instant::now();
    let mut picture = Vec::new();
    let mut produced = 0_u64;
    let mut coded_bytes = 0_u64;
    let mut reported_bytes = 0_u64;
    let mut reported_dropped = 0_u64;
    let mut reported = Instant::now();
    let mut frame_bytes = Timings::new(2048);
    let mut health_before = std::collections::HashMap::new();
    while !stopping.load(std::sync::atomic::Ordering::Relaxed) && !server.stop_requested() {
        // Lu même sans public: c'est `ffmpeg` qui donne le rythme du clip.
        if !source.next_into(&mut picture)? {
            bail!("le décodeur du clip s'est arrêté");
        }
        if server.watchers() > 0 {
            let slot = u32::try_from(produced % 3).unwrap_or(0);
            encoder.upload(slot, &picture)?;
            if server.take_joined() || server.take_key_frame_request() {
                encoder.force_key_frame();
            }
            if let Some(coded) = encoder.encode(slot)? {
                coded_bytes += coded.len() as u64;
                #[expect(
                    clippy::cast_precision_loss,
                    reason = "an access unit is tens of kilobytes; f64 is exact for \
                              every value this can hold"
                )]
                frame_bytes.record(coded.len() as f64);
                let _delivered = server.send(&Packet {
                    captured_micros: u64::try_from(started.elapsed().as_micros())
                        .unwrap_or(u64::MAX),
                    annex_b: coded,
                });
            }
            produced += 1;
        }
        if reported.elapsed() >= Duration::from_secs(10) {
            let bytes = frame_bytes.summary();
            // Les mêmes champs que la ligne « streaming » d'une salle, sous un
            // autre nom: le lecteur des séances et son contrat lisent la ligne
            // de la salle, et deux lignes du même nom qui ne portent pas les
            // mêmes champs ont cassé ce contrat le jour où celle-ci est née.
            tracing::info!(
                produced,
                watchers = server.watchers(),
                dropped = server.dropped(),
                dropped_now = server.dropped() - reported_dropped,
                frame_bytes_p50 = bytes.p50,
                frame_bytes_p95 = bytes.p95,
                frame_bytes_max = bytes.max,
                megabits_per_second = megabits(coded_bytes - reported_bytes, reported.elapsed()),
                "banc: débit"
            );
            report_viewers(&server, &mut health_before);
            reported = Instant::now();
            reported_bytes = coded_bytes;
            reported_dropped = server.dropped();
            frame_bytes.clear();
        }
    }
    // Le fil du son voit le même drapeau, ou la fin de son `ffmpeg`.
    stopping.store(true, std::sync::atomic::Ordering::Relaxed);
    let _ = sounding.join();
    Ok(server.room_closing())
}

/// Sert le menu jusqu'à ce qu'on demande un jeu ou qu'on ferme la salle.
///
/// Rend vrai quand c'est la SALLE qui se ferme, pas le jeu: l'appelant doit
/// alors sortir avec un code qui empêche le service de la relancer.
///
/// Une fonction plutôt que deux boucles jumelles: une salle ouverte sans jeu et
/// une salle à qui on refuse la Switch attendent exactement la même chose, et
/// deux copies d'une même attente finissent par diverger.
fn servir_sans_jeu(
    server: &BrowserServer,
    stopping: &std::sync::atomic::AtomicBool,
    library: &[Rom],
    session_dir: &Path,
) -> bool {
    if !server.mark_idle() {
        tracing::error!("could not publish that the room has no running game");
    }
    // `stop_requested` compte ici autant que dans la boucle d'images: une salle
    // ouverte sans jeu tient quand même un worker et une place sur la machine.
    while !stopping.load(std::sync::atomic::Ordering::Relaxed)
        && !server.stop_requested()
        && !remember_request(server, library, session_dir)
    {
        // Dix lectures par seconde au repos bornent la réponse au menu à 100 ms
        // sans entretenir une boucle d'images ou un émulateur.
        std::thread::sleep(Duration::from_millis(100));
    }
    server.room_closing()
}

/// Wires the four crates together and runs until the emulator stops.
#[allow(
    clippy::too_many_lines,
    reason = "this IS the wiring, and the ORDER is the content: the ring must be \
              imported before the first frame is taken, and the frame released \
              only after the conversion has been waited on. Splitting it into \
              helpers would hide the one thing worth reading."
)]
fn run(settings: &Settings, stopping: &Arc<std::sync::atomic::AtomicBool>) -> Result<bool> {
    let container =
        std::env::var("NEL3AB_CONTAINER").unwrap_or_else(|_| "nel3ab-dolphin".to_owned());
    std::fs::create_dir_all(&settings.session_dir)
        .with_context(|| format!("creating {}", settings.session_dir.display()))?;
    // Tenu jusqu'au bout de `run`: deux workers sur le même répertoire posent
    // chacun leurs liens de sauvegarde, et le second à s'arrêter écrase la
    // partie du premier sans une erreur nulle part. Le nom compte: un `_` seul
    // relâcherait le verrou tout de suite.
    let Some(_room_lock) = nel3ab_emulator::lock::take(&settings.session_dir)
        .with_context(|| format!("locking {}", settings.session_dir.display()))?
    else {
        anyhow::bail!(
            "un autre worker tient déjà {} ; deux salles sur le même répertoire écraseraient leurs sauvegardes",
            settings.session_dir.display()
        );
    };
    if let Some(clip) = &settings.banc_clip {
        return servir_un_clip(settings, stopping, clip);
    }
    nel3ab_emulator::lifecycle::prepare(&settings.dolphin, &settings.session_dir)?;
    if stopping.load(std::sync::atomic::Ordering::Relaxed) {
        // Arrêté avant d'avoir ouvert quoi que ce soit: aucune salle à fermer.
        return Ok(false);
    }
    let socket = settings.session_dir.join("frames.sock");
    // A stale socket from a previous run would make `bind` fail with EADDRINUSE
    // on a path nothing is listening on, which reads as a mystery.
    let _ = std::fs::remove_file(&socket);

    // Scanned once, at start-up. A library that changed under a running room
    // would move the positions a page is holding, and a player would boot a
    // different game from the one they clicked. It is rescanned on the restart
    // that a switch causes anyway, which is the moment it can change safely.
    let library = scan_libraries(&settings.rom_dirs);
    // Ce que chaque disque est, lu sur le disque et gardé en cache. Calculé ICI
    // et pas plus bas, parce que les sauvegardes en dépendent et qu'elles
    // doivent être en place avant que Dolphin ne démarre.
    let discs = nel3ab_emulator::discs(&library, &settings.dolphin_tool, &settings.art_dir);
    // La racine d'état de chaque adaptateur, lue dans la configuration que son
    // entrée du manifeste nomme (`config_env`). Une seule règle pour toutes les
    // consoles servies par un adaptateur, à la place d'une variable par Switch.
    let adapter_state = |console: nel3ab_emulator::Console| {
        console
            .adapter()
            .and_then(|adapter| env_path(adapter.config_env))
            .and_then(|path| nel3ab_emulator::unlocked::state_root(&path))
    };
    let save_directories = nel3ab_emulator::unlocked::directories(
        &library,
        &discs,
        &settings.session_dir,
        &adapter_state,
    );
    // Les sauvegardes AVANT que Dolphin ne démarre: il ouvre son dossier de
    // carte au lancement, et le déplacer après coup ne serait plus vu. Qui a
    // lancé, pour l'emplacement personnel: voir `chosen_person`.
    let Start {
        mut idle,
        rom,
        person,
        save,
    } = starting_game(&settings.session_dir, &settings.rom, &library)?;
    let rom_file = rom
        .file_name()
        .context("ROM filename missing")?
        .to_string_lossy();
    let requested = library.iter().position(|game| game.path == rom);
    let unlocked = requested
        .and_then(|index| save_directories.get(index))
        .and_then(|path| path.as_deref());
    if !idle
        && let Some(save) = &save
        && !nel3ab_emulator::unlocked::allows_start(save.choice.into(), unlocked)
    {
        tracing::warn!("refusing a persisted unlocked launch without its save payload");
        nel3ab_emulator::playback::Playback::Idle.store(&settings.session_dir)?;
        idle = true;
    }
    let current = (!idle)
        .then(|| library.iter().position(|game| game.path == rom))
        .flatten();
    let disc = current
        .and_then(|at| discs.get(at))
        .cloned()
        .unwrap_or(nel3ab_emulator::Disc {
            console: nel3ab_emulator::Console::Unknown,
            title: None,
        });
    let legacy_pad = chosen_pad(&settings.session_dir, &disc);
    let mut pads = if disc.console == nel3ab_emulator::Console::Wii {
        current
            .and_then(|index| {
                nel3ab_emulator::PadSetup::load_for(&settings.session_dir, &library[index].file)
            })
            .unwrap_or_else(|| legacy_pad.into())
    } else {
        nel3ab_emulator::PadKind::GameCube.into()
    };
    tracing::info!(
        games = library.len(),
        booting = %rom.display(),
        save = save.as_ref().map_or("aucune", |save| save.folder.as_str()),
        "the room's library"
    );
    // Qui décide du jeu. Vide au démarrage, donc la salle applique sa règle
    // d'avant — tenir une manette suffit — jusqu'à ce que le plan de contrôle
    // dise autre chose. Une salle qui refuserait tout en attendant serait une
    // salle bloquée par un service qui n'est peut-être même pas installé.
    // Les jaquettes, avant d'ouvrir le serveur pour que la première page les ait.
    //
    // Synchrone, et c'est le cache qui l'autorise: lire les huit disques de lgf
    // coûte 3,7 s la toute première fois et rien ensuite (2026-08-16). Le prix
    // est payé une fois sur la machine, pas à chaque changement de jeu.
    let art = nel3ab_emulator::banner::gather(
        &library,
        &settings.dolphin_tool,
        &settings.art_dir,
        &discs,
        &settings.session_dir.join(SAVES),
    );
    tracing::info!(
        with = art.iter().filter(|found| found.is_some()).count(),
        of = art.len(),
        "les jeux qui ont une jaquette"
    );

    let consoles: Vec<_> = discs.iter().map(|disc| disc.console).collect();
    // La bibliothèque pour le salon, qui peut la lister sans salle ouverte et
    // sans refaire le nettoyage des titres (ADR D24). Écrite à chaque balayage,
    // donc à chaque démarrage; un échec se dit et n'arrête pas la salle, qui
    // n'en a pas besoin pour jouer.
    let scanned_ms = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |since| since.as_millis());
    if let Err(error) = nel3ab_emulator::write_library_file(
        &settings.library_file,
        &nel3ab_emulator::library_file(&library, &art, &consoles, scanned_ms),
    ) {
        tracing::warn!(
            path = %settings.library_file.display(),
            %error,
            "la bibliothèque n'a pas pu être écrite pour le salon"
        );
    }
    // Les images, à côté de la bibliothèque, pour que le salon les montre sans
    // salle ouverte (ADR D45). Même règle: un échec se dit et la salle joue.
    if let Some(dir) = settings.library_file.parent() {
        match nel3ab_emulator::write_art_files(dir, &library, &art) {
            Ok(done) => tracing::info!(
                written = done.written,
                kept = done.kept,
                removed = done.removed,
                "les images de la bibliothèque, pour le salon"
            ),
            Err(error) => tracing::warn!(
                %error,
                "les images de la bibliothèque n'ont pas pu être écrites pour le salon"
            ),
        }
    }
    tracing::info!(
        wii = consoles
            .iter()
            .filter(|found| **found == nel3ab_emulator::Console::Wii)
            .count(),
        of = consoles.len(),
        "les jeux qui sont des jeux Wii"
    );

    let owner: OwnerSeat = Arc::new(Mutex::new(None));

    // Les capacités de la console, qu'un seul booléen `is_switch()` portait
    // toutes les cinq jusqu'au 21 novembre 2026 (ADR D22).
    let input = disc.console.input_frame();
    let players = PlayerSlot::new(settings.players.get().min(disc.console.player_limit()))?;
    let server = Arc::new(BrowserServer::start_with_input(
        settings.bind,
        PAGE,
        catalogue_json(&library, &art, &consoles, current, players.get()).into(),
        art.iter()
            .map(|found| found.as_ref().map(|art| Arc::from(art.png.as_slice())))
            .collect(),
        players,
        &owner,
        match input {
            nel3ab_emulator::InputFrame::Pro => nel3ab_transport::browser::InputKind::Switch,
            nel3ab_emulator::InputFrame::Dolphin => nel3ab_transport::browser::InputKind::Dolphin,
        },
    )?);
    anyhow::ensure!(
        server
            .set_save_catalogue(move || nel3ab_emulator::unlocked::availability(&save_directories)),
        "complete-save catalogue is unavailable"
    );
    server.set_devices(
        input
            .device()
            .map_or_else(|| pads.codes(), |device| [device; 4]),
    );
    tracing::info!(address = %server.address(), "open this in a browser");

    // APRÈS le serveur, et c'est le point: le plan de contrôle demande sur ce
    // port si une place a le droit de changer de jeu, et seul le serveur connaît
    // la réponse. Ouvrir le port plus tôt donnerait quelques millisecondes
    // pendant lesquelles il faudrait répondre sans savoir.
    let asked = Arc::clone(&server);
    let seated = Arc::clone(&server);
    let launching = Arc::clone(&server);
    let stopping_game = Arc::clone(&server);
    // Le port privé ne prolonge pas la vie de la sauvegarde. Lorsque le
    // worker la rend, le salon ne peut plus la retrouver dans cette salle.
    let active_save = Arc::new(OnceLock::new());
    let observed_save = Arc::clone(&active_save);
    let publier = |held: nel3ab_emulator::personal::Personal| {
        let held = Arc::new(held);
        if let Some(identity) = held.lock_identity() {
            let _ = active_save.set((identity, Arc::downgrade(&held)));
        }
        held
    };
    nel3ab_transport::control::serve(
        settings.control_bind,
        Arc::clone(&owner),
        Box::new(move |seat| asked.may_decide(seat)),
        Box::new(move || seated.seat_receipts()),
        Box::new(move |seat, claim, choice| launching.prepare_launch(seat, claim, choice)),
        Box::new(move |expected| stopping_game.request_stop(&expected)),
        Box::new(move |dev, ino| {
            // `upgrade` ferait potentiellement ranger la NAND par ce fil
            // au lieu du fil qui attend la fin de Dolphin.
            observed_save
                .get()
                .is_some_and(|(identity, held)| *identity == (dev, ino) && held.strong_count() != 0)
        }),
    )?;

    // Le fil qui ferme une salle que plus personne ne touche.
    //
    // Ici, avant les trois états possibles d'une salle, et surtout PAS dans le
    // fil de sieste: celui-là n'existe que dans la salle Dolphin, si bien qu'une
    // salle Switch ou une salle ouverte sans jeu ne se serait jamais fermée. Ce
    // sont pourtant elles qui coûtent le plus longtemps, mesuré le 12 septembre
    // 2026 sur une salle Switch restée trois heures sans une seule commande.
    //
    // Le garde qu'il rend arrête le fil à la sortie de cette fonction, quelle
    // qu'elle soit: une salle qui change de jeu sort par un `return` que le
    // ramasseur de fils du chemin Dolphin ne voit pas.
    // `!idle` n'éteint pas la fermeture d'un salon: la règle d'inactivité vaut
    // pour les deux, seul le délai « salle désertée » est réservé au jeu.
    let _idle_watch = watch_idle(&server, stopping, !idle)?;

    // Une sauvegarde manque seulement quand `idle` est vrai (`starting_game`
    // l'y met): la même branche sert les deux, sans un second chemin qui ne
    // s'atteindrait jamais.
    let Some(save) = save.filter(|_| !idle) else {
        server.half_offered(false);
        tracing::info!("salle ouverte sans jeu, aucun Dolphin lancé");
        // Rien à écrire en sortant: l'état retenu dit déjà qu'aucun jeu ne
        // tourne, c'est même la raison d'être de cette branche.
        return Ok(servir_sans_jeu(
            &server,
            stopping,
            &library,
            &settings.session_dir,
        ));
    };
    if !disc.console.playable() {
        // Une console décrite mais pas encore jouable: la Xbox 360 le
        // 21 novembre 2026, la PS2 du 2 au 3 décembre 2026. Aucune ne l'est
        // depuis; la branche reste pour la prochaine. Son dossier n'est pas
        // dans `NEL3AB_ROM_DIR`, mais un jeu avec sa fiche posé dans un dossier
        // balayé est inscrit: la salle reste alors sur son menu plutôt que de
        // lancer un adaptateur que rien n'a prouvé et de boucler sur ses
        // redémarrages.
        tracing::warn!(
            console = disc.console.code(),
            "cette console n'est pas encore jouable: la salle reste sur son menu"
        );
        nel3ab_emulator::playback::Playback::Idle.store(&settings.session_dir)?;
        server.half_offered(false);
        return Ok(servir_sans_jeu(
            &server,
            stopping,
            &library,
            &settings.session_dir,
        ));
    }
    if let Some(adapter) = disc.console.adapter() {
        // Une seule salle à la fois joue à la Switch. La règle vit ICI, au
        // démarrage du jeu, et pas dans le salon: une page demande son jeu au
        // worker directement, par la socket de manette, et le salon n'est pas
        // sur ce chemin-là. Voir `lock::take_switch`.
        //
        // Le verrou vient du GROUPE de la console, plus du fait qu'elle passe
        // par un adaptateur: une console servie par un adaptateur sans groupe
        // ne doit pas attendre qu'une Switch se libère (ADR D22).
        let _place = match disc.console.lock_group() {
            None => None,
            Some(nel3ab_emulator::LockGroup::Switch) => {
                let Some(held) = nel3ab_emulator::lock::take_switch(&settings.switch_lock)
                    .with_context(|| format!("prendre {}", settings.switch_lock.display()))?
                else {
                    tracing::info!(
                        place = %settings.switch_lock.display(),
                        "une autre salle joue déjà à la Switch: cette salle reste sur son menu"
                    );
                    // Retenu AVANT d'attendre: sans cela, le worker relancerait
                    // le même jeu refusé au prochain démarrage, et la salle
                    // bouclerait.
                    nel3ab_emulator::playback::Playback::Idle.store(&settings.session_dir)?;
                    server.half_offered(false);
                    return Ok(servir_sans_jeu(
                        &server,
                        stopping,
                        &library,
                        &settings.session_dir,
                    ));
                };
                Some(held)
            }
        };
        let _personal_save = if save.folder.starts_with("joueur-") {
            let root = adapter_state(disc.console).context("adapter save state is unavailable")?;
            let game = root.join(disc.title.as_deref().context("registered title missing")?);
            match nel3ab_emulator::personal::begin(
                &game,
                save.choice,
                person.as_deref().unwrap_or_default(),
                &settings.session_dir,
                &rom_file,
            )? {
                nel3ab_emulator::personal::Begun::Held(held) => Some(publier(held)),
                refused => {
                    say_why_not(&refused, save.choice);
                    nel3ab_emulator::playback::Playback::Idle.store(&settings.session_dir)?;
                    return Ok(servir_sans_jeu(
                        &server,
                        stopping,
                        &library,
                        &settings.session_dir,
                    ));
                }
            }
        } else {
            None
        };
        // Private ingress owns no emulator. The adapter closes capture before
        // Ryubing, and only then flushes/backups the selected persistent slot.
        let runtime = tempfile::Builder::new()
            .prefix("room-switch-")
            .tempdir_in(&settings.session_dir)?;
        let ingress =
            nel3ab_transport::ingress::Ingress::bind(runtime.path(), Arc::clone(&server))?;
        server.half_offered(true);
        // Le script et sa variable viennent de la console, donc du manifeste.
        let script = adapter.script_path(
            std::env::var_os(adapter.script_env),
            &PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../.."),
        );
        // Le journal de la salle nomme le script qu'elle lance: jusqu'au 3 décembre
        // 2026, rien n'y disait quelle salle externe tournait, ni d'où venait son
        // script quand une variable le remplace.
        tracing::info!(
            console = disc.console.code(),
            script = %script.display(),
            "lancement de la salle externe"
        );
        let mut engine = nel3ab_emulator::external::External::start(
            &script,
            &rom,
            disc.title.as_deref().context("registered title missing")?,
            &save.folder,
            runtime.path(),
        )?;
        // Le jalon « moteur » de `/roms`, comme pour Dolphin (ADR D43).
        server.moteur_lance();
        // At the same ten seconds as the Dolphin report, under its own line:
        // see `report_external`. Its pads figure starts only on a change, and
        // Dolphin's `input_to_frame` still starts on every pad batch.
        let mut reported = Instant::now();
        // Les chaînes cassées de chaque spectateur, comme pour Dolphin. Les images
        // de la Switch passent par la même livraison et y sont comptées, mais la
        // salle ne les écrivait pas: le 25 septembre 2026, une soirée entière sur
        // Smash Ultimate n'a laissé aucune trace de qui suivait ou non.
        let mut health_before = std::collections::HashMap::new();
        let mut external_before = ExternalBefore::default();
        while !stopping.load(std::sync::atomic::Ordering::Relaxed) {
            if reported.elapsed() >= Duration::from_secs(10) {
                reported = Instant::now();
                report_viewers(&server, &mut health_before);
                report_external(&server, &ingress, disc.console, &mut external_before);
            }
            if server.stop_requested() {
                nel3ab_emulator::playback::Playback::Idle.store(&settings.session_dir)?;
                break;
            }
            if remember_request(&server, &library, &settings.session_dir) {
                break;
            }
            if let Some(status) = engine.status()? {
                // A broken adapter must not create an unbounded restart loop.
                // Keep the room available so its owner can choose/retry a game.
                tracing::error!(
                    console = ?disc.console,
                    %status,
                    "the emulator stopped unexpectedly; leaving the room idle"
                );
                nel3ab_emulator::playback::Playback::Idle.store(&settings.session_dir)?;
                break;
            }
            std::thread::sleep(Duration::from_millis(100));
        }
        let status = engine.shutdown()?;
        tracing::info!(console = ?disc.console, %status, "room adapter stopped");
        return Ok(server.room_closing());
    }
    nel3ab_emulator::personal::clear_mount(&settings.session_dir)?;
    let personal_save = if save.folder.starts_with("joueur-") {
        let file = rom
            .file_name()
            .context("ROM filename missing")?
            .to_string_lossy();
        let game = settings.personal_save_root.join(saves::key(&file));
        let mut held = match nel3ab_emulator::personal::begin(
            &game,
            save.choice,
            person.as_deref().unwrap_or_default(),
            &settings.session_dir,
            &rom_file,
        )? {
            nel3ab_emulator::personal::Begun::Held(held) => held,
            refused => {
                say_why_not(&refused, save.choice);
                nel3ab_emulator::playback::Playback::Idle.store(&settings.session_dir)?;
                return Ok(servir_sans_jeu(
                    &server,
                    stopping,
                    &library,
                    &settings.session_dir,
                ));
            }
        };
        let local = saves::slot_dir(&settings.session_dir.join(SAVES), &file, &save.folder);
        // Monté, l'emplacement se range quand il est rendu: déclaré avant la
        // session de Dolphin, il est rendu après l'arrêt de son conteneur.
        nel3ab_emulator::personal::mount(&settings.session_dir, &local, &mut held)?;
        Some(publier(held))
    } else {
        None
    };
    let nand = match prepare_saves(&settings.session_dir, &rom, &disc, &save) {
        Ok(nand) => nand,
        Err(error) if personal_save.is_some() => {
            tracing::warn!(
                %error,
                "la sauvegarde personnelle n'a pas pu être préparée: la salle reste sur son menu"
            );
            nel3ab_emulator::playback::Playback::Idle.store(&settings.session_dir)?;
            nel3ab_emulator::personal::clear_mount(&settings.session_dir)?;
            drop(personal_save);
            return Ok(servir_sans_jeu(
                &server,
                stopping,
                &library,
                &settings.session_dir,
            ));
        }
        Err(error) => {
            tracing::warn!(%error, "les sauvegardes n'ont pas pu être préparées");
            None
        }
    };

    // La NAND est balayée AVANT de démarrer l'émulateur.
    //
    // Un disque qui quitte la bibliothèque laisse son entrée de NAND: un lien
    // qui ne mène nulle part. Dolphin parcourt la NAND au démarrage et lève une
    // exception dessus, qu'il ne rattrape pas — le processus meurt, aucune image
    // n'arrive, et la page reste noire. Ça a tué chaque démarrage pendant deux
    // jours, y compris pour des jeux GameCube, qui n'ont rien à faire de la NAND.
    //
    // Ici et pas au moment de poser un lien: ce qu'on retire est ce que le jeu
    // qu'on lance ne mentionne PAS, donc l'endroit qui pose un lien ne peut pas
    // le voir.
    // D'abord ramener dans la salle ce qui en sort et y a sa copie: le
    // 24 septembre 2026, quatre liens menaient encore au dossier d'avant les
    // salles multiples, invisible depuis le conteneur de Dolphin.
    for title in nel3ab_emulator::saves::repoint_nand(&settings.session_dir) {
        tracing::warn!(
            title = %title,
            "une sauvegarde de la NAND menait hors de la salle: ramenée à sa copie de la salle"
        );
    }
    for title in nel3ab_emulator::saves::sweep_nand(&settings.session_dir) {
        tracing::warn!(
            title = %title,
            "une sauvegarde de la NAND ne pointait sur rien, ou hors de la salle: entrée retirée"
        );
    }

    let listener = FrameListener::bind(&socket)?;

    // A string because the override is one; parsed first so a typo stops the
    // worker instead of being handed to Dolphin, which would ignore it in
    // silence and leave us wondering why the picture never changed size.
    // Ce jeu a-t-il déjà montré qu'il change de taille en route ? Lu AVANT le
    // réglage d'environnement, parce que le marqueur décrit le jeu et le réglage
    // décrit la machine: le premier gagne, sinon on retomberait en boucle.
    let internal_resolution = match std::env::var("NEL3AB_INTERNAL_RES") {
        Ok(text) => {
            let scale: u8 = text
                .trim()
                .parse()
                .with_context(|| format!("NEL3AB_INTERNAL_RES is not a number: {text}"))?;
            if !(1..=8).contains(&scale) {
                bail!("NEL3AB_INTERNAL_RES must be 1..=8, got {scale}");
            }
            scale.to_string()
        }
        // Two, not one, and measured on this machine over a minute each with a
        // browser watching:
        //
        //   ×1  640×480    encode 0.98 ms median, 1.98 max ·  2.0 Mbit/s · 59.9 fps
        //   ×2  1280×960   encode 1.96 ms median, 3.41 max ·  5.5 Mbit/s · 59.9 fps
        //   ×3  1920×1440  encode 6.62 ms median, 7.04 max · 10.3 Mbit/s · 54.3 fps
        //
        // Four times the pixels for one millisecond and three megabits, with the
        // frame rate untouched — nothing about ×1 was worth keeping. At ×3 the
        // server still holds (7 ms of a 16.7 ms budget, nothing dropped) but the
        // browser on THIS machine did not: its end-to-end latency p95 went from
        // 28 ms to 5.7 SECONDS. A client that cannot decode in time is a stall
        // however healthy the server is, so ×3 is available and not the default.
        Err(_) => "2".to_owned(),
    };

    // Every port the room serves gets a pipe and a `SIDevice`, and no other
    // does. The transport hands each browser one of these and only these.
    let mut ports = SlotSet::EMPTY;
    for raw in 1..=settings.players.get() {
        let slot = PlayerSlot::new(raw).map_err(|error| anyhow::anyhow!("{error}"))?;
        ports = ports.with(slot);
    }
    tracing::info!(players = settings.players.get(), "the room's size");
    let mut config = DolphinConfig::new(
        settings.dolphin.clone(),
        rom,
        settings.session_dir.clone(),
        ports,
    );
    // Une seule manette à la fois. Un jeu qui voit une manette GameCube ET une
    // Wiimote compte deux manettes pour une personne: à deux joueurs, le premier
    // occupe deux places et le second n'entre jamais. Mesuré sur Mario Kart Wii.
    config.pads = pads;
    tracing::info!(pads = %pads.encode(), "la manette que la salle présente");
    config.video_backend = VideoBackend::Vulkan;
    // Dolphin compiles a specialised shader the first time it meets a new
    // material, and stops the world while it does. Measured on this machine:
    // the pipeline waited 1.4 s, 1.7 s, 2.5 s and 2.7 s for a frame in separate
    // ten-second windows, with nothing dropped anywhere else — the emulator
    // itself was the stall, and it matches the 2.2 s gap a browser reported.
    //
    // Asynchronous ubershaders draw with a general-purpose shader while the
    // specialised one compiles in the background. It costs some fidelity for the
    // frames in between and a little GPU; it buys a stream that does not freeze
    // for two seconds, which is not a trade worth thinking about for a game.
    for (section, key, value) in [
        ("Settings", "ShaderCompilationMode", "2"),
        // And do not stall at boot waiting for the whole cache either.
        ("Settings", "WaitForShadersBeforeStarting", "False"),
        // The one that made the stream go quiet. Dolphin skips PRESENTING a
        // frame whose XFB is unchanged, and our export hook lives inside that
        // `if` (VideoCommon/Present.cpp: `if (!is_duplicate ||
        // !bSkipPresentingDuplicateXFBs) { Present(); ProcessFrameDumping(); }`).
        // So a game showing a still picture — a menu, a load, a pause — sends us
        // NOTHING, and measured on this machine that reached 2.1 s.
        //
        // For a console that is a saving. For a stream it is a catastrophe: the
        // viewer cannot tell a still picture from a dead link, its buffer
        // starves, and past two seconds the page tears the connection down and
        // reconnects — the "it freezes and loops on two or three images" that
        // sent me looking at the browser for hours.
        //
        // Presenting duplicates costs a re-encode of an identical frame, which
        // is a handful of bytes on a P-frame. A silent stream costs the session.
        ("Hacks", "SkipDuplicateXFBs", "False"),
        // How many times native the emulator renders. The frame ring, the
        // shader, the encoder and the page all take their size from what the
        // emulator announces, so this is the one number that changes the
        // resolution of the whole chain.
        ("Settings", "InternalResolution", &internal_resolution),
    ] {
        match nel3ab_emulator::ConfigOverride::new("Graphics", section, key, value) {
            Ok(over) => config.overrides.push(over),
            Err(error) => tracing::warn!(%error, key, "a graphics override was refused"),
        }
    }
    // La carte mémoire, et sans elle rien ne se sauvegarde.
    //
    // C'est le défaut qui a coûté le plus cher à trouver. Dolphin sans réglage
    // n'a AUCUNE carte: chaque jeu annonce « Data has been created » à chaque
    // démarrage, ne trouve jamais sa progression, et n'écrit rien à l'arrêt.
    // Aucune erreur nulle part, ni côté Dolphin ni côté worker. Vu le 30 août
    // 2026 en essayant de poser des sauvegardes toutes faites: elles étaient
    // ignorées, et j'ai cherché du côté du nom de fichier et du code d'éditeur
    // avant de comprendre qu'il n'y avait pas de carte du tout.
    //
    // Huit est `EXIDeviceType::MemoryCardFolder`, lu dans le code de Dolphin au
    // commit qu'on épingle plutôt que deviné. Le dossier plutôt qu'une image de
    // carte, parce que c'est ce qui donne un fichier par jeu, et c'est ce sur
    // quoi reposent les deux emplacements de sauvegarde.
    for (section, key, value) in [("Core", "SlotA", "8")] {
        match nel3ab_emulator::ConfigOverride::new("Dolphin", section, key, value) {
            Ok(over) => config.overrides.push(over),
            Err(error) => tracing::warn!(%error, key, "un réglage de carte a été refusé"),
        }
    }
    // La NAND d'une sauvegarde Wii personnelle, dans son emplacement
    // (`prepare_saves`).
    config.overrides.extend(nand);
    config.frame_socket = Some(socket);
    config.startup_timeout = Duration::from_mins(2);

    // The pipe has to exist, and be open for reading, before Dolphin looks for
    // it: ALSA's file plugin would otherwise create a plain file and the sound
    // would go quietly to disk.
    let mut sound = SoundTap::open(&settings.session_dir)?;
    tracing::info!(pipe = %sound.path().display(), "sound will come out here");

    // Personne d'autre ne doit écrire dans ce tuyau. On refuse de démarrer
    // plutôt que de servir un son haché à toute la salle.
    //
    // Le 2026-08-17, un Dolphin oublié d'une mesure de la veille tournait encore
    // sur ce même répertoire de session. Les deux écrivaient leur PCM dans le
    // même fichier, le worker lisait un mélange de deux parties, et le son a été
    // haché pendant une soirée. Rien n'a échoué: `sound_starved` est resté à
    // zéro, l'image restait regardable, et il a fallu chercher.
    //
    // Un quart de seconde d'écoute. Un émulateur qui tourne produit du son en
    // permanence, donc c'est mille fois plus qu'il n'en faut, et c'est payé une
    // fois au démarrage.
    //
    // Le refus est net, et systemd va donc redémarrer en boucle. C'est voulu:
    // la machine est dans un état que personne n'a demandé, et une boucle qui
    // dit pourquoi vaut mieux que douze heures de son cassé qui ne dit rien.
    if sound.intruder(Duration::from_millis(250)) {
        bail!(
            "somebody else is already writing sound into {}. Another emulator is \
             running on this session directory: `docker ps` will show it, and \
             stopping it is what fixes this. Two emulators on one pipe give a \
             room a chopped-up sound and nothing else to go on.",
            sound.path().display()
        );
    }

    // Le tube de vibration, créé AVANT que Dolphin ne démarre: sinon son propre
    // `open` créerait un fichier ordinaire et les secousses partiraient sur le
    // disque. Même ordre et même raison que pour le son.
    let mut rumble = RumbleTap::open(&settings.session_dir)?;
    config.rumble_pipe = Some(rumble.path().to_path_buf());
    tracing::info!(pipe = %rumble.path().display(), "la vibration remonte par ici");

    let session = match Session::start_controlled(&config, stopping, Some(&container)) {
        // Annulé pendant le démarrage: aucune salle n'a été ouverte,
        // donc aucune salle à fermer.
        Err(nel3ab_emulator::EmulatorError::Cancelled) => return Ok(false),
        result => result?,
    };
    // Publié dans `/roms`: le salon sait que Dolphin a démarré avant la
    // première image (ADR D43).
    server.moteur_lance();
    let mut workers = nel3ab_emulator::lifecycle::Workers::new(Arc::clone(stopping));
    let mut frames = match listener.accept_while(Duration::from_mins(2), || {
        !stopping.load(std::sync::atomic::Ordering::Relaxed)
    }) {
        Err(nel3ab_encoder::EncoderError::Cancelled) => return Ok(false),
        result => result?,
    };
    // Ready data returns immediately; only silence waits up to one second.
    frames.set_read_timeout(Duration::from_secs(1))?;
    let descriptor = *frames.descriptor();
    tracing::info!(
        slots = frames.slot_count(),
        width = descriptor.width,
        height = descriptor.height,
        modifier = format!("{:#018x}", descriptor.modifier),
        "the emulator announced its frame ring"
    );

    let context = Context::open(&settings.render_node)?;
    let mut pipeline = Pipeline::build(&context, &settings.render_node, &frames)?;
    // La salle DIT ce qu'elle sait produire, dès qu'elle le sait.
    //
    // Sans cette ligne le serveur acceptait des spectateurs en demi-format qu'il
    // ne pouvait pas servir: zéro image, le son qui continue, et un écran noir
    // que ni le rechargement ni le vidage du cache ne réparent, puisque le choix
    // du format vit dans le navigateur. Trouvé le 30 août 2026 sur Mario Kart
    // Wii, dont l'anneau fait 1216x912: la moitié de 912 n'est pas un nombre
    // entier de macroblocs de seize, donc le petit encodeur n'ouvre pas.
    server.half_offered(pipeline.half.is_some());

    // Input runs on its own thread, writing the moment a frame lands rather than
    // once per picture. Measured before: a full frame period of avoidable lag,
    // p50 15.55 ms, because a write locked to the frame notification always
    // landed just after the emulator polled its pipe.
    let pad = session.pad_writer();
    // Un SECOND écrivain pour la boucle principale: le premier part vivre dans
    // le fil des entrées. Les deux partagent le même verrou par-dessous, donc ce
    // n'est pas un second chemin vers l'émulateur, c'est la même porte.
    let hotplug = session.pad_writer();

    // Ce qui est branché au bout de chaque Wiimote, affirmé une fois au démarrage.
    //
    // # Pourquoi ça ne peut pas rester dans le fichier
    //
    // Le fichier de correspondances n'écrit plus de nom d'extension: il écrit un
    // calcul qui lit le tuyau de contrôle, pour que l'extension puisse changer
    // sans relancer le jeu. Personne ne tenant rien, ce calcul rend le Nunchuk.
    // Une salle réglée sur la guitare obtiendrait donc un Nunchuk si cette
    // boucle n'existait pas — et Guitar Hero III n'obéit alors qu'au bouton A.
    //
    // L'état vit ici, chez le worker, et il est réaffirmé à chaque démarrage:
    // c'est ce qui rend le tuyau de contrôle sans mémoire, et donc réparable.
    for slot in config.slots.iter() {
        let extension = if pads.at(slot) == nel3ab_emulator::PadKind::Guitar {
            nel3ab_emulator::Extension::Guitare
        } else if pads.at(slot) == nel3ab_emulator::PadKind::WiimoteOnly {
            nel3ab_emulator::Extension::None
        } else {
            nel3ab_emulator::Extension::Nunchuk
        };
        if let Err(error) = pad.set_extension(slot, extension) {
            // Un avertissement et pas un arrêt: la partie tourne, et une
            // extension qui n'a pas pu être demandée laisse le Nunchuk, qui est
            // jouable pour presque tout. Mourir ici serait pire que le défaut.
            tracing::warn!(%error, slot = slot.get(), "l'extension n'a pas pu être branchée");
        } else {
            tracing::info!(
                slot = slot.get(),
                extension = extension.name(),
                "extension branchée"
            );
        }
    }
    // Why a flag rather than "am I the last one holding the server": the loops
    // below used to break on `Arc::strong_count(&server) == 1`, which was CORRECT
    // when the pad thread was the only extra holder and became unsatisfiable the
    // day the sound thread added a second. Two holders each waiting for the count
    // to reach one wait for each other, so neither leaves, `join` never returns,
    // and `session.shutdown()` below is never reached — the worker hangs with
    // Dolphin still running, and systemd sees a live process and never restarts
    // it. A count that means "how many of us are there" cannot express "we are
    // done"; this can, and adding a third thread cannot break it.
    let applied = Arc::new(std::sync::atomic::AtomicU64::new(0));
    // Le fil qui endort le jeu quand la salle se vide.
    //
    // Un fil à part et pas la boucle principale, parce que la boucle BLOQUE sur
    // l'image suivante: une fois le jeu gelé, plus aucune image n'arrive, donc
    // elle ne pourrait jamais s'apercevoir que quelqu'un est revenu.
    //
    // Un demi-seconde entre deux regards. Le gel attend une minute de salle
    // vide, le réveil ne doit rien attendre du tout: quelqu'un qui arrive
    // regarde une image figée pendant ce délai-là.
    let sleeping = Arc::new(std::sync::atomic::AtomicBool::new(false));
    // Combien de temps la salle a passé en pause, en microsecondes, depuis le
    // démarrage.
    //
    // Sans ce compteur, une sieste était indiscernable d'une panne. Le worker
    // attend son image prochaine aussi longtemps que dure la pause, et
    // `waiting_max_ms` enregistrait cette attente: `just sessions` annonçait
    // « l'émulateur a fait attendre 6 310 436 ms » pour une salle qui dormait
    // une heure quarante-cinq. Sur les 63 tranches signalées en trois jours de
    // journal, 7 étaient des siestes.
    //
    // Retranché de l'attente là où l'attente est mesurée, et publié à part pour
    // que la sieste reste visible plutôt que gommée.
    let slept_micros = Arc::new(std::sync::atomic::AtomicU64::new(0));
    let nap_thread = {
        let server = Arc::clone(&server);
        let stopping = Arc::clone(stopping);
        let slept_micros = Arc::clone(&slept_micros);
        let sleeping = Arc::clone(&sleeping);
        std::thread::Builder::new()
            .name("nap".to_owned())
            .spawn(move || {
                let mut nap = Nap::new();
                // Rempli quand le gel a RÉUSSI, vidé au réveil. Poser l'instant
                // avant de savoir si docker a suivi compterait comme dormie une
                // salle qui ne s'est jamais endormie.
                let mut asleep_since: Option<Instant> = None;
                while !stopping.load(std::sync::atomic::Ordering::Relaxed) {
                    std::thread::sleep(Duration::from_millis(500));
                    // Tout ce qui a besoin que la salle tourne, et pas seulement
                    // les spectateurs du grand format. Voir `nap::Busy`.
                    let busy = nap::Busy {
                        watching: server.watchers() + server.half_watchers(),
                        holding: server.pads_held(),
                        wanted: server.rom_wanted(),
                    };
                    let Some(what) = nap.saw(busy, Instant::now(), nap::GRACE) else {
                        continue;
                    };
                    // Le temps dormi est crédité AVANT de dégeler, et l'ordre
                    // est tout le sujet.
                    //
                    // Posé après, il arrivait trop tard: `docker unpause` rend
                    // la main, Dolphin repart et pousse une image dans la
                    // milliseconde, et la boucle d'images lisait le compteur
                    // avant que le fil de sieste ait fini d'y ajouter. Observé
                    // le 29 août 2026 sur la vraie salle, à la seconde près:
                    //
                    //   23:51:17  avertissement, attente 319 811 ms
                    //   23:51:17  tranche: dormi 0 ms, attente max 319 811 ms
                    //   23:51:17  Wake
                    //   23:51:27  tranche: dormi 319 795 ms, attente max 15 ms
                    //
                    // La sieste tombait donc dans la tranche SUIVANTE, et celle
                    // du réveil gardait l'attente entière: exactement le défaut
                    // que ce compteur existe pour supprimer.
                    //
                    // Crédité d'abord, il ne peut plus arriver en retard: rien
                    // ne peut produire une image tant que le dégel n'a pas été
                    // demandé. Le prix est de quelques millisecondes de sieste
                    // non comptées, celles de l'appel lui-même, et c'est le bon
                    // côté sur lequel se tromper.
                    if what == nap::Move::Wake
                        && let Some(since) = asleep_since.take()
                    {
                        let micros = u64::try_from(since.elapsed().as_micros()).unwrap_or(u64::MAX);
                        slept_micros.fetch_add(micros, std::sync::atomic::Ordering::Relaxed);
                    }
                    match tell_docker(&container, what) {
                        Ok(()) => {
                            sleeping.store(
                                what == nap::Move::Sleep,
                                std::sync::atomic::Ordering::Relaxed,
                            );
                            if what == nap::Move::Sleep {
                                asleep_since = Some(Instant::now());
                            }
                            tracing::info!(?what, "le jeu a été gelé ou réveillé");
                        }
                        // Jamais fatal: une salle qui refuserait de servir parce
                        // qu'elle n'a pas su s'endormir serait cassée par une
                        // économie.
                        Err(error) => tracing::warn!(%error, ?what, "docker n'a pas suivi"),
                    }
                }
            })
    }?;

    let last_input = Arc::new(Mutex::new(None::<Instant>));
    let input_thread = {
        workers.add(nap_thread);
        let applied = Arc::clone(&applied);
        let last_input = Arc::clone(&last_input);
        let server = Arc::clone(&server);
        let stopping = Arc::clone(stopping);
        std::thread::Builder::new()
            .name("pad".to_owned())
            .spawn(move || {
                loop {
                    // A deadline rather than a wait forever, so this notices the
                    // session ending instead of outliving it.
                    let frames = server.wait_input(Duration::from_millis(250));
                    if stopping.load(std::sync::atomic::Ordering::Relaxed) {
                        break;
                    }
                    if frames.is_empty() {
                        continue;
                    }
                    for frame in &frames {
                        if let Err(error) = pad.send(frame) {
                            tracing::warn!(%error, "an input frame could not be delivered");
                        }
                    }
                    applied.fetch_add(
                        u64::try_from(frames.len()).unwrap_or(0),
                        std::sync::atomic::Ordering::Relaxed,
                    );
                    if let Ok(mut at) = last_input.lock() {
                        *at = Some(Instant::now());
                    }
                }
            })
            .context("starting the pad thread")?
    };

    // One clock for both streams, so a chunk of sound and a picture taken at the
    // same moment carry the same number.
    let started = Instant::now();

    // Sound rides its own thread because it has its own pace: the tap takes
    // 48000 frames a second, and a picture that takes 20 ms to encode must not
    // hold a chunk of sound back by 20 ms.
    // Chunks the tap had to invent because nothing was in the pipe. Reported
    // alongside everything else because it is what says the pipe is now too
    // small: it was shrunk from 64 KiB to 8 to cut 341 ms of standing delay, and
    // this is the counter that would show the cut going too far.
    let sound_starved = Arc::new(std::sync::atomic::AtomicU64::new(0));
    let sound_thread = {
        workers.add(input_thread);
        let server = Arc::clone(&server);
        let stopping = Arc::clone(stopping);
        let sound_starved = Arc::clone(&sound_starved);
        std::thread::Builder::new()
            .name("sound".to_owned())
            .spawn(move || {
                let mut sound = sound;
                let standing = sound.standing_delay();
                let mut chunk = [0_u8; CHUNK_BYTES];
                loop {
                    sound.next_chunk(&mut chunk);
                    if stopping.load(std::sync::atomic::Ordering::Relaxed) {
                        break;
                    }
                    // Dated back by what the pipe was holding, so the stamp
                    // names when this sound was PRODUCED rather than when we got
                    // round to reading it. Saturating, because the first chunks
                    // of a session are younger than the pipe is deep.
                    let captured = started.elapsed().saturating_sub(standing);
                    sound_starved.store(sound.starved(), std::sync::atomic::Ordering::Relaxed);
                    let _delivered = server.send_sound(
                        u64::try_from(captured.as_micros()).unwrap_or(u64::MAX),
                        &chunk,
                    );
                }
                tracing::info!(starved = sound.starved(), "the sound thread stood down");
            })
            .context("starting the sound thread")?
    };

    let mut produced = 0_u64;
    let mut coded_bytes = 0_u64;
    let mut reported_bytes = 0_u64;
    // Les pertes déjà rapportées, pour n'annoncer que celles de la tranche.
    // Ce que chaque spectateur avait perdu à la fenêtre précédente, par numéro.
    // Un spectateur qui part disparaît de la relève suivante, donc la table se
    // remplace en entier plutôt que de se mettre à jour: sinon elle grandirait
    // d'un souvenir par reconnexion, toute la soirée.
    workers.add(sound_thread);
    let mut health_before: std::collections::HashMap<u64, (u64, u64, u64)> =
        std::collections::HashMap::new();
    let mut reported_dropped = 0_u64;
    let mut reported_half_dropped = 0_u64;
    let mut reported_slept = 0_u64;
    let mut reported = Instant::now();
    // When a pad state was last handed to the emulator, so the wait until the
    // next picture can be measured. This is the plumbing's share of input
    // latency and nothing more: the game's own logic adds frames on top, and
    // that part is the game's to spend.
    // Par `Timings` comme les quatre autres distributions, et pas par un
    // tableau et une fonction locale.
    //
    // Le défaut que ça corrige: la fonction locale rendait zéro sur un ensemble
    // vide, donc une tranche où personne n'avait appuyé annonçait « 0.0 ms »
    // comme s'il s'agissait d'un résultat exceptionnel. Sur trente heures de
    // journal, 5 936 tranches sur 10 694 disaient ça, soit 56 % de chiffres qui
    // n'en étaient pas. `Summary` porte le nombre d'échantillons dont il est
    // tiré, précisément parce qu'un percentile sans ce nombre ne se pèse pas.
    let mut input_to_frame = Timings::new(2048);
    // Where the time goes, per window. A stutter has to be attributable before
    // it can be fixed, and "the pipeline slowed down" names nothing.
    // One window per stage, drained on every report. A ten-second window holds
    // 600 frames; the cap is two thousand, which only a runaway loop could reach.
    let mut wait_times = Timings::new(2048);
    // Bytes per access unit. The tail of THIS is the key frame: one a second at
    // a one-second GOP, and what a network has to absorb in one burst.
    let mut frame_bytes = Timings::new(2048);
    let mut convert_times = Timings::new(2048);
    let mut encode_times = Timings::new(2048);

    let mut silence = nel3ab_emulator::lifecycle::Silence::new(Instant::now());
    loop {
        if stopping.load(std::sync::atomic::Ordering::Relaxed) {
            break;
        }
        // Retain launch/close before waiting: an intentionally sleeping or
        // stalled emulator must not prevent a request from being handled.
        if server.stop_requested() {
            match nel3ab_emulator::playback::Playback::Idle.store(&settings.session_dir) {
                Ok(()) => break,
                Err(error) => {
                    tracing::error!(%error, "game close could not be retained");
                    server.cancel_stop();
                }
            }
        }
        if remember_request(&server, &library, &settings.session_dir) {
            break;
        }
        // Input first. A pad frame that arrived while the last picture was
        // encoding should reach the emulator before it renders the next one —
        // half a frame of latency, free, for putting this line above the wait.
        //
        // The transport hands back at most one state per port, because a pad is
        // a level and only the newest can ever be applied. The coalescing used
        // to live here over a 64-deep queue; it belongs where the states are
        // written, which is also where a queue could overflow and did.
        let iteration = Instant::now();
        let slept_before = slept_micros.load(std::sync::atomic::Ordering::Relaxed);
        // L'emprunt est rendu AVANT de toucher à `frames`.
        //
        // `next_frame` rend une image qui emprunte la source, donc le
        // vérificateur garde l'emprunt vivant sur tout un `match`, y compris
        // dans la branche d'erreur qui n'emprunte rien. Séparer la décision de
        // la prise est ce qui permet de reconstruire la chaîne ici plutôt que de
        // s'arrêter.
        let taken = frames.next_frame();
        if matches!(taken, Err(nel3ab_encoder::EncoderError::FrameIdle)) {
            drop(taken);
            match silence.saw(
                false,
                sleeping.load(std::sync::atomic::Ordering::Relaxed),
                Instant::now(),
            ) {
                Health::Warn => {
                    tracing::warn!("emulator awake but no frames; waiting before recovery");
                }
                Health::Restart => {
                    tracing::error!("emulator awake without frames for 30 seconds; restarting");
                    break;
                }
                Health::Healthy => {}
            }
            continue;
        }
        silence.saw(true, false, Instant::now());
        if matches!(taken, Err(nel3ab_encoder::EncoderError::RingChanged { .. })) {
            drop(taken);
            // Un changement de taille n'est pas une panne, et le traiter comme
            // telle faisait tourner la salle en boucle sur deux jeux. Super
            // Mario Strikers présente ses menus à la taille native, et Mario
            // Power Tennis passe de 50 à 60 Hz, donc de 528 lignes à 448.
            //
            // La source a DÉJÀ adopté le nouvel anneau: il ne reste qu'à refaire
            // la chaîne, par le même chemin qu'au démarrage. Les anciennes
            // images importées sont détruites en étant remplacées, ce qui est
            // légal après la fermeture de leurs dma-buf, l'import ayant pris sa
            // propre référence sur l'objet.
            //
            // Le flux change alors de taille sous les yeux du navigateur. Il
            // sait faire: le nouvel encodeur commence par une image clé avec ses
            // en-têtes, et la page traverse déjà ça à chaque changement de jeu.
            pipeline = Pipeline::build(&context, &settings.render_node, &frames)?;
            // La taille a pu changer avec le jeu: on le redit.
            server.half_offered(pipeline.half.is_some());
            let now = *frames.descriptor();
            tracing::info!(
                width = now.width,
                height = now.height,
                slots = frames.slot_count(),
                "le jeu a changé la taille de son image; la chaîne a été refaite"
            );
            continue;
        }
        let frame = match taken {
            Ok(frame) => frame,
            Err(error) => {
                tracing::info!(%error, "the emulator stopped producing frames");
                break;
            }
        };
        let Some(source) = pipeline.sources.get(frame.slot() as usize) else {
            bail!(
                "the emulator announced slot {} outside its own ring",
                frame.slot()
            );
        };

        // The modulo first, so the value cast is always small:
        // grows without bound over a long session and the pool has three slots.
        let index = usize::try_from(produced % pipeline.targets.len() as u64).unwrap_or(0);
        let Some(target) = pipeline.targets.get(index) else {
            bail!("the encode pool shrank underneath us");
        };
        // The first frame after an input: how long the plumbing made it wait.
        if let Ok(mut slot) = last_input.lock()
            && let Some(at) = slot.take()
        {
            input_to_frame.observe(at.elapsed());
        }
        // L'attente, moins ce que la salle a passé en pause pendant cette
        // attente-là. Une salle qui dort n'est pas un émulateur qui hoquette, et
        // les confondre envoyait chercher une panne là où il n'y en avait pas.
        let napped = Duration::from_micros(
            slept_micros
                .load(std::sync::atomic::Ordering::Relaxed)
                .saturating_sub(slept_before),
        );
        let waited = nap::awake_wait(iteration.elapsed(), napped);
        // A ten-second summary says a stall HAPPENED; it cannot say WHEN, and
        // "when" is the only thing that lets a profile of the emulator be
        // aligned with it. Named at the instant, so a sampler running alongside
        // has something to line up against.
        if waited >= STALL {
            tracing::warn!(
                waited_ms = waited.as_secs_f64() * 1000.0,
                produced,
                "the emulator went quiet"
            );
        }
        // Le demi-format n'est encodé que si quelqu'un le regarde. Relu à chaque
        // image parce qu'on peut basculer en pleine partie, et ça ne coûte
        // qu'un verrou sur une liste de zéro à quatre éléments. Une salle où
        // tout le monde a une bonne connexion ne paie donc rien pour lui.
        let wanted_half = pipeline.half.is_some() && server.half_watchers() > 0;
        // Et la pleine taille aussi, ce qui manquait.
        //
        // Le demi-format se taisait déjà quand personne ne le regardait; la
        // pleine taille tournait toujours. Une salle vide faisait donc convertir
        // et encoder soixante images par seconde pour personne, mesuré à environ
        // six watts en continu le 18 août 2026 (trois paires alternées, étendue
        // de 4,0 à 6,6 W).
        //
        // Relu à chaque image, comme pour le demi-format: on peut arriver en
        // pleine partie, et ça ne coûte qu'un verrou sur une liste de zéro à
        // quatre éléments.
        let wanted_full = server.watchers() > 0;
        let shading = Instant::now();
        let plane = source.plane();
        let picture = Source {
            image: plane.image(),
            view: plane.view(),
            width: pipeline.descriptor.width,
            height: pipeline.descriptor.height,
            ownership: Ownership::Foreign,
        };
        if wanted_full {
            pipeline.converter.convert(picture, target)?;
        }
        // Ici et pas plus bas: la source appartient encore à l'émulateur jusqu'au
        // `drop(frame)` d'en dessous, et lire ses pixels après l'avoir rendue est
        // exactement la course que ce projet a déjà payée une fois.
        if wanted_half && let Some(small) = &pipeline.half {
            small.convert(picture, index)?;
        }
        let shader_took = shading.elapsed();
        // Released only now: the conversion has been waited on, so the emulator
        // cannot overwrite pixels the shader has not read.
        drop(frame);
        // Somebody just opened the page. Without this they see nothing until the
        // next scheduled IDR — up to a second with a one-second GOP.
        // Somebody just opened the page, or a page that already had one asked
        // for a new starting point: a decoder that died, a tab that came back.
        // Both want the same thing and one key frame answers both.
        if server.take_joined() || server.take_key_frame_request() {
            pipeline.encoder.force_key_frame();
        }
        // Quelqu'un veut autre chose au bout de sa Wiimote, et ça se fait SANS
        // rien arrêter — contrairement au changement de jeu juste en dessous,
        // qui stoppe le worker. Une extension n'est pas un appareil: Dolphin
        // l'échange en cours de partie, comme on débranche un Nunchuk pour
        // brancher une guitare sans éteindre la console.
        for (seat, code) in server.take_extension_requests() {
            let asked = nel3ab_emulator::Extension::from_code(code);
            if let Err(error) = hotplug.set_extension(seat, asked) {
                tracing::warn!(%error, slot = seat.get(), "l'extension n'a pas pu être branchée");
            } else {
                let changed = pads.with_extension(seat, asked);
                if changed != pads {
                    pads = changed;
                    server.set_devices(pads.codes());
                    if let Some(index) = current
                        && let Err(error) =
                            pads.save_for(&settings.session_dir, &library[index].file)
                    {
                        tracing::warn!(%error, "la nouvelle extension n'a pas été retenue sur disque");
                    }
                }
                tracing::info!(
                    slot = seat.get(),
                    extension = asked.name(),
                    "extension branchée en cours de partie"
                );
            }
        }
        let encoding = Instant::now();

        let captured = started.elapsed();
        let slot_index = u32::try_from(index).unwrap_or(0);
        // L'image est TOUJOURS reprise et rendue à l'anneau, même sans public:
        // la garder bloquerait l'émulateur au bout de trois images. Ce qu'on
        // saute est le travail du GPU, pas la lecture.
        if let Some(coded) = wanted_full
            .then(|| pipeline.encoder.encode(slot_index))
            .transpose()?
            .flatten()
        {
            // What the stream actually costs a network. Latency says whether the
            // machine keeps up; this says whether the link can carry it, and
            // they are different questions with different answers.
            coded_bytes += coded.len() as u64;
            #[expect(
                clippy::cast_precision_loss,
                reason = "an access unit is tens of kilobytes; f64 is exact for \
                          every value this can hold"
            )]
            frame_bytes.record(coded.len() as f64);
            // The return value says whether a watcher was behind. Counted by
            // the server itself and reported below, so it is deliberately
            // discarded here rather than branched on.
            let _delivered = server.send(&Packet {
                captured_micros: u64::try_from(captured.as_micros()).unwrap_or(u64::MAX),
                annex_b: coded,
            });
        }
        if wanted_half && let Some(small) = &mut pipeline.half {
            small.encode_and_send(&server, slot_index, captured)?;
        }

        // La vibration que l'émulateur vient de demander, rendue à la page qui
        // tient cette manette. Une lecture non bloquante par image: le tube est
        // vide la plupart du temps, puisque seuls les CHANGEMENTS y passent.
        for shake in rumble.drain() {
            if let Ok(port) = PlayerSlot::new(shake.port) {
                server.rumble(port, shake.level);
            }
        }

        produced += 1;
        wait_times.observe(waited);
        convert_times.observe(shader_took);
        encode_times.observe(encoding.elapsed());

        if reported.elapsed() >= Duration::from_secs(10) {
            // Distributions, with the count they were drawn from. This used to
            // be four maxima, and a maximum cannot answer "did that change
            // help": it moves with the length of the run and describes exactly
            // one frame. `max` is still here, as a diagnostic and not as the
            // number to compare.
            let (wait, convert, encode) = (
                wait_times.summary(),
                convert_times.summary(),
                encode_times.summary(),
            );
            let bytes = frame_bytes.summary();
            let pressed = input_to_frame.summary();
            tracing::info!(
                produced,
                // Les deux flux séparément, et QUI les regarde.
                //
                // Sans ces quatre nombres, une ligne de ce journal ne peut pas
                // répondre à la seule question qu'on lui pose après coup: « son
                // image a sauté à telle seconde, est-ce que ça venait d'ici ? »
                // Zéro image jetée avec deux spectateurs répond non, et c'est
                // une réponse. Le même zéro sans savoir si quelqu'un regardait
                // n'en est pas une.
                watchers = server.watchers(),
                half_watchers = server.half_watchers(),
                // Une salle qui change de règle toute seule doit le dire: sans
                // cette ligne, personne ne comprend pourquoi quelqu'un a pu
                // lancer un jeu alors qu'il n'est pas propriétaire.
                owner_away = server.owner_away(),
                dropped = server.dropped(),
                half_dropped = server.half_dropped(),
                // Et les mêmes sur CETTE tranche de dix secondes.
                //
                // Les totaux seuls se lisent mal: après une mauvaise minute,
                // « 439 jetées » se répète sur toutes les lignes suivantes et
                // une soirée entière a l'air cassée. Un lecteur peut soustraire
                // deux lignes, mais pas quand le worker a redémarré entre les
                // deux, et c'est justement là qu'on regarde.
                dropped_now = server.dropped() - reported_dropped,
                half_dropped_now = server.half_dropped() - reported_half_dropped,
                inputs_received = server.inputs_received(),
                inputs_applied = applied.load(std::sync::atomic::Ordering::Relaxed),
                sound_starved = sound_starved.load(std::sync::atomic::Ordering::Relaxed),
                // Le temps passé en pause pendant cette tranche. Zéro veut
                // dire « la salle est restée éveillée », ce qui est une mesure
                // et pas une absence: le champ est écrit à chaque tranche.
                // En millisecondes entières, par `Duration` plutôt que par une
                // division: une sieste se compte en minutes, et un flottant y
                // ajouterait une précision dont personne n'a l'usage.
                slept_ms = u64::try_from(
                    Duration::from_micros(
                        slept_micros
                            .load(std::sync::atomic::Ordering::Relaxed)
                            .saturating_sub(reported_slept),
                    )
                    .as_millis(),
                )
                .unwrap_or(u64::MAX),
                frames = wait.samples,
                waiting_p50_ms = wait.p50,
                waiting_p95_ms = wait.p95,
                waiting_p99_ms = wait.p99,
                waiting_max_ms = wait.max,
                converting_p50_ms = convert.p50,
                converting_p95_ms = convert.p95,
                converting_max_ms = convert.max,
                encoding_p50_ms = encode.p50,
                encoding_p95_ms = encode.p95,
                encoding_p99_ms = encode.p99,
                encoding_max_ms = encode.max,
                frame_bytes_p50 = bytes.p50,
                frame_bytes_p95 = bytes.p95,
                frame_bytes_p99 = bytes.p99,
                frame_bytes_max = bytes.max,
                megabits_per_second = megabits(coded_bytes - reported_bytes, reported.elapsed()),
                // Le NOMBRE avant les percentiles: zéro échantillon veut dire
                // « personne n'a appuyé », pas « zéro milliseconde ».
                input_to_frame_samples = pressed.samples,
                input_to_frame_p50_ms = pressed.p50,
                input_to_frame_p95_ms = pressed.p95,
                "streaming"
            );

            report_viewers(&server, &mut health_before);

            reported = Instant::now();
            reported_bytes = coded_bytes;
            reported_dropped = server.dropped();
            reported_half_dropped = server.half_dropped();
            reported_slept = slept_micros.load(std::sync::atomic::Ordering::Relaxed);
            wait_times.clear();
            frame_bytes.clear();
            convert_times.clear();
            encode_times.clear();
            input_to_frame.clear();
        }
    }

    // Said once, to everybody. Both threads check it within their own wait —
    // 250 ms for the pad, 10 ms for the sound — so this returns promptly.
    drop(workers);
    // Lu AVANT de rendre le serveur: la fermeture est décidée par le fil
    // d'inactivité, qui a fini son travail quand on arrive ici, et l'`Arc`
    // ne survit pas à la ligne suivante.
    let fermee = server.room_closing();
    drop(server);
    // TOUJOURS réveiller avant d'arrêter, même si on ne pense pas dormir.
    //
    // Un conteneur en pause ne reçoit aucun signal: le `SIGTERM` de `shutdown`
    // n'atteindrait rien, l'escalade en `SIGKILL` tuerait le client docker, et
    // le jeu resterait gelé pour toujours pendant que le worker suivant en
    // lancerait un second à côté. C'est exactement l'émulateur orphelin qui a
    // volé les entrées pendant douze heures en août.
    //
    // Sans condition, parce que la condition serait un état à croire. Dégeler ce
    // qui n'est pas gelé rend une erreur qu'on ignore; oublier de dégeler coûte
    // une soirée.
    let status = session.shutdown()?;
    tracing::info!(%status, "emulator stopped; worker exiting");
    Ok(fermee)
}

/// Writes down which game to boot next. `true` means the worker should stop.
///
/// A position the library does not have is refused rather than clamped: a page
/// asking for a game that is not there is a page holding a list somebody has
/// changed, and booting its neighbour instead is a surprise nobody asked for.
///
/// A choice that cannot be written down does NOT stop the worker either, and
/// that ordering is the point: stopping first and failing to record afterwards
/// would restart the room on the same game with no explanation.
///
/// The game, its save slot and the person who launches it are written down
/// together, or the launch is cancelled (`false`) with its reason in the
/// journal and the ones already written take back their previous value. The
/// page is not told: an accepted launch that never starts reaches the loading
/// screen's limit, as a cancelled `chosen-rom` always has.
fn remember_choice(
    library: &[Rom],
    index: usize,
    choice: SaveChoice,
    person: &str,
    pads: nel3ab_emulator::PadSetup,
    session_dir: &std::path::Path,
) -> bool {
    let Some(game) = library.get(index) else {
        tracing::warn!(index, games = library.len(), "no such game");
        return false;
    };
    // Un numéro de 2 à 99 n'a de dossier qu'avec une personne utilisable. La
    // ligne et l'ordre refusent déjà le tiret; une adresse sans lettre ni
    // chiffre passe leur lecture, et elle s'arrête ici, avant toute écriture.
    if saves::folder_for(choice, Some(person)).is_none() {
        tracing::error!(%choice, "lancement annulé : un numéro de sauvegarde sans personne");
        return false;
    }
    if let Err(error) = pads.save_for(session_dir, &game.file) {
        tracing::error!(%error, "les manettes n’ont pas pu être retenues, lancement annulé");
        return false;
    }
    // Sans suivre de lien (ADR D36) : le conteneur écrit ce dossier, et un lien
    // laissé à l'un de ces noms faisait écrire le nom du jeu ou l'adresse de
    // la personne sur l'hôte (relecture finale du 25 novembre 2026).
    let write = |name: &str, contents: &[u8]| {
        nel3ab_emulator::session_file::write_no_follow(session_dir, name, contents)
    };
    // L'emplacement de sauvegarde, la personne et le jeu changent ENSEMBLE,
    // ou pas du tout. Chacun annule le lancement s'il ne s'écrit pas (défaut
    // 1.8 c, 7 décembre 2026) : un fichier qui ne s'écrit pas garde sa valeur
    // d'avant, et le jeu suivant serait parti sur l'emplacement ou la personne
    // du lancement précédent. Les écrits d'avant lui reprennent alors leur
    // valeur (`Together::undo`, relecture du 8 décembre 2026) : le jeu qui
    // échouait après les deux autres laissait le jeu d'Ami retenu avec
    // l'emplacement et la personne de Bo, et le départ suivant du worker
    // l'aurait ouvert dans la sauvegarde de Bo.
    //
    // L'ordre reste un choix, pour deux raisons :
    // - le jeu en dernier, donc jamais défait : le salon lit dans la date de
    //   `chosen-rom` l'instant du choix (`session_salle.py`), et une remise
    //   la mettrait à l'instant du lancement annulé ;
    // - l'emplacement avant la personne : si une remise échoue elle aussi,
    //   seule une personne restée en place peut ouvrir le jeu d'avant dans la
    //   sauvegarde d'un autre, et elle n'est écrite que si l'emplacement l'a
    //   été. Un échec à l'emplacement ne touche ni la personne ni le jeu.
    //
    // La personne s'écrit MÊME vide, pour effacer celle d'avant : sans ça, le
    // lancement suivant jouerait sur la sauvegarde de la personne précédente.
    let mut launch = nel3ab_emulator::session_file::Together::new(session_dir, KEPT_MAX);
    for (name, contents, what) in [
        (
            SAVE_CHOICE,
            choice.to_string().into_bytes(),
            "l'emplacement de sauvegarde",
        ),
        (SAVE_PERSON, person.as_bytes().to_vec(), "qui lance"),
        (CHOICE, game.file.as_bytes().to_vec(), "le jeu"),
    ] {
        if let Err(error) = launch.write(name, &contents) {
            tracing::error!(%error, "lancement annulé : {what} n'a pas pu être retenu");
            launch.undo();
            return false;
        }
    }
    // Les trois s'accordent dès ici. Un échec plus loin (la demande de partie
    // neuve, l'état de lecture) annule le lancement sans les défaire, comme
    // avant le 8 décembre : ils décrivent alors ce lancement, au nom de qui
    // l'a demandé, et jamais un mélange de deux.
    // La manette voyage avec le reste. Un échec ici garde la manette retenue
    // d'avant, ce qui n'écrit dans aucune sauvegarde et se corrige d'un clic.
    if let Err(error) = write(PAD_CHOICE, pads.codes()[0].to_string().as_bytes()) {
        tracing::warn!(%error, "la manette n'a pas pu être retenue");
    }
    if let Err(error) = nel3ab_emulator::personal::request(session_dir, choice, person, &game.file)
    {
        tracing::error!(%error, "la nouvelle partie personnelle n'a pas pu être retenue");
        return false;
    }
    if let Err(error) = nel3ab_emulator::playback::Playback::Playing.store(session_dir) {
        tracing::error!(%error, "lancement annulé : la salle ne peut pas quitter le repos");
        return false;
    }
    tracing::info!(game = game.name, "booting another game; stopping for it");
    true
}

/// Suit l'ordre d'ouverture que le salon a posé, s'il y en a un (D17).
///
/// Le jeu est résolu par sa clé contre CETTE bibliothèque. Une clé absente
/// laisse la salle sur son menu, et pas sur `settings.rom`: on a ouvert la
/// salle pour un jeu précis, en démarrer un autre serait une surprise. La
/// manette est celle retenue pour ce jeu dans cette salle, sinon la dernière
/// retenue, comme au démarrage ordinaire; un jeu GameCube garde la sienne.
///
/// Tout échec laisse la salle sur son menu (`Playback::Idle`), que le salon a
/// déjà posé en l'ouvrant: un ordre qu'on ne suit pas n'allume aucun jeu.
fn open_on_order(library: &[Rom], session_dir: &Path) {
    let order = match nel3ab_emulator::take_open_order(session_dir) {
        Ok(Some(order)) => order,
        Ok(None) => return,
        Err(error) => {
            tracing::warn!(%error, "l'ordre d'ouverture n'a pas pu être retiré ; il n'est pas suivi");
            return;
        }
    };
    let stays_on_menu = |why: &str| {
        tracing::warn!(
            key = order.key.as_str(),
            why,
            "la salle s'ouvre sur son menu"
        );
        if let Err(error) = nel3ab_emulator::playback::Playback::Idle.store(session_dir) {
            tracing::error!(%error, "le menu n'a pas pu être retenu");
        }
    };
    let Some(index) = nel3ab_emulator::position_of(library, &order.key) else {
        stays_on_menu("ce jeu n'est plus dans la bibliothèque");
        return;
    };
    let pads = nel3ab_emulator::PadSetup::load_for(session_dir, &library[index].file)
        .unwrap_or_else(|| {
            let code = kept(session_dir, PAD_CHOICE)
                .and_then(|kept| kept.trim().parse::<u8>().ok())
                .unwrap_or(0);
            nel3ab_emulator::PadKind::from_code(code).into()
        });
    if remember_choice(library, index, order.save, &order.person, pads, session_dir) {
        tracing::info!(
            key = order.key.as_str(),
            "la salle s'ouvre sur le jeu demandé"
        );
    } else {
        stays_on_menu("le choix n'a pas pu être retenu");
    }
}

/// Le même ordre et la même écriture au repos ou pendant une partie.
fn remember_request(server: &BrowserServer, library: &[Rom], session_dir: &Path) -> bool {
    // La position vient du serveur, qui a résolu la clé contre CETTE
    // bibliothèque en acceptant le lancement (ADR D23).
    if let Some((game, choice)) = server.take_prepared_launch()
        && (choice.save != SaveChoice::Unlocked || server.unlocked_save_available(game))
        && remember_choice(
            library,
            game,
            choice.save,
            &choice.person,
            nel3ab_emulator::PadSetup::new(choice.pads.map(nel3ab_emulator::PadKind::from_code)),
            session_dir,
        )
    {
        return true;
    }
    if let Some(index) = server.take_rom_request()
        && (server.save_wanted() != saves::Slot::Unlocked.code()
            || server.unlocked_save_available(index))
        && remember_choice(
            library,
            index,
            // Le n°1 toujours: ce chemin ne porte pas de numéro.
            saves::Slot::from_code(server.save_wanted()).choice(),
            // Ce chemin-là ne passe pas par le salon, donc personne n'est
            // certifié: l'emplacement personnel y retombe sur la partie neuve.
            "",
            nel3ab_emulator::PadKind::from_code(server.pad_wanted()).into(),
            session_dir,
        )
    {
        return true;
    }
    false
}

/// Structured JSON logs, level driven by `RUST_LOG`.
///
/// JSON because these lines are consumed by a log store, not read by a human on
/// a terminal — the same reason the Python side sets `serialize=True` outside dev.
fn init_tracing() {
    tracing_subscriber::fmt()
        .json()
        .with_env_filter(
            EnvFilter::try_from_default_env().unwrap_or_else(|_| EnvFilter::new("info")),
        )
        .init();
}

/// Le second flux vidéo, en demi-format.
///
/// Une salle encode la même image deux fois: en pleine taille pour qui a le
/// débit, et deux fois plus petite de chaque côté pour qui ne l'a pas. Chacun
/// choisit sur la page, et personne ne subit le choix d'un autre — c'est ce que
/// « ne rien changer pour une bonne connexion » veut dire, et c'est pour ça que
/// tout ici est séparé plutôt que réglé.
///
/// Mesuré le 2026-08-17 sur lgf: en course, 14,3 Mbit/s en 1216x896 contre
/// 5,6 Mbit/s en 608x448, soit 2,6 fois moins.
///
/// Il est construit au démarrage et n'est ENCODÉ que si quelqu'un le regarde:
/// ouvrir un encodeur au milieu d'une partie coûte des dizaines de
/// millisecondes, et les surfaces ne coûtent qu'un peu de mémoire graphique.
/// Tout ce qui dépend de la TAILLE de l'anneau, rassemblé.
///
/// # Pourquoi c'est un bloc et pas cinq variables
///
/// Parce qu'un jeu peut changer de taille en cours de route, et qu'il faut alors
/// tout refaire d'un coup: les images importées viennent des nouveaux dma-buf,
/// le convertisseur est dimensionné pour la source, et l'encodeur pour la
/// sortie. Reconstruire à la main au milieu de la boucle donnerait une seconde
/// voie de démarrage à côté de la vraie, testée par personne.
///
/// Ici il n'y a qu'une voie, appelée deux fois. C'est la différence entre
/// dupliquer un chemin et le nommer.
struct Pipeline<'a> {
    /// La taille pour laquelle tout le reste a été construit.
    ///
    /// Rangée ICI et pas à côté, parce que la garder dehors est précisément le
    /// défaut qui a coûté la première tentative: la chaîne était refaite pour un
    /// anneau de 640x448 pendant qu'une variable du démarrage annonçait encore
    /// 1280x896 à chaque image. Le convertisseur refusait, à juste titre, et le
    /// worker sortait.
    ///
    /// Une grandeur qui décrit un objet vit dans cet objet. C'est la troisième
    /// fois que ce projet paie pour l'avoir laissée dehors, après la toile qui
    /// oscillait et la file qui ne suivait pas l'horaire.
    descriptor: FrameDescriptor,
    // Wait before destroying images or the encoder that owns their storage.
    converter: Converter<'a>,
    encoder: Encoder,
    sources: Vec<ImportedFrame<'a>>,
    targets: Vec<Nv12Target<'a>>,
    half: Option<HalfStream<'a>>,
}

impl<'a> Pipeline<'a> {
    /// Construit la chaîne pour l'anneau que la source décrit EN CE MOMENT.
    ///
    /// Les deux anneaux sont importés une fois. Les emplacements sont stables
    /// tant que la taille ne bouge pas, et réimporter à chaque image
    /// réintroduirait le coût que toute cette architecture existe pour retirer.
    fn build(
        context: &'a Context,
        node: &std::path::Path,
        frames: &FrameSource,
    ) -> anyhow::Result<Self> {
        let descriptor = *frames.descriptor();
        let mut encoder = Encoder::open(node, descriptor.width, descriptor.height, QP, 60, 3)?;

        let mut sources = Vec::with_capacity(frames.slot_count());
        for index in 0..frames.slot_count() {
            let Some(buffer) = frames.slot(index) else {
                bail!("the ring announced slot {index} without a descriptor");
            };
            sources.push(ImportedFrame::import(context, &descriptor, buffer)?);
        }
        let mut targets = Vec::with_capacity(encoder.slots() as usize);
        for index in 0..encoder.slots() {
            let surface = encoder.export(index)?;
            targets.push(Nv12Target::import(context, &surface)?);
        }
        let converter = Converter::new(context)?;

        // Le second flux, en demi-format, pour qui n'a pas le débit du premier.
        //
        // Il est CONSTRUIT ici et n'est ENCODÉ que si quelqu'un le regarde: une
        // salle où tout le monde a une bonne connexion ne paie donc ni temps de
        // carte graphique ni octets pour qu'il existe. Construire les surfaces
        // au démarrage plutôt qu'à la demande évite d'ouvrir un encodeur au
        // milieu d'une partie, ce qui prend des dizaines de millisecondes.
        //
        // Une taille moitié ne convient pas toujours: l'encodeur veut un nombre
        // entier de macroblocs de 16, et 1216x896 le donne (608x448) là où une
        // résolution interne exotique pourrait ne pas. On le dit et on continue
        // sans, plutôt que de refuser de démarrer: le grand format, lui, marche.
        let half = HalfStream::open(
            context,
            node,
            descriptor.width,
            descriptor.height,
            encoder.slots(),
        );

        Ok(Self {
            descriptor,
            converter,
            encoder,
            sources,
            targets,
            half,
        })
    }
}

struct HalfStream<'a> {
    converter: Converter<'a>,
    encoder: Encoder,
    targets: Vec<Nv12Target<'a>>,
}

impl<'a> HalfStream<'a> {
    /// Ouvre le flux, ou dit non sans empêcher la salle de démarrer.
    ///
    /// La bibliothèque vérifie les blocs de chrominance. `FFmpeg` décrit le
    /// recadrage des macroblocs incomplets, notamment en 608x456 pour la Wii.
    /// Un refus garde le plein format disponible. Les deux pools ont la même
    /// taille puisque la boucle leur transmet le même index de surface.
    fn open(
        context: &'a Context,
        node: &Path,
        width: u32,
        height: u32,
        slots: u32,
    ) -> Option<Self> {
        let (half_width, half_height) = Encoder::half_size(width, height)
            .map_err(|error| tracing::info!(%error, "pas de demi-format"))
            .ok()?;
        let mut encoder = match Encoder::open(node, half_width, half_height, QP, 60, slots) {
            Ok(encoder) => encoder,
            Err(error) => {
                tracing::warn!(%error, "pas de demi-format: l'encodeur a refusé");
                return None;
            }
        };
        let converter = match Converter::halving(context) {
            Ok(converter) => converter,
            Err(error) => {
                tracing::warn!(%error, "pas de demi-format: le passage de réduction a refusé");
                return None;
            }
        };
        let mut targets = Vec::with_capacity(encoder.slots() as usize);
        for index in 0..encoder.slots() {
            let imported = encoder
                .export(index)
                .map_err(|error| tracing::warn!(%error, "pas de demi-format: export refusé"))
                .ok()
                .and_then(|surface| {
                    Nv12Target::import(context, &surface)
                        .map_err(
                            |error| tracing::warn!(%error, "pas de demi-format: import refusé"),
                        )
                        .ok()
                });
            targets.push(imported?);
        }
        tracing::info!(
            width = half_width,
            height = half_height,
            "le demi-format est disponible"
        );
        Some(Self {
            converter,
            encoder,
            targets,
        })
    }

    /// Réduit l'image du jeu dans la surface du petit encodeur.
    fn convert(&self, picture: Source, slot: usize) -> Result<()> {
        let Some(target) = self.targets.get(slot) else {
            bail!("the half-size encode pool shrank underneath us");
        };
        self.converter.convert(picture, target)?;
        Ok(())
    }

    /// Encode et envoie, à ceux qui regardent ce flux-là.
    ///
    /// L'image-clé est demandée ici et pas dans la boucle principale, parce
    /// qu'elle est propre à ce flux: celle du grand format ne répare pas
    /// celui-ci, et quelqu'un qui vient de basculer n'a rien demandé à l'autre.
    fn encode_and_send(
        &mut self,
        server: &BrowserServer,
        slot: u32,
        captured: Duration,
    ) -> Result<()> {
        if server.take_half_joined() || server.take_half_key_frame_request() {
            self.encoder.force_key_frame();
        }
        if let Some(coded) = self.encoder.encode(slot)? {
            let _delivered = server.send_half(&Packet {
                captured_micros: u64::try_from(captured.as_micros()).unwrap_or(u64::MAX),
                annex_b: coded,
            });
        }
        Ok(())
    }
}

#[cfg(test)]
#[allow(
    clippy::unwrap_used,
    clippy::expect_used,
    reason = "a panic IS the failure signal in a test"
)]
mod tests {
    use std::path::{Path, PathBuf};
    use std::sync::Arc;
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::time::Duration;

    /// What `tracing` writes, kept for the test to read.
    #[derive(Clone, Default)]
    struct Written(Arc<std::sync::Mutex<Vec<u8>>>);
    impl std::io::Write for Written {
        fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
            self.0.lock().unwrap().extend_from_slice(bytes);
            Ok(bytes.len())
        }
        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }

    /// The line of an external room, read as the journal gets it: in JSON,
    /// through the worker's own formatter (audit WK-1, 2026-11-27).
    ///
    /// Three pictures reach a real ingress, nobody watches and nobody plays.
    /// The line must carry the stream it measured, and leave out what nothing
    /// measured rather than write a zero: no half stream, no pads change.
    #[test]
    fn the_external_room_line_says_what_it_measured_and_omits_the_rest() {
        use std::io::Write as _;
        let root = tempfile::tempdir().unwrap();
        let server = Arc::new(
            nel3ab_transport::BrowserServer::start_with_input(
                "127.0.0.1:0".parse().unwrap(),
                "",
                "[]".into(),
                Arc::from(Vec::new()),
                nel3ab_protocol::PlayerSlot::new(4).unwrap(),
                &Arc::new(std::sync::Mutex::new(None)),
                nel3ab_transport::browser::InputKind::Switch,
            )
            .unwrap(),
        );
        let ingress =
            nel3ab_transport::ingress::Ingress::bind(root.path(), Arc::clone(&server)).unwrap();
        let mut capture =
            std::os::unix::net::UnixStream::connect(root.path().join("media.sock")).unwrap();
        for _ in 0..3 {
            let mut header = [0_u8; 13];
            header[0] = b'F';
            header[9..13].copy_from_slice(&5_u32.to_le_bytes());
            capture.write_all(&header).unwrap();
            capture.write_all(&[0, 0, 0, 1, 0x65]).unwrap();
            std::thread::sleep(Duration::from_millis(17));
        }
        std::thread::sleep(Duration::from_millis(200));
        let written = Written::default();
        let into = written.clone();
        let subscriber = tracing_subscriber::fmt()
            .json()
            .with_writer(move || into.clone())
            .finish();
        let mut before = super::ExternalBefore::default();
        tracing::subscriber::with_default(subscriber, || {
            super::report_external(
                &server,
                &ingress,
                nel3ab_emulator::Console::Switch,
                &mut before,
            );
        });
        let bytes = written.0.lock().unwrap().clone();
        let line: serde_json::Value =
            serde_json::from_slice(bytes.split(|byte| *byte == b'\n').next().unwrap()).unwrap();
        let fields = &line["fields"];
        assert_eq!(fields["message"], "salle externe");
        assert_eq!(fields["full_packets"], 3);
        assert_eq!(fields["full_keys"], 3);
        let gap = fields["full_gap_max_ms"].as_f64().unwrap();
        assert!(gap >= 15.0, "two pictures 17 ms apart read {gap} ms apart");
        // The twins: what nothing measured is absent, never zero.
        for absent in [
            "half_gap_max_ms",
            "sound_gap_max_ms",
            "write_max_ms",
            "pad_gap_max_ms",
            "pad_change_to_frame_p50_ms",
            "pads_send_max_ms",
        ] {
            assert!(
                fields.get(absent).is_none(),
                "{absent} was written although nothing measured it: {fields}"
            );
        }
        assert_eq!(fields["pad_change_to_frame_samples"], 0);
        assert_eq!(fields["viewers"], "[]");
        assert_eq!(fields["seats"], "[]");
    }

    /// Two background threads must BOTH stop when the session ends.
    ///
    /// Red-first: replace the flag below with `Arc::strong_count(&held) != 1` —
    /// the shape this file carried until the sound thread appeared — and this
    /// fails. Two holders each waiting for the count to reach one wait for each
    /// other, so neither ever leaves. The `held` clone is here to make that
    /// substitution possible; the fix does not need it.
    ///
    /// It reports through a channel with a DEADLINE rather than joining, because
    /// a `join` on a thread that never exits does not fail, it hangs, and a test
    /// that hangs says nothing.
    #[test]
    fn both_background_threads_stop_when_the_session_does() {
        let server = Arc::new(());
        let stopping = Arc::new(AtomicBool::new(false));
        let (done, stopped) = std::sync::mpsc::channel::<&'static str>();

        for name in ["pad", "sound"] {
            let held = Arc::clone(&server);
            let stopping = Arc::clone(&stopping);
            let done = done.clone();
            std::thread::spawn(move || {
                while !stopping.load(Ordering::Relaxed) {
                    std::thread::sleep(Duration::from_millis(5));
                }
                drop(held);
                let _ = done.send(name);
            });
        }
        drop(done);

        stopping.store(true, Ordering::Relaxed);
        drop(server);
        let mut left: Vec<&str> = Vec::new();
        for _ in 0..2 {
            left.push(
                stopped
                    .recv_timeout(Duration::from_secs(2))
                    .expect("a background thread never stopped"),
            );
        }
        left.sort_unstable();
        assert_eq!(left, ["pad", "sound"]);
    }

    fn library() -> Vec<nel3ab_emulator::Rom> {
        ["Kart.rvz", "Melee.rvz"]
            .iter()
            .map(|file| nel3ab_emulator::Rom {
                path: std::path::PathBuf::from("/jeux").join(file),
                name: (*file).to_owned(),
                file: (*file).to_owned(),
            })
            .collect()
    }

    /// Une salle ouverte comme le salon l'ouvre: sur son menu, l'ancien jeu
    /// retenu, et l'ordre posé à côté.
    fn opened_with(order: Option<&str>) -> tempfile::TempDir {
        let dir = tempfile::tempdir().unwrap();
        std::fs::write(dir.path().join(super::CHOICE), "Kart.rvz").unwrap();
        nel3ab_emulator::playback::Playback::Idle
            .store(dir.path())
            .unwrap();
        if let Some(order) = order {
            std::fs::write(dir.path().join(nel3ab_emulator::OPEN_ORDER), order).unwrap();
        }
        dir
    }

    fn read(dir: &tempfile::TempDir, name: &str) -> Option<String> {
        std::fs::read_to_string(dir.path().join(name)).ok()
    }

    /// Le n°1, en nouvelle partie et en reprise: les codes 0 et 2 d'avant.
    const NEW_FIRST: super::SaveChoice = super::SaveChoice::New(super::SaveNumber::FIRST);
    const RESUME_FIRST: super::SaveChoice = super::SaveChoice::Resume(super::SaveNumber::FIRST);

    fn numbered(resume: bool, raw: u8) -> super::SaveChoice {
        let number = super::SaveNumber::new(raw).unwrap();
        if resume {
            super::SaveChoice::Resume(number)
        } else {
            super::SaveChoice::New(number)
        }
    }

    /// Le choix que le worker relit dans `chosen-save`, sans personne.
    fn chosen(dir: &Path) -> Option<super::SaveChoice> {
        super::chosen_save(dir, None).ok().map(|save| save.choice)
    }

    /// L'ordre passe par `remember_choice`: le jeu, l'emplacement, la personne
    /// et la demande de partie neuve, puis la salle quitte son menu.
    #[test]
    fn an_open_order_boots_its_game_through_remember_choice() {
        let dir = opened_with(Some("nel3ab-ouvrir 1\nMelee.rvz\n0\nnour@example.org\n"));

        super::open_on_order(&library(), dir.path());

        assert_eq!(read(&dir, super::CHOICE).as_deref(), Some("Melee.rvz"));
        assert_eq!(read(&dir, super::SAVE_CHOICE).as_deref(), Some("0"));
        assert_eq!(
            read(&dir, super::SAVE_PERSON).as_deref(),
            Some("nour@example.org")
        );
        assert!(
            read(&dir, nel3ab_emulator::personal::NEW_REQUEST).is_some(),
            "une partie neuve nommée attend son archivage, comme un lancement"
        );
        assert_eq!(
            nel3ab_emulator::playback::Playback::read(dir.path()).unwrap(),
            nel3ab_emulator::playback::Playback::Playing
        );
        assert!(
            read(&dir, nel3ab_emulator::OPEN_ORDER).is_none(),
            "l'ordre est consommé"
        );
    }

    /// Une salle qui joue Kart, lancé par Ami sur sa sauvegarde.
    fn playing_kart_for_ami() -> tempfile::TempDir {
        let dir = tempfile::tempdir().unwrap();
        std::fs::write(dir.path().join(super::CHOICE), "Kart.rvz").unwrap();
        std::fs::write(dir.path().join(super::SAVE_CHOICE), "2").unwrap();
        std::fs::write(dir.path().join(super::SAVE_PERSON), "ami@exemple.invalid").unwrap();
        dir
    }

    /// Bo lance Melee en partie neuve, et le journal de ce lancement.
    fn bo_launches_melee(dir: &tempfile::TempDir) -> (bool, Vec<serde_json::Value>) {
        let written = Written::default();
        let into = written.clone();
        let subscriber = tracing_subscriber::fmt()
            .json()
            .with_writer(move || into.clone())
            .finish();
        let launched = tracing::subscriber::with_default(subscriber, || {
            super::remember_choice(
                &library(),
                1,
                NEW_FIRST,
                "bo@exemple.invalid",
                nel3ab_emulator::PadKind::GameCube.into(),
                dir.path(),
            )
        });
        let bytes = written.0.lock().unwrap().clone();
        let lines = bytes
            .split(|byte| *byte == b'\n')
            .filter(|line| !line.is_empty())
            .map(|line| serde_json::from_slice(line).unwrap())
            .collect();
        (launched, lines)
    }

    /// Le nom provisoire que `write_no_follow` doit créer pour `name`, occupé
    /// par un dossier non vide : ni `O_EXCL` ni le retrait sans dossier ne
    /// passent, et l'écriture échoue VRAIMENT, l'ancien fichier en place.
    fn block_the_write_of(dir: &tempfile::TempDir, name: &str) {
        let provisional = dir
            .path()
            .join(format!(".{name}.{}.tmp", std::process::id()));
        std::fs::create_dir(&provisional).unwrap();
        std::fs::write(provisional.join("occupe"), "").unwrap();
    }

    /// Les trois choix d'un lancement tels qu'ils étaient, tenus ouverts :
    /// un nom récrit change d'inode, même remis à son texte d'avant, et un
    /// fichier tenu ouvert ne laisse pas son inode à un autre.
    struct Untouched(Vec<(&'static str, std::fs::File, u64)>);

    impl Untouched {
        fn hold(dir: &tempfile::TempDir) -> Self {
            Self(
                [super::SAVE_CHOICE, super::SAVE_PERSON, super::CHOICE]
                    .into_iter()
                    .map(|name| {
                        let file = std::fs::File::open(dir.path().join(name)).unwrap();
                        (name, file, inode(dir, name))
                    })
                    .collect(),
            )
        }

        /// `names` n'ont pas été écrits : ni récrits, ni remis.
        fn still(&self, dir: &tempfile::TempDir, names: &[&str]) {
            for (name, _file, before) in &self.0 {
                if names.contains(name) {
                    assert_eq!(inode(dir, name), *before, "{name} a été écrit");
                }
            }
        }
    }

    fn inode(dir: &tempfile::TempDir, name: &str) -> u64 {
        use std::os::unix::fs::MetadataExt as _;
        std::fs::symlink_metadata(dir.path().join(name))
            .unwrap()
            .ino()
    }

    /// Kart d'Ami, sur sa sauvegarde, et aucune partie neuve demandée : les
    /// trois choix s'accordent comme avant le lancement de Bo.
    fn still_kart_for_ami(dir: &tempfile::TempDir) {
        assert_eq!(read(dir, super::CHOICE).as_deref(), Some("Kart.rvz"));
        assert_eq!(chosen(dir.path()), Some(RESUME_FIRST));
        assert_eq!(
            super::chosen_person(dir.path()).as_deref(),
            Some("ami@exemple.invalid")
        );
        assert!(read(dir, nel3ab_emulator::personal::NEW_REQUEST).is_none());
    }

    /// La raison du refus au journal, qui nomme ce qui ne s'est pas écrit.
    fn cancelled_because(journal: &[serde_json::Value], what: &str) {
        let message = journal
            .iter()
            .find(|line| line["level"] == "ERROR")
            .and_then(|line| line["fields"]["message"].as_str())
            .unwrap_or_else(|| panic!("aucune erreur au journal : {journal:?}"));
        assert!(
            message.contains("lancement annulé") && message.contains(what),
            "{message}"
        );
    }

    /// Le même défaut pour `chosen-save`. Le commentaire disait « on repartira
    /// sur une partie neuve » : l'ancien fichier reste, et le jeu suivant
    /// serait parti sur l'emplacement d'avant (« ma sauvegarde » ici). Écrit
    /// en premier, il échoue sans que la personne ni le jeu soient touchés :
    /// une personne écrite avant lui (relecture du 8 décembre 2026) ouvrait
    /// le jeu d'Ami au nom de Bo si sa remise échouait aussi.
    #[test]
    fn a_slot_that_cannot_be_written_cancels_the_launch() {
        let dir = playing_kart_for_ami();
        let held = Untouched::hold(&dir);
        block_the_write_of(&dir, super::SAVE_CHOICE);

        let (launched, journal) = bo_launches_melee(&dir);

        assert!(!launched, "le lancement est parti sans son emplacement");
        still_kart_for_ami(&dir);
        held.still(
            &dir,
            &[super::SAVE_CHOICE, super::SAVE_PERSON, super::CHOICE],
        );
        cancelled_because(&journal, "emplacement");
    }

    /// Défaut 1.8 c (lu le 6 décembre 2026, corrigé le 7) : `chosen-person`
    /// qui ne s'écrit pas laissait le lancement partir, sur la personne
    /// d'avant. Le lancement s'arrête là, l'emplacement déjà écrit reprend
    /// celui d'Ami, et le jeu n'est pas touché.
    #[test]
    fn a_person_that_cannot_be_written_cancels_the_launch() {
        let dir = playing_kart_for_ami();
        let held = Untouched::hold(&dir);
        block_the_write_of(&dir, super::SAVE_PERSON);

        let (launched, journal) = bo_launches_melee(&dir);

        assert!(!launched, "le lancement est parti sans sa personne");
        still_kart_for_ami(&dir);
        held.still(&dir, &[super::SAVE_PERSON, super::CHOICE]);
        cancelled_because(&journal, "qui lance");
    }

    /// Relecture du 8 décembre 2026 : le jeu qui ne s'écrit pas après
    /// l'emplacement et la personne laissait Kart retenu avec l'emplacement
    /// et la personne de Bo. Au départ suivant du worker sans nouveau
    /// lancement, Kart se serait ouvert dans la sauvegarde de Bo. Les deux
    /// reprennent ceux d'Ami.
    #[test]
    fn a_game_that_cannot_be_written_gives_back_the_slot_and_the_person() {
        let dir = playing_kart_for_ami();
        let held = Untouched::hold(&dir);
        block_the_write_of(&dir, super::CHOICE);

        let (launched, journal) = bo_launches_melee(&dir);

        assert!(!launched, "le lancement est parti sans son jeu");
        still_kart_for_ami(&dir);
        held.still(&dir, &[super::CHOICE]);
        cancelled_because(&journal, "le jeu");
    }

    /// Le même échec après un jeu lancé sans personne : la personne de Bo ne
    /// reste pas, le nom redevient absent comme le worker le lisait.
    #[test]
    fn a_cancelled_launch_after_a_game_without_anybody_names_nobody() {
        let dir = tempfile::tempdir().unwrap();
        std::fs::write(dir.path().join(super::CHOICE), "Kart.rvz").unwrap();
        std::fs::write(dir.path().join(super::SAVE_CHOICE), "1").unwrap();
        block_the_write_of(&dir, super::CHOICE);

        let (launched, _journal) = bo_launches_melee(&dir);

        assert!(!launched);
        assert_eq!(read(&dir, super::CHOICE).as_deref(), Some("Kart.rvz"));
        assert_eq!(chosen(dir.path()), Some(super::SaveChoice::Unlocked));
        assert_eq!(super::chosen_person(dir.path()), None);
        assert!(
            read(&dir, super::SAVE_PERSON).is_none(),
            "la personne de Bo est restée retenue"
        );
    }

    /// Le jumeau : rien ne bloque, Bo lance Melee en partie neuve à son nom.
    #[test]
    fn the_twin_a_launch_written_whole_goes_ahead() {
        let dir = playing_kart_for_ami();

        let (launched, journal) = bo_launches_melee(&dir);

        assert!(launched);
        assert_eq!(read(&dir, super::CHOICE).as_deref(), Some("Melee.rvz"));
        assert_eq!(chosen(dir.path()), Some(NEW_FIRST));
        assert_eq!(
            super::chosen_person(dir.path()).as_deref(),
            Some("bo@exemple.invalid")
        );
        assert!(read(&dir, nel3ab_emulator::personal::NEW_REQUEST).is_some());
        assert!(
            journal.iter().all(|line| line["level"] != "ERROR"),
            "{journal:?}"
        );
    }

    /// Une salle qui jouait Melee pour Ana, avec `save` dans `chosen-save`.
    fn playing_melee_with(save: &str, person: Option<&str>) -> tempfile::TempDir {
        let dir = tempfile::tempdir().unwrap();
        std::fs::write(dir.path().join(super::CHOICE), "Melee.rvz").unwrap();
        std::fs::write(dir.path().join(super::SAVE_CHOICE), save).unwrap();
        if let Some(person) = person {
            std::fs::write(dir.path().join(super::SAVE_PERSON), person).unwrap();
        }
        nel3ab_emulator::playback::Playback::Playing
            .store(dir.path())
            .unwrap();
        dir
    }

    fn start(dir: &tempfile::TempDir) -> super::Start {
        super::starting_game(dir.path(), Path::new("/jeux/usual.rvz"), &library()).unwrap()
    }

    fn on_the_menu(dir: &tempfile::TempDir) -> bool {
        nel3ab_emulator::playback::Playback::read(dir.path()).unwrap()
            == nel3ab_emulator::playback::Playback::Idle
    }

    fn executable(dir: &Path, name: &str, body: &str) -> PathBuf {
        use std::os::unix::fs::PermissionsExt as _;

        let path = dir.join(name);
        std::fs::write(&path, format!("#!/bin/sh\n{body}\n")).unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o700)).unwrap();
        path
    }

    fn wii_room(root: &Path, session: &str) -> super::Settings {
        let games = root.join("games");
        let session_dir = root.join(session);
        std::fs::create_dir(&games).unwrap();
        std::fs::create_dir(&session_dir).unwrap();
        let rom = games.join("Kart.rvz");
        std::fs::write(&rom, []).unwrap();
        super::Settings {
            rom,
            rom_dirs: vec![games],
            dolphin: executable(
                root,
                "dolphin",
                "printf '%s\\n' \"$@\" > \"$4/dolphin-args\"\nexit 31",
            ),
            dolphin_tool: executable(
                root,
                "dolphin-tool",
                "test \"$1\" = header || exit 1\nprintf 'Title ID: 00010004524d4350\\n'",
            ),
            art_dir: root.join("art"),
            library_file: session_dir.join("catalogue.json"),
            personal_save_root: root.join("personal"),
            switch_lock: root.join("switch.lock"),
            session_dir,
            bind: "127.0.0.1:0".parse().unwrap(),
            control_bind: "127.0.0.1:0".parse().unwrap(),
            render_node: root.join("no-gpu"),
            players: super::PlayerSlot::new(1).unwrap(),
            banc_clip: None,
        }
    }

    fn run_wii_room(settings: &super::Settings, stop_on_menu: bool) -> super::Result<bool> {
        use nel3ab_emulator::playback::Playback;

        let stopping = Arc::new(AtomicBool::new(false));
        let (finished, wait) = std::sync::mpsc::channel::<()>();
        std::thread::scope(|scope| {
            let stop = &stopping;
            scope.spawn(move || {
                let deadline = std::time::Instant::now() + Duration::from_secs(5);
                while std::time::Instant::now() < deadline {
                    if stop_on_menu
                        && Playback::read(&settings.session_dir).ok() == Some(Playback::Idle)
                    {
                        break;
                    }
                    if wait
                        .recv_timeout(Duration::from_millis(10))
                        .is_err_and(|error| {
                            error == std::sync::mpsc::RecvTimeoutError::Disconnected
                        })
                    {
                        return;
                    }
                }
                stop.store(true, Ordering::Relaxed);
            });
            let result = super::run(settings, &stopping);
            drop(finished);
            result
        })
    }

    /// Le vrai démarrage lit l'ordre du salon et passe la bonne NAND au
    /// processus Dolphin. Le double ne fait que noter ses arguments et sortir.
    #[test]
    fn a_numbered_open_order_runs_dolphin_with_that_saves_nand() {
        for field in ["0-2", "2-2"] {
            let root = tempfile::tempdir().unwrap();
            let settings = wii_room(root.path(), "session");
            let session = &settings.session_dir;
            let person = "ana@labo.invalid";
            let key = nel3ab_emulator::saves::key("Kart.rvz");
            let game = settings.personal_save_root.join(&key);
            let first = nel3ab_emulator::saves::folder_for(RESUME_FIRST, Some(person)).unwrap();
            let second =
                nel3ab_emulator::saves::folder_for(numbered(true, 2), Some(person)).unwrap();
            std::fs::create_dir_all(game.join(&first)).unwrap();
            std::fs::write(game.join(&first).join("progress"), "save 1").unwrap();
            if field == "2-2" {
                std::fs::create_dir_all(game.join(&second)).unwrap();
                std::fs::write(game.join(&second).join("progress"), "save 2").unwrap();
            }
            nel3ab_emulator::playback::Playback::Idle
                .store(session)
                .unwrap();
            std::fs::write(
                session.join(nel3ab_emulator::OPEN_ORDER),
                format!("nel3ab-ouvrir 1\nKart.rvz\n{field}\n{person}\n"),
            )
            .unwrap();

            let error = run_wii_room(&settings, false).unwrap_err();

            assert!(
                matches!(
                    error.downcast_ref::<nel3ab_emulator::EmulatorError>(),
                    Some(nel3ab_emulator::EmulatorError::ExitedDuringStartup { status })
                        if status.code() == Some(31)
                ),
                "{error:#}"
            );
            assert!(!session.join(nel3ab_emulator::OPEN_ORDER).exists());
            assert_eq!(
                super::kept(session, super::SAVE_CHOICE).as_deref(),
                Some(field)
            );
            let args = std::fs::read_to_string(session.join("dolphin-args")).unwrap();
            let expected = format!(
                "Dolphin.General.NANDRootPath={}",
                session
                    .join("saves")
                    .join(&key)
                    .join(&second)
                    .join("Wii")
                    .display()
            );
            let nands: Vec<_> = args
                .lines()
                .filter(|arg| arg.starts_with("Dolphin.General.NANDRootPath="))
                .collect();
            assert_eq!(nands, [expected.as_str()]);
            assert!(args.contains(&format!("--config\n{expected}\n")));
            assert!(game.join(&second).is_dir());
            assert_eq!(
                std::fs::read_to_string(game.join(first).join("progress")).unwrap(),
                "save 1"
            );
            if field == "2-2" {
                assert_eq!(
                    std::fs::read_to_string(game.join(second).join("progress")).unwrap(),
                    "save 2"
                );
            }
        }
    }

    /// Un chemin que Dolphin ne peut recevoir laisse la Wii sur son menu,
    /// même quand sa NAND de salle pointe déjà sur la partie commune.
    #[test]
    fn a_personal_wii_save_with_an_invalid_nand_does_not_run_dolphin() {
        use nel3ab_emulator::playback::Playback;

        let root = tempfile::tempdir().unwrap();
        let settings = wii_room(root.path(), "salle=1");
        let session = &settings.session_dir;
        let key = nel3ab_emulator::saves::key("Kart.rvz");
        let shared = session.join("saves").join(key).join("neuve");
        std::fs::create_dir_all(&shared).unwrap();
        std::fs::write(shared.join("progress"), "partie commune").unwrap();
        nel3ab_emulator::saves::point_nand_at(session, "00010004524d4350", &shared).unwrap();
        std::fs::write(session.join(super::CHOICE), "Kart.rvz").unwrap();
        std::fs::write(session.join(super::SAVE_CHOICE), "0-2").unwrap();
        std::fs::write(session.join(super::SAVE_PERSON), "ana@labo.invalid").unwrap();
        Playback::Playing.store(session).unwrap();
        let result = run_wii_room(&settings, true);

        assert!(result.is_ok(), "le worker a quitté son menu: {result:?}");
        assert_eq!(Playback::read(session).unwrap(), Playback::Idle);
        assert!(
            !session.join("dolphin-args").exists(),
            "Dolphin a été lancé"
        );
        assert!(!session.join(nel3ab_emulator::personal::MOUNT).exists());
        assert_eq!(
            std::fs::read_to_string(shared.join("progress")).unwrap(),
            "partie commune"
        );
    }

    /// Une sauvegarde Wii personnelle reçoit sa NAND dans son emplacement, et
    /// la NAND de la salle n'y mène plus (labo Dolphin du 8 décembre 2026, §3).
    ///
    /// Le lien d'avant menait `Wii/title/<haut>/<bas>/data` de la salle au
    /// montage de la personne: `/tmp` et les données sur deux montages, et le
    /// renommage du jeu refusé (EXDEV). Les jumeaux: la partie neuve d'un jeu
    /// Wii garde ce lien dans la salle, sans réglage; une sauvegarde GameCube
    /// personnelle garde ses cartes, sans réglage non plus.
    #[test]
    fn a_personal_wii_save_gets_its_own_nand_in_its_slot() {
        let session = tempfile::tempdir().unwrap();
        let rom = Path::new("/jeux/wii/Mario Kart Wii.rvz");
        let key = nel3ab_emulator::saves::key("Mario Kart Wii.rvz");
        let wii = nel3ab_emulator::Disc {
            console: nel3ab_emulator::Console::Wii,
            title: Some("00010004524d4350".to_owned()),
        };
        let second = numbered(false, 2);
        let folder = nel3ab_emulator::saves::folder_for(second, Some("ana@labo.invalid")).unwrap();
        let slot = session.path().join("saves").join(&key).join(&folder);
        let data = session.path().join("Wii/title/00010004/524d4350/data");

        let nand = super::prepare_saves(
            session.path(),
            rom,
            &wii,
            &super::ChosenSave {
                choice: second,
                folder: folder.clone(),
            },
        )
        .unwrap();

        assert_eq!(
            nand.map(|over| over.to_argument()),
            Some(format!(
                "Dolphin.General.NANDRootPath={}",
                slot.join("Wii").display()
            ))
        );
        assert!(
            std::fs::symlink_metadata(&data).is_err(),
            "la NAND de la salle mène encore à la sauvegarde personnelle"
        );

        let neuve = super::prepare_saves(
            session.path(),
            rom,
            &wii,
            &super::ChosenSave {
                choice: NEW_FIRST,
                folder: "neuve".to_owned(),
            },
        )
        .unwrap();
        assert!(neuve.is_none());
        assert_eq!(
            std::fs::read_link(&data).unwrap(),
            session.path().join("saves").join(&key).join("neuve")
        );

        let gamecube = super::prepare_saves(
            session.path(),
            Path::new("/jeux/gc/Melee.iso"),
            &nel3ab_emulator::Disc {
                console: nel3ab_emulator::Console::GameCube,
                title: None,
            },
            &super::ChosenSave {
                choice: second,
                folder: folder.clone(),
            },
        )
        .unwrap();
        assert!(gamecube.is_none());
        assert_eq!(
            std::fs::read_link(session.path().join("GC/EUR/Card A")).unwrap(),
            session
                .path()
                .join("saves")
                .join(nel3ab_emulator::saves::key("Melee.iso"))
                .join(&folder)
        );
    }

    /// Un `chosen-save` que la lecture refuse laisse la salle sur son menu,
    /// retenu pour les départs suivants. Avant les numéros, il retombait sur
    /// la partie neuve: avec eux, deviner pourrait ouvrir le n°1 d'Ana à la
    /// place de son n°3. Chaque champ refusé des vecteurs partagés.
    #[test]
    fn a_damaged_chosen_save_stays_on_the_menu() {
        let vectors: serde_json::Value =
            serde_json::from_str(include_str!("../../protocol/save-field-vectors.json")).unwrap();
        let refused = vectors["champs"]["refuses"].as_array().unwrap();
        assert!(refused.len() >= 31);
        for text in refused.iter().map(|text| text.as_str().unwrap()) {
            let dir = playing_melee_with(text, Some("ana@labo.invalid"));

            let started = start(&dir);

            assert!(started.idle, "{text:?} a ouvert un jeu");
            assert_eq!(started.save, None, "{text:?}");
            assert!(on_the_menu(&dir), "{text:?}: le menu n'est pas retenu");
        }
    }

    #[test]
    fn an_unreadable_chosen_save_does_not_open_save_one() {
        for kind in ["link", "fifo", "too large", "non UTF-8"] {
            let dir = playing_melee_with("2-3", Some("ana@labo.invalid"));
            let save = dir.path().join(super::SAVE_CHOICE);
            std::fs::remove_file(&save).unwrap();
            match kind {
                "link" => {
                    let target = dir.path().join("other-slot");
                    std::fs::write(&target, "2-3").unwrap();
                    std::os::unix::fs::symlink(target, save).unwrap();
                }
                "fifo" => {
                    assert!(
                        std::process::Command::new("mkfifo")
                            .arg(save)
                            .status()
                            .unwrap()
                            .success()
                    );
                }
                "too large" => std::fs::write(save, vec![b'2'; super::KEPT_MAX + 1]).unwrap(),
                _ => std::fs::write(save, [0xff]).unwrap(),
            }

            let started = start(&dir);
            assert!(started.idle, "{kind}: un choix illisible a lancé un jeu");
            assert_eq!(started.save, None, "{kind}");
            assert!(on_the_menu(&dir), "{kind}: le menu n'est pas retenu");
        }

        let legacy = playing_melee_with("0", Some("ana@labo.invalid"));
        std::fs::remove_file(legacy.path().join(super::SAVE_CHOICE)).unwrap();
        let started = start(&legacy);
        assert!(!started.idle);
        assert_eq!(started.save.unwrap().choice, NEW_FIRST);
    }

    /// Les jumeaux: chaque champ accepté ouvre son dossier, et un fichier
    /// absent vaut `0`, le défaut d'avant les numéros.
    #[test]
    fn a_readable_chosen_save_opens_its_folder() {
        let ana = "ana@labo.invalid";
        let first = nel3ab_emulator::saves::folder_for(NEW_FIRST, Some(ana)).unwrap();
        for (text, choice, folder) in [
            ("0", NEW_FIRST, first.clone()),
            ("2", RESUME_FIRST, first.clone()),
            ("1", super::SaveChoice::Unlocked, "debloquee".to_owned()),
            ("2-3", numbered(true, 3), format!("{first}-s3")),
            ("0-99", numbered(false, 99), format!("{first}-s99")),
        ] {
            let dir = playing_melee_with(text, Some(ana));

            let started = start(&dir);

            assert!(!started.idle, "{text}");
            assert_eq!(
                started.save,
                Some(super::ChosenSave { choice, folder }),
                "{text}"
            );
            assert!(!on_the_menu(&dir), "{text}");
        }
        let dir = playing_melee_with("0", Some(ana));
        std::fs::remove_file(dir.path().join(super::SAVE_CHOICE)).unwrap();
        let started = start(&dir);
        assert!(!started.idle);
        assert_eq!(started.save.map(|save| save.choice), Some(NEW_FIRST));
    }

    /// Un numéro de 2 à 99 sans personne utilisable n'a pas de dossier: la
    /// salle reste sur son menu. Le jumeau: le n°1 sans personne ouvre la
    /// partie neuve commune, comme avant les numéros.
    #[test]
    fn a_numbered_save_without_a_person_stays_on_the_menu() {
        for person in [None, Some(""), Some("...")] {
            let dir = playing_melee_with("2-3", person);

            let started = start(&dir);

            assert!(started.idle, "{person:?}");
            assert!(on_the_menu(&dir), "{person:?}");
        }
        for person in [None, Some("")] {
            let dir = playing_melee_with("2", person);

            let started = start(&dir);

            assert!(!started.idle, "{person:?}");
            assert_eq!(
                started.save.map(|save| save.folder).as_deref(),
                Some("neuve")
            );
        }
    }

    /// Un numéro sans personne utilisable s'arrête avant toute écriture: la
    /// salle garde le lancement d'Ami tel quel.
    #[test]
    fn a_numbered_save_without_a_person_is_not_remembered() {
        for person in ["", "..."] {
            let dir = playing_kart_for_ami();
            let held = Untouched::hold(&dir);

            let launched = super::remember_choice(
                &library(),
                1,
                numbered(true, 3),
                person,
                nel3ab_emulator::PadKind::GameCube.into(),
                dir.path(),
            );

            assert!(!launched, "{person:?}");
            still_kart_for_ami(&dir);
            held.still(
                &dir,
                &[super::SAVE_CHOICE, super::SAVE_PERSON, super::CHOICE],
            );
        }
    }

    /// Le jumeau: avec Bo, le numéro est retenu dans le texte de son champ, et
    /// la nouvelle partie n°3 nomme le dossier de son n°3.
    #[test]
    fn a_numbered_save_is_remembered_as_its_field() {
        let bo = "bo@exemple.invalid";
        for (choice, text) in [(numbered(true, 3), "2-3"), (numbered(false, 3), "0-3")] {
            let dir = playing_kart_for_ami();

            assert!(super::remember_choice(
                &library(),
                1,
                choice,
                bo,
                nel3ab_emulator::PadKind::GameCube.into(),
                dir.path(),
            ));

            assert_eq!(read(&dir, super::SAVE_CHOICE).as_deref(), Some(text));
            assert_eq!(read(&dir, super::SAVE_PERSON).as_deref(), Some(bo));
            let request = read(&dir, nel3ab_emulator::personal::NEW_REQUEST);
            let wanted = matches!(choice, super::SaveChoice::New(_)).then(|| {
                serde_json::json!({
                    "game": "Melee.rvz",
                    "person": nel3ab_emulator::saves::folder_for(choice, Some(bo)).unwrap(),
                })
            });
            assert_eq!(
                request.map(|text| serde_json::from_str::<serde_json::Value>(&text).unwrap()),
                wanted,
                "{text}"
            );
        }
    }

    /// La nouvelle partie n°2, puis un worker relancé pendant qu'on y joue:
    /// la salle revient sur le n°2, avec sa partie, sans rien ranger.
    #[test]
    fn a_restarted_worker_comes_back_on_the_numbered_save() {
        let root = tempfile::tempdir().unwrap();
        let game = root.path().join("melee-rvz");
        let ana = "ana@labo.invalid";
        let dir = playing_kart_for_ami();
        assert!(super::remember_choice(
            &library(),
            1,
            numbered(false, 2),
            ana,
            nel3ab_emulator::PadKind::GameCube.into(),
            dir.path(),
        ));
        let open = |dir: &tempfile::TempDir| {
            let started = start(dir);
            assert!(!started.idle);
            let save = started.save.unwrap();
            match nel3ab_emulator::personal::begin(
                &game,
                save.choice,
                started.person.as_deref().unwrap(),
                dir.path(),
                "Melee.rvz",
            )
            .unwrap()
            {
                nel3ab_emulator::personal::Begun::Held(held) => (save.folder, held),
                other => panic!("{other:?}"),
            }
        };
        let (folder, held) = open(&dir);
        assert!(folder.ends_with("-s2"), "{folder}");
        std::fs::write(game.join(&folder).join("progress"), "n2").unwrap();
        drop(held);

        let (again, _held) = open(&dir);

        assert_eq!(again, folder);
        assert_eq!(
            std::fs::read_to_string(game.join(&folder).join("progress")).unwrap(),
            "n2"
        );
        assert!(!game.join("history").exists(), "une partie a été rangée");
    }

    /// Les formes d'avant les numéros donnent les mêmes fichiers de session et
    /// les mêmes dossiers qu'avant: `0`, `1` et `2` dans `chosen-save`, la
    /// demande de partie neuve qui nomme le dossier de `vecteurs`, et ce
    /// dossier au départ suivant. Un salon d'avant n'envoie qu'elles.
    #[test]
    fn the_forms_of_before_give_the_same_session_files_and_folders() {
        let vectors: serde_json::Value =
            serde_json::from_str(include_str!("../../emulator/person-key-vectors.json")).unwrap();
        let logins: Vec<_> = vectors["vecteurs"]
            .as_array()
            .unwrap()
            .iter()
            .filter_map(|v| Some((v["login"].as_str()?, v["dossier"].as_str()?)))
            .collect();
        assert!(logins.len() >= 10);
        for (login, folder) in logins {
            for (choice, text, request) in [
                (NEW_FIRST, "0", true),
                (RESUME_FIRST, "2", false),
                (super::SaveChoice::Unlocked, "1", false),
            ] {
                let dir = playing_kart_for_ami();

                assert!(super::remember_choice(
                    &library(),
                    1,
                    choice,
                    login,
                    nel3ab_emulator::PadKind::GameCube.into(),
                    dir.path(),
                ));

                assert_eq!(read(&dir, super::SAVE_CHOICE).as_deref(), Some(text));
                let named = read(&dir, nel3ab_emulator::personal::NEW_REQUEST).map(|text| {
                    serde_json::from_str::<serde_json::Value>(&text).unwrap()["person"].clone()
                });
                assert_eq!(named, request.then(|| serde_json::json!(folder)), "{login}");
                let opened = start(&dir).save.map(|save| save.folder);
                let wanted = if text == "1" { "debloquee" } else { folder };
                assert_eq!(opened.as_deref(), Some(wanted), "{login} {text}");
            }
        }
    }

    /// La ligne du n°1 des vecteurs partagés, lue par le port de contrôle puis
    /// retenue: les fichiers de session d'avant les numéros, octet pour octet.
    #[test]
    fn the_first_save_line_of_the_vectors_writes_the_session_of_before() {
        let vectors: serde_json::Value =
            serde_json::from_str(include_str!("../../protocol/save-field-vectors.json")).unwrap();
        let line = &vectors["lignes"][2];
        assert_eq!(line["numero"], 1);
        let Some(nel3ab_transport::control::Order::Launch { choice, .. }) =
            nel3ab_transport::control::parse(line["texte"].as_str().unwrap())
        else {
            panic!("la ligne du n°1 n'est pas lue");
        };
        let dir = playing_kart_for_ami();
        let index = library()
            .iter()
            .position(|rom| rom.file == line["cle"])
            .unwrap();

        assert!(super::remember_choice(
            &library(),
            index,
            choice.save,
            &choice.person,
            nel3ab_emulator::PadKind::GameCube.into(),
            dir.path(),
        ));

        assert_eq!(read(&dir, super::SAVE_CHOICE).as_deref(), Some("0"));
        assert_eq!(read(&dir, super::CHOICE).as_deref(), line["cle"].as_str());
        assert_eq!(
            read(&dir, super::SAVE_PERSON).as_deref(),
            line["personne"].as_str()
        );
    }

    /// La manette retenue pour CE jeu dans cette salle est gardée: un jeu Wii
    /// ne repart pas sur la manette GameCube parce qu'on l'ouvre directement.
    #[test]
    fn an_open_order_keeps_the_pads_this_room_kept_for_the_game() {
        let dir = opened_with(Some("nel3ab-ouvrir 1\nMelee.rvz\n2\n-\n"));
        let wiimotes = nel3ab_emulator::PadSetup::from(nel3ab_emulator::PadKind::Wiimote);
        wiimotes.save_for(dir.path(), "Melee.rvz").unwrap();

        super::open_on_order(&library(), dir.path());

        assert_eq!(
            nel3ab_emulator::PadSetup::load_for(dir.path(), "Melee.rvz"),
            Some(wiimotes)
        );
        // Le jumeau: personne n'est nommé, aucune demande de partie neuve.
        assert!(read(&dir, nel3ab_emulator::personal::NEW_REQUEST).is_none());
        assert_eq!(read(&dir, super::SAVE_PERSON).as_deref(), Some(""));
    }

    /// Une clé que la bibliothèque n'a plus laisse la salle sur son menu, sans
    /// toucher au jeu retenu: surtout pas le jeu par défaut.
    #[test]
    fn an_order_for_a_game_that_is_gone_stays_on_the_menu() {
        let dir = opened_with(Some("nel3ab-ouvrir 1\nParti.rvz\n0\n-\n"));

        super::open_on_order(&library(), dir.path());

        assert_eq!(read(&dir, super::CHOICE).as_deref(), Some("Kart.rvz"));
        assert_eq!(
            nel3ab_emulator::playback::Playback::read(dir.path()).unwrap(),
            nel3ab_emulator::playback::Playback::Idle
        );
        assert!(read(&dir, nel3ab_emulator::OPEN_ORDER).is_none());
    }

    /// Le démarrage suit l'ordre AVANT de lire l'état: la salle que le salon a
    /// ouverte sur un jeu démarre ce jeu, pas son menu. C'est l'ordre des appels
    /// que `run` faisait en trois lignes, couvert seulement par lecture.
    #[test]
    fn a_room_opened_on_a_game_starts_that_game() {
        let dir = opened_with(Some("nel3ab-ouvrir 1\nMelee.rvz\n0\n-\n"));

        let started =
            super::starting_game(dir.path(), Path::new("/jeux/usual.rvz"), &library()).unwrap();

        assert_eq!(
            (started.idle, started.rom),
            (false, PathBuf::from("/jeux/Melee.rvz"))
        );
    }

    /// Les jumeaux: sans ordre, ou pour un jeu parti, la salle arrive sur son
    /// menu avec le jeu retenu d'avant, et jamais le jeu par défaut.
    #[test]
    fn a_room_opened_without_a_followed_order_starts_on_its_menu() {
        for order in [None, Some("nel3ab-ouvrir 1\nParti.rvz\n0\n-\n")] {
            let dir = opened_with(order);

            let started =
                super::starting_game(dir.path(), Path::new("/jeux/usual.rvz"), &library()).unwrap();

            assert_eq!(
                (started.idle, started.rom),
                (true, PathBuf::from("/jeux/Kart.rvz")),
                "{order:?}"
            );
        }
    }

    /// Un jeu retenu qui a disparu retombe sur le jeu par défaut, comme avant.
    #[test]
    fn a_remembered_game_that_is_gone_falls_back_to_the_usual_one() {
        let dir = opened_with(None);
        std::fs::write(dir.path().join(super::CHOICE), "Parti.rvz").unwrap();

        let started =
            super::starting_game(dir.path(), Path::new("/jeux/usual.rvz"), &library()).unwrap();

        assert_eq!(
            (started.idle, started.rom),
            (true, PathBuf::from("/jeux/usual.rvz"))
        );
    }

    /// Le dossier de session est monté en écriture dans le conteneur (ADR
    /// D36, D45). Un lien laissé à l'un des noms que l'ouverture écrit ne doit
    /// jamais faire écrire le worker sur l'hôte (relecture finale du
    /// 25 novembre 2026 : `std::fs::write` suivait chacun).
    const HOTE: &str = "contenu de l'hôte";

    fn session_with_host() -> (tempfile::TempDir, PathBuf) {
        let root = tempfile::tempdir().unwrap();
        let session = root.path().join("session");
        std::fs::create_dir(&session).unwrap();
        (root, session)
    }

    /// Un lien à `name`, vers un fichier de l'hôte qui porte `HOTE`.
    fn link_to_host(root: &Path, session: &Path, name: &str) -> PathBuf {
        let host = root.join(format!("hote-{name}"));
        std::fs::write(&host, HOTE).unwrap();
        std::os::unix::fs::symlink(&host, session.join(name)).unwrap();
        host
    }

    #[test]
    fn opening_on_a_game_never_writes_through_a_link() {
        let (root, session) = session_with_host();
        std::fs::write(
            session.join(nel3ab_emulator::OPEN_ORDER),
            "nel3ab-ouvrir 1\nMelee.rvz\n0\nnour@example.org\n",
        )
        .unwrap();
        let names = [
            super::CHOICE,
            super::PAD_CHOICE,
            super::SAVE_CHOICE,
            super::SAVE_PERSON,
            "chosen-setup",
            "chosen-setup.tmp",
            "new-personal-save.pending",
        ];
        let hosts: Vec<_> = names
            .iter()
            .map(|name| link_to_host(root.path(), &session, name))
            .collect();

        super::open_on_order(&library(), &session);

        for (name, host) in names.iter().zip(&hosts) {
            assert_eq!(std::fs::read_to_string(host).unwrap(), HOTE, "{name}");
        }
        // Le jumeau : les fichiers du choix sont bien écrits, en fichiers
        // ordinaires à la place des liens.
        for (name, wanted) in [
            (super::CHOICE, "Melee.rvz"),
            (super::SAVE_CHOICE, "0"),
            (super::SAVE_PERSON, "nour@example.org"),
        ] {
            let meta = std::fs::symlink_metadata(session.join(name)).unwrap();
            assert!(meta.is_file(), "{name} reste un lien");
            assert_eq!(std::fs::read_to_string(session.join(name)).unwrap(), wanted);
        }
    }

    #[test]
    fn staying_on_the_menu_never_writes_through_a_link() {
        let (root, session) = session_with_host();
        std::fs::write(session.join(super::CHOICE), "Kart.rvz").unwrap();
        let host = link_to_host(root.path(), &session, "game-closed");
        std::fs::write(
            session.join(nel3ab_emulator::OPEN_ORDER),
            "nel3ab-ouvrir 1\nParti.rvz\n0\n-\n",
        )
        .unwrap();

        super::open_on_order(&library(), &session);

        assert_eq!(std::fs::read_to_string(&host).unwrap(), HOTE);
        assert!(
            std::fs::symlink_metadata(session.join("game-closed"))
                .unwrap()
                .is_file(),
            "le menu est retenu dans un fichier ordinaire"
        );
    }

    /// Un tube nommé à un nom que le démarrage lit : le worker ne l'attend
    /// pas. Le démarrage tourne dans un fil, avec une échéance : un tube qui
    /// bloque ne fait pas échouer un `join`, il le fige.
    #[test]
    fn starting_never_waits_on_a_pipe() {
        let (_root, session) = session_with_host();
        std::fs::write(
            session.join(nel3ab_emulator::OPEN_ORDER),
            "nel3ab-ouvrir 1\nMelee.rvz\n0\n-\n",
        )
        .unwrap();
        for name in [
            "chosen-setup",
            super::PAD_CHOICE,
            super::SAVE_PERSON,
            super::SAVE_CHOICE,
        ] {
            let made = std::process::Command::new("mkfifo")
                .arg(session.join(name))
                .status()
                .unwrap();
            assert!(made.success(), "mkfifo {name}");
        }
        let (done, started) = std::sync::mpsc::channel();
        let dir = session.clone();
        std::thread::spawn(move || {
            let _ = done.send(
                super::starting_game(&dir, Path::new("/jeux/usual.rvz"), &library())
                    .map(|started| (started.idle, started.rom))
                    .map_err(|error| error.to_string()),
            );
        });
        let started = started
            .recv_timeout(Duration::from_secs(3))
            .expect("le démarrage reste bloqué sur un tube");
        assert_eq!(started.unwrap(), (false, PathBuf::from("/jeux/Melee.rvz")));
        assert_eq!(super::chosen_person(&session), None);
        assert_eq!(chosen(&session), Some(NEW_FIRST));
    }

    /// Sans ordre, rien ne bouge: la salle reste sur son menu.
    #[test]
    fn no_order_changes_nothing() {
        let dir = opened_with(None);

        super::open_on_order(&library(), dir.path());

        assert_eq!(read(&dir, super::CHOICE).as_deref(), Some("Kart.rvz"));
        assert_eq!(
            nel3ab_emulator::playback::Playback::read(dir.path()).unwrap(),
            nel3ab_emulator::playback::Playback::Idle
        );
    }
}
