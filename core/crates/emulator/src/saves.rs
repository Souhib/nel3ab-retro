//! Sauvegardes personnelles et import partagé, choisis au démarrage.
//!
//! # Les choix
//!
//! Pour un compte identifié, chaque sauvegarde a un numéro de 1 à 99
//! ([`SaveChoice`], sauvegardes multiples). « Nouvelle partie n » et
//! « reprendre n » utilisent le même dossier personnel, celui du n°n. Le n°1
//! est le dossier d'avant les numéros, à l'octet près. Une nouvelle partie
//! sur un dossier qui existe déjà conserve l'ancienne progression dans un
//! historique, une seule fois par demande (voir [`crate::personal`]).
//! L'import « tout débloqué » reste partagé et n'est proposé qu'avec ses preuves
//! de disponibilité (voir [`crate::unlocked`]). Sans compte, la partie neuve
//! conserve l'ancien emplacement partagé, et un numéro de 2 à 99 n'a pas de
//! dossier.
//!
//! # Comment, sans rien demander à Dolphin
//!
//! Dolphin range les sauvegardes GameCube en fichiers `.gci` séparés, dans
//! `GC/<région>/Card A` sous son répertoire de session. Le choix se fait donc en
//! faisant POINTER ce dossier vers l'emplacement voulu, par un lien.
//!
//! Un lien plutôt qu'une copie, et c'est ce qui rend la persistance gratuite:
//! Dolphin écrit directement dans l'emplacement pendant qu'on joue, donc il n'y
//! a rien à recopier au bon moment, et rien à perdre si la salle s'arrête mal.
//!
//! Un lien plutôt qu'un réglage, aussi. Dolphin a peut-être une clé de
//! configuration pour ce dossier, mais je n'ai pas pu la vérifier sur cette
//! version, et une clé qu'on suppose est une clé qui ne marche pas en silence.
//! Le lien, lui, ne dépend d'aucune clé et vaut pour toutes les régions.

use std::path::{Path, PathBuf};

use nel3ab_protocol::{SaveChoice, SaveNumber};

use crate::error::EmulatorError;

/// Les régions sous lesquelles Dolphin peut ranger une carte.
///
/// Toutes reliées au même emplacement, parce que le worker ne sait pas de
/// quelle région est le jeu qu'il lance et n'a pas besoin de le savoir: une
/// seule partie tourne à la fois, donc une seule de ces trois sert.
const REGIONS: [&str; 3] = ["USA", "EUR", "JAP"];

/// Laquelle des sauvegardes d'un jeu.
///
/// Un type et pas une chaîne: une salle ne peut pas se retrouver à lancer un
/// jeu sur un emplacement mal orthographié.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Slot {
    /// Rien de débloqué: on commence le jeu comme à sa sortie.
    #[default]
    Fresh,
    /// Tout débloqué: personnages, circuits, coupes, modes.
    Unlocked,
    /// Celle de la personne qui lance, et d'elle seule.
    ///
    /// La variante ne porte PAS l'identité: un `Slot` voyage sur le fil sous
    /// forme de code, et une identité ne peut pas voyager par là sans être
    /// forgeable. Elle vient du salon, qui est le seul à la certifier, et se
    /// joint à l'emplacement au moment de composer le dossier. Sans elle, on
    /// retombe sur la partie neuve, ce qui n'efface rien.
    Person,
}

impl Slot {
    /// Le nom du dossier. Sans accent ni espace, parce que c'est un chemin.
    #[must_use]
    pub const fn folder(self) -> &'static str {
        match self {
            Self::Fresh => "neuve",
            Self::Unlocked => "debloquee",
            // Sans la personne, qui s'ajoute dans `folder_for`: ce nom-ci est
            // celui de la FAMILLE d'emplacements, pas d'un dossier réel.
            Self::Person => "joueur",
        }
    }

    /// Ce qu'on en dit à l'écran.
    #[must_use]
    pub const fn label(self) -> &'static str {
        match self {
            Self::Fresh => "partie neuve",
            Self::Unlocked => "tout débloqué",
            Self::Person => "reprendre",
        }
    }

    /// Comment il voyage sur le fil, et comment il en revient.
    #[must_use]
    pub const fn code(self) -> u8 {
        match self {
            Self::Fresh => 0,
            Self::Unlocked => 1,
            Self::Person => 2,
        }
    }

    /// Lit un code venu d'une page.
    ///
    /// Rend `Fresh` sur n'importe quoi d'autre plutôt qu'une erreur: le pire cas
    /// est alors de démarrer sur une partie neuve, ce qui n'efface rien et se
    /// corrige d'un clic. Refuser aurait laissé la salle sans jeu du tout.
    ///
    /// Pour le chemin direct de la page seulement, qui ne passe pas par le
    /// salon et ne porte ni personne ni numéro. Le salon envoie un
    /// [`SaveChoice`], lu strictement.
    #[must_use]
    pub const fn from_code(code: u8) -> Self {
        if code == Self::Unlocked.code() {
            Self::Unlocked
        } else if code == Self::Person.code() {
            Self::Person
        } else {
            Self::Fresh
        }
    }

    /// Le choix que ce code porte sur le chemin direct de la page: toujours le
    /// n°1, puisque ce chemin ne porte pas de numéro.
    #[must_use]
    pub const fn choice(self) -> SaveChoice {
        match self {
            Self::Fresh => SaveChoice::New(SaveNumber::FIRST),
            Self::Unlocked => SaveChoice::Unlocked,
            Self::Person => SaveChoice::Resume(SaveNumber::FIRST),
        }
    }
}

/// La famille d'un choix, numéro oublié: ce que [`crate::unlocked`] vérifie.
impl From<SaveChoice> for Slot {
    fn from(choice: SaveChoice) -> Self {
        match choice {
            SaveChoice::New(_) => Self::Fresh,
            SaveChoice::Unlocked => Self::Unlocked,
            SaveChoice::Resume(_) => Self::Person,
        }
    }
}

/// Ce que rend `key` quand il ne reste rien de lisible.
///
/// Nommé plutôt qu'écrit deux fois: c'est aussi ce que `folder_for` doit
/// REFUSER, sans quoi deux identités illisibles partageraient un dossier.
const NO_NAME: &str = "sans-nom";

/// La clé sous laquelle les sauvegardes d'un jeu sont rangées.
///
/// Tirée du NOM DE FICHIER de la ROM, comme le choix de jeu lui-même, et pour la
/// même raison: le titre affiché a le droit de changer quand les règles de
/// nettoyage s'améliorent, et une sauvegarde qui cesserait de correspondre parce
/// qu'un titre a perdu une parenthèse serait une soirée perdue.
///
/// Tout ce qui n'est ni lettre ni chiffre devient un tiret, et les tirets ne
/// s'accumulent pas. Ça rend le nom lisible dans un `ls`, et surtout ça rend un
/// `..` impossible à écrire: une ROM appelée `../../etc` donne `etc`.
#[must_use]
pub fn key(rom_file: &str) -> String {
    let mut out = String::with_capacity(rom_file.len());
    for ch in rom_file.chars() {
        if ch.is_ascii_alphanumeric() {
            out.extend(ch.to_lowercase());
        } else if !out.ends_with('-') {
            out.push('-');
        }
    }
    let trimmed = out.trim_matches('-');
    if trimmed.is_empty() {
        // Un nom qui ne contient aucune lettre ni chiffre. Il en faut un quand
        // même, sinon on écrirait à la racine du dossier des sauvegardes.
        return NO_NAME.to_owned();
    }
    trimmed.to_owned()
}

