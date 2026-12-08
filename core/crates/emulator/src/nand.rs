//! La NAND d'une sauvegarde Wii personnelle, rangée dans l'emplacement de la
//! personne.
//!
//! # Le défaut, du 21 novembre au 8 décembre 2026
//!
//! Une sauvegarde personnelle vit hors de la salle, et le conteneur de Dolphin
//! la monte à part (`docker/dolphin-in-docker.sh`, `-v
//! <personnel>:<session>/saves/...`, depuis 50597e6). Pour un jeu Wii, le lien
//! `Wii/title/<haut>/<bas>/data` de la NAND de la salle menait à ce montage. Or
//! un jeu Wii n'écrit pas sa partie en place: il l'écrit dans `/tmp` de la
//! NAND, puis la renomme vers ses données. `/tmp` restait dans le montage de la
//! session, les données dans celui de la personne, et le noyau refuse un
//! renommage entre deux montages (EXDEV), même quand les deux viennent du même
//! disque. Mario Kart Wii affichait « Could not write to/read from Wii System
//! Memory. », Mario Party 9 laissait sa partie dans `/tmp`: aucune sauvegarde
//! Wii personnelle ne s'écrivait, n°1 compris (labo Dolphin du 8 décembre
//! 2026, §3).
//!
//! # Ce que Dolphin 216ffb45 impose, lu dans son code
//!
//! - `/tmp` ne peut pas être un lien. Au démarrage d'IOS, `FSCore` efface
//!   `/tmp` et le recrée (`Core/IOS/FS/FileSystemProxy.cpp`, lignes 89 à 92).
//!   L'effacement passe par `std::filesystem::remove_all`, qui retire un lien
//!   sans le suivre, et la création fait un vrai dossier sous la racine de la
//!   NAND (`Core/IOS/FS/HostBackend/FS.cpp`, `Delete` et
//!   `CreateFileOrDirectory`).
//! - `/tmp` sert à toute la NAND, pas seulement aux parties: le `SYSCONF`
//!   (`Core/SysConf.cpp`, lignes 195 à 206, vers `/shared2/sys`) et le TMD du
//!   disque au lancement (`Core/IOS/ES/ES.cpp`, lignes 810 à 831, vers
//!   `/title/<haut>/<bas>/content`) passent aussi par un renommage depuis
//!   `/tmp`. La racine de la NAND garde aussi son `fst.bin`, réécrit par un
//!   renommage à côté de lui.
//! - Dolphin ne se rabat sur une copie qu'entre « redirections » de NAND
//!   (`HostFileSystem::Rename`), qu'aucune salle ne pose; et cette copie écrit
//!   la partie en place, sans l'atomicité que le jeu cherche avec `/tmp`.
//!
//! Toute la NAND doit donc être sur le montage des données. Ce montage ne
//! montre que la sauvegarde de la personne, rien d'autre de la racine
//! personnelle: la NAND vit DANS l'emplacement, sous [`FOLDER`], et Dolphin la
//! reçoit par son réglage `NANDRootPath` ([`root_override`]). La partie est à
//! sa place naturelle, `Wii/title/<haut>/<bas>/data`, sans aucun lien.
//!
//! # Ce qui reste, ce qui part
//!
//! Dolphin recrée le reste de sa NAND à chaque démarrage: `fst.bin`, le
//! `SYSCONF`, `setting.txt`, les fichiers `WiiConnect24` copiés de son `Sys`, le
//! ticket et le TMD lus sur le disque, `uid.sys`. Laissés là, ils feraient dire
//! à la fiche du salon, qui compte chaque fichier de l'emplacement, qu'une
//! sauvegarde jamais écrite par le jeu l'a été au dernier démarrage. [`tidy`]
//! les retire quand la partie finit, et ne garde que les données des jeux:
//! `title/<haut>/<bas>/data` de chaque titre qui n'est pas un titre système
//! (`00000001`: le menu Wii et les IOS). Les `.gci` d'un jeu GameCube qui
//! partagerait la clé de l'emplacement sont à sa racine, hors de [`FOLDER`]:
//! rien n'y touche.
//!
//! Le rangement ne suit aucun lien (ADR D36): l'emplacement est écrit par le
//! conteneur. Chaque dossier s'ouvre depuis le précédent avec `O_NOFOLLOW`, un
//! lien est retiré sans être suivi (`unlinkat` retire le lien, pas sa cible),
//! et un tube nommé ne fait jamais attendre (`O_NONBLOCK`).

