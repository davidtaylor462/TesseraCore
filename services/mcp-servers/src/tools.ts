import * as z from "zod/v4";

/** Ids are letters, digits and dashes, so one can never change which route is called. */
export const id = z.string().regex(/^[A-Za-z0-9-]{1,40}$/);
export const entityId = z.number().int().positive();

/** Turns a ledger call into a tool result. Any failure is reported as an error, never as success. */
export async function reply(load: () => Promise<unknown>) {
  try {
    return { content: [{ type: "text" as const, text: JSON.stringify(await load()) }] };
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    return { content: [{ type: "text" as const, text: message }], isError: true };
  }
}
