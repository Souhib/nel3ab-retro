/**
 * La manette Pro à l'écran : salles Switch, Switch 2, Xbox 360 et PlayStation.
 *
 * La même trame pour toutes, et une face par console (`lib/faces`) : une
 * salle Xbox 360 écrit LB, LT, Back et Start et range A en bas, comme son
 * configurateur ; une salle PlayStation dessine ✕ ○ □ △ et écrit L1, L2,
 * Start (2 décembre 2026). Avant le 22 novembre 2026, ce pavé parlait Switch
 * partout et rangeait sa croix en grille, « gauche » à droite de « haut ».
 *
 * La place des touches vient du même calcul que la manette GameCube (`Pave`).
 * La capture du pointeur relâche chaque appui même quand le doigt sort de la
 * touche.
 */
import { useEffect } from "react";
import type { SwitchAxis, SwitchButton, SwitchInput } from "../media/switch";
import { faceProDe } from "../lib/faces";
import { Pave, type BoiteDuCadre } from "./TouchPad";

export function SwitchTouchPad({
  source,
  console: code,
  bar,
  soundOff = false,
  onFeuille,
  cadre,
  libelleSalle,
}: {
  source: SwitchInput;
  /** La console de la salle, pour nommer les touches comme sa manette. Une
   * salle Pro inconnue retombe sur la manette Pro de la Switch.
   *
   * Obligatoire, même `undefined` : une salle Xbox 360 ne parle Xbox que par
   * cette prop, et un appel qui l'oublierait retomberait en silence sur les
   * noms Switch. Sans point d'interrogation, il ne compile plus. */
  console: string | undefined;
  /** La largeur d'une bande noire à côté de l'image, en pixels. Obligatoire
   * pour la même raison : oubliée, elle vaudrait zéro et les touches iraient
   * sur l'image. */
  bar: number;
  /** Le son ne joue pas. Le pavé Pro ne le montrait nulle part avant le
   * 22 novembre 2026: en salle Xbox 360, rien ne disait la partie muette
   * (audit M10). */
  soundOff?: boolean;
  /** Ouvrir la feuille « La salle » (`FeuilleSalle`). */
  onFeuille: () => void;
  /** La boîte du cadre, quand la salle est tenue en main. */
  cadre?: BoiteDuCadre;
  /** Ce que « La salle » dit en plus, parmi les touches (`Pave`). */
  libelleSalle?: string;
}) {
  useEffect(() => {
    const release = () => {
      source.touched.clear();
      source.pushed.clear();
    };
    window.addEventListener("blur", release);
    document.addEventListener("visibilitychange", release);
    return () => {
      release();
      window.removeEventListener("blur", release);
      document.removeEventListener("visibilitychange", release);
    };
  }, [source]);
  const face = faceProDe(code);
  const axes = (side: "l" | "r"): [SwitchAxis, SwitchAxis] =>
    side === "l" ? ["lx", "ly"] : ["rx", "ry"];
  return (
    <Pave<SwitchButton>
      face={face}
      bar={bar}
      // Chaque appui et chaque relâché part tout de suite (ENT-9).
      press={(key) => {
        source.touched.add(key);
        source.signaler();
      }}
      release={(key) => {
        source.touched.delete(key);
        source.signaler();
      }}
      soundOff={soundOff}
      onFeuille={onFeuille}
      cadre={cadre}
      libelleSalle={libelleSalle}
      stickOf={(side) => {
        const [x, y] = axes(side);
        return {
          id: side === "l" ? "switchStickL" : "switchStickR",
          label: side === "l" ? "Stick gauche" : "Stick droit",
          // La course est le rayon du puits dessiné: le bord est le plafond.
          radius: (box) => box.width / 2,
          onPush: (px, py) => {
            source.pushed.set(x, px);
            source.pushed.set(y, py);
            source.signaler();
          },
          onRest: () => {
            source.pushed.delete(x);
            source.pushed.delete(y);
            source.signaler();
          },
        };
      }}
    />
  );
}
