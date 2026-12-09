//! Ce que le plan de contrôle dit au worker, et par où.
//!
//! # Pourquoi un deuxième port
//!
//! Le proxy Tailscale envoie `/` au worker, donc **tout chemin que le worker
//! sert est joignable depuis un navigateur**. Une route `/owner` sur le serveur
//! de pages laisserait n'importe quelle console de développeur se déclarer
//! propriétaire, ce qui est exactement la règle qu'on essaie de poser.
//!
//! Cette écoute-ci est sur un autre port, que le proxy ne relaie pas du tout.
//! Seul un processus de la machine peut l'atteindre, et c'est une propriété de
//! la liaison plutôt que d'un fichier de configuration ailleurs: retirer une
//! ligne du proxy ne peut pas l'ouvrir par accident.
//!
//! # Le protocole, et pourquoi il tient en une ligne
//!
//! `owner <place>\n`, où la place est `0..=4` et `0` veut dire personne. Pas de
//! HTTP, pas de JSON: deux messages existent, et une bibliothèque de plus pour
//! les lire serait une dépendance à tenir à jour pour trois mots.
//!
//! Le second est `decides <place>\n`, et il va dans l'autre sens: il DEMANDE au
//! worker si cette place a le droit de changer de jeu, et le worker répond `yes`
//! ou `no`. Il existe parce que le worker sait une chose que le plan de contrôle
//! ne peut pas savoir: depuis quand le propriétaire n'a rien touché. Sans cette
//! question, le plan de contrôle refusait de relayer « je change de jeu » venant
//! de quelqu'un que le worker, lui, laissait décider — et tout le monde sauf
//! celui qui avait cliqué regardait dix secondes de noir.
//!
//! `save-lock <dev> <ino>\n` permet au salon redémarré de retrouver la salle
//! qui tient un verrou personnel. Le port répond seulement `yes` ou `no`.
//! Le worker compare le fichier ouvert, dont le verrou survit au salon.

use std::io::{BufRead as _, BufReader, Read as _, Write as _};
use std::net::{SocketAddr, TcpListener};
use std::sync::{Arc, Mutex, OnceLock};
use std::thread::JoinHandle;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use nel3ab_protocol::{GameKey, PlayerSlot, SaveChoice};

use crate::browser::TransportError;

/// La place qui a le droit de changer de jeu, ou personne.
///
/// `None` veut dire « aucune règle »: la salle retombe alors sur ce qu'elle
/// faisait avant, où tenir une manette suffit. C'est le cas quand le plan de
/// contrôle n'est pas là, et refuser tout ferait une salle où plus personne ne
/// peut rien.
pub type OwnerSeat = Arc<Mutex<Option<PlayerSlot>>>;

/// Ce qu'une ligne demande.
///
/// Un type plutôt qu'un booléen à côté d'une place: les deux messages n'ont pas
/// la même forme — `owner 0` est valide et veut dire personne, `decides 0` ne
/// veut rien dire — et les distinguer par le type évite d'avoir à s'en souvenir.
#[derive(Debug, PartialEq, Eq, Clone)]
pub enum Order {
    /// « Voici la place qui décide », ou personne.
    SetOwner(Option<PlayerSlot>),
    /// « Cette place a-t-elle le droit de changer de jeu ? »
    MayDecide(PlayerSlot),
    /// Les quatre attributions actuelles, sans noms de personne.
    Seats,
    /// Demande si ce worker tient le verrou de sauvegarde désigné sur l'hôte.
    HoldsSaveLock {
        /// Identifiant du système de fichiers.
        dev: u64,
        /// Inode du fichier verrou sur ce système de fichiers.
        ino: u64,
    },
    /// Fermer le jeu, après autorisation du chef par le plan de contrôle privé.
    Stop([String; 4]),
    /// Un lancement et ses quatre choix, remis ensemble au worker.
    Launch {
        /// Le port qui lance.
        seat: PlayerSlot,
        /// Son attribution actuelle.
        claim: String,
        /// Le jeu et les appareils confirmés.
        choice: PreparedLaunch,
    },
}

/// Le jeu qu'un ordre de lancement désigne.
///
/// Deux formes, et la première n'existe que pour la transition: un salon qui
/// tourne encore avec l'ancien code envoie une position, un salon à jour envoie
/// la clé (ADR D23). Le worker et le salon redémarrent séparément, et une salle
/// qui refuserait tout lancement pendant ce décalage serait une salle en panne.
#[derive(Debug, PartialEq, Eq, Clone)]
pub enum GameRef {
    /// Une position dans la bibliothèque, l'ancienne forme: `0` à `255`.
    Position(u8),
    /// Une clé, écrite `k` puis les octets UTF-8 du nom de fichier en
    /// hexadécimal: un nom de jeu porte des espaces, et cette ligne se découpe
    /// aux espaces.
    Key(GameKey),
}

impl GameRef {
    /// La forme écrite sur la ligne de lancement.
    #[must_use]
    pub fn encode(&self) -> String {
        match self {
            Self::Position(index) => index.to_string(),
            Self::Key(key) => {
                use std::fmt::Write as _;
                let mut out = String::with_capacity(1 + 2 * key.as_str().len());
                out.push('k');
                for byte in key.as_str().bytes() {
                    // Écrire dans une String ne peut pas échouer.
                    let _ = write!(out, "{byte:02x}");
                }
                out
            }
        }
    }

    /// Lit l'une ou l'autre forme. `None` pour tout le reste, y compris une clé
    /// qui ne serait pas un nom de fichier (voir [`GameKey::new`]).
    #[must_use]
    pub fn decode(field: &str) -> Option<Self> {
        if let Some(hex) = field.strip_prefix('k') {
            if hex.len() % 2 != 0 || hex.len() > 2 * GameKey::MAX_BYTES {
                return None;
            }
            let bytes = (0..hex.len())
                .step_by(2)
                .map(|at| u8::from_str_radix(hex.get(at..at + 2)?, 16).ok())
                .collect::<Option<Vec<u8>>>()?;
            return GameKey::new(&String::from_utf8(bytes).ok()?)
                .ok()
                .map(Self::Key);
        }
        // Des chiffres seulement: `+3` ou ` 3` ne sont pas des positions, même
        // si `parse` les accepterait.
        if field.is_empty() || !field.bytes().all(|byte| byte.is_ascii_digit()) {
            return None;
        }
        field.parse().ok().map(Self::Position)
    }
}

