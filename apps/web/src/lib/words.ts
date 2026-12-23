import { formatMoney } from "./money";

/** Text for people. Outside text keeps every character, but none that can reorder or hide what is read. */
export const plain = (text: string) =>
  text.replace(/[\u0000-\u0008\u000B-\u001F\u007F-\u009F\u200B-\u200F\u2028-\u202E\u2060-\u2069\uFEFF]/g,
    (c) => `[U+${c.charCodeAt(0).toString(16).toUpperCase().padStart(4, "0")}]`);

/** [wording when the rule held, wording when it did not]. One sentence cannot serve both. */
export const RULES: Record<string, [string, string]> = {
  agent_flag: ["Nothing about it is flagged", "Something about it is flagged"],
  amount_matches_invoice: ["Amount matches the invoice", "Amount differs from the invoice"],
  amount_tier: ["Amount is under the automatic limit", "Amount is over the automatic limit"],
  amounts_tie: ["Amounts agree", "Amounts do not agree"],
  balanced_entry: ["Debits equal credits", "Debits do not equal credits"],
  bank_line_exists: ["The bank line exists", "No such bank line"],
  cash_out: ["No cash leaves", "Takes money out of cash"],
  duplicate_invoice: ["Not a duplicate bill", "May be a duplicate bill"],
  fx_within_tolerance: ["Exchange difference is small", "Exchange difference is large"],
  intercompany_pair: ["The other company shows the matching line", "No matching line in the other company"],
  invoice_exists: ["The invoice exists", "No such invoice"],
  invoices_valid: ["The invoices can be settled", "The invoices cannot be settled"],
  known_bank_account: ["Pays the account on record", "Pays an account that is not on record"],
  lookalike_domain: ["Sender domain does not imitate another", "Sender domain imitates another"],
  manual_journal: ["Not a hand-written journal", "Hand-written journal"],
  no_payable_settlement: ["Does not clear a bill without paying it", "Would clear a bill without paying it"],
  not_already_paid: ["Not already paid", "Already paid"],
  not_already_reconciled: ["Not already booked", "Already booked"],
  only_one_candidate: ["Only one line could be the other side", "More than one line could be the other side"],
  payout_ties: ["Payout breakdown adds up", "Payout breakdown does not add up"],
  purchase_order_match: ["Matches its purchase order", "Does not match a purchase order"],
  reference_in_memo: ["Memo names the reference", "Memo does not name the reference"],
  shape_valid: ["The request is complete", "The request is incomplete"],
  split_bills: ["This week's bills are under the automatic limit", "This week's bills together are over the automatic limit"],
  sweep_within_forecast: ["Leaves enough cash for the forecast", "Leaves too little cash for the forecast"],
  valid_accounts: ["The accounts are valid", "An account is not valid"],
  vendor_whitelisted: ["Vendor is on the approved list", "Vendor is not on the approved list"],
  counterparty_matches: ["Counterparty matches the vendor", "Counterparty is not the vendor"],
};

export const ruleName = (rule: string, passed: boolean) => RULES[rule]?.[passed ? 0 : 1] ?? rule.replace(/_/g, " ");

/** The gate writes amounts in minor units. Read as they are, they look a hundred times too large. */
export const readable = (detail: string) =>
  detail.replace(/(-?\d+) (USD|EUR|GBP)( cents)?/g, (all, cents, currency) =>
    Number.isSafeInteger(Number(cents)) ? formatMoney(Number(cents), currency) : all);

export const KIND = { payment: "Payment", journal_entry: "Journal entry", reconcile: "Booking a bank line" };
