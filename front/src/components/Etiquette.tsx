/**
 * L'étiquette tapée d'une personne : son nom en Pixelify, à l'encre de sa
 * place, sur un ruban du creux de la régie. C'était un bout de scotch écrit
 * au feutre dans la proposition « Scotch et feutre » ; l'écriture manuscrite
 * est abandonnée (23 novembre 2026), le ruban reste tapé.
 *
 * Avec l'effet « initiales », les trois lettres d'arcade remplacent le nom
 * (`retro/effets.css`, `.rt-initiales`) ; le nom entier reste dans le texte
 * caché, que le lecteur d'écran lit dans les deux cas. Les capitales viennent
 * de la feuille : le nom s'écrit comme la personne l'a tapé.
 *
 * # Sur une place, le nom en entier
 *
 * Sur une place (la rangée de la salle, l'avant-salle, ses places au passé),
 * le pseudo s'écrit en entier, à la demande du propriétaire (28 novembre
 * 2026, ADR D58) : ni points de suspension, ni initiales. `entier` retire les
 * trois lettres et pose `--lettres`, le nombre de signes du nom, que
 * `places.css` lit pour réduire la police d'un nom long avant de le couper à
 * la ligne. Ailleurs (une carte, le pavé tactile), l'étiquette reste sur une
 * ligne.
 *
 * # Ailleurs, à la ligne plutôt que coupé
 *
 * Le 29 novembre 2026, le propriétaire redemande « le nom en entier de la
 * personne ». Hors des places, l'étiquette coupait encore un nom long en
 * « MAXIMILIEN_D… » : dans « Ils regardent », une colonne de 256 px coupait
 * un pseudo de 24 signes larges. `aLaLigne` garde la police et le ruban, et
 * passe le nom à la ligne au lieu de le couper, sans initiales : la liste
 * des spectateurs, ceux qui ont regardé une salle fermée, la carte d'une
 * demande, qui choisit le jeu, la sauvegarde d'un autre au chargement. Seule
 * ta propre étiquette, dans la légende et le pavé tactiles, reste sur une
 * ligne : la place y est comptée, et c'est ton nom.
 */
import type { CSSProperties } from "react";
import { aplatDuJoueur, encreDuJoueur, troisLettres } from "../lib/etiquette";
import { cn } from "../lib/cn";
import "./places.css";

export function Etiquette({
  nom,
  place = null,
  lettres,
  className,
  id,
  mot = false,
  entier = false,
  aLaLigne = false,
}: {
  nom: string;
  /** La place de la personne, 1 à 4, pour sa couleur ; `null` pour qui regarde. */
  place?: number | null;
  /** Ses initiales dans la salle (`initialesDeLaSalle`) ; sinon les siennes. */
  lettres?: string | null;
  className?: string;
  id?: string;
  /** Sur une place : le nom en entier, à la ligne s'il le faut, jamais en
   * initiales. */
  entier?: boolean;
  /** Ailleurs qu'une place : le nom passe à la ligne au lieu d'être coupé,
   * jamais en initiales, à la police de l'étiquette. */
  aLaLigne?: boolean;
  /** Le nom est un mot de l'événement (une arrivée, un départ, qui se met à
   * regarder) : `data-texte`, un mur pour Aïn. Faux ailleurs (un champ, une
   * carte) : un mur de trop replie ses scènes pour rien. */
  mot?: boolean;
}) {
  const style = {
    ...(place === null
      ? {}
      : { "--etiquette-encre": encreDuJoueur(place), "--rt-joueur": aplatDuJoueur(place) }),
    // Les signes, pas les unités UTF-16 : « é » compte pour un.
    ...(entier ? { "--lettres": [...nom].length } : {}),
  } as CSSProperties;
  /** Le nom se lit toujours en entier : ni coupé ni en initiales. */
  const plein = entier || aLaLigne;
  return (
    <span
      id={id}
      className={cn(
        "n3-etiquette",
        entier && "n3-etiquette-entiere",
        aLaLigne && !entier && "n3-etiquette-a-la-ligne",
        className,
      )}
      data-place={place ?? undefined}
      data-texte={mot ? "" : undefined}
      style={Object.keys(style).length === 0 ? undefined : style}
    >
      <span className="sr-only">{nom}</span>
      {/* Sans `rt-nom-plein` sur une place ni à la ligne : l'effet
          « initiales » le cache. */}
      <span className={cn(!plein && "rt-nom-plein", "n3-etiquette-nom")} aria-hidden="true">
        {nom}
      </span>
      {plein ? null : (
        <span className="rt-initiales" aria-hidden="true">
          {lettres ?? troisLettres(nom)}
        </span>
      )}
    </span>
  );
}
