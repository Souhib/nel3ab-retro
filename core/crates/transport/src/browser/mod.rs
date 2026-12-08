//! The browser end: H.264 out, pad state back.
//!
//! # Ce qui vit où
//!
//! Ce fichier tenait 3 590 lignes et six métiers, ce que le premier audit avait
//! signalé et que le second a reporté une fois de plus. Il a fini par se couper
//! le 30 août 2026, à la troisième semaine où j'y touchais pour autre chose.
//!
//! Il ne reste ici que ce qui est vraiment commun: le serveur lui-même, la
//! boucle qui accepte, l'état partagé, et les types que les autres crates
//! voient. Le reste est chez lui.
//!
//! | Module | Ce qu'il fait |
//! |---|---|
//! | `route` | reconnaître ce qu'une requête veut, sans rien servir |
//! | `page` | la page, sa compression, sa politique, sa revalidation |
//! | `stream` | ce qui part vers ceux qui regardent: image et son |
//! | `pad` | qui tient quelle place, et ce qui remonte vers ses mains |
//!
//! Les tests suivent leur sujet, et ce qu'ils partagent vit dans `harness`.
//!
//! # Two connections, not one
//!
//! Video and input get **separate `WebSockets`**, and that is a latency decision
//! rather than tidiness. A WebSocket is TCP: on one connection, a 10 KB IDR
//! being retransmitted sits in front of every 13-byte pad frame behind it. Two
//! connections do not share a send queue, so a stalled video frame cannot delay
//! a button press.
//!
//! It does not make input *unreliable*, which is what it actually wants — a
//! retransmitted input is already stale. That needs WebTransport datagrams, and
//! the M3 plan says so. This is the cheap half of the fix, and the half that can
//! be had without a second protocol.
//!
//! # Frames are dropped, never queued
//!
//! The outgoing channel is bounded and a full one drops the frame. Queueing
//! video for a client that is not keeping up converts a bandwidth problem into a
//! latency problem and hides it — the player would see a smooth stream of
//! increasingly old pictures. Dropping is visible and recoverable.

use std::io::Write as _;
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::sync::mpsc::TrySendError;
use std::sync::{Arc, Condvar, Mutex};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

use nel3ab_protocol::{InputFrame, PlayerSlot};
use thiserror::Error;

mod controller;
pub use controller::{ControllerFrame, InputKind, Unread};

#[cfg(test)]
pub(crate) mod harness;
mod head;
mod jalons;
mod pad;
mod page;
mod route;
mod stream;

use pad::input_thread;
use page::{
    Packing, serve_body, serve_bytes, serve_missing, serve_page, serve_see_other, serve_unready,
};
use route::{Route, classify};
use stream::{MicSeats, Queued, Viewer, deliver, mic_thread, sound_thread, video_thread};

/// L'entrée de la salle externe compte les clés de ce qu'elle reçoit.
pub(crate) use stream::carries_key_frame;

pub use pad::PadArrivals;
pub use stream::{ViewerHealth, ViewerWrites};

/// Relève l'état de chaque spectateur d'une liste.
///
/// Une liste verrouillée un instant, pas un compteur tenu en parallèle: deux
/// sources pour le même nombre finissent par ne plus dire la même chose, et
/// c'est toujours celle qu'on lit qui a tort.
fn health_of(viewers: &Viewers) -> Vec<stream::ViewerHealth> {
    viewers.lock().map_or_else(
        |_| Vec::new(),
        |held| {
            held.iter()
                .map(|one| stream::ViewerHealth {
                    tag: one.tag,
                    delivered: one.delivered,
                    dropped: one.dropped,
                    breaks: one.breaks,
                    starved: one.starved,
                    resyncing: one.resyncing,
                    depth: one.depth.current(),
                })
                .collect()
        },
    )
}

/// How many frames may wait for the socket before one is dropped.
///
/// Two, not zero and not twenty. Zero would drop a frame every time the write
/// took longer than the gap between frames, which happens routinely. Twenty
/// would let a slow client accumulate a third of a second of stale pictures.
const OUTGOING_DEPTH: usize = 2;

/// Jusqu'où la file d'UN spectateur peut grandir après des chaînes cassées.
///
/// DEUX, donc la file ne grandit pas: la politique de `stream::Depth` existe et
/// est éprouvée, mais le banc ne l'a pas validée.
///
/// Le 23 septembre 2026, avec huit, deux mesures se sont contredites. Sur
/// l'écran de démonstration d'un jeu, dont le débit changeait d'une minute à
/// l'autre, huit semblait manquer moitié moins d'images. Sur un clip rejoué, les
/// mêmes images à chaque passage, 3 Mbit/s, 1 % de perte et 20 ms de gigue, dans
/// un ordre équilibré A B B A: une file de deux a cassé 0, 0, 0, 1, 0 et 1 fois,
/// une file jusqu'à huit 2, 3, 2 et 6 fois. Quand la liaison ne suit pas
/// durablement, une file plus longue retarde la chaîne cassée sans l'éviter, et
/// entasse des images en retard. La file visait les hoquets courts; le banc ne
/// sait pas encore en produire. À rouvrir avec une mesure qui en contient.
const MAX_DEPTH: usize = OUTGOING_DEPTH;

/// Combien de temps sans image refusée avant que la file rende une place.
///
/// Vingt secondes: assez pour qu'une liaison qui tousse toutes les dix secondes
/// garde sa marge, assez court pour que huit places redescendent à deux en
/// deux minutes quand elle va mieux.
const CALM_FOR: Duration = Duration::from_secs(20);

/// The four ports a room can hold.
pub(crate) const PORTS: usize = 4;

/// One framed WebSocket payload, shared by every viewer rather than copied per
/// viewer: four players should not cost four copies of the same picture.
type Framed = tungstenite::Bytes;

/// The registry of connected viewers, each with its own bounded queue.
type Viewers = Arc<Mutex<Vec<Viewer>>>;

/// La force de vibration voulue pour chaque port, de zéro à deux cent
/// cinquante-cinq.
///
/// Un emplacement par port et pas une file: seule la valeur COURANTE compte, et
/// une file de vibrations en retard secouerait les mains d'un joueur au rythme
/// d'une partie déjà finie. C'est la même raison que pour les manettes entrantes,
/// juste en sens inverse.
type Rumbles = Arc<Mutex<[u8; PORTS]>>;

/// Who currently holds each port, as a claim number rather than a flag.
///
/// A number because a holder must be able to discover it has been REPLACED. A
/// page that is merely open sends the neutral pad state sixty times a second, so
/// "somebody is holding this port" says nothing about anybody playing: a tab
/// left open on another machine kept the only controller of the room for half an
/// hour while its owner pressed keys into a page that had none. The holder
/// compares the number it was given against the one in the slot, and stands down
/// when they differ.
type Seats = Arc<Mutex<[Option<u64>; PORTS]>>;

/// Combien de micros sont ouverts sur chaque place.
///
/// Un compte par place, voir [`MicSeats`]; ce que la salle diffuse reste un bit
/// par place, « au moins un micro ouvert ici ».
type Mics = Arc<MicSeats>;

/// The latest pad state per port, with the buttons that moved on the way.
type Pads = Arc<Mutex<[Option<Unread>; PORTS]>>;

/// Quand les trames de chaque place arrivent, datées dans le fil de sa socket.
type Arrivals = Arc<Mutex<[pad::Arrivals; PORTS]>>;
#[derive(Clone)]
struct SaveCatalogueSource(Arc<dyn Fn() -> Vec<bool> + Send + Sync>);

impl std::fmt::Debug for SaveCatalogueSource {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        formatter.write_str("SaveCatalogueSource")
    }
}
type SaveCatalogue = Arc<Mutex<Option<SaveCatalogueSource>>>;
type Catalogue = Arc<Mutex<Arc<str>>>;

/// La clé de chaque jeu, dans l'ordre du catalogue que ce serveur sert.
///
/// Lue DANS ce catalogue plutôt que passée à côté, et c'est le point: les clés
/// qu'une page voit sont exactement celles que ce serveur accepte, sans deuxième
/// liste qui pourrait dire autre chose (ADR D23). Une entrée sans clé, d'un
/// catalogue d'avant, garde sa place et ne répond à aucune.
type Keys = Arc<[Option<String>]>;

fn keys_of(catalogue: &str) -> Keys {
    let Ok(value) = serde_json::from_str::<serde_json::Value>(catalogue) else {
        return Arc::from(Vec::new());
    };
    value["roms"].as_array().map_or_else(
        || Arc::from(Vec::new()),
        |roms| {
            roms.iter()
                .map(|rom| rom["key"].as_str().map(str::to_owned))
                .collect()
        },
    )
}

/// Où une clé se trouve dans ce catalogue, par égalité exacte et rien d'autre.
fn position_of(keys: &[Option<String>], key: &nel3ab_protocol::GameKey) -> Option<usize> {
    keys.iter()
        .position(|held| held.as_deref() == Some(key.as_str()))
}

fn read_save_catalogue(source: &SaveCatalogue) -> Vec<bool> {
    let reader = source.lock().ok().and_then(|held| held.clone());
    reader.map_or_else(Vec::new, |read| (read.0)())
}

/// Quand chaque place a TOUCHÉ à quelque chose pour la dernière fois.
///
/// Pas « quand une trame est arrivée »: la page en envoie une à chaque tour,
/// même immobile. Voir `InputFrame::is_neutral`.
type Acted = Arc<Mutex<[Option<std::time::Instant>; PORTS]>>;

/// Au bout de combien de temps sans rien toucher une place cesse de décider.
///
/// Trois minutes. Assez long pour lire un menu ou regarder une cinématique sans
/// perdre la main; assez court pour qu'une soirée ne reste pas bloquée derrière
/// quelqu'un parti manger. Le cas qui a fait écrire ceci: le propriétaire est
/// resté connecté, sa page tenait sa place, et plus personne ne pouvait changer
/// de jeu.
///
/// Ce n'est pas une mesure, et l'écrire vaut mieux que laisser le nombre le
/// suggérer. Ce qui le remettrait en cause est concret: quelqu'un qui perd la
/// salle sans avoir quitté sa chaise, et le nombre monte. Le worker publie
/// `owner_away` pour qu'on puisse le constater plutôt que le supposer.
const AWAY_AFTER: std::time::Duration = std::time::Duration::from_mins(3);

/// How long a single frame write may take before the viewer is given up on.
///
/// Not a tuning knob: any value long enough to survive a hiccup and short enough
/// to be noticed would do. What matters is that it is finite.
const WRITE_TIMEOUT: Duration = Duration::from_secs(2);

/// How long a viewer may hear nothing before the server says something anyway.
///
/// The emulator does go quiet legitimately: a game that blanks the screen
/// presents nothing, and Dolphin's export hook does not fire. From the socket
/// that is indistinguishable from a dead link — and the page, rightly, gives up
/// on two seconds of silence and reconnects. So the CADENCE OF THE STREAM IS
/// OURS, not the emulator's: half a second of nothing and we say so, with an
/// EMPTY message — a sign of life the page counts and decodes nothing from.
/// Empty rather than a header with no unit behind it: a reader has to special
/// case it either way, and a length of zero cannot be mistaken for a frame.
const KEEP_ALIVE: Duration = Duration::from_millis(500);

/// How long a connection has to say what it is before it is dropped.
///
/// It applies to the peek in [`classify`] only, and each route clears it: a
/// player who presses nothing is not a player who has left.
const CLASSIFY_TIMEOUT: Duration = Duration::from_secs(5);

/// The one byte a viewer may send on its video socket: "I need a key frame".
///
/// A page needs one whenever it has a gap in what it fed its decoder — it was
/// switched away from, its decoder died, it just arrived. Without a way to ask,
/// the only answer is to wait for the next scheduled one, which is why the
/// stream used to carry a key frame every single second for nobody.
pub const KEY_FRAME_PLEASE: u8 = 1;

/// How often a silent controller is asked whether it is still there, and how
/// long it may fail to answer before its port goes back to the room.
///
/// This exists because both simple answers are wrong. A read deadline treats a
/// player who presses nothing as a player who has left — that was the bug that
/// dropped controllers every five seconds. No deadline at all treats a socket
/// the TLS proxy is holding open for a browser that is GONE as a player still
/// sitting there, and its port is never given back: the room fills with ghosts
/// and everybody who arrives is turned away.
///
/// A ping separates the two, because it asks the one question that matters.
/// The browser's WebSocket stack answers it without waking the page, so a player
/// who is merely quiet — or whose tab is in the background — keeps their port,
/// and a socket with nobody behind it does not.
const PING_EVERY: Duration = Duration::from_secs(5);
const GONE_AFTER: Duration = Duration::from_secs(15);

/// Everything the browser link can fail at.
#[derive(Debug, Error)]
#[non_exhaustive]
pub enum TransportError {
    /// The listening socket could not be created.
    #[error("binding {address} failed")]
    Bind {
        /// Address we tried.
        address: SocketAddr,
        /// Underlying OS error.
        #[source]
        source: std::io::Error,
    },

    /// The accept loop could not be started.
    #[error("the accept loop could not start")]
    Accept {
        /// Underlying OS error.
        #[source]
        source: std::io::Error,
    },
}

/// One encoded frame, with the instant it was captured.
///
/// The timestamp travels with the picture so the page can subtract it from its
/// own clock and report glass-to-glass. It is the server's monotonic clock in
/// microseconds; the page never interprets it, only echoes it back.
#[derive(Debug, Clone)]
pub struct Packet<'a> {
    /// Server-side capture instant, microseconds.
    pub captured_micros: u64,
    /// The Annex B access unit, exactly as the encoder produced it.
    ///
    /// Borrowed, because [`send`](BrowserServer::send) copies it into the
    /// outgoing frame before it returns, and the encoder's buffer stays valid
    /// until the next encode. Owning it here copied the access unit twice per
    /// frame: once to build the packet, once to frame it.
    pub annex_b: &'a [u8],
}

/// Les trois états de `half_ready`, nommés plutôt que devinés.
const HALF_UNKNOWN: u8 = 0;
const HALF_YES: u8 = 1;
const HALF_NO: u8 = 2;

/// A running server: one page, one video channel, one input channel.
#[derive(Debug)]
pub struct BrowserServer {
    catalogue: Catalogue,
    /// Les jalons de ce démarrage, ajoutés à `/roms`. Voir [`jalons`].
    jalons: Arc<jalons::Jalons>,
    keys: Keys,
    save_catalogue: SaveCatalogue,
    /// One queue per listener, the sound's answer to `viewers`. Separate lists
    /// because the two streams are independent: a page may watch without
    /// hearing, and losing one must not disturb the other.
    listeners: Viewers,
    /// Qui tient quelle place. Le serveur en a besoin pour dire combien de
    /// manettes sont tenues, ce que la sieste doit savoir.
    seats: Seats,
    devices: Arc<Mutex<[u8; PORTS]>>,
    /// L'emplacement de sauvegarde voulu pour le prochain jeu.
    wants_save: Arc<Mutex<u8>>,
    /// La manette voulue pour le prochain jeu. Voir `Command::ChoosePad`.
    wants_pad: Arc<Mutex<u8>>,
    /// Le limiteur des images-clés, par flux. Le même que celui du fil d'accueil:
    /// une demande venue du navigateur et une venue d'une file pleine se
    /// partagent la même fréquence, sinon l'une contournerait l'autre.
    granted_key: Arc<Mutex<Instant>>,
    half_granted_key: Arc<Mutex<Instant>>,
    /// Ce que chaque place veut au bout de sa Wiimote, MAINTENANT.
    ///
    /// Par place et non pour la salle, contrairement à `wants_pad`: c'est un
    /// réglage personnel, comme les touches. Et une demande en attente plutôt
    /// qu'un état, parce que le worker l'applique une fois et que ce qui est
    /// branché vit ensuite chez lui.
    wants_extension: Arc<Mutex<[Option<u8>; PORTS]>>,
    /// Les dernières secondes de la partie. Voir [`crate::clip`].
    clips: Arc<Mutex<crate::clip::Clips>>,
    /// One queue per connected viewer.
    ///
    /// This was a single queue behind a mutex, served by one thread — one
    /// viewer at a time. Two attempts at that rule both failed, and the second
    /// failed loudly: refusing the newcomer locked out anybody who reloaded,
    /// and letting the newcomer win turned two auto-reconnecting pages into a
    /// takeover war that dropped the stream twenty times in twenty-four seconds.
    ///
    /// The rule was wrong at the root. A room holds up to four players and each
    /// of them needs the picture, so the shape is a fan-out, not a lock. A
    /// viewer that falls behind loses its own frames and nobody else's.
    viewers: Viewers,
    /// Les mêmes, pour le flux encodé en demi-format.
    ///
    /// Quatre champs suivent le même préfixe, et ils sont tous là pour la même
    /// raison: **rien n'est partagé entre les deux flux**. Une image-clé du
    /// grand ne répare pas le petit, et quelqu'un qui arrive sur l'un n'a rien
    /// demandé à l'autre. Les mélanger donnerait un écran noir à celui qui
    /// vient de choisir, ce qui est exactement le genre de panne qu'on ne
    /// reproduit pas sur sa propre machine.
    half_viewers: Viewers,
    half_joined: Arc<std::sync::atomic::AtomicBool>,
    half_wants_key: Arc<std::sync::atomic::AtomicBool>,
    /// Cette salle sait-elle produire le demi-format ? Trois états, pas deux.
    ///
    /// `0` veut dire « on ne sait pas encore », et cet état est la raison d'être
    /// du champ. La taille de l'image n'est connue qu'au moment où l'émulateur
    /// annonce son anneau, une seconde environ après que le serveur écoute. Un
    /// simple booléen forcerait à choisir un défaut: « oui » ferait accepter des
    /// spectateurs qu'on ne pourra pas servir, « non » ferait basculer en plein
    /// format une page arrivée trop tôt, et sans que personne ne l'ait demandé.
    /// Dire « pas encore » laisse la page redemander.
    ///
    /// `1` oui, `2` non.
    half_ready: Arc<std::sync::atomic::AtomicU8>,
    /// Woken whenever a pad frame lands, so a writer can act on arrival instead
    /// of on a schedule.
    ///
    /// Measured before this existed: applying input once per emulated frame cost
    /// a **full frame period**, because the write landed at the same phase every
    /// time and that phase was just after the emulator polled. Waiting on a
    /// condition variable rather than polling costs nothing when nobody presses
    /// anything, which is most of the time.
    arrived: Arc<Condvar>,
    /// The latest pad state per port, and nothing older.
    ///
    /// This was a 64-deep channel, and that was the wrong shape twice over. A
    /// pad is a LEVEL: only the newest state per port can ever be applied, so
    /// every older one queued behind it is work that will be thrown away. And a
    /// queue can overflow — it logged "the input queue is full" 1073 times in
    /// five minutes, noise that would hide a real fault.
    ///
    /// A slot per port cannot overflow, cannot go stale, and needs no policy for
    /// what to discard: writing simply replaces.
    incoming: Pads,
    /// Les écarts entre les trames de chaque place. Voir [`pad::Arrivals`].
    arrivals: Arrivals,
    /// Quand chaque place a touché à quelque chose. Voir `decides`.
    acted: Acted,
    /// La place qui décide, telle que le plan de contrôle l'a dite.
    owner: crate::control::OwnerSeat,
    /// Everything that arrived, so a client sending nonsense is still visible.
    received: Arc<std::sync::atomic::AtomicU64>,
    address: SocketAddr,
    rumbles: Rumbles,
    dropped: Arc<std::sync::atomic::AtomicU64>,
    /// Les images refusées au flux RÉDUIT, comptées à part.
    ///
    /// À part parce que confondre les deux rend le compteur muet sur la seule
    /// question qu'on lui pose. Quelqu'un passe en format réduit précisément
    /// quand sa liaison va mal: si ses pertes tombent dans le même seau que
    /// celles des autres, on ne peut plus dire si le worker a dû jeter des
    /// images vers LUI ou vers quelqu'un en pleine taille, et c'est toute la
    /// différence entre « sa liaison lâche » et « la nôtre ».
    half_dropped: Arc<std::sync::atomic::AtomicU64>,
    /// Les morceaux de son refusés à un auditeur dont la file était pleine.
    ///
    /// Jetés sans compteur jusqu'au 27 novembre 2026 (audit SON-9): le
    /// relevé des spectateurs ne couvre que l'image, et un trou de son côté
    /// serveur ne se lisait nulle part.
    sound_refused: std::sync::atomic::AtomicU64,
    joined: Arc<std::sync::atomic::AtomicBool>,
    wants_key: Arc<std::sync::atomic::AtomicBool>,
    /// Which game a player asked for, if one did, as a position in this
    /// process's library. A key is resolved to it on arrival (ADR D23).
    ///
    /// A slot rather than a queue, for the reason the pads are: only the newest
    /// wish can be acted on, and acting on it ends the session anyway.
    wants_rom: Arc<Mutex<Option<usize>>>,
    /// Le lancement accepté, avec la position que son jeu a dans CETTE
    /// bibliothèque, résolue au moment de l'accepter.
    prepared: Mutex<Option<(usize, crate::control::PreparedLaunch)>>,
    closing: std::sync::atomic::AtomicBool,
    /// Dans combien de minutes la salle ferme, ou zéro s'il n'y a rien à dire.
    ///
    /// Une VALEUR et pas un événement: une page qui arrive en plein compte à
    /// rebours doit le voir comme les autres, et un événement ne se répète pas.
    /// Elle voyage dans le message de salle, avec les places et les manettes.
    closing_in: Arc<std::sync::atomic::AtomicU8>,
    /// Vrai quand c'est la SALLE qui se ferme, pas seulement le jeu.
    ///
    /// Les deux se ressemblent et n'ont pas du tout les mêmes suites. Fermer le
    /// jeu rend la main au menu, et le worker sort pour que le service le
    /// relance dessus: c'est ainsi qu'on change de jeu depuis toujours. Fermer
    /// la salle veut dire qu'il ne faut PAS le relancer. Sans cette distinction,
    /// une salle fermée pour inactivité rouvrirait deux secondes plus tard, ou
    /// bien un simple changement de jeu ferait disparaître la salle.
    room_closing: std::sync::atomic::AtomicBool,
    _accept: JoinHandle<()>,
}