/// Les paramètres validés d’un lancement collectif.
#[derive(Debug, PartialEq, Eq, Clone)]
pub struct PreparedLaunch {
    /// Le jeu, par sa clé ou, pour un ancien salon, par sa position.
    pub game: GameRef,
    /// Le champ « sauvegarde »: le code d'avant les numéros, ou un numéro
    /// de 2 à 99 avec une personne (sauvegardes multiples).
    pub save: SaveChoice,
    /// Qui lance, pour l'emplacement personnel. Vide quand personne n'est nommé.
    ///
    /// Vient du SALON et de lui seul, parce qu'il est le seul à certifier une
    /// identité: la socket de manette, elle, accepte ce qu'une page raconte.
    /// Une salle sans salon n'a donc pas d'emplacement personnel, et retombe
    /// sur la partie neuve, ce qui n'efface rien.
    pub person: String,
    /// Appareil par port, codes 0 à 3.
    pub pads: [u8; 4],
    /// Les attributions que les joueurs ont confirmées, un tiret pour une place libre.
    pub expected: [String; 4],
}

/// Identifie une attribution, même si le compteur repart après un redémarrage.
///
/// Le préfixe est l'instant du premier appel dans ce processus, en nanosecondes.
/// C'est un repère de génération, jamais une identité ni un secret d'accès.
#[must_use]
pub fn receipt(claim: u64) -> String {
    static EPOCH: OnceLock<u128> = OnceLock::new();
    let epoch = EPOCH.get_or_init(|| {
        SystemTime::now().duration_since(UNIX_EPOCH).map_or_else(
            |before| before.duration().as_nanos(),
            |since| since.as_nanos(),
        )
    });
    format!("{epoch:032x}-{claim}")
}

/// Lit un ordre. `None` veut dire « je ne comprends pas », et l'appelant se tait
/// plutôt que d'agir sur une supposition.
#[must_use]
pub fn parse(line: &str) -> Option<Order> {
    let line = line.trim();
    if let Some(rest) = line.strip_prefix("save-lock ") {
        let (dev, ino) = rest.split_once(' ')?;
        if [dev, ino]
            .into_iter()
            .any(|field| !field.bytes().all(|byte| byte.is_ascii_digit()))
        {
            return None;
        }
        return Some(Order::HoldsSaveLock {
            dev: dev.parse().ok()?,
            ino: ino.parse().ok()?,
        });
    }
    if let Some(rest) = line.strip_prefix("stop ") {
        let parts: Vec<_> = rest.split_whitespace().collect();
        let [a, b, c, d] = parts.as_slice() else {
            return None;
        };
        if parts.iter().any(|part| part.len() > 53) {
            return None;
        }
        return Some(Order::Stop([a, b, c, d].map(|part| (*part).to_owned())));
    }
    if line.starts_with("launch ") {
        let parts: Vec<_> = line.split_whitespace().collect();
        let [
            _,
            seat,
            claim,
            game,
            save,
            a,
            b,
            c,
            d,
            one,
            two,
            three,
            four,
            person,
        ] = parts.as_slice()
        else {
            return None;
        };
        let seat = PlayerSlot::new(seat.parse().ok()?).ok()?;
        let pads = [
            a.parse().ok()?,
            b.parse().ok()?,
            c.parse().ok()?,
            d.parse().ok()?,
        ];
        // Lu strictement, une écriture par valeur. `parse::<u8>` le lisait
        // avant les numéros, et acceptait `+2` et `02`; aucun salon ne les
        // envoyait.
        let save = SaveChoice::parse(save).ok()?;
        if [one, two, three, four].iter().any(|value| value.len() > 53) {
            return None;
        }
        if pads.iter().any(|code| *code > 4) || claim.len() > 53 {
            return None;
        }
        // Un tiret veut dire « personne », comme pour une place libre: un champ
        // vide disparaîtrait au découpage et décalerait tout le reste.
        if person.len() > 64 {
            return None;
        }
        // Un numéro de 2 à 99 n'existe que pour une personne: sans elle, il
        // n'a pas de dossier, et le n°1 seul retombe sur la partie neuve.
        if save.needs_person() && *person == "-" {
            return None;
        }
        return Some(Order::Launch {
            seat,
            claim: (*claim).to_owned(),
            choice: PreparedLaunch {
                game: GameRef::decode(game)?,
                save,
                pads,
                expected: [one, two, three, four].map(|value| (*value).to_owned()),
                person: if *person == "-" {
                    String::new()
                } else {
                    (*person).to_owned()
                },
            },
        });
    }
    if line == "seats" {
        return Some(Order::Seats);
    }
    if let Some(rest) = line.strip_prefix("owner ") {
        let seat: u8 = rest.trim().parse().ok()?;
        if seat == 0 {
            return Some(Order::SetOwner(None));
        }
        return PlayerSlot::new(seat)
            .ok()
            .map(|seat| Order::SetOwner(Some(seat)));
    }
    let rest = line.strip_prefix("decides ")?;
    let seat: u8 = rest.trim().parse().ok()?;
    PlayerSlot::new(seat).ok().map(Order::MayDecide)
}

/// Le temps qu'une connexion a pour dire ce qu'elle veut, et pour lire la
/// réponse.
///
/// Sans lui, une seule connexion qui n'envoie jamais de fin de ligne gelait ce
/// port pour toujours: les ordres sont servis un par un, et `read_line` attend
/// sans limite. Reproduit le 19 août 2026 sur cette machine, avec zéro octet
/// envoyé, et le siège du propriétaire ne pouvait plus changer.
///
/// Deux secondes, et pas moins: le plan de contrôle est sur la même machine,
/// donc un ordre normal met des microsecondes, mais une machine chargée peut
/// faire attendre un ordonnancement. Ce qui reste après ce délai est borné et se
/// répare tout seul, là où avant rien ne se réparait.
const SAY_WITHIN: Duration = Duration::from_secs(2);

