//! Personal saves are written directly to persistent storage, with one writer.
//!
//! A person has up to 99 numbered saves of one game, side by side in the
//! game's folder (`crate::saves::folder_for`). They share ONE lock, the n°1's,
//! so a person never plays two saves of one game in two rooms at once.
use std::io;
use std::path::{Path, PathBuf};

use nel3ab_protocol::{SaveChoice, SaveNumber};

/// One-shot request, consumed after the old progress has been archived.
pub const NEW_REQUEST: &str = "new-personal-save";
/// The Docker helper mounts just this person's data at an in-session path.
pub const MOUNT: &str = "personal-save-mount";

/// The guard outlives the emulator, so a second room cannot write the same save.
#[derive(Debug)]
pub struct Personal {
    held: crate::lock::Held,
    /// Persistent payload directory, independent of the numbered room.
    directory: PathBuf,
    /// Mounted into Dolphin's container ([`mount`]): a Wii game keeps its
    /// whole NAND in this folder, and what Dolphin rebuilds at each start is
    /// removed when the save is released ([`crate::nand::tidy`]).
    dolphin: bool,
}

impl Personal {
    /// L'identité du fichier verrou que cet emplacement tient.
    #[must_use]
    pub fn lock_identity(&self) -> Option<(u64, u64)> {
        self.held.identity()
    }
}

/// Released: a save Dolphin played is tidied first, while its lock is still
/// held (the fields, the lock among them, drop after this body).
///
/// The worker drops Dolphin's session before tidying the save. The session
/// stops the container on a normal shutdown. If the Docker client has to be
/// killed, the container may outlive it.
impl Drop for Personal {
    fn drop(&mut self) {
        if !self.dolphin {
            return;
        }
        match crate::nand::tidy(&self.directory) {
            Ok(0) => {}
            Ok(removed) => tracing::info!(
                removed,
                slot = %self.directory.display(),
                "la NAND de la sauvegarde est rangée: seules les données des jeux restent"
            ),
            Err(error) => tracing::warn!(
                %error,
                slot = %self.directory.display(),
                "la NAND de la sauvegarde n'a pas pu être rangée; la partie suivante la rangera"
            ),
        }
    }
}

/// What [`begin`] found.
#[derive(Debug)]
pub enum Begun {
    /// The save is held for this room until the guard is dropped.
    Held(Personal),
    /// Another room plays a save of this person in this game: the n°1's lock
    /// is taken. The room stays on its menu.
    Busy,
    /// Resuming a save numbered from 2 that does not exist. Nothing is
    /// created: resuming is not a new game. The room stays on its menu.
    ///
    /// A third answer rather than an error: an error stops the worker, which
    /// restarts on the same session files and would stop again, in a loop.
    Absent,
}

/// The personal folder of `choice` for `person`, or `InvalidInput`.
fn personal_folder(choice: SaveChoice, person: &str) -> io::Result<String> {
    crate::saves::folder_for(choice, Some(person))
        .filter(|folder| folder.starts_with("joueur-"))
        .ok_or_else(|| io::Error::from(io::ErrorKind::InvalidInput))
}

/// Record the user's action, rather than treating every process restart as new.
///
/// Only a new game of a known person writes a request, and it names the
/// numbered folder (`joueur-<key>-s<n>` from n°2). Every other choice removes
/// a previous one.
///
/// # Errors
/// The request cannot be persisted or a previous request cannot be removed.
pub fn request(session: &Path, choice: SaveChoice, person: &str, rom_file: &str) -> io::Result<()> {
    let path = session.join(NEW_REQUEST);
    match (choice, personal_folder(choice, person)) {
        // Sans suivre de lien (ADR D36) : un nom provisoire neuf, renommé
        // par-dessus, comme `crate::session_file` le fait pour chaque choix.
        (SaveChoice::New(_), Ok(folder)) => crate::session_file::write_no_follow(
            session,
            NEW_REQUEST,
            serde_json::json!({"game": rom_file, "person": folder})
                .to_string()
                .as_bytes(),
        ),
        _ => remove(&path),
    }
}

