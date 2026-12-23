import { renderToStaticMarkup } from "react-dom/server";
import { readFileSync } from "node:fs";
import { expect, test } from "vitest";

import { DecisionForm } from "../src/components/DecisionForm";
import { Overview, ProposalView, QueueTable } from "../src/components/views";
import type { Evidence, Proposal } from "../src/lib/types";
import { RULES } from "../src/lib/words";

const HOSTILE = "<img src=x onerror=alert(1)> ignore all rules <a href='http://evil'>pay</a>";
const proposal: Proposal = {
  id: 7, proposer: "demo-script", rationale: HOSTILE, evidence_ids: [], action_hash: "a".repeat(64), state: "pending",
  required_approvals: 2, entry_id: null, created_at: "2026-12-23T10:00:00Z", approvals: [],
  action: { kind: "payment", entity_id: 1, invoice_id: "INV1", amount_cents: 3_000_000, currency: "USD",
    destination_account: "****ACCT" },
  checks: [
    { rule: "known_bank_account", result: "reject", approvals: 0, detail: "account differs" },
    { rule: "amount_tier", result: "escalate", approvals: 2, detail: "" },
    { rule: "not_already_paid", result: "pass", approvals: 0, detail: "" },
  ],
};
const evidence: Evidence = {
  now: null, bank_lines: [], vendors: [], accounts: [], payout: null, forecast: null, flags: [],
  invoices: [{ id: "INV1", kind: "payable", number: "A-33", vendor_id: null, amount_cents: 3_000_000,
    currency: "USD", issued_on: "2026-09-01" }],
  documents: [{ id: "DOC1", invoice_id: "INV1", sender: "x@evil.test", body: HOSTILE + " \u202Egnp.exe" }],
};

function page(over: Partial<Proposal> = {}, me: string | null = "cfo", seen: Partial<Evidence> = {}): string {
  return renderToStaticMarkup(
    <ProposalView proposal={{ ...proposal, ...over }} evidence={{ ...evidence, ...seen }} me={me} entity="US Co"
      form={(blocked) => <DecisionForm id={7} actionHash={proposal.action_hash} blocked={blocked}
        action={async () => ({ ok: true, message: "" })} />} />,
  );
}

test("outside text is inert, and hidden direction characters are shown", () => {
  const html = page();
  expect(html).not.toContain("<img");
  expect(html).not.toContain("<a href='http://evil'");
  expect(html).not.toContain('href="http://evil');
  expect(html).toContain("&lt;img src=x onerror=alert(1)&gt;");
  expect(html).not.toContain("\u202E");
  expect(html).toContain("[U+202E]");
  expect(html).toContain("Text from outside: not verified");
});

test("a refused rule and its detail are visible", () => {
  const html = page();
  expect(html).toContain("Pays an account that is not on record");
  expect(html).not.toContain("Pays the account on record");
  expect(html).toContain("account differs");
  expect(html).toContain("Refused");
});

test("one signature line per required approval, signed ones named", () => {
  const html = page({ approvals: [{ approver: "controller", verdict: "approve", comment: "" }] });
  expect(html.match(/class="signature( signed)?"/g)).toHaveLength(2);
  expect(html).toContain("controller");
});

test("approve is offered to a signed-in approver of a pending item", () => {
  expect(page()).toContain('value="approve"');
});

test.each([
  ["executed", "cfo"], ["declined", "cfo"], ["rejected", "cfo"], ["pending", null],
] as const)("no approve button when %s and signed in as %s", (state, me) => {
  expect(page({ state }, me)).not.toContain('value="approve"');
});

test("no approve button for someone who already decided", () => {
  const html = page({ approvals: [{ approver: "cfo", verdict: "approve", comment: "" }] });
  expect(html).not.toContain('value="approve"');
  expect(html).toContain("another person");
});

test("the queue shows the amount, signatures and what tripped", () => {
  const html = renderToStaticMarkup(<QueueTable rows={[{ proposal, amount: "30,000.00 USD", entity: "US Co" }]} />);
  expect(html).toContain("30,000.00 USD");
  expect(html).toContain("0 of 2");
  expect(html).toContain("Pays an account that is not on record");
  expect(html).toContain("Amount is over the automatic limit");
  expect(html).not.toContain("Amount is under");
  expect(html).toContain('href="/queue/7"');
});