/// Ce qu'on accepte de lire avant de refuser.
///
/// Un lancement contient cinq attributions de 53 octets au maximum, les quatre
/// appareils et les numéros du jeu et de la sauvegarde. Au 6 septembre 2026,
/// sa forme maximale occupe 293 octets avec le saut de ligne. La borne de 320
/// couvre cette forme sans accepter une ligne qui grossit sans fin.
///
/// **Ce calcul était faux depuis le 12 septembre 2026**, trouvé le 21 novembre
/// en mesurant la ligne au lieu de la recompter. L'identité de qui lance s'est
/// ajoutée à la fin, jusqu'à 64 octets: la forme maximale faisait donc 358
/// octets. Une ligne plus longue que la borne était coupée, et la coupe tombait
/// dans ce dernier champ. La ligne restait lisible, et le worker rangeait la
/// partie sous une identité tronquée, sans un mot. Les attributions réelles
/// sont plus courtes que leur maximum, ce qui l'a caché: aucune soirée ne l'a
/// montré.
///
/// Le même jour, le jeu passe d'une position de trois chiffres au plus à une
/// clé: `k` et 510 chiffres hexadécimaux pour un nom de 255 octets. La forme
/// maximale fait alors 866 octets avec son saut de ligne.
///
/// Le 8 décembre 2026, le champ « sauvegarde » gagne son numéro (sauvegardes
/// multiples): `2-99` ou `0-99` au lieu de `2`, trois octets de plus. La forme
/// maximale fait 869 octets avec son saut de ligne, mesurée par
/// `the_longest_launch_fits_and_one_byte_more_does_not` et par le vecteur
/// partagé avec le salon (`save-field-vectors.json`). La borne est EXACTEMENT
/// celle-là, et une ligne qui l'atteint sans son saut de ligne est refusée (voir
/// `serve`): c'est ce second refus qui empêche toute coupe de passer pour une
/// ligne entière, quelle que soit la borne.
const ORDER_MAX: u64 = 869;

/// Répond à `decides <place>`.
///
/// Une fonction plutôt qu'une valeur, parce que la réponse dépend de QUAND on
/// pose la question: le propriétaire s'absente tout seul, sans que personne
/// n'envoie rien. La règle elle-même vit dans `browser`, avec les horodatages
/// qu'elle lit, et n'est pas réécrite ici: deux exemplaires d'une règle
/// finissent par répondre différemment à la même question.
pub type Launcher = Box<dyn Fn(PlayerSlot, &str, PreparedLaunch) -> bool + Send>;

/// Interroge la règle actuelle du worker.
pub type Decider = Box<dyn Fn(PlayerSlot) -> bool + Send>;

/// Interroge le verrou personnel tenu par ce worker.
pub type SaveLockProbe = Box<dyn Fn(u64, u64) -> bool + Send>;

/// Écoute les ordres du plan de contrôle jusqu'à l'arrêt du processus.
///
/// # Errors
/// [`TransportError::Bind`] si le port est pris.
pub fn serve(
    address: SocketAddr,
    owner: OwnerSeat,
    decides: Decider,
    seats: Box<dyn Fn() -> [String; 4] + Send>,
    launch: Launcher,
    stop: Box<dyn Fn([String; 4]) -> bool + Send>,
    save_lock: SaveLockProbe,
) -> Result<JoinHandle<()>, TransportError> {
    let listener =
        TcpListener::bind(address).map_err(|source| TransportError::Bind { address, source })?;
    let bound = listener
        .local_addr()
        .map_err(|source| TransportError::Accept { source })?;
    tracing::info!(%bound, "control listener ready");

    std::thread::Builder::new()
        .name("worker-control".to_owned())
        .spawn(move || {
            for stream in listener.incoming() {
                let Ok(mut stream) = stream else { continue };
                // Les deux sens sont bornés. La lecture pour la raison écrite
                // sur `SAY_WITHIN`; l'écriture parce qu'un client qui ne lit
                // jamais sa réponse remplirait le tampon du noyau et bloquerait
                // `write_all` exactement de la même façon.
                let _ = stream.set_read_timeout(Some(SAY_WITHIN));
                let _ = stream.set_write_timeout(Some(SAY_WITHIN));
                let mut line = String::new();
                let read = BufReader::new(
                    match stream.try_clone() {
                        Ok(copy) => copy,
                        Err(_) => continue,
                    }
                    .take(ORDER_MAX),
                )
                .read_line(&mut line);
                // Une ligne sans son saut de ligne est une ligne coupée par la
                // borne, ou abandonnée par un client parti. Ni l'une ni l'autre
                // n'est un ordre: sa fin manque, et c'est la fin qui nomme la
                // personne dont la partie sera écrite.
                let whole = line.ends_with('\n');
                let answer = read
                    .ok()
                    .filter(|_| whole)
                    .and_then(|_| parse(&line))
                    .map_or_else(
                        || {
                            tracing::warn!(line = line.trim(), "an order we do not understand");
                            "no\n".to_owned()
                        },
                        |order| match order {
                            Order::Stop(expected) => {
                                if stop(expected) { "ok\n" } else { "no\n" }.to_owned()
                            }
                            Order::Launch {
                                seat,
                                claim,
                                choice,
                            } => {
                                if launch(seat, &claim, choice) {
                                    "ok\n".to_owned()
                                } else {
                                    "no\n".to_owned()
                                }
                            }
                            Order::SetOwner(seat) => {
                                if let Ok(mut held) = owner.lock() {
                                    if *held != seat {
                                        tracing::info!(
                                            seat = seat.map_or(0, PlayerSlot::get),
                                            "the room's owner changed"
                                        );
                                    }
                                    *held = seat;
                                }
                                "ok\n".to_owned()
                            }
                            // `yes`/`no` et pas `ok`: une réponse à une question ne
                            // doit pas ressembler à un accusé de réception, sinon un
                            // client qui teste `== "ok"` lit « refusé » comme
                            // « accepté ».
                            Order::MayDecide(seat) => {
                                if decides(seat) {
                                    "yes\n".to_owned()
                                } else {
                                    "no\n".to_owned()
                                }
                            }
                            Order::Seats => format!("{}\n", seats().join(" ")),
                            Order::HoldsSaveLock { dev, ino } => {
                                if save_lock(dev, ino) { "yes\n" } else { "no\n" }.to_owned()
                            }
                        },
                    );
                let _ = stream.write_all(answer.as_bytes());
            }
        })
        .map_err(|source| TransportError::Accept { source })
}