impl BrowserServer {
    /// Binds and starts serving.
    ///
    /// `page` is served for any plain HTTP `GET`; the WebSocket paths are
    /// `/video`, `/sound` and `/input`.
    ///
    /// Nothing here authenticates a PERSON — that is M4, and pretending
    /// otherwise would be worse than saying so. What it does check is that a
    /// handshake comes from a page this server served (see `route::same_origin`), and
    /// the worker binds loopback so the only way in is the Tailscale proxy,
    /// which has already authenticated the device. Neither is an account; both
    /// are what stops a stranger's web page from driving the room.
    ///
    /// `players` is how many ports this room serves, `1..=4`. It is a
    /// [`PlayerSlot`] because that is precisely the set of legal values, and the
    /// number cannot be raised at run time: Dolphin reads which ports have a
    /// controller when it boots, so the room's size is a property of the session.
    ///
    /// # Errors
    /// [`TransportError::Bind`] or [`TransportError::Accept`].
    /// L'instant à partir duquel une image-clé peut être accordée.
    ///
    /// Dans le passé, exprès: la toute première demande ne doit pas attendre.
    fn key_frame_epoch() -> Instant {
        Instant::now()
            .checked_sub(KEY_FRAME_EVERY)
            .unwrap_or_else(Instant::now)
    }

    /// Ouvre l'écoute et rend l'adresse qu'elle a vraiment prise.
    ///
    /// Séparé parce que l'adresse DEMANDÉE n'est pas toujours celle qu'on
    /// obtient: les tests lient le port zéro, et c'est le noyau qui choisit.
    fn bound_listener(address: SocketAddr) -> Result<(TcpListener, SocketAddr), TransportError> {
        let listener = TcpListener::bind(address)
            .map_err(|source| TransportError::Bind { address, source })?;
        let bound = listener
            .local_addr()
            .map_err(|source| TransportError::Accept { source })?;
        Ok((listener, bound))
    }

    /// Ouvre l'écoute, monte l'état partagé, et rend le serveur.
    ///
    /// # Errors
    /// [`TransportError::Bind`] si le port est pris.
    pub fn start(
        address: SocketAddr,
        page: &'static str,
        catalogue: Arc<str>,
        art: Arc<[Option<Arc<[u8]>>]>,
        players: PlayerSlot,
        owner: &crate::control::OwnerSeat,
    ) -> Result<Self, TransportError> {
        Self::start_with_input(
            address,
            page,
            catalogue,
            art,
            players,
            owner,
            InputKind::Dolphin,
        )
    }