use std::ffi::{OsStr, OsString};
use std::io;
use std::os::fd::OwnedFd;
use std::os::unix::ffi::OsStrExt as _;
use std::path::Path;

use nix::errno::Errno;
use nix::fcntl::OFlag;
use nix::sys::stat::Mode;
use nix::unistd::UnlinkatFlags;

use crate::error::EmulatorError;
use crate::process::ConfigOverride;

/// Le dossier de la NAND, dans l'emplacement personnel.
///
/// Le nom que Dolphin donne à la sienne sous `--user`: qui ouvre l'emplacement
/// y lit « la Wii de cette sauvegarde ».
pub const FOLDER: &str = "Wii";

/// Les titres d'une NAND.
const TITLES: &str = "title";
/// Les données d'un titre: la partie elle-même.
const DATA: &str = "data";
/// La moitié haute des titres système (menu Wii, IOS, BC, MIOS): aucune
/// partie de jeu n'y vit.
const SYSTEM: &str = "00000001";
/// Une profondeur que rien de légitime n'atteint. Un chemin de NAND a au plus
/// huit composants sous sa racine (`MaxPathDepth` de Dolphin); au-delà, un
/// arbre posé là par le conteneur arrête le rangement au lieu de le faire
/// descendre sans fin.
const DEPTH: usize = 16;

/// Le réglage qui donne à Dolphin la NAND de cet emplacement.
///
/// `local` est l'emplacement tel que le conteneur le voit: le point de montage
/// de la sauvegarde personnelle, sous `saves/` de la session
/// ([`crate::personal::mount`]).
///
/// # Errors
/// [`EmulatorError::InvalidOverride`] quand le chemin n'est pas de l'UTF-8 ou
/// contient un `=`, que Dolphin couperait en silence.
pub fn root_override(local: &Path) -> Result<ConfigOverride, EmulatorError> {
    let root = local.join(FOLDER);
    let value = root
        .to_str()
        .ok_or_else(|| EmulatorError::InvalidOverride {
            field: "value",
            value: root.to_string_lossy().into_owned(),
            reason: "the NAND path is not UTF-8",
        })?;
    ConfigOverride::new("Dolphin", "General", "NANDRootPath", value)
}

/// Retire de la NAND de l'emplacement tout ce que Dolphin recrée, et garde les
/// données des jeux.
///
/// Rend le nombre d'entrées retirées. Rien à ranger (pas de [`FOLDER`], ou
/// autre chose qu'un dossier à ce nom) rend zéro, sans rien toucher.
///
/// # Errors
/// L'emplacement ne s'ouvre pas, un dossier ne se lit pas ou une entrée ne se
/// retire pas, ou l'arbre dépasse la profondeur que rien de légitime
/// n'atteint. Ce qui a déjà été retiré l'est, le reste attend la partie
/// suivante: les données des jeux ne sont jamais ouvertes.
pub fn tidy(slot: &Path) -> io::Result<usize> {
    let slot = nix::fcntl::open(slot, folder_flags(), Mode::empty())?;
    let Some(nand) = folder(&slot, OsStr::new(FOLDER))? else {
        return Ok(0);
    };
    let mut removed = 0;
    for name in names(&nand)? {
        if name == TITLES
            && let Some(titles) = folder(&nand, &name)?
        {
            tidy_titles(&titles, &mut removed)?;
            continue;
        }
        remove(&nand, &name, 1, &mut removed)?;
    }
    Ok(removed)
}