#[cfg(test)]
#[expect(
    clippy::unwrap_used,
    reason = "a panic IS the failure signal in a test"
)]
mod tests {
    use super::*;

    #[test]
    fn a_stop_requires_all_four_assignments() {
        assert_eq!(
            parse("stop - - - -"),
            Some(Order::Stop(std::array::from_fn(|_| "-".into())))
        );
        for malformed in [
            "stop",
            "stop - - -",
            "stop - - - - -",
            "stop - - -\nlaunch 1",
        ] {
            assert_eq!(parse(malformed), None);
        }
    }

    #[test]
    fn a_prepared_launch_crosses_the_real_control_port() {
        let owner = Arc::new(Mutex::new(None));
        let server = Arc::new(
            crate::browser::BrowserServer::start(
                "127.0.0.1:0".parse().unwrap(),
                "test",
                "{}".into(),
                Arc::from(Vec::new()),
                PlayerSlot::new(4).unwrap(),
                &owner,
            )
            .unwrap(),
        );
        let stream = std::net::TcpStream::connect(server.address()).unwrap();
        stream
            .set_read_timeout(Some(Duration::from_secs(3)))
            .unwrap();
        let (mut input, _) = tungstenite::client(
            format!("ws://{}/input?identity=1", server.address()),
            stream,
        )
        .unwrap();
        assert!(matches!(
            input.read().unwrap(),
            tungstenite::Message::Binary(_)
        ));
        let receipt_message = input.read().unwrap().into_text().unwrap();
        let claim = receipt_message.strip_prefix("seat ").unwrap();
        assert_eq!(input.read().unwrap().into_text().unwrap(), "pad 0");
        let temporary = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = temporary.local_addr().unwrap();
        drop(temporary);
        let deciding = Arc::clone(&server);
        let seated = Arc::clone(&server);
        let launching = Arc::clone(&server);
        let stopping = Arc::clone(&server);
        serve(
            address,
            owner,
            Box::new(move |seat| deciding.may_decide(seat)),
            Box::new(move || seated.seat_receipts()),
            Box::new(move |seat, claim, choice| launching.prepare_launch(seat, claim, choice)),
            Box::new(move |expected| stopping.request_stop(&expected)),
            Box::new(|dev, ino| (dev, ino) == (42, 71)),
        )
        .unwrap();
        let receipts = server.seat_receipts();
        assert_eq!(ask(address, "seats\n"), Some(receipts.join(" ")));
        assert_eq!(ask(address, "save-lock 42 71\n"), Some("yes".into()));
        assert_eq!(ask(address, "save-lock 42 72\n"), Some("no".into()));
        assert_eq!(ask(address, "save-lock +42 71\n"), Some("no".into()));
        assert_eq!(ask(address, "stop - - - -\n"), Some("no".into()));
        assert!(!server.stop_requested());
        assert_eq!(
            ask(
                address,
                &format!("launch 1 {claim} 2 1 0 1 2 3 - - - - -\n")
            ),
            Some("no".into())
        );
        assert!(server.take_prepared_launch().is_none());
        assert_eq!(
            ask(
                address,
                &format!("launch 1 {claim} 2 1 0 1 2 3 {} -\n", receipts.join(" "))
            ),
            Some("no".into())
        );
        assert!(server.take_prepared_launch().is_none());
        assert!(server.set_save_catalogue(|| vec![false, false, true]));
        assert_eq!(
            ask(
                address,
                &format!("launch 1 {claim} 2 1 0 1 2 3 {} -\n", receipts.join(" "))
            ),
            Some("ok".into())
        );
        assert_eq!(
            server.take_prepared_launch(),
            Some((
                2,
                PreparedLaunch {
                    game: GameRef::Position(2),
                    save: SaveChoice::Unlocked,
                    pads: [0, 1, 2, 3],
                    expected: receipts.clone(),
                    person: String::new()
                }
            ))
        );
        assert_eq!(
            ask(address, &format!("stop {}\n", receipts.join(" "))),
            Some("ok".into())
        );
        assert!(server.stop_requested());
        assert!(server.rom_wanted());
        input.close(None).unwrap();
    }

    #[test]
    fn a_launch_carries_every_choice_and_every_confirmed_assignment() {
        let claim = receipt(1);
        let line = format!("launch 1 {claim} 255 1 0 1 2 3 {claim} - - - -\n");
        assert_eq!(
            parse(&line),
            Some(Order::Launch {
                seat: PlayerSlot::new(1).unwrap(),
                claim: claim.clone(),
                choice: PreparedLaunch {
                    game: GameRef::Position(255),
                    save: SaveChoice::Unlocked,
                    pads: [0, 1, 2, 3],
                    expected: [claim, "-".into(), "-".into(), "-".into()],
                    person: String::new()
                }
            })
        );
        for bad in [
            line.replace("0 1 2 3", "0 1 2 5"),
            line.replace("255 1", "256 1"),
            // Trois, et plus deux: l'emplacement personnel a pris le code 2 le
            // 12 septembre 2026, et ce jumeau l'a signalé plutôt que de laisser
            // passer un emplacement inconnu.
            line.replace("255 1", "255 3"),
            // Un numéro de 2 à 99 sans personne: le dernier champ vaut `-`.
            line.replace("255 1", "255 2-3"),
            line.replace("255 1", "255 0-99"),
            line.replace("launch 1", "launch 0"),
            line.replace(" - - -", " - -"),
            format!("{line}extra"),
        ] {
            assert!(parse(&bad).is_none(), "accepted {bad}");
        }
    }

