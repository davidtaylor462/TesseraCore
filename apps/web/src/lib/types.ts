/** The shapes the ledger API sends. */
export type Check = { rule: string; result: "pass" | "escalate" | "reject"; approvals: number; detail: string };
export type Posting = { account_id: number; direction: "debit" | "credit"; amount_cents: number; currency: string };
export type Action =
  | { kind: "payment"; entity_id: number; invoice_id: string; amount_cents: number; currency: string;
      destination_account: string | null }
  | { kind: "journal_entry"; entity_id: number; description: string; postings: Posting[] }
  | { kind: "reconcile"; entity_id: number; bank_transaction_id: string; invoice_ids: string[];
      counter_transaction_id: string | null };
export type Approval = { approver: string; verdict: "approve" | "decline"; comment: string };
export type Proposal = {
  id: number; proposer: string; rationale: string; evidence_ids: string[]; action: Action; action_hash: string;
  state: "pending" | "executed" | "declined" | "rejected"; required_approvals: number; checks: Check[];
  entry_id: number | null; created_at: string; approvals: Approval[];
};
export type Entity = {
  id: number; name: string; currency: string; bank_cash_cents: number | null; sweepable_cents: number | null;
  ledger_cash: { currency: string; balance_cents: number }[]; unbooked_lines: number;
};
export type Overview = { entities: Entity[]; pending: number; flags: number };
export type Flag = { id: number; record_id: string; kind: string; raised_by: string; note: string };
export type Invoice = {
  id: string; kind: string; number: string; vendor_id: string | null; amount_cents: number; currency: string;
  issued_on: string;
};
export type BankLine = {
  id: string; booked_on: string; amount_cents: number; currency: string; counterparty: string; memo: string;
  entity?: string;
};
/** What the gate says today about a pending item, and what approving it would post. */
export type Now = {
  outcome: "approved" | "pending" | "rejected"; required_approvals: number; checks: Check[];
  postings: { account: string; name: string; direction: "debit" | "credit"; amount_cents: number; currency: string }[];
  settles: { invoice_id: string; amount_cents: number; left_open_cents: number; currency: string }[];
};
export type Evidence = {
  now: Now | null; // null once decided
  bank_lines: BankLine[];
  invoices: Invoice[];
  vendors: { id: string; name: string; email_domain: string; whitelisted: boolean; bank_account: string }[];
  documents: { id: string; invoice_id: string | null; sender: string; body: string }[];
  flags: Flag[];
  payout: { invoice_ids: string[]; fee_cents: number; chargeback_cents: number[] } | null;
  forecast: { currency: string; as_of: string; cash_cents: number; weeks: number[]; sweepable_cents: number } | null;
  accounts: { id: number; code: string; name: string }[];
};