/// La clé sous laquelle les sauvegardes d'une PERSONNE sont rangées.
///
/// Même nettoyage que pour un nom de ROM, et pour les mêmes raisons: ce texte
/// vient d'une adresse de connexion et sert à construire un CHEMIN. Une adresse
/// contenant `..` ou une barre oblique donnerait un dossier ailleurs.
#[must_use]
pub fn person_key(login: &str) -> String {
    use sha2::{Digest as _, Sha256};
    let readable = key(login);
    if readable == NO_NAME {
        return readable;
    }
    // 24 readable bytes + '-' + the full 64-byte digest keeps even the folder
    // and its lock/history suffixes well below Linux's 255-byte name limit.
    // The readable prefix carries no uniqueness guarantee; the digest does.
    let prefix: String = readable.chars().take(24).collect();
    format!("{prefix}-{:x}", Sha256::digest(login.trim().as_bytes()))
}

/// Le nom du dossier d'un choix de sauvegarde, la personne comprise.
///
/// Un SEUL segment, jamais deux: l'adaptateur Switch reçoit ce nom en argument
/// et le colle à la racine de son état. Un nom en deux morceaux y deviendrait
/// deux dossiers, et le validateur qui le protège ne pourrait plus le vérifier
/// d'un coup d'œil.
///
/// - Le n°1 s'appelle `joueur-<clé>`, le nom d'avant les numéros à l'octet
///   près: rien ne bouge sur le disque.
/// - Le n°n, de 2 à 99, s'appelle `joueur-<clé>-s<n>`, à côté du n°1. Une clé
///   finit par 64 chiffres hexadécimaux, et `s` n'en est pas un: le suffixe
///   ne se confond jamais avec une clé, ni avec une archive (`-<chiffres>`).
/// - Sans personne utilisable, le n°1 retombe sur la partie neuve commune.
///   C'est le même repli que partout ailleurs ici: il n'efface rien et se
///   corrige d'un clic. Un numéro de 2 à 99 n'a PAS de repli, et rend `None`:
///   « reprendre n°3 » jouerait sinon en silence la partie neuve de tous.
/// - « Tout débloqué » reste commun, avec ou sans personne.
///
/// Les mêmes noms sont recalculés par le salon et lus par le socle. Les trois
/// lisent `person-key-vectors.json`.
#[must_use]
pub fn folder_for(choice: SaveChoice, person: Option<&str>) -> Option<String> {
    let Some(number) = choice.number() else {
        return Some(Slot::Unlocked.folder().to_owned());
    };
    // `person_key` ne rend jamais rien de vide: il retombe sur `NO_NAME`, qui
    // n'appartient à personne. Deux identités illisibles y auraient partagé un
    // dossier, donc elles n'ont pas de dossier personnel.
    let key = person.map(person_key).filter(|key| key != NO_NAME);
    let first = number == SaveNumber::FIRST;
    match key {
        Some(key) if first => Some(format!("{}-{key}", Slot::Person.folder())),
        Some(key) => Some(format!("{}-{key}-s{}", Slot::Person.folder(), number.get())),
        None if first => Some(Slot::Fresh.folder().to_owned()),
        None => None,
    }
}

/// Où vivent les sauvegardes d'un jeu, dans le dossier `folder`.
///
/// Le nom vient de [`folder_for`] ou de [`Slot::folder`], jamais d'ailleurs:
/// il devient un chemin.
#[must_use]
pub fn slot_dir(root: &Path, rom_file: &str, folder: &str) -> PathBuf {
    root.join(key(rom_file)).join(folder)
}

/// Fait pointer la sauvegarde d'un jeu WII vers cet emplacement.
///
/// Une Wii ne range pas sa partie dans une carte mémoire: elle l'écrit dans sa
/// propre mémoire, sous l'identifiant du titre. Pour Mario Kart Wii en PAL,
/// c'est `Wii/title/00010004/524d4350/data`, et ce chemin vient de
/// `dolphin-tool` plutôt que d'un calcul sur le code de jeu: la moitié haute de
/// l'identifiant change selon le type de titre.
///
/// Un seul dossier à relier, là où la carte GameCube en demande trois — une par
/// région. La console, elle, n'a pas de régions dans ce chemin.
///
/// # Errors
/// [`EmulatorError::Saves`] quand l'emplacement sort du dossier de session, ou
/// quand un dossier ne peut pas être créé ou relié.
pub fn point_nand_at(session_dir: &Path, title: &str, slot: &Path) -> Result<(), EmulatorError> {
    let fail = |what: &'static str, source: std::io::Error| EmulatorError::Saves {
        what,
        path: slot.to_path_buf(),
        source,
    };
    // Seize chiffres hexadécimaux, coupés en deux. Vérifié plutôt que supposé:
    // ce texte vient d'un outil externe, et il sert à construire un CHEMIN.
    if title.len() != 16 || !title.chars().all(|letter| letter.is_ascii_hexdigit()) {
        return Err(fail(
            "cet identifiant de titre n'en est pas un",
            std::io::Error::from(std::io::ErrorKind::InvalidInput),
        ));
    }
    let (high, low) = title.split_at(8);
    let data = session_dir
        .join("Wii")
        .join("title")
        .join(high)
        .join(low)
        .join("data");
    link(session_dir, slot, &data)
}

/// Fait pointer les dossiers de carte de la session vers cet emplacement.
///
/// Après cet appel, tout ce que le jeu sauvegarde atterrit dans
/// `slot_dir(...)`, et rien n'a besoin d'être recopié ensuite.
///
/// L'emplacement doit se trouver SOUS le dossier de session, et ce n'est pas
/// une question de rangement. Le conteneur ne monte que ce dossier, donc un
/// lien qui en sort pointe, vu de l'intérieur, vers rien. Dolphin suit un lien
/// mort sans rien dire: pas d'erreur, pas de trace, et le jeu recrée sa
/// sauvegarde à chaque démarrage. Un après-midi entier le 30 août 2026, passé à
/// soupçonner le nom du fichier puis le code d'éditeur. La règle est ici plutôt
/// que dans un commentaire chez l'appelant, pour qu'aucun appelant ne puisse la
/// contourner.
///
/// # Errors
/// [`EmulatorError::Saves`] quand l'emplacement sort du dossier de session,
/// ou quand un dossier ne peut pas être créé ou relié.
pub fn point_card_at(session_dir: &Path, slot: &Path) -> Result<(), EmulatorError> {
    let fail = |what: &'static str, source: std::io::Error| EmulatorError::Saves {
        what,
        path: slot.to_path_buf(),
        source,
    };
    if !slot.starts_with(session_dir) {
        return Err(fail(
            "l'emplacement sort du dossier monté dans le conteneur",
            std::io::Error::from(std::io::ErrorKind::InvalidInput),
        ));
    }
    std::fs::create_dir_all(slot).map_err(|source| fail("créer l'emplacement", source))?;

    for region in REGIONS {
        let card = session_dir.join("GC").join(region).join("Card A");
        link(session_dir, slot, &card)?;
    }
    Ok(())
}