    /// Start a room with an immutable controller wire format.
    #[expect(
        clippy::too_many_lines,
        reason = "cette fonction EST le câblage, et l'ordre y est le contenu: chaque \
                  état partagé est créé, cloné pour le fil d'acceptation, puis remis \
                  aux deux structures qui le lisent. La couper en morceaux \
                  demanderait de passer une vingtaine de références d'un morceau à \
                  l'autre, ce qui déplace le risque sans le réduire. 103 lignes pour \
                  un plafond de 100, mesuré le 31 août 2026."
    )]
    pub fn start_with_input(
        address: SocketAddr,
        page: &'static str,
        catalogue: Arc<str>,
        art: Arc<[Option<Arc<[u8]>>]>,
        players: PlayerSlot,
        owner: &crate::control::OwnerSeat,
        input_kind: InputKind,
    ) -> Result<Self, TransportError> {
        let (listener, bound) = Self::bound_listener(address)?;

        let clips = Arc::new(Mutex::new(crate::clip::Clips::new()));
        let jalons = Arc::new(jalons::Jalons::maintenant());
        let keys = keys_of(&catalogue);
        let catalogue = Arc::new(Mutex::new(catalogue));
        let save_catalogue: SaveCatalogue = Arc::new(Mutex::new(None));
        let viewers: Viewers = Arc::new(Mutex::new(Vec::new()));
        let listeners: Viewers = Arc::new(Mutex::new(Vec::new()));
        let incoming: Pads = Arc::new(Mutex::new([None; PORTS]));
        let acted: Acted = Arc::new(Mutex::new([None; PORTS]));
        let arrivals: Arrivals = Arc::new(Mutex::new(Default::default()));
        let received = Arc::new(std::sync::atomic::AtomicU64::new(0));
        let arrived = Arc::new(Condvar::new());
        let rumbles: Rumbles = Arc::new(Mutex::new([0; PORTS]));
        let dropped = Arc::new(std::sync::atomic::AtomicU64::new(0));
        let half_dropped = Arc::new(std::sync::atomic::AtomicU64::new(0));
        let joined = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let wants_key = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let wants_rom = Arc::new(Mutex::new(None));
        let closing_in = Arc::new(std::sync::atomic::AtomicU8::new(0));
        let devices = Arc::new(Mutex::new([0; PORTS]));
        let wants_save = Arc::new(Mutex::new(0_u8));
        let wants_pad = Arc::new(Mutex::new(0_u8));
        let wants_extension: Arc<Mutex<[Option<u8>; PORTS]>> = Arc::new(Mutex::new([None; PORTS]));
        let granted_key = Arc::new(Mutex::new(Self::key_frame_epoch()));
        let half_viewers: Viewers = Arc::new(Mutex::new(Vec::new()));
        let half_joined = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let half_wants_key = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let half_ready = Arc::new(std::sync::atomic::AtomicU8::new(HALF_UNKNOWN));
        let half_granted_key = Arc::new(Mutex::new(Self::key_frame_epoch()));
        let seats: Seats = Arc::new(Mutex::new([None; PORTS]));
        let mics: Mics = Arc::new(MicSeats::default());

        let accept = std::thread::Builder::new()
            .name("browser-accept".to_owned())
            .spawn({
                let clips = Arc::clone(&clips);
                let jalons = Arc::clone(&jalons);
                let catalogue = Arc::clone(&catalogue);
                let keys = Arc::clone(&keys);
                let save_catalogue = Arc::clone(&save_catalogue);
                let half_ready = Arc::clone(&half_ready);
                let joined = Arc::clone(&joined);
                let wants_key = Arc::clone(&wants_key);
                let granted_key = Arc::clone(&granted_key);
                let inputs = Arc::clone(&incoming);
                let arrivals = Arc::clone(&arrivals);
                let acted = Arc::clone(&acted);
                let received = Arc::clone(&received);
                let viewers = Arc::clone(&viewers);
                let listeners = Arc::clone(&listeners);
                let arrived = Arc::clone(&arrived);
                let seats = Arc::clone(&seats);
                let wants_rom = Arc::clone(&wants_rom);
                let devices = Arc::clone(&devices);
                let wants_save = Arc::clone(&wants_save);
                let wants_pad = Arc::clone(&wants_pad);
                let wants_extension = Arc::clone(&wants_extension);
                let rumbles = Arc::clone(&rumbles);
                let owner = Arc::clone(owner);
                let half_viewers = Arc::clone(&half_viewers);
                let half_joined = Arc::clone(&half_joined);
                let half_wants_key = Arc::clone(&half_wants_key);
                let half_wants_key = Arc::clone(&half_wants_key);
                let half_granted_key = Arc::clone(&half_granted_key);
                let closing_in = Arc::clone(&closing_in);
                let mics = Arc::clone(&mics);
                move || {
                    accept_loop(
                        &listener,
                        page,
                        &Shared {
                            save_catalogue,
                            jalons,
                            clips: Arc::clone(&clips),
                            viewers,
                            listeners,
                            inputs,
                            arrivals,
                            input_kind,
                            acted,
                            arrived,
                            received,
                            joined,
                            wants_key,
                            granted_key,
                            seats,
                            mics,
                            rumbles,
                            players,
                            devices,
                            wants_rom,
                            closing_in,
                            wants_save,
                            wants_pad,
                            wants_extension,
                            catalogue,
                            keys,
                            half_viewers,
                            half_joined,
                            half_wants_key,
                            half_ready,
                            half_granted_key,
                            art,
                            owner,
                        },
                    );
                }
            })
            .map_err(|source| TransportError::Accept { source })?;

        tracing::info!(%bound, "browser server listening");
        Ok(Self {
            catalogue,
            jalons,
            keys,
            save_catalogue,
            owner: Arc::clone(owner),
            clips,
            seats,
            viewers,
            half_viewers,
            half_joined,
            half_wants_key,
            half_ready,
            listeners,
            arrived,
            incoming,
            arrivals,
            acted,
            received,
            rumbles,
            address: bound,
            dropped,
            half_dropped,
            sound_refused: std::sync::atomic::AtomicU64::new(0),
            joined,
            wants_key,
            wants_rom,
            wants_save,
            wants_pad,
            wants_extension,
            granted_key: Arc::clone(&granted_key),
            half_granted_key: Arc::clone(&half_granted_key),
            devices,
            prepared: Mutex::new(None),
            closing: std::sync::atomic::AtomicBool::new(false),
            closing_in,
            room_closing: std::sync::atomic::AtomicBool::new(false),
            _accept: accept,
        })
    }

    /// Install a read-only source. It is queried by the menu and at launch,
    /// never by video, audio or controller frames. Missing evidence hides the choice.
    pub fn set_save_catalogue(
        &self,
        source: impl Fn() -> Vec<bool> + Send + Sync + 'static,
    ) -> bool {
        self.save_catalogue.lock().is_ok_and(|mut held| {
            *held = Some(SaveCatalogueSource(Arc::new(source)));
            true
        })
    }

    /// Recheck the payload before accepting a stale unlocked-save choice.
    #[must_use]
    pub fn unlocked_save_available(&self, index: usize) -> bool {
        read_save_catalogue(&self.save_catalogue)
            .get(index)
            .copied()
            .unwrap_or(false)
    }

    /// Publish that a refused start left this worker serving its menu.
    pub fn mark_idle(&self) -> bool {
        let Ok(mut held) = self.catalogue.lock() else {
            return false;
        };
        let Ok(serde_json::Value::Object(mut catalogue)) = serde_json::from_str(&held) else {
            return false;
        };
        catalogue.insert("current".into(), serde_json::Value::Null);
        *held = serde_json::Value::Object(catalogue).to_string().into();
        true
    }

    /// L'émulateur ou l'adaptateur de cette salle vient de démarrer.
    ///
    /// Publié dans `/roms` (`"moteur":"lance"`): le salon dit alors « le jeu
    /// s'est lancé dans la salle » au lieu d'attendre la première image.
    pub fn moteur_lance(&self) {
        self.jalons.moteur_lance();
    }

    /// The address actually bound, which matters when port 0 was asked for.
    #[must_use]
    pub const fn address(&self) -> SocketAddr {
        self.address
    }

    /// Offers a frame to everybody watching.
    ///
    /// Returns `false` when nobody took it. Never blocks: a chain that waited
    /// here would be letting the network dictate the emulator's frame rate.
    ///
    /// **An empty room is not a dropped frame.** The first version counted one
    /// every time the queue was full, and with nobody connected it always is —
    /// the worker reported 15 001 drops out of 15 003 frames on a run no browser
    /// ever joined. A metric that cries wolf when nothing is wrong is worse than
    /// no metric.
    #[must_use]
    pub fn send(&self, packet: &Packet) -> bool {
        // Le premier paquet offert date le jalon « image » de `/roms`. Offert,
        // pas reçu: il prouve que la salle envoie, pas qu'une page le peint.
        self.jalons.image_offerte();
        // Gardé AVANT d'être distribué, et sans regarder si quelqu'un écoute:
        // une image jetée faute de place chez un spectateur reste une image que
        // la partie a produite, et un clip qui aurait des trous là où une
        // liaison a hoqueté ne montrerait pas la partie.
        if let Ok(mut clips) = self.clips.lock() {
            clips.keep(
                Duration::from_micros(packet.captured_micros),
                carries_key_frame(packet.annex_b),
                packet.annex_b,
            );
        }
        deliver(
            &self.viewers,
            &self.dropped,
            &self.wants_key,
            &self.granted_key,
            packet,
        )
    }

    /// Le clip des dernières secondes, emballé et prêt à partager.
    ///
    /// Rend l'attente restante quand le précédent est trop récent, et `None`
    /// quand la salle vient de démarrer et n'a pas encore de quoi couper. Trois
    /// réponses et pas deux, parce que « pas encore » et « trop tôt » n'appellent
    /// pas la même phrase à l'écran.
    ///
    /// # Errors
    /// [`crate::clip::TooSoon`] avec ce qu'il reste à patienter.
    pub fn take_clip(&self) -> Result<Option<crate::clip::Cut>, crate::clip::TooSoon> {
        let Ok(mut clips) = self.clips.lock() else {
            return Ok(None);
        };
        clips.take(Instant::now())
    }

    /// The same picture, encoded small, to whoever asked for the small one.
    ///
    /// A second list and not a flag on the first: the two streams carry
    /// DIFFERENT bytes, and a viewer of one must never be handed a frame of the
    /// other. Its decoder would be reading a picture of another size against
    /// references it does not have.
    #[must_use]
    pub fn send_half(&self, packet: &Packet) -> bool {
        deliver(
            &self.half_viewers,
            &self.half_dropped,
            &self.half_wants_key,
            &self.half_granted_key,
            packet,
        )
    }

    /// Offers one chunk of sound to everybody listening.
    ///
    /// Framed like a picture, the capture instant then the payload, so the page
    /// reads both streams the same way. Sound is dropped rather than queued for
    /// the same reason a picture is: a listener that has fallen behind wants the
    /// present, not a recording of the past.
    ///
    /// Un seul flux de son pour les deux flux d'image: réduire une image change
    /// ce qu'on voit, pas ce qu'on entend, et le son coûte cent fois moins que
    /// la vidéo.
    #[must_use]
    pub fn send_sound(&self, captured_micros: u64, pcm: &[u8]) -> bool {
        if let Ok(mut clips) = self.clips.lock() {
            clips.keep_sound(Duration::from_micros(captured_micros), pcm);
        }
        let Ok(mut listeners) = self.listeners.lock() else {
            return false;
        };
        if listeners.is_empty() {
            return false;
        }
        let mut message = Vec::with_capacity(8 + pcm.len());
        message.extend_from_slice(&captured_micros.to_le_bytes());
        message.extend_from_slice(pcm);
        let message = Framed::from(message);

        let mut delivered = false;
        listeners.retain(|listener| {
            match listener.pipe.try_send(Queued::untracked(message.clone())) {
                Ok(()) => {
                    delivered = true;
                    true
                }
                // Gardé, et compté: un auditeur en retard veut le présent, pas
                // une file de passé, mais ce qu'il n'entend pas doit se lire.
                Err(TrySendError::Full(_)) => {
                    self.sound_refused
                        .fetch_add(1, std::sync::atomic::Ordering::Relaxed);
                    true
                }
                Err(TrySendError::Disconnected(_)) => false,
            }
        });
        delivered
    }

    /// How many browsers are taking the stream.
    #[must_use]
    pub fn watchers(&self) -> usize {
        self.viewers.lock().map_or(0, |viewers| viewers.len())
    }

    /// Combien de navigateurs prennent le demi-format.
    ///
    /// C'est ce qui autorise le worker à ne PAS l'encoder quand la réponse est
    /// zéro. Une salle où tout le monde a une bonne connexion ne paie donc rien
    /// pour que le demi-format existe: ni temps de carte graphique, ni octets.
    #[must_use]
    pub fn half_watchers(&self) -> usize {
        self.half_viewers.lock().map_or(0, |viewers| viewers.len())
    }

    /// Comme [`take_key_frame_request`](Self::take_key_frame_request), pour le
    /// demi-format. Séparé parce qu'une image-clé de l'un ne répare pas l'autre.
    #[must_use]
    pub fn take_half_key_frame_request(&self) -> bool {
        self.half_wants_key
            .swap(false, std::sync::atomic::Ordering::Relaxed)
    }

    /// Comme [`take_joined`](Self::take_joined), pour le demi-format.
    #[must_use]
    pub fn take_half_joined(&self) -> bool {
        self.half_joined
            .swap(false, std::sync::atomic::Ordering::Relaxed)
    }

    /// Combien de manettes sont tenues en ce moment.
    ///
    /// Pour la sieste, qui doit compter les joueurs et pas seulement les
    /// spectateurs: geler le jeu sous les doigts de quelqu'un qui joue sans
    /// regarder l'image, parce qu'il est sur un téléphone en manette seule, est
    /// exactement ce qui est arrivé le 30 août 2026.
    #[must_use]
    pub fn pads_held(&self) -> usize {
        self.seats.lock().map_or(0, |seats| {
            seats.iter().filter(|held| held.is_some()).count()
        })
    }

    /// Vrai quand un jeu a été demandé et pas encore servi.
    ///
    /// Regarde sans prendre, contrairement à [`take_rom_request`](Self::take_rom_request).
    /// La sieste a besoin de le SAVOIR pour se réveiller; c'est la boucle
    /// d'images qui a le droit de le consommer.
    #[must_use]
    pub fn rom_wanted(&self) -> bool {
        self.wants_rom.lock().is_ok_and(|wanted| wanted.is_some())
            || self.prepared.lock().is_ok_and(|wanted| wanted.is_some())
            || self.stop_requested()
    }

    /// Dit si cette salle sait produire le demi-format, une fois la taille connue.
    ///
    /// Appelé par le binaire quand la chaîne d'encodage est bâtie, parce que
    /// c'est le seul endroit qui sait si le petit encodeur a ouvert. Tant que
    /// personne ne l'a appelé, la porte répond « pas encore » plutôt qu'une
    /// valeur par défaut qui serait fausse la moitié du temps.
    ///
    /// Dire NON ferme aussi les spectateurs déjà branchés dessus. Sans ça, une
    /// page arrivée pendant la seconde d'incertitude resterait sur un flux qui
    /// n'arrivera jamais, et l'écran noir qu'on corrige survivrait à sa
    /// correction.
    pub fn half_offered(&self, offered: bool) {
        self.half_ready.store(
            if offered { HALF_YES } else { HALF_NO },
            std::sync::atomic::Ordering::Relaxed,
        );
        if !offered && let Ok(mut viewers) = self.half_viewers.lock() {
            viewers.clear();
        }
    }

    /// L'emplacement de sauvegarde voulu pour le prochain jeu.
    ///
    /// Ne se consomme PAS, contrairement au choix de jeu: la salle garde le
    /// dernier choix jusqu'à ce que quelqu'un en fasse un autre, et redémarrer
    /// sur le même jeu doit retomber sur la même sauvegarde.
    #[must_use]
    pub fn save_wanted(&self) -> u8 {
        self.wants_save.lock().map_or(0, |slot| *slot)
    }

    /// Le propriétaire est-il parti, laissant la salle à qui la prend ?
    ///
    /// Sert au journal: une salle qui change de règle toute seule doit le dire,
    /// sinon personne ne comprend pourquoi quelqu'un a pu lancer un jeu.
    #[must_use]
    pub fn owner_away(&self) -> bool {
        let Some(boss) = self.owner.lock().ok().and_then(|held| *held) else {
            return false;
        };
        self.acted.lock().is_ok_and(|acted| {
            acted
                .get(boss.index())
                .copied()
                .flatten()
                .is_none_or(|when| when.elapsed() >= AWAY_AFTER)
        })
    }

    /// Cette place a-t-elle le droit de changer de jeu, maintenant ?
    ///
    /// La MÊME règle que celle qu'applique la socket de manette, appelée au même
    /// endroit: le plan de contrôle pose cette question avant de relayer « je
    /// change de jeu » aux autres pages. Sans elle il tranchait avec sa propre
    /// idée du propriétaire, qui ignore les absences, et refusait de prévenir
    /// les autres pour un lancement que le worker, lui, acceptait.
    #[must_use]
    pub fn may_decide(&self, seat: PlayerSlot) -> bool {
        pad::decides(&self.owner, &self.acted, seat)
    }

    /// Les attributions actuelles, lues sous un seul verrou. Un tiret signifie
    /// une place libre. Le salon y rattache ses noms, sans inventer l'occupation.
    #[must_use]
    pub fn seat_receipts(&self) -> [String; PORTS] {
        self.seats.lock().map_or_else(
            |_| std::array::from_fn(|_| "-".to_owned()),
            |held| held.map(|claim| claim.map_or_else(|| "-".to_owned(), crate::control::receipt)),
        )
    }

    /// Which seats someone holds right now.
    pub fn occupied_seats(&self) -> [bool; PORTS] {
        pad::occupancy(&self.seats)
    }

    /// Accepte les paramètres ensemble, seulement pour l'attribution qui décide.
    pub fn prepare_launch(
        &self,
        seat: PlayerSlot,
        claim: &str,
        choice: crate::control::PreparedLaunch,
    ) -> bool {
        // La clé se résout ICI, contre le catalogue que ce processus sert: la
        // position qui en sort désigne le jeu que la page a cliqué, même si la
        // liste a changé depuis que le salon l'a lue. Une position, l'ancienne
        // forme, passe telle quelle: c'est `remember_choice` qui la borne.
        let game = match &choice.game {
            crate::control::GameRef::Position(index) => Some(usize::from(*index)),
            crate::control::GameRef::Key(key) => position_of(&self.keys, key),
        };
        let Ok(seats) = self.seats.lock() else {
            return false;
        };
        // Le refus est NOMMÉ, et tracé.
        //
        // Ce bloc rendait `false` sans un mot. Le salon en déduit « Le worker
        // n'a pas accepté le lancement », la préparation reste ouverte, et rien
        // nulle part ne dit laquelle des cinq gardes a parlé. Le 13 septembre
        // 2026, distinguer ces cas a demandé de lire le code faute d'une seule
        // ligne ici, alors que la salle tournait sous les yeux.
        let refus = if seats[seat.index()].is_none_or(|held| crate::control::receipt(held) != claim)
        {
            Some("l'attribution de cette place n'est pas celle annoncée")
        } else if seats.map(|held| held.map_or_else(|| "-".to_owned(), crate::control::receipt))
            != choice.expected
        {
            Some("les quatre attributions ont changé depuis la vérification du salon")
        } else if !self.may_decide(seat) {
            Some("cette place n'a pas le droit de changer le jeu")
        } else if game.is_none() {
            Some("ce jeu n'est pas dans la bibliothèque de cette salle")
        // Le code d'emplacement est un `SaveChoice` depuis le 8 décembre 2026:
        // un code inconnu ne s'écrit plus, et la garde `save > 2` d'ici, qui
        // était restée à `> 1` en septembre quand tout le reste du chemin
        // acceptait le personnel, a disparu dans le type. Reste ce que le type
        // ne peut pas dire, parce que la personne voyage à part: un numéro de
        // 2 à 99 sans personne n'a pas de dossier.
        } else if choice.save.needs_person() && choice.person.is_empty() {
            Some("un numéro de sauvegarde sans personne")
        } else if choice.save == nel3ab_protocol::SaveChoice::Unlocked
            && !game.is_some_and(|index| self.unlocked_save_available(index))
        {
            Some("aucun import tout débloqué disponible pour ce jeu")
        } else if choice.pads.iter().any(|code| *code > 4) {
            Some("un appareil demandé n'existe pas")
        } else {
            None
        };
        if let Some(pourquoi) = refus {
            tracing::warn!(
                seat = seat.get(),
                save = %choice.save,
                reason = pourquoi,
                "lancement refusé"
            );
            return false;
        }
        let Ok(mut pending) = self.prepared.lock() else {
            return false;
        };
        if pending.is_some() || self.stop_requested() {
            tracing::warn!(
                seat = seat.get(),
                "lancement refusé: un lancement est déjà accepté, ou la salle se ferme"
            );
            return false;
        }
        let Some(game) = game else {
            return false;
        };
        *pending = Some((game, choice));
        true
    }

    /// Le chef est authentifié par le salon, y compris quand il regarde sans
    /// manette. Cet ordre ne traverse que le port privé. Refuse une occupation
    /// différente de celle que le salon a vérifiée, ou un lancement déjà accepté.
    pub fn request_stop(&self, expected: &[String; PORTS]) -> bool {
        let Ok(seats) = self.seats.lock() else {
            return false;
        };
        if seats.map(|held| held.map_or_else(|| "-".to_owned(), crate::control::receipt))
            != *expected
        {
            return false;
        }
        drop(seats);
        self.close_now()
    }

    /// Ferme la salle sans reçus: cette fois personne ne l'a demandé.
    ///
    /// C'est la règle d'inactivité qui l'ordonne, une demi-heure après le
    /// dernier geste. Exiger les reçus ici n'aurait aucun sens: ils prouvent
    /// que le demandeur voit la même salle que nous, et il n'y a pas de
    /// demandeur. Les deux autres gardes, elles, gardent tout leur sens.
    pub fn close_idle(&self) -> bool {
        if !self.close_now() {
            return false;
        }
        self.room_closing
            .store(true, std::sync::atomic::Ordering::Relaxed);
        true
    }

    /// Annonce aux pages dans combien de minutes la salle ferme.
    ///
    /// Zéro efface l'annonce, ce qui arrive dès qu'un geste repousse l'échéance.
    pub fn set_closing_in(&self, minutes: u8) {
        self.closing_in
            .store(minutes, std::sync::atomic::Ordering::Relaxed);
    }

    /// Ce que les pages entendent en ce moment.
    #[must_use]
    pub fn closing_in(&self) -> u8 {
        self.closing_in.load(std::sync::atomic::Ordering::Relaxed)
    }

    /// La salle se ferme-t-elle pour de bon ?
    ///
    /// Lu par le binaire au moment de sortir, pour rendre au service un code qui
    /// dit « ne me relance pas ». Faux pour un changement de jeu, qui sort aussi
    /// mais veut être relancé.
    #[must_use]
    pub fn room_closing(&self) -> bool {
        self.room_closing.load(std::sync::atomic::Ordering::Relaxed)
    }

    /// Le corps commun: on ne ferme pas une salle qui a du travail en route.
    fn close_now(&self) -> bool {
        let Ok(pending) = self.prepared.lock() else {
            return false;
        };
        if pending.is_some() || self.wants_rom.lock().is_ok_and(|wanted| wanted.is_some()) {
            return false;
        }
        self.closing
            .store(true, std::sync::atomic::Ordering::Relaxed);
        true
    }

    /// Le dernier geste d'un joueur, toutes places confondues.
    ///
    /// La règle d'inactivité lit ceci et rien d'autre: un onglet resté ouvert
    /// compte comme un spectateur alors qu'il n'a touché à rien. Chaque case est
    /// estampillée par la socket de manette sur une trame NON NEUTRE.
    #[must_use]
    pub fn last_action(&self) -> Option<Instant> {
        self.acted.lock().ok()?.iter().flatten().copied().max()
    }

    /// Annule un arrêt dont le choix persistant n’a pas pu être écrit.
    pub fn cancel_stop(&self) {
        self.closing
            .store(false, std::sync::atomic::Ordering::Relaxed);
    }

    /// Reste vrai jusqu'à la sortie : la sieste doit réveiller Dolphin avant
    /// que le fil des images puisse le fermer et vider sa carte mémoire.
    #[must_use]
    pub fn stop_requested(&self) -> bool {
        self.closing.load(std::sync::atomic::Ordering::Relaxed)
    }

    /// Consomme un lancement collectif sans relire des choix globaux mutables.
    ///
    /// Rend aussi la position de son jeu dans la bibliothèque de ce processus,
    /// résolue quand le lancement a été accepté.
    pub fn take_prepared_launch(&self) -> Option<(usize, crate::control::PreparedLaunch)> {
        self.prepared.lock().ok()?.take()
    }

    /// Les appareils que le worker a réellement branchés, annoncés aux arrivants.
    pub fn set_devices(&self, devices: [u8; PORTS]) {
        if let Ok(mut current) = self.devices.lock() {
            *current = devices;
        }
    }

    /// La manette voulue pour le prochain jeu.
    ///
    /// Ne se consomme pas, comme la sauvegarde: la salle garde le dernier choix
    /// jusqu'à ce que quelqu'un en fasse un autre.
    #[must_use]
    pub fn pad_wanted(&self) -> u8 {
        self.wants_pad.lock().map_or(0, |kind| *kind)
    }

    /// L'état de chaque spectateur du grand format, un par un.
    ///
    /// # Pourquoi un par un et pas un total
    ///
    /// Les mesures de cette salle étaient toutes des sommes. Un total dit « la
    /// salle va bien » tant que la MOYENNE va bien, ce qui est exactement faux
    /// quand une personne sur deux souffre. Le 2026-09-04 quelqu'un a rapporté
    /// un ami qui ramait pendant que le journal affichait zéro image jetée:
    /// c'était vrai, et ça ne parlait pas de lui.
    ///
    /// Rendu brut, sans jugement: c'est le binaire qui décide ce qui mérite une
    /// ligne de journal, parce que c'est lui qui connaît la cadence.
    #[must_use]
    pub fn viewer_health(&self) -> Vec<stream::ViewerHealth> {
        health_of(&self.viewers)
    }

    /// La même chose pour le demi-format.
    #[must_use]
    pub fn half_viewer_health(&self) -> Vec<stream::ViewerHealth> {
        health_of(&self.half_viewers)
    }

    /// Par spectateur des deux flux, l'attente en file et la durée d'écriture
    /// depuis le dernier appel, chacun avec le nom de son flux.
    ///
    /// Se CONSOMME: chaque appel ouvre une fenêtre neuve, comme les autres
    /// relevés de dix secondes.
    #[must_use]
    pub fn take_writes(&self) -> Vec<(&'static str, stream::ViewerWrites)> {
        let of = |viewers: &Viewers, name: &'static str| {
            viewers.lock().map_or_else(
                |_| Vec::new(),
                |held| {
                    held.iter()
                        .map(|one| (name, one.take_writes()))
                        .collect::<Vec<_>>()
                },
            )
        };
        let mut all = of(&self.viewers, "plein");
        all.extend(of(&self.half_viewers, "demi"));
        all
    }

    /// Ce que des places ont demandé de brancher depuis la dernière fois.
    ///
    /// Se CONSOMME, contrairement à `pad_wanted`: une demande d'extension est
    /// appliquée une fois, et ce qui est branché vit ensuite chez le worker.
    /// La garder ici en ferait une seconde source de vérité, qui finirait par
    /// ne plus dire la même chose que la première.
    #[must_use]
    pub fn take_extension_requests(&self) -> Vec<(PlayerSlot, u8)> {
        let Ok(mut wanted) = self.wants_extension.lock() else {
            return Vec::new();
        };
        let mut out = Vec::new();
        for (index, slot_wish) in wanted.iter_mut().enumerate() {
            if let Some(kind) = slot_wish.take() {
                // L'index vient d'un tableau de taille PORTS, donc la place
                // existe forcément; `filter_map` plutôt qu'un `unwrap` parce que
                // le worker n'a pas le droit de paniquer.
                if let Some(seat) = u8::try_from(index + 1)
                    .ok()
                    .and_then(|raw| PlayerSlot::new(raw).ok())
                {
                    out.push((seat, kind));
                }
            }
        }
        out
    }

    /// Which game a player asked to boot, if one did since this was last asked.
    ///
    /// Reading it clears it: the caller acts on a wish exactly once, and acting
    /// on it means ending this session.
    #[must_use]
    pub fn take_rom_request(&self) -> Option<usize> {
        self.wants_rom.lock().ok()?.take()
    }

    /// Whether a viewer asked for a key frame since this was last asked.
    ///
    /// Reading it clears it: one key frame answers everybody who asked while it
    /// was being made.
    #[must_use]
    pub fn take_key_frame_request(&self) -> bool {
        self.wants_key
            .swap(false, std::sync::atomic::Ordering::Relaxed)
    }

    /// Whether somebody joined since this was last asked.
    ///
    /// Reading it clears it, so the caller gets the event exactly once — a
    /// viewer who joined is owed one key frame, not one per frame thereafter.
    #[must_use]
    pub fn take_joined(&self) -> bool {
        self.joined
            .swap(false, std::sync::atomic::Ordering::Relaxed)
    }

    /// Whether any browser is taking the video stream.
    #[must_use]
    pub fn is_watched(&self) -> bool {
        self.watchers() > 0
    }

    /// Takes the newest pad state for each port, and clears it.
    ///
    /// At most one per port by construction, so the caller has nothing to
    /// coalesce. Clearing means a port whose client went quiet reports nothing
    /// rather than the same state forever — which matters, because "nothing new"
    /// and "still held" are different facts and only the emulator should decide
    /// what the second one means.
    #[must_use]
    pub fn drain_input(&self) -> Vec<InputFrame> {
        let Ok(mut slots) = self.incoming.lock() else {
            return Vec::new();
        };
        slots
            .iter_mut()
            .filter_map(Option::take)
            .filter_map(|unread| unread.latest.dolphin())
            .collect()
    }

    /// Blocks until a pad frame arrives, then takes the newest state per port.
    ///
    /// Returns empty on timeout, which is the normal case: a player holding
    /// still sends nothing new. The timeout exists so a caller can notice its
    /// own shutdown rather than sleeping forever.
    ///
    /// # Errors
    /// Never — a poisoned lock returns empty rather than propagating, because a
    /// dropped pad frame is recoverable and a dead input thread is not.
    #[must_use]
    pub fn wait_input(&self, timeout: Duration) -> Vec<InputFrame> {
        self.wait_controller_input(timeout)
            .into_iter()
            .filter_map(ControllerFrame::dolphin)
            .collect()
    }

    /// Receive the newest state per seat using the room's chosen input format.
    #[must_use]
    pub fn wait_controller_input(&self, timeout: Duration) -> Vec<ControllerFrame> {
        self.wait_unread(timeout)
            .into_iter()
            .map(|unread| unread.latest)
            .collect()
    }

    /// Like [`Self::wait_controller_input`], with the buttons each seat
    /// pressed and released since the last take. See [`Unread`].
    #[must_use]
    pub fn wait_unread(&self, timeout: Duration) -> Vec<Unread> {
        let Ok(slots) = self.incoming.lock() else {
            return Vec::new();
        };
        let Ok((mut slots, _)) = self
            .arrived
            .wait_timeout_while(slots, timeout, |slots| slots.iter().all(Option::is_none))
        else {
            return Vec::new();
        };
        slots.iter_mut().filter_map(Option::take).collect()
    }

    /// Par place, les écarts entre ses trames depuis le dernier appel.
    ///
    /// Se CONSOMME, comme les autres relevés de dix secondes.
    #[must_use]
    pub fn take_pad_arrivals(&self) -> [PadArrivals; PORTS] {
        self.arrivals.lock().map_or_else(
            |_| [PadArrivals::default(); PORTS],
            |mut held| held.each_mut().map(pad::Arrivals::take),
        )
    }

    /// How many pad frames have arrived in total.
    #[must_use]
    pub fn inputs_received(&self) -> u64 {
        // `Acquire`, against the `Release` of `apply_pad`: a frame counted
        // here is already in its slot.
        self.received.load(std::sync::atomic::Ordering::Acquire)
    }

    /// How many frames a connected client was too slow to take.
    #[must_use]
    pub fn dropped(&self) -> u64 {
        self.dropped.load(std::sync::atomic::Ordering::Relaxed)
    }

    /// Dit qu'une manette doit vibrer, et à quelle force.
    ///
    /// Écrit dans un emplacement plutôt qu'envoyé: le fil qui sert cette manette
    /// se réveille déjà soixante fois par seconde sur les trames qui montent, et
    /// il verra le changement au passage. Pas de canal, pas de diffusion, comme
    /// pour la salle.
    pub fn rumble(&self, port: PlayerSlot, level: u8) {
        if let Ok(mut held) = self.rumbles.lock()
            && let Some(slot) = held.get_mut(port.index())
        {
            *slot = level;
        }
    }

    /// Combien d'images le flux RÉDUIT a dû jeter faute de place.
    #[must_use]
    pub fn half_dropped(&self) -> u64 {
        self.half_dropped.load(std::sync::atomic::Ordering::Relaxed)
    }

    /// Combien de morceaux de son un auditeur trop lent n'a pas pu prendre.
    #[must_use]
    pub fn sound_refused(&self) -> u64 {
        self.sound_refused
            .load(std::sync::atomic::Ordering::Relaxed)
    }
}

