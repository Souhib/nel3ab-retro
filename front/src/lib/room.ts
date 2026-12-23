/**
 * The room, read once and then pushed.
 *
 * There is one copy of the room in this page: the query cache under
 * `["room"]`. The first value comes from `GET /api/room`, every later one from
 * the lobby's `room` event, and both write to the same key. Keeping a second
 * `useState` beside it is the mistake this file exists to avoid: two mutable
 * copies of the same fact drift apart the first time a socket reconnects out of
 * order, and the seats are the visible half of that drift.
 *
 * The worker stays the authority on who really holds a pad (ADR D12). What is
 * here is what each page SAID, which is the only thing that can carry a name.
 */
import type { MuteNews } from "./sourdine";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { io, type Socket } from "socket.io-client";
import { readAttenteManette, readRoom, type Room } from "../client";
import { device } from "./device";
import type { Trail, Vitals } from "./vitals";
import { onBench, VISIT } from "./visit";
import { under } from "./base";
import { salle } from "./base";
import { SANS_REPONSE } from "./mots";

export const ROOM_KEY = ["room"] as const;

/** How many pads a room has when nobody is there to say otherwise. */
const PORTS = 4;

/** The room, read from the worker alone.
 *
 * The control plane never touches a frame (ADR D12), so its absence must not
 * stop anybody playing. What is lost when it is down is exactly what it adds:
 * the names beside the seats. The picture, the sound, the pads and the library
 * all come from the worker and keep working.
 */
async function fromWorkerAlone(): Promise<Room> {
  const answer = await fetch(under("/roms"));
  if (!answer.ok) throw new Error(`la salle ne répond pas (${answer.status})`);
  // La forme que le worker sert lui-même. Elle a la même information que celle
  // du plan de contrôle, sans les noms des joueurs, qu'il ne connaît pas.
  const found = (await answer.json()) as {
    current: number | null;
    roms: {
      name: string;
      maker: string | null;
      about: string | null;
      art: boolean;
      console: string;
    }[];
  };
  const library = found.roms.map((game, index) => ({ index, ...game }));
  return {
    name: "salon",
    game: found.current === null ? null : (library[found.current] ?? null),
    library,
    seats: Array.from({ length: PORTS }, (_, slot) => ({ port: slot + 1, player: null })),
    media_url: "",
  };
}

/** The room as the service last described it. */
export function useRoom() {
  return useQuery({
    queryKey: ROOM_KEY,
    queryFn: async (): Promise<Room> => {
      try {
        const answer = (await readRoom({ throwOnError: true })).data;
        // Checked rather than trusted. The worker answers EVERY unknown path
        // with the page itself, so a room served by the worker alone replies
        // `200 text/html` to `/api/room`, and the generated client hands that
        // back as an object with nothing in it. Without this line the page
        // showed an empty library and four empty seats, and blamed nobody.
        if (!Array.isArray(answer?.library) || !Array.isArray(answer?.seats)) {
          throw new Error("la réponse ne décrit pas une salle");
        }
        return answer;
      } catch {
        return await fromWorkerAlone();
      }
    },
    // The lobby pushes every change, so a poll would only add requests. The
    // refetch on reconnect below is the safety net for the seconds it is down.
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });
}

/** Le relevé indépendant du jeu, au pas de deux secondes de la boîte noire. */
export function useAttenteManette(active: boolean): boolean {
  const numero = salle();
  const { data } = useQuery({
    queryKey: ["manette-en-attente", numero],
    queryFn: async ({ signal }) => {
      try {
        const { data: attente } = await readAttenteManette({ path: { numero }, signal });
        return attente === true;
      } catch {
        return false;
      }
    },
    enabled: active,
    refetchInterval: active ? 2_000 : false,
    gcTime: 0,
  });
  return active && data === true;
}