/// Met à l'abri une partie écrite avant que les emplacements existent.
///
/// Dans l'emplacement quand il est vide, à côté sinon. Jamais à la poubelle.
fn rescue(from: &Path, slot: &Path) -> Result<(), std::io::Error> {
    let empty = std::fs::read_dir(slot).is_ok_and(|mut entries| entries.next().is_none());
    if empty {
        for entry in std::fs::read_dir(from)?.flatten() {
            std::fs::rename(entry.path(), slot.join(entry.file_name()))?;
        }
        return std::fs::remove_dir(from);
    }
    // Une mise à l'abri de plus, jamais une de moins.
    //
    // La version d'avant disait « `.mis-de-cote` une seule fois » et, quand le
    // nom était pris, SUPPRIMAIT le dossier qu'elle était censée mettre à
    // l'abri — sans une ligne de journal, avec un `unwrap_or(())` qui cachait
    // même l'échec de la suppression. Le contraire exact de ce que la fonction
    // promet trois lignes plus haut. Trouvé par l'audit du 2026-09-05. Le cas
    // est rare (une vraie carte réapparaît après une restauration à la main),
    // mais une sauvegarde effacée ne se récupère pas.
    //
    // Numéroté, donc: la deuxième s'appelle `-2`, la troisième `-3`. Borné
    // pour qu'un dossier qui refuserait tout ne fasse pas tourner en rond.
    let first = from.with_extension("mis-de-cote");
    if !first.exists() {
        return std::fs::rename(from, &first);
    }
    for n in 2..=99_u32 {
        let aside = from.with_extension(format!("mis-de-cote-{n}"));
        if !aside.exists() {
            return std::fs::rename(from, &aside);
        }
    }
    Err(std::io::Error::new(
        std::io::ErrorKind::AlreadyExists,
        "quatre-vingt-dix-neuf mises à l'abri portent déjà ce nom",
    ))
}

/// Relie UN dossier vers l'emplacement, en retirant ce qui était là.
///
/// Sorti des deux appelants parce qu'ils font exactement la même chose, et que
/// la partie délicate ne doit exister qu'une fois: le TYPE de ce qui était là
/// compte, et se tromper laisse le lien en place sans une erreur.
/// Retire les titres de la NAND dont la sauvegarde ne pointe plus sur rien.
///
/// # Le défaut que ça corrige
///
/// Un disque qui quitte la bibliothèque emporte son emplacement de sauvegarde,
/// et laisse son entrée dans la NAND: un lien qui ne mène nulle part. Dolphin
/// parcourt la NAND au démarrage et lève une exception dessus — « cannot get
/// file size: No such file or directory » — qui n'est pas rattrapée. Le
/// processus meurt, aucune image n'arrive, et la page montre un écran noir
/// pendant que l'écran de chargement attend quelque chose qui ne viendra jamais.
///
/// Constaté le 2 septembre 2026: Mario Party 9 PAL avait été remplacé par la
/// version USA deux jours plus tôt. Son entrée de NAND est restée, et elle a tué
/// chaque démarrage de Dolphin depuis — y compris pour des jeux GameCube, qui
/// n'ont rien à faire de la NAND.
///
/// # Pourquoi ça ne supprime aucune sauvegarde
///
/// Un lien MORT ne contient rien: sa cible n'existe pas, par définition. La
/// fonction ne touche donc que ce cas, vérifié avant chaque retrait, et laisse
/// intacts un lien qui pointe quelque part et un vrai dossier. Une sauvegarde ne
/// se supprime pas, et c'est la règle qui rend celle-ci écrivable.
///
/// Rend les titres retirés, pour que l'appelant puisse le DIRE. Effacer quelque
/// chose dans un arbre de sauvegardes sans une ligne de journal serait le genre
/// de silence qu'on regrette.
///
/// # Mort pour Dolphin, pas seulement pour la machine
///
/// Un lien qui mène HORS du dossier de la salle est mort lui aussi, même si sa
/// cible existe: le conteneur de Dolphin ne monte que le dossier de sa salle.
/// Le 24 septembre 2026, quatre liens menaient encore à `nel3ab/session`, le
/// dossier d'avant les salles multiples; vivants ici, ils ont tué Mario Kart Wii
/// au démarrage. [`repoint_nand`] les ramène dans la salle quand la même
/// sauvegarde y est; ce qui reste dehors est retiré ici. La cible, elle, n'est
/// jamais touchée: retirer un lien n'efface pas ce qu'il désigne.
#[must_use]
pub fn sweep_nand(session_dir: &Path) -> Vec<String> {
    let mut swept = Vec::new();
    for (title, low, data) in nand_entries(session_dir) {
        // `symlink_metadata` ne SUIT pas le lien, `inside_room` le suit. Il faut
        // les deux: le premier dit « c'est un lien », le second dit « il mène
        // dans la salle ». N'utiliser que le second confondrait un lien mort avec
        // un titre qui n'a pas encore de sauvegarde.
        let Ok(kind) = std::fs::symlink_metadata(&data) else {
            continue;
        };
        // La première condition n'est pas couverte par un essai: un vrai dossier
        // de la salle passe déjà par la seconde. Elle n'est pas décorative pour
        // autant: la résolution peut échouer sur un dossier qui existe (droits
        // refusés, montage parti), et sans « c'est un lien », ce dossier-là
        // serait effacé. Une garde qu'on ne peut pas mettre en scène reste une
        // garde, tant qu'on dit laquelle.
        if !kind.is_symlink() || inside_room(session_dir, &data) {
            continue;
        }
        if std::fs::remove_dir_all(&low).is_ok() {
            swept.push(title);
        }
    }
    swept
}

