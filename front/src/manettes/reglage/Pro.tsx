/** La trame Pro dans le panneau : Switch, Xbox 360 et PlayStation parlent la
 * même trame de quinze octets, seize boutons et quatre axes (`media/switch`).
 * Le panneau est celui de Dolphin ; seules la trame et ses mots changent, et
 * la face de la salle les choisit (`lib/faces`, D12 du 2 décembre 2026).
 *
 * `SwitchInput` ne passe pas par l'instantané de la page : le panneau se relit
 * deux fois par seconde (règle 8), et les dessins se peignent hors de React. */
import { useEffect, useReducer, useRef, useState, type RefObject } from "react";
import type { Game } from "../../client";
import { shareAuPave, type FamillePro, type ProFace } from "../../lib/faces";
import { REGLAGE } from "../../lib/mots";
import { physicalMap } from "../../lib/padmap";
import { physicalDe, keyName } from "../../lib/switch-labels";
import { paintPro, restsOf } from "../../lib/wiring";
import { secouer } from "../../retro/secousse";
import { sonMenu } from "../../retro/sons";
import { identify } from "../../media/families";
import type { InputStream } from "../../media/input";
import {
  NOM_MAX,
  SWITCH_BUTTONS,
  SWITCH_TARGETS,
  defaultSwitchProfile,
  type SwitchAxis,
  type SwitchButton,
  type SwitchInput,
  type SwitchProfile,
  type SwitchTarget,
} from "../../media/switch";
import { Bench } from "../../components/Bench";
import { PadMapView } from "../../components/PadMap";
import {
  AvantLePas,
  Bouton,
  Correspondances,
  type Envoi,
  Fin,
  EnAttente,
  PasAPas,
  Supprime,
  Suspension,
  type Ligne,
} from "./PasAPas";
import { IconeRang } from "../../components/Colonne";
import { tenirDessins } from "./inscriptions";
import { pieceDe, poserMarques } from "./marques";
import { TonEtiquette, type NomDeLaPlace } from "./TonEtiquette";
import { useHorsDeVue, Vignette } from "./Vignette";

export type TramePro = {
  genre: "pro";
  /** Le nom de la console (« Switch », « Xbox 360 »), dit dans les phrases. */
  console: string;
  /** La face de la salle : le dessin, les noms des touches, ce que la trame
   * ne porte pas et la famille (`faceProDe`). Elle remplace le drapeau
   * `xbox`, sous lequel une salle PlayStation aurait reçu la Switch. */
  face: ProFace;
  /** Le nom de la manette que le jeu reçoit (« manette Pro »). */
  manette: string;
  source: SwitchInput;
  input: Pick<InputStream, "switchActive" | "surReglage">;
  guide?: Game["guide"];
  place: 1 | 2 | 3 | 4 | null;
  envoi?: Envoi;
  /** Ton nom dans la salle, pour l'étiquette de « Ta manette » (D7). */
  etiquette?: NomDeLaPlace | null;
};

/** « ZL · gâchette gauche » devient « ZL », et dessous « gâchette gauche » :
 * pas de point médian dans la table. */
const scinder = (texte: string): [string, string | undefined] => {
  const [nom, sous] = texte.split(" · ");
  return [nom ?? texte, sous];
};

const estBouton = (cible: SwitchTarget): cible is SwitchButton =>
  SWITCH_BUTTONS.includes(cible as SwitchButton);

/** Relit le panneau deux fois par seconde, et lit la manette tant que la
 * boucle de la partie ne le fait pas. Au départ, rien ne reste en cours :
 * un changement est annulé, et la trame attend que tout soit relâché. */
export function usePro(trame: TramePro | null): void {
  const [, relire] = useReducer((n: number) => n + 1, 0);
  const source = trame?.source;
  const input = trame?.input;
  useEffect(() => {
    if (!source || !input) return;
    const minuteur = window.setInterval(relire, 500);
    let frame = 0;
    const lire = () => {
      if (!input.switchActive()) source.poll(new Set(), navigator.getGamepads?.() ?? []);
      frame = requestAnimationFrame(lire);
    };
    frame = requestAnimationFrame(lire);
    return () => {
      clearInterval(minuteur);
      cancelAnimationFrame(frame);
      source.arreterLecon();
      source.releaseBeforePlay();
    };
  }, [source, input]);
}

