//! What games this machine has, and in what order.
//!
//! # Why an index on the wire and a name on disk
//!
//! A browser asks for a game by its **position** in this list, never by a path.
//! A position can only ever select something the worker itself found, so a
//! client cannot ask for `../../etc/shadow` however it is written — the invalid
//! state is unrepresentable rather than checked for.
//!
//! The choice is REMEMBERED by name, though, because a position is only stable
//! while the directory is. Dropping a new game in would otherwise silently
//! change which one a restart resumes. Name to persist, index to transmit, and
//! neither does the other's job.
//!
//! **Amended on 2026-11-21 (ADR D23): the name is now transmitted too.** Each
//! catalogue entry carries a `key`, its file name, and a page or the lobby
//! launches by it. The property above survives: a key is compared for equality
//! with the names this scan found ([`position_of`]) and never joined to a path,
//! so it still cannot name anything outside the library. What the position
//! could not do is keep naming the same game once a file that sorts before it
//! arrives. The position stays accepted for a page opened before the change.

use std::path::{Path, PathBuf};

/// Extensions Dolphin can boot for a `GameCube` disc.
///
/// Deliberately not "every file in the directory": a half-copied download or a
/// stray text file would otherwise appear as a game and fail at boot, which is
/// the kind of thing a person blames the room for.
pub(crate) const PLAYABLE: [&str; 5] = ["rvz", "iso", "gcm", "ciso", "gcz"];

/// One game on this machine.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Rom {
    /// Where it is, for handing to Dolphin.
    pub path: PathBuf,
    /// What to call it on screen: the file name, cleaned of the cataloguing
    /// that dump collections carry. See [`title`].
    pub name: String,
    /// The file name, which is what a choice is REMEMBERED by.
    ///
    /// Separate from `name` because the display name is now allowed to change
    /// when the cleaning rules improve, and a remembered choice must not stop
    /// matching because a title lost a parenthesis.
    pub file: String,
}

/// Groups a dump collection adds, and that nobody wants to read on a menu.
///
/// Deliberately a short list of KNOWN shapes rather than "drop every
/// parenthesis": one of the games here is `Mario Kart Double Dash (Retro Track
/// Grand Prix)`, where the parenthesis is the name of the hack and the only
/// thing distinguishing it. A rule that strips everything would have renamed it
/// to a game it is not.
fn is_cataloguing(group: &str) -> bool {
    const REGIONS: [&str; 16] = [
        "usa",
        "europe",
        "japan",
        "world",
        "australia",
        "korea",
        "france",
        "germany",
        "spain",
        "italy",
        "netherlands",
        "sweden",
        "brazil",
        "canada",
        "asia",
        "taiwan",
    ];
    let lower = group.trim().to_lowercase();

    // A region, or a list of them: `USA, Europe`.
    if lower.split(',').all(|part| REGIONS.contains(&part.trim())) {
        return true;
    }
    // A revision: `Rev 2`, `Rev A`.
    if let Some(rest) = lower.strip_prefix("rev ")
        && !rest.is_empty()
        && rest.chars().all(|c| c.is_ascii_alphanumeric())
    {
        return true;
    }
    // A language list: `En,Fr,De,Es,It`. Two letters each, at least two of them,
    // because a single `En` is more likely part of a title than a catalogue tag.
    let languages: Vec<&str> = group.split(',').map(str::trim).collect();
    languages.len() >= 2
        && languages.iter().all(|code| {
            code.len() == 2
                && code.starts_with(|c: char| c.is_ascii_uppercase())
                && code.ends_with(|c: char| c.is_ascii_lowercase())
        })
}

/// The name a person reads, from the name a dump carries.
///
/// `Mario Party 4 (Europe) (En,Fr,De,Es,It) (Rev 2)` becomes `Mario Party 4`.
/// Anything that is not recognised cataloguing stays, parentheses included.
#[must_use]
pub fn title(stem: &str) -> String {
    let mut out = String::with_capacity(stem.len());
    let mut rest = stem;
    while let Some(open) = rest.find('(') {
        let Some(close) = rest[open..].find(')') else {
            break;
        };
        let group = &rest[open + 1..open + close];
        if is_cataloguing(group) {
            // The text before the group is kept; the group and the space that
            // introduced it go together, or every removal leaves a double space.
            out.push_str(rest[..open].trim_end());
            out.push(' ');
        } else {
            out.push_str(&rest[..=open + close]);
        }
        rest = &rest[open + close + 1..];
    }
    out.push_str(rest);
    out.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// Every game across `dirs`, sorted by name so a position means the same thing
/// twice.
///
/// Plusieurs dossiers et pas un seul, parce qu'une console par dossier est la
/// façon dont ces collections se rangent: `roms/gc` d'un côté, `roms/wii` de
/// l'autre. Le conteneur monte le dossier du jeu qu'on lance, donc un dossier de
/// plus ne demande rien de plus ailleurs.
///
/// **Un nom de fichier ne peut apparaître qu'une fois.** Le choix d'un jeu est
/// retenu par son NOM DE FICHIER, et deux fichiers du même nom dans deux
/// dossiers rendraient ce souvenir ambigu: la salle redémarrerait sur l'un ou
/// sur l'autre selon l'ordre du balayage. Le second est écarté, avec une ligne
/// qui le dit, plutôt que de laisser une salle choisir toute seule.
#[must_use]
pub fn scan_all(dirs: &[PathBuf]) -> Vec<Rom> {
    let mut roms: Vec<Rom> = Vec::new();
    for dir in dirs {
        for rom in scan(dir) {
            if let Some(already) = roms.iter().find(|kept| kept.file == rom.file) {
                tracing::warn!(
                    file = rom.file,
                    kept = %already.path.display(),
                    skipped = %rom.path.display(),
                    "deux jeux portent le même nom de fichier: le second est écarté"
                );
                continue;
            }
            roms.push(rom);
        }
    }
    roms.sort_by(|left, right| left.name.cmp(&right.name));
    roms
}

/// Every game in `dir`, sorted by name so a position means the same thing twice.
///
/// An unreadable directory is an empty library rather than an error: a room with
/// no games is a room that says so, and a worker that refuses to start because a
/// directory moved is worse than one that starts and tells you it is empty.
#[must_use]
pub fn scan(dir: &Path) -> Vec<Rom> {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return Vec::new();
    };
    let mut roms: Vec<Rom> = entries
        .flatten()
        .filter_map(|entry| {
            // Le type de l'entrée elle-même: un lien reste un lien, jamais
            // suivi. `registered` refuse aussi un lien, de son côté.
            let kind = entry.file_type().ok()?;
            let path = entry.path();
            // Un dossier n'entre que par sa fiche, et seulement pour une
            // console à jeux en dossier (la PS4, 2 décembre 2026).
            if let Some(game) = crate::switch::registered(&path) {
                return Some(Rom {
                    name: game.name,
                    file: path.file_name()?.to_string_lossy().into_owned(),
                    path,
                });
            }
            // Le reste est pour Dolphin, qui ne lance qu'un fichier ordinaire:
            // ni un dossier sans fiche, ni un lien.
            if !kind.is_file() {
                return None;
            }
            let extension = path.extension()?.to_str()?.to_lowercase();
            if !PLAYABLE.contains(&extension.as_str()) {
                return None;
            }
            // Une fiche à côté dit que ce disque n'est pas pour Dolphin, même
            // refusée: l'`.iso` est partagé avec la Xbox 360, la PS2 et la PS3.
            // Le donner à Dolphin en ferait un jeu « ? », et `dolphin-tool`
            // le relirait à chaque démarrage tant qu'il ne le reconnaît pas:
            // un disque muet n'est jamais gardé en cache (`disc::disc_of`).
            if crate::switch::has_sidecar(&path) {
                tracing::warn!(
                    rom = %path.display(),
                    "la fiche de ce jeu est refusée: il n'entre pas au catalogue"
                );
                return None;
            }
            let stem = path.file_stem()?.to_string_lossy().into_owned();
            Some(Rom {
                name: title(&stem),
                file: path.file_name()?.to_string_lossy().into_owned(),
                path,
            })
        })
        .collect();
    roms.sort_by(|left, right| left.name.cmp(&right.name));
    roms
}

