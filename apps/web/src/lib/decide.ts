import { api, ApiError } from "./api";
import { looksLikeToken } from "./session";

export type Result = { ok: boolean; message: string };

const DONE: Record<string, Result> = {
  executed: { ok: true, message: "Approved and carried out." },
  pending: { ok: true, message: "Your approval is recorded. Another person must also approve." },
  declined: { ok: true, message: "Declined." },
  rejected: { ok: false, message: "The rules now refuse this item, so it was not carried out." },
};

function refusal(error: ApiError): string {
  if (error.status === 401) return "Your token was not accepted. Sign out and sign in again.";
  if (error.detail.startsWith("HashMismatch")) return "This item changed after you opened it. Read it again.";
  if (error.detail.startsWith("NotPending")) return "This item has already been decided.";
  if (error.detail.startsWith("AlreadyDecided"))
    return "You have already decided on this item. A second approval must come from another person.";
  if (error.status >= 400 && error.status < 500) return `Refused: ${error.detail}`;
  return "The ledger did not answer properly. Your decision may not have been recorded: reload and check.";
}

export async function decide(
  id: number, verdict: "approve" | "decline", actionHash: string, comment: string, token: string,
): Promise<Result> {
  if (!Number.isSafeInteger(id) || id <= 0 || !looksLikeToken(token))
    return { ok: false, message: "Nothing was sent: sign in and try again from the item's page." };
  try {
    const answer = await api<{ state: string }>(`/proposals/${id}/decisions`, {
      method: "POST",
      headers: { authorization: `Bearer ${token}`, "content-type": "application/json" },
      body: JSON.stringify({ verdict, action_hash: actionHash, comment }),
    });
    return DONE[answer.state] ?? { ok: false, message: "The ledger answered with a state this screen does not know." };
  } catch (error) {
    if (error instanceof ApiError) return { ok: false, message: refusal(error) };
    throw error;
  }
}