/** Un geste sur la trame Pro : son refus se dit au lieu de lever, avec le
 * son grave du socle (coupé par défaut, et quand le jeu a le focus) et la
 * secousse de l'avis (niveau tout ; jamais sur l'image du jeu). */
function useGeste(source: SwitchInput) {
  const [avis, setAvis] = useState("");
  const [, relire] = useReducer((n: number) => n + 1, 0);
  const avisRef = useRef<HTMLParagraphElement>(null);
  const refuser = (texte: string) => {
    setAvis(texte);
    sonMenu("erreur");
    if (avisRef.current) secouer(avisRef.current);
  };
  const geste = (change: () => void) => {
    try {
      change();
      setAvis("");
    } catch (e) {
      refuser(e instanceof Error ? e.message : REGLAGE.refuse);
    }
    relire();
  };
  return { avis: avis || source.message, avisRef, refuser, geste };
}

function DessinsPro({
  trame,
  paire,
}: {
  trame: TramePro;
  /** La racine des deux dessins, que la table lit aussi (`useHorsDeVue`). */
  paire: RefObject<HTMLDivElement | null>;
}) {
  const gauche = useRef<HTMLDivElement>(null);
  const droite = useRef<HTMLDivElement>(null);
  const { source } = trame;
  useEffect(() => {
    let frame = 0;
    const peindre = () => {
      if (gauche.current)
        paintPro(
          gauche.current,
          droite.current,
          source.reading,
          source.pad,
          source.device(),
          source.lecon?.repos ?? null,
        );
      frame = requestAnimationFrame(peindre);
    };
    frame = requestAnimationFrame(peindre);
    return () => cancelAnimationFrame(frame);
  }, [source]);
  useEffect(() => {
    const racine = paire.current;
    return racine ? poserMarques(racine, (ecoute) => source.surLecon(ecoute)) : undefined;
  }, [source, paire]);
  const pad = source.pad;
  const identite = pad ? identify(pad.id, pad.mapping) : null;
  useEffect(
    () => (paire.current ? tenirDessins(paire.current) : undefined),
    [identite?.name, paire],
  );
  return (
    <div className="n3-controller-pair n3-dessins" ref={paire}>
      <div ref={gauche}>
        <PadMapView
          map={trame.face.map}
          title={REGLAGE.recoit(trame.console)}
          note={trame.manette}
          place={trame.place}
          // Un sens de stick (« lx+ ») encadre son stick, comme les marques.
          waiting={pieceDe(source.lecon?.demandee ?? source.capturing?.target ?? "") || null}
        />
      </div>
      <div ref={droite}>
        <PadMapView
          map={physicalMap(identite)}
          title={REGLAGE.taManette}
          note={identite?.name ?? REGLAGE.rien}
          rawLabels={!identite?.standard}
          place={trame.place}
          absente={!pad}
          etiquette={<TonEtiquette place={trame.place} qui={trame.etiquette} />}
        />
      </div>
    </div>
  );
}

/** Les mots d'une cible : l'inscription, et ce qu'elle est ou fait. */
function nomsPro(trame: TramePro) {
  const libelles = trame.face.names;
  return (cible: SwitchTarget) => {
    const [nom, sous] = scinder(libelles[cible] ?? cible);
    return { nom, sous: trame.guide?.actions["4"]?.[cible] ?? sous };
  };
}

