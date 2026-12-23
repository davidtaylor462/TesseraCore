import { Overview, QueueTable } from "../components/views";
import { api } from "../lib/api";
import { rows } from "../lib/queue";
import type { Overview as Summary, Proposal } from "../lib/types";

export default async function Home() {
  const [overview, pending] = await Promise.all([
    api<Summary>("/overview"), api<Proposal[]>("/proposals?state=pending&limit=500"),
  ]);
  return (
    <>
      <h1>Control room</h1>
      <Overview entities={overview.entities} />
      <p>
        {overview.pending} waiting for approval, {overview.flags} flags raised.
        {overview.pending > pending.length && ` The newest ${pending.length} are listed.`}
      </p>
      <QueueTable rows={await rows(pending, overview)} />
    </>
  );
}
