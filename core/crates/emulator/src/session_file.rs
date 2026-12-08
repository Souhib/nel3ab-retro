//! Les petits fichiers que le worker écrit et relit dans le dossier de session,
//! sans jamais suivre un lien (ADR D36).
//!
//! Le conteneur de Dolphin monte ce dossier en écriture. Un moteur compromis
//! peut y laisser, pendant une session, un lien à la place de `chosen-rom`, de
//! `chosen-setup` ou de `game-closed`, ou un tube nommé. `std::fs::write`
//! suivait le lien et écrasait un fichier de l'hôte, au compte du worker, avec
//! le nom du jeu ou l'adresse de la personne ; `std::fs::read_to_string`
//! restait bloqué sur un tube au démarrage, alors que le salon avait déjà
//! répondu (relecture finale du 25 novembre 2026, `open_on_order`).
//!
//! Les deux fonctions passent par le descripteur du dossier, comme
//! `take_open_order` et les images de la bibliothèque :
//! - écrire, c'est créer un nom provisoire neuf (`O_EXCL | O_NOFOLLOW`) puis
//!   le renommer par-dessus le nom voulu, ce qui REMPLACE un lien ou un tube
//!   au lieu de le suivre ;
//! - lire, c'est ouvrir sans suivre et sans attendre (`O_NOFOLLOW |
//!   O_NONBLOCK`), et n'accepter qu'un fichier ordinaire. Un lien, un tube ou
//!   un dossier à ce nom se lit comme une absence.

use std::io::{self, Read as _, Write as _};
use std::path::Path;

use nix::errno::Errno;
use nix::fcntl::OFlag;
use nix::sys::stat::Mode;

/// Écrit `contents` sous `name` dans `dir`, sans suivre de lien.
///
/// Atomique pour qui lit : l'ancien contenu ou le nouveau, jamais la moitié.
///
/// # Errors
/// Le dossier ne s'ouvre pas, le nom provisoire ne se crée pas, ou le
/// renommage échoue (un dossier à ce nom, par exemple).
pub fn write_no_follow(dir: &Path, name: &str, contents: &[u8]) -> io::Result<()> {
    let folder = std::fs::File::open(dir)?;
    let provisional = format!(".{name}.{}.tmp", std::process::id());
    // Un provisoire laissé par un worker mort, ou posé là par le conteneur :
    // retiré sans être suivi (`unlinkat` retire le lien, pas sa cible).
    let _ = nix::unistd::unlinkat(
        &folder,
        provisional.as_str(),
        nix::unistd::UnlinkatFlags::NoRemoveDir,
    );
    let fd = nix::fcntl::openat(
        &folder,
        provisional.as_str(),
        OFlag::O_WRONLY | OFlag::O_CREAT | OFlag::O_EXCL | OFlag::O_NOFOLLOW | OFlag::O_CLOEXEC,
        Mode::from_bits_truncate(0o644),
    )?;
    let written = std::fs::File::from(fd).write_all(contents).and_then(|()| {
        nix::fcntl::renameat(&folder, provisional.as_str(), &folder, name).map_err(Into::into)
    });
    if written.is_err() {
        let _ = nix::unistd::unlinkat(
            &folder,
            provisional.as_str(),
            nix::unistd::UnlinkatFlags::NoRemoveDir,
        );
    }
    written
}