export function ManettePro({
  trame,
  plein = true,
}: {
  trame: TramePro;
  /** Faux quand la bande d'état porte le seul bouton plein du panneau. */
  plein?: boolean;
}) {
  const { source } = trame;
  const { avis, avisRef, geste } = useGeste(source);
  const [avant, setAvant] = useState(false);
  const noms = nomsPro(trame);
  const pad = source.pad;
  const appareil = source.device();
  const identite = pad ? identify(pad.id, pad.mapping) : null;
  const lecon = source.lecon;
  const demandee = lecon?.demandee ?? null;
  const occupe = Boolean(source.capturing || lecon);
  const fin = source.resultat;
  const suspendu = source.suspendu;
  // Changer une ligne du bas fait défiler les dessins hors de la vue : la
  // ligne montre alors la pièce attendue (changement 12).
  const dessins = useRef<HTMLDivElement>(null);
  const changee = source.capturing?.source === "pad" ? pieceDe(source.capturing.target) : null;
  const horsDeVue = useHorsDeVue(dessins, changee);
  // La croix de ta manette prend le mot de la salle : « Croix haut » se
  // lisait, dans une salle PlayStation, comme ✕, la Croix du jeu.
  const physical = physicalDe(noms("UP").nom);
  const valeur = (cible: SwitchTarget): string => {
    const entree = estBouton(cible)
      ? appareil?.buttons[cible]
      : appareil?.sticks[cible.slice(0, 2) as SwitchAxis];
    if (!entree) return REGLAGE.rien;
    return "button" in entree
      ? ((pad?.mapping === "standard"
          ? physical[entree.button]?.replaceAll(" · ", ", ")
          : undefined) ?? `${REGLAGE.bouton} ${entree.button}`)
      : `${REGLAGE.axe} ${entree.axis}${"sign" in entree && entree.sign < 0 ? `, ${REGLAGE.inverse}` : ""}`;
  };
  const ligne = (cible: SwitchTarget): Ligne => ({
    cle: cible,
    ...noms(cible),
    valeur: valeur(cible),
    enCours: source.capturing?.target === cible && source.capturing.source === "pad",
    attente: estBouton(cible) ? REGLAGE.attendManette : REGLAGE.pousse(noms(cible).nom),
    vignette:
      horsDeVue && changee === pieceDe(cible) ? (
        <Vignette map={trame.face.map} piece={changee} place={trame.place} />
      ) : undefined,
  });
  const table = (cibles: readonly SwitchTarget[], titre: string, pied?: string) => (
    <Correspondances
      titre={titre}
      colonne={REGLAGE.taManette}
      lignes={cibles.map(ligne)}
      prefixe="pad"
      inactif={!pad || occupe}
      onChanger={(cle) => geste(() => source.begin(cle as SwitchTarget, "pad"))}
      onAnnuler={() => geste(() => source.cancel())}
      onEffacer={(cle) => geste(() => source.clear(cle as SwitchTarget, "pad"))}
      pied={pied}
    />
  );
  return (
    <>
      {suspendu ? (
        <Suspension
          etape={suspendu.etape}
          onReprendre={() => geste(() => source.reprendreLecon())}
          onDaccord={() => geste(() => source.oublierSuspension())}
        />
      ) : null}
      {lecon && demandee ? (
        <PasAPas
          etape={lecon.step + 1}
          total={lecon.total}
          attendRelache={lecon.waiting}
          consigne={
            estBouton(demandee)
              ? REGLAGE.appuie(noms(demandee).nom)
              : REGLAGE.pousse(REGLAGE.sensPro(demandee.startsWith("l"), demandee[1] === "y"))
          }
          action={trame.guide?.actions["4"]?.[demandee]}
          onPasser={() => geste(() => source.passerEtape())}
          onArreter={() => geste(() => source.arreterLecon())}
        />
      ) : (
        <div className="n3-appareil" data-appareil="">
          {identite ? (
            <div>
              {source.pads.length > 1 ? (
                <label>
                  {REGLAGE.tuRegles}{" "}
                  <select
                    value={pad?.index ?? ""}
                    disabled={occupe}
                    onChange={(event) =>
                      geste(() => {
                        source.cancel();
                        source.selected = Number(event.target.value);
                      })
                    }
                  >
                    {source.pads.map((un) => (
                      <option key={un.index} value={un.index}>
                        {identify(un.id, un.mapping).name}
                      </option>
                    ))}
                  </select>
                </label>
              ) : (
                <strong className="rt-titre">
                  <IconeRang nom="manette" /> {identite.name}
                </strong>
              )}
              <p>
                {(appareil?.standard ?? identite.standard) ? REGLAGE.standard : REGLAGE.nonStandard}
              </p>
              {appareil ? null : <p>{REGLAGE.adaptateur}</p>}
              {source.pads.length > 1 ? (
                <p>{REGLAGE.plusieurs(source.pads.length, trame.place)}</p>
              ) : null}
            </div>
          ) : (
            <div>
              <p>{REGLAGE.aucune}</p>
              <p>{REGLAGE.branche}</p>
            </div>
          )}
          {identite && !avant ? (
            <Bouton plein={plein} id="learnPad" disabled={occupe} onClick={() => setAvant(true)}>
              {REGLAGE.regler}
            </Bouton>
          ) : null}
        </div>
      )}
      {avant && !lecon ? (
        <AvantLePas
          onAnnuler={() => setAvant(false)}
          onCommencer={() => {
            setAvant(false);
            geste(() => source.commencerLecon());
          }}
        />
      ) : null}
      {!lecon && fin ? (
        <Fin
          texte={REGLAGE.fin(
            fin.retenues,
            fin.passees.map((cible) => noms(cible).nom),
            fin.garde,
          )}
          passee={fin.passees[0] ? { cle: fin.passees[0], nom: noms(fin.passees[0]).nom } : null}
          onRegler={(cle) =>
            requestAnimationFrame(() => document.getElementById(`pad-${cle}`)?.focus())
          }
        />
      ) : null}
      <DessinsPro trame={trame} paire={dessins} />
      {lecon ? null : (
        <>
          <h3>{REGLAGE.correspondances}</h3>
          {table(
            SWITCH_BUTTONS,
            REGLAGE.correspondances,
            shareAuPave(trame.face, identite, appareil) ? REGLAGE.shareAuPave : undefined,
          )}
          <h3>{REGLAGE.sticks}</h3>
          {table(
            SWITCH_TARGETS.filter((cible) => !estBouton(cible)),
            REGLAGE.sticks,
            REGLAGE.nonTransmis(trame.face.pasTransmis),
          )}
          {pad && source.raw ? (
            <details className="n3-nombres" open={!identite?.standard}>
              <summary className="rt-titre">{REGLAGE.nombres}</summary>
              <Bench
                name={identite?.name ?? pad.id}
                id={pad.id}
                index={pad.index}
                layout={pad.mapping || "inconnue"}
                buttons={source.raw.buttons.length}
                axes={source.raw.axes.length}
                lire={() => source.pad}
                repos={restsOf(source.device(), source.lecon?.repos ?? null).buttons}
                className="pt-4"
              />
            </details>
          ) : null}
        </>
      )}
      <p ref={avisRef} role="status">
        {avis}
      </p>
    </>
  );
}

