"use client";

import { useActionState } from "react";

import type { Result } from "../lib/decide";

type Props = {
  id: number;
  actionHash: string;
  blocked: string | null; // why this person cannot decide now
  action: (previous: Result | null, form: FormData) => Promise<Result>;
};

export function DecisionForm({ id, actionHash, blocked, action }: Props) {
  const [result, send, sending] = useActionState(action, null);
  return (
    <section className="decision">
      {result && <p role="status" className={result.ok ? "notice good" : "notice bad"}>{result.message}</p>}
      {blocked ? (
        <p>{blocked}</p>
      ) : (
        <form action={send}>
          <input type="hidden" name="id" value={id} />
          <input type="hidden" name="action_hash" value={actionHash} />
          <label htmlFor="comment">Comment (optional)</label>
          <textarea id="comment" name="comment" maxLength={2000} rows={2} />
          <div className="buttons">
            <button type="submit" name="verdict" value="approve" disabled={sending}>Approve</button>
            <button type="submit" name="verdict" value="decline" disabled={sending} className="quiet">Decline</button>
          </div>
        </form>
      )}
    </section>
  );
}
