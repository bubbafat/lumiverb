import { useState } from "react";
import { ScrollContainerContext } from "../context/ScrollContainerContext";
import { FramedPage } from "./FramedPage";

/** Around a public library's page for someone signed out: nothing but the page, which is all they can open. */
export default function VisitorFrame() {
  const [mainEl, setMainEl] = useState<HTMLElement | null>(null);
  return (
    <ScrollContainerContext.Provider value={mainEl}>
      <main ref={setMainEl} className="h-screen overflow-auto bg-gray-950 pb-safe text-gray-100">
        <FramedPage />
      </main>
    </ScrollContainerContext.Provider>
  );
}
