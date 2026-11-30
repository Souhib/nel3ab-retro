/**
 * La vibration de cet appareil, permise ou coupée (30 novembre 2026).
 *
 * Un choix de l'appareil, pas de la salle : le jeu fait vibrer la manette de
 * chaque place, et une personne qui coupe la sienne ne coupe pas celle des
 * autres. Permise par défaut, comme depuis le 9 septembre 2026, où la
 * vibration est arrivée jusqu'aux pages.
 */
const CLE = "nel3ab:vibration";

/** Vrai sauf si cet appareil l'a coupée. Un stockage refusé la laisse permise. */
export function vibrationPermise(): boolean {
  try {
    return localStorage.getItem(CLE) !== "non";
  } catch {
    return true;
  }
}

export function retenirVibration(oui: boolean): void {
  try {
    localStorage.setItem(CLE, oui ? "oui" : "non");
  } catch {
    // Navigation privée : le choix dure le temps de l'onglet.
  }
}
