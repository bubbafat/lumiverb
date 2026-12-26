import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { getNetworkAccess } from "../api/client";

const ONLY_THERE_HELP = "https://docs.lumiverb.io/network.html#only-on-the-computer-itself";

/** In the place of a control that works only on the computer Lumiverb is installed on, for someone who could use it
 * there: "Move them" on that computer, at its own address (the page counts as there only when opened at that one). */
export function OnlyThere({ children }: { children: ReactNode }) {
  const { data: network } = useQuery({ queryKey: ["system", "network"], queryFn: getNetworkAccess });
  return (
    <p className="text-sm text-gray-400">
      {children} on the computer Lumiverb is installed on
      {network?.http_port ? <>, at <span className="whitespace-nowrap">http://localhost:{network.http_port}</span></> : null}.{" "}
      <a href={ONLY_THERE_HELP} target="_blank" rel="noopener noreferrer"
         className="text-indigo-300 hover:text-indigo-200">Help</a>
    </p>
  );
}
