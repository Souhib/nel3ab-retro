//! Un seul worker à la fois par répertoire de session.
//!
//! Le répertoire de session porte tout l'état durable d'une salle: la
//! configuration de l'émulateur, ses tubes, le jeu retenu et surtout les
//! sauvegardes, reliées par lien symbolique à ce que le jeu écrit. Deux workers
//! sur le même répertoire ne se voient pas: chacun pose ses liens, et le second
//! à s'arrêter écrase la partie du premier, sans une erreur nulle part. La seule
//! détection qui existait était une sonde audio de 250 ms au démarrage, qui ne
//! couvre que le son et arrive après la création des dossiers.
//!
//! Le geste existe déjà ailleurs dans le projet, en Python, pour la même raison:
//! `docker/switch-room.py` tient un `flock` sur l'emplacement pendant toute la
//! partie, et l'outillage refuse d'y toucher tant qu'il est tenu.
//!
//! Le verrou du système survit à un worker tué: le noyau le relâche avec le
//! fichier. Un worker qui reste, lui, le garde, ce qui est exactement voulu.

use std::fs::File;
use std::io;
use std::path::Path;
use std::time::{Duration, Instant};

/// Le nom du fichier verrou, à côté des autres marqueurs de la session.
const LOCK: &str = "room.lock";

/// Le verrou d'une salle, tenu tant que cette valeur vit.
///
/// Rien à appeler pour le rendre: la fermeture du fichier le relâche, y compris
/// si le worker meurt sans passer par son arrêt propre.
#[derive(Debug)]
pub struct Held(
    // Le fichier n'est jamais relu: c'est sa DURÉE DE VIE qui est le verrou, et
    // le noyau le relâche à sa fermeture. `expect` plutôt qu'`allow` pour que
    // l'avertissement revienne si un jour quelqu'un s'en sert vraiment.
    #[expect(dead_code, reason = "tenu pour son Drop, jamais lu")] File,
);

/// Prend le répertoire de session pour cette salle.
///
/// Rend `None` quand un autre worker le tient déjà: ce n'est pas une panne, et
/// l'appelant doit le dire clairement plutôt que démarrer une salle qui
/// écraserait les sauvegardes de l'autre.
///
/// # Errors
/// L'erreur du système de fichiers si le répertoire ou le verrou est
/// inaccessible, ce qui n'est pas la même chose qu'un répertoire déjà pris.
pub fn take(session_dir: &Path) -> io::Result<Option<Held>> {
    std::fs::create_dir_all(session_dir)?;
    hold(&session_dir.join(LOCK))
}

/// Prend LA place de la Switch, pour toute la machine.
///
/// Une seule salle à la fois peut faire tourner un jeu Switch, décidé le 12
/// septembre 2026: Ryubing coûte bien plus cher que Dolphin, et trois salles
/// Switch ne tiendraient pas sur une seule carte graphique.
///
/// # Pourquoi un verrou de fichier, et pas une question au salon
///
/// Parce qu'une page demande son jeu AU WORKER, directement, par la socket de
/// manette. Le salon n'est pas sur ce chemin-là: il apprend le changement, il
/// ne l'autorise pas. Une règle tenue par lui serait donc contournée par le
/// chemin normal, sans la moindre malveillance, le jour où quelqu'un clique
/// dans sa salle plutôt que dans la liste.
///
/// Ici, la règle vit là où le jeu démarre vraiment. Elle tient quel que soit le
/// chemin, elle ne demande aucun dialogue réseau, et le noyau la relâche si le
/// worker meurt: une salle qui plante ne condamne pas la Switch pour les autres.
///
/// Rend `None` quand une autre salle tient la place.
///
/// # Errors
/// L'erreur du système de fichiers si le verrou est inaccessible, ce qui n'est
/// pas la même chose qu'une place déjà prise.
pub fn take_switch(path: &Path) -> io::Result<Option<Held>> {
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    hold(path)
}

