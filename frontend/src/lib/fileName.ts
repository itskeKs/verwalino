/** Where a file name may not break: the last three characters of its stem and its extension (`X.PDF`); nothing for a name without one. */
export function splitFileName(name: string): { head: string; tail: string } {
  const dot = name.lastIndexOf(".");
  if (dot <= 0 || name.length - dot > 9 || /\s/.test(name.slice(dot))) return { head: name, tail: "" };
  const start = Math.max(0, dot - 3);
  return { head: name.slice(0, start), tail: name.slice(start) };
}
