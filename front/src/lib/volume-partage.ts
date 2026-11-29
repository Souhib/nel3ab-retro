/**
 * Le volume de l'appareil, le même dans tous ses onglets de nel3ab (29
 * novembre 2026).
 *
 * Dans la nuit du 28 au 29 novembre, le propriétaire a mis le son à 0 et
 * l'entendait encore. Les journaux l'ont dit. Celui du salon montre deux pages
 * du même navigateur dans la salle : l'onglet visible, et un onglet ouvert la
 * veille à 19 h 11, caché depuis, qui jouait le son à 20 %. Celui de la salle
 * montre la sourdine de l'onglet visible (cinq fermetures de sa socket de son
 * en quatorze secondes), puis une socket de son encore ouverte : celle de
 * l'onglet caché. Le volume d'une page ne réglait que cette page.
 *
 * Le menu dit « le son de cet appareil » : c'est maintenant vrai. Un geste sur
 * une glissière est dit aux autres onglets du même navigateur par un
 * `BroadcastChannel`, et chacun l'applique, sourdine comprise (sa socket de son
 * se ferme, `SoundStream.setMuted`). Un onglet qui reçoit ne répète pas : deux
 * onglets se renverraient la même valeur sans fin.
 *
 * Le volume n'est toujours pas retenu d'une visite à l'autre (`START_VOLUME`) :
 * un onglet qui s'ouvre part de 20 % et ne change pas les autres. Seul un geste
 * parle.
 */

/** Le nom du canal, le même pour toutes les salles d'une origine : le son est
 * celui de l'appareil, pas celui d'une salle. */
export const CANAL_DU_VOLUME = "nel3ab:volume";

/** Le volume d'un message, ou `null` pour tout ce qui n'en est pas un : une
 * autre page de l'origine pourrait écrire sur le même canal. */
export function volumeRecu(donnee: unknown): number | null {
  if (typeof donnee !== "object" || donnee === null) return null;
  const v = (donnee as { volume?: unknown }).volume;
  return typeof v === "number" && Number.isFinite(v) && v >= 0 && v <= 1 ? v : null;
}

export type CanalDuVolume = {
  /** Dire un volume choisi ICI aux autres onglets. */
  dire: (volume: number) => void;
  fermer: () => void;
};

const MUET: CanalDuVolume = { dire: () => {}, fermer: () => {} };

/** Ouvre le canal : `recevoir` est appelé pour chaque volume choisi dans un
 * autre onglet. Sans `BroadcastChannel` (un navigateur ancien), chaque onglet
 * garde son volume, comme avant. */
export function ouvrirCanalDuVolume(
  recevoir: (volume: number) => void,
  Canal: typeof BroadcastChannel | undefined = globalThis.BroadcastChannel,
): CanalDuVolume {
  if (typeof Canal !== "function") return MUET;
  let canal: BroadcastChannel;
  try {
    canal = new Canal(CANAL_DU_VOLUME);
  } catch {
    return MUET;
  }
  canal.onmessage = (evenement: MessageEvent) => {
    const volume = volumeRecu(evenement.data);
    if (volume !== null) recevoir(volume);
  };
  return {
    dire: (volume) => {
      try {
        canal.postMessage({ volume });
      } catch {
        // Un canal fermé entre-temps : cet onglet a déjà son volume.
      }
    },
    fermer: () => canal.close(),
  };
}
