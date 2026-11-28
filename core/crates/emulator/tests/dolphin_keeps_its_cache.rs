//! Dolphin garde ses shaders d'une partie à l'autre, dans le dossier de la salle.
//!
//! # Ce que seul ce test peut montrer
//!
//! Les tests de `process.rs` prouvent que la salle crée `Cache/` avant de
//! lancer Dolphin. Ils ne prouvent pas que Dolphin s'en sert : c'est la version
//! sans fenêtre qui ne crée pas ce dossier, et c'est elle qui doit y écrire puis
//! y relire. Jusqu'au 28 novembre 2026, aucune salle n'avait de `Cache/`, et
//! chaque partie retraduisait tous ses shaders (ADR D60).
//!
//! Deux parties de Melee de 40 s sur le même dossier, avec les réglages
//! graphiques de la salle (ubershaders asynchrones, pas d'attente au
//! démarrage). Le journal de Dolphin, ouvert pour ce test seul, dit combien de
//! shaders il a relus : aucun à la première, plusieurs à la seconde.
//!
//! ```text
//! NEL3AB_CONTAINER=nel3ab-dolphin-essai-cache \
//! NEL3AB_ROM="$HOME/roms/gc/Super Smash Bros Melee.rvz" \
//!   cargo test -p nel3ab-emulator --features dolphin-integration \
//!   --test dolphin_keeps_its_cache -- --nocapture
//! ```
//!
//! Il faut un GPU, une ROM de Melee et `nel3ab/dolphin:dev`. Derrière le
//! drapeau, comme les autres : sans eux, un succès ne voudrait rien dire.
#![cfg(feature = "dolphin-integration")]
#![allow(
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::panic,
    reason = "a panic IS the failure signal in a test"
)]

use std::path::{Path, PathBuf};
use std::time::Duration;

use nel3ab_emulator::{ConfigOverride, DolphinConfig, Session, SlotSet, VideoBackend};
use nel3ab_protocol::PlayerSlot;

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../..")
        .canonicalize()
        .expect("the repository root")
}

fn rom() -> PathBuf {
    let rom = std::env::var_os("NEL3AB_ROM").map_or_else(
        || {
            std::env::var_os("HOME")
                .map(PathBuf::from)
                .unwrap_or_default()
                .join("roms/gc/melee-ntsc.rvz")
        },
        PathBuf::from,
    );
    assert!(
        rom.is_file(),
        "ROM introuvable : {}; NEL3AB_ROM",
        rom.display()
    );
    rom
}

/// Le journal de Dolphin, ouvert pour ce test : la vidéo et les fichiers, au
/// niveau « info », dans `Logs/dolphin.log`. La salle le laisse fermé.
fn open_the_log(user: &Path) {
    std::fs::create_dir_all(user.join("Config")).unwrap();
    std::fs::create_dir_all(user.join("Logs")).unwrap();
    std::fs::write(
        user.join("Config/Logger.ini"),
        "[Options]\nVerbosity = 4\nWriteToConsole = False\nWriteToFile = True\n\
         WriteToWindow = False\n[Logs]\nVideo = True\nCOMMON = True\n",
    )
    .unwrap();
}

/// Une partie de `duree`, avec les réglages graphiques de la salle
/// (`worker/src/main.rs`), puis un arrêt propre. Rend le journal de la partie.
fn play(user: &Path, duree: Duration) -> String {
    let _ = std::fs::remove_file(user.join("Logs/dolphin.log"));
    let slot = PlayerSlot::new(1).unwrap();
    let mut config = DolphinConfig::new(
        repo_root().join("docker/dolphin-in-docker.sh"),
        rom(),
        user.to_path_buf(),
        SlotSet::EMPTY.with(slot),
    );
    config.video_backend = VideoBackend::Vulkan;
    config.startup_timeout = Duration::from_mins(2);
    config.overrides = [
        ("Settings", "ShaderCompilationMode", "2"),
        ("Settings", "WaitForShadersBeforeStarting", "False"),
        ("Hacks", "SkipDuplicateXFBs", "False"),
        ("Settings", "InternalResolution", "2"),
    ]
    .into_iter()
    .map(|(section, key, value)| ConfigOverride::new("Graphics", section, key, value).unwrap())
    .collect();
    let session = Session::start(&config).expect("Dolphin démarre");
    std::thread::sleep(duree);
    session.shutdown().expect("Dolphin s'arrête");
    std::fs::read_to_string(user.join("Logs/dolphin.log")).expect("le journal de la partie")
}