/// What the connection threads share with the server.
#[derive(Clone)]
struct Shared {
    save_catalogue: SaveCatalogue,
    /// Les jalons de ce démarrage, que la route `/roms` ajoute au catalogue.
    jalons: Arc<jalons::Jalons>,
    /// Les dernières secondes, gardées pour qu'on puisse les revoir.
    ///
    /// Nourri par [`BrowserServer::send`], donc par le flux GRAND format et lui
    /// seul: un clip doit montrer ce qu'on regardait, pas la version réduite
    /// que quelqu'un d'autre a choisie pour sa liaison.
    clips: Arc<Mutex<crate::clip::Clips>>,
    viewers: Viewers,
    listeners: Viewers,
    inputs: Pads,
    /// Voir le champ du même nom sur [`BrowserServer`].
    arrivals: Arrivals,
    input_kind: InputKind,
    /// Quand chaque place a touché à quelque chose. Voir `decides`.
    acted: Acted,
    arrived: Arc<Condvar>,
    received: Arc<std::sync::atomic::AtomicU64>,
    joined: Arc<std::sync::atomic::AtomicBool>,
    wants_key: Arc<std::sync::atomic::AtomicBool>,
    /// When a key frame was last granted to anybody. See [`ask_for_key_frame`].
    granted_key: Arc<Mutex<Instant>>,
    seats: Seats,
    mics: Mics,
    devices: Arc<Mutex<[u8; PORTS]>>,
    rumbles: Rumbles,
    players: PlayerSlot,
    wants_rom: Arc<Mutex<Option<usize>>>,
    /// Dans combien de minutes la salle ferme. Voir `BrowserServer::closing_in`.
    closing_in: Arc<std::sync::atomic::AtomicU8>,
    /// L'emplacement de sauvegarde voulu pour le prochain jeu.
    wants_save: Arc<Mutex<u8>>,
    /// La manette voulue pour le prochain jeu. Voir `Command::ChoosePad`.
    wants_pad: Arc<Mutex<u8>>,
    /// Ce que chaque place veut au bout de sa Wiimote, maintenant. La place
    /// vient de la SOCKET qui écrit ici, jamais du message.
    wants_extension: Arc<Mutex<[Option<u8>; PORTS]>>,
    /// The room's library, already rendered as JSON.
    ///
    /// Rendered by the worker rather than here: what a game is called and where
    /// it lives is the emulator's business, and the transport's job is to hand
    /// bytes to a browser without an opinion about them.
    catalogue: Catalogue,
    /// Les clés de ce catalogue, pour résoudre `{"jeu":"<clé>"}`. Voir [`Keys`].
    keys: Keys,
    /// Le second flux: ses spectateurs, et ce qu'ils demandent. Voir le champ
    /// du même nom sur [`BrowserServer`] pour pourquoi rien n'est partagé.
    half_viewers: Viewers,
    half_joined: Arc<std::sync::atomic::AtomicBool>,
    half_wants_key: Arc<std::sync::atomic::AtomicBool>,
    /// Ce que la salle sait produire, vu par la porte. Voir `BrowserServer`.
    half_ready: Arc<std::sync::atomic::AtomicU8>,
    half_granted_key: Arc<Mutex<Instant>>,
    /// One picture per game, in library order, for whichever games have one.
    ///
    /// Bytes, not a type: this crate does not know what a banner is, where it
    /// came from or how it was encoded, and it does not need to. The same rule
    /// as the catalogue above, applied to something that is not text.
    art: Arc<[Option<Arc<[u8]>>]>,
    /// La place qui a le droit de changer de jeu, dite par le plan de contrôle
    /// sur un port que le proxy ne relaie pas. Voir [`crate::control`].
    owner: crate::control::OwnerSeat,
}

/// How often a viewer's request for a key frame is honoured.
///
/// One byte, from anybody who can open the video socket, makes the encoder
/// produce a key frame — which is five or six times the size of an ordinary one
/// and goes to EVERY viewer. Unlimited, that is an amplifier: measured on this
/// machine, a single client sending that byte every two milliseconds inflated
/// the average picture from 40.3 to 56.3 KiB for everybody, on a busy scene
/// where the ratio is at its smallest.
///
/// Half a second is far more often than any legitimate need — a page asks when
/// its decoder died or when it came back from being hidden — and bounds the
/// amplification at two key frames a second whatever anybody sends.
const KEY_FRAME_EVERY: Duration = Duration::from_millis(500);

/// How many connections may be in flight at once.
const MAX_CONNECTIONS: usize = 64;

/// What a browser is allowed to send us, and how much room we keep for it.
///
/// Everything a page sends is tiny: thirteen bytes of pad state, one byte to ask
/// for a key frame. Tungstenite's defaults are sized for the general case — 64
/// MiB per message, 16 MiB per frame, and a 128 KiB read buffer allocated for
/// every connection whether it is used or not. Nobody here needs any of that,
/// and an unauthenticated stranger who can open a socket should not be able to
/// make us hold megabytes for them.
///
/// The write side keeps its default buffer, because a picture legitimately
/// reaches a hundred kilobytes, but gains a ceiling: a viewer whose socket has
/// stopped draining must not be able to grow that buffer without bound.
fn socket_limits() -> tungstenite::protocol::WebSocketConfig {
    tungstenite::protocol::WebSocketConfig::default()
        .read_buffer_size(4 * 1024)
        .max_message_size(Some(4 * 1024))
        .max_frame_size(Some(4 * 1024))
        .max_write_buffer_size(4 * 1024 * 1024)
}

/// Serves pages and hands WebSocket connections to their own threads.
fn accept_loop(listener: &TcpListener, page: &'static str, shared: &Shared) {
    let mut sockets: Vec<JoinHandle<()>> = Vec::new();
    for stream in listener.incoming() {
        let Ok(stream) = stream else { continue };
        // Handed to a thread BEFORE it is classified, because classifying reads
        // from the socket and reading can wait. It used to happen here, on this
        // thread, and a connection that opened and said nothing held the whole
        // room for five seconds. Measured: three silent sockets delayed a page
        // by 15.7 s, and no traffic was needed beyond opening them. Browsers do
        // this by accident with speculative connections.
        // Reaped first, so the count below is of connections still alive rather
        // than of threads that finished long ago. Reaped rather than joined: a
        // client can stay for a whole session, and waiting on one would stop the
        // loop accepting the next.
        sockets.retain(|handle| !handle.is_finished());
        if sockets.len() >= MAX_CONNECTIONS {
            // Moving classification off this thread means a thread per
            // connection, and a thread per connection is something a stranger
            // can ask for by opening sockets. Four players hold twelve; sixty-four
            // leaves room for every reconnection storm this has ever produced and
            // still bounds what anybody can make us allocate.
            tracing::warn!(
                open = sockets.len(),
                "too many connections at once, refusing this one"
            );
            drop(stream);
            continue;
        }
        let shared = shared.clone();
        sockets.push(std::thread::spawn(move || {
            serve_connection(stream, page, &shared);
        }));
    }
}

/// Emballe les dernières secondes et les rend, ou dit pourquoi il n'y en a pas.
///
/// Sur le fil de cette connexion, donc jamais sur celui des images: emballer
/// prend le temps que ffmpeg prend, et une partie ne doit pas hoqueter parce que
/// quelqu'un a cliqué.
///
/// Trois refus, et ils ne disent pas la même chose. **429** avec le temps qui
/// reste: le précédent est trop récent, et le nombre est ce qui permet au bouton
/// de compter à rebours honnêtement plutôt que de deviner. **409**: la salle
/// vient de démarrer et n'a pas encore quarante-cinq secondes derrière une
/// image-clé. **500**: l'emballage a échoué, et le message dit lequel des trois
/// cas.
fn serve_clip(mut stream: TcpStream, shared: &Shared) {
    // La requête est LUE avant qu'on réponde, comme les autres routes de ce
    // serveur le font déjà.
    //
    // `classify` ne fait que regarder: elle appelle `peek`, donc les octets de
    // la requête restent dans la file de réception. Fermer une socket qui en
    // contient encore fait envoyer un RST au noyau plutôt qu'un FIN, et le
    // client perd alors tout ce qu'il avait déjà reçu. Sur un clip, ça donne
    // « Failed to fetch » côté navigateur pendant que le worker écrit dans son
    // journal « un clip est parti », ce qui est le pire des deux mondes.
    // Retrouvé le 30 août 2026, en local, sur un clip de 1,2 Mo.
    if head::consume(&mut stream).is_err() {
        return;
    }

    let Ok(mut ring) = shared.clips.lock() else {
        serve_refusal(stream, 500, 0, "la salle n'a pas pu lire son anneau");
        return;
    };
    let taken = ring.take(Instant::now());
    // Le verrou est rendu AVANT d'emballer: ffmpeg prend une seconde, et le
    // garder pendant ce temps arrêterait la boucle d'images, qui range chaque
    // image dans le même anneau.
    drop(ring);
    let cut = match taken {
        Err(crate::clip::TooSoon { wait }) => {
            let seconds = wait.as_secs() + u64::from(wait.subsec_millis() > 0);
            serve_refusal(
                stream,
                429,
                seconds,
                "deux clips ne peuvent pas se suivre d'aussi près",
            );
            return;
        }
        Ok(None) => {
            serve_refusal(
                stream,
                409,
                0,
                "la salle n'a pas encore quarante-cinq secondes de jeu derrière une image-clé",
            );
            return;
        }
        Ok(Some(cut)) => cut,
    };

    let covers = cut.covers.as_secs();
    let fps = cut.fps();
    match crate::clip::to_mp4(&cut) {
        Ok(mp4) => {
            tracing::info!(
                seconds = covers,
                frames = cut.frames,
                fps,
                bytes = mp4.len(),
                "un clip est parti"
            );
            serve_mp4(stream, &mp4, covers);
        }
        Err(error) => {
            tracing::warn!(%error, "le clip n'a pas pu être emballé");
            serve_refusal(stream, 500, 0, &error.to_string());
        }
    }
}

/// Le fichier, nommé pour qu'on sache ce qu'on partage sans l'ouvrir.
fn serve_mp4(mut stream: TcpStream, mp4: &[u8], covers: u64) {
    let head = format!(
        "HTTP/1.1 200 OK\r\nContent-Type: video/mp4\r\nContent-Length: {}\r\n\
         Content-Disposition: attachment; filename=\"nel3ab-{covers}s.mp4\"\r\n\
         Cache-Control: no-store\r\n{HARDENING}Connection: close\r\n\r\n",
        mp4.len()
    );
    // L'écriture est SURVEILLÉE, contrairement au reste des réponses de ce
    // serveur. Un clip fait des dizaines de mégaoctets là où une page en fait
    // moins d'un, donc c'est la seule réponse qui puisse s'arrêter au milieu:
    // le navigateur voit alors un corps tronqué et dit « Failed to fetch »,
    // c'est-à-dire rien. Repéré le 30 août 2026 sur un clip de 18,7 Mo, où le
    // worker annonçait « un clip est parti » pendant que la page n'avait rien.
    let sent = stream
        .write_all(head.as_bytes())
        .and_then(|()| stream.write_all(mp4))
        .and_then(|()| stream.flush());
    if let Err(error) = sent {
        tracing::warn!(%error, bytes = mp4.len(), "le clip n'a pas pu être livré en entier");
    }
}

/// Un refus, avec de quoi l'afficher en français plutôt qu'en code.
fn serve_refusal(mut stream: TcpStream, code: u16, wait: u64, why: &str) {
    let reason = match code {
        429 => "Too Many Requests",
        409 => "Conflict",
        _ => "Internal Server Error",
    };
    // Le corps porte le message, l'en-tête porte l'attente: `Retry-After` est ce
    // qu'un client générique sait lire, et le message est ce qu'une personne
    // sait lire.
    let body = format!("{{\"attendre\":{wait},\"pourquoi\":\"{why}\"}}");
    let retry = if wait > 0 {
        format!("Retry-After: {wait}\r\n")
    } else {
        String::new()
    };
    let head = format!(
        "HTTP/1.1 {code} {reason}\r\nContent-Type: application/json; charset=utf-8\r\n\
         Content-Length: {}\r\n{retry}Cache-Control: no-store\r\n{HARDENING}\
         Connection: close\r\n\r\n",
        body.len()
    );
    let _ = stream.write_all(head.as_bytes());
    let _ = stream.write_all(body.as_bytes());
    let _ = stream.flush();
}

/// Works out what one connection wants, then serves it. Runs on its own thread.
fn serve_connection(stream: TcpStream, page: &'static str, shared: &Shared) {
    match classify(&stream) {
        Some(Route::Video { half: false }) => video_thread(
            stream,
            &shared.viewers,
            &shared.joined,
            &shared.wants_key,
            &shared.granted_key,
        ),
        // Refuser franchement plutôt que d'accepter et ne rien envoyer. Une
        // socket acceptée qui ne porte jamais d'image donne un écran noir que
        // rien n'explique, et que ni le rechargement ni le vidage du cache ne
        // réparent, puisque le choix du format vit dans le navigateur.
        Some(Route::Video { half: true })
            if shared.half_ready.load(std::sync::atomic::Ordering::Relaxed) == HALF_NO =>
        {
            serve_missing(stream);
        }
        Some(Route::Video { half: true }) => video_thread(
            stream,
            &shared.half_viewers,
            &shared.half_joined,
            &shared.half_wants_key,
            &shared.half_granted_key,
        ),
        Some(Route::Sound) => sound_thread(stream, &shared.listeners),
        Some(Route::Mic { receipt }) => mic_thread(stream, shared, receipt.as_deref()),
        Some(Route::Input {
            take,
            identity,
            prefer,
            expected,
        }) => input_thread(stream, shared, take, identity, prefer, expected.as_deref()),
        Some(Route::Roms) => {
            let catalogue = shared.catalogue.lock().ok().map(|held| Arc::clone(&held));
            if let Some(catalogue) = catalogue {
                let avec_jalons = shared.jalons.dans(&catalogue);
                serve_body(
                    stream,
                    avec_jalons.as_deref().unwrap_or(&catalogue),
                    "application/json",
                );
            } else {
                serve_unready(stream);
            }
        }
        Some(Route::Saves) => serve_body(
            stream,
            &serde_json::json!(read_save_catalogue(&shared.save_catalogue)).to_string(),
            "application/json",
        ),
        Some(Route::Formats) => {
            match shared.half_ready.load(std::sync::atomic::Ordering::Relaxed) {
                HALF_YES => serve_body(stream, "{\"half\":true}", "application/json"),
                HALF_NO => serve_body(stream, "{\"half\":false}", "application/json"),
                // Pas encore su. Un 503 plutôt qu'un « non » prudent: répondre non
                // ferait basculer en plein format une page arrivée pendant la
                // seconde où l'émulateur n'a pas encore annoncé sa taille, et elle
                // y resterait sans que personne ne l'ait demandé.
                _ => serve_unready(stream),
            }
        }
        Some(Route::Clip) => serve_clip(stream, shared),
        Some(Route::Art(index)) => match shared.art.get(index).and_then(Option::as_ref) {
            Some(png) => serve_bytes(stream, png, "image/png"),
            None => serve_missing(stream),
        },
        Some(Route::Page { packing }) => serve_page(stream, page, packing),
        Some(Route::SansEntrer { location }) => serve_see_other(stream, &location),
        None => {}
    }
}

/// Les en-têtes qui ne dépendent pas de la page.
///
/// `style-src` garde `'unsafe-inline'`, et ce n'est pas un oubli: les styles de
/// React sont des ATTRIBUTS `style` posés sur des éléments, que les empreintes
/// ne couvrent pas. Prétendre le contraire serait la seule chose pire qu'une
/// règle faible: une règle faible qu'on croit forte.
const HARDENING: &str = concat!(
    "X-Content-Type-Options: nosniff\r\n",
    "Referrer-Policy: no-referrer\r\n",
);

impl Packing {
    /// Ce que ce client accepte, lu sur son en-tête plutôt que dans sa requête
    /// entière.
    ///
    /// La version d'avant cherchait « gzip » n'importe où dans le texte de la
    /// requête, donc un chemin ou un agent qui contenait ces quatre lettres
    /// suffisait à déclencher une compression que personne n'avait demandée.
    /// Personne ne l'a jamais remarqué parce que tous les navigateurs
    /// l'acceptent; ça restait une lecture qui devine.
    ///
    /// Brotli d'abord quand les deux sont offerts: c'est le plus petit, et tout
    /// navigateur qui connaît brotli connaît gzip.
    fn wanted(text: &str) -> Self {
        let Some(line) = text
            .lines()
            .find_map(|line| line.strip_prefix("accept-encoding:"))
        else {
            return Self::Raw;
        };
        let offered: Vec<&str> = line
            .split(',')
            .map(|token| token.split(';').next().unwrap_or("").trim())
            .collect();
        if offered.contains(&"br") {
            Self::Brotli
        } else if offered.contains(&"gzip") {
            Self::Gzip
        } else {
            Self::Raw
        }
    }

    /// Le nom que l'en-tête de réponse porte, ou rien pour une page brute.
    const fn header(self) -> &'static str {
        match self {
            Self::Raw => "",
            Self::Gzip => "Content-Encoding: gzip\r\n",
            Self::Brotli => "Content-Encoding: br\r\n",
        }
    }
}

#[cfg(test)]
#[allow(
    clippy::unwrap_used,
    clippy::expect_used,
    reason = "a panic IS the failure signal in a test"
)]
mod tests {
    use std::io::{Read as _, Write as _};
    use std::sync::mpsc::sync_channel;

    use nel3ab_protocol::{Command, Echo};

    use super::harness::*;
    use super::*;