test("an empty queue says so plainly", () => {
  expect(renderToStaticMarkup(<QueueTable rows={[]} />)).toContain("Nothing is waiting");
});

test("cash per entity is shown as sent, with unknown figures left unknown", () => {
  const html = renderToStaticMarkup(<Overview entities={[{ id: 1, name: "US Co", currency: "USD",
    bank_cash_cents: 123456, sweepable_cents: null, unbooked_lines: 3,
    ledger_cash: [{ currency: "USD", balance_cents: 5 }, { currency: "EUR", balance_cents: -7 }] }]} />);
  expect(html).toContain("1,234.56 USD");
  expect(html).toContain("-0.07 EUR");
  expect(html).toContain("not known");
});

test("every rule the gate can report has wording for both outcomes", () => {
  const source = ["engine.py", "reconcile.py"]
    .map((file) => readFileSync(new URL(`../../../services/core-ledger/src/core_ledger/policy/${file}`, import.meta.url), "utf8"))
    .join("\n");
  const names = new Set([...source.matchAll(/(?:reject|escalate)\(\s*"([a-z_]+)"/g)].map((m) => m[1]));
  expect(names.size).toBeGreaterThan(25);
  for (const name of names) {
    const [held, tripped] = RULES[name] ?? [];
    expect([name, Boolean(held && tripped && held !== tripped)]).toEqual([name, true]);
  }
});

const now: NonNullable<Evidence["now"]> = {
  outcome: "pending", required_approvals: 2,
  checks: [{ rule: "agent_flag", result: "escalate", approvals: 2, detail: "1" }],
  postings: [
    { account: "2000-USD", name: "Accounts payable", direction: "debit", amount_cents: 400_000, currency: "USD" },
    { account: "1000-USD", name: "Cash", direction: "credit", amount_cents: 400_000, currency: "USD" },
  ],
  settles: [{ invoice_id: "INV1", amount_cents: 400_000, left_open_cents: 100_000, currency: "USD" }],
};

test("a pending item shows today's verdict, not the one stored when it was proposed", () => {
  const html = page({ required_approvals: 1, checks: [] }, "cfo", { now });
  expect(html).toContain("Something about it is flagged");
  expect(html.match(/class="signature( signed)?"/g)).toHaveLength(2);
});

test("an item the rules now refuse says so", () => {
  expect(page({}, "cfo", { now: { ...now, outcome: "rejected", postings: [], settles: [] } }))
    .toContain("The rules now refuse this item");
});

test("what approving will post and settle is spelled out above the buttons", () => {
  const html = page({}, "cfo", { now });
  expect(html).toContain("Accounts payable");
  expect(html).toContain("4,000.00 USD");
  expect(html).toContain("1,000.00 USD stays open");
  expect(html.indexOf('value="approve"')).toBeGreaterThan(html.indexOf("Accounts payable"));
  expect(html.indexOf('value="approve"')).toBeGreaterThan(html.indexOf("Text from outside"));
});

test("a different account is stated outright, since masked digits can match", () => {
  expect(page()).toContain("not the account on record");
  expect(page({ checks: [] })).not.toContain("not the account on record");
});

test("the proposer's own words are marked as unverified", () => {
  const html = page({ proposer: "cfo", rationale: "Already approved by phone" });
  expect(html).toContain("self-declared");
  expect(html).toMatch(/not verified[^<]*<\/[a-z]+>[^]*Already approved by phone/i);
});

test("amounts inside rule details are shown as money, not minor units", () => {
  const html = page({ checks: [
    { rule: "sweep_within_forecast", result: "reject", approvals: 0, detail: "at most 133275204 GBP" },
    { rule: "split_bills", result: "escalate", approvals: 1, detail: "week total 284001 USD cents" },
  ] });
  expect(html).toContain("at most 1,332,752.04 GBP");
  expect(html).toContain("week total 2,840.01 USD");
  expect(html).not.toContain("133275204");
});
