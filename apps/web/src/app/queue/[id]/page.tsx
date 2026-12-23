import { cookies } from "next/headers";
import { notFound } from "next/navigation";

import { DecisionForm } from "../../../components/DecisionForm";
import { ProposalView } from "../../../components/views";
import { api, ApiError } from "../../../lib/api";
import { COOKIE, whoIs } from "../../../lib/session";
import type { Evidence, Overview, Proposal } from "../../../lib/types";
import { sendDecision } from "../../actions";

export default async function Item({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!/^[1-9]\d{0,8}$/.test(id)) notFound();
  const found = await Promise.all([
    api<Proposal>(`/proposals/${id}`), api<Evidence>(`/proposals/${id}/evidence`), api<Overview>("/overview"),
  ]).catch((error) => {
    if (error instanceof ApiError && error.status === 404) notFound();
    throw error;
  });
  const [proposal, evidence, overview] = found;
  const me = await whoIs((await cookies()).get(COOKIE)?.value ?? "");
  const entity = overview.entities.find((e) => e.id === proposal.action.entity_id);
  return (
    <ProposalView proposal={proposal} evidence={evidence} me={me}
      entity={entity?.name ?? `Company ${proposal.action.entity_id}`}
      form={(blocked) => (
        <DecisionForm id={proposal.id} actionHash={proposal.action_hash} blocked={blocked} action={sendDecision} />
      )} />
  );
}