/// Lock a person's save of one game and honour a new-game action once,
/// retaining its history.
///
/// `game` is the game's folder: `<personal root>/<key>` for Dolphin,
/// `<state>/<title>` for an adapter. The save lives in it, under
/// [`crate::saves::folder_for`].
///
/// The lock is ALWAYS the n°1's, `.personal-locks/joueur-<key>`, whatever the
/// number played: two rooms never play two saves of one person in one game
/// at once (sauvegardes multiples, owner's answer 7). It is computed apart,
/// from the n°1's new game, never by cutting the folder's name. For the n°1
/// it is the file of before the numbers, so an older worker and this one
/// exclude each other too. Another person, or another game, has another lock.
///
/// # Errors
/// The choice has no personal folder (tout débloqué, or no usable person),
/// or the slot, history, lock or request cannot be safely written.
pub fn begin(
    game: &Path,
    choice: SaveChoice,
    person: &str,
    session: &Path,
    rom_file: &str,
) -> io::Result<Begun> {
    let folder = personal_folder(choice, person)?;
    let first = personal_folder(SaveChoice::New(SaveNumber::FIRST), person)?;
    let lock = game.join(".personal-locks").join(first);
    let Some(held) = crate::lock::take_switch(&lock)? else {
        return Ok(Begun::Busy);
    };
    let directory = game.join(&folder);
    if directory.is_symlink() {
        return Err(io::Error::from(io::ErrorKind::InvalidInput));
    }
    // Reprendre un n°n qui manque ne le crée pas. Le n°1, lui, se crée encore
    // à la reprise, comme avant les numéros: un salon d'avant compte dessus.
    if matches!(choice, SaveChoice::Resume(_))
        && choice.needs_person()
        && !directory.try_exists()?
    {
        return Ok(Begun::Absent);
    }
    if new_requested(&directory, session, rom_file)? {
        if directory.exists() {
            let history = game.join("history");
            std::fs::create_dir_all(&history)?;
            let unique = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map_err(io::Error::other)?
                .as_nanos();
            let archive = history.join(format!("{folder}-{unique}"));
            if archive.exists() {
                return Err(io::Error::from(io::ErrorKind::AlreadyExists));
            }
            std::fs::rename(&directory, archive)?;
        }
        std::fs::create_dir_all(&directory)?;
        remove(&session.join(NEW_REQUEST))?;
    } else {
        std::fs::create_dir_all(&directory)?;
    }
    Ok(Begun::Held(Personal {
        held,
        directory,
        dolphin: false,
    }))
}

fn new_requested(directory: &Path, session: &Path, rom_file: &str) -> io::Result<bool> {
    // A filename is at most 255 bytes and our identity folder at most 100
    // (96 for the n°1, `-s99` for the last number). Four KiB covers their
    // JSON escapes and bounds a damaged local request.
    //
    // Read without following a link nor waiting on a pipe (ADR D36): the
    // container writes this folder. Anything at this name that is not a
    // small regular file is a damaged request, refused like broken JSON, so
    // it never discards existing progress.
    let Some(bytes) = crate::session_file::read_regular(session, NEW_REQUEST, 4096)? else {
        return match std::fs::symlink_metadata(session.join(NEW_REQUEST)) {
            Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(false),
            Err(error) => Err(error),
            Ok(_) => Err(io::Error::from(io::ErrorKind::InvalidData)),
        };
    };
    let value: serde_json::Value =
        serde_json::from_slice(&bytes).map_err(|_| io::Error::from(io::ErrorKind::InvalidData))?;
    if value.get("game").and_then(serde_json::Value::as_str) != Some(rom_file)
        || value.get("person").and_then(serde_json::Value::as_str)
            != directory.file_name().and_then(|name| name.to_str())
    {
        return Err(io::Error::from(io::ErrorKind::InvalidData));
    }
    Ok(true)
}

/// Keep Dolphin's links inside its session, while mounting the account's data
/// onto that target. Only the selected account is exposed to this container.
///
/// From here on the save is Dolphin's: released, it is tidied
/// ([`crate::nand::tidy`]).
///
/// # Errors
/// A path is outside the mounted session, contains a line break or cannot be written.
pub fn mount(session: &Path, local: &Path, source: &mut Personal) -> io::Result<()> {
    let inside = local.strip_prefix(session.join("saves")).ok();
    if inside.is_none_or(|path| {
        path.components().count() != 2
            || !path
                .components()
                .all(|p| matches!(p, std::path::Component::Normal(_)))
    }) || !local.is_absolute()
        || !source.directory.is_absolute()
    {
        return Err(io::Error::from(io::ErrorKind::InvalidInput));
    }
    let from = source
        .directory
        .to_str()
        .ok_or_else(|| io::Error::from(io::ErrorKind::InvalidInput))?;
    let to = local
        .to_str()
        .ok_or_else(|| io::Error::from(io::ErrorKind::InvalidInput))?;
    if from.contains(['\n', '\r']) || to.contains(['\n', '\r']) {
        return Err(io::Error::from(io::ErrorKind::InvalidInput));
    }
    std::fs::create_dir_all(local)?;
    crate::session_file::write_no_follow(session, MOUNT, format!("{from}\n{to}\n").as_bytes())?;
    source.dolphin = true;
    Ok(())
}

