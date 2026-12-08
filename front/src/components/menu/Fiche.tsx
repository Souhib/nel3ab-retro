/**
 * La fiche d'une décision : ce que le geste fait, les choix qu'il demande, le
 * bouton qui agit et celui qui revient. Elle sert au menu (lancer un jeu,
 * fermer le jeu, fermer la salle) et au rayonnage de l'écran éteint (la
 * fiche d'un jeu). La barre du bouton reste collée au bas de la zone qui
 * défile (M15).
 *
 * `base` préfixe ses identifiants : le menu et le rayonnage peuvent tenir
 * chacun une fiche ouverte en même temps, au bureau, et deux `#fiche` dans
 * une page en feraient une seule pour un lecteur d'écran et pour un pilote.
 */
import type { ReactNode } from "react";
import { choixCoche, type FicheDeLigne } from "../../lib/menu";
import { FICHE } from "../../lib/mots";
import { sonMenu } from "../../retro";

export function Fiche({
  titre,
  fiche,
  coche: cocheDemande,
  onCocher,
  onRevenir,
  base = "fiche",
  entete,
}: {
  titre: string;
  fiche: FicheDeLigne;
  coche: string | null;
  onCocher: (id: string) => void;
  onRevenir: () => void;
  base?: string;
  /** Ce qui précède le titre : la jaquette et la console d'un jeu, sur
   * l'écran éteint seulement (29 novembre 2026). Le menu n'en a pas. */
  entete?: ReactNode;
}) {
  // Le choix coché tant qu'il se coche, sinon le premier qui se coche : les
  // choix ont pu changer depuis l'ouverture (`choixCoche`).
  const coche = choixCoche(fiche, cocheDemande);
  return (
    <div id={base} role="group" aria-labelledby={`${base}Titre`} className="n3-menu-fiche">
      {entete}
      {/* Le titre prend le focus quand la fiche attend ses sauvegardes : ses
          choix sont alors grisés, et un élément grisé ne le prend pas. */}
      <h3 id={`${base}Titre`} className="n3-menu-titre" tabIndex={-1}>
        {titre}
      </h3>
      {fiche.contenu}
      {fiche.choix ? (
        <fieldset
          id={`${base}Choix`}
          className="n3-menu-fiche-choix"
          disabled={fiche.refus !== undefined || fiche.occupe === true}
          aria-describedby={fiche.note ? `${base}Note` : undefined}
        >
          <legend className="n3-menu-titre">{FICHE.sauvegarde}</legend>
          {fiche.choix.map((c) => (
            // Un choix grisé reste à sa place et dit pourquoi : son aide est
            // dans son nom, qu'un lecteur d'écran lit. `disabled` le sort du
            // clavier et de la manette (ADR D83).
            <label
              key={c.id}
              className="n3-menu-pastille n3-menu-fiche-pastille"
              data-indisponible={c.disabled ? "" : undefined}
            >
              <input
                type="radio"
                name={`${base}-choix`}
                id={`${base}-${c.id}`}
                value={c.id}
                checked={coche === c.id && c.disabled !== true}
                disabled={c.disabled}
                onChange={() => onCocher(c.id)}
              />
              <span className="n3-menu-point" aria-hidden="true" />
              <span className="flex flex-col">
                <span>{c.label}</span>
                {c.hint ? <span className="n3-menu-ligne-aide">{c.hint}</span> : null}
              </span>
            </label>
          ))}
          {fiche.note ? (
            <p id={`${base}Note`} className="n3-menu-ligne-aide n3-menu-fiche-note">
              {fiche.note}
            </p>
          ) : null}
        </fieldset>
      ) : null}
      <div className="n3-menu-fiche-barre" data-lancer={fiche.refus === undefined ? "" : undefined}>
        {fiche.refus || fiche.consequence ? (
          <p className="n3-menu-fiche-consequence">
            <strong>{fiche.refus ?? fiche.consequence}</strong>
          </p>
        ) : null}
        <div className="n3-menu-fiche-boutons">
          {/* Qui ne choisit pas lit la fiche, sans bouton qui agit (B8) : un
              bouton grisé se lit comme une panne. */}
          {fiche.refus === undefined ? (
            <button
              type="button"
              id={`${base}Agir`}
              className="rt-boite rt-bouton rt-bouton-plein n3-menu-fiche-agir"
              disabled={fiche.occupe === true}
              onClick={() => {
                sonMenu("valider");
                fiche.onAgir(fiche.choix ? coche : null);
              }}
            >
              <i className="rt-ombre" aria-hidden="true" />
              {fiche.agir}
            </button>
          ) : null}
          <button
            type="button"
            id={`${base}Revenir`}
            className="rt-boite rt-bouton n3-menu-fiche-revenir"
            onClick={onRevenir}
          >
            <i className="rt-ombre" aria-hidden="true" />
            {fiche.annuler}
          </button>
        </div>
        {fiche.suite && fiche.refus === undefined ? (
          <p className="n3-menu-ligne-aide">{fiche.suite}</p>
        ) : null}
      </div>
    </div>
  );
}