    /// La clé traverse la ligne en hexadécimal, espaces et accents compris, et
    /// revient telle qu'elle est partie.
    #[test]
    fn a_launch_can_name_its_game_by_key() {
        let claim = receipt(1);
        let key = GameKey::new("Mario Party 4 (Europe) (Rev 2) é.rvz").unwrap();
        let field = GameRef::Key(key.clone()).encode();
        assert!(field.starts_with('k') && !field.contains(' '), "{field}");
        let line = format!("launch 1 {claim} {field} 2 0 0 0 0 {claim} - - - kitaru\n");
        let Some(Order::Launch { choice, .. }) = parse(&line) else {
            panic!("la ligne avec une clé n'a pas été comprise: {line}");
        };
        assert_eq!(choice.game, GameRef::Key(key));
        assert_eq!(choice.person, "kitaru");
    }

    /// Le jumeau: ce qui n'est pas un nom de fichier n'est pas une clé, même
    /// bien encodé. `../x` et un chemin absolu ne passent pas la ligne.
    #[test]
    fn a_path_cannot_cross_the_launch_line() {
        // Écrit à la main: `GameKey` refuserait justement ces noms-là.
        let hex = |raw: &str| {
            raw.bytes().fold(String::from("k"), |mut out, byte| {
                use std::fmt::Write as _;
                let _ = write!(out, "{byte:02x}");
                out
            })
        };
        for field in [
            hex("../x"),
            hex("/etc/shadow"),
            hex(".."),
            hex(""),
            "k6".to_owned(),
            "kzz".to_owned(),
            // Des octets qui ne sont pas de l'UTF-8.
            "kff".to_owned(),
            "+3".to_owned(),
            "-1".to_owned(),
            "256".to_owned(),
        ] {
            assert_eq!(GameRef::decode(&field), None, "accepté: {field}");
        }
        assert_eq!(GameRef::decode("7"), Some(GameRef::Position(7)));
    }

    /// Le jumeau de la personne: le même numéro, avec quelqu'un, passe et
    /// garde son numéro.
    #[test]
    fn a_numbered_save_crosses_the_line_with_its_person() {
        let claim = receipt(1);
        for (field, wanted) in [("2-3", "2-3"), ("0-99", "0-99"), ("2", "2"), ("0", "0")] {
            let line = format!("launch 1 {claim} 7 {field} 0 0 0 0 {claim} - - - ana\n");
            let Some(Order::Launch { choice, .. }) = parse(&line) else {
                panic!("refusé: {line}");
            };
            assert_eq!(choice.save.to_string(), wanted);
            assert_eq!(choice.person, "ana");
        }
        // Le n°1 et tout débloqué n'exigent personne, comme avant les numéros.
        for field in ["0", "1", "2"] {
            let line = format!("launch 1 {claim} 7 {field} 0 0 0 0 {claim} - - - -\n");
            assert!(parse(&line).is_some(), "{line}");
        }
    }

    /// La borne de lecture couvre la plus longue ligne possible, et pas plus
    /// d'une clé trop longue d'un octet.
    #[test]
    fn the_longest_launch_fits_and_one_byte_more_does_not() {
        let claim = format!("{}-{}", "f".repeat(32), "9".repeat(20));
        assert_eq!(claim.len(), 53);
        let longest = GameKey::new(&"é".repeat(127)).unwrap();
        assert_eq!(longest.as_str().len(), 254);
        let longest = GameKey::new(&format!("{}a", longest.as_str())).unwrap();
        let line = |field: &str, save: &str| {
            format!(
                "launch 4 {claim} {field} {save} 4 4 4 4 {claim} {claim} {claim} {claim} {}\n",
                "p".repeat(64)
            )
        };
        let key = GameRef::Key(longest).encode();
        let widest = line(&key, "2-99");
        assert_eq!(widest.len(), 869);
        assert_eq!(widest.len() as u64, ORDER_MAX);
        assert!(parse(&widest).is_some());
        assert_eq!(line(&key, "0-99").len(), 869);
        // La forme maximale d'avant les numéros, trois octets de moins.
        assert_eq!(line(&key, "2").len(), 866);
        // L'ancienne forme maximale, celle que la borne de 320 coupait.
        assert_eq!(line("255", "2").len(), 358);
        let too_long = line(&format!("k{}", "61".repeat(GameKey::MAX_BYTES + 1)), "2-99");
        assert!(parse(&too_long).is_none());
    }

    /// Les vecteurs que le salon lit aussi (contrats.md §2.6).
    fn save_field_vectors() -> serde_json::Value {
        serde_json::from_str(include_str!("../../protocol/save-field-vectors.json")).unwrap()
    }

    /// Une liste lue commence par affirmer qu'elle n'est pas vide.
    fn listed(vectors: &serde_json::Value, key: &str, at_least: usize) -> Vec<serde_json::Value> {
        let list = vectors[key].as_array().unwrap().clone();
        assert!(list.len() >= at_least, "{key}: {} seulement", list.len());
        list
    }

    /// Ce qu'une ligne des vecteurs doit donner, champ par champ.
    fn launch_of(line: &serde_json::Value) -> (PlayerSlot, String, PreparedLaunch) {
        let text = |value: &serde_json::Value| value.as_str().unwrap().to_owned();
        let four = |key: &str| -> [serde_json::Value; 4] {
            line[key].as_array().unwrap().clone().try_into().unwrap()
        };
        let mut save = line["code"].as_u64().unwrap().to_string();
        if let Some(number) = line["numero"].as_u64().filter(|n| *n > 1) {
            save = format!("{save}-{number}");
        }
        (
            PlayerSlot::new(u8::try_from(line["place"].as_u64().unwrap()).unwrap()).unwrap(),
            text(&line["recu"]),
            PreparedLaunch {
                game: GameRef::Key(GameKey::new(line["cle"].as_str().unwrap()).unwrap()),
                save: SaveChoice::parse(&save).unwrap(),
                person: line["personne"].as_str().unwrap_or_default().to_owned(),
                pads: four("manettes").map(|pad| u8::try_from(pad.as_u64().unwrap()).unwrap()),
                expected: four("attendus").map(|claim| text(&claim)),
            },
        )
    }