/// The library as the page reads it.
///
/// Hand-rolled rather than a serialisation crate, because this is the only JSON
/// the worker produces and a dependency that exists for one string is a
/// dependency to keep up to date for ever. What that costs is the escaping,
/// which is therefore written out and tested rather than assumed: a game called
/// `Zelda "Ocarina"` would otherwise produce a document the page cannot parse,
/// and the room would show an empty library with nothing to explain it.
///
/// `players` is here for one reason: it is the worker that decides how many pads
/// a room has, because it is the worker that tells Dolphin which ports hold one
/// at boot. It used to be configured a second time on the control plane, which
/// meant two settings that had to agree and nothing making them. Anything that
/// needs the number now asks the thing that knows it.
#[must_use]
pub fn catalogue_json(
    roms: &[Rom],
    art: &[Option<crate::banner::Art>],
    consoles: &[crate::disc::Console],
    current: Option<usize>,
    players: u8,
) -> String {
    let mut out = format!("{{\"players\":{players},\"current\":");
    match current {
        Some(index) => out.push_str(&index.to_string()),
        // `null`, not `-1`: a page checking `=== null` cannot be caught out by
        // a number it has to know the meaning of.
        None => out.push_str("null"),
    }
    out.push_str(",\"roms\":");
    push_entries(&mut out, roms, art, consoles);
    out.push('}');
    out
}

/// The version of [`library_file`], read by the lobby. Raised on any change a
/// reader could misread; a reader refuses a version it does not know.
pub const LIBRARY_FILE_VERSION: u32 = 1;

/// The library as a file, for a reader that has no room to ask (ADR D24).
///
/// The same entries as [`catalogue_json`], written by the same function, so the
/// lobby lists games with the titles this crate cleaned and the keys a page
/// launches with. Nothing room-specific: no `current`, no `players`. `scanned_ms`
/// is when the scan ran, in milliseconds since the Unix epoch; the lobby keeps
/// the freshest of the rooms' files.
#[must_use]
pub fn library_file(
    roms: &[Rom],
    art: &[Option<crate::banner::Art>],
    consoles: &[crate::disc::Console],
    scanned_ms: u128,
) -> String {
    let mut out =
        format!("{{\"version\":{LIBRARY_FILE_VERSION},\"scanned_ms\":{scanned_ms},\"roms\":");
    push_entries(&mut out, roms, art, consoles);
    out.push('}');
    out
}

/// Writes [`library_file`] at `path` so a reader sees the old file or the new
/// one, never half of either.
///
/// A temporary file in the SAME directory, flushed to disk, then renamed over
/// the old one: a rename within one file system replaces the name atomically.
/// Writing in place would let the lobby read a truncated document while a room
/// restarts, and it reads exactly then, since a scan is a restart.
///
/// # Errors
/// The file system's error. The temporary file is removed on failure, and the
/// previous file, if any, is left as it was.
pub fn write_library_file(path: &Path, contents: &str) -> std::io::Result<()> {
    use std::io::Write as _;
    let Some(dir) = path.parent().filter(|dir| !dir.as_os_str().is_empty()) else {
        return Err(std::io::Error::new(
            std::io::ErrorKind::InvalidInput,
            "the library file needs a directory",
        ));
    };
    std::fs::create_dir_all(dir)?;
    let mut temporary = tempfile_in(dir)?;
    let written = temporary
        .1
        .write_all(contents.as_bytes())
        .and_then(|()| temporary.1.sync_all())
        .and_then(|()| std::fs::rename(&temporary.0, path));
    if written.is_err() {
        let _ = std::fs::remove_file(&temporary.0);
    }
    written
}

/// A new file beside the target, named after this process so two rooms writing
/// their own files at once never share one. `create_new` refuses a name left
/// behind by a previous run rather than writing through it.
fn tempfile_in(dir: &Path) -> std::io::Result<(PathBuf, std::fs::File)> {
    let path = dir.join(format!(".catalogue.json.{}.tmp", std::process::id()));
    let _ = std::fs::remove_file(&path);
    let file = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&path)?;
    Ok((path, file))
}

/// Le dossier, à côté du fichier de la bibliothèque, où chaque image attend le
/// salon (ADR D45).
pub const ART_FOLDER: &str = "art";

/// La plus grosse image écrite pour le salon, qui refuse plus gros.
///
/// La même borne que la lecture d'une image déposée (`switch::art`, un Mio,
/// l'affiche officielle de Mario Tennis pesant 497 170 octets le 9 septembre
/// 2026). Une bannière GameCube encodée pèse quelques kilo-octets.
pub const ART_MAX_BYTES: usize = 1_048_576;

/// Le nom du fichier où l'image d'un jeu est écrite: l'empreinte SHA-256 de
/// sa clé, en hexadécimal.
///
/// Une clé est un nom de fichier, avec ses espaces, ses accents et parfois un
/// point devant. Une empreinte fait 64 caractères sans surprise, et le salon la
/// recalcule depuis la clé sans jamais joindre la clé à un chemin.
#[must_use]
pub fn art_file_name(key: &str) -> String {
    use sha2::{Digest as _, Sha256};
    format!("{:x}.png", Sha256::digest(key.as_bytes()))
}

/// Ce que [`write_art_files`] a fait, pour le journal et les essais.
#[derive(Debug, Default, Clone, Copy, PartialEq, Eq)]
pub struct ArtWritten {
    /// Images écrites, neuves ou changées.
    pub written: usize,
    /// Images déjà là, octet pour octet.
    pub kept: usize,
    /// Images retirées: jeu parti, image perdue ou devenue trop grosse.
    pub removed: usize,
}

/// Écrit l'image de chaque jeu là où le salon la lit sans salle ouverte.
///
/// `dir` est le dossier du fichier de la bibliothèque. Les images vont dans
/// `dir/art/`, une par jeu qui en a une, sous [`art_file_name`]. Celles des
/// jeux partis, ou qui n'ont plus d'image, sont retirées: le salon ne doit pas
/// servir l'affiche d'un jeu que la salle ne peut plus lancer. Un fichier dont
/// le nom n'a pas cette forme n'est jamais touché.
///
/// Sans suivre aucun lien (ADR D36). Le conteneur de Dolphin monte le dossier
/// de session en écriture: un lien posé à la place de `art`, ou d'une image,
/// ferait écrire le worker ailleurs sur l'hôte. Le dossier s'ouvre donc avec
/// `O_NOFOLLOW`, chaque image s'écrit sous un nom neuf (`O_EXCL`) puis se
/// renomme par-dessus, ce qui remplace un lien au lieu de le suivre.
///
/// Une image identique n'est pas réécrite: chaque démarrage de salle balaie la
/// bibliothèque, et réécrire changerait l'heure du fichier pour rien.
///
/// # Errors
/// L'erreur du système de fichiers sur le dossier (absent, lien, refusé). Une
/// image qui ne s'écrit pas fait aussi rendre l'erreur, après avoir essayé les
/// autres: une salle n'en a pas besoin pour jouer, et le worker le dit.
pub fn write_art_files(
    dir: &Path,
    roms: &[Rom],
    art: &[Option<crate::banner::Art>],
) -> std::io::Result<ArtWritten> {
    use nix::errno::Errno;
    use nix::fcntl::OFlag;
    use nix::sys::stat::Mode;
    use std::os::fd::AsRawFd as _;

    let parent = std::fs::File::open(dir)?;
    match nix::sys::stat::mkdirat(&parent, ART_FOLDER, Mode::from_bits_truncate(0o755)) {
        Ok(()) | Err(Errno::EEXIST) => {}
        Err(errno) => return Err(errno.into()),
    }
    let folder = nix::fcntl::openat(
        &parent,
        ART_FOLDER,
        OFlag::O_RDONLY | OFlag::O_DIRECTORY | OFlag::O_NOFOLLOW | OFlag::O_CLOEXEC,
        Mode::empty(),
    )?;
    let mut done = ArtWritten::default();
    let mut wanted = std::collections::HashSet::new();
    let mut failed = None;
    for (rom, found) in roms.iter().zip(art) {
        let Some(found) = found
            .as_ref()
            .filter(|found| found.png.len() <= ART_MAX_BYTES)
        else {
            continue;
        };
        let name = art_file_name(&rom.file);
        if same_picture(&folder, &name, &found.png) {
            done.kept += 1;
        } else if let Err(error) = write_picture(&folder, &name, &found.png) {
            failed = Some(error);
            continue;
        } else {
            done.written += 1;
        }
        wanted.insert(name);
    }
    // La liste du dossier ouvert, par son descripteur: un lien posé à la place
    // de `art` entre-temps ne changerait pas le dossier qu'on lit.
    let listed = std::fs::read_dir(format!("/proc/self/fd/{}", folder.as_raw_fd()))?;
    for entry in listed.flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        if ours(&name) && !wanted.contains(&name) {
            match nix::unistd::unlinkat(
                &folder,
                name.as_str(),
                nix::unistd::UnlinkatFlags::NoRemoveDir,
            ) {
                Ok(()) => done.removed += 1,
                Err(errno) => failed = Some(errno.into()),
            }
        }
    }
    failed.map_or(Ok(done), Err)
}