/// Lit `name` dans `dir` s'il est un fichier ordinaire, sans suivre de lien ni
/// attendre un tube. Au plus `max` octets : au-delà, le fichier est refusé.
///
/// `Ok(None)` : rien à ce nom, ou autre chose qu'un fichier ordinaire, ou un
/// fichier trop gros. Le worker le traite comme un fichier absent, ce qui est
/// toujours le repli prudent de ces petits choix retenus.
///
/// # Errors
/// Le dossier lui-même ne s'ouvre pas, ou la lecture échoue.
pub fn read_regular(dir: &Path, name: &str, max: usize) -> io::Result<Option<Vec<u8>>> {
    let folder = std::fs::File::open(dir)?;
    let fd = match nix::fcntl::openat(
        &folder,
        name,
        OFlag::O_RDONLY | OFlag::O_NOFOLLOW | OFlag::O_NONBLOCK | OFlag::O_CLOEXEC,
        Mode::empty(),
    ) {
        Ok(fd) => fd,
        // Absent, ou un lien (`ELOOP` sous `O_NOFOLLOW`) : rien à lire.
        Err(Errno::ENOENT | Errno::ELOOP) => return Ok(None),
        Err(errno) => return Err(errno.into()),
    };
    let file = std::fs::File::from(fd);
    if !file.metadata()?.is_file() {
        return Ok(None);
    }
    let mut bytes = Vec::new();
    file.take(max as u64 + 1).read_to_end(&mut bytes)?;
    Ok((bytes.len() <= max).then_some(bytes))
}

/// [`read_regular`] en texte : `None` aussi pour des octets qui ne sont pas de
/// l'UTF-8, ou pour toute erreur. Les choix retenus retombent alors sur leur
/// défaut, comme pour un fichier absent.
#[must_use]
pub fn read_text(dir: &Path, name: &str, max: usize) -> Option<String> {
    read_regular(dir, name, max)
        .ok()
        .flatten()
        .and_then(|bytes| String::from_utf8(bytes).ok())
}

/// Retire `name` de `dir` sans suivre de lien : `unlinkat` retire le lien, pas
/// sa cible. Un nom déjà absent n'est pas une erreur.
fn remove_no_follow(dir: &Path, name: &str) -> io::Result<()> {
    let folder = std::fs::File::open(dir)?;
    match nix::unistd::unlinkat(&folder, name, nix::unistd::UnlinkatFlags::NoRemoveDir) {
        Ok(()) | Err(Errno::ENOENT) => Ok(()),
        Err(errno) => Err(errno.into()),
    }
}

/// Des noms écrits l'un après l'autre qui changent ensemble, ou pas du tout,
/// pour qui les lit avec [`read_regular`] sous la même limite.
///
/// [`write_no_follow`] est atomique pour UN nom. Un lancement en écrit trois :
/// l'emplacement, la personne, puis le jeu. Quand le jeu ne s'écrivait pas
/// après les deux autres, le jeu d'avant restait retenu avec l'emplacement et
/// la personne du lancement annulé : au départ suivant du worker, le jeu d'Ami
/// se serait ouvert dans la sauvegarde de Bo (relecture du 8 décembre 2026).
///
/// Chaque [`Together::write`] relit d'abord ce qu'un lecteur trouvait à ce
/// nom, et [`Together::undo`] le remet, du dernier nom écrit au premier : le
/// même contenu, ou rien quand un lecteur n'y lisait rien (absent, un lien, un
/// tube, un fichier trop gros ou illisible). La remise ne garde ni la date ni
/// l'inode du fichier d'avant : un nom dont quelqu'un lit la date s'écrit en
/// dernier, pour n'être jamais défait.
///
/// Un seul fichier qui porterait les trois valeurs aurait été atomique sans
/// remise. Il aurait changé ce que d'autres lisent : le salon lit le jeu
/// retenu et sa date dans `chosen-rom`, et le chantier des sauvegardes
/// multiples garde `chosen-save` seul, avec le texte de son champ.
#[derive(Debug)]
pub struct Together<'a> {
    dir: &'a Path,
    max: usize,
    /// Chaque nom écrit, avec ce qu'un lecteur y trouvait avant.
    written: Vec<(String, Option<Vec<u8>>)>,
}

impl<'a> Together<'a> {
    /// Des écritures dans `dir`, que les lecteurs lisent sous `max` octets.
    #[must_use]
    pub const fn new(dir: &'a Path, max: usize) -> Self {
        Self {
            dir,
            max,
            written: Vec::new(),
        }
    }