    /// Chaque ligne des vecteurs donne ses champs, et la première fait
    /// exactement la borne. Chaque ligne refusée l'est.
    #[test]
    fn the_launch_lines_of_the_shared_vectors() {
        let vectors = save_field_vectors();
        let lines = listed(&vectors, "lignes", 3);
        for line in &lines {
            let (seat, claim, choice) = launch_of(line);
            assert_eq!(
                parse(line["texte"].as_str().unwrap()),
                Some(Order::Launch {
                    seat,
                    claim,
                    choice
                }),
                "{}",
                line["note"]
            );
        }
        assert_eq!(lines[0]["texte"].as_str().unwrap().len() as u64, ORDER_MAX);
        for refused in listed(&vectors, "lignes_refusees", 1) {
            assert_eq!(
                parse(refused["texte"].as_str().unwrap()),
                None,
                "{}",
                refused["pourquoi"]
            );
        }
    }

    /// Chaque champ refusé l'est à sa place sur la ligne.
    ///
    /// Sauf ceux qui portent un blanc, ou rien: la ligne se découpe aux blancs,
    /// donc ` 2` y devient le champ `2`, et `""` fait disparaître le champ.
    /// Leur refus est celui de `SaveChoice::parse`, essayé dans le protocole.
    #[test]
    fn the_refused_save_fields_are_refused_on_the_line() {
        let vectors = save_field_vectors();
        let base = vectors["lignes"][1]["texte"].as_str().unwrap();
        assert!(parse(base).is_some(), "la ligne de base doit être un ordre");
        assert!(base.contains(" 2-3 "));
        let fields = vectors["champs"]["refuses"].as_array().unwrap();
        let on_the_line: Vec<_> = fields
            .iter()
            .map(|field| field.as_str().unwrap())
            .filter(|field| !field.is_empty() && !field.contains(char::is_whitespace))
            .collect();
        assert_eq!(fields.len() - on_the_line.len(), 5);
        assert!(on_the_line.len() >= 26);
        for field in on_the_line {
            let line = base.replacen(" 2-3 ", &format!(" {field} "), 1);
            assert_eq!(parse(&line), None, "accepté: {field:?}");
        }
    }

    /// Un port qui retient ce que le worker aurait reçu, pour juger la lecture
    /// elle-même plutôt que le reste du lancement.
    fn a_port_that_records_launches() -> (SocketAddr, Arc<Mutex<Vec<PreparedLaunch>>>) {
        let received = Arc::new(Mutex::new(Vec::new()));
        let kept = Arc::clone(&received);
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        drop(listener);
        serve(
            address,
            Arc::new(Mutex::new(None)),
            Box::new(|_| true),
            Box::new(|| std::array::from_fn(|_| "-".to_owned())),
            Box::new(move |_, _, choice| {
                kept.lock().unwrap().push(choice);
                true
            }),
            Box::new(|_| false),
            Box::new(|_, _| false),
        )
        .unwrap();
        (address, received)
    }

    fn widest_launch(game: &str, person: &str) -> String {
        let claim = format!("{}-{}", "f".repeat(32), "9".repeat(20));
        format!("launch 4 {claim} {game} 2-99 4 4 4 4 {claim} {claim} {claim} {claim} {person}\n")
    }

    /// Rouge d'abord: avec la borne de 320 d'avant, la ligne de 358 octets
    /// arrivait coupée, et le worker recevait une identité de 26 caractères au
    /// lieu de 64. Elle passait pourtant l'analyse: le dernier champ était
    /// simplement plus court.
    ///
    /// Depuis les numéros de sauvegarde, la plus longue ligne porte `2-99`, et
    /// la borne d'avant, 866, la coupait de trois octets: la ligne arrivait
    /// sans son saut de ligne, et le worker répondait `no`.
    #[test]
    fn the_longest_legal_launch_reaches_the_worker_whole() {
        let (address, received) = a_port_that_records_launches();
        let person = "p".repeat(64);
        let key = GameRef::Key(GameKey::new(&"é".repeat(127)).unwrap()).encode() + "61";

        // Chaque forme jugée sur ce que le worker a REÇU, tout de suite après
        // son envoi: une réponse « ok » ne prouve pas que la ligne est arrivée
        // entière, c'était justement le défaut.
        for game in ["255", key.as_str()] {
            let answer = ask(address, &widest_launch(game, &person));
            let arrived = received.lock().unwrap().pop();
            assert_eq!(
                arrived.as_ref().map(|launch| launch.person.len()),
                Some(person.len()),
                "une identité est arrivée tronquée, ou pas du tout, pour {} octets",
                widest_launch(game, &person).len()
            );
            assert_eq!(answer.as_deref(), Some("ok"));
        }
        // La plus longue ligne des vecteurs, telle que le salon l'envoie.
        let vectors = save_field_vectors();
        let longest = &vectors["lignes"][0];
        let text = longest["texte"].as_str().unwrap();
        assert_eq!(text.len(), 869);
        let answer = ask(address, text);
        let arrived = received.lock().unwrap().pop();
        assert_eq!(arrived, Some(launch_of(longest).2), "{} octets", text.len());
        assert_eq!(answer.as_deref(), Some("ok"));
    }

    /// Le jumeau: une ligne trop longue est refusée, et pas raccourcie jusqu'à
    /// redevenir lisible. Celle-ci porte un quinzième champ, donc n'est pas un
    /// ordre. La borne tombe juste après l'identité: sans le refus d'une ligne
    /// sans fin, le champ de trop disparaîtrait avec la coupe, et ce qui reste
    /// serait un lancement valide que personne n'a écrit.
    #[test]
    fn a_line_cut_by_the_bound_is_not_an_order() {
        let (address, received) = a_port_that_records_launches();
        let key = GameRef::Key(GameKey::new(&"é".repeat(127)).unwrap()).encode() + "61";
        let cut = widest_launch(&key, &format!("{} {}", "p".repeat(64), "x".repeat(40)));
        assert!(cut.len() as u64 > ORDER_MAX);
        // La condition qui rend le jumeau utile, vérifiée: la coupe laisse une
        // ligne que l'analyse accepterait.
        let kept = usize::try_from(ORDER_MAX).unwrap();
        assert!(
            parse(&cut[..kept]).is_some(),
            "la coupe ne retombe pas sur un ordre"
        );
        assert!(parse(&cut).is_none());

        assert_eq!(ask(address, &cut).as_deref(), Some("no"));
        assert!(
            received.lock().unwrap().is_empty(),
            "une ligne coupée a été obéie"
        );
    }