/// Ramène dans la salle les liens de la NAND qui en sortent, quand la même
/// sauvegarde s'y trouve.
///
/// « La même »: le chemin qui suit le dernier `saves/` de l'ancienne cible, sous
/// le `saves/` de la salle. C'est la forme exacte que le passage aux salles
/// multiples a laissée. Rend les titres ramenés, pour que l'appelant le dise.
///
/// Le nouveau lien est créé à côté puis renommé par-dessus l'ancien: le
/// remplacement est d'un seul geste, et une panne au milieu ne laisse pas une
/// entrée sans lien.
#[must_use]
pub fn repoint_nand(session_dir: &Path) -> Vec<String> {
    let mut repointed = Vec::new();
    for (title, _low, data) in nand_entries(session_dir) {
        let Ok(kind) = std::fs::symlink_metadata(&data) else {
            continue;
        };
        if !kind.is_symlink() || inside_room(session_dir, &data) {
            continue;
        }
        let Some(slot) = std::fs::read_link(&data)
            .ok()
            .and_then(|at| after_saves(&at))
        else {
            continue;
        };
        let here = session_dir.join("saves").join(slot);
        if !here.is_dir() || !inside_room(session_dir, &here) {
            continue;
        }
        let fresh = data.with_file_name("data.nel3ab-nouveau");
        let _ = std::fs::remove_file(&fresh);
        if std::os::unix::fs::symlink(&here, &fresh).is_ok()
            && std::fs::rename(&fresh, &data).is_ok()
        {
            repointed.push(title);
        } else {
            let _ = std::fs::remove_file(&fresh);
        }
    }
    repointed
}

/// Chaque entrée de la NAND: son titre, son dossier, et son `data`.
fn nand_entries(session_dir: &Path) -> Vec<(String, PathBuf, PathBuf)> {
    let mut entries = Vec::new();
    let Ok(highs) = std::fs::read_dir(session_dir.join("Wii").join("title")) else {
        return entries;
    };
    for high in highs.flatten() {
        let Ok(lows) = std::fs::read_dir(high.path()) else {
            continue;
        };
        for low in lows.flatten() {
            entries.push((
                format!(
                    "{}{}",
                    high.file_name().to_string_lossy(),
                    low.file_name().to_string_lossy()
                ),
                low.path(),
                low.path().join("data"),
            ));
        }
    }
    entries
}

/// Ce chemin mène-t-il, liens suivis, à l'intérieur du dossier de la salle ?
/// Faux aussi quand il ne mène nulle part: mort pour la machine, mort pour Dolphin.
fn inside_room(session_dir: &Path, path: &Path) -> bool {
    match (
        std::fs::canonicalize(session_dir),
        std::fs::canonicalize(path),
    ) {
        (Ok(room), Ok(at)) => at.starts_with(room),
        _ => false,
    }
}

/// Ce qui suit le dernier `saves` d'un chemin, s'il y a quelque chose et rien
/// qui remonte.
fn after_saves(target: &Path) -> Option<PathBuf> {
    let parts: Vec<_> = target.components().collect();
    let at = parts.iter().rposition(|part| part.as_os_str() == "saves")?;
    let rest: PathBuf = parts.get(at + 1..)?.iter().collect();
    let climbs = rest
        .components()
        .any(|part| !matches!(part, std::path::Component::Normal(_)));
    (!rest.as_os_str().is_empty() && !climbs).then_some(rest)
}

fn link(session_dir: &Path, slot: &Path, at: &Path) -> Result<(), EmulatorError> {
    let fail = |what: &'static str, source: std::io::Error| EmulatorError::Saves {
        what,
        path: slot.to_path_buf(),
        source,
    };
    if !slot.starts_with(session_dir) {
        return Err(fail(
            "l'emplacement sort du dossier monté dans le conteneur",
            std::io::Error::from(std::io::ErrorKind::InvalidInput),
        ));
    }
    std::fs::create_dir_all(slot).map_err(|source| fail("créer l'emplacement", source))?;
    {
        let card = at;
        if let Some(parent) = card.parent() {
            std::fs::create_dir_all(parent).map_err(|source| fail("créer la région", source))?;
        }
        // Ce qui était là avant est retiré, et le TYPE compte: un lien s'enlève
        // avec `remove_file`, un vrai dossier avec `remove_dir_all`. Se tromper
        // laisse le lien en place et le jeu écrit dans l'ancien emplacement,
        // sans une erreur.
        match std::fs::symlink_metadata(card) {
            Ok(found) if found.is_dir() => {
                // Un VRAI dossier veut dire qu'une partie existe déjà là, écrite
                // avant qu'on range par emplacements. On la DÉPLACE, jamais on ne
                // l'efface: le premier jet appelait `remove_dir_all` ici, et
                // c'était une partie perdue au premier changement d'emplacement,
                // sans un mot. Une sauvegarde effacée ne se récupère pas.
                //
                // Elle va dans l'emplacement choisi s'il est vide, ce qui est le
                // cas juste après la migration, et c'est ce qu'on attend: ce
                // qu'on jouait devient ce qu'on retrouve. S'il ne l'est pas, on
                // ne mélange pas deux parties: l'ancien dossier est mis de côté.
                rescue(card, slot).map_err(|source| fail("mettre l'ancien à l'abri", source))?;
            }
            Ok(_) => {
                std::fs::remove_file(card).map_err(|source| fail("retirer l'ancien", source))?;
            }
            Err(_) => {}
        }
        std::os::unix::fs::symlink(slot, card).map_err(|source| fail("relier", source))?;
    }
    Ok(())
}

/// Vide un emplacement, pour repartir vraiment de zéro.
///
/// « Neuve » cesse de l'être dès qu'on a joué une heure dessus: il faut donc un
/// geste pour la remettre à neuf, sinon le mot ment au bout d'une soirée.
///
/// # Errors
/// [`EmulatorError::Saves`] quand l'effacement échoue.
pub fn empty(slot: &Path) -> Result<(), EmulatorError> {
    if !slot.exists() {
        return Ok(());
    }
    for entry in std::fs::read_dir(slot).map_err(|source| EmulatorError::Saves {
        what: "lire l'emplacement",
        path: slot.to_path_buf(),
        source,
    })? {
        let Ok(entry) = entry else { continue };
        // Seulement les fichiers de sauvegarde. Un emplacement n'est pas censé
        // contenir autre chose, et effacer ce qu'on ne reconnaît pas est la
        // façon dont on mange les données de quelqu'un d'autre.
        if entry.path().extension().is_some_and(|ext| ext == "gci") {
            let _ = std::fs::remove_file(entry.path());
        }
    }
    Ok(())
}

#[cfg(test)]
#[expect(
    clippy::unwrap_used,
    reason = "a panic IS the failure signal in a test"
)]
mod tests {
    use super::*;

    /// Prépare une NAND d'essai: un titre par cas, et rend son dossier.
    fn a_nand_with(session: &Path, cases: &[(&str, &str)]) -> std::path::PathBuf {
        let titles = session.join("Wii").join("title");
        for (title, kind) in cases {
            let (high, low) = title.split_at(8);
            let held = titles.join(high).join(low);
            std::fs::create_dir_all(&held).unwrap();
            let data = held.join("data");
            match *kind {
                "vivant" => {
                    let target = session.join("saves").join(*title);
                    std::fs::create_dir_all(&target).unwrap();
                    std::os::unix::fs::symlink(&target, &data).unwrap();
                }
                "mort" => {
                    std::os::unix::fs::symlink(session.join("saves").join("parti"), &data).unwrap();
                }
                _ => std::fs::create_dir_all(&data).unwrap(),
            }
        }
        titles
    }

