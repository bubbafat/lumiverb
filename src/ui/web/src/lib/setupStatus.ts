export type SetupStatus = {
  needed: boolean;
  on_this_machine: boolean;
  /** Why Forgot password can do nothing from here; null (or left out) when it can. */
  reset_unavailable?: string | null;
};

/** Whether this Lumiverb still needs its first admin, and whether this browser may make one. */
export async function fetchSetupStatus(): Promise<SetupStatus | null> {
  try {
    const res = await fetch("/v1/setup");
    return res.ok ? ((await res.json()) as SetupStatus) : null;
  } catch {
    return null;
  }
}