/// Un nom que [`write_art_files`] a pu écrire: une image ou son fichier
/// provisoire. Rien d'autre n'est jamais retiré.
fn ours(name: &str) -> bool {
    let hex = |part: &str| {
        part.len() == 64 && part.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
    };
    if let Some(stem) = name.strip_suffix(".png") {
        return hex(stem);
    }
    name.strip_prefix('.')
        .and_then(|rest| rest.strip_suffix(".tmp"))
        .and_then(|rest| rest.split_once(".png."))
        .is_some_and(|(stem, pid)| {
            hex(stem) && !pid.is_empty() && pid.bytes().all(|b| b.is_ascii_digit())
        })
}

/// Vrai quand ce nom est déjà un fichier ordinaire qui porte ces octets.
fn same_picture(folder: &std::os::fd::OwnedFd, name: &str, png: &[u8]) -> bool {
    use nix::fcntl::OFlag;
    use std::io::Read as _;
    let Ok(fd) = nix::fcntl::openat(
        folder,
        name,
        OFlag::O_RDONLY | OFlag::O_NOFOLLOW | OFlag::O_NONBLOCK | OFlag::O_CLOEXEC,
        nix::sys::stat::Mode::empty(),
    ) else {
        return false;
    };
    let file = std::fs::File::from(fd);
    let Ok(meta) = file.metadata() else {
        return false;
    };
    if !meta.is_file() || meta.len() != png.len() as u64 {
        return false;
    }
    let mut kept = Vec::with_capacity(png.len());
    file.take(png.len() as u64 + 1)
        .read_to_end(&mut kept)
        .is_ok()
        && kept == png
}

/// Écrit une image sous un nom neuf, puis la renomme par-dessus l'ancienne.
fn write_picture(folder: &std::os::fd::OwnedFd, name: &str, png: &[u8]) -> std::io::Result<()> {
    use nix::fcntl::OFlag;
    use std::io::Write as _;
    let provisional = format!(".{name}.{}.tmp", std::process::id());
    let _ = nix::unistd::unlinkat(
        folder,
        provisional.as_str(),
        nix::unistd::UnlinkatFlags::NoRemoveDir,
    );
    let fd = nix::fcntl::openat(
        folder,
        provisional.as_str(),
        OFlag::O_WRONLY | OFlag::O_CREAT | OFlag::O_EXCL | OFlag::O_NOFOLLOW | OFlag::O_CLOEXEC,
        nix::sys::stat::Mode::from_bits_truncate(0o644),
    )?;
    let written = std::fs::File::from(fd).write_all(png).and_then(|()| {
        nix::fcntl::renameat(folder, provisional.as_str(), folder, name).map_err(Into::into)
    });
    if written.is_err() {
        let _ = nix::unistd::unlinkat(
            folder,
            provisional.as_str(),
            nix::unistd::UnlinkatFlags::NoRemoveDir,
        );
    }
    written
}

/// L'ordre d'ouvrir une salle directement sur un jeu, posé par le salon (D17).
///
/// Dans le dossier de session, à côté de `chosen-rom`. Le salon l'écrit avant
/// de démarrer l'unité; le worker le lit et le RETIRE à son démarrage, avant
/// d'agir, puis le passe à `remember_choice` comme un lancement venu du port
/// de contrôle. Le salon n'écrit donc ni `chosen-rom`, ni la manette retenue
/// pour le jeu, ni la demande de partie neuve: une seule fonction écrit cet
/// ensemble, et un jeu Wii ne démarre pas sur la manette d'un autre jeu.
pub const OPEN_ORDER: &str = "ouvrir-sur";

/// La première ligne d'un ordre. Une autre version est refusée.
const OPEN_ORDER_HEADER: &str = "nel3ab-ouvrir 1";

/// Ce qu'un ordre peut peser.
///
/// Le plus long ordre légal fait 342 octets: l'en-tête et son retour (16),
/// une clé de 255 octets (`GameKey::MAX_BYTES`) et le sien, le champ
/// « sauvegarde » le plus long, `2-99` ou `0-99`, et le sien, une identité de
/// 64 octets (la borne de la ligne de lancement) et le sien. Il en faisait
/// 339 avant les numéros de sauvegarde (sauvegardes multiples, 8 décembre
/// 2026), mesuré par `the_longest_legal_order_fits_and_a_bigger_file_is_refused`
/// et par le vecteur partagé avec le salon. 512 borne la lecture avec de la
/// marge (règle « Measure a read bound on the longest legal message »).
///
/// Un fichier plus long est lu coupé à la borne plus un octet, et cette coupe
/// ne peut jamais passer pour un ordre: chaque champ est borné par
/// [`OpenOrder::parse`], donc un ordre entier fait 342 octets au plus, et un
/// texte de 513 octets n'en est pas un. Pas de seconde comparaison de taille:
/// elle ne pourrait échouer que là où l'analyse échoue déjà, et son mutant
/// survivrait à tout essai.
pub const OPEN_ORDER_MAX: usize = 512;

/// Un ordre d'ouverture, lu et validé.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OpenOrder {
    /// Le jeu, par sa clé, résolue contre CETTE bibliothèque par [`position_of`].
    pub key: nel3ab_protocol::GameKey,
    /// Le champ « sauvegarde », celui de la ligne de lancement.
    pub save: nel3ab_protocol::SaveChoice,
    /// Qui ouvre, pour l'emplacement personnel; vide quand personne n'est nommé.
    pub person: String,
}

impl OpenOrder {
    /// L'ordre tel que le salon l'écrit, chaque ligne terminée par `\n`.
    #[must_use]
    pub fn encode(&self) -> String {
        let person = if self.person.is_empty() {
            "-"
        } else {
            &self.person
        };
        format!(
            "{OPEN_ORDER_HEADER}\n{}\n{}\n{person}\n",
            self.key.as_str(),
            self.save
        )
    }

    /// Un ordre entier, ou rien.
    ///
    /// Quatre lignes exactement, la dernière terminée: un fichier coupé n'est
    /// pas un ordre. Une clé ne peut pas contenir de retour à la ligne (c'est un
    /// caractère de contrôle, refusé par `GameKey`), et une identité ne porte
    /// aucun blanc, comme sur la ligne de lancement.
    ///
    /// Le champ « sauvegarde » se lit comme sur la ligne de lancement
    /// ([`nel3ab_protocol::SaveChoice::parse`]), et un numéro de 2 à 99 exige
    /// une personne: l'ordre qui dit `2-3` pour `-` est refusé. Un worker
    /// d'avant refusait aussi `2-3`, par son `matches!(save, "0" | "1" | "2")`,
    /// et la salle restait sur le menu que le salon a posé en l'ouvrant.
    #[must_use]
    pub fn parse(text: &str) -> Option<Self> {
        let body = text.strip_suffix('\n')?;
        let [header, key, save, person] = body.split('\n').collect::<Vec<_>>()[..] else {
            return None;
        };
        if header != OPEN_ORDER_HEADER {
            return None;
        }
        let save = nel3ab_protocol::SaveChoice::parse(save).ok()?;
        if person.is_empty() || person.len() > 64 || person.chars().any(char::is_whitespace) {
            return None;
        }
        if save.needs_person() && person == "-" {
            return None;
        }
        Some(Self {
            key: nel3ab_protocol::GameKey::new(key).ok()?,
            save,
            person: if person == "-" {
                String::new()
            } else {
                person.to_owned()
            },
        })
    }
}