/** Le clavier de la trame Pro : l'essai, puis la table des touches. Une
 * touche essayée allume sa pièce et ne part jamais au jeu. */
export function ClavierPro({ trame }: { trame: TramePro }) {
  const { source } = trame;
  const { avis, avisRef, geste } = useGeste(source);
  const noms = nomsPro(trame);
  const dessins = useRef<HTMLDivElement>(null);
  return (
    <>
      <div
        tabIndex={0}
        className="n3-essai-clavier"
        role="group"
        aria-label={REGLAGE.essaiNom}
        onKeyDown={(event) => {
          if (!source.capturing && source.handlesKey(event.code)) {
            event.preventDefault();
            source.previewKeys.add(event.code);
          }
        }}
        onKeyUp={(event) => source.previewKeys.delete(event.code)}
        onBlur={() => source.previewKeys.clear()}
      >
        {REGLAGE.essai}
      </div>
      <DessinsPro trame={trame} paire={dessins} />
      <Correspondances
        titre={REGLAGE.correspondances}
        colonne={REGLAGE.touche}
        lignes={SWITCH_TARGETS.map((cible) => ({
          cle: cible,
          ...noms(cible),
          valeur: source.profile.keys[cible] ? keyName(source.profile.keys[cible]) : REGLAGE.rien,
          enCours: source.capturing?.target === cible && source.capturing.source === "key",
          attente: REGLAGE.attendTouche,
        }))}
        prefixe="key"
        inactif={Boolean(source.capturing || source.lecon)}
        onChanger={(cle) => geste(() => source.begin(cle as SwitchTarget, "key"))}
        onAnnuler={() => geste(() => source.cancel())}
        onEffacer={(cle) => geste(() => source.clear(cle as SwitchTarget, "key"))}
        pied={REGLAGE.nonTransmis(trame.face.pasTransmis)}
      />
      <p ref={avisRef} role="status">
        {avis}
      </p>
    </>
  );
}

/** Le nom du fichier d'un profil exporté, par famille. « x360 » et
 * « switch » sont ceux d'avant le 2 décembre 2026 : un fichier déjà exporté
 * garde son nom. */
