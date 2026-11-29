/**
 * Le bouton qui pose un repère dans le journal : un seul composant, au
 * dernier rang de la colonne (au premier avant le 29 novembre 2026), dans la
 * feuille d'un téléphone, ou dans la fiche d'un état (K25). Jamais deux à
 * l'écran : la colonne cache son rang pendant une fiche.
 *
 * Depuis le 29 novembre 2026, un clic DEMANDE le signalement, qui part quatre
 * secondes plus tard (`SIGNALER_ANNULABLE_MS`) : pendant ce temps, le même
 * bouton dit « Annuler le signalement · 3 s », et un second geste l'annule
 * sans rien envoyer. La demande vit dans le garde de la page, comme le garde
 * lui-même : un bouton démonté pendant l'attente ne la perd pas.
 *
 * Il DIT qu'il a compris, et c'est la moitié de son intérêt : un bouton de
 * signalement sans retour se presse cinq fois de suite par quelqu'un qui n'est
 * pas sûr d'avoir cliqué, et le journal reçoit cinq repères là où il en fallait
 * un. Depuis le 23 novembre 2026, il dit aussi QUAND (« C'est noté, à 21 h 42 »,
 * l'heure de l'accusé du salon) et pourquoi il ne repart pas (« Déjà signalé il
 * y a 12 s », « dans 8 s ») : un bouton grisé sans raison se lisait comme une
 * panne (audit A11Y-11). Il reste focalisable (`aria-disabled`), pour que ces
 * mots se lisent au clavier ; un clic tenu n'envoie rien.
 *
 * Le garde de vingt secondes n'est PAS ici : il vit dans
 * `lib/garde-signalement`, un par page, et tous les boutons le lisent. Tenu
 * dans chaque bouton, il laissait la colonne armée après un clic sur le
 * bandeau, et le bandeau se réarmait à chaque remontage (relecture adverse).
 *
 * Un échec ne suppose pas sa cause (audit E7) : sans accusé, « le site ne
 * répond pas » et « Réessayer » ; un refus du salon se dit avec ses mots.
 * L'erreur passe par la ligne parlée de la salle (`annoncer`, urgente) ; sans
 * elle, le paragraphe d'erreur se dit lui-même (`role="alert"`).
 */
import { useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { rate, type GardeSignalement, type Rate } from "../lib/garde-signalement";
import { heureDite, SIGNALER } from "../lib/mots";
import type { Annoncer } from "../lib/usePlaces";
import { IconeRang } from "./Colonne";
import "./places.css";

/** Où vit le bouton. `bandeau` est le nom d'avant de la fiche courte, que le
 * bandeau d'état monte encore. */
export type VarianteSignaler = "colonne" | "fiche" | "bandeau" | "feuille";

const maintenant = () => new Date();

/** Le temps que « Signalement annulé » reste écrit sous le bouton. */
const ANNULE_RESTE_MS = 6000;

export function Signaler({
  onComplain,
  garde,
  id = "complain",
  variante = "colonne",
  court = false,
  annoncer,
  horloge = maintenant,
  detail,
  icone,
}: {
  onComplain: () => Promise<void>;
  /** Le garde de la page, partagé par tous les boutons « Signaler ». */
  garde: GardeSignalement;
  id?: string;
  variante?: VarianteSignaler;
  /** Dans une fiche, à côté d'un autre geste : « Signaler » seul. */
  court?: boolean;
  /** La ligne parlée de la salle. */
  annoncer?: Annoncer;
  /** L'heure de l'accusé, remplacée dans un essai. */
  horloge?: () => Date;
  /** La ligne sous le titre, dans la feuille du bas seulement. */
  detail?: string;
  /** Le dessin de l'entrée, dans la feuille du bas seulement. */
  icone?: ReactNode;
}) {
  /** Vrai depuis un repère accepté, d'ici ou d'un autre bouton, et jusqu'à ce
   * que le salon en accepte un autre. */
  const tenu = useSyncExternalStore(garde.abonner, garde.tenu);
  /** Vrai pendant les quatre secondes où la demande attend et s'annule. */
  const attend = useSyncExternalStore(garde.abonner, garde.enAttente);
  const bloc = useRef<HTMLDivElement>(null);
  // « Annuler » se voit là où l'on vient de cliquer. Au bas de la colonne, la
  // ligne « Il part dans 4 s » allongeait la colonne, « Plus bas » paraissait
  // et couvrait le bouton (capture du 29 novembre 2026). Le bloc revient dans
  // la vue, au plus juste ; la marge de défilement de la colonne compte son
  // pied collé.
  useEffect(() => {
    if (attend) bloc.current?.scrollIntoView?.({ block: "nearest" });
  }, [attend]);
  const [, battre] = useState(0);
  const [note, setNote] = useState<string | null>(null);
  const [envoi, setEnvoi] = useState(false);
  const [echec, setEchec] = useState<Rate | null>(null);
  const [annule, setAnnule] = useState(false);

  // « il y a 12 s » et « Annuler · 3 s » avancent une fois par seconde,
  // tant que le garde tient ou qu'une demande attend.
  useEffect(() => {
    if (!tenu && !attend) return;
    const minuteur = window.setInterval(() => battre((n) => n + 1), 1000);
    return () => window.clearInterval(minuteur);
  }, [tenu, attend]);
  // « Signalement annulé » se lit, puis s'en va : le bouton redit déjà
  // « Signaler un problème ».
  useEffect(() => {
    if (!annule) return;
    const minuteur = window.setTimeout(() => setAnnule(false), ANNULE_RESTE_MS);
    return () => window.clearTimeout(minuteur);
  }, [annule]);

  const envoyer = async () => {
    if (tenu || envoi) return;
    setEnvoi(true);
    setEchec(null);
    try {
      await onComplain();
      const dite = SIGNALER.note(heureDite(horloge()));
      setNote(dite);
      garde.tenir();
      annoncer?.(dite, "ordinaire");
    } catch (erreur) {
      const lu = rate(erreur);
      setEchec(lu);
      annoncer?.(lu.sansReponse ? SIGNALER.sansReponse : lu.message, "urgente");
    } finally {
      setEnvoi(false);
    }
  };

  /** Le premier geste demande, le second annule : un clic de travers se
   * reprend sur le même bouton, au même endroit, à la souris, au doigt, au
   * clavier ou à la manette (le menu pilote le premier bouton d'une ligne). */
  const cliquer = () => {
    if (garde.annuler()) {
      setAnnule(true);
      annoncer?.(SIGNALER.annule, "ordinaire");
      return;
    }
    if (tenu || envoi) return;
    setAnnule(false);
    setEchec(null);
    if (garde.demander(() => void envoyer()))
      annoncer?.(SIGNALER.partDans(garde.resteAvantDepart()), "ordinaire");
  };

  const depuis = garde.depuis();
  const resteAvant = garde.resteAvantDepart();
  const courtIci = court || variante === "bandeau";
  const titre = envoi
    ? SIGNALER.envoi
    : attend
      ? courtIci
        ? SIGNALER.annulerCourt(resteAvant)
        : SIGNALER.annuler(resteAvant)
      : tenu && depuis !== null
        ? SIGNALER.tenu(depuis)
        : courtIci
          ? SIGNALER.court
          : SIGNALER.pret;
  const reste = attend
    ? SIGNALER.partDans(resteAvant)
    : tenu
      ? SIGNALER.reste(garde.reste())
      : annule
        ? SIGNALER.annule
        : null;

  const bouton = (
    <button
      type="button"
      id={id}
      onClick={cliquer}
      data-attend={attend ? "" : undefined}
      // Ponctuel dans la colonne, comme le clip : un clic de souris rend le
      // clavier au jeu (`lib/focus-jeu`). Sans lui, l'avis « Le jeu ne reçoit
      // plus tes touches » naissait du clic et poussait la colonne. Pas dans
      // le menu, qui garde la main.
      data-rend-le-jeu={variante === "colonne" ? "" : undefined}
      aria-disabled={(tenu || envoi) && !attend}
      data-entree={variante === "feuille" ? "signaler" : undefined}
      className={
        variante === "feuille"
          ? "n3-feuille-entree"
          : variante === "colonne"
            ? "n3-rang"
            : "n3-action"
      }
    >
      {variante === "feuille" ? (
        <>
          <span className="n3-feuille-icone" aria-hidden="true">
            {icone}
          </span>
          <span className="n3-feuille-texte">
            <span className="n3-feuille-titre">{titre}</span>
            {(reste ?? detail) ? (
              <span className="n3-feuille-detail">{reste ?? detail}</span>
            ) : null}
          </span>
        </>
      ) : variante === "colonne" ? (
        <>
          <IconeRang nom="drapeau" />
          {titre}
        </>
      ) : (
        titre
      )}
    </button>
  );
  const lignes = (
    <>
      {note && tenu ? <p className="text-corps text-muted">{note}</p> : null}
      {reste && variante !== "feuille" ? <p className="text-note text-faint">{reste}</p> : null}
      {echec ? (
        <p role={annoncer ? undefined : "alert"} className="text-corps text-alerte">
          {echec.sansReponse ? SIGNALER.sansReponse : echec.message}
        </p>
      ) : null}
      {echec?.sansReponse ? (
        <button
          type="button"
          id={`${id}Reessayer`}
          onClick={() => void envoyer()}
          className={variante === "colonne" ? "n3-rang" : "n3-action"}
        >
          {SIGNALER.reessayer}
        </button>
      ) : null}
    </>
  );
  // Le bandeau pose ses gestes en ligne : le bouton et ses lignes y restent
  // frères. Ailleurs, ils forment un bloc.
  return variante === "bandeau" ? (
    <>
      {bouton}
      {lignes}
    </>
  ) : (
    <div ref={bloc} className="flex w-full flex-col gap-1">
      {bouton}
      {lignes}
    </div>
  );
}