/// L'ordre d'ouverture posé dans ce dossier, RETIRÉ avant d'être rendu.
///
/// Retiré d'abord, et c'est la règle des demandes de partie neuve: un ordre
/// encore là après un plantage serait rejoué à chaque relance de la salle,
/// par-dessus le jeu que les joueurs auraient choisi depuis. Un ordre qu'on ne
/// peut pas retirer n'est donc pas suivi.
///
/// Sans suivre de lien (ADR D36): le conteneur écrit ce dossier. Un lien, un
/// tube ou un dossier à ce nom est retiré sans être lu; un fichier trop gros
/// ou mal formé aussi. Aucun ordre: `Ok(None)`.
///
/// # Errors
/// Le dossier ne s'ouvre pas, ou l'ordre ne peut pas être retiré.
pub fn take_open_order(session_dir: &Path) -> std::io::Result<Option<OpenOrder>> {
    use nix::errno::Errno;
    use nix::fcntl::OFlag;
    use std::io::Read as _;

    let dir = std::fs::File::open(session_dir)?;
    let opened = nix::fcntl::openat(
        &dir,
        OPEN_ORDER,
        OFlag::O_RDONLY | OFlag::O_NOFOLLOW | OFlag::O_NONBLOCK | OFlag::O_CLOEXEC,
        nix::sys::stat::Mode::empty(),
    );
    let text = match opened {
        Err(Errno::ENOENT) => return Ok(None),
        Err(_) => None,
        Ok(fd) => {
            let file = std::fs::File::from(fd);
            let mut bytes = Vec::new();
            let regular = file.metadata().is_ok_and(|meta| meta.is_file());
            (regular
                && file
                    .take(OPEN_ORDER_MAX as u64 + 1)
                    .read_to_end(&mut bytes)
                    .is_ok())
            .then(|| String::from_utf8(bytes).ok())
            .flatten()
        }
    };
    match nix::unistd::unlinkat(&dir, OPEN_ORDER, nix::unistd::UnlinkatFlags::NoRemoveDir) {
        Ok(()) => {}
        // Un dossier à ce nom: ce n'est pas un ordre, et il ne se rejoue pas.
        Err(Errno::EISDIR) => return Ok(None),
        Err(errno) => return Err(errno.into()),
    }
    Ok(text.as_deref().and_then(OpenOrder::parse))
}

/// The list of games, as both the room and the file describe them.
fn push_entries(
    out: &mut String,
    roms: &[Rom],
    art: &[Option<crate::banner::Art>],
    consoles: &[crate::disc::Console],
) {
    out.push('[');
    for (index, rom) in roms.iter().enumerate() {
        if index > 0 {
            out.push(',');
        }
        // `get` rather than an index, and a missing entry means no art rather
        // than a panic: the two slices are built together and are the same
        // length, but the worker must not die if that ever stops being true.
        let found = art.get(index).and_then(Option::as_ref);
        out.push_str("{\"name\":");
        quote(out, &rom.name);
        out.push_str(",\"maker\":");
        match found
            .map(|art| art.maker.as_str())
            .filter(|it| !it.is_empty())
        {
            Some(maker) => quote(out, maker),
            None => out.push_str("null"),
        }
        out.push_str(",\"about\":");
        match found
            .map(|art| art.about.as_str())
            .filter(|it| !it.is_empty())
        {
            Some(about) => quote(out, about),
            None => out.push_str("null"),
        }
        out.push_str(",\"art\":");
        out.push_str(if found.is_some() { "true" } else { "false" });
        // La console, parce que la page décide des choses avec: un jeu Wii n'a
        // pas de carte mémoire, donc le choix entre deux sauvegardes n'y décide
        // rien. Une valeur inconnue voyage telle quelle plutôt qu'en
        // « GameCube » par défaut: proposer un choix qui ne fait rien est pire
        // que ne pas le proposer.
        out.push_str(",\"console\":");
        quote(
            out,
            consoles
                .get(index)
                .copied()
                .unwrap_or(crate::disc::Console::Unknown)
                .code(),
        );
        // La clé, le nom de fichier: ce qu'une page renvoie pour lancer ce
        // jeu, et ce qui le désigne encore quand la liste a changé (ADR D23).
        out.push_str(",\"key\":");
        quote(out, &rom.file);
        // L'identifiant du titre, pour un jeu inscrit par son fichier voisin
        // (Switch, Switch 2). Ses sauvegardes sont rangées sous ce nom, et le
        // profil d'un joueur ne peut relier une sauvegarde à son jeu qu'avec
        // lui. Relu ici plutôt que porté par `Rom`: il ne sert qu'à décrire.
        out.push_str(",\"title_id\":");
        let console = consoles
            .get(index)
            .copied()
            .unwrap_or(crate::disc::Console::Unknown);
        match (console.registration() == crate::disc::Registration::Sidecar)
            .then(|| crate::switch::registered(&rom.path))
            .flatten()
        {
            Some(game) => quote(out, &game.title.to_ascii_lowercase()),
            None => out.push_str("null"),
        }
        out.push('}');
    }
    out.push(']');
}

/// Where a key sits in this library, by exact equality with a file name.
///
/// Never a path: the key is compared, not joined to anything. A key the scan
/// did not find is `None`, and so is anything shaped like a path, because no
/// file name in a directory contains a separator.
#[must_use]
pub fn position_of(roms: &[Rom], key: &nel3ab_protocol::GameKey) -> Option<usize> {
    roms.iter().position(|rom| rom.file == key.as_str())
}

/// One JSON string, escaped.
///
/// Pulled out of [`catalogue_json`] when the catalogue grew from a list of names
/// to four fields a game: escaping written once is escaping that cannot be right
/// in three places and wrong in the fourth.
fn quote(out: &mut String, what: &str) {
    out.push('"');
    for character in what.chars() {
        match character {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            // Anything a JSON string may not carry raw. A file name should
            // not contain a control character, but "should not" is not a
            // guarantee about somebody else's disk. A banner's sentence, on
            // the other hand, carries a real newline: the publishers laid
            // them out over two lines and the break is theirs.
            c if (c as u32) < 0x20 => {
                use std::fmt::Write as _;
                // The write cannot fail on a String; ignoring the result is
                // what `push_str` would have done anyway.
                let _ = write!(out, "\\u{:04x}", c as u32);
            }
            c => out.push(c),
        }
    }
    out.push('"');
}

#[cfg(test)]
#[expect(
    clippy::unwrap_used,
    reason = "a panic IS the failure signal in a test"
)]
mod tests {
    use super::*;

    fn touch(dir: &Path, name: &str) {
        std::fs::write(dir.join(name), b"not really a disc").unwrap();
    }

    #[test]
    fn every_playable_extension_is_found() {
        let dir = tempfile::tempdir().unwrap();
        for name in ["a.rvz", "b.iso", "c.gcm", "d.ciso", "e.gcz"] {
            touch(dir.path(), name);
        }

        let found = scan(dir.path());

        assert_eq!(found.len(), 5, "found {found:?}");
        assert_eq!(found[0].name, "a");
    }

    /// The negative twin. Without it, "finds the games" would pass just as well
    /// while listing every file in the directory, and the half-downloaded one
    /// would fail at boot with nothing to explain it.
    #[test]
    fn anything_dolphin_cannot_boot_is_not_a_game() {
        let dir = tempfile::tempdir().unwrap();
        for name in ["notes.txt", "cover.png", "melee.rvz.part", "no-extension"] {
            touch(dir.path(), name);
        }
        std::fs::create_dir(dir.path().join("saves.iso")).unwrap();

        let found = scan(dir.path());

        assert!(found.is_empty(), "found {found:?}");
    }