/// Dans `title`: un titre système part entier, un titre de jeu ne garde que
/// ses données.
fn tidy_titles(titles: &OwnedFd, removed: &mut usize) -> io::Result<()> {
    for high in names(titles)? {
        let high_folder = if high == SYSTEM {
            None
        } else {
            folder(titles, &high)?
        };
        let Some(high_folder) = high_folder else {
            remove(titles, &high, 2, removed)?;
            continue;
        };
        for low in names(&high_folder)? {
            let Some(low_folder) = folder(&high_folder, &low)? else {
                remove(&high_folder, &low, 3, removed)?;
                continue;
            };
            for entry in names(&low_folder)? {
                if entry != DATA {
                    remove(&low_folder, &entry, 4, removed)?;
                }
            }
        }
    }
    Ok(())
}

/// `O_NOFOLLOW` refuse un lien, `O_DIRECTORY` tout ce qui n'est pas un dossier,
/// `O_NONBLOCK` un tube nommé sans attendre.
fn folder_flags() -> OFlag {
    OFlag::O_RDONLY | OFlag::O_DIRECTORY | OFlag::O_NOFOLLOW | OFlag::O_NONBLOCK | OFlag::O_CLOEXEC
}

/// `name`, ouvert comme un dossier depuis `parent`, ou rien quand ce n'en est
/// pas un (un lien, un fichier, un tube) ou qu'il n'existe plus.
///
/// Un lien vers un dossier répond `ENOTDIR` sous `O_DIRECTORY`, et non `ELOOP`
/// (Linux 7.0, mesuré le 8 décembre 2026 par la relecture de D36): les deux
/// veulent dire « pas un dossier à ouvrir ».
fn folder(parent: &OwnedFd, name: &OsStr) -> io::Result<Option<OwnedFd>> {
    match nix::fcntl::openat(parent, name, folder_flags(), Mode::empty()) {
        Ok(opened) => Ok(Some(opened)),
        Err(Errno::ELOOP | Errno::ENOTDIR | Errno::ENOENT) => Ok(None),
        Err(error) => Err(error.into()),
    }
}

/// Les noms d'un dossier ouvert, sans `.` ni `..`.
///
/// Lu sur une copie du descripteur, qui partage sa position: chaque dossier
/// n'est lu qu'une fois, juste après son ouverture.
fn names(folder: &OwnedFd) -> io::Result<Vec<OsString>> {
    let mut listing = nix::dir::Dir::from_fd(folder.try_clone()?)?;
    let mut names = Vec::new();
    for entry in listing.iter() {
        let entry = entry?;
        let name = OsStr::from_bytes(entry.file_name().to_bytes());
        if name != "." && name != ".." {
            names.push(name.to_owned());
        }
    }
    Ok(names)
}

/// Retire `name` de `parent`, et tout ce qu'il contient s'il est un dossier.
///
/// Un lien est retiré, jamais suivi: seul un vrai dossier, ouvert sans suivre
/// de lien, est descendu.
fn remove(parent: &OwnedFd, name: &OsStr, depth: usize, removed: &mut usize) -> io::Result<()> {
    if depth > DEPTH {
        return Err(io::Error::other(format!(
            "la NAND dépasse {DEPTH} niveaux: rangement arrêté"
        )));
    }
    let flag = match folder(parent, name)? {
        Some(inner) => {
            for child in names(&inner)? {
                remove(&inner, &child, depth + 1, removed)?;
            }
            UnlinkatFlags::RemoveDir
        }
        None => UnlinkatFlags::NoRemoveDir,
    };
    match nix::unistd::unlinkat(parent, name, flag) {
        Ok(()) => {
            *removed += 1;
            Ok(())
        }
        Err(Errno::ENOENT) => Ok(()),
        Err(error) => Err(error.into()),
    }
}