    /// Le défaut de la position, sur le vrai port: le salon tient la clé d'un
    /// jeu, la bibliothèque a gagné un fichier qui se range avant lui, et la
    /// clé désigne toujours ce jeu. Une clé inconnue est refusée.
    #[test]
    fn a_key_launch_lands_on_its_game_after_the_library_changed() {
        let owner = Arc::new(Mutex::new(None));
        // La bibliothèque APRÈS l'ajout: « Animal » s'est rangé devant « Zelda ».
        let catalogue = r#"{"players":4,"current":null,"roms":[{"name":"Animal","console":"gc","key":"Animal.rvz"},{"name":"Zelda","console":"gc","key":"Zelda.rvz"}]}"#;
        let server = Arc::new(
            crate::browser::BrowserServer::start(
                "127.0.0.1:0".parse().unwrap(),
                "test",
                catalogue.into(),
                Arc::from(Vec::new()),
                PlayerSlot::new(4).unwrap(),
                &owner,
            )
            .unwrap(),
        );
        let stream = std::net::TcpStream::connect(server.address()).unwrap();
        stream
            .set_read_timeout(Some(Duration::from_secs(3)))
            .unwrap();
        let (mut input, _) = tungstenite::client(
            format!("ws://{}/input?identity=1", server.address()),
            stream,
        )
        .unwrap();
        let _room = input.read().unwrap();
        let receipt_message = input.read().unwrap().into_text().unwrap();
        let claim = receipt_message.strip_prefix("seat ").unwrap().to_owned();
        let _pad = input.read().unwrap();
        let receipts = server.seat_receipts().join(" ");
        let launch = |field: &str| format!("launch 1 {claim} {field} 0 0 0 0 0 {receipts} -\n");
        let choice_for = |game: &GameRef| match parse(&launch(&game.encode())) {
            Some(Order::Launch { choice, .. }) => choice,
            other => panic!("la ligne n'a pas été comprise: {other:?}"),
        };
        let one = PlayerSlot::new(1).unwrap();
        let absent = GameRef::Key(GameKey::new("Absent.rvz").unwrap());
        assert!(!server.prepare_launch(one, &claim, choice_for(&absent)));
        assert!(
            server.take_prepared_launch().is_none(),
            "une clé inconnue ne lance rien"
        );
        let held = GameRef::Key(GameKey::new("Zelda.rvz").unwrap());
        assert!(server.prepare_launch(one, &claim, choice_for(&held)));
        let (position, accepted) = server.take_prepared_launch().unwrap();
        assert_eq!(position, 1, "Zelda, et pas le jeu qui a pris sa place");
        assert_eq!(accepted.game, held);
        input.close(None).unwrap();
    }

    #[test]
    fn an_order_names_a_seat_or_nobody() {
        let two = Order::SetOwner(Some(PlayerSlot::new(2).unwrap()));
        assert_eq!(parse("owner 2\n"), Some(two));
        assert_eq!(parse("owner 0\n"), Some(Order::SetOwner(None)));
        // Sans saut de ligne, et avec des espaces autour: ce qui arrive d'une
        // socket n'est pas toujours ce qu'on a écrit.
        let four = Order::SetOwner(Some(PlayerSlot::new(4).unwrap()));
        assert_eq!(parse("  owner 4  "), Some(four));
    }

    #[test]
    fn a_question_about_a_seat_is_not_an_order_about_it() {
        // Les deux messages portent une place et ne veulent pas dire la même
        // chose. Les confondre ferait qu'une simple QUESTION changerait qui
        // décide, ce qui est exactement le pouvoir que ce port ne doit pas
        // donner deux fois.
        let asked = Order::MayDecide(PlayerSlot::new(3).unwrap());
        assert_eq!(parse("decides 3\n"), Some(asked));
        assert_ne!(parse("decides 3\n"), parse("owner 3\n"));
    }

    /// Le jumeau: `owner 0` veut dire personne, `decides 0` ne veut rien dire.
    /// Une place est `1..=4`, et il n'y a personne à interroger au numéro zéro.
    #[test]
    fn nobody_is_a_valid_owner_but_not_a_valid_question() {
        assert_eq!(parse("owner 0"), Some(Order::SetOwner(None)));
        assert!(parse("decides 0").is_none());
    }

    /// Le jumeau négatif. Sans lui, une lecture qui rendrait toujours `Some`
    /// passerait les lignes du dessus, et n'importe quoi arrivant sur ce port
    /// changerait qui décide.
    #[test]
    fn anything_else_is_not_an_order() {
        for line in [
            "",
            "owner",
            "owner x",
            "owner 5",
            "owner -1",
            "owner 2 3",
            "hello",
            "OWNER 2",
            "decides",
            "decides x",
            "decides 5",
            "decides -1",
            "DECIDES 2",
        ] {
            assert!(parse(line).is_none(), "accepted {line:?}");
        }
    }

    /// Ouvre une écoute sur un port libre et rend son adresse.
    fn a_listening_port(owner: &OwnerSeat) -> SocketAddr {
        a_listening_port_where(owner, Box::new(|_| true))
    }

    /// La même, en disant ce que le worker répond à `decides`.
    fn a_listening_port_where(owner: &OwnerSeat, decides: Decider) -> SocketAddr {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        drop(listener);
        serve(
            address,
            Arc::clone(owner),
            decides,
            Box::new(|| std::array::from_fn(|_| "-".to_owned())),
            Box::new(|_, _, _| false),
            Box::new(|_| false),
            Box::new(|_, _| false),
        )
        .unwrap();
        address
    }

