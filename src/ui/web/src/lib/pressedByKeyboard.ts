import type { MouseEvent } from "react";

/** Whether a button was pressed with the keyboard (Enter, Space, or an assistive tool's press) and not a pointer: a
 * click counts its mouse presses in `detail`, and those have none. What then takes the button's place takes its focus
 * too. */
export function pressedByKeyboard(e: MouseEvent): boolean {
  return e.detail === 0;
}