    /// Le défaut du 2 septembre 2026: un disque retiré laisse son entrée de NAND,
    /// Dolphin lève une exception dessus au démarrage et MEURT. Aucune image
    /// n'arrive ensuite, y compris pour un jeu GameCube.
    #[test]
    fn a_dead_link_in_the_nand_is_swept() {
        let session = tempfile::tempdir().unwrap();
        let titles = a_nand_with(
            session.path(),
            &[("0001000053535150", "mort"), ("0001000053535145", "vivant")],
        );

        let swept = sweep_nand(session.path());

        assert_eq!(swept, vec!["0001000053535150".to_owned()]);
        assert!(!titles.join("00010000").join("53535150").exists());
    }

    /// Les trois jumeaux, et ce sont eux qui rendent la fonction écrivable: elle
    /// efface dans un arbre de SAUVEGARDES, et une sauvegarde ne se supprime pas.
    #[test]
    fn nothing_that_holds_anything_is_swept() {
        let session = tempfile::tempdir().unwrap();
        let titles = a_nand_with(
            session.path(),
            &[
                ("0001000053535145", "vivant"),
                ("0001000052345145", "dossier"),
                ("000100005247484f", "mort"),
            ],
        );

        let swept = sweep_nand(session.path());

        // Seul le lien mort part.
        assert_eq!(swept, vec!["000100005247484f".to_owned()]);
        // Un lien qui pointe quelque part reste, et sa cible aussi.
        assert!(
            titles
                .join("00010000")
                .join("53535145")
                .join("data")
                .exists()
        );
        // Un VRAI dossier de sauvegarde reste, quoi qu'il arrive.
        assert!(
            titles
                .join("00010000")
                .join("52345145")
                .join("data")
                .is_dir()
        );
    }

    /// Le défaut du 24 septembre 2026. Les liens de la NAND de la salle 1 menaient
    /// encore à `nel3ab/session`, le dossier d'avant les salles multiples. Vivants
    /// pour la machine, donc gardés par le ménage; morts pour Dolphin, dont le
    /// conteneur ne monte que le dossier de SA salle. Mario Kart Wii mourait au
    /// démarrage sur le lien de Mario Strikers Charged.
    fn a_link_leaving_the_room(session: &Path, outside: &Path, copy_inside: bool) -> PathBuf {
        let slot = std::path::Path::new("mario-strikers-charged").join("neuve");
        let away = outside.join("saves").join(&slot);
        std::fs::create_dir_all(&away).unwrap();
        std::fs::write(away.join("save.bin"), b"hors de la salle").unwrap();
        if copy_inside {
            let here = session.join("saves").join(&slot);
            std::fs::create_dir_all(&here).unwrap();
            std::fs::write(here.join("save.bin"), b"dans la salle").unwrap();
        }
        let held = session
            .join("Wii")
            .join("title")
            .join("00010000")
            .join("52345145");
        std::fs::create_dir_all(held.join("content")).unwrap();
        std::os::unix::fs::symlink(&away, held.join("data")).unwrap();
        held.join("data")
    }

    #[test]
    fn a_link_leaving_the_room_is_pointed_at_the_same_save_inside_it() {
        let session = tempfile::tempdir().unwrap();
        let outside = tempfile::tempdir().unwrap();
        let data = a_link_leaving_the_room(session.path(), outside.path(), true);

        let repointed = repoint_nand(session.path());

        assert_eq!(repointed, vec!["0001000052345145".to_owned()]);
        assert_eq!(
            std::fs::read(data.join("save.bin")).unwrap(),
            b"dans la salle",
            "le lien mène maintenant à la copie de la salle"
        );
        // Rien n'est effacé dehors: repointer un lien ne touche pas sa cible.
        assert!(
            outside
                .path()
                .join("saves/mario-strikers-charged/neuve/save.bin")
                .exists()
        );
        // Et le ménage qui suit n'a plus rien à retirer.
        assert!(sweep_nand(session.path()).is_empty());
    }

    #[test]
    fn a_link_leaving_the_room_with_no_copy_inside_is_dead_for_dolphin() {
        let session = tempfile::tempdir().unwrap();
        let outside = tempfile::tempdir().unwrap();
        let data = a_link_leaving_the_room(session.path(), outside.path(), false);

        assert!(repoint_nand(session.path()).is_empty());
        let swept = sweep_nand(session.path());

        assert_eq!(swept, vec!["0001000052345145".to_owned()]);
        assert!(
            std::fs::symlink_metadata(&data).is_err(),
            "l'entrée de NAND est partie"
        );
        // La sauvegarde elle-même est intacte, là où elle était.
        assert_eq!(
            std::fs::read(
                outside
                    .path()
                    .join("saves/mario-strikers-charged/neuve/save.bin")
            )
            .unwrap(),
            b"hors de la salle"
        );
    }

    #[test]
    fn a_link_inside_the_room_is_neither_repointed_nor_swept() {
        let session = tempfile::tempdir().unwrap();
        let titles = a_nand_with(session.path(), &[("0001000053535145", "vivant")]);
        let data = titles.join("00010000").join("53535145").join("data");
        let before = std::fs::read_link(&data).unwrap();

        assert!(repoint_nand(session.path()).is_empty());
        assert!(sweep_nand(session.path()).is_empty());
        assert_eq!(std::fs::read_link(&data).unwrap(), before);
    }

    /// Une salle qui n'a jamais lancé de jeu Wii n'a pas de NAND du tout.
    #[test]
    fn a_room_without_a_nand_sweeps_nothing() {
        let session = tempfile::tempdir().unwrap();

        assert!(sweep_nand(session.path()).is_empty());
    }

    #[test]
    fn a_rom_file_gives_a_readable_key() {
        assert_eq!(key("Super Mario Strikers.rvz"), "super-mario-strikers-rvz");
        assert_eq!(
            key("Mario Kart Double Dash (Retro Track Grand Prix).rvz"),
            "mario-kart-double-dash-retro-track-grand-prix-rvz"
        );
    }

    /// Le jumeau qui compte: la clé devient un CHEMIN, donc elle ne doit jamais
    /// pouvoir sortir du dossier des sauvegardes.
    #[test]
    fn a_key_can_never_climb_out_of_its_folder() {
        for nasty in [
            "../../etc/passwd",
            "..",
            "/absolu/ailleurs.rvz",
            "jeu/../../ailleurs",
        ] {
            let made = key(nasty);
            assert!(!made.contains(".."), "{nasty} a donné {made}");
            assert!(!made.contains('/'), "{nasty} a donné {made}");
            assert!(!made.starts_with('-'), "{nasty} a donné {made}");
        }
    }