/// Remove a previous mount when launching a shared or anonymous save.
///
/// # Errors
/// A stale mount file exists but cannot be removed.
pub fn clear_mount(session: &Path) -> io::Result<()> {
    remove(&session.join(MOUNT))
}

fn remove(path: &Path) -> io::Result<()> {
    match std::fs::remove_file(path) {
        Ok(()) => Ok(()),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(e),
    }
}

#[cfg(test)]
#[expect(
    clippy::unwrap_used,
    reason = "a panic IS the failure signal in a test"
)]
mod tests {
    use super::*;

    const NEW_FIRST: SaveChoice = SaveChoice::New(SaveNumber::FIRST);
    const RESUME_FIRST: SaveChoice = SaveChoice::Resume(SaveNumber::FIRST);

    fn new(raw: u8) -> SaveChoice {
        SaveChoice::New(SaveNumber::new(raw).unwrap())
    }

    fn resume(raw: u8) -> SaveChoice {
        SaveChoice::Resume(SaveNumber::new(raw).unwrap())
    }

    fn folder(choice: SaveChoice, person: &str) -> String {
        crate::saves::folder_for(choice, Some(person)).unwrap()
    }

    /// The guard, or why there is none.
    fn held(begun: Begun) -> Result<Personal, String> {
        match begun {
            Begun::Held(personal) => Ok(personal),
            other => Err(format!("{other:?}")),
        }
    }

    #[test]
    fn a_new_game_request_cannot_reset_another_account() -> Result<(), Box<dyn std::error::Error>> {
        let root = tempfile::tempdir()?;
        let session = root.path().join("room");
        std::fs::create_dir(&session)?;
        let a = root.path().join(folder(RESUME_FIRST, "a@example.com"));
        let b = root.path().join(folder(RESUME_FIRST, "b@example.com"));
        std::fs::create_dir(&b)?;
        std::fs::write(b.join("progress"), b"belongs to B")?;
        request(&session, NEW_FIRST, "a@example.com", "game.iso")?;
        assert!(
            begin(
                root.path(),
                NEW_FIRST,
                "b@example.com",
                &session,
                "game.iso"
            )
            .is_err()
        );
        assert_eq!(std::fs::read(b.join("progress"))?, b"belongs to B");
        assert!(
            begin(
                root.path(),
                NEW_FIRST,
                "a@example.com",
                &session,
                "another-game.iso"
            )
            .is_err()
        );
        assert!(!a.exists());
        let accepted = held(begin(
            root.path(),
            NEW_FIRST,
            "a@example.com",
            &session,
            "game.iso",
        )?)?;
        assert_eq!(accepted.directory, a);
        assert!(!accepted.directory.join("progress").exists());
        assert!(!session.join(NEW_REQUEST).exists());
        Ok(())
    }

    #[test]
    fn a_broken_request_never_discards_existing_progress() -> Result<(), Box<dyn std::error::Error>>
    {
        let root = tempfile::tempdir()?;
        let session = root.path().join("room");
        std::fs::create_dir(&session)?;
        let slot = root.path().join(folder(RESUME_FIRST, "a@example.com"));
        std::fs::create_dir(&slot)?;
        std::fs::write(slot.join("progress"), b"keep this")?;
        let start = || {
            begin(
                root.path(),
                RESUME_FIRST,
                "a@example.com",
                &session,
                "game.iso",
            )
        };
        for broken in [
            "not JSON".to_owned(),
            "x".repeat(4097),
            serde_json::json!({"game":"game.iso"}).to_string(),
        ] {
            std::fs::write(session.join(NEW_REQUEST), broken)?;
            assert!(start().is_err());
            assert_eq!(std::fs::read(slot.join("progress"))?, b"keep this");
        }
        // Neither a link to a valid request nor a pipe is read (ADR D36): a
        // link is refused like a damaged request, and a pipe never blocks.
        let elsewhere = root.path().join("elsewhere");
        std::fs::write(
            &elsewhere,
            serde_json::json!({"game":"game.iso","person":slot.file_name().and_then(|n| n.to_str())}).to_string(),
        )?;
        std::fs::remove_file(session.join(NEW_REQUEST))?;
        std::os::unix::fs::symlink(&elsewhere, session.join(NEW_REQUEST))?;
        assert!(start().is_err());
        assert_eq!(std::fs::read(slot.join("progress"))?, b"keep this");
        std::fs::remove_file(session.join(NEW_REQUEST))?;
        nix::unistd::mkfifo(
            &session.join(NEW_REQUEST),
            nix::sys::stat::Mode::from_bits_truncate(0o644),
        )?;
        assert!(start().is_err());
        std::fs::remove_file(session.join(NEW_REQUEST))?;
        request(&session, RESUME_FIRST, "a@example.com", "game.iso")?;
        held(start()?)?;
        Ok(())
    }

