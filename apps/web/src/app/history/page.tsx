import { QueueTable } from "../../components/views";
import { api } from "../../lib/api";
import { rows } from "../../lib/queue";
import type { Overview, Proposal } from "../../lib/types";

const SHOWN = 100;

export default async function History() {
  const [overview, proposals] = await Promise.all([
    api<Overview>("/overview"), api<Proposal[]>(`/proposals?limit=${SHOWN}`),
  ]);
  return (
    <>
      <h1>History</h1>
      <p>The newest {SHOWN} proposals, in any state.</p>
      <QueueTable rows={await rows(proposals, overview)} caption="Proposals" empty="Nothing has been proposed yet." />
    </>
  );
}