/// Combien de temps un verrou déjà tenu est redemandé avant de répondre
/// « occupé ».
///
/// Le noyau attache un `flock` au fichier ouvert, pas au programme. Un enfant
/// lancé par un AUTRE fil du même programme reçoit une copie de chaque fichier
/// ouvert, et ne la ferme qu'à son `exec` (`O_CLOEXEC`). Pendant ce temps, un
/// verrou que son propriétaire vient de rendre reste pris. Le 29 novembre 2026,
/// la CI de `main` est tombée ainsi sur « new save busy ». Mesuré le même
/// jour, en passes alternées : le binaire d'essai de ce crate échouait 10 fois
/// sur 300 (4 sur 300 à 45bc020), les essais de verrou avec le seul essai qui
/// lance Python 15 fois sur 3 000, et jamais sur un seul fil (0 sur 300) ni
/// sans enfant lancé (0 sur 3 000). Le worker lance lui aussi des enfants
/// depuis plusieurs fils (Docker, capture, manettes).
///
/// Avec une patience de 2 s, 3 300 passes ont vu 50 verrous rendus mais encore
/// tenus : tous repris au second essai, après 14 ms au plus. 250 ms en laisse
/// dix-huit fois plus.
///
/// Ce que ça coûte : une salle VRAIMENT refusée (la Switch prise par une autre
/// salle, une sauvegarde déjà ouverte ailleurs) l'apprend 250 ms plus tard, au
/// lancement d'un jeu qui en prend des dizaines. Pourquoi c'est sûr : un
/// verrou tenu par quelqu'un d'autre reste refusé, le délai est borné, et un
/// verrou libre se prend au premier essai.
const PATIENCE: Duration = Duration::from_millis(250);

/// L'écart entre deux demandes pendant la patience.
const PAS: Duration = Duration::from_millis(5);

/// Le geste commun aux deux verrous: tenir un fichier tant que la valeur vit.
fn hold(path: &Path) -> io::Result<Option<Held>> {
    let file = File::create(path)?;
    let limite = Instant::now() + PATIENCE;
    loop {
        match file.try_lock() {
            Ok(()) => return Ok(Some(Held(file))),
            // Peut-être une copie qu'un enfant n'a pas encore fermée : on
            // redemande, dans la limite de la patience.
            Err(std::fs::TryLockError::WouldBlock) if Instant::now() < limite => {
                std::thread::sleep(PAS);
            }
            // Déjà tenu: quelqu'un d'autre est là. Ce n'est pas une panne du
            // disque, et l'appelant doit pouvoir le dire avec ses mots.
            Err(std::fs::TryLockError::WouldBlock) => return Ok(None),
            Err(std::fs::TryLockError::Error(error)) => return Err(error),
        }
    }
}