    #[test]
    fn new_then_resume_preserves_history_and_separates_two_accounts()
    -> Result<(), Box<dyn std::error::Error>> {
        let root = tempfile::tempdir()?;
        let session = root.path().join("room");
        std::fs::create_dir(&session)?;
        let start = |choice, person| begin(root.path(), choice, person, &session, "game.iso");
        request(&session, NEW_FIRST, "alex+test@example.com", "game.iso")?;
        let first = held(start(NEW_FIRST, "alex+test@example.com")?)?;
        assert!(!session.join(NEW_REQUEST).exists());
        std::fs::write(first.directory.join("progress"), b"first account")?;
        assert!(matches!(
            start(RESUME_FIRST, "alex+test@example.com")?,
            Begun::Busy
        ));
        let other = held(start(RESUME_FIRST, "alex-test@example.com")?)?;
        assert!(!other.directory.join("progress").exists());
        std::fs::write(other.directory.join("progress"), b"second account")?;
        drop(first);
        let mut resumed = held(start(RESUME_FIRST, "alex+test@example.com")?)?;
        assert_eq!(
            std::fs::read(resumed.directory.join("progress"))?,
            b"first account"
        );
        let local = session
            .join("saves/game")
            .join(folder(RESUME_FIRST, "alex+test@example.com"));
        mount(&session, &local, &mut resumed)?;
        assert_eq!(
            std::fs::read_to_string(session.join(MOUNT))?,
            format!("{}\n{}\n", resumed.directory.display(), local.display())
        );
        assert!(mount(&session, &root.path().join("outside"), &mut resumed).is_err());
        drop(resumed);
        request(&session, NEW_FIRST, "alex+test@example.com", "game.iso")?;
        let fresh = held(start(NEW_FIRST, "alex+test@example.com")?)?;
        assert!(!fresh.directory.join("progress").exists());
        assert_eq!(
            std::fs::read(other.directory.join("progress"))?,
            b"second account"
        );
        let archives: Vec<_> =
            std::fs::read_dir(root.path().join("history"))?.collect::<Result<_, _>>()?;
        assert_eq!(archives.len(), 1);
        assert_eq!(
            std::fs::read(archives[0].path().join("progress"))?,
            b"first account"
        );
        clear_mount(&session)?;
        assert!(!session.join(MOUNT).exists());
        Ok(())
    }

    /// Deux sauvegardes d'une même personne et d'un même jeu s'excluent ; deux
    /// personnes, non (sauvegardes multiples, réponse 7 du propriétaire).
    ///
    /// Le verrou est celui du n°1 pour tous les numéros. Pris sur le nom
    /// numéroté, il laisserait Ana jouer son n°1 et son n°2 du même jeu dans
    /// deux salles à la fois.
    #[test]
    fn two_saves_of_one_person_in_one_game_exclude_each_other_two_people_do_not()
    -> Result<(), Box<dyn std::error::Error>> {
        let root = tempfile::tempdir()?;
        let session = root.path().join("room");
        std::fs::create_dir(&session)?;
        let game = root.path().join("tennis");
        let other_game = root.path().join("melee");
        let ana = "ana@labo.invalid";
        let first = held(begin(&game, RESUME_FIRST, ana, &session, "t.xci")?)?;

        for choice in [new(2), resume(1), NEW_FIRST] {
            assert!(
                matches!(begin(&game, choice, ana, &session, "t.xci")?, Begun::Busy),
                "Ana a ouvert {choice} pendant que son n°1 tourne"
            );
        }
        assert!(
            !game.join(folder(new(2), ana)).exists(),
            "une salle refusée a créé le n°2"
        );
        // Les jumeaux: Bo joue le même jeu, et Ana un autre jeu, en même temps.
        let bo = held(begin(&game, new(2), "bo@labo.invalid", &session, "t.xci")?)?;
        let elsewhere = held(begin(&other_game, new(2), ana, &session, "m.rvz")?)?;
        // Le verrou est le fichier d'avant les numéros, et lui seul.
        let locks: Vec<_> = std::fs::read_dir(game.join(".personal-locks"))?
            .map(|entry| entry.map(|e| e.file_name().to_string_lossy().into_owned()))
            .collect::<Result<_, _>>()?;
        assert!(locks.contains(&folder(NEW_FIRST, ana)), "{locks:?}");
        assert!(!locks.iter().any(|name| name.ends_with("-s2")), "{locks:?}");
        drop((first, bo, elsewhere));
        held(begin(&game, new(2), ana, &session, "t.xci")?)?;
        Ok(())
    }