#[cfg(test)]
#[expect(
    clippy::unwrap_used,
    reason = "a panic IS the failure signal in a test"
)]
mod tests {
    use super::*;

    const KART: &str = "Wii/title/00010004/524d4350";
    const PARTY: &str = "Wii/title/00010000/53535145";

    /// Un fichier, ses dossiers créés.
    fn file(at: &Path, contents: &str) {
        std::fs::create_dir_all(at.parent().unwrap()).unwrap();
        std::fs::write(at, contents).unwrap();
    }

    /// Chaque fichier sous `root`, relatif, trié. Un lien compte comme un nom,
    /// jamais suivi.
    fn files(root: &Path) -> Vec<String> {
        fn walk(root: &Path, at: &Path, found: &mut Vec<String>) {
            for entry in std::fs::read_dir(at).unwrap() {
                let entry = entry.unwrap();
                let kind = entry.file_type().unwrap();
                if kind.is_dir() {
                    walk(root, &entry.path(), found);
                } else {
                    let relative = entry.path().strip_prefix(root).unwrap().to_path_buf();
                    found.push(relative.to_string_lossy().into_owned());
                }
            }
        }
        let mut found = Vec::new();
        walk(root, root, &mut found);
        found.sort();
        found
    }

    /// Une NAND comme Dolphin la laisse après une partie de Mario Kart Wii
    /// écrite, avec les données d'un second jeu et la carte d'un jeu GameCube
    /// qui partage la clé de l'emplacement.
    fn played(slot: &Path) {
        file(&slot.join("08-GM4E-MarioKart Double Dash!!.gci"), "carte");
        file(&slot.join("Wii/fst.bin"), "fst");
        file(&slot.join("Wii/sys/uid.sys"), "uid");
        file(&slot.join("Wii/shared2/sys/SYSCONF"), "sysconf");
        file(&slot.join("Wii/shared2/wc24/nwc24msg.cfg"), "wc24");
        file(&slot.join("Wii/tmp/banner.bin"), "à moitié");
        file(&slot.join("Wii/ticket/00010004/524d4350.tik"), "ticket");
        file(
            &slot.join("Wii/title/00000001/00000002/data/setting.txt"),
            "menu",
        );
        file(&slot.join(KART).join("content/title.tmd"), "tmd");
        file(&slot.join(KART).join("data/rksys.dat"), "progression");
        file(&slot.join(KART).join("data/banner.bin"), "bannière");
        file(&slot.join(PARTY).join("data/save.dat"), "autre jeu");
        std::fs::create_dir_all(slot.join("Wii/meta")).unwrap();
        nix::unistd::mkfifo(
            &slot.join("Wii/tmp/tube"),
            nix::sys::stat::Mode::from_bits_truncate(0o644),
        )
        .unwrap();
    }

    /// `tidy` sur un fil, borné à cinq secondes: un tube ouvert ferait attendre
    /// pour toujours, et le délai dépassé fait échouer l'essai.
    fn tidy_within(slot: &Path) -> io::Result<usize> {
        let (send, receive) = std::sync::mpsc::channel();
        let slot = slot.to_path_buf();
        std::thread::spawn(move || send.send(tidy(&slot)).unwrap());
        receive
            .recv_timeout(std::time::Duration::from_secs(5))
            .unwrap()
    }

    #[test]
    fn a_tidied_nand_keeps_only_the_games_data() {
        let root = tempfile::tempdir().unwrap();
        let slot = root.path().join("joueur-ana");
        played(&slot);
        let removed = tidy_within(&slot).unwrap();
        assert_eq!(
            files(&slot),
            [
                "08-GM4E-MarioKart Double Dash!!.gci",
                "Wii/title/00010000/53535145/data/save.dat",
                "Wii/title/00010004/524d4350/data/banner.bin",
                "Wii/title/00010004/524d4350/data/rksys.dat",
            ]
        );
        assert_eq!(
            std::fs::read_to_string(slot.join(KART).join("data/rksys.dat")).unwrap(),
            "progression"
        );
        // Chaque fichier et chaque dossier retirés comptent.
        assert!(removed >= 13, "{removed}");
        // Rangée deux fois, elle ne retire plus rien.
        assert_eq!(tidy_within(&slot).unwrap(), 0);
    }

