import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { getCurrentUser, listLibraries } from "../api/client";
import { useCanEdit, useCanEditClips, useRole } from "./useCanEdit";

vi.mock("../api/client", async (orig) => ({
  ...(await orig<typeof import("../api/client")>()),
  getCurrentUser: vi.fn(),
  listLibraries: vi.fn(),
}));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function as(accountRole: string, roles: Record<string, string>) {
  vi.mocked(getCurrentUser).mockResolvedValue({ role: accountRole } as Awaited<ReturnType<typeof getCurrentUser>>);
  vi.mocked(listLibraries).mockResolvedValue(
    Object.entries(roles).map(([library_id, role]) => ({ library_id, name: library_id, role })) as Awaited<
      ReturnType<typeof listLibraries>
    >,
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

describe("useCanEditClips: a clip goes by its library's role, not the account's", () => {
  it("an account viewer who edits a library may change its clips", async () => {
    const wrapper = as("viewer", { lib_a: "editor" });
    const both = renderHook(() => [useRole(), useCanEdit(), useCanEditClips("lib_a")], { wrapper });
    await waitFor(() => expect(both.result.current).toEqual(["viewer", false, true]));
  });

  it("an account editor who only views a library may not", async () => {
    const wrapper = as("editor", { lib_a: "viewer", lib_b: "editor" });
    const clips = renderHook(() => [useCanEdit(), useCanEditClips("lib_a"), useCanEditClips("lib_b")], { wrapper });
    // Wait until the libraries are known (lib_b says so), then lib_a's answer is a real one.
    await waitFor(() => expect(clips.result.current).toEqual([true, false, true]));
  });

  it("across libraries, any library they edit; a library they can't see, none", async () => {
    const wrapper = as("viewer", { lib_a: "viewer", lib_b: "admin" });
    const any = renderHook(() => useCanEditClips(), { wrapper });
    await waitFor(() => expect(any.result.current).toBe(true));
    expect(renderHook(() => useCanEditClips("lib_a"), { wrapper }).result.current).toBe(false);
    expect(renderHook(() => useCanEditClips("lib_gone"), { wrapper }).result.current).toBe(false);
  });

  it("asks nothing when not enabled (a public page)", async () => {
    const wrapper = as("admin", { lib_a: "admin" });
    const clips = renderHook(() => useCanEditClips("lib_a", false), { wrapper });
    expect(clips.result.current).toBe(false);
    expect(vi.mocked(listLibraries)).not.toHaveBeenCalled();
  });
});