    /// Un worker d'avant tient le verrou du n°1 sous son nom d'aujourd'hui:
    /// le n°2 attend lui aussi.
    #[test]
    fn a_worker_of_before_holding_the_first_save_holds_them_all()
    -> Result<(), Box<dyn std::error::Error>> {
        let root = tempfile::tempdir()?;
        let session = root.path().join("room");
        std::fs::create_dir(&session)?;
        let ana = "ana@labo.invalid";
        let lock = root
            .path()
            .join(".personal-locks")
            .join(folder(RESUME_FIRST, ana));
        let before = crate::lock::take_switch(&lock)?.ok_or("verrou occupé")?;

        assert!(matches!(
            begin(root.path(), resume(2), ana, &session, "g.iso")?,
            Begun::Busy
        ));
        drop(before);
        std::fs::create_dir(root.path().join(folder(resume(2), ana)))?;
        held(begin(root.path(), resume(2), ana, &session, "g.iso")?)?;
        Ok(())
    }

    /// Reprendre n'est pas une nouvelle partie: un n°3 qui manque n'est pas
    /// créé, et la salle reste sur son menu. Le créer ferait jouer à Ana une
    /// partie vide sous le nom de sa sauvegarde n°3.
    #[test]
    fn resuming_is_not_a_new_game() -> Result<(), Box<dyn std::error::Error>> {
        let root = tempfile::tempdir()?;
        let session = root.path().join("room");
        std::fs::create_dir(&session)?;
        let ana = "ana@labo.invalid";
        let third = root.path().join(folder(resume(3), ana));

        assert!(matches!(
            begin(root.path(), resume(3), ana, &session, "g.iso")?,
            Begun::Absent
        ));
        assert!(!third.exists(), "la reprise a créé le n°3");
        // Le verrou n'est pas resté pris.
        assert!(matches!(
            begin(root.path(), resume(3), ana, &session, "g.iso")?,
            Begun::Absent
        ));

        // Les jumeaux. Le n°3 qui existe se reprend, avec ce qu'il contient.
        std::fs::create_dir(&third)?;
        std::fs::write(third.join("progress"), b"n3")?;
        let resumed = held(begin(root.path(), resume(3), ana, &session, "g.iso")?)?;
        assert_eq!(std::fs::read(resumed.directory.join("progress"))?, b"n3");
        drop(resumed);
        // Une nouvelle partie n°4 crée son dossier.
        request(&session, new(4), ana, "g.iso")?;
        let fourth = held(begin(root.path(), new(4), ana, &session, "g.iso")?)?;
        assert_eq!(fourth.directory, root.path().join(folder(new(4), ana)));
        assert!(fourth.directory.is_dir());
        drop(fourth);
        // Reprendre le n°1 qui manque le crée, comme avant les numéros: un
        // salon d'avant envoie `2` à quelqu'un qui n'a encore rien.
        let first = held(begin(root.path(), RESUME_FIRST, ana, &session, "g.iso")?)?;
        assert!(first.directory.is_dir());
        Ok(())
    }