/** Ce qu'on peut dire au salon une fois connecté. */
export type Lobby = {
  recover: (
    action: Record<string, unknown>,
  ) => Promise<{ port: number | null; claim: string | null }>;
  closeGame: (game: number) => Promise<void>;
  prepare: (action: Record<string, unknown>) => Promise<void>;
  seat: (port: number | null, claim: string | null) => void;
  renamed: (name: string) => void;
  /** Répondre à une demande reçue. */
  answer: (port: number, ok: boolean) => void;
  /** Un relevé de ce que ce navigateur voit, pour le journal des séances.
   *
   * Par la socket du salon plutôt que par une requête: elle est déjà ouverte,
   * elle sait déjà qui parle, et une requête de plus toutes les dix secondes
   * serait une poignée de main de plus toutes les dix secondes. */
  vitals: (sample: Vitals) => void;
  /** « Je change de jeu, tenez-vous prêts. »
   *
   * Par le SALON et non par le worker, parce que le worker est justement ce qui
   * s'arrête: il écrit le choix, il sort, et systemd le ramène. Toute socket
   * qu'il tient se ferme avec lui, donc rien de ce qu'il pourrait dire ne
   * traverserait les dix secondes qu'on veut couvrir. Le salon, lui, reste
   * debout.
   *
   * On envoie l'INDICE du jeu et le CODE de l'emplacement, pas leurs noms: c'est
   * le serveur qui les traduit, à partir de sa propre bibliothèque. Une page ne
   * peut donc pas écrire un texte de son choix sur l'écran des autres.
   */
  booting: (game: number, save: number) => void;
  /** « Ça saccade, maintenant. »
   *
   * Le geste qui manquait le plus: une plainte arrive le lendemain avec une
   * heure approximative, et il faut la retrouver. Ce bouton pose un repère à
   * l'instant exact, avec ce que la page voyait à ce moment-là. */
  complain: (sample: Vitals & { fin: Trail }) => Promise<void>;
  /** Ce que la page a PROPOSÉ, et ce que la personne en a fait.
   *
   * Le 16 septembre 2026, un joueur a joué quinze minutes sur une liaison
   * effondrée sans que rien ne dise si la page lui avait proposé le format
   * réduit, ni s'il avait refusé. Le relevé porte déjà `demi`, donc le format
   * EFFECTIF est connu; ce qui manquait est la proposition elle-même. */
  quality: (what: "proposé" | "accepté" | "refusé") => void;
  /** La sourdine, qui ferme la socket du son: coupée ou remise. */
  sound: (what: MuteNews) => void;
};

/** Ce que le salon dit quand la salle change de jeu: des noms, déjà traduits. */
export type Booting = {
  game: string;
  save: string;
  saveSlot?: 0 | 1 | 2;
  /** L'attribution de qui a lancé: celui-là lit « ma sauvegarde », les autres
   * « la sauvegarde de … » (audit T06). Absente d'un salon d'avant. */
  starter?: string;
  /** Le numéro de la sauvegarde personnelle lancée, de 1 à 99, envoyé par le
   * salon à la page de qui lance et à elle seule (sauvegardes multiples,
   * contrats §3.5). Absent pour les autres pages, pour une partie qui n'est
   * pas personnelle, et d'un salon d'avant. Lu par `numeroLu`. */
  saveNumero?: unknown;
  /** L'identifiant de ce lancement, que la salle publie dans
   * `demarrage_rate` si le worker revient sur son menu sans le démarrer
   * (labos du 8 décembre 2026). Absent d'un salon d'avant. */
  lancement?: unknown;
  pads?: Record<string, number>;
  /** Choisi par le salon pour cette connexion lors d'un lancement solo. */
  solo?: boolean;
};

/** Une demande reçue: qui, et pour quelle place. */
export type Asked = { from: string; port: number };
/** La réponse à une demande envoyée. */
export type Answered = { ok: boolean; port: number; from: string };

export type RecoveryNotice = {
  id: string;
  port: number | null;
  from: string;
  to: string;
  asking: boolean;
  remaining: number;
  reason: string | null;
};