/// Le nombre de shaders relus d'un fichier de cache dont le nom contient `type`.
fn loaded(log: &str, kind: &str) -> Option<u32> {
    log.lines().find_map(|line| {
        let (_, rest) = line.split_once("Loaded ")?;
        let (count, file) = rest.split_once(" cached shaders from ")?;
        file.contains(kind).then(|| count.trim().parse().ok())?
    })
}

/// Le nombre de pipelines relus de la liste du jeu (`<jeu>.uidcache`).
fn uids(log: &str) -> Option<u32> {
    log.lines().find_map(|line| {
        let (_, rest) = line.split_once("Read ")?;
        let (count, _) = rest.split_once(" pipeline UIDs from ")?;
        count.trim().parse().ok()
    })
}

#[test]
fn dolphin_writes_its_shaders_in_the_room_and_reads_them_back_next_time() {
    let dir = tempfile::tempdir().unwrap();
    let user = dir.path();
    open_the_log(user);

    // Première partie : un dossier neuf, rien à relire.
    let premier = play(user, Duration::from_secs(40));
    assert!(
        !premier.contains("CreateDir: failed"),
        "Dolphin n'a pas pu créer son dossier de shaders :\n{premier}"
    );
    let froid = loaded(&premier, "specialized-ps").expect("la ligne du cache des pixel shaders");
    assert_eq!(froid, 0, "un dossier neuf n'a rien à relire");
    assert_eq!(
        uids(&premier),
        Some(0),
        "un dossier neuf n'a aucun pipeline"
    );
    let shaders: Vec<_> = std::fs::read_dir(user.join("Cache/Shaders"))
        .expect("Dolphin a créé Cache/Shaders")
        .map(|entry| entry.unwrap())
        .filter(|entry| entry.metadata().unwrap().len() > 0)
        .map(|entry| entry.file_name().to_string_lossy().into_owned())
        .collect();
    println!("après la première partie : {shaders:?}");
    assert!(
        shaders.iter().any(|name| name.contains("specialized-ps")),
        "aucun pixel shader gardé : {shaders:?}"
    );
    // `<identifiant du jeu>.uidcache`, directement dans `Cache/`.
    let uid: u64 = std::fs::read_dir(user.join("Cache"))
        .unwrap()
        .map(|entry| entry.unwrap())
        .filter(|entry| entry.file_name().to_string_lossy().ends_with(".uidcache"))
        .map(|entry| entry.metadata().unwrap().len())
        .max()
        .expect("la liste des pipelines du jeu");
    // Huit octets d'en-tête, puis une entrée par pipeline rencontré.
    assert!(uid > 8, "aucun pipeline retenu ({uid} octets)");

    // Seconde partie, même dossier : Dolphin relit ce qu'il a gardé.
    let second = play(user, Duration::from_secs(40));
    let chaud = loaded(&second, "specialized-ps").expect("la ligne du cache des pixel shaders");
    let vs = loaded(&second, "specialized-vs").expect("la ligne du cache des vertex shaders");
    let ubershaders = loaded(&second, "uber-ps").expect("la ligne du cache des ubershaders");
    let pipelines = uids(&second).expect("la ligne de la liste des pipelines");
    println!(
        "seconde partie : {chaud} pixel, {vs} vertex, {ubershaders} ubershaders et {pipelines} pipelines relus"
    );
    assert!(
        chaud > 0 && vs > 0 && ubershaders > 0 && pipelines > 0,
        "rien relu :\n{second}"
    );
}
