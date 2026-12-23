import { api } from "./api";
import { formatMoney } from "./money";
import type { Evidence, Overview, Proposal } from "./types";

/** The one figure that identifies an item. Nothing is added up here. */
async function amount(p: Proposal): Promise<string> {
  const action = p.action;
  if (action.kind === "payment") return formatMoney(action.amount_cents, action.currency);
  if (action.kind === "journal_entry") {
    const debits = action.postings.filter((l) => l.direction === "debit");
    return debits.length === 1 ? formatMoney(debits[0].amount_cents, debits[0].currency) : `${debits.length} debits`;
  }
  const evidence = await api<Evidence>(`/proposals/${p.id}/evidence`);
  const line = evidence.bank_lines.find((l) => l.id === action.bank_transaction_id);
  return line ? formatMoney(line.amount_cents, line.currency) : "no bank line";
}

export async function rows(proposals: Proposal[], overview: Overview) {
  const names = new Map(overview.entities.map((e) => [e.id, e.name]));
  return Promise.all(proposals.map(async (proposal) => ({
    proposal,
    amount: await amount(proposal),
    entity: names.get(proposal.action.entity_id) ?? `Company ${proposal.action.entity_id}`,
  })));
}
