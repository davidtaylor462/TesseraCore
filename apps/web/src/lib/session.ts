import { api, ApiError } from "./api";

export const COOKIE = "approver_token";

/** Our tokens are URL-safe. Anything else is never put in a header. */
export const looksLikeToken = (token: string) => /^[A-Za-z0-9_-]{1,200}$/.test(token);

/** The approver a token belongs to, or null if the ledger does not accept it. */
export async function whoIs(token: string): Promise<string | null> {
  if (!looksLikeToken(token)) return null;
  try {
    return (await api<{ name: string }>("/me", { headers: { authorization: `Bearer ${token}` } })).name;
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return null;
    throw error;
  }
}