    #[test]
    fn the_save_catalogue_is_read_again_and_unrelated_routes_stay_pages() {
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            r#"{"current":1,"roms":[{"name":"A"},{"name":"B"}]}"#.into(),
            no_art(),
            four(),
            &nobody(),
        )
        .unwrap();
        let ask = |path: &str| {
            let mut stream = TcpStream::connect(server.address()).unwrap();
            stream
                .write_all(format!("GET {path} HTTP/1.1\r\nHost: x\r\n\r\n").as_bytes())
                .unwrap();
            stream
                .set_read_timeout(Some(Duration::from_secs(2)))
                .unwrap();
            let mut response = String::new();
            stream.read_to_string(&mut response).unwrap();
            response
        };
        assert!(ask("/saves").ends_with("[]"));
        let present = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let read = Arc::clone(&present);
        assert!(server.set_save_catalogue(move || vec![
            false,
            read.load(std::sync::atomic::Ordering::Relaxed)
        ]));
        assert!(ask("/saves").ends_with("[false,false]"));
        present.store(true, std::sync::atomic::Ordering::Relaxed);
        let response = ask("/saves");
        assert!(response.contains("application/json"));
        assert!(response.contains("Cache-Control: no-store"));
        assert!(response.ends_with("[false,true]"));
        assert!(server.unlocked_save_available(1));
        assert!(!server.unlocked_save_available(0));
        assert!(!server.unlocked_save_available(2));
        present.store(false, std::sync::atomic::Ordering::Relaxed);
        assert!(!server.unlocked_save_available(1));
        assert!(ask("/saves").ends_with("[false,false]"));
        assert!(ask("/saves-other").contains("text/html"));
        let before = ask("/roms");
        let before: serde_json::Value =
            serde_json::from_str(before.split_once("\r\n\r\n").unwrap().1).unwrap();
        assert_eq!(before["current"], 1);
        assert!(server.mark_idle());
        let after = ask("/roms");
        let after: serde_json::Value =
            serde_json::from_str(after.split_once("\r\n\r\n").unwrap().1).unwrap();
        assert!(after["current"].is_null());
        assert_eq!(after["roms"], before["roms"]);
        // Les jalons passent la mise au repos: ils sont ajoutés au moment de
        // servir, pas écrits dans le catalogue que `mark_idle` réécrit.
        assert_eq!(after["depuis_ms"], before["depuis_ms"]);
    }

    /// D04: `/roms` dit quand ce worker a démarré, si son moteur est lancé, et
    /// quand la première image est partie, posée une seule fois.
    #[test]
    fn roms_carries_the_milestones_of_this_start() {
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            r#"{"current":0,"roms":[{"name":"A"}]}"#.into(),
            no_art(),
            four(),
            &nobody(),
        )
        .unwrap();
        let roms = || {
            let mut stream = TcpStream::connect(server.address()).unwrap();
            stream
                .write_all(b"GET /roms HTTP/1.1\r\nHost: x\r\n\r\n")
                .unwrap();
            let mut response = String::new();
            stream.read_to_string(&mut response).unwrap();
            serde_json::from_str::<serde_json::Value>(response.split_once("\r\n\r\n").unwrap().1)
                .unwrap()
        };
        let neuf = roms();
        assert!(neuf["depuis_ms"].as_u64().unwrap() > 1_700_000_000_000);
        assert!(neuf.get("moteur").is_none() && neuf.get("image_ms").is_none());
        assert_eq!(neuf["roms"][0]["name"], "A", "the library is unchanged");

        server.moteur_lance();
        let packet = Packet {
            captured_micros: 1,
            annex_b: &[0, 0, 0, 1, 0x65],
        };
        let _nobody_watches = server.send(&packet);
        let premiere = roms();
        std::thread::sleep(Duration::from_millis(5));
        let _again = server.send(&packet);
        let seconde = roms();

        assert_eq!(premiere["moteur"], "lance");
        assert!(premiere["image_ms"].as_u64().unwrap() >= neuf["depuis_ms"].as_u64().unwrap());
        assert_eq!(seconde["image_ms"], premiere["image_ms"]);
    }

    #[test]
    fn closing_wakes_the_room_and_refuses_a_stale_occupation() {
        let server = detached(Vec::new());
        let empty = server.seat_receipts();
        let mut stale = empty.clone();
        stale[0] = crate::control::receipt(1);
        assert!(!server.request_stop(&stale));
        assert!(!server.stop_requested());
        assert!(!server.rom_wanted());
        assert!(server.request_stop(&empty));
        assert!(server.stop_requested());
        assert!(server.rom_wanted());
        server.cancel_stop();
        assert!(!server.stop_requested());
        assert!(!server.rom_wanted());
        *server.wants_rom.lock().unwrap() = Some(0);
        assert!(!server.request_stop(&empty));
    }

    #[test]
    fn a_page_can_identify_its_exact_seat_assignment() {
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "test",
            "{}".into(),
            no_art(),
            four(),
            &nobody(),
        )
        .unwrap();
        let stream = std::net::TcpStream::connect(server.address()).unwrap();
        stream
            .set_read_timeout(Some(Duration::from_millis(500)))
            .unwrap();
        let (mut socket, _) = tungstenite::client(
            format!("ws://{}/input?identity=1", server.address()),
            stream,
        )
        .unwrap();
        assert!(matches!(
            socket.read().unwrap(),
            tungstenite::Message::Binary(_)
        ));
        assert_eq!(
            socket.read().unwrap(),
            tungstenite::Message::Text(format!("seat {}", server.seat_receipts()[0]).into())
        );
        socket.close(None).unwrap();
    }

    /// La règle d'inactivité lit le geste le plus récent, pas le premier venu.
    #[test]
    fn le_dernier_geste_est_le_plus_recent_des_quatre() {
        let server = detached(vec![]);
        assert_eq!(server.last_action(), None, "une salle neuve n'a rien vu");
        let base = Instant::now();
        let vieux = base.checked_sub(Duration::from_mins(10)).unwrap();
        server.acted.lock().unwrap()[2] = Some(vieux);
        assert_eq!(server.last_action(), Some(vieux));
        server.acted.lock().unwrap()[0] = Some(base);
        assert_eq!(
            server.last_action(),
            Some(base),
            "le plus ancien des deux gestes a été retenu"
        );
    }

    /// La fermeture pour inactivité n'a pas de demandeur, donc pas de reçus.
    #[test]
    fn la_fermeture_pour_inactivite_ne_demande_pas_de_recus() {
        let server = detached(vec![]);
        *server.seats.lock().unwrap() = [Some(11), None, None, None];
        assert!(!server.stop_requested());
        assert!(server.close_idle());
        assert!(server.stop_requested());
    }

    /// Ce que la salle annonce se lit et s'efface.
    #[test]
    fn la_salle_annonce_sa_fermeture_prochaine() {
        let server = detached(vec![]);
        assert_eq!(server.closing_in(), 0, "une salle neuve n'annonce rien");
        server.set_closing_in(5);
        assert_eq!(server.closing_in(), 5);
        server.set_closing_in(0);
        assert_eq!(server.closing_in(), 0, "un geste n'a pas effacé l'annonce");
    }

    /// Fermer pour inactivité ferme la SALLE, pas seulement le jeu.
    #[test]
    fn la_fermeture_pour_inactivite_ferme_la_salle() {
        let server = detached(vec![]);
        assert!(!server.room_closing());
        assert!(server.close_idle());
        assert!(server.room_closing(), "la salle se rouvrirait toute seule");
    }

    /// Le jumeau négatif, et c'est celui qui compte: fermer le JEU ne ferme pas
    /// la salle. Confondre les deux ferait disparaître une salle à chaque
    /// changement de jeu, puisque le worker sort pour être relancé dessus.
    #[test]
    fn fermer_le_jeu_ne_ferme_pas_la_salle() {
        let server = detached(vec![]);
        assert!(server.request_stop(&server.seat_receipts()));
        assert!(server.stop_requested(), "le jeu devait se fermer");
        assert!(
            !server.room_closing(),
            "un changement de jeu a fermé la salle"
        );
    }

    /// Le jumeau négatif: un lancement déjà accepté survit à l'inactivité.
    #[test]
    fn une_salle_qui_prepare_un_lancement_ne_ferme_pas_pour_inactivite() {
        let server = detached(vec![]);
        *server.prepared.lock().unwrap() = Some((
            2,
            crate::control::PreparedLaunch {
                game: crate::control::GameRef::Position(2),
                save: nel3ab_protocol::SaveChoice::Unlocked,
                pads: [0, 1, 3, 2],
                expected: server.seat_receipts(),
                person: String::new(),
            },
        ));
        assert!(!server.close_idle());
        assert!(!server.stop_requested());
    }

    /// Le second jumeau: un jeu demandé mais pas encore servi.
    #[test]
    fn une_salle_qui_attend_un_jeu_ne_ferme_pas_pour_inactivite() {
        let server = detached(vec![]);
        *server.wants_rom.lock().unwrap() = Some(3);
        assert!(!server.close_idle());
        assert!(!server.stop_requested());
    }

    #[test]
    fn preparing_requires_every_current_assignment_and_the_deciding_seat() {
        let server = detached(vec![]);
        *server.seats.lock().unwrap() = [Some(11), Some(12), None, None];
        let one = PlayerSlot::new(1).unwrap();
        *server.owner.lock().unwrap() = Some(one);
        server.acted.lock().unwrap()[0] = Some(Instant::now());
        let choice = crate::control::PreparedLaunch {
            game: crate::control::GameRef::Position(2),
            save: nel3ab_protocol::SaveChoice::Unlocked,
            pads: [0, 1, 3, 2],
            expected: server.seat_receipts(),
            person: String::new(),
        };
        assert!(!server.prepare_launch(
            PlayerSlot::new(2).unwrap(),
            &crate::control::receipt(12),
            choice.clone()
        ));
        assert!(!server.prepare_launch(one, &crate::control::receipt(10), choice.clone()));
        let mut stale = choice.clone();
        stale.expected[1] = crate::control::receipt(9);
        assert!(!server.prepare_launch(one, &crate::control::receipt(11), stale));
        assert!(server.take_prepared_launch().is_none());
        assert!(!server.prepare_launch(one, &crate::control::receipt(11), choice.clone()));
        assert!(server.set_save_catalogue(|| vec![false, false, true]));
        assert!(server.prepare_launch(one, &crate::control::receipt(11), choice.clone()));
        assert!(!server.prepare_launch(one, &crate::control::receipt(11), choice.clone()));
        assert!(server.rom_wanted());
        assert_eq!(server.take_prepared_launch(), Some((2, choice)));
        assert!(!server.rom_wanted());
    }

    /// Le TROISIÈME emplacement, celui de la personne qui lance.
    ///
    /// Toutes les autres gardes du chemin l'acceptent depuis le 12 septembre
    /// 2026: l'analyseur de la ligne de contrôle (`save > 2`), le plan de
    /// contrôle (deux fois `(0, 1, 2)`), [`Slot::from_code`], et `folder_for`,
    /// qui compose déjà `joueur-<clé>`. Celle-ci était restée à DEUX.
    ///
    /// Elle refusait donc en silence: le worker répondait `no`, le salon
    /// annonçait « Le worker n'a pas accepté le lancement », la préparation
    /// restait ouverte, et personne ne voyait d'écran de chargement. Mesuré le
    /// 13 septembre 2026 contre la vraie salle, après que la moitié salon du
    /// même défaut eut été corrigée: une garde plus loin sur le même chemin
    /// rendait la correction invisible.
    #[test]
    fn la_sauvegarde_personnelle_est_un_emplacement_comme_les_autres() {
        let server = detached(vec![]);
        *server.seats.lock().unwrap() = [Some(11), None, None, None];
        let one = PlayerSlot::new(1).unwrap();
        *server.owner.lock().unwrap() = Some(one);
        server.acted.lock().unwrap()[0] = Some(Instant::now());
        let personnelle = crate::control::PreparedLaunch {
            game: crate::control::GameRef::Position(2),
            save: nel3ab_protocol::SaveChoice::Resume(nel3ab_protocol::SaveNumber::FIRST),
            pads: [0, 0, 0, 0],
            expected: server.seat_receipts(),
            person: "souhib".to_owned(),
        };
        assert!(
            server.prepare_launch(one, &crate::control::receipt(11), personnelle.clone()),
            "« ta sauvegarde » refusée, alors que toutes les autres gardes l'acceptent"
        );
        assert_eq!(server.take_prepared_launch(), Some((2, personnelle)));

        // Le jumeau négatif d'avant, « un quatrième emplacement n'existe
        // pas », est le type `SaveChoice` lui-même depuis le 8 décembre 2026:
        // un code 3 ne s'y écrit pas (essayé dans le protocole).
    }

    /// Un numéro de 2 à 99 sans personne est refusé ici aussi, et pas
    /// seulement sur la ligne: une garde oubliée plus loin sur le chemin a
    /// refusé le code 2 en silence en septembre 2026. Le jumeau: le même
    /// numéro, avec une personne, passe.
    #[test]
    fn a_numbered_save_needs_a_person_here_too() {
        let server = detached(vec![]);
        *server.seats.lock().unwrap() = [Some(11), None, None, None];
        let one = PlayerSlot::new(1).unwrap();
        *server.owner.lock().unwrap() = Some(one);
        server.acted.lock().unwrap()[0] = Some(Instant::now());
        let third = nel3ab_protocol::SaveNumber::new(3).unwrap();
        let launch = |save, person: &str| crate::control::PreparedLaunch {
            game: crate::control::GameRef::Position(2),
            save,
            pads: [0, 0, 0, 0],
            expected: server.seat_receipts(),
            person: person.to_owned(),
        };
        for save in [
            nel3ab_protocol::SaveChoice::Resume(third),
            nel3ab_protocol::SaveChoice::New(third),
        ] {
            assert!(
                !server.prepare_launch(one, &crate::control::receipt(11), launch(save, "")),
                "{save} accepté sans personne"
            );
            assert!(server.take_prepared_launch().is_none());
            let named = launch(save, "ana@labo.invalid");
            assert!(
                server.prepare_launch(one, &crate::control::receipt(11), named.clone()),
                "{save} refusé avec sa personne"
            );
            assert_eq!(server.take_prepared_launch(), Some((2, named)));
        }
        // Le n°1 sans personne passe, comme avant les numéros.
        let first = launch(
            nel3ab_protocol::SaveChoice::New(nel3ab_protocol::SaveNumber::FIRST),
            "",
        );
        assert!(server.prepare_launch(one, &crate::control::receipt(11), first));
    }

    #[test]
    fn a_delayed_take_cannot_displace_a_new_occupant() {
        let seats = Arc::new(Mutex::new([None; PORTS]));
        let one = PlayerSlot::new(1).unwrap();
        let (_, original) = pad::take_seat(&seats, four(), Some(one), None, None).unwrap();
        let stale = "ancienne attribution";
        assert!(pad::take_seat(&seats, four(), Some(one), None, Some(stale)).is_none());
        assert_eq!(seats.lock().unwrap()[0], Some(original));
        let expected = crate::control::receipt(original);
        let (_, received) =
            pad::take_seat(&seats, four(), Some(one), None, Some(&expected)).unwrap();
        assert_eq!(seats.lock().unwrap()[0], Some(received));
        assert!(pad::take_seat(&seats, four(), Some(one), None, Some(&expected)).is_none());
        assert_eq!(seats.lock().unwrap()[0], Some(received));
    }

    #[test]
    fn reconnecting_in_reverse_order_keeps_ports_without_taking_them() {
        let seats = Arc::new(Mutex::new([None; PORTS]));
        let two = PlayerSlot::new(2).unwrap();
        let one = PlayerSlot::new(1).unwrap();
        assert_eq!(
            pad::take_seat(&seats, four(), None, Some(two), None)
                .unwrap()
                .0,
            two
        );
        let first_claim = seats.lock().unwrap()[1];
        assert!(pad::take_seat(&seats, four(), None, Some(two), None).is_none());
        assert_eq!(seats.lock().unwrap()[1], first_claim);
        assert_eq!(
            pad::take_seat(&seats, four(), None, Some(one), None)
                .unwrap()
                .0,
            one
        );
        assert_ne!(seats.lock().unwrap()[0], first_claim);
    }

    /// Une salle qui ne sait pas produire le demi-format le DIT, et lâche ceux
    /// qui l'attendaient.
    ///
    /// Le défaut du 30 août 2026: un jeu Wii donne un anneau de 1216x912, dont
    /// la moitié ne tombe pas sur un nombre entier de macroblocs de seize. Le
    /// petit encodeur n'ouvrait pas, la salle démarrait quand même — ce qui est
    /// le bon choix — mais elle acceptait quand même les spectateurs du petit
    /// flux. Ils recevaient zéro image en gardant le son, donc un écran noir que
    /// ni le rechargement ni le vidage du cache ne réparaient, puisque le choix
    /// du format vit dans le navigateur.
    #[test]
    fn a_room_without_the_small_stream_drops_those_waiting_for_it() {
        let (half, half_held) = sync_channel::<Queued>(OUTGOING_DEPTH);
        let server = detached(vec![]);
        server.half_viewers.lock().unwrap().push(Viewer::new(half));

        server.half_offered(false);

        assert_eq!(server.half_watchers(), 0, "le spectateur doit être lâché");
        assert!(
            !server.send_half(&frame()),
            "et plus rien ne part vers un flux qu'on ne produit pas"
        );
        drop(half_held);
    }

    /// Le jumeau: une salle QUI sait le produire ne lâche personne.
    ///
    /// Sans cette moitié, un `half_offered` qui viderait toujours la liste
    /// satisferait le test au-dessus et couperait le petit flux de tout le
    /// monde, sur tous les jeux.
    #[test]
    fn a_room_that_has_the_small_stream_keeps_its_viewers() {
        let (half, half_held) = sync_channel::<Queued>(OUTGOING_DEPTH);
        let server = detached(vec![]);
        server.half_viewers.lock().unwrap().push(Viewer::new(half));

        server.half_offered(true);

        assert_eq!(server.half_watchers(), 1, "le spectateur doit rester");
        assert!(server.send_half(&frame()), "et recevoir ses images");
        assert!(half_held.try_recv().is_ok());
    }

    /// Le propriétaire qui s'absente rend la salle, et c'est ce qui manquait.
    ///
    /// Le cas vécu le 31 août 2026: quelqu'un garde son onglet ouvert, ne touche
    /// plus à rien, et la soirée entière reste bloquée derrière lui — personne
    /// ne peut changer de jeu, et il n'y a aucun moyen de le lui retirer.
    #[test]
    fn an_owner_who_stops_playing_gives_the_room_back() {
        use std::time::{Duration, Instant};
        let owner: crate::control::OwnerSeat = Arc::new(Mutex::new(None));
        let acted: Acted = Arc::new(Mutex::new([None; PORTS]));
        let boss = PlayerSlot::new(2).unwrap();
        let other = PlayerSlot::new(1).unwrap();
        *owner.lock().unwrap() = Some(boss);
        acted.lock().unwrap()[boss.index()] = Some(Instant::now());

        assert!(
            pad::decides(&owner, &acted, boss),
            "il décide pendant qu'il joue"
        );
        assert!(
            !pad::decides(&owner, &acted, other),
            "et lui seul, tant qu'il joue"
        );

        // Trois minutes plus tard, sans avoir rien touché.
        acted.lock().unwrap()[boss.index()] =
            Instant::now().checked_sub(AWAY_AFTER + Duration::from_secs(1));

        assert!(
            pad::decides(&owner, &acted, other),
            "la salle revient à qui la prend"
        );
        assert!(
            pad::decides(&owner, &acted, boss),
            "et lui la reprend en touchant à quelque chose"
        );
    }

    /// Le jumeau: sans propriétaire déclaré, tout le monde décide.
    ///
    /// C'est la salle sans son plan de contrôle. Refuser tout ferait une salle où
    /// plus personne ne peut rien, ce qui est pire que le défaut qu'on corrige.
    #[test]
    fn a_room_with_nobody_in_charge_lets_everybody_decide() {
        let owner: crate::control::OwnerSeat = Arc::new(Mutex::new(None));
        let acted: Acted = Arc::new(Mutex::new([None; PORTS]));

        for raw in 1..=4 {
            assert!(pad::decides(&owner, &acted, PlayerSlot::new(raw).unwrap()));
        }
    }

    /// Et un propriétaire qui n'a JAMAIS rien touché ne bloque pas non plus.
    ///
    /// Le cas de la page ouverte sur une manette prise et jamais utilisée: sans
    /// cette ligne, « aucune activité connue » se lirait comme « activité à
    /// l'instant », et la salle resterait bloquée pour toujours.
    #[test]
    fn an_owner_who_never_touched_anything_blocks_nobody() {
        let owner: crate::control::OwnerSeat = Arc::new(Mutex::new(None));
        let acted: Acted = Arc::new(Mutex::new([None; PORTS]));
        *owner.lock().unwrap() = Some(PlayerSlot::new(2).unwrap());

        assert!(pad::decides(&owner, &acted, PlayerSlot::new(1).unwrap()));
    }

    /// Les deux flux ne se mélangent jamais.
    ///
    /// C'est l'invariant qui compte, parce que le rater ne donne pas une erreur:
    /// un décodeur qui reçoit une image d'une autre taille, référencée sur des
    /// images qu'il n'a pas, rend une bouillie ou rien du tout. Et ça
    /// n'arriverait qu'à celui qui vient de changer de format.
    #[test]
    fn a_frame_of_one_stream_never_reaches_a_viewer_of_the_other() {
        let (full, full_held) = sync_channel::<Queued>(OUTGOING_DEPTH);
        let (half, half_held) = sync_channel::<Queued>(OUTGOING_DEPTH);
        let server = detached(vec![full]);
        server.half_viewers.lock().unwrap().push(Viewer::new(half));

        assert!(server.send(&frame()));
        assert!(full_held.try_recv().is_ok(), "le grand format a reçu");
        assert!(
            half_held.try_recv().is_err(),
            "le demi-format a reçu une image du grand"
        );

        assert!(server.send_half(&frame()));
        assert!(half_held.try_recv().is_ok(), "le demi-format a reçu");
        assert!(
            full_held.try_recv().is_err(),
            "le grand format a reçu une image du petit"
        );

        assert_eq!(server.watchers(), 1);
        assert_eq!(server.half_watchers(), 1);
    }

    /// Et une demande d'image-clé ne traverse pas non plus.
    ///
    /// Le jumeau du dessus, sur l'autre canal. Une clé du grand format ne
    /// répare pas le petit: ce sont deux suites d'images sans rapport, et
    /// partager le drapeau donnerait au demandeur une clé qui ne lui sert à
    /// rien pendant que l'autre flux en fabrique une pour personne.
    #[test]
    fn a_key_frame_asked_for_on_one_stream_is_not_owed_on_the_other() {
        let (full, full_held) = sync_channel::<Queued>(OUTGOING_DEPTH);
        let server = detached(vec![full]);

        // La file du grand format déborde sur une image ordinaire, ce qui casse
        // sa chaîne et lui fait demander une clé.
        for _ in 0..=OUTGOING_DEPTH {
            let _ = server.send(&delta());
        }
        drop(full_held);

        assert!(server.take_key_frame_request(), "le grand en a demandé une");
        assert!(
            !server.take_half_key_frame_request(),
            "le demi-format n'a rien demandé"
        );
    }

    /// Routing a picture is not serving one.
    ///
    /// The table above proves `classify` picks the right route; it would go on
    /// passing if the arm that answers were deleted. This one asks a real server
    /// over a real socket, and reads the bytes back.
    #[test]
    fn a_picture_is_served_and_a_missing_one_is_a_refusal_not_a_page() {
        let art: Arc<[Option<Arc<[u8]>>]> = Arc::from(vec![Some(Arc::from(&b"PNG-ish"[..])), None]);
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            art,
            PlayerSlot::new(1).unwrap(),
            &nobody(),
        )
        .unwrap();

        let ask = |path: &str| {
            let mut stream = TcpStream::connect(server.address()).unwrap();
            stream
                .write_all(format!("GET {path} HTTP/1.1\r\nHost: x\r\n\r\n").as_bytes())
                .unwrap();
            stream.flush().unwrap();
            let mut answer = Vec::new();
            stream
                .set_read_timeout(Some(Duration::from_secs(2)))
                .unwrap();
            let _ = std::io::Read::read_to_end(&mut stream, &mut answer);
            String::from_utf8_lossy(&answer).into_owned()
        };

        let found = ask("/art/0.png");
        assert!(found.starts_with("HTTP/1.1 200"), "{found}");
        assert!(found.contains("image/png"), "{found}");
        assert!(found.ends_with("PNG-ish"), "{found}");

        // The twin. A game with no picture must say no, so an `<img>` fails at
        // once and the menu draws its own fallback. Answering with the page
        // would make the browser decode an HTML document before giving up.
        let missing = ask("/art/1.png");
        assert!(missing.starts_with("HTTP/1.1 404"), "{missing}");
        // And a position that is not in the library at all, which is the same
        // answer for a different reason.
        assert!(ask("/art/9.png").starts_with("HTTP/1.1 404"));
    }

    /// Une perte sur un flux ne doit pas se voir sur le compteur de l'autre.
    ///
    /// C'est la question qu'on pose à ce compteur et pas une autre: quelqu'un
    /// passe en format réduit précisément quand sa liaison va mal, et si ses
    /// pertes tombent dans le seau commun on ne peut plus dire si le worker a dû
    /// jeter des images vers LUI ou vers quelqu'un en pleine taille. Les deux
    /// moitiés comptent, donc le test remplit un flux et vérifie l'autre.
    #[test]
    fn a_stream_that_falls_behind_does_not_stain_the_other_stream() {
        let (full, _full_held) = sync_channel::<Queued>(OUTGOING_DEPTH);
        let (half, _half_held) = sync_channel::<Queued>(OUTGOING_DEPTH);
        let server = detached(vec![full]);
        server.half_viewers.lock().unwrap().push(Viewer::new(half));

        // Le demi-format déborde: sa file tient deux images, on en pousse
        // quatre sans que personne ne lise.
        for _ in 0..4 {
            let _sent = server.send_half(&frame());
        }

        assert!(
            server.half_dropped() > 0,
            "le flux réduit a débordé sans que rien ne le compte"
        );
        assert_eq!(
            server.dropped(),
            0,
            "la perte du flux réduit a été portée au compte du grand format"
        );
    }

    /// Le jumeau: dans l'autre sens.
    #[test]
    fn a_full_stream_that_falls_behind_does_not_stain_the_reduced_one() {
        let (full, _full_held) = sync_channel::<Queued>(OUTGOING_DEPTH);
        let (half, _half_held) = sync_channel::<Queued>(OUTGOING_DEPTH);
        let server = detached(vec![full]);
        server.half_viewers.lock().unwrap().push(Viewer::new(half));

        for _ in 0..4 {
            let _sent = server.send(&frame());
        }

        assert!(server.dropped() > 0, "le grand format a débordé sans trace");
        assert_eq!(
            server.half_dropped(),
            0,
            "la perte du grand format a été portée au compte du flux réduit"
        );
    }

    /// Le jumeau: un spectateur qui suit ne perd rien et ne voit jamais ce
    /// mécanisme. C'est la propriété qui compte pour tous les autres.
    #[test]
    fn a_viewer_that_keeps_up_receives_every_frame() {
        let (sender, held) = sync_channel::<Queued>(OUTGOING_DEPTH);
        let server = detached(vec![sender]);

        for _ in 0..20 {
            assert!(server.send(&delta()));
            assert!(held.recv().is_ok());
        }
        assert_eq!(server.dropped(), 0);
    }

    /// A watcher that falls behind loses frames rather than delaying the
    /// emulator — the chain keeps its own cadence whatever the network does.
    #[test]
    fn frames_are_dropped_rather_than_queued_when_the_client_is_behind() {
        let (sender, held) = sync_channel::<Queued>(OUTGOING_DEPTH);
        let server = detached(vec![sender]);

        for _ in 0..OUTGOING_DEPTH {
            assert!(server.send(&frame()), "the queue should accept its depth");
        }
        assert!(!server.send(&frame()), "a full queue must drop, not block");
        assert_eq!(server.dropped(), 1);

        // The negative twin: draining one makes room again, so the drop was
        // backpressure rather than a channel that had died.
        drop(held.recv().unwrap());
        assert!(server.send(&frame()));
        assert_eq!(
            server.dropped(),
            1,
            "an accepted frame must not count as dropped"
        );
    }

    /// The reason the single-viewer design had to go. One viewer that stops
    /// reading must cost only itself: two attempts at "one at a time" locked
    /// out whoever reloaded, then turned two reconnecting pages into a takeover
    /// war that dropped the stream twenty times in twenty-four seconds.
    #[test]
    fn a_stalled_viewer_does_not_cost_another_viewer_its_frames() {
        let (slow, _slow_held) = sync_channel::<Queued>(OUTGOING_DEPTH);
        let (fast, fast_held) = sync_channel::<Queued>(OUTGOING_DEPTH);
        let server = detached(vec![slow, fast]);

        // The fast one is drained every frame; the slow one never is.
        for _ in 0..20 {
            assert!(server.send(&frame()), "somebody took it");
            assert!(
                fast_held.try_recv().is_ok(),
                "the healthy viewer got its frame"
            );
        }
        assert_eq!(server.watchers(), 2, "neither viewer was forgotten");
        assert!(
            server.dropped() >= 18,
            "the stalled viewer should be losing frames, and only it"
        );
    }

    /// Le plafond de connexions existait sans qu'aucun test ne le tienne: je
    /// l'ai supprimé le 19 août 2026 et toute la suite est restée verte. Un
    /// garde que personne ne vérifie est un garde qui disparaîtra au prochain
    /// remaniement.
    #[test]
    fn the_sixty_fifth_connection_is_refused() {
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            PlayerSlot::new(1).unwrap(),
            &nobody(),
        )
        .unwrap();

        // Des spectateurs, parce qu'un spectateur reste: son fil vit tant que sa
        // socket vit, et c'est ce que le plafond compte.
        let held: Vec<_> = (0..MAX_CONNECTIONS)
            .map(|_| watch(server.address()))
            .collect();
        assert!(
            eventually(|| server.watchers() == MAX_CONNECTIONS),
            "le serveur n'a compté que {} spectateurs sur {MAX_CONNECTIONS}",
            server.watchers()
        );

        // La suivante est acceptée par le noyau puis refermée sans un octet:
        // c'est ce que « refusée » veut dire au niveau TCP.
        let mut extra = TcpStream::connect(server.address()).unwrap();
        extra
            .set_read_timeout(Some(Duration::from_secs(3)))
            .unwrap();
        extra
            .write_all(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
            .unwrap();
        let mut answer = Vec::new();
        let _ = extra.read_to_end(&mut answer);
        assert!(
            answer.is_empty(),
            "la connexion en trop a reçu {} octets au lieu d'être refusée",
            answer.len()
        );

        drop(held);
    }

    /// Même histoire: la borne de quatre kilo-octets par message n'était tenue
    /// par rien. Une page envoie treize octets d'état de manette; personne n'a
    /// de raison d'en envoyer huit mille.
    #[test]
    fn a_message_over_the_ceiling_closes_the_socket() {
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            PlayerSlot::new(1).unwrap(),
            &nobody(),
        )
        .unwrap();
        let (mut socket, port) = hold(server.address());
        assert_eq!(port, 1);

        // D'abord une trame normale, pour prouver que la socket marchait avant.
        let one = PlayerSlot::new(1).unwrap();
        socket
            .send(tungstenite::Message::binary(
                InputFrame::neutral(one).encode().to_vec(),
            ))
            .unwrap();
        assert!(eventually(|| server.inputs_received() > 0));

        // Puis le double de la borne. Tungstenite refuse côté serveur et ferme.
        //
        // La lecture est raccourcie exprès: le fil de la manette envoie l'état
        // de la salle et la vibration, donc lire rend parfois autre chose que la
        // fermeture, et il faut pouvoir réessayer sans attendre trois secondes.
        socket
            .get_ref()
            .set_read_timeout(Some(Duration::from_millis(500)))
            .unwrap();
        let flood = vec![0_u8; 8 * 1024];
        let _ = socket.send(tungstenite::Message::binary(flood));

        // « Fermée » et pas « n'a rien dit »: un délai de lecture dépassé est
        // AUSSI une erreur, et une première version de ce test s'en contentait.
        // Elle passait donc aussi bien avec la borne que sans, ce qui est
        // exactement le défaut que ce test est là pour interdire.
        let mut closed = false;
        for _ in 0..8 {
            closed = match socket.read() {
                // Rien à lire pour l'instant: on réessaie, ce n'est pas une
                // fermeture.
                Err(tungstenite::Error::Io(io))
                    if matches!(
                        io.kind(),
                        std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut
                    ) =>
                {
                    false
                }
                Err(_) | Ok(tungstenite::Message::Close(_)) => true,
                // La salle et la vibration passent par cette socket: en lire
                // une ne dit rien sur la borne.
                Ok(_) => false,
            };
            if closed {
                break;
            }
        }
        assert!(
            closed,
            "la socket est restée ouverte après un message hors borne"
        );
    }

    /// `max_frame_size` n'a pas son propre test, et c'est délibéré. Une trame
    /// plus grosse que la borne fait forcément un message plus gros que la même
    /// borne, donc `max_message_size` la refuse d'abord: il n'existe aucun envoi
    /// que la seconde attrape et que la première laisse passer. C'est une
    /// ceinture en plus de la bretelle, pas une règle distincte, et écrire un
    /// test qui ne peut pas la distinguer serait un test qui ment.
    #[test]
    fn the_frame_ceiling_matches_the_message_ceiling() {
        let limits = socket_limits();
        assert_eq!(limits.max_frame_size, limits.max_message_size);
        assert_eq!(limits.max_message_size, Some(4 * 1024));
    }

    /// La page ne peut pas mesurer sa latence avec l'horloge du worker: les deux
    /// ne sont pas synchronisées, et une ancre prise pour un retard avait déjà
    /// affiché moins quinze secondes. Un aller-retour se mesure sur une seule
    /// horloge, à condition que le worker rende exactement ce qu'on lui donne.
    #[test]
    fn an_echo_comes_back_byte_for_byte() {
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            PlayerSlot::new(1).unwrap(),
            &nobody(),
        )
        .unwrap();
        let (mut socket, _) = hold(server.address());

        let sent = Echo([9, 8, 7, 6, 5, 4, 3, 2]);
        socket
            .send(tungstenite::Message::binary(sent.encode().to_vec()))
            .unwrap();

        // La socket porte aussi l'état de la salle et la vibration, donc on lit
        // jusqu'à trouver, plutôt que de supposer que le premier message est
        // celui qu'on attend.
        let mut came_back = None;
        for _ in 0..8 {
            if let Ok(tungstenite::Message::Binary(bytes)) = socket.read()
                && let Ok(echo) = Echo::decode(&bytes)
            {
                came_back = Some(echo);
                break;
            }
        }

        assert_eq!(came_back, Some(sent));
    }

    /// D16: « je reste » compte comme un geste pour la fermeture, et n'atteint
    /// jamais l'émulateur.
    #[test]
    fn staying_counts_as_a_gesture_and_reaches_no_game() {
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            PlayerSlot::new(1).unwrap(),
            &nobody(),
        )
        .unwrap();
        let (mut socket, _) = hold(server.address());
        let avant = server.inputs_received();
        // L'arrivée est déjà un geste (29 novembre 2026) : « reste » doit en
        // poser un plus récent.
        let arrivee = server
            .last_action()
            .expect("prendre une place est un geste");
        std::thread::sleep(Duration::from_millis(20));

        socket
            .send(tungstenite::Message::binary(
                nel3ab_protocol::Reste.encode().to_vec(),
            ))
            .unwrap();
        // Un aller-retour derrière: quand il revient, « reste » a été lu.
        let marque = Echo([7; 8]);
        socket
            .send(tungstenite::Message::binary(marque.encode().to_vec()))
            .unwrap();
        while Echo::decode(&socket.read().unwrap().into_data()) != Ok(marque) {}

        let geste = server.last_action().expect("« reste » est un geste");
        assert!(geste > arrivee, "« reste » n'a pas posé de geste");
        assert!(geste.elapsed() < Duration::from_secs(2));
        assert_eq!(server.inputs_received(), avant, "aucune trame comptée");
        assert!(server.drain_input().is_empty(), "rien pour l'émulateur");
    }

    /// Le jumeau: un octet inconnu ne remet rien, et ne ferme pas la socket.
    #[test]
    fn an_unknown_single_byte_is_ignored_and_the_socket_stays() {
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            PlayerSlot::new(1).unwrap(),
            &nobody(),
        )
        .unwrap();
        let (mut socket, _) = hold(server.address());
        let arrivee = server.last_action();

        socket
            .send(tungstenite::Message::binary(vec![0x42_u8]))
            .unwrap();
        let marque = Echo([3; 8]);
        socket
            .send(tungstenite::Message::binary(marque.encode().to_vec()))
            .unwrap();
        while Echo::decode(&socket.read().unwrap().into_data()) != Ok(marque) {}

        assert_eq!(
            server.last_action(),
            arrivee,
            "un octet inconnu a posé un geste"
        );
    }

    /// Ouvre une socket de manette sur `chemin` et lit jusqu'à son attribution
    /// (`seat …`), que la salle envoie après avoir fini de prendre la place.
    ///
    /// Pas seulement jusqu'à l'annonce de la salle : la place est horodatée
    /// après cet envoi. Lire le geste dès l'annonce a échoué au CI le
    /// 29 novembre 2026, et 16 fois sur 100 sur un cœur chargé ; le jumeau de
    /// la reconnexion aurait passé de la même façon sur un horodatage posé à
    /// tort mais tard.
    fn tenir_par(
        address: std::net::SocketAddr,
        chemin: &str,
    ) -> tungstenite::WebSocket<std::net::TcpStream> {
        use tungstenite::client::IntoClientRequest as _;
        let stream = std::net::TcpStream::connect(address).unwrap();
        stream
            .set_read_timeout(Some(Duration::from_secs(3)))
            .unwrap();
        let separateur = if chemin.contains('?') { '&' } else { '?' };
        let (mut socket, _) = tungstenite::client(
            format!("ws://{address}{chemin}{separateur}identity=1")
                .as_str()
                .into_client_request()
                .unwrap(),
            stream,
        )
        .unwrap();
        assert!(
            matches!(socket.read().unwrap(), tungstenite::Message::Binary(_)),
            "{chemin} : la salle ne s'est pas annoncée"
        );
        let attribution = socket.read().unwrap();
        assert!(
            matches!(&attribution, tungstenite::Message::Text(t) if t.starts_with("seat ")),
            "{chemin} : pas d'attribution après l'annonce, mais {attribution:?}"
        );
        socket
    }

    /// Prendre une place est un geste (29 novembre 2026) : une salle ouverte
    /// depuis 29 min 42 s sans jeu s'est fermée 18 s après l'arrivée du
    /// propriétaire, assis, qui n'avait encore touché à rien. Une arrivée et
    /// un clic sur une prise remettent la règle d'inactivité à zéro.
    #[test]
    fn arriving_at_a_seat_counts_as_a_gesture() {
        for chemin in ["/input", "/input?take=2"] {
            let server = BrowserServer::start(
                "127.0.0.1:0".parse().unwrap(),
                "page",
                "[]".into(),
                no_art(),
                PlayerSlot::new(4).unwrap(),
                &nobody(),
            )
            .unwrap();
            assert_eq!(server.last_action(), None, "une salle neuve n'a rien vu");
            let _socket = tenir_par(server.address(), chemin);
            let geste = server
                .last_action()
                .unwrap_or_else(|| panic!("{chemin} : arriver n'a pas compté"));
            assert!(geste.elapsed() < Duration::from_secs(2));
        }
    }

    /// Le jumeau : une reconnexion à sa place d'avant n'est pas un geste. Un
    /// onglet resté ouvert qui se reconnecte ne garde pas la salle ouverte.
    #[test]
    fn a_reconnection_to_its_seat_is_not_a_gesture() {
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            PlayerSlot::new(4).unwrap(),
            &nobody(),
        )
        .unwrap();
        let _socket = tenir_par(server.address(), "/input?prefer=3");
        assert_eq!(
            server.occupied_seats(),
            [false, false, true, false],
            "la reconnexion n'a pas repris sa place"
        );
        assert_eq!(
            server.last_action(),
            None,
            "une reconnexion a compté comme un geste"
        );
    }

    /// Le jumeau: neuf octets sans la marque ne sont pas un aller-retour, et ne
    /// doivent donc rien faire revenir.
    #[test]
    fn nine_bytes_without_the_mark_bring_nothing_back() {
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            PlayerSlot::new(1).unwrap(),
            &nobody(),
        )
        .unwrap();
        let (mut socket, _) = hold(server.address());
        socket
            .get_ref()
            .set_read_timeout(Some(Duration::from_millis(300)))
            .unwrap();

        socket
            .send(tungstenite::Message::binary(vec![0x11_u8; Echo::LEN]))
            .unwrap();

        for _ in 0..4 {
            if let Ok(tungstenite::Message::Binary(bytes)) = socket.read() {
                assert!(
                    Echo::decode(&bytes).is_err(),
                    "un écho est revenu: {bytes:?}"
                );
            }
        }
    }

    /// A page that is merely OPEN holds a port: it sends the neutral pad state
    /// sixty times a second whether anybody is playing or not. A tab forgotten on
    /// another machine kept the only controller of a one-player room while its
    /// owner pressed keys into a page that had none — so a person must be able to
    /// take it back.
    #[test]
    fn a_player_can_take_the_controller_from_a_forgotten_page() {
        let one = PlayerSlot::new(1).unwrap();
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            one,
            &nobody(),
        )
        .unwrap();
        let (mut forgotten, port) = hold(server.address());
        assert_eq!(port, 1);

        let (_taken, took) = insist_on(server.address(), 1);
        assert_eq!(took, 1, "the insisting page got the port");

        // And the page it was taken from is TOLD, rather than left believing it
        // still drives the game. It can take a whole ping interval: a page that
        // is playing reads sixty times a second and learns within a frame, but a
        // FORGOTTEN one sends nothing, so its thread is sitting in a read that
        // only returns when the ping deadline expires. The port itself changed
        // hands immediately — this is only how long the loser takes to hear it.
        forgotten
            .get_ref()
            .set_read_timeout(Some(PING_EVERY + Duration::from_secs(3)))
            .unwrap();
        // Skipping the ping the server sends when a socket goes quiet: this Rust
        // client is handed control frames, where a browser's WebSocket never
        // shows them to the page at all.
        let told = loop {
            if let tungstenite::Message::Binary(bytes) = forgotten.read().unwrap() {
                break bytes;
            }
        };
        assert_eq!(
            told[1], 0,
            "the replaced page was told it has no controller"
        );
    }

    /// A person clicking the third socket gets the third port, not the next free
    /// one. The whole point of drawing four sockets is that they can be chosen:
    /// two players who want to be P1 and P3 cannot get there by arriving in the
    /// right order.
    #[test]
    fn a_named_port_is_the_port_you_get() {
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            four(),
            &nobody(),
        )
        .unwrap();
        let (_third, took) = insist_on(server.address(), 3);
        assert_eq!(took, 3, "asked for the third socket");

        let (_first, next) = hold(server.address());
        assert_eq!(next, 1, "the free ports were not disturbed");
    }

    /// A port this room does not serve is not a port. Asking for it must not
    /// invent one: a one-player room has one socket whatever a request says.
    #[test]
    fn a_port_the_room_does_not_serve_is_refused() {
        let one = PlayerSlot::new(1).unwrap();
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            one,
            &nobody(),
        )
        .unwrap();
        let (_held, port) = insist_on(server.address(), 4);
        assert_eq!(port, 1, "a room of one gave out its only port");
    }

    /// Every page is told when the room changes, or the sockets it draws are a
    /// picture of the moment it connected and nothing after.
    #[test]
    fn a_page_is_told_when_somebody_else_plugs_in() {
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            four(),
            &nobody(),
        )
        .unwrap();
        let (mut first, mine) = hold(server.address());
        assert_eq!(mine, 1);

        let (_second, other) = hold(server.address());
        assert_eq!(other, 2);

        first
            .get_ref()
            .set_read_timeout(Some(PING_EVERY + Duration::from_secs(2)))
            .unwrap();
        // Bounded, because the failure this guards against is an update that
        // never comes. An unbounded read loop would swallow pings for ever
        // instead of failing, and a test that hangs says nothing at all — which
        // is exactly what it did when the update was disabled on purpose.
        let deadline = std::time::Instant::now() + PING_EVERY + Duration::from_secs(3);
        let mut update = None;
        while std::time::Instant::now() < deadline && update.is_none() {
            match first.read() {
                Ok(tungstenite::Message::Binary(bytes))
                    if bytes.len() == 4 + PORTS + 1 && bytes[5] == 1 =>
                {
                    update = Some(bytes);
                }
                Ok(_) => {}
                Err(_) => break,
            }
        }
        let update = update.expect("the page was never told that port 2 filled");
        assert_eq!(update[0], 4, "four ports in this room");
        assert_eq!(update[1], 1, "still mine");
        // Le troisième octet dit si CETTE page peut changer le jeu, le quatrième
        // dans combien de minutes la salle ferme; les places occupées commencent
        // après eux.
        assert_eq!(update[3], 0, "rien à annoncer dans cette salle");
        assert_eq!(update[4], 1, "port 1 is held");
        assert_eq!(update[5], 1, "port 2 filled while we watched");
        assert_eq!(update[6], 0, "port 3 is free");
    }

    /// The negative twin: without asking, a newcomer is still refused. Taking a
    /// controller has to be a decision somebody made, or two open pages would
    /// trade it back and forth for ever — which is exactly what happened when
    /// the same "newest wins" rule was tried on the video socket.
    #[test]
    fn a_newcomer_that_does_not_insist_is_still_refused() {
        let one = PlayerSlot::new(1).unwrap();
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            one,
            &nobody(),
        )
        .unwrap();
        let (_holder, port) = hold(server.address());
        assert_eq!(port, 1);

        let (_polite, refused) = hold(server.address());
        assert_eq!(refused, 0, "a newcomer takes nothing by simply arriving");
    }

    /// A connection that says nothing must not hold up the next one.
    ///
    /// Classifying a connection means reading from it, and reading can wait. It
    /// used to happen on the accept thread: three sockets that connected and
    /// stayed silent delayed a page by 15.7 seconds, five per socket, and
    /// opening sockets is free. Browsers do it by accident with speculative
    /// connections; anybody who can reach the port can do it on purpose.
    #[test]
    fn a_silent_connection_does_not_hold_up_the_next_one() {
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            four(),
            &nobody(),
        )
        .unwrap();
        let address = server.address();

        let _silent: Vec<TcpStream> = (0..3)
            .filter_map(|_| TcpStream::connect(address).ok())
            .collect();

        let started = std::time::Instant::now();
        let mut page = TcpStream::connect(address).unwrap();
        page.set_read_timeout(Some(Duration::from_secs(10)))
            .unwrap();
        page.write_all(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
            .unwrap();
        let mut head = [0_u8; 16];
        page.read_exact(&mut head).unwrap();
        let waited = started.elapsed();

        assert!(head.starts_with(b"HTTP/1.1 200"), "not a page: {head:?}");
        assert!(
            waited < CLASSIFY_TIMEOUT,
            "the page waited {waited:?} behind three silent sockets"
        );
    }

    /// One byte asks for a key frame, which is five or six times the size of an
    /// ordinary picture and goes to every viewer. Unlimited, that is an
    /// amplifier for anybody who can open the socket.
    /// Le propriétaire décide, et la règle vit dans le WORKER.
    ///
    /// Rouge d'abord: sans le contrôle dans `obey`, la première assertion passe
    /// et la salle change de jeu sur l'ordre de n'importe qui. Le pilote de
    /// navigateur ne pouvait pas l'attraper, parce qu'une page qui n'offre pas
    /// Une extension demandée arrive sur la place de CELUI QUI DEMANDE.
    ///
    /// La place vient de la socket et jamais du message, donc il n'existe pas de
    /// façon de la formuler qui viserait la Wiimote de quelqu'un d'autre. C'est
    /// la même forme de garantie que l'index de jeu, qui est une position et
    /// jamais un chemin: ce qui ne peut pas s'exprimer n'a pas besoin d'être
    /// refusé.
    ///
    /// Et personne ne vérifie qui est propriétaire, contrairement au changement
    /// de jeu: ce qu'on a dans les mains est personnel, comme ses touches.
    #[test]
    fn an_extension_lands_on_the_seat_that_asked_for_it() {
        let owner: crate::control::OwnerSeat = Arc::new(Mutex::new(None));
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            four(),
            &owner,
        )
        .unwrap();
        let address = server.address();

        let (mut first, one) = hold(address);
        let (mut second, two) = hold(address);
        assert_eq!((one, two), (1, 2));

        // Le propriétaire est la place 1: la place 2 doit être obéie QUAND MÊME.
        *owner.lock().unwrap() = Some(PlayerSlot::new(1).unwrap());
        server.acted.lock().unwrap()[0] = Some(std::time::Instant::now());

        second
            .send(tungstenite::Message::binary(
                Command::ChooseExtension { kind: 1 }.encode().to_vec(),
            ))
            .unwrap();
        std::thread::sleep(Duration::from_millis(200));
        assert_eq!(
            server.take_extension_requests(),
            vec![(PlayerSlot::new(2).unwrap(), 1)],
            "la demande doit arriver sur la place 2, sans règle de propriétaire"
        );

        // Elle se consomme: la relire ne doit pas la rejouer, sinon le worker
        // rebrancherait la même extension à chaque image.
        assert!(server.take_extension_requests().is_empty());

        // Le jumeau: la place 1 vise la place 1, pas la 2.
        first
            .send(tungstenite::Message::binary(
                Command::ChooseExtension { kind: 0 }.encode().to_vec(),
            ))
            .unwrap();
        std::thread::sleep(Duration::from_millis(200));
        assert_eq!(
            server.take_extension_requests(),
            vec![(PlayerSlot::new(1).unwrap(), 0)]
        );
    }

    /// le bouton n'envoie pas l'octet — c'est précisément la console de
    /// développeur qu'on essaie de fermer.
    #[test]
    fn only_the_owner_may_change_the_game() {
        let owner: crate::control::OwnerSeat = Arc::new(Mutex::new(None));
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            four(),
            &owner,
        )
        .unwrap();
        let address = server.address();

        let (mut first, one) = hold(address);
        let (mut second, two) = hold(address);
        assert_eq!((one, two), (1, 2), "the room hands out ports in order");

        // La place 1 décide, ET elle joue: sans cette seconde moitié la salle
        // serait à qui la prend, puisqu'un propriétaire qui ne touche à rien la
        // rend au bout de trois minutes — et « jamais rien touché » compte comme
        // absent.
        *owner.lock().unwrap() = Some(PlayerSlot::new(1).unwrap());
        server.acted.lock().unwrap()[0] = Some(std::time::Instant::now());

        // Le joueur 2 demande: rien ne doit bouger, et il garde sa manette.
        second
            .send(tungstenite::Message::binary(
                Command::SwitchRom { index: 3 }.encode().to_vec(),
            ))
            .unwrap();
        std::thread::sleep(Duration::from_millis(200));
        assert_eq!(
            server.take_rom_request(),
            None,
            "a player who does not own the room must not change the game"
        );
        second
            .send(tungstenite::Message::binary(
                InputFrame::neutral(PlayerSlot::new(2).unwrap())
                    .encode()
                    .to_vec(),
            ))
            .expect("refusing an order must not hang up on the player");

        // Le jumeau positif: le propriétaire, lui, est obéi. Sans lui, un
        // `obey` qui refuserait TOUT passerait l'assertion du dessus.
        first
            .send(tungstenite::Message::binary(
                Command::SwitchRom { index: 3 }.encode().to_vec(),
            ))
            .unwrap();
        std::thread::sleep(Duration::from_millis(200));
        assert_eq!(server.take_rom_request(), Some(3));
    }

    /// La bibliothèque APRÈS l'arrivée d'un fichier qui se range avant Zelda:
    /// la page qui tenait Zelda à la position 0 la tient maintenant à la 1.
    const AFTER_AN_IMPORT: &str = r#"{"players":4,"current":null,"roms":[{"name":"Animal","console":"gc","key":"Animal.rvz"},{"name":"Zelda","console":"gc","key":"Zelda.rvz"}]}"#;

    /// Lit les messages jusqu'à un texte, en sautant ceux de la salle.
    fn next_text(socket: &mut tungstenite::WebSocket<TcpStream>) -> String {
        loop {
            match socket.read().unwrap() {
                tungstenite::Message::Text(text) => return text.as_str().to_owned(),
                tungstenite::Message::Binary(_) | tungstenite::Message::Ping(_) => {}
                other => panic!("attendu un texte, reçu {other:?}"),
            }
        }
    }

    /// Un jeu demandé par sa clé atterrit sur ce jeu, pas sur sa position
    /// d'avant (ADR D23). C'est le défaut que la position avait: le même octet
    /// `[1, 0]` lance maintenant le jeu qui a pris la place de Zelda.
    #[test]
    fn a_key_lands_on_its_game_where_the_old_position_lands_on_its_neighbour() {
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            AFTER_AN_IMPORT.into(),
            no_art(),
            four(),
            &nobody(),
        )
        .unwrap();
        let (mut page, _) = hold(server.address());

        page.send(tungstenite::Message::binary(
            Command::SwitchRom { index: 0 }.encode().to_vec(),
        ))
        .unwrap();
        assert!(eventually(|| server.rom_wanted()));
        assert_eq!(
            server.take_rom_request(),
            Some(0),
            "la position désigne Animal"
        );

        page.send(tungstenite::Message::text(r#"{"jeu":"Zelda.rvz"}"#))
            .unwrap();
        assert!(eventually(|| server.rom_wanted()));
        assert_eq!(
            server.take_rom_request(),
            Some(1),
            "la clé désigne toujours Zelda"
        );
    }

    /// Une clé inconnue, ou qui ressemble à un chemin, est refusée par son nom,
    /// et la manette reste à qui la tient: refuser l'ordre n'est pas refuser le
    /// joueur, comme pour une position refusée.
    #[test]
    fn an_unknown_or_path_like_key_is_refused_by_name_and_the_pad_stays() {
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            AFTER_AN_IMPORT.into(),
            no_art(),
            four(),
            &nobody(),
        )
        .unwrap();
        let (mut page, port) = hold(server.address());

        for (asked, reason) in [
            (r#"{"jeu":"Absent.rvz"}"#, "absent de cette bibliothèque"),
            (r#"{"jeu":"../Zelda.rvz"}"#, "clé invalide"),
            (r#"{"jeu":"/home/x/roms/gc/Zelda.rvz"}"#, "clé invalide"),
            (r#"{"jeu":7}"#, "clé invalide"),
        ] {
            page.send(tungstenite::Message::text(asked)).unwrap();
            assert_eq!(
                next_text(&mut page),
                format!("jeu refusé: {reason}"),
                "{asked}"
            );
        }
        assert_eq!(server.take_rom_request(), None);

        // La socket tient toujours: un aller-retour revient, et la place aussi.
        let echo = Echo([4, 2, 0, 0, 0, 0, 0, 1]);
        page.send(tungstenite::Message::binary(echo.encode().to_vec()))
            .unwrap();
        let back = loop {
            match page.read().unwrap() {
                tungstenite::Message::Binary(bytes) if bytes.len() == Echo::LEN => {
                    break bytes;
                }
                _ => {}
            }
        };
        assert_eq!(back.as_ref(), echo.encode().as_slice());
        assert!(server.occupied_seats()[usize::from(port - 1)]);

        // Un texte qui n'est pas une demande de jeu reste ignoré, sans réponse
        // et sans fermer: le jumeau prouve que la clé connue passe après lui.
        page.send(tungstenite::Message::text("bonjour")).unwrap();
        page.send(tungstenite::Message::text(r#"{"jeu":"Zelda.rvz"}"#))
            .unwrap();
        assert!(eventually(|| server.rom_wanted()));
        assert_eq!(server.take_rom_request(), Some(1));
    }

    /// La clé passe par la même règle du propriétaire que la position.
    #[test]
    fn only_the_owner_may_change_the_game_by_key() {
        let owner: crate::control::OwnerSeat = Arc::new(Mutex::new(None));
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            AFTER_AN_IMPORT.into(),
            no_art(),
            four(),
            &owner,
        )
        .unwrap();
        let (mut first, _) = hold(server.address());
        let (mut second, _) = hold(server.address());
        *owner.lock().unwrap() = Some(PlayerSlot::new(1).unwrap());
        server.acted.lock().unwrap()[0] = Some(std::time::Instant::now());

        second
            .send(tungstenite::Message::text(r#"{"jeu":"Zelda.rvz"}"#))
            .unwrap();
        assert_eq!(
            next_text(&mut second),
            "jeu refusé: cette place ne décide pas du jeu"
        );
        assert_eq!(server.take_rom_request(), None);

        first
            .send(tungstenite::Message::text(r#"{"jeu":"Zelda.rvz"}"#))
            .unwrap();
        assert!(eventually(|| server.rom_wanted()));
        assert_eq!(server.take_rom_request(), Some(1));
    }

    /// Le juge seul, sans socket: chaque forme a sa réponse.
    #[test]
    fn a_text_is_judged_by_its_shape_then_its_key_then_the_seat() {
        let keys: Vec<Option<String>> = vec![Some("Zelda.rvz".into()), None];
        for (text, decides, expected) in [
            (r#"{"jeu":"Zelda.rvz"}"#, true, pad::KeyRequest::Granted(0)),
            (
                r#"{"jeu":"Zelda.rvz"}"#,
                false,
                pad::KeyRequest::Refused("cette place ne décide pas du jeu"),
            ),
            (
                r#"{"jeu":"zelda.rvz"}"#,
                true,
                pad::KeyRequest::Refused("absent de cette bibliothèque"),
            ),
            (
                r#"{"jeu":""}"#,
                true,
                pad::KeyRequest::Refused("clé invalide"),
            ),
            (
                r#"{"jeu":".."}"#,
                true,
                pad::KeyRequest::Refused("clé invalide"),
            ),
            (
                r#"{"jeu":null}"#,
                true,
                pad::KeyRequest::Refused("clé invalide"),
            ),
            (
                r#"{"jeu":"Zelda.rvz","autre":1}"#,
                true,
                pad::KeyRequest::NotOurs,
            ),
            (r#"{"game":"Zelda.rvz"}"#, true, pad::KeyRequest::NotOurs),
            (r#"["Zelda.rvz"]"#, true, pad::KeyRequest::NotOurs),
            ("format switch", true, pad::KeyRequest::NotOurs),
        ] {
            assert_eq!(pad::judge(text, &keys, || decides), expected, "{text}");
        }
    }

    /// Four browsers, four ports, in the order they arrived.
    #[test]
    fn each_browser_is_given_its_own_port() {
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            four(),
            &nobody(),
        )
        .unwrap();
        let held: Vec<_> = (0..4).map(|_| hold(server.address())).collect();
        let ports: Vec<u8> = held.iter().map(|(_, port)| *port).collect();
        assert_eq!(
            ports,
            vec![1, 2, 3, 4],
            "each browser got a port of its own"
        );
    }

    /// The negative twin of the assignment: a port that is given back must be
    /// given out again. Without releasing, a player reconnecting once per
    /// session would exhaust a four-player room in four reloads.
    #[test]
    fn a_port_is_free_again_once_its_browser_leaves() {
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            four(),
            &nobody(),
        )
        .unwrap();
        let (first, port) = hold(server.address());
        assert_eq!(port, 1);
        drop(first);

        // The thread notices the close on its own read, which is not instant.
        let mut regained = 0;
        for _ in 0..40 {
            std::thread::sleep(Duration::from_millis(50));
            let (socket, port) = hold(server.address());
            regained = port;
            drop(socket);
            if regained == 1 {
                break;
            }
        }
        assert_eq!(regained, 1, "the freed port was handed out again");
    }

    /// A room of one says so rather than silently handing out a second pad: two
    /// browsers on one port would fight over the same character.
    #[test]
    fn a_full_room_turns_the_next_browser_away() {
        let one = PlayerSlot::new(1).unwrap();
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            one,
            &nobody(),
        )
        .unwrap();
        let (_held, port) = hold(server.address());
        assert_eq!(port, 1);

        let (_turned_away, port) = hold(server.address());
        assert_eq!(port, 0, "zero is how a full room says no");
    }

    /// A page cannot play somebody else's character. The frame carries a port
    /// because the protocol is symmetric, but the SERVER decides which one it
    /// was: a check that rejects a wrong port is a check that can be forgotten,
    /// and overwriting cannot.
    #[test]
    fn a_browser_cannot_move_another_players_pad() {
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            four(),
            &nobody(),
        )
        .unwrap();
        let (_first, first_port) = hold(server.address());
        let (mut second, second_port) = hold(server.address());
        assert_eq!((first_port, second_port), (1, 2));

        // The second browser claims to be the first, and presses something.
        let mut lie = InputFrame::neutral(PlayerSlot::new(1).unwrap());
        lie.main.x = i16::MAX;
        second
            .send(tungstenite::Message::binary(lie.encode().to_vec()))
            .unwrap();

        let mut landed = Vec::new();
        for _ in 0..40 {
            landed = server.drain_input();
            if !landed.is_empty() {
                break;
            }
            std::thread::sleep(Duration::from_millis(25));
        }
        assert_eq!(landed.len(), 1, "one pad state landed");
        assert_eq!(
            landed[0].slot.get(),
            2,
            "the lie was applied to the liar's own port"
        );
    }

    /// Silence on a controller is not a controller that has left. This test
    /// costs six seconds of wall clock because a timeout is the thing being
    /// observed, and there is no way to observe one without waiting for it.
    #[test]
    fn a_player_who_presses_nothing_keeps_their_port() {
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            four(),
            &nobody(),
        )
        .unwrap();
        let (mut quiet, port) = hold(server.address());
        assert_eq!(port, 1);

        std::thread::sleep(CLASSIFY_TIMEOUT + Duration::from_secs(1));

        // Still theirs: a newcomer gets the NEXT port, not this one.
        let (_newcomer, next) = hold(server.address());
        assert_eq!(next, 2, "the quiet player's port was given away");

        // And the connection still works, rather than merely being remembered.
        let mut pressed = InputFrame::neutral(PlayerSlot::new(1).unwrap());
        pressed.l = 255;
        quiet
            .send(tungstenite::Message::binary(pressed.encode().to_vec()))
            .unwrap();
        let mut landed = Vec::new();
        for _ in 0..40 {
            landed = server.drain_input();
            if landed.iter().any(|frame| frame.l == 255) {
                break;
            }
            std::thread::sleep(Duration::from_millis(25));
        }
        assert!(
            landed
                .iter()
                .any(|frame| frame.l == 255 && frame.slot.get() == 1),
            "the quiet player's next press should still arrive"
        );
    }

    /// The other half of the seat question, and the one that locked a player out
    /// of his own room for an evening: a socket the proxy is holding open for a
    /// browser that has GONE must give its port back.
    ///
    /// Simulated the only way it happens in the wild — the handshake completes,
    /// then nothing ever answers again. The kernel keeps acknowledging, so every
    /// write still succeeds; only the absence of a reply distinguishes this from
    /// a player who is thinking. It costs `GONE_AFTER` of wall clock for the same
    /// reason the quiet-player test costs six seconds.
    #[test]
    fn a_socket_with_nobody_behind_it_gives_its_port_back() {
        use tungstenite::client::IntoClientRequest as _;
        let one = PlayerSlot::new(1).unwrap();
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            one,
            &nobody(),
        )
        .unwrap();
        let address = server.address();

        // A client that finishes the handshake and then never reads again: it
        // cannot answer a ping, because answering is `read`'s job.
        let stream = TcpStream::connect(address).unwrap();
        stream
            .set_read_timeout(Some(Duration::from_secs(3)))
            .unwrap();
        let (mut ghost, _) = tungstenite::client(
            format!("ws://{address}/input")
                .as_str()
                .into_client_request()
                .unwrap(),
            stream,
        )
        .unwrap();
        assert_eq!(
            ghost.read().unwrap().into_data()[0],
            1,
            "the ghost took the only port"
        );

        // While it is still answering nothing, the room really is full.
        let (_turned_away, refused) = hold(address);
        assert_eq!(refused, 0, "the port is held while the ghost is fresh");

        let deadline = std::time::Instant::now() + GONE_AFTER + Duration::from_secs(5);
        let mut given_back = 0;
        while std::time::Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(500));
            let (socket, port) = hold(address);
            given_back = port;
            drop(socket);
            if given_back == 1 {
                break;
            }
        }
        assert_eq!(given_back, 1, "the ghost's port was never given back");
        drop(ghost);
    }

    /// The emulator goes quiet legitimately — a game blanking the screen
    /// presents nothing — and the page gives up after two seconds of silence.
    /// The stream's cadence has to be the server's, not the emulator's.
    #[test]
    fn a_viewer_hears_from_the_server_even_when_the_emulator_says_nothing() {
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            four(),
            &nobody(),
        )
        .unwrap();
        let mut socket = watch(server.address());

        // Not one frame is sent for the whole of this test.
        let heard = socket.read().unwrap();
        assert_eq!(
            heard.len(),
            0,
            "silence should be broken by a keep-alive, and a keep-alive is empty"
        );
    }

    /// The negative twin: a keep-alive fills a GAP, so a stream with no gaps
    /// must carry none. Without this, sending one on every pass would satisfy
    /// the test above and quietly double the message rate.
    #[test]
    fn a_stream_that_never_pauses_carries_no_keep_alives() {
        let server = Arc::new(
            BrowserServer::start(
                "127.0.0.1:0".parse().unwrap(),
                "page",
                "[]".into(),
                no_art(),
                four(),
                &nobody(),
            )
            .unwrap(),
        );
        let mut socket = watch(server.address());

        // A frame every 50 ms — ten times inside the keep-alive window — for
        // longer than the reader below needs.
        let feeding = std::thread::spawn({
            let server = Arc::clone(&server);
            move || {
                for _ in 0..40 {
                    let _ = server.send(&frame());
                    std::thread::sleep(Duration::from_millis(50));
                }
            }
        });

        for index in 0..20 {
            let message = socket.read().unwrap();
            assert!(
                !message.is_empty(),
                "message {index} was a keep-alive, in a stream that never paused"
            );
        }
        feeding.join().unwrap();
    }

    /// Every viewer is handed the SAME buffer, not a copy of it.
    ///
    /// Byte equality cannot catch the mistake this pins: a version that framed
    /// the picture once per viewer would send identical bytes and pass. Pointer
    /// identity is what says "framed once", which is what the fan-out claimed to
    /// do and did not, for as long as the sending thread cloned the `Vec`.
    #[test]
    fn every_viewer_is_handed_the_same_buffer() {
        let (first, first_held) = sync_channel::<Queued>(OUTGOING_DEPTH);
        let (second, second_held) = sync_channel::<Queued>(OUTGOING_DEPTH);
        let server = detached(vec![first, second]);
        assert!(server.send(&frame()));

        let one = first_held.try_recv().unwrap();
        let two = second_held.try_recv().unwrap();
        assert_eq!(*one, *two, "the two viewers were sent different bytes");
        assert_eq!(
            one.as_ptr(),
            two.as_ptr(),
            "the picture was framed twice: the fan-out is copying per viewer"
        );
    }

    /// Des images de 256 Kio, toutes des clés pour qu'aucune resynchronisation
    /// ne les retienne, à soixante par seconde pendant `pour`.
    fn big_pictures(server: &BrowserServer, pour: Duration) {
        let mut picture = vec![0x11_u8; 256 * 1024];
        picture[..5].copy_from_slice(&[0, 0, 0, 1, 0x65]);
        let start = std::time::Instant::now();
        let mut sent = 0_u32;
        while start.elapsed() < pour {
            let _ = server.send(&Packet {
                captured_micros: 0,
                annex_b: &picture,
            });
            sent += 1;
            let next = start + Duration::from_micros(16_700) * sent;
            std::thread::sleep(next.saturating_duration_since(std::time::Instant::now()));
        }
    }

    /// Lit jusqu'au premier signe de vie vide: la file est alors vide depuis
    /// une demi-seconde, et tout ce qui était en route est arrivé.
    fn read_until_quiet(socket: &mut tungstenite::WebSocket<TcpStream>) {
        while !socket.read().unwrap().is_empty() {}
    }

    /// Une page qui cesse de lire bloque l'écriture de son fil, et le relevé de
    /// CE spectateur le dit (audit WK-1, 2026-11-27).
    #[test]
    fn a_write_that_blocks_is_measured_for_the_viewer_it_blocked() {
        let server = BrowserServer::start(
            "127.0.0.1:0".parse().unwrap(),
            "page",
            "[]".into(),
            no_art(),
            four(),
            &nobody(),
        )
        .unwrap();
        let mut socket = watch(server.address());
        assert!(eventually(|| server.watchers() == 1));
        // La page ne lit rien pendant une seconde et demie: les tampons du
        // noyau (quelques mégaoctets) se remplissent, puis l'écriture bloque.
        big_pictures(&server, Duration::from_millis(1500));
        // La précondition, lue ailleurs que dans la mesure: une image refusée
        // veut dire que la file de deux était pleine, donc que le fil ne
        // l'écrivait plus. Sans elle, une écriture qui n'a jamais bloqué
        // rendrait l'essai rouge pour une mauvaise raison.
        assert!(
            server.dropped() > 0,
            "no write blocked: the kernel buffers took everything"
        );
        read_until_quiet(&mut socket);
        let writes = server.take_writes();
        let (stream, one) = writes.first().copied().unwrap();
        assert_eq!(stream, "plein");
        let write = one.write.expect("no write duration was measured");
        assert!(
            write.max >= 100.0,
            "a page that stopped reading for 1.5 s cost a write of {} ms",
            write.max
        );
        let wait = one.wait.expect("no queue wait was measured");
        assert!(
            wait.max >= 50.0,
            "a picture queued behind a blocked write waited {} ms",
            wait.max
        );
        // Une fenêtre se vide quand on la lit.
        assert!(server.take_writes()[0].1.write.is_none());
    }

    /// Le jumeau: une page qui lit au fil de l'eau n'attend pas et n'écrit pas
    /// longtemps, et rien n'est refusé.
    #[test]
    fn a_viewer_that_keeps_reading_writes_quickly() {
        let server = Arc::new(
            BrowserServer::start(
                "127.0.0.1:0".parse().unwrap(),
                "page",
                "[]".into(),
                no_art(),
                four(),
                &nobody(),
            )
            .unwrap(),
        );
        let mut socket = watch(server.address());
        assert!(eventually(|| server.watchers() == 1));
        let reader = std::thread::spawn(move || read_until_quiet(&mut socket));
        big_pictures(&server, Duration::from_millis(500));
        reader.join().unwrap();
        assert_eq!(server.dropped(), 0, "the reading page lost a picture");
        let writes = server.take_writes();
        let one = writes[0].1;
        assert!(
            one.frames >= 25,
            "only {} pictures were written",
            one.frames
        );
        let write = one.write.expect("no write duration was measured");
        assert!(
            write.max < 50.0,
            "a reading page cost a write of {} ms",
            write.max
        );
        assert!(one.wait.unwrap().max < 50.0);
    }

    /// A viewer whose thread has ended is forgotten, so the list does not grow
    /// across a session's reconnections.
    #[test]
    fn a_departed_viewer_is_forgotten() {
        let (sender, held) = sync_channel::<Queued>(OUTGOING_DEPTH);
        let server = detached(vec![sender]);
        assert!(server.send(&frame()));

        drop(held);
        assert!(!server.send(&frame()), "nobody is left to take it");
        assert_eq!(server.watchers(), 0);
        assert!(!server.is_watched());
    }

    /// A pad is a level: the newest state for a port replaces the older one
    /// rather than queuing behind it.
    ///
    /// The queue this replaced logged "the input queue is full" 1073 times in
    /// five minutes — noise that would hide a real fault, for states that could
    /// never have been applied anyway.
    #[test]
    fn a_newer_pad_state_replaces_the_one_nobody_read() {
        use nel3ab_protocol::{Buttons, PlayerSlot};

        let server = detached(Vec::new());
        let slots = Arc::clone(&server.incoming);
        let one = PlayerSlot::new(1).unwrap();
        let two = PlayerSlot::new(2).unwrap();
        let with = |slot, buttons| InputFrame {
            buttons,
            ..InputFrame::neutral(slot)
        };

        for buttons in [Buttons::A, Buttons::B, Buttons::START] {
            slots.lock().unwrap()[one.index()] = Some(with(one, buttons).into());
        }
        slots.lock().unwrap()[two.index()] = Some(with(two, Buttons::Z).into());

        let mut taken = server.drain_input();
        taken.sort_by_key(|frame| frame.slot.get());
        assert_eq!(taken.len(), 2, "one per port, not one per arrival");
        assert_eq!(taken[0].buttons, Buttons::START, "the newest state won");
        assert_eq!(taken[1].buttons, Buttons::Z, "the other port is untouched");

        // Taking clears: a client that goes quiet reports nothing rather than
        // the same state forever.
        assert!(server.drain_input().is_empty());
    }

    /// The wait returns as soon as a frame lands, not on a schedule — which is
    /// the whole point: writing on the frame loop's schedule cost a full frame
    /// period, measured.
    #[test]
    fn waiting_for_input_returns_the_moment_one_arrives() {
        use nel3ab_protocol::{Buttons, PlayerSlot};

        let server = detached(Vec::new());
        let slots = Arc::clone(&server.incoming);
        let arrived = Arc::clone(&server.arrived);
        let one = PlayerSlot::new(1).unwrap();

        let writer = std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(50));
            slots.lock().unwrap()[one.index()] = Some(
                InputFrame {
                    buttons: Buttons::A,
                    ..InputFrame::neutral(one)
                }
                .into(),
            );
            arrived.notify_one();
        });

        let started = std::time::Instant::now();
        let taken = server.wait_input(Duration::from_secs(5));
        let waited = started.elapsed();
        writer.join().unwrap();

        assert_eq!(taken.len(), 1, "the frame should have been taken");
        assert_eq!(taken[0].buttons, Buttons::A);
        assert!(
            waited < Duration::from_millis(500),
            "woken by the arrival, not by the timeout — waited {waited:?}"
        );
    }

    /// The negative twin: nothing arriving means an empty return at the
    /// deadline, not a hang.
    #[test]
    fn waiting_for_input_gives_up_at_the_deadline() {
        let server = detached(Vec::new());
        let started = std::time::Instant::now();
        let taken = server.wait_input(Duration::from_millis(120));
        assert!(taken.is_empty());
        assert!(started.elapsed() >= Duration::from_millis(100));
    }

    /// The negative twin, and the bug that produced it: with nobody watching,
    /// offering a frame must be a no-op — not a drop. The worker reported
    /// **15 001 drops out of 15 003 frames** on a run no browser ever joined.
    #[test]
    fn an_empty_room_is_not_a_dropped_frame() {
        let server = detached(Vec::new());
        for _ in 0..1000 {
            assert!(!server.send(&frame()));
        }
        assert_eq!(
            server.dropped(),
            0,
            "an empty room must not look like congestion"
        );
        assert!(!server.is_watched());
    }

    /// Un auditeur dont la file ne se vide jamais perd du son, et c'est compté.
    ///
    /// Sa file tient deux morceaux: sur cinq offerts, trois sont refusés. Ils
    /// étaient jetés sans compteur jusqu'au 27 novembre 2026 (audit SON-9).
    #[test]
    fn a_listener_that_never_reads_has_its_refused_chunks_counted() {
        let server = detached(Vec::new());
        let (sender, _never_read) = sync_channel::<Queued>(OUTGOING_DEPTH);
        server.listeners.lock().unwrap().push(Viewer::new(sender));
        for tick in 0..5_u64 {
            let _ = server.send_sound(tick * 10_000, &[0; 1920]);
        }
        assert_eq!(
            server.sound_refused(),
            3,
            "the chunks a full listener could not take were not counted"
        );
    }

    /// Le jumeau: un auditeur qui suit ne se voit rien refuser.
    #[test]
    fn a_listener_that_keeps_up_has_nothing_refused() {
        let server = detached(Vec::new());
        let (sender, read) = sync_channel::<Queued>(OUTGOING_DEPTH);
        server.listeners.lock().unwrap().push(Viewer::new(sender));
        for tick in 0..5_u64 {
            assert!(server.send_sound(tick * 10_000, &[0; 1920]));
            assert!(read.try_recv().is_ok(), "the chunk reached the listener");
        }
        assert_eq!(server.sound_refused(), 0);
    }

    #[test]
    fn clips_keep_the_sound_even_when_nobody_listens() {
        let server = harness::detached(Vec::new());
        for tick in 0..6000_u64 {
            let at = tick * 10_000;
            assert!(!server.send_sound(at, &[7; 1920]));
            if tick % 2 == 0 {
                let _ = server.send(&Packet {
                    captured_micros: at,
                    ..harness::frame()
                });
            }
        }
        let cut = server.take_clip().unwrap().unwrap();
        let pcm = cut
            .pcm()
            .expect("les clips gardent le son sans dépendre des haut-parleurs des pages");
        assert!(pcm.len() >= 45 * 48000 * 4);
        assert!(pcm[..45 * 48000 * 4].iter().all(|byte| *byte == 7));
    }
}
