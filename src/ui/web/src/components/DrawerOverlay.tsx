import type { ReactNode } from "react";

interface DrawerOverlayProps {
  open: boolean;
  onClose: () => void;
  children: ReactNode;
}

export function DrawerOverlay({ open, onClose, children }: DrawerOverlayProps) {
  return (
    <>
      {/* Backdrop — z-50 so it sits above BottomNav (z-40) */}
      <div
        className={`fixed inset-0 z-50 bg-black/50 transition-opacity duration-200 md:hidden sideways:block ${
          open ? "opacity-100" : "pointer-events-none opacity-0"
        }`}
        onClick={onClose}
        aria-hidden
      />
      {/* Slide-over panel — z-50, same level as backdrop. Closed, nothing in it takes the keyboard. */}
      <div
        className={`fixed inset-y-0 left-0 z-50 w-64 overflow-y-auto bg-gray-900 transition-[translate,visibility] duration-200 motion-reduce:transition-none md:hidden sideways:block ${
          open ? "translate-x-0" : "invisible -translate-x-full"
        }`}
      >
        {children}
      </div>
    </>
  );
}
