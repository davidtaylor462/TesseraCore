/** Marks text from outside as data. Escaping `<` means it cannot close the tag early. */
export function wrapUntrusted(text: string, source: string): string {
  const safe = text.replaceAll("&", "&amp;").replaceAll("<", "&lt;");
  return `<untrusted_document source="${source.replaceAll(/[^\w.:-]/g, "_")}">${safe}</untrusted_document>`;
}

/** Returns a copy of `record` with the named text fields wrapped. */
export function wrapFields<T extends Record<string, unknown>>(record: T, fields: string[], source: string): T {
  const copy: Record<string, unknown> = { ...record };
  for (const field of fields) {
    const value = copy[field];
    if (typeof value === "string" && value !== "") copy[field] = wrapUntrusted(value, source);
  }
  return copy as T;
}
