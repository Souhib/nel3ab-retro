/**
 * `derniere`, la dernière liste lue de TES sauvegardes, ne vaut que pour
 * l'identité qui l'a lue (relecture du 8 décembre 2026, défaut 10 : le
 * filtre de `crochets.ts` n'avait pas d'essai, et le retirer ne faisait rougir
 * rien). Elle dit à la page si le salon numérote, et le nom d'une sauvegarde
 * sur l'écran de chargement : lue pour Ana, elle ne doit jamais parler pour Bo.
 */
import { renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { ME_KEY } from "../../lib/me";
import { NUMEROTEES } from "../../test/salon-numerote";
import { useLectureDesSauvegardes } from "./crochets";

afterEach(() => vi.unstubAllGlobals());

/** La liste du salon : celle d'Ana tout de suite, celle de Bo quand l'essai
 * la rend. Le salon répond par la session : l'adresse ne dit pas qui. */
function servir() {
  let rendreBo: (() => void) | undefined;
  let tour = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string | URL) => {
      const chemin = new URL(String(url), location.origin).pathname;
      if (chemin === "/api/me/sauvegardes") {
        tour += 1;
        if (tour === 1) return Promise.resolve(new Response(JSON.stringify(NUMEROTEES)));
        return new Promise<Response>((resolve) => {
          rendreBo = () => resolve(new Response(JSON.stringify([])));
        });
      }
      if (chemin.endsWith("/saves")) return Promise.resolve(new Response("[]"));
      return Promise.resolve(new Response("absent", { status: 404 }));
    }),
  );
  return () => rendreBo?.();
}

it("la liste lue pour une identité ne parle pas pour la suivante", async () => {
  const rendreBo = servir();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(ME_KEY, { name: "Ana", login: "ana@labo.invalid" });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const { result, rerender } = renderHook(
    ({ login }) => useLectureDesSauvegardes(true, false, login),
    { wrapper, initialProps: { login: "ana@labo.invalid" as string | null } },
  );
  await waitFor(() => expect(result.current.derniere?.etat).toBe("numerotees"));

  // Bo prend la page, sa liste n'a pas encore répondu : rien n'est su de lui.
  client.setQueryData(ME_KEY, { name: "Bo", login: "bo@labo.invalid" });
  rerender({ login: "bo@labo.invalid" });
  expect(result.current.miennes).toBeNull();
  expect(result.current.derniere).toBeNull();

  // Le jumeau : sa propre liste arrive, et elle seule vaut.
  rendreBo();
  await waitFor(() => expect(result.current.derniere).not.toBeNull());
  expect(result.current.derniere?.etat).not.toBe("numerotees");
});