    /// Se connecte en réessayant: la liaison est faite dans un autre fil, donc
    /// dormir une durée choisie au hasard rendrait le test capricieux.
    fn connected(address: SocketAddr) -> std::net::TcpStream {
        for _ in 0..50 {
            if let Ok(open) = std::net::TcpStream::connect(address) {
                return open;
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        panic!("le port n'a jamais accepté de connexion");
    }

    /// Envoie un ordre et rend la réponse, en refusant d'attendre pour toujours.
    ///
    /// Le délai est du côté CLIENT, et c'est tout l'intérêt: sans lui, un port
    /// gelé ferait pendre le test au lieu de le faire échouer, et un test qui
    /// pend est un test qu'on finit par retirer.
    fn ask(address: SocketAddr, order: &str) -> Option<String> {
        ask_within(address, order, Duration::from_secs(10))
    }

    /// La même chose, avec le délai choisi par l'appelant.
    fn ask_within(address: SocketAddr, order: &str, patience: Duration) -> Option<String> {
        let mut stream = connected(address);
        stream.set_read_timeout(Some(patience)).ok()?;
        stream.write_all(order.as_bytes()).ok()?;
        let mut answer = String::new();
        BufReader::new(&stream).read_line(&mut answer).ok()?;
        Some(answer.trim().to_owned())
    }

    /// Rouge d'abord: retirer `set_read_timeout` de `serve` fait échouer
    /// celui-ci sur un délai dépassé, exactement comme la salle réelle le
    /// faisait le 19 août 2026.
    #[test]
    fn a_connection_that_says_nothing_does_not_freeze_the_port() {
        let owner: OwnerSeat = Arc::new(Mutex::new(None));
        let address = a_listening_port(&owner);
        assert_eq!(ask(address, "owner 1\n").as_deref(), Some("ok"));

        // Une seule connexion, et pas un octet dedans. Elle reste ouverte
        // pendant tout ce qui suit.
        let mute = connected(address);

        assert_eq!(
            ask(address, "owner 3\n").as_deref(),
            Some("ok"),
            "un ordre légitime doit passer pendant qu'une connexion muette traîne"
        );
        assert_eq!(*owner.lock().unwrap(), Some(PlayerSlot::new(3).unwrap()));
        drop(mute);
    }

    /// Le second défaut du même endroit: `read_line` remplissait une `String`
    /// sans borne. Ici on envoie beaucoup plus que la borne sans jamais de saut
    /// de ligne, et le port doit refuser au lieu d'attendre la suite.
    #[test]
    fn an_endless_line_is_refused_rather_than_swallowed() {
        let owner: OwnerSeat = Arc::new(Mutex::new(Some(PlayerSlot::new(2).unwrap())));
        let address = a_listening_port(&owner);

        // Le délai du client est PLUS COURT que celui du serveur, et c'est ce
        // qui rend la borne observable. Avec elle, la lecture s'arrête à 64
        // octets et la réponse part tout de suite. Sans elle, le serveur attend
        // un saut de ligne qui n'arrive jamais et ne répond qu'au bout de
        // `SAY_WITHIN`, donc après que le client a renoncé.
        assert!(
            SAY_WITHIN > Duration::from_secs(1),
            "sinon la mesure ci-dessous ne mesure rien"
        );
        assert_eq!(
            ask_within(address, &"o".repeat(4096), Duration::from_secs(1)).as_deref(),
            Some("no"),
            "au-delà de la borne, l'ordre n'est pas compris, et il l'est tout de suite"
        );
        // Et il n'a rien changé: ne pas comprendre veut dire ne rien faire.
        assert_eq!(*owner.lock().unwrap(), Some(PlayerSlot::new(2).unwrap()));
    }

    /// Ce que le plan de contrôle demande avant de relayer « je change de jeu ».
    ///
    /// L'essai existe parce que la règle vivait à DEUX endroits: le worker
    /// laissait quelqu'un lancer un jeu quand le propriétaire s'était absenté,
    /// et le plan de contrôle refusait de prévenir les autres, avec sa propre
    /// idée du propriétaire, qui ne connaît pas les absences. Résultat: celui
    /// qui cliquait voyait son écran de chargement, et tous les autres dix
    /// secondes de noir.
    #[test]
    fn the_listener_answers_whether_a_seat_may_decide() {
        let owner: OwnerSeat = Arc::new(Mutex::new(None));
        let address = a_listening_port_where(&owner, Box::new(|seat| seat.get() == 3));

        assert_eq!(asked(address, "decides 3\n"), "yes");
        // Le jumeau: une écoute qui répondrait toujours `yes` laisserait
        // n'importe quelle page poser un écran de chargement sur celui des
        // autres, ce qui est la raison d'être du contrôle.
        assert_eq!(asked(address, "decides 2\n"), "no");
    }

    /// Une question ne doit pas nommer un propriétaire au passage.
    #[test]
    fn asking_the_question_changes_nothing() {
        let owner: OwnerSeat = Arc::new(Mutex::new(None));
        let address = a_listening_port_where(&owner, Box::new(|_| true));

        assert_eq!(asked(address, "decides 4\n"), "yes");

        assert_eq!(
            *owner.lock().unwrap(),
            None,
            "une question a changé qui décide"
        );
    }

    /// Envoie une ligne et rend la réponse, sans le saut de ligne.
    fn asked(address: SocketAddr, line: &str) -> String {
        let mut stream = connected(address);
        stream.write_all(line.as_bytes()).unwrap();
        let mut back = String::new();
        BufReader::new(&mut stream).read_line(&mut back).unwrap();
        back.trim().to_owned()
    }

    #[test]
    fn the_listener_takes_an_order_and_answers() {
        let owner: OwnerSeat = Arc::new(Mutex::new(None));
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        drop(listener);
        serve(
            address,
            Arc::clone(&owner),
            Box::new(|_| true),
            Box::new(|| std::array::from_fn(|_| "-".to_owned())),
            Box::new(|_, _, _| false),
            Box::new(|_| false),
            Box::new(|_, _| false),
        )
        .unwrap();

        // La liaison est faite dans le fil, donc on réessaie plutôt que de
        // dormir une durée choisie au hasard.
        let mut stream = None;
        for _ in 0..50 {
            if let Ok(open) = std::net::TcpStream::connect(address) {
                stream = Some(open);
                break;
            }
            std::thread::sleep(std::time::Duration::from_millis(20));
        }
        let mut stream = stream.unwrap();
        stream.write_all(b"owner 3\n").unwrap();
        let mut answer = String::new();
        BufReader::new(&stream).read_line(&mut answer).unwrap();

        assert_eq!(answer.trim(), "ok");
        assert_eq!(*owner.lock().unwrap(), Some(PlayerSlot::new(3).unwrap()));
    }
}