    #[test]
    fn the_twin_a_slot_without_a_nand_is_left_as_it_is() {
        let root = tempfile::tempdir().unwrap();
        let slot = root.path().join("joueur-ana");
        file(&slot.join("08-GM4E-MarioKart Double Dash!!.gci"), "carte");
        file(&slot.join("tmp/banner.bin"), "pas une NAND");
        assert_eq!(tidy_within(&slot).unwrap(), 0);
        assert_eq!(
            files(&slot),
            ["08-GM4E-MarioKart Double Dash!!.gci", "tmp/banner.bin"]
        );
    }

    /// Le conteneur écrit l'emplacement (ADR D36): un lien posé à n'importe
    /// quel étage est retiré ou laissé, jamais suivi. Sa cible, hors de
    /// l'emplacement, garde son contenu. Le jumeau ordinaire de chaque étage est
    /// la NAND de `a_tidied_nand_keeps_only_the_games_data`.
    #[test]
    fn a_link_anywhere_in_the_nand_is_never_followed() {
        for at in [
            "Wii",
            "Wii/sys",
            "Wii/fst.bin",
            "Wii/title",
            "Wii/title/00000001",
            "Wii/title/00010004",
            "Wii/title/00010004/524d4350",
            "Wii/title/00010004/524d4350/content",
            "Wii/title/00010004/524d4350/data",
        ] {
            let root = tempfile::tempdir().unwrap();
            let outside = root.path().join("hors-de-l-emplacement");
            file(&outside.join("fst.bin"), "à l'hôte");
            file(&outside.join("data/rksys.dat"), "à l'hôte");
            file(&outside.join("content/title.tmd"), "à l'hôte");
            let slot = root.path().join("joueur-ana");
            played(&slot);
            let link = slot.join(at);
            if link.is_dir() {
                std::fs::remove_dir_all(&link).unwrap();
            } else {
                std::fs::remove_file(&link).unwrap();
            }
            std::os::unix::fs::symlink(&outside, &link).unwrap();
            tidy_within(&slot).unwrap();
            assert_eq!(
                files(&outside),
                ["content/title.tmd", "data/rksys.dat", "fst.bin"],
                "un lien à {at} a été suivi"
            );
        }
    }

    #[test]
    fn a_nand_deeper_than_anything_legitimate_stops_the_tidy() {
        for (levels, stops) in [(12, false), (20, true)] {
            let root = tempfile::tempdir().unwrap();
            let slot = root.path().join("joueur-ana");
            played(&slot);
            let mut deep = slot.join("Wii/tmp");
            for level in 0..levels {
                deep = deep.join(level.to_string());
            }
            file(&deep.join("fond"), "profond");
            assert_eq!(tidy_within(&slot).is_err(), stops, "{levels} niveaux");
            // Les données des jeux restent, que le rangement aille au bout ou non.
            assert_eq!(
                std::fs::read_to_string(slot.join(KART).join("data/rksys.dat")).unwrap(),
                "progression"
            );
        }
    }

    #[test]
    fn dolphin_gets_the_nand_inside_the_slot() {
        let local = Path::new("/salles/1/saves/mario-kart-wii-rvz/joueur-ana-s2");
        assert_eq!(
            root_override(local).unwrap().to_argument(),
            "Dolphin.General.NANDRootPath=/salles/1/saves/mario-kart-wii-rvz/joueur-ana-s2/Wii"
        );
        // Dolphin couperait la valeur au premier `=`, et ferait sa NAND ailleurs.
        assert!(root_override(Path::new("/salles/1=2/saves/jeu/joueur-ana")).is_err());
    }
}