    /// Écrit `contents` sous `name` par [`write_no_follow`], après avoir relu
    /// ce qu'un lecteur y trouvait. Une relecture qui échoue compte comme une
    /// absence, comme pour le lecteur ([`read_text`]).
    ///
    /// # Errors
    /// Celles de [`write_no_follow`]. Le nom garde alors sa valeur d'avant, et
    /// [`Together::undo`] ne le touche pas.
    pub fn write(&mut self, name: &str, contents: &[u8]) -> io::Result<()> {
        let before = read_regular(self.dir, name, self.max).ok().flatten();
        write_no_follow(self.dir, name, contents)?;
        self.written.push((name.to_owned(), before));
        Ok(())
    }

    /// Remet chaque nom écrit à ce qu'un lecteur y trouvait avant, du dernier
    /// au premier.
    ///
    /// Une remise peut échouer elle-même. Elle est dite au journal, avec le
    /// nom et jamais le contenu (une adresse y passe), et les autres noms sont
    /// remis quand même.
    pub fn undo(self) {
        for (name, before) in self.written.into_iter().rev() {
            let restored = match &before {
                Some(bytes) => write_no_follow(self.dir, &name, bytes),
                None => remove_no_follow(self.dir, &name),
            };
            if let Err(error) = restored {
                tracing::error!(
                    %error,
                    file = name,
                    "un choix retenu n'a pas repris sa valeur d'avant : il garde celle \
                     de l'écriture annulée, et les choix retenus ne s'accordent plus"
                );
            }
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
    use super::*;

    const HOTE: &str = "contenu de l'hôte";

    /// Un dossier de session, et à côté un fichier de l'hôte que rien ne doit
    /// toucher.
    fn with_host() -> (tempfile::TempDir, std::path::PathBuf, std::path::PathBuf) {
        let root = tempfile::tempdir().unwrap();
        let session = root.path().join("session");
        std::fs::create_dir(&session).unwrap();
        let host = root.path().join("precieux");
        std::fs::write(&host, HOTE).unwrap();
        (root, session, host)
    }

    #[test]
    fn writing_replaces_a_link_and_leaves_its_target_intact() {
        let (_root, session, host) = with_host();
        std::os::unix::fs::symlink(&host, session.join("chosen-rom")).unwrap();

        write_no_follow(&session, "chosen-rom", b"Melee.rvz").unwrap();

        assert_eq!(std::fs::read_to_string(&host).unwrap(), HOTE);
        let meta = std::fs::symlink_metadata(session.join("chosen-rom")).unwrap();
        assert!(
            meta.is_file(),
            "le lien est remplacé par un fichier ordinaire"
        );
        assert_eq!(
            std::fs::read_to_string(session.join("chosen-rom")).unwrap(),
            "Melee.rvz"
        );
    }

    /// Le jumeau : `std::fs::write`, l'appel d'avant, suit le lien. Sans ce
    /// témoin, l'essai du dessus passerait aussi sur un système qui ne suit
    /// jamais les liens.
    #[test]
    fn the_old_call_follows_the_link() {
        let (_root, session, host) = with_host();
        std::os::unix::fs::symlink(&host, session.join("chosen-rom")).unwrap();
        std::fs::write(session.join("chosen-rom"), "Melee.rvz").unwrap();
        assert_eq!(std::fs::read_to_string(&host).unwrap(), "Melee.rvz");
    }

    #[test]
    fn writing_replaces_a_pipe_without_blocking() {
        let (_root, session, _host) = with_host();
        nix::unistd::mkfifo(&session.join("chosen-pad"), Mode::from_bits_truncate(0o644)).unwrap();
        write_no_follow(&session, "chosen-pad", b"1").unwrap();
        assert_eq!(
            std::fs::read_to_string(session.join("chosen-pad")).unwrap(),
            "1"
        );
    }

    #[test]
    fn writing_an_ordinary_file_and_reading_it_back() {
        let (_root, session, _host) = with_host();
        std::fs::write(session.join("chosen-save"), "0").unwrap();
        write_no_follow(&session, "chosen-save", b"2").unwrap();
        assert_eq!(read_text(&session, "chosen-save", 16).as_deref(), Some("2"));
        // Aucun provisoire ne reste.
        let left: Vec<_> = std::fs::read_dir(&session)
            .unwrap()
            .map(|entry| entry.unwrap().file_name())
            .collect();
        assert_eq!(left, ["chosen-save"]);
    }

    #[test]
    fn a_directory_at_the_name_is_an_error_not_a_success() {
        let (_root, session, _host) = with_host();
        std::fs::create_dir(session.join("game-closed")).unwrap();
        assert!(write_no_follow(&session, "game-closed", b"").is_err());
    }

    #[test]
    fn reading_ignores_a_link_a_pipe_and_a_directory() {
        let (_root, session, host) = with_host();
        std::os::unix::fs::symlink(&host, session.join("chosen-setup")).unwrap();
        nix::unistd::mkfifo(&session.join("chosen-pad"), Mode::from_bits_truncate(0o644)).unwrap();
        std::fs::create_dir(session.join("chosen-rom")).unwrap();
        for name in ["chosen-setup", "chosen-pad", "chosen-rom", "absent"] {
            assert_eq!(read_regular(&session, name, 64).unwrap(), None, "{name}");
        }
    }

    /// Ce que `tracing` écrit, gardé pour que l'essai le relise en JSON.
    #[derive(Clone, Default)]
    struct Written(std::sync::Arc<std::sync::Mutex<Vec<u8>>>);
    impl io::Write for Written {
        fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
            self.0.lock().unwrap().extend_from_slice(bytes);
            Ok(bytes.len())
        }
        fn flush(&mut self) -> io::Result<()> {
            Ok(())
        }
    }

    /// `act` sous un journal JSON, et les lignes qu'il y a laissées.
    fn journal_of(act: impl FnOnce()) -> Vec<serde_json::Value> {
        let written = Written::default();
        let into = written.clone();
        let subscriber = tracing_subscriber::fmt()
            .json()
            .with_writer(move || into.clone())
            .finish();
        tracing::subscriber::with_default(subscriber, act);
        let bytes = written.0.lock().unwrap().clone();
        bytes
            .split(|byte| *byte == b'\n')
            .filter(|line| !line.is_empty())
            .map(|line| serde_json::from_slice(line).unwrap())
            .collect()
    }

    /// Le nom provisoire de `write_no_follow` pour `name`, occupé par un
    /// dossier non vide : ni `O_EXCL` ni le retrait sans dossier ne passent.
    fn block_the_write_of(session: &Path, name: &str) {
        let provisional = session.join(format!(".{name}.{}.tmp", std::process::id()));
        std::fs::create_dir(&provisional).unwrap();
        std::fs::write(provisional.join("occupe"), "").unwrap();
    }

    /// L'inode d'un nom, pour savoir s'il a été récrit.
    fn inode(path: &Path) -> u64 {
        use std::os::unix::fs::MetadataExt as _;
        std::fs::symlink_metadata(path).unwrap().ino()
    }

    /// Chaque nom reprend ce qu'un lecteur y lisait : le texte d'avant, ou
    /// rien pour un nom absent comme pour un lien, dont la cible reste
    /// intacte. Le jumeau de l'essai suivant : aucune remise n'échoue, et le
    /// journal ne dit rien.
    #[test]
    fn undo_gives_back_what_a_reader_read_before() {
        let (_root, session, host) = with_host();
        std::fs::write(session.join("chosen-save"), "2").unwrap();
        std::os::unix::fs::symlink(&host, session.join("chosen-rom")).unwrap();

        let journal = journal_of(|| {
            let mut together = Together::new(&session, 64);
            together.write("chosen-save", b"0").unwrap();
            together.write("chosen-person", b"bo").unwrap();
            together.write("chosen-rom", b"Melee.rvz").unwrap();
            assert_eq!(
                read_text(&session, "chosen-person", 64).as_deref(),
                Some("bo")
            );
            together.undo();
        });

        assert_eq!(read_text(&session, "chosen-save", 64).as_deref(), Some("2"));
        for name in ["chosen-person", "chosen-rom"] {
            assert!(
                std::fs::symlink_metadata(session.join(name)).is_err(),
                "{name} devait redevenir absent, comme un lecteur le lisait"
            );
        }
        assert_eq!(std::fs::read_to_string(&host).unwrap(), HOTE);
        assert!(journal.is_empty(), "{journal:?}");
    }

    /// Une écriture qui échoue garde sa valeur d'avant, et la remise ne la
    /// touche pas : le même fichier, pas une copie récrite, et aucune remise
    /// ratée au journal, qui dirait à tort que les choix ne s'accordent plus.
    #[test]
    fn a_write_that_fails_is_left_alone_by_undo() {
        let (_root, session, _host) = with_host();
        std::fs::write(session.join("chosen-save"), "2").unwrap();
        std::fs::write(session.join("chosen-person"), "ami").unwrap();
        let person = inode(&session.join("chosen-person"));
        // Tenu ouvert : l'inode ne peut pas resservir à un autre fichier.
        let _held = std::fs::File::open(session.join("chosen-person")).unwrap();
        block_the_write_of(&session, "chosen-person");

        let journal = journal_of(|| {
            let mut together = Together::new(&session, 64);
            together.write("chosen-save", b"0").unwrap();
            assert!(together.write("chosen-person", b"bo").is_err());
            together.undo();
        });

        assert_eq!(read_text(&session, "chosen-save", 64).as_deref(), Some("2"));
        assert_eq!(
            read_text(&session, "chosen-person", 64).as_deref(),
            Some("ami")
        );
        assert_eq!(inode(&session.join("chosen-person")), person);
        assert!(journal.is_empty(), "{journal:?}");
    }

    /// Une remise qui échoue est dite au journal, par son nom et sans son
    /// contenu, et les noms écrits avant elle sont remis quand même.
    #[test]
    fn a_restore_that_fails_is_said_and_the_others_still_restored() {
        let (_root, session, _host) = with_host();
        std::fs::write(session.join("chosen-save"), "2").unwrap();
        std::fs::write(session.join("chosen-rom"), "Kart.rvz").unwrap();

        let journal = journal_of(|| {
            let mut together = Together::new(&session, 64);
            together.write("chosen-save", b"0").unwrap();
            together
                .write("chosen-person", b"bo@exemple.invalid")
                .unwrap();
            together.write("chosen-rom", b"Melee.rvz").unwrap();
            // Rien d'avant pour la personne : la remise la retire, et un
            // dossier non vide à son nom la refuse. Le jeu, lui, se récrit
            // par son nom provisoire, occupé ici.
            std::fs::remove_file(session.join("chosen-person")).unwrap();
            std::fs::create_dir(session.join("chosen-person")).unwrap();
            std::fs::write(session.join("chosen-person/occupe"), "").unwrap();
            block_the_write_of(&session, "chosen-rom");
            together.undo();
        });

        assert_eq!(read_text(&session, "chosen-save", 64).as_deref(), Some("2"));
        let refused: Vec<_> = journal
            .iter()
            .filter(|line| line["level"] == "ERROR")
            .map(|line| {
                line["fields"]["file"]
                    .as_str()
                    .unwrap_or_default()
                    .to_owned()
            })
            .collect();
        assert_eq!(refused, ["chosen-rom", "chosen-person"], "{journal:?}");
        let said = serde_json::to_string(&journal).unwrap();
        assert!(
            !said.contains("exemple.invalid") && !said.contains("Melee"),
            "{said}"
        );
    }

    #[test]
    fn reading_refuses_an_oversized_file() {
        let (_root, session, _host) = with_host();
        std::fs::write(session.join("chosen-person"), "x".repeat(65)).unwrap();
        assert_eq!(read_regular(&session, "chosen-person", 64).unwrap(), None);
        std::fs::write(session.join("chosen-person"), "x".repeat(64)).unwrap();
        assert_eq!(
            read_regular(&session, "chosen-person", 64)
                .unwrap()
                .map(|b| b.len()),
            Some(64)
        );
    }
}
