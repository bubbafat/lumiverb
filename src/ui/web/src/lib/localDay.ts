/**
 * The day it is where the viewer is, as YYYY-MM-DD: what a date button means by today. Never by toISOString(),
 * whose day is UTC's: yesterday's all morning east of it, tomorrow's all evening west of it.
 */
export function localDay(d: Date): string {
  const two = (n: number) => String(n).padStart(2, "0");
  return `${String(d.getFullYear()).padStart(4, "0")}-${two(d.getMonth() + 1)}-${two(d.getDate())}`;
}