    #[test]
    fn a_name_with_nothing_usable_still_gets_a_folder() {
        // Sans ce repli, on écrirait à la racine du dossier des sauvegardes,
        // où les emplacements de tous les jeux se mélangeraient.
        assert_eq!(key("...///..."), "sans-nom");
        assert_eq!(key(""), "sans-nom");
    }

    #[test]
    fn the_two_slots_never_share_a_folder_or_a_code() {
        // Le jumeau de tout ce module: deux emplacements qui se confondraient
        // feraient jouer sur la sauvegarde de l'autre sans rien signaler.
        let tous = [Slot::Fresh, Slot::Unlocked, Slot::Person];
        for (rang, un) in tous.iter().enumerate() {
            for autre in &tous[rang + 1..] {
                assert_ne!(un.folder(), autre.folder());
                assert_ne!(un.code(), autre.code());
                assert_ne!(un.label(), autre.label());
            }
        }
    }

    #[test]
    fn a_slot_survives_the_trip_to_a_page_and_back() {
        for slot in [Slot::Fresh, Slot::Unlocked, Slot::Person] {
            assert_eq!(Slot::from_code(slot.code()), slot);
        }
    }

    #[test]
    fn an_unknown_code_lands_on_the_fresh_save_rather_than_failing() {
        // Le pire cas doit être « on démarre sur une partie neuve », qui
        // n'efface rien et se corrige d'un clic. Refuser laisserait la salle
        // sans jeu du tout.
        // Deux est désormais l'emplacement personnel: le code inconnu commence
        // après lui, et cet essai a signalé le changement au lieu de le subir.
        for wrong in [3, 7, 255] {
            assert_eq!(Slot::from_code(wrong), Slot::Fresh);
        }
    }

    #[test]
    fn the_card_folders_point_at_the_chosen_slot() {
        let home = tempfile::tempdir().unwrap();
        let session = home.path().join("session");
        let slot = session.join("saves").join("jeu").join("neuve");

        point_card_at(&session, &slot).unwrap();

        for region in REGIONS {
            let card = session.join("GC").join(region).join("Card A");
            assert_eq!(std::fs::read_link(&card).unwrap(), slot, "région {region}");
        }
    }

    #[test]
    fn changing_slot_replaces_the_link_instead_of_stacking_on_it() {
        // Le défaut que ça évite: un lien laissé en place fait écrire le jeu
        // dans l'ancien emplacement, et rien ne le dit.
        let home = tempfile::tempdir().unwrap();
        let session = home.path().join("session");
        let first = session.join("saves").join("jeu").join("neuve");
        let second = session.join("saves").join("jeu").join("debloquee");

        point_card_at(&session, &first).unwrap();
        point_card_at(&session, &second).unwrap();

        let card = session.join("GC").join("USA").join("Card A");
        assert_eq!(std::fs::read_link(&card).unwrap(), second);
    }

    /// Et le cas qui arrive une seule fois, à la migration: le dossier de carte
    /// existe déjà comme VRAI dossier, avec des sauvegardes dedans.
    #[test]
    fn a_real_folder_already_there_is_replaced_too() {
        let home = tempfile::tempdir().unwrap();
        let session = home.path().join("session");
        let card = session.join("GC").join("USA").join("Card A");
        std::fs::create_dir_all(&card).unwrap();
        std::fs::write(card.join("01-TEST-jeu.gci"), b"anciennes donnees").unwrap();
        let slot = session.join("saves").join("jeu").join("neuve");

        point_card_at(&session, &slot).unwrap();

        assert_eq!(std::fs::read_link(&card).unwrap(), slot);
        // Et la partie qui était là a été DÉPLACÉE, pas effacée. Le premier jet
        // appelait `remove_dir_all` ici: une soirée de jeu perdue au premier
        // changement d'emplacement, sans un mot. Une sauvegarde effacée ne se
        // récupère pas, et personne ne pense à en faire une copie d'avance.
        assert_eq!(
            std::fs::read(slot.join("01-TEST-jeu.gci")).unwrap(),
            b"anciennes donnees",
            "la partie d'avant doit se retrouver dans l'emplacement"
        );
    }

    /// Et quand l'emplacement n'est PAS vide, on ne mélange pas deux parties.
    /// Deux mises à l'abri de suite gardent les DEUX.
    ///
    /// Le défaut du 2026-09-05: quand `.mis-de-cote` existait déjà, la seconde
    /// carte était supprimée au lieu d'être mise à l'abri, en silence. Une
    /// sauvegarde ne se supprime pas, et ce fichier le dit trois fois.
    #[test]
    fn a_second_rescue_keeps_both_rather_than_deleting_one() {
        let dir = tempfile::tempdir().unwrap();
        let slot = dir.path().join("emplacement");
        std::fs::create_dir_all(&slot).unwrap();
        std::fs::write(slot.join("occupe.gci"), b"x").unwrap();

        let card = dir.path().join("Card A");
        std::fs::create_dir_all(&card).unwrap();
        std::fs::write(card.join("premiere.gci"), b"1").unwrap();
        rescue(&card, &slot).unwrap();

        std::fs::create_dir_all(&card).unwrap();
        std::fs::write(card.join("seconde.gci"), b"2").unwrap();
        rescue(&card, &slot).unwrap();

        assert!(!card.exists(), "la carte a été mise à l'abri");
        assert_eq!(
            std::fs::read(dir.path().join("Card A.mis-de-cote").join("premiere.gci")).unwrap(),
            b"1"
        );
        assert_eq!(
            std::fs::read(dir.path().join("Card A.mis-de-cote-2").join("seconde.gci")).unwrap(),
            b"2"
        );
    }

    #[test]
    fn an_older_save_is_set_aside_rather_than_mixed_in() {
        let home = tempfile::tempdir().unwrap();
        let session = home.path().join("session");
        let card = session.join("GC").join("USA").join("Card A");
        std::fs::create_dir_all(&card).unwrap();
        std::fs::write(card.join("01-TEST-jeu.gci"), b"ancienne").unwrap();
        let slot = session.join("saves").join("jeu").join("neuve");
        std::fs::create_dir_all(&slot).unwrap();
        std::fs::write(slot.join("01-TEST-jeu.gci"), b"celle de l'emplacement").unwrap();

        point_card_at(&session, &slot).unwrap();

        assert_eq!(
            std::fs::read(slot.join("01-TEST-jeu.gci")).unwrap(),
            b"celle de l'emplacement",
            "l'emplacement choisi garde la sienne"
        );
        assert_eq!(
            std::fs::read(card.with_extension("mis-de-cote").join("01-TEST-jeu.gci")).unwrap(),
            b"ancienne",
            "et l'autre est mise de côté, jamais perdue"
        );
    }