const FICHIER_DU_PROFIL: Record<FamillePro, string> = {
  switch: "switch",
  xbox: "x360",
  playstation: "playstation",
};

/** « Mes profils Switch » ou « Mes profils Xbox 360 ». Charger un profil ne
 * déclare jamais prêt, et aucun profil n'est « proposé pour ce jeu ». */
export function ProfilsPro({ trame }: { trame: TramePro }) {
  const { source } = trame;
  const { avis, avisRef, refuser, geste } = useGeste(source);
  const [nom, setNom] = useState("");
  const fichier = useRef<HTMLInputElement>(null);
  const pareil = (profil: unknown) => JSON.stringify(profil) === JSON.stringify(source.profile);
  const actif = Object.keys(source.named).find((un) => pareil(source.named[un]));
  const [choisi, setChoisi] = useState(actif ?? "");
  const [parti, setParti] = useState<{ nom: string; profil: SwitchProfile } | null>(null);
  const titre = REGLAGE.mesProfils(trame.console);
  return (
    <section className="n3-profils" aria-label={titre}>
      <h3>{titre}</h3>
      <EnAttente envoi={trame.envoi} />
      <p>{REGLAGE.pret}</p>
      <ul>
        {Object.keys(source.named).map((un) => (
          <li key={un}>
            <span>{un}</span>
            {un === actif ? <small>{REGLAGE.enService}</small> : null}
          </li>
        ))}
      </ul>
      <label>
        {REGLAGE.nomProfil}{" "}
        <input value={nom} maxLength={NOM_MAX} onChange={(e) => setNom(e.target.value)} />
      </label>
      <div className="n3-reglage-gestes">
        <Bouton
          onClick={() =>
            geste(() => {
              source.save(nom);
              source.message = REGLAGE.enregistre;
            })
          }
        >
          {REGLAGE.enregistrer}
        </Bouton>
      </div>
      <label>
        {REGLAGE.enService}{" "}
        <select value={choisi} onChange={(e) => setChoisi(e.target.value)}>
          <option value="">{REGLAGE.defaut}</option>
          {Object.keys(source.named).map((un) => (
            <option key={un}>{un}</option>
          ))}
        </select>
      </label>
      <div className="n3-reglage-gestes">
        <Bouton onClick={() => geste(() => (choisi ? source.load(choisi) : source.reset()))}>
          {REGLAGE.charger}
        </Bouton>
        {choisi ? (
          <Bouton
            onClick={() =>
              geste(() => {
                const profil = source.named[choisi];
                source.forget(choisi);
                if (profil) setParti({ nom: choisi, profil });
                setChoisi("");
              })
            }
          >
            {REGLAGE.supprimer}
          </Bouton>
        ) : null}
        <Bouton
          onClick={() => {
            const url = URL.createObjectURL(
              new Blob([JSON.stringify(source.profile, null, 2)], { type: "application/json" }),
            );
            const lien = document.createElement("a");
            lien.href = url;
            lien.download = `nel3ab-profil-${FICHIER_DU_PROFIL[trame.face.famille]}.json`;
            lien.click();
            setTimeout(() => URL.revokeObjectURL(url), 1000);
          }}
        >
          {REGLAGE.exporter}
        </Bouton>
        <Bouton onClick={() => fichier.current?.click()}>{REGLAGE.importer}</Bouton>
      </div>
      {parti ? (
        <Supprime
          nom={parti.nom}
          onAnnuler={() =>
            geste(() => {
              source.rendre(parti.nom, parti.profil);
              setParti(null);
            })
          }
        />
      ) : null}
      <small>
        {REGLAGE.enService} :{" "}
        {actif ?? (pareil(defaultSwitchProfile()) ? REGLAGE.defaut : REGLAGE.modifies)}
      </small>
      <input
        hidden
        ref={fichier}
        type="file"
        accept=".json"
        onChange={async (e) => {
          const pris = e.target.files?.[0];
          if (pris) {
            if (pris.size > 100000) refuser(REGLAGE.tropGrand);
            else {
              const texte = await pris.text();
              geste(() => source.import(texte));
            }
          }
          e.target.value = "";
        }}
      />
      <p ref={avisRef} role="status">
        {avis}
      </p>
    </section>
  );
}