/** Opens the lobby and keeps the cache fed. Returns what we can tell it. */
export function useLobby(
  key: string,
  name: string,
  onAsked: (asked: Asked) => void,
  onAnswered: (answered: Answered) => void,
  /** La salle change de jeu, et ce n'est pas nous qui l'avons demandé. */
  onBooting: (told: Booting) => void,
  onRecovery?: (notice: RecoveryNotice | null) => void,
): Lobby {
  const client = useQueryClient();
  const socket = useRef<Socket | null>(null);
  /** Ce que la salle a dit de sa manette, `null` tant qu'elle n'a rien dit.
   *
   * La socket s'ouvre dès que l'identité est connue, sur l'avant-salle
   * aussi, qui n'a ni image ni manette. Elle annonçait « aucune manette » à
   * la connexion, et le salon le lit comme un regard : la personne restée
   * sur l'avant-salle entrait au carnet commun des joueurs (D12) et dans
   * « regardent » de l'accueil (relecture finale du 25 novembre 2026).
   * Rien n'est annoncé avant le premier `seat` : le salon la tient pour
   * quelqu'un qui arrive. */
  const assignment = useRef<{ port: number | null; claim: string | null } | null>(null);
  const heard = useRef({
    asked: onAsked,
    answered: onAnswered,
    booting: onBooting,
    recovery: onRecovery,
  });
  heard.current = {
    asked: onAsked,
    answered: onAnswered,
    booting: onBooting,
    recovery: onRecovery,
  };
  const [, setOpen] = useState(false);

  // La socket se rouvre quand l'IDENTITÉ change, pas quand le pseudo change.
  // Quand le proxy dit qui on est, le serveur ignore le prénom envoyé ici, et
  // rouvrir à chaque changement de pseudo ferait sortir puis rentrer quelqu'un
  // de la salle pour rien.
  useEffect(() => {
    if (!key) return;
    // Same origin, and the path the service mounts. The name travels in `auth`
    // rather than a query string: it is not secret, but a URL is written to
    // every log between here and there, and a name is still a person.
    const lobby = io({
      path: "/socket.io",
      // La VISITE voyage ici aussi, et le drapeau de banc avec elle. Le salon
      // les inscrit dans son journal à chaque événement, ce qui est la seule
      // façon de retrouver une soirée après coup: voir `lib/visit`.
      // La SALLE dont cette page parle, lue dans son adresse. Le salon en
      // sert trois et il est le même pour toutes: sans ce numéro, il
      // répondrait les places, les noms et le jeu de la salle 1 à tout le
      // monde, ce qui est exactement la panne du 12 septembre 2026.
      // L'APPAREIL aussi, lu à chaque ouverture de la socket: le salon l'écrit sur la
      // ligne d'arrivée seulement, que la visite relie aux relevés. Voir `lib/device`.
      auth: {
        name,
        visite: VISIT,
        banc: onBench(),
        salle: salle(),
        appareil: device(window),
      },
      transports: ["websocket"],
      // A room whose control plane is not running still plays; it just has no
      // names beside the seats. Backing off to ten seconds keeps that case from
      // opening a socket every half second for the whole session.
      reconnectionDelayMax: 10_000,
    });
    lobby.on("room", (room: Room) => {
      void client.cancelQueries({ queryKey: ROOM_KEY });
      client.setQueryData(ROOM_KEY, room);
    });
    // Par des références qui ne changent pas: ces deux-là viennent de la page et
    // seraient reconstruites à chaque rendu, ce qui rouvrirait la socket.
    lobby.on("asked", (asked: Asked) => heard.current.asked(asked));
    lobby.on("answered", (answered: Answered) => heard.current.answered(answered));
    lobby.on("booting", (told: Booting & { soloStarter?: string }) => {
      heard.current.booting({
        ...told,
        ...(told.soloStarter === undefined ? {} : { solo: told.soloStarter === lobby.id }),
      });
    });
    lobby.on("recovery", (notice: RecoveryNotice) => heard.current.recovery?.(notice));
    lobby.on("disconnect", () => heard.current.recovery?.(null));
    // Réaffirmer seulement la place actuelle, sans rejouer des annonces
    // anciennes mises en file pendant la coupure. Une seconde dépasse aussi
    // le garde de cadence du salon, qui peut refuser une transition rapide.
    const announce = () => {
      if (lobby.connected && assignment.current !== null)
        lobby.volatile.emit("seat", assignment.current);
    };
    lobby.on("connect", announce);
    const timer = window.setInterval(announce, 1000);
    socket.current = lobby;
    setOpen(true);
    return () => {
      window.clearInterval(timer);
      socket.current = null;
      lobby.removeAllListeners();
      lobby.close();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, client]);

  const request = async (event: string, data: Record<string, unknown>) => {
    if (!socket.current?.connected) throw new Error(SANS_REPONSE);
    const answer = (await socket.current.timeout(5000).emitWithAck(event, data)) as {
      ok?: boolean;
      error?: string;
      port: number | null;
      claim: string | null;
    } | null;
    if (!answer?.ok)
      throw new Error(answer?.error ?? "La demande n'a pas été confirmée. Réessaie.");
    return answer;
  };
  return {
    recover: (action) => request("recover", action),
    closeGame: async (game) => {
      await request("close_game", { game });
    },
    prepare: async (action) => {
      await request("preparation", action);
    },
    seat: (port: number | null, claim: string | null) => {
      assignment.current = { port, claim };
      if (socket.current?.connected) socket.current.volatile.emit("seat", assignment.current);
    },
    renamed: (chosen: string) => socket.current?.emit("rename", { name: chosen }),
    answer: (port: number, ok: boolean) => socket.current?.emit("answer", { port, ok }),
    booting: (game: number, save: number) =>
      socket.current?.emit("booting", { jeu: game, sauvegarde: save }),
    vitals: (sample: Vitals) => socket.current?.emit("mesures", sample),
    complain: async (sample: Vitals & { fin: Trail }) => {
      await request("plainte", sample);
    },
    quality: (what: "proposé" | "accepté" | "refusé") =>
      socket.current?.emit("qualite", { quoi: what }),
    sound: (what: MuteNews) => socket.current?.emit("son", { quoi: what }),
  };
}