    #[test]
    fn emptying_a_slot_removes_the_saves_and_nothing_else() {
        let home = tempfile::tempdir().unwrap();
        let slot = home.path().join("neuve");
        std::fs::create_dir_all(&slot).unwrap();
        std::fs::write(slot.join("01-GM4E-jeu.gci"), b"une partie").unwrap();
        std::fs::write(slot.join("notes.txt"), b"pas a nous").unwrap();

        empty(&slot).unwrap();

        assert!(!slot.join("01-GM4E-jeu.gci").exists());
        // Effacer ce qu'on ne reconnaît pas est la façon dont on mange les
        // données de quelqu'un d'autre.
        assert!(slot.join("notes.txt").exists());
    }

    #[test]
    fn emptying_a_slot_that_does_not_exist_is_not_an_error() {
        assert!(empty(&std::path::PathBuf::from("/nexiste/pas/du/tout")).is_ok());
    }

    /// La sauvegarde d'un jeu Wii va dans la console, sous son identifiant.
    #[test]
    fn un_jeu_wii_range_sa_partie_sous_son_titre() {
        let home = tempfile::tempdir().unwrap();
        let session = home.path().join("session");
        let dedans = slot_dir(
            &session.join("saves"),
            "mario-kart.rvz",
            Slot::Unlocked.folder(),
        );

        point_nand_at(&session, "00010004524d4350", &dedans).unwrap();

        let data = session
            .join("Wii")
            .join("title")
            .join("00010004")
            .join("524d4350")
            .join("data");
        assert_eq!(std::fs::read_link(&data).unwrap(), dedans);
    }

    /// Le jumeau, et il n'est pas décoratif: cet identifiant vient d'un outil
    /// EXTERNE et sert à construire un chemin. Un texte qui n'en est pas un doit
    /// être refusé ici, pas plus loin.
    #[test]
    fn un_identifiant_de_titre_qui_n_en_est_pas_un_est_refuse() {
        let home = tempfile::tempdir().unwrap();
        let session = home.path().join("session");
        let dedans = slot_dir(&session.join("saves"), "jeu.rvz", Slot::Fresh.folder());

        for faux in ["", "00010004", "../../../../etc/passwd", "00010004524d435z"] {
            assert!(
                point_nand_at(&session, faux, &dedans).is_err(),
                "« {faux} » ne doit pas devenir un chemin"
            );
        }
        assert!(
            !session.join("Wii").exists(),
            "et rien ne doit être créé au passage"
        );
    }

    #[test]
    fn refuse_un_emplacement_hors_du_dossier_monte() {
        // Le défaut du 30 août 2026: l'emplacement était posé à CÔTÉ de la
        // session, le lien pointait hors du montage, et Dolphin le suivait sans
        // le dire. Rien ne se sauvegardait, pour aucun jeu.
        let home = tempfile::tempdir().unwrap();
        let session = home.path().join("session");
        let dehors = home.path().join("saves").join("un-jeu").join("neuve");

        let refus = point_card_at(&session, &dehors);

        assert!(refus.is_err(), "un lien hors du montage doit être refusé");
        assert!(
            !session.join("GC").join("USA").join("Card A").exists(),
            "et rien ne doit être relié au passage"
        );
    }

    #[test]
    fn accepte_un_emplacement_sous_le_dossier_monte() {
        // Le jumeau: un test qui refuserait tout laisserait la salle sans
        // carte mémoire, ce qui est exactement le défaut qu'on corrige.
        let home = tempfile::tempdir().unwrap();
        let session = home.path().join("session");
        let dedans = slot_dir(&session.join("saves"), "un-jeu.iso", Slot::Fresh.folder());

        point_card_at(&session, &dedans).unwrap();

        let card = session.join("GC").join("USA").join("Card A");
        assert_eq!(
            std::fs::read_link(&card).unwrap(),
            dedans,
            "la carte doit pointer vers l'emplacement demandé"
        );
    }

    /// Le n°1 d'une reprise, comme le code 2 d'avant les numéros.
    const RESUME_FIRST: SaveChoice = SaveChoice::Resume(SaveNumber::FIRST);
    /// Le n°1 d'une nouvelle partie, comme le code 0 d'avant les numéros.
    const NEW_FIRST: SaveChoice = SaveChoice::New(SaveNumber::FIRST);

    fn number(raw: u8) -> SaveNumber {
        SaveNumber::new(raw).unwrap()
    }

    /// La sauvegarde d'une personne est à elle, et son dossier le dit.
    #[test]
    fn la_sauvegarde_d_une_personne_porte_son_nom() {
        assert_eq!(
            folder_for(RESUME_FIRST, Some("souhib@example.com")).as_deref(),
            Some(
                "joueur-souhib-example-com-b2bc049f29d07e45c04b3aa21b12a5614796b19f59b68528367019150f8f2e8c"
            )
        );
        assert_ne!(
            folder_for(RESUME_FIRST, Some("souhib@example.com")),
            folder_for(RESUME_FIRST, Some("vincent@example.com")),
            "deux personnes joueraient sur la même sauvegarde"
        );
    }

    #[test]
    fn distinct_logins_cannot_collide_when_their_readable_names_match() {
        assert_ne!(
            person_key("alex+test@example.com"),
            person_key("alex-test@example.com")
        );
        assert_eq!(
            folder_for(NEW_FIRST, Some("alex@example.com")),
            folder_for(RESUME_FIRST, Some("alex@example.com"))
        );
    }

    /// Les vecteurs que le salon relit aussi (`control/tests/test_personnes.py`).
    ///
    /// Le salon recalcule ce nom en Python pour montrer à chacun ses
    /// sauvegardes. Un calcul recopié peut diverger sans bruit: le profil
    /// paraîtrait vide. Les deux essais lisent donc le même fichier, et changer
    /// l'un des deux calculs fait échouer l'un des deux.
    ///
    /// Les deux écritures du n°1, `0` et `2`, y donnent le dossier d'avant les
    /// numéros: c'est la preuve que rien ne bouge sur le disque.
    #[test]
    fn les_vecteurs_partages_avec_le_salon_tiennent() -> Result<(), Box<dyn std::error::Error>> {
        let fichier: serde_json::Value =
            serde_json::from_str(include_str!("../person-key-vectors.json"))?;
        let vecteurs = fichier["vecteurs"].as_array().ok_or("vecteurs absents")?;
        // Une boucle sur une liste lue commence par affirmer que la liste
        // n'est pas vide: sinon elle passe sans rien vérifier.
        assert!(
            vecteurs.len() >= 10,
            "{} vecteurs seulement",
            vecteurs.len()
        );
        let mut sans_dossier = 0;
        for vecteur in vecteurs {
            let login = vecteur["login"].as_str().ok_or("login absent")?;
            let empreinte = vecteur["empreinte"].as_str().ok_or("empreinte absente")?;
            for choix in [NEW_FIRST, RESUME_FIRST] {
                let fait = folder_for(choix, Some(login)).ok_or("le n°1 a toujours un dossier")?;
                if let Some(attendu) = vecteur["dossier"].as_str() {
                    assert_eq!(fait, attendu, "{login:?} {choix}");
                    assert!(fait.ends_with(&format!("-{empreinte}")), "{login:?}");
                } else {
                    sans_dossier += 1;
                    assert_eq!(fait, Slot::Fresh.folder(), "{login:?} {choix}");
                }
            }
        }
        // Le jumeau: le fichier couvre aussi le cas sans dossier personnel.
        assert!(sans_dossier >= 1);
        Ok(())
    }