    fn sidecar(dir: &Path, name: &str, console: &str, title: &str) {
        std::fs::write(
            dir.join(format!("{name}.nel3ab.json")),
            format!(r#"{{"console":"{console}","name":"Cuphead","title":"{title}"}}"#),
        )
        .unwrap();
    }

    /// Un dossier PS4 suivi de sa fiche est un jeu, listé sous le nom de sa
    /// fiche et retenu par le nom du dossier (décidé le 2 décembre 2026). Ses
    /// voisins ne le sont pas: sa mise à jour `<TITRE>-UPDATE` et le dossier
    /// des contenus additionnels n'ont pas de fiche, un dossier sans fiche
    /// n'est jamais un jeu, et un lien vers le dossier inscrit n'est pas suivi.
    #[test]
    fn a_registered_playstation_4_folder_is_a_game_and_its_neighbours_are_not() {
        let dir = tempfile::tempdir().unwrap();
        let game = dir.path().join("CUSA20499");
        std::fs::create_dir(&game).unwrap();
        std::fs::write(game.join("eboot.bin"), b"fixture").unwrap();
        sidecar(dir.path(), "CUSA20499", "ps4", "CUSA20499");
        std::fs::create_dir(dir.path().join("CUSA20499-UPDATE")).unwrap();
        std::fs::create_dir_all(dir.path().join("addcont/CUSA20499")).unwrap();
        std::fs::create_dir(dir.path().join("CUSA11111")).unwrap();
        std::os::unix::fs::symlink(&game, dir.path().join("CUSA00001")).unwrap();
        sidecar(dir.path(), "CUSA00001", "ps4", "CUSA00001");

        let found = scan(dir.path());

        assert_eq!(
            found,
            [Rom {
                path: game,
                name: "Cuphead".to_owned(),
                file: "CUSA20499".to_owned(),
            }]
        );
    }

    /// Un lien vers un disque n'est pas un jeu, et le disque visé le reste dans
    /// son propre dossier: le jumeau prouve que la cible est bien un jeu.
    #[test]
    fn a_link_to_a_disc_is_not_a_game() {
        let home = tempfile::tempdir().unwrap();
        let games = home.path().join("jeux");
        let other = home.path().join("autre");
        std::fs::create_dir_all(&games).unwrap();
        std::fs::create_dir_all(&other).unwrap();
        touch(&games, "Melee.rvz");
        std::os::unix::fs::symlink(games.join("Melee.rvz"), other.join("Lien.rvz")).unwrap();

        assert!(scan(&other).is_empty());
        assert_eq!(scan(&games).len(), 1);
    }

    /// Un dossier n'est un jeu que pour une console qui liste « folder »: la
    /// fiche d'une PS3 ou d'une Xbox 360 à côté d'un dossier n'inscrit rien, et
    /// un `.iso` suivi d'une fiche PS4 non plus (aucune extension ne porte un
    /// jeu PS4).
    #[test]
    fn a_folder_or_a_file_needs_the_storage_its_console_lists() {
        let dir = tempfile::tempdir().unwrap();
        std::fs::create_dir(dir.path().join("BLES01951")).unwrap();
        sidecar(dir.path(), "BLES01951", "ps3", "BLES01951");
        std::fs::create_dir(dir.path().join("Halo 3.iso")).unwrap();
        sidecar(dir.path(), "Halo 3.iso", "x360", "4D5307E6");
        touch(dir.path(), "Cuphead.iso");
        sidecar(dir.path(), "Cuphead.iso", "ps4", "CUSA20499");

        let found = scan(dir.path());

        assert!(found.is_empty(), "found {found:?}");
    }

    /// Un disque suivi d'une fiche refusée n'est plus donné à Dolphin: une
    /// fiche dit que ce disque n'est pas pour lui. Avant le 2 décembre 2026,
    /// une fiche PS3 au titre mal formé aurait fait d'un disque PS3 un jeu
    /// « ? » que Dolphin tenterait de lancer, et que `dolphin-tool` relirait à
    /// chaque démarrage de salle s'il ne le reconnaît pas (lu dans le code,
    /// jamais observé: aucun disque PS3 n'est encore passé dans une salle).
    /// Le jumeau: le même disque sans fiche reste sur le chemin de Dolphin.
    #[test]
    fn a_disc_whose_sidecar_is_refused_is_hidden_rather_than_handed_to_dolphin() {
        let dir = tempfile::tempdir().unwrap();
        touch(dir.path(), "Naruto.iso");
        sidecar(dir.path(), "Naruto.iso", "ps3", "SLES_549.45");
        touch(dir.path(), "Abime.iso");
        std::fs::write(dir.path().join("Abime.iso.nel3ab.json"), b"{pas du json").unwrap();
        touch(dir.path(), "Melee.iso");

        let names: Vec<String> = scan(dir.path()).into_iter().map(|rom| rom.file).collect();

        assert_eq!(names, ["Melee.iso"]);
    }

    /// A capital in an extension is still that extension. Real libraries have
    /// `.ISO` in them, and a game that vanishes because of its case is a bug
    /// report nobody can reproduce.
    #[test]
    fn the_case_of_an_extension_does_not_hide_a_game() {
        let dir = tempfile::tempdir().unwrap();
        touch(dir.path(), "Mario.ISO");

        assert_eq!(scan(dir.path()).len(), 1);
    }

    /// The whole reason a position can be sent over a wire: it means the same
    /// thing on both sides, and the same thing after a restart.
    #[test]
    fn the_order_is_by_name_so_a_position_is_stable() {
        let dir = tempfile::tempdir().unwrap();
        for name in ["zelda.iso", "animal.rvz", "melee.gcm"] {
            touch(dir.path(), name);
        }

        let names: Vec<String> = scan(dir.path()).into_iter().map(|rom| rom.name).collect();

        assert_eq!(names, ["animal", "melee", "zelda"]);
    }

    /// Ce que la bibliothèque doit afficher, à partir de ce que les collections
    /// de dumps écrivent vraiment.
    #[test]
    fn cataloguing_is_removed_from_the_name_on_screen() {
        for (raw, wanted) in [
            (
                "Mario Party 4 (Europe) (En,Fr,De,Es,It) (Rev 2)",
                "Mario Party 4",
            ),
            (
                "Mario Power Tennis (Europe) (En,Fr,De,Es,It)",
                "Mario Power Tennis",
            ),
            ("Super Mario Strikers (USA)", "Super Mario Strikers"),
            ("Zelda (USA, Europe)", "Zelda"),
            ("Something (Rev A)", "Something"),
        ] {
            assert_eq!(title(raw), wanted, "from {raw}");
        }
    }

    /// The negative twin, and the reason the rule is a list of known shapes
    /// rather than "drop every parenthesis": one game in this library IS its
    /// parenthesis. Stripping it would rename a hack to the game it modifies.
    #[test]
    fn a_parenthesis_that_is_part_of_the_title_survives() {
        for name in [
            "Mario Kart Double Dash (Retro Track Grand Prix)",
            "Super Smash Bros Melee",
            "Zelda (Collector's Edition)",
            "Wario Ware (Mega Party Games)",
        ] {
            assert_eq!(title(name), name);
        }
    }

    /// Un seul code de langue ressemble trop à un mot pour être retiré.
    #[test]
    fn one_word_that_looks_like_a_language_is_not_cataloguing() {
        assert_eq!(title("Something (En)"), "Something (En)");
    }

    /// The remembered choice keys on the FILE, not on what is displayed: the
    /// cleaning rules are allowed to improve without a room forgetting what it
    /// was playing.
    #[test]
    fn the_file_name_is_kept_beside_the_title() {
        let dir = tempfile::tempdir().unwrap();
        touch(dir.path(), "Mario Party 5 (Europe) (En,Fr,De,Es,It).rvz");

        let found = scan(dir.path());

        assert_eq!(found[0].name, "Mario Party 5");
        assert_eq!(found[0].file, "Mario Party 5 (Europe) (En,Fr,De,Es,It).rvz");
    }

    #[test]
    fn the_catalogue_says_which_game_is_running() {
        let roms = vec![
            Rom {
                path: "/a".into(),
                name: "Melee".to_owned(),
                file: "Melee.rvz".to_owned(),
            },
            Rom {
                path: "/b".into(),
                name: "Mario Kart".to_owned(),
                file: "Mario Kart.rvz".to_owned(),
            },
        ];

        assert_eq!(
            catalogue_json(&roms, &[], &[], Some(1), 4),
            r#"{"players":4,"current":1,"roms":[{"name":"Melee","maker":null,"about":null,"art":false,"console":"?","key":"Melee.rvz","title_id":null},{"name":"Mario Kart","maker":null,"about":null,"art":false,"console":"?","key":"Mario Kart.rvz","title_id":null}]}"#
        );
        // Nothing running is `null` rather than a number standing in for it.
        assert_eq!(
            catalogue_json(&roms, &[], &[], None, 4),
            r#"{"players":4,"current":null,"roms":[{"name":"Melee","maker":null,"about":null,"art":false,"console":"?","key":"Melee.rvz","title_id":null},{"name":"Mario Kart","maker":null,"about":null,"art":false,"console":"?","key":"Mario Kart.rvz","title_id":null}]}"#
        );
        assert_eq!(
            catalogue_json(&[], &[], &[], None, 1),
            r#"{"players":1,"current":null,"roms":[]}"#
        );
    }

    /// A name with a quote in it must not end the string early. Without this,
    /// one file on the disk empties the whole library and the page has nothing
    /// to say about why.
    #[test]
    fn a_name_cannot_break_out_of_the_document() {
        let roms = vec![Rom {
            path: "/a".into(),
            name: "Zelda \"Ocarina\" \\ tab\there".to_owned(),
            file: "z.rvz".to_owned(),
        }];

        let json = catalogue_json(&roms, &[], &[], Some(0), 2);

        assert_eq!(
            json,
            r#"{"players":2,"current":0,"roms":[{"name":"Zelda \"Ocarina\" \\ tab\u0009here","maker":null,"about":null,"art":false,"console":"?","key":"z.rvz","title_id":null}]}"#
        );
    }

    /// The words a disc carries go through the same escaping as its name, and a
    /// banner's sentence is the one that really contains a newline: publishers
    /// laid these out over two lines.
    #[test]
    fn the_words_from_a_banner_are_escaped_too() {
        let roms = vec![Rom {
            path: "/a".into(),
            name: "Melee".to_owned(),
            file: "m.rvz".to_owned(),
        }];
        let art = vec![Some(crate::banner::Art {
            png: Vec::new(),
            maker: "Nintendo".to_owned(),
            about: "ready to do \nbattle!".to_owned(),
        })];

        let json = catalogue_json(&roms, &art, &[], None, 4);

        assert_eq!(
            json,
            r#"{"players":4,"current":null,"roms":[{"name":"Melee","maker":"Nintendo","about":"ready to do \u000abattle!","art":true,"console":"?","key":"m.rvz","title_id":null}]}"#
        );
    }

    /// A disc whose banner gave nothing back must say so with `null` rather than
    /// with an empty string: a page that draws "par " and stops looks broken,
    /// and one that checks for null can simply not draw the line.
    #[test]
    fn a_game_with_no_words_says_null_rather_than_nothing() {
        let roms = vec![Rom {
            path: "/a".into(),
            name: "Melee".to_owned(),
            file: "m.rvz".to_owned(),
        }];
        let art = vec![Some(crate::banner::Art {
            png: vec![1],
            maker: String::new(),
            about: String::new(),
        })];

        let json = catalogue_json(&roms, &art, &[], None, 4);

        assert!(
            json.contains(r#""maker":null,"about":null,"art":true"#),
            "{json}"
        );
    }

    /// Plusieurs dossiers, une seule bibliothèque, et l'ordre est celui des noms.
    #[test]
    fn several_directories_become_one_library_sorted_by_name() {
        let home = tempfile::tempdir().unwrap();
        let gc = home.path().join("gc");
        let wii = home.path().join("wii");
        std::fs::create_dir_all(&gc).unwrap();
        std::fs::create_dir_all(&wii).unwrap();
        touch(&gc, "Melee.rvz");
        touch(&wii, "Mario Kart Wii.rvz");

        let found = scan_all(&[gc, wii]);

        assert_eq!(
            found
                .iter()
                .map(|rom| rom.name.as_str())
                .collect::<Vec<_>>(),
            ["Mario Kart Wii", "Melee"],
            "les deux dossiers se rangent ensemble, par nom"
        );
    }

    /// Le jumeau, et il porte la vraie règle: un dossier de plus ne doit pas
    /// PERDRE ce qu'un seul trouvait.
    #[test]
    fn a_second_directory_that_is_empty_changes_nothing() {
        let home = tempfile::tempdir().unwrap();
        let gc = home.path().join("gc");
        std::fs::create_dir_all(&gc).unwrap();
        touch(&gc, "Melee.rvz");

        let alone = scan(&gc);
        let with_empty = scan_all(&[gc, home.path().join("nulle-part")]);

        assert_eq!(with_empty, alone);
    }

    /// Deux fichiers du même nom dans deux dossiers: le second est écarté.
    ///
    /// Pas un caprice: le choix d'un jeu est retenu par son NOM DE FICHIER, donc
    /// deux fois le même nom rendrait ce souvenir ambigu, et la salle
    /// redémarrerait sur l'un ou sur l'autre selon l'ordre du balayage. Écarter
    /// se voit dans le menu; choisir au hasard ne se voit qu'un soir sur deux.
    #[test]
    fn the_same_file_name_twice_is_kept_once() {
        let home = tempfile::tempdir().unwrap();
        let first = home.path().join("un");
        let second = home.path().join("deux");
        std::fs::create_dir_all(&first).unwrap();
        std::fs::create_dir_all(&second).unwrap();
        touch(&first, "Melee.rvz");
        touch(&second, "Melee.rvz");

        let found = scan_all(&[first.clone(), second]);

        assert_eq!(found.len(), 1, "un nom de fichier, un jeu");
        assert_eq!(found[0].path, first.join("Melee.rvz"), "le premier trouvé");
    }

    #[test]
    fn a_directory_that_is_not_there_is_an_empty_library_not_a_failure() {
        assert!(scan(Path::new("/nowhere/at/all")).is_empty());
    }

    fn key(name: &str) -> nel3ab_protocol::GameKey {
        nel3ab_protocol::GameKey::new(name).unwrap()
    }

    /// Le défaut que la position avait, et que la clé n'a pas (ADR D23).
    ///
    /// Une page tient « Zelda » à la position 0. Un fichier qui se range avant
    /// lui arrive, la bibliothèque est relue: la position 0 désigne maintenant
    /// l'autre jeu, la clé désigne toujours Zelda.
    #[test]
    fn a_key_names_the_same_game_after_a_file_sorts_before_it() {
        let dir = tempfile::tempdir().unwrap();
        touch(dir.path(), "Zelda.rvz");
        let before = scan(dir.path());
        let held_position = 0;
        let held_key = key(&before[held_position].file);
        assert_eq!(before[held_position].name, "Zelda");

        touch(dir.path(), "Animal Crossing.rvz");
        let after = scan(dir.path());

        // Le jumeau qui montre le défaut: la même position, un autre jeu.
        assert_eq!(after[held_position].name, "Animal Crossing");
        let found = position_of(&after, &held_key).unwrap();
        assert_eq!(after[found].name, "Zelda");
        assert_eq!(found, 1);
    }

    /// Une clé que le balayage n'a pas trouvée ne désigne rien, et un fichier
    /// réel hors de la bibliothèque non plus: la clé est comparée, jamais
    /// jointe à un dossier.
    #[test]
    fn a_key_the_scan_did_not_find_names_nothing() {
        let home = tempfile::tempdir().unwrap();
        let games = home.path().join("gc");
        std::fs::create_dir_all(&games).unwrap();
        touch(&games, "Melee.rvz");
        touch(home.path(), "Elsewhere.rvz");
        let library = scan(&games);

        assert_eq!(position_of(&library, &key("Melee.rvz")), Some(0));
        assert_eq!(position_of(&library, &key("Elsewhere.rvz")), None);
        assert_eq!(
            position_of(&library, &key("melee.rvz")),
            None,
            "exact, casse comprise"
        );
        assert_eq!(
            position_of(&library, &key("Melee")),
            None,
            "le titre n'est pas la clé"
        );
        // Un chemin ne peut même pas devenir une clé.
        assert!(nel3ab_protocol::GameKey::new("../Elsewhere.rvz").is_err());
        assert!(nel3ab_protocol::GameKey::new(&games.join("Melee.rvz").to_string_lossy()).is_err());
    }

    fn melee() -> Vec<Rom> {
        vec![Rom {
            path: "/roms/gc/Melee.rvz".into(),
            name: "Melee".to_owned(),
            file: "Melee.rvz".to_owned(),
        }]
    }

    /// Le fichier de la bibliothèque porte les mêmes entrées que le catalogue
    /// d'une salle, et rien de ce qui appartient à une salle.
    #[test]
    fn the_library_file_has_the_room_entries_and_no_room_state() {
        let room = catalogue_json(&melee(), &[], &[crate::Console::GameCube], Some(0), 4);
        let file = library_file(
            &melee(),
            &[],
            &[crate::Console::GameCube],
            1_763_700_000_123,
        );

        assert_eq!(
            file,
            r#"{"version":1,"scanned_ms":1763700000123,"roms":[{"name":"Melee","maker":null,"about":null,"art":false,"console":"gc","key":"Melee.rvz","title_id":null}]}"#
        );
        let room: serde_json::Value = serde_json::from_str(&room).unwrap();
        let file: serde_json::Value = serde_json::from_str(&file).unwrap();
        assert_eq!(room["roms"], file["roms"]);
        assert!(file.get("current").is_none() && file.get("players").is_none());
        // Aucun chemin n'en sort: seul le nom du fichier voyage.
        assert!(!file.to_string().contains("/roms/"));
    }

    /// L'écriture remplace l'ancien fichier en entier et ne laisse rien à côté.
    #[test]
    fn the_library_file_replaces_the_old_one_and_leaves_no_temporary() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("salle").join("catalogue.json");

        write_library_file(&path, "{\"premier\":true}").unwrap();
        write_library_file(&path, "{\"second\":true}").unwrap();

        assert_eq!(std::fs::read_to_string(&path).unwrap(), "{\"second\":true}");
        let left: Vec<_> = std::fs::read_dir(path.parent().unwrap())
            .unwrap()
            .map(|entry| entry.unwrap().file_name())
            .collect();
        assert_eq!(left, ["catalogue.json"]);
    }

    /// Le jumeau: une écriture qui échoue laisse l'ancien fichier intact, au
    /// même chemin. Le dossier refuse toute création, donc le fichier
    /// temporaire ne peut pas naître.
    #[test]
    fn a_failed_write_keeps_the_previous_library_file() {
        use std::os::unix::fs::PermissionsExt as _;
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("catalogue.json");
        write_library_file(&path, "{\"ancien\":true}").unwrap();
        std::fs::set_permissions(dir.path(), std::fs::Permissions::from_mode(0o500)).unwrap();
        // La condition, vérifiée plutôt que supposée: sous root, ce dossier
        // accepterait la création et l'essai ne prouverait rien.
        let refused = std::fs::File::create(dir.path().join("sonde")).is_err();

        let written = write_library_file(&path, "{\"nouveau\":true}");

        std::fs::set_permissions(dir.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
        assert!(refused, "le dossier devait refuser les créations");
        assert!(written.is_err());
        assert_eq!(std::fs::read_to_string(&path).unwrap(), "{\"ancien\":true}");
        let left: Vec<_> = std::fs::read_dir(dir.path())
            .unwrap()
            .map(|entry| entry.unwrap().file_name().to_string_lossy().into_owned())
            .collect();
        assert_eq!(left, ["catalogue.json"]);
    }

    fn picture(png: &[u8]) -> crate::banner::Art {
        crate::banner::Art {
            png: png.to_vec(),
            maker: String::new(),
            about: String::new(),
        }
    }

    fn game(file: &str) -> Rom {
        Rom {
            path: PathBuf::from("/jeux").join(file),
            name: file.to_owned(),
            file: file.to_owned(),
        }
    }

    fn names_in(dir: &Path) -> Vec<String> {
        let mut names: Vec<_> = std::fs::read_dir(dir)
            .unwrap()
            .map(|entry| entry.unwrap().file_name().to_string_lossy().into_owned())
            .collect();
        names.sort();
        names
    }

    /// Le nom est l'empreinte de la clé, que le salon recalcule de son côté.
    /// Les valeurs viennent de `sha256sum` et sont épinglées des deux côtés
    /// (`test_catalogue.py`): un changement de calcul d'un seul côté rougit.
    #[test]
    fn a_picture_is_named_by_the_sha256_of_its_key() {
        assert_eq!(
            art_file_name("Melee.rvz"),
            "3b6604996f3f05b611a8f44a29e6a43dbab89fb8cc6e208e7c135e7ec1729c1d.png"
        );
        assert_eq!(
            art_file_name("Zelda (Europe) é.rvz"),
            "7b361ae8e27b325c40366af2ec35530a00d1154beae45708589e5a1a7456a58e.png"
        );
    }

    /// Une image par jeu qui en a une, aucune pour un jeu sans image.
    #[test]
    fn each_game_with_a_picture_gets_one_file_and_no_other() {
        let dir = tempfile::tempdir().unwrap();
        let roms = [game("Melee.rvz"), game("Sans image.iso")];

        let done =
            write_art_files(dir.path(), &roms, &[Some(picture(b"png de melee")), None]).unwrap();

        assert_eq!(
            done,
            ArtWritten {
                written: 1,
                kept: 0,
                removed: 0
            }
        );
        let folder = dir.path().join(ART_FOLDER);
        assert_eq!(names_in(&folder), [art_file_name("Melee.rvz")]);
        assert_eq!(
            std::fs::read(folder.join(art_file_name("Melee.rvz"))).unwrap(),
            b"png de melee"
        );
    }

    /// Le second balayage garde l'image identique, réécrit celle qui a changé,
    /// et retire celle d'un jeu parti. Un fichier d'un autre nom reste.
    #[test]
    fn a_rescan_keeps_rewrites_and_removes_only_its_own_files() {
        let dir = tempfile::tempdir().unwrap();
        let folder = dir.path().join(ART_FOLDER);
        let three = [game("a.rvz"), game("b.rvz"), game("c.rvz")];
        write_art_files(
            dir.path(),
            &three,
            &[
                Some(picture(b"a")),
                Some(picture(b"b")),
                Some(picture(b"c")),
            ],
        )
        .unwrap();
        std::fs::write(folder.join("note.txt"), "à garder").unwrap();
        // Une image posée par quelqu'un d'autre, sous un nom qui n'est pas une empreinte.
        std::fs::write(folder.join("affiche.png"), "à garder").unwrap();
        std::fs::write(
            folder.join(format!(".{}.42.tmp", art_file_name("x"))),
            "reste",
        )
        .unwrap();

        let two = [game("a.rvz"), game("b.rvz")];
        let done = write_art_files(
            dir.path(),
            &two,
            &[Some(picture(b"a")), Some(picture(b"b2"))],
        )
        .unwrap();

        assert_eq!(
            done,
            ArtWritten {
                written: 1,
                kept: 1,
                removed: 2
            }
        );
        let mut expected = vec![
            art_file_name("a.rvz"),
            art_file_name("b.rvz"),
            "affiche.png".to_owned(),
            "note.txt".to_owned(),
        ];
        expected.sort();
        assert_eq!(names_in(&folder), expected);
        assert_eq!(
            std::fs::read(folder.join(art_file_name("b.rvz"))).unwrap(),
            b"b2"
        );
    }

    /// Un jeu qui perd son image, ou dont l'image dépasse la borne, perd aussi
    /// son fichier: le salon ne sert pas une image que la salle n'a plus.
    #[test]
    fn a_picture_lost_or_too_big_is_removed() {
        let dir = tempfile::tempdir().unwrap();
        let roms = [game("a.rvz"), game("b.rvz")];
        write_art_files(
            dir.path(),
            &roms,
            &[Some(picture(b"a")), Some(picture(b"b"))],
        )
        .unwrap();

        let big = vec![0; ART_MAX_BYTES + 1];
        let done = write_art_files(dir.path(), &roms, &[None, Some(picture(&big))]).unwrap();

        assert_eq!(
            done,
            ArtWritten {
                written: 0,
                kept: 0,
                removed: 2
            }
        );
        assert!(names_in(&dir.path().join(ART_FOLDER)).is_empty());
        // Le jumeau: exactement la borne passe.
        let fits = vec![0; ART_MAX_BYTES];
        let done = write_art_files(dir.path(), &roms, &[None, Some(picture(&fits))]).unwrap();
        assert_eq!(done.written, 1);
    }

    /// Un lien posé à la place du dossier `art` n'est pas suivi: rien n'est
    /// écrit dans le dossier qu'il vise (ADR D36).
    #[test]
    fn a_link_in_place_of_the_folder_is_not_followed() {
        let dir = tempfile::tempdir().unwrap();
        let elsewhere = tempfile::tempdir().unwrap();
        std::os::unix::fs::symlink(elsewhere.path(), dir.path().join(ART_FOLDER)).unwrap();

        let done = write_art_files(dir.path(), &[game("a.rvz")], &[Some(picture(b"a"))]);

        assert!(done.is_err());
        assert!(names_in(elsewhere.path()).is_empty());
    }

    /// Un lien posé au nom d'une image est remplacé, et son fichier visé reste
    /// intact. Le jumeau ordinaire est l'essai d'écriture ci-dessus.
    #[test]
    fn a_link_in_place_of_a_picture_is_replaced_not_followed() {
        let dir = tempfile::tempdir().unwrap();
        let folder = dir.path().join(ART_FOLDER);
        std::fs::create_dir(&folder).unwrap();
        let victim = dir.path().join("victime");
        std::fs::write(&victim, "intact").unwrap();
        std::os::unix::fs::symlink(&victim, folder.join(art_file_name("a.rvz"))).unwrap();

        write_art_files(dir.path(), &[game("a.rvz")], &[Some(picture(b"a"))]).unwrap();

        assert_eq!(std::fs::read_to_string(&victim).unwrap(), "intact");
        let written = folder.join(art_file_name("a.rvz"));
        assert!(!written.is_symlink());
        assert_eq!(std::fs::read(written).unwrap(), b"a");
    }

    fn order(key: &str, save: &str, person: &str) -> OpenOrder {
        OpenOrder {
            key: nel3ab_protocol::GameKey::new(key).unwrap(),
            save: nel3ab_protocol::SaveChoice::parse(save).unwrap(),
            person: person.to_owned(),
        }
    }

    /// Ce que le salon écrit est ce que le worker lit. La chaîne est épinglée
    /// aussi côté salon (`test_salles.py`): un champ déplacé d'un côté rougit.
    #[test]
    fn an_order_reads_back_what_the_lobby_writes() {
        let written = "nel3ab-ouvrir 1\nZelda (Europe) é.rvz\n2\nnour@example.org\n";
        let wanted = order("Zelda (Europe) é.rvz", "2", "nour@example.org");
        assert_eq!(wanted.encode(), written);
        assert_eq!(OpenOrder::parse(written), Some(wanted));
        // Personne: un tiret, comme sur la ligne de lancement.
        let nobody = order("Melee.rvz", "0", "");
        assert_eq!(nobody.encode(), "nel3ab-ouvrir 1\nMelee.rvz\n0\n-\n");
        assert_eq!(OpenOrder::parse(&nobody.encode()), Some(nobody));
    }

    /// Les jumeaux: tout ce qui n'est pas un ordre entier est refusé.
    #[rstest::rstest]
    #[case::sans_fin("nel3ab-ouvrir 1\nMelee.rvz\n0\n-")]
    #[case::autre_version("nel3ab-ouvrir 2\nMelee.rvz\n0\n-\n")]
    #[case::emplacement_inconnu("nel3ab-ouvrir 1\nMelee.rvz\n3\n-\n")]
    #[case::numero_sans_personne("nel3ab-ouvrir 1\nMelee.rvz\n0-2\n-\n")]
    #[case::numero_un_ecrit_deux_fois("nel3ab-ouvrir 1\nMelee.rvz\n2-1\nnour\n")]
    #[case::cle_en_chemin("nel3ab-ouvrir 1\n../x.rvz\n0\n-\n")]
    #[case::cle_vide("nel3ab-ouvrir 1\n\n0\n-\n")]
    #[case::personne_vide("nel3ab-ouvrir 1\nMelee.rvz\n0\n\n")]
    #[case::personne_avec_blanc("nel3ab-ouvrir 1\nMelee.rvz\n0\nnour x\n")]
    #[case::ligne_de_trop("nel3ab-ouvrir 1\nMelee.rvz\n0\n-\nplus\n")]
    fn anything_but_a_whole_order_is_refused(#[case] text: &str) {
        assert_eq!(OpenOrder::parse(text), None);
    }

    /// Le plus long ordre légal tient sous la borne et arrive entier; un ordre
    /// qui atteint la borne est refusé, pas coupé.
    #[test]
    fn the_longest_legal_order_fits_and_a_bigger_file_is_refused() {
        let dir = tempfile::tempdir().unwrap();
        let longest = order(&"k".repeat(255), "2-99", &"p".repeat(64));
        assert_eq!(longest.encode().len(), 342);
        std::fs::write(dir.path().join(OPEN_ORDER), longest.encode()).unwrap();
        assert_eq!(take_open_order(dir.path()).unwrap(), Some(longest));

        let padded = format!(
            "{}{}",
            order("a.rvz", "0", "").encode(),
            " ".repeat(OPEN_ORDER_MAX)
        );
        std::fs::write(dir.path().join(OPEN_ORDER), padded).unwrap();
        assert_eq!(take_open_order(dir.path()).unwrap(), None);
        assert!(
            !dir.path().join(OPEN_ORDER).exists(),
            "un ordre refusé reste retiré"
        );
    }

    /// Les vecteurs que le salon lit aussi (contrats.md §2.6): chaque ordre se
    /// lit en ses champs et s'écrit en son texte, chaque ordre refusé l'est,
    /// et chaque champ refusé l'est aussi à la troisième ligne d'un ordre.
    #[test]
    fn the_orders_of_the_shared_vectors() {
        let vectors: serde_json::Value =
            serde_json::from_str(include_str!("../../protocol/save-field-vectors.json")).unwrap();
        let list = |key: &str, at_least: usize| {
            let list = vectors[key].as_array().unwrap().clone();
            assert!(list.len() >= at_least, "{key}: {} seulement", list.len());
            list
        };
        for wanted in list("ordres", 2) {
            let text = wanted["texte"].as_str().unwrap();
            let read = OpenOrder::parse(text).unwrap_or_else(|| panic!("refusé: {text:?}"));
            assert_eq!(read.key.as_str(), wanted["cle"].as_str().unwrap());
            assert_eq!(
                u64::from(read.save.code()),
                wanted["code"].as_u64().unwrap()
            );
            assert_eq!(
                read.save.number().map(|n| u64::from(n.get())),
                wanted["numero"].as_u64()
            );
            assert_eq!(
                Some(read.person.as_str()).filter(|p| !p.is_empty()),
                wanted["personne"].as_str()
            );
            assert_eq!(read.encode(), text);
            if let Some(bytes) = wanted["octets"].as_u64() {
                assert_eq!(text.len() as u64, bytes);
            }
        }
        for refused in list("ordres_refuses", 2) {
            let text = refused["texte"].as_str().unwrap();
            assert_eq!(OpenOrder::parse(text), None, "{}", refused["pourquoi"]);
        }
        let fields = vectors["champs"]["refuses"].as_array().unwrap();
        assert!(fields.len() >= 31);
        for field in fields {
            let text = format!(
                "nel3ab-ouvrir 1\nMelee.rvz\n{}\nnour@example.org\n",
                field.as_str().unwrap()
            );
            assert_eq!(OpenOrder::parse(&text), None, "{field}");
        }
        // Le jumeau: le même ordre avec un champ accepté passe.
        assert!(OpenOrder::parse("nel3ab-ouvrir 1\nMelee.rvz\n2-3\nnour@example.org\n").is_some());
    }

    /// L'ordre est retiré en le lisant: une relance de la salle ne le rejoue pas.
    #[test]
    fn an_order_is_taken_once() {
        let dir = tempfile::tempdir().unwrap();
        std::fs::write(
            dir.path().join(OPEN_ORDER),
            order("a.rvz", "0", "").encode(),
        )
        .unwrap();

        assert!(take_open_order(dir.path()).unwrap().is_some());
        assert!(!dir.path().join(OPEN_ORDER).exists());
        assert_eq!(take_open_order(dir.path()).unwrap(), None);
    }

    /// Un lien à la place de l'ordre est retiré sans être suivi: le fichier
    /// qu'il vise, un ordre valide, n'est ni lu ni effacé (ADR D36).
    #[test]
    fn a_link_in_place_of_the_order_is_removed_not_followed() {
        let dir = tempfile::tempdir().unwrap();
        let elsewhere = tempfile::tempdir().unwrap();
        let target = elsewhere.path().join("ordre");
        std::fs::write(&target, order("a.rvz", "0", "").encode()).unwrap();
        std::os::unix::fs::symlink(&target, dir.path().join(OPEN_ORDER)).unwrap();

        assert_eq!(take_open_order(dir.path()).unwrap(), None);
        assert!(!dir.path().join(OPEN_ORDER).is_symlink());
        assert!(target.exists());
    }

    /// Un ordre qu'on ne peut pas retirer n'est pas suivi.
    #[test]
    fn an_order_that_cannot_be_removed_is_not_followed() {
        use std::os::unix::fs::PermissionsExt as _;
        let dir = tempfile::tempdir().unwrap();
        std::fs::write(
            dir.path().join(OPEN_ORDER),
            order("a.rvz", "0", "").encode(),
        )
        .unwrap();
        std::fs::set_permissions(dir.path(), std::fs::Permissions::from_mode(0o500)).unwrap();
        // La condition, vérifiée plutôt que supposée: sous root, le retrait
        // passerait et l'essai ne prouverait rien.
        let refused = std::fs::File::create(dir.path().join("sonde")).is_err();

        let taken = take_open_order(dir.path());

        std::fs::set_permissions(dir.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
        assert!(refused, "le dossier devait refuser les écritures");
        assert!(taken.is_err());
    }
}