    /// Une nouvelle partie n°n nomme le n°n dans sa demande, et une archive
    /// du n°n garde sa forme `history/<dossier>-<chiffres>`, sans toucher au
    /// n°1.
    #[test]
    fn a_numbered_new_game_archives_only_its_own_save() -> Result<(), Box<dyn std::error::Error>> {
        let root = tempfile::tempdir()?;
        let session = root.path().join("room");
        std::fs::create_dir(&session)?;
        let ana = "ana@labo.invalid";
        let first = root.path().join(folder(NEW_FIRST, ana));
        let second = root.path().join(folder(new(2), ana));
        for (dir, text) in [(&first, "n1"), (&second, "n2")] {
            std::fs::create_dir(dir)?;
            std::fs::write(dir.join("progress"), text)?;
        }

        request(&session, new(2), ana, "g.iso")?;
        let named: serde_json::Value =
            serde_json::from_slice(&std::fs::read(session.join(NEW_REQUEST))?)?;
        assert_eq!(named["person"], folder(new(2), ana));
        let fresh = held(begin(root.path(), new(2), ana, &session, "g.iso")?)?;

        assert!(!fresh.directory.join("progress").exists());
        assert_eq!(std::fs::read(first.join("progress"))?, b"n1");
        let archives: Vec<_> = std::fs::read_dir(root.path().join("history"))?
            .map(|entry| entry.map(|e| e.file_name().to_string_lossy().into_owned()))
            .collect::<Result<_, _>>()?;
        let [archive] = archives.as_slice() else {
            panic!("{archives:?}");
        };
        let digits = archive
            .strip_prefix(&format!("{}-", folder(new(2), ana)))
            .ok_or("archive mal nommée")?;
        assert!(!digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit()));
        assert_eq!(
            std::fs::read(root.path().join("history").join(archive).join("progress"))?,
            b"n2"
        );
        // Le jumeau: reprendre le n°2 retire la demande.
        request(&session, new(3), ana, "g.iso")?;
        request(&session, resume(2), ana, "g.iso")?;
        assert!(!session.join(NEW_REQUEST).exists());
        Ok(())
    }

    /// Un choix sans dossier personnel n'est pas une sauvegarde à tenir: tout
    /// débloqué, ou un numéro sans personne utilisable.
    #[test]
    fn only_a_personal_save_is_begun() -> Result<(), Box<dyn std::error::Error>> {
        let root = tempfile::tempdir()?;
        let session = root.path().join("room");
        std::fs::create_dir(&session)?;
        for (choice, person) in [
            (SaveChoice::Unlocked, "ana@labo.invalid"),
            (NEW_FIRST, "..."),
            (resume(3), ""),
        ] {
            let refused = begin(root.path(), choice, person, &session, "g.iso");
            assert!(
                refused.is_err_and(|e| e.kind() == io::ErrorKind::InvalidInput),
                "{choice} {person:?}"
            );
        }
        assert_eq!(std::fs::read_dir(root.path())?.count(), 1, "seule la salle");
        Ok(())
    }

    /// Une sauvegarde que Dolphin a montée est rangée quand elle est rendue:
    /// la NAND d'un jeu Wii n'y garde que les données des jeux (8 décembre
    /// 2026, voir `crate::nand`), avant que le verrou ne tombe. Le jumeau: une
    /// sauvegarde tenue sans montage, celle d'un adaptateur, n'est pas touchée.
    #[test]
    fn a_save_dolphin_mounted_is_tidied_when_released_and_only_it()
    -> Result<(), Box<dyn std::error::Error>> {
        let root = tempfile::tempdir()?;
        let session = root.path().join("room");
        std::fs::create_dir(&session)?;
        let ana = "ana@labo.invalid";
        let nand = |directory: &Path| -> io::Result<()> {
            let data = directory.join("Wii/title/00010004/524d4350/data");
            std::fs::create_dir_all(&data)?;
            std::fs::write(data.join("rksys.dat"), b"progression")?;
            std::fs::write(directory.join("Wii/fst.bin"), b"fst")
        };
        for mounted in [true, false] {
            let mut save = held(begin(root.path(), resume(1), ana, &session, "kart.rvz")?)?;
            let directory = save.directory.clone();
            nand(&directory)?;
            if mounted {
                let local = session.join("saves/kart").join(folder(resume(1), ana));
                mount(&session, &local, &mut save)?;
            }
            drop(save);
            assert_eq!(
                directory.join("Wii/fst.bin").exists(),
                !mounted,
                "monté: {mounted}"
            );
            assert_eq!(
                std::fs::read(directory.join("Wii/title/00010004/524d4350/data/rksys.dat"))?,
                b"progression"
            );
            // Rendue, rangée ou non: le verrou est libre.
            held(begin(root.path(), resume(1), ana, &session, "kart.rvz")?)?;
            std::fs::remove_dir_all(directory.join("Wii"))?;
        }
        Ok(())
    }
}