    /// Les numéros 1 à 99 de `numerotes` (contrats.md §1.2), lus aussi par le
    /// salon et par le socle.
    ///
    /// Une nouvelle partie n°n et une reprise n°n rendent le même dossier; un
    /// dossier nul veut dire refusé. Le n°1 de chaque login est son dossier
    /// de `vecteurs`. Aucun numéro ne rend « n°1 + un suffixe de
    /// `pas_un_numero` »: le salon et le socle ne prendraient pas ce nom pour
    /// une sauvegarde, et elle disparaîtrait de la liste de son joueur.
    #[test]
    fn les_vecteurs_numerotes_tiennent() -> Result<(), Box<dyn std::error::Error>> {
        let fichier: serde_json::Value =
            serde_json::from_str(include_str!("../person-key-vectors.json"))?;
        let dossiers = fichier["numerotes"]["dossiers"]
            .as_array()
            .ok_or("numerotes.dossiers absent")?;
        let suffixes = fichier["numerotes"]["pas_un_numero"]
            .as_array()
            .ok_or("numerotes.pas_un_numero absent")?;
        assert!(
            dossiers.len() >= 10,
            "{} dossiers seulement",
            dossiers.len()
        );
        assert!(
            suffixes.len() >= 10,
            "{} suffixes seulement",
            suffixes.len()
        );
        let d_avant = |login: &str| {
            fichier["vecteurs"]
                .as_array()
                .and_then(|all| all.iter().find(|v| v["login"] == login))
                .and_then(|v| v["dossier"].as_str())
        };
        let (mut nuls, mut premiers) = (0, Vec::new());
        for entree in dossiers {
            let login = entree["login"].as_str().ok_or("login absent")?;
            let numero = u8::try_from(entree["numero"].as_u64().ok_or("numero absent")?)?;
            let attendu = entree["dossier"].as_str();
            for choix in [
                SaveChoice::New(number(numero)),
                SaveChoice::Resume(number(numero)),
            ] {
                assert_eq!(
                    folder_for(choix, Some(login)).as_deref(),
                    attendu,
                    "{login:?} {choix}"
                );
            }
            if attendu.is_none() {
                nuls += 1;
            }
            if numero == 1 {
                let attendu = attendu.ok_or("un n°1 sans dossier")?;
                assert_eq!(Some(attendu), d_avant(login), "le n°1 de {login:?} a bougé");
                premiers.push(attendu.to_owned());
            }
        }
        assert!(nuls >= 1, "aucun dossier nul");
        assert!(premiers.len() >= 3, "{} n°1 seulement", premiers.len());
        // Aucun numéro ne rend un nom que les lecteurs refusent.
        for premier in &premiers {
            let login = dossiers
                .iter()
                .find(|e| e["dossier"] == premier.as_str())
                .and_then(|e| e["login"].as_str())
                .ok_or("login du n°1")?;
            let faits: Vec<_> = (1..=SaveNumber::LAST)
                .flat_map(|n| [SaveChoice::New(number(n)), SaveChoice::Resume(number(n))])
                .filter_map(|choix| folder_for(choix, Some(login)))
                .collect();
            assert_eq!(faits.len(), 198);
            for suffixe in suffixes {
                let refuse = format!("{premier}{}", suffixe.as_str().ok_or("suffixe")?);
                assert!(!faits.contains(&refuse), "{refuse} est rendu");
            }
        }
        Ok(())
    }

    /// Le jumeau: sans personne, le n°1 retombe sur la partie neuve plutôt
    /// que d'écrire dans un dossier à moitié nommé.
    #[test]
    fn une_sauvegarde_personnelle_sans_personne_retombe_sur_la_neuve() {
        for choix in [NEW_FIRST, RESUME_FIRST] {
            assert_eq!(
                folder_for(choix, None).as_deref(),
                Some(Slot::Fresh.folder())
            );
            assert_eq!(
                folder_for(choix, Some("...")).as_deref(),
                Some(Slot::Fresh.folder())
            );
        }
    }

    /// Un numéro de 2 à 99 sans personne n'a pas de repli: « reprendre n°3 »
    /// jouerait sinon la partie neuve commune, sans rien dire.
    #[test]
    fn un_numero_sans_personne_n_a_pas_de_dossier() {
        for choix in [SaveChoice::New(number(3)), SaveChoice::Resume(number(3))] {
            assert_eq!(folder_for(choix, None), None, "{choix}");
            assert_eq!(folder_for(choix, Some("")), None, "{choix}");
            // Le jumeau: avec une personne, le n°3 a son dossier.
            assert!(
                folder_for(choix, Some("ana@labo.invalid")).is_some_and(|d| d.ends_with("-s3")),
                "{choix}"
            );
        }
    }

    /// Le second jumeau: une identité ne peut pas sortir de son dossier.
    #[test]
    fn une_identite_ne_peut_pas_remonter_dans_les_dossiers() {
        for choix in [RESUME_FIRST, SaveChoice::Resume(number(99))] {
            let dedans = folder_for(choix, Some("../../etc/passwd")).unwrap();

            assert!(!dedans.contains('/'), "un chemin s'est glissé dans le nom");
            assert!(
                !dedans.contains(".."),
                "un remontage s'est glissé dans le nom"
            );
        }
    }

    /// L'import débloqué reste partagé ; une partie neuve authentifiée est personnelle.
    #[test]
    fn import_partage_et_nouvelle_partie_personnelle() {
        assert_eq!(
            folder_for(SaveChoice::Unlocked, Some("souhib@example.com")).as_deref(),
            Some(Slot::Unlocked.folder())
        );
        assert_eq!(
            folder_for(SaveChoice::Unlocked, None).as_deref(),
            Some(Slot::Unlocked.folder())
        );
        assert_eq!(
            folder_for(NEW_FIRST, Some("qui-que-ce-soit")),
            folder_for(RESUME_FIRST, Some("qui-que-ce-soit"))
        );
    }

    /// Le chemin direct de la page ne porte que le n°1, et chaque code y garde
    /// sa famille.
    #[test]
    fn a_code_of_the_page_is_always_the_first_save() {
        for slot in [Slot::Fresh, Slot::Unlocked, Slot::Person] {
            let choice = slot.choice();
            assert_eq!(choice.code(), slot.code());
            assert!(choice.number().is_none_or(|n| n == SaveNumber::FIRST));
            assert_eq!(Slot::from(choice), slot);
        }
        // Le jumeau: un numéro ne change pas la famille.
        assert_eq!(Slot::from(SaveChoice::New(number(7))), Slot::Fresh);
        assert_eq!(Slot::from(SaveChoice::Resume(number(7))), Slot::Person);
    }
}