#[cfg(test)]
mod tests {
    #![expect(
        clippy::expect_used,
        reason = "un panic EST le signal d'échec dans un test"
    )]

    use super::*;

    #[test]
    fn rust_and_python_adapters_observe_the_same_kernel_lock() -> io::Result<()> {
        let root = tempfile::tempdir()?;
        let held = take(root.path())?;
        assert!(held.is_some());
        let probe = || {
            std::process::Command::new("python3").args(["-c", "import fcntl,sys\nf=open(sys.argv[1],'a')\ntry: fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)\nexcept BlockingIOError: sys.exit(23)\n"]).arg(root.path().join(LOCK)).status()
        };
        assert_eq!(probe()?.code(), Some(23));
        drop(held);
        assert_eq!(probe()?.code(), Some(0));
        Ok(())
    }

    /// Deux salles sur le même dossier: la seconde doit être refusée.
    #[test]
    fn un_second_worker_sur_le_meme_dossier_est_refuse() -> io::Result<()> {
        let dossier = tempfile::tempdir()?;
        let premier = take(dossier.path())?;
        assert!(premier.is_some(), "le premier worker doit pouvoir entrer");
        assert!(
            take(dossier.path())?.is_none(),
            "un second worker a pris le même répertoire de session"
        );
        drop(premier);
        Ok(())
    }

    /// Le jumeau négatif: un verrou relâché ne doit bloquer personne.
    #[test]
    fn un_verrou_relache_laisse_entrer_le_suivant() -> io::Result<()> {
        let dossier = tempfile::tempdir()?;
        let premier = take(dossier.path())?;
        assert!(premier.is_some());
        drop(premier);
        assert!(
            take(dossier.path())?.is_some(),
            "le verrou n'a pas été rendu à la fermeture du worker"
        );
        Ok(())
    }

    /// Un enfant garde le fichier ouvert du verrou un moment après que son
    /// propriétaire l'a rendu : tout enfant lancé par un autre fil le fait,
    /// entre son `fork` et son `exec`. Ici l'enfant le reçoit comme entrée
    /// standard et le garde 50 ms, pour que ce cas soit sûr au lieu de rare.
    /// Le verrou doit être repris dès que l'enfant le lâche.
    #[test]
    fn un_verrou_que_garde_encore_un_enfant_est_repris_quand_il_le_lache() -> io::Result<()> {
        let dossier = tempfile::tempdir()?;
        let chemin = dossier.path().join(LOCK);
        let proprietaire = File::create(&chemin)?;
        proprietaire.try_lock()?;
        let mut enfant = std::process::Command::new("sleep")
            .arg("0.05")
            .stdin(proprietaire.try_clone()?)
            .spawn()?;
        drop(proprietaire);
        // La condition de l'essai, affirmée : sans elle, il passerait sur
        // n'importe quel code.
        let sonde = File::open(&chemin)?;
        assert!(
            matches!(sonde.try_lock(), Err(std::fs::TryLockError::WouldBlock)),
            "l'enfant ne tenait plus le verrou : l'essai ne prouverait rien"
        );
        drop(sonde);
        let suivant = take(dossier.path())?;
        assert!(enfant.wait()?.success(), "l'enfant a échoué");
        assert!(
            suivant.is_some(),
            "un verrou rendu, que seul un enfant tenait encore, a été refusé"
        );
        Ok(())
    }

    /// Le jumeau négatif: un verrou tenu par une autre salle pendant toute la
    /// patience reste refusé, et la réponse arrive dans un temps borné.
    #[test]
    fn un_verrou_tenu_tout_du_long_reste_refuse_apres_la_patience() -> io::Result<()> {
        let dossier = tempfile::tempdir()?;
        let premier = take(dossier.path())?.expect("le premier worker entre");
        let avant = Instant::now();
        let second = take(dossier.path())?;
        let attente = avant.elapsed();
        assert!(second.is_none(), "une seconde salle a pris un verrou tenu");
        assert!(
            attente >= PATIENCE,
            "refusé sans avoir redemandé : {attente:?}"
        );
        assert!(
            attente < PATIENCE + Duration::from_secs(2),
            "la patience n'a pas de fin : {attente:?}"
        );
        drop(premier);
        Ok(())
    }

    /// Deux dossiers différents sont deux salles différentes.
    #[test]
    fn deux_salles_distinctes_ne_se_genent_pas() -> io::Result<()> {
        let une = tempfile::tempdir()?;
        let autre = tempfile::tempdir()?;
        let _premier = take(une.path())?.expect("la première salle entre");
        assert!(
            take(autre.path())?.is_some(),
            "une autre salle a été bloquée"
        );
        Ok(())
    }

    /// Une seule salle peut faire tourner un jeu Switch sur cette machine.
    #[test]
    fn deux_salles_ne_peuvent_pas_jouer_a_la_switch_en_meme_temps() -> io::Result<()> {
        let etat = tempfile::tempdir()?;
        let place = etat.path().join("switch.lock");
        let premiere = take_switch(&place)?;
        assert!(premiere.is_some(), "la première salle doit pouvoir jouer");
        assert!(
            take_switch(&place)?.is_none(),
            "deux salles font tourner Ryubing en même temps"
        );
        drop(premiere);
        Ok(())
    }

    /// Le jumeau négatif: la place rendue doit servir à la salle suivante.
    #[test]
    fn la_place_switch_rendue_laisse_entrer_la_suivante() -> io::Result<()> {
        let etat = tempfile::tempdir()?;
        let place = etat.path().join("switch.lock");
        let premiere = take_switch(&place)?;
        assert!(premiere.is_some());
        drop(premiere);
        assert!(
            take_switch(&place)?.is_some(),
            "la place Switch est restée prise après la fin de la partie"
        );
        Ok(())
    }

    /// Les deux verrous ne parlent pas de la même chose: une salle qui joue à la
    /// Switch ne doit pas empêcher une AUTRE salle d'exister sur son dossier.
    #[test]
    fn le_verrou_switch_ne_ferme_pas_les_autres_salles() -> io::Result<()> {
        let etat = tempfile::tempdir()?;
        let dossier = tempfile::tempdir()?;
        let _switch = take_switch(&etat.path().join("switch.lock"))?
            .expect("la première salle prend la Switch");
        assert!(
            take(dossier.path())?.is_some(),
            "une salle Dolphin a été bloquée par la place Switch"
        );
        Ok(())
    }
}
