import type { ReactNode } from "react";

import { formatMoney } from "../lib/money";
import type { Action, Check, Entity, Evidence, Now, Proposal } from "../lib/types";
import { KIND, plain, readable, ruleName } from "../lib/words";

const tripped = (checks: Check[]) => checks.filter((c) => c.result !== "pass");
const signed = (p: Proposal) => p.approvals.filter((a) => a.verdict === "approve");
const money = (cents: number | null, currency: string) =>
  cents === null ? "not known" : formatMoney(cents, currency);

export function Overview({ entities }: { entities: Entity[] }) {
  return (
    <table>
      <caption>Cash by company</caption>
      <thead>
        <tr>
          <th>Company</th><th className="num">In the bank</th><th className="num">Booked in the ledger</th>
          <th className="num">Free to invest</th><th className="num">Bank lines not booked</th>
        </tr>
      </thead>
      <tbody>
        {entities.map((e) => (
          <tr key={e.id}>
            <th scope="row">{plain(e.name)}</th>
            <td className="num">{money(e.bank_cash_cents, e.currency)}</td>
            <td className="num">
              {e.ledger_cash.map((c) => <div key={c.currency}>{formatMoney(c.balance_cents, c.currency)}</div>)}
            </td>
            <td className="num">{money(e.sweepable_cents, e.currency)}</td>
            <td className="num">{e.unbooked_lines}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export type Row = { proposal: Proposal; amount: string; entity: string };

export function QueueTable({ rows, caption = "Waiting for approval", empty = "Nothing is waiting for approval." }: {
  rows: Row[]; caption?: string; empty?: string;
}) {
  if (!rows.length) return <p>{empty}</p>;
  return (
    <table>
      <caption>{caption}</caption>
      <thead>
        <tr><th>Item</th><th>Company</th><th className="num">Amount</th><th>Signatures</th><th>Why it needs a look</th></tr>
      </thead>
      <tbody>
        {rows.map(({ proposal: p, amount, entity }) => (
          <tr key={p.id}>
            <th scope="row"><a href={`/queue/${p.id}`}>{KIND[p.action.kind]} {p.id}</a></th>
            <td>{plain(entity)}</td>
            <td className="num">{amount}</td>
            <td>
              {signed(p).length} of {p.required_approvals}
              {p.state !== "pending" && <span className={`state ${p.state}`}> {p.state}</span>}
            </td>
            <td>{tripped(p.checks).map((c) => ruleName(c.rule, false)).join(", ") || "Nothing tripped"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const RESULT = { pass: "Passed", escalate: "Needs approval", reject: "Refused" };

function Checks({ checks, title }: { checks: Check[]; title: string }) {
  const order = { reject: 0, escalate: 1, pass: 2 };
  return (
    <table>
      <caption>{title}</caption>
      <tbody>
        {[...checks].sort((a, b) => order[a.result] - order[b.result]).map((c) => (
          <tr key={c.rule} className={c.result}>
            <td className="result">{RESULT[c.result]}</td>
            <th scope="row">{ruleName(c.rule, c.result === "pass")}</th>
            <td>{plain(readable(c.detail))}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Effect({ now }: { now: Now }) {
  if (!now.postings.length) return null;
  return (
    <>
      <table>
        <caption>What approving will post</caption>
        <thead><tr><th>Account</th><th className="num">Debit</th><th className="num">Credit</th></tr></thead>
        <tbody>
          {now.postings.map((p, i) => (
            <tr key={i}>
              <th scope="row">{plain(p.name)} ({p.account})</th>
              <td className="num">{p.direction === "debit" && formatMoney(p.amount_cents, p.currency)}</td>
              <td className="num">{p.direction === "credit" && formatMoney(p.amount_cents, p.currency)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {now.settles.map((s) => (
        <p key={s.invoice_id}>
          Settles {formatMoney(s.amount_cents, s.currency)} of invoice {s.invoice_id}.{" "}
          {s.left_open_cents ? `${formatMoney(s.left_open_cents, s.currency)} stays open.` : "Nothing stays open."}
        </p>
      ))}
    </>
  );
}

function Signatures({ proposal, required }: { proposal: Proposal; required: number }) {
  const done = signed(proposal);
  const lines = Math.max(required, done.length);
  return (
    <div className="signatures">
      {Array.from({ length: lines }, (_, i) => (
        <div key={i} className={done[i] ? "signature signed" : "signature"}>
          <span className="name">{done[i]?.approver ?? "\u00a0"}</span>
          <span>{done[i] ? "approved" : "awaiting approval"}</span>
        </div>
      ))}
      {!lines && <p>No approval is needed.</p>}
    </div>
  );
}

function What({ action, evidence }: { action: Action; evidence: Evidence }) {
  if (action.kind === "payment")
    return (
      <dl>
        <dt>Pay</dt><dd className="big">{formatMoney(action.amount_cents, action.currency)}</dd>
        <dt>For invoice</dt><dd>{action.invoice_id}</dd>
        <dt>To account</dt><dd>{action.destination_account ?? "none on record"}</dd>
      </dl>
    );
  if (action.kind === "reconcile")
    return (
      <dl>
        {evidence.bank_lines.filter((l) => l.id === action.bank_transaction_id).map((l) => (
          <div key={l.id}><dt>Bank line {l.id}</dt><dd className="big">{formatMoney(l.amount_cents, l.currency)}</dd></div>
        ))}
        <dt>Against</dt>
        <dd>{action.invoice_ids.join(", ") || action.counter_transaction_id || "the payout breakdown"}</dd>
      </dl>
    );
  const name = new Map(evidence.accounts.map((a) => [a.id, a.name]));
  return (
    <table>
      <caption>{plain(action.description)}</caption>
      <thead><tr><th>Account</th><th className="num">Debit</th><th className="num">Credit</th></tr></thead>
      <tbody>
        {action.postings.map((p, i) => (
          <tr key={i}>
            <th scope="row">{plain(name.get(p.account_id) ?? `Unknown account ${p.account_id}`)}</th>
            <td className="num">{p.direction === "debit" && formatMoney(p.amount_cents, p.currency)}</td>
            <td className="num">{p.direction === "credit" && formatMoney(p.amount_cents, p.currency)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Outside({ title, text, note = "Text from outside: not verified" }: {
  title: string; text: string; note?: string;
}) {
  return (
    <figure className="outside">
      <figcaption>{title}. {note}</figcaption>
      <blockquote><bdi>{plain(text)}</bdi></blockquote>
    </figure>
  );
}

function EvidenceView({ evidence }: { evidence: Evidence }) {
  const { bank_lines, invoices, vendors, documents, payout, forecast } = evidence;
  const inLine = (cents: number) =>
    bank_lines[0] ? formatMoney(cents, bank_lines[0].currency) : `${cents} minor units`;
  return (
    <>
      <h2>Evidence</h2>
      {bank_lines.map((l) => (
        <Outside key={l.id} title={`Bank line ${l.id}${l.entity ? ` of ${plain(l.entity)}` : ""}, ${l.booked_on}, ${formatMoney(l.amount_cents, l.currency)}`}
          text={`${l.counterparty}\n${l.memo}`} />
      ))}
      {invoices.map((i) => (
        <p key={i.id}>
          Invoice {i.id}, number <bdi>{plain(i.number)}</bdi>, {i.kind}, {formatMoney(i.amount_cents, i.currency)},
          issued {i.issued_on}
        </p>
      ))}
      {vendors.map((v) => (
        <p key={v.id}>
          Vendor <bdi>{plain(v.name)}</bdi> (<bdi>{plain(v.email_domain)}</bdi>), account on record {v.bank_account},{" "}
          {v.whitelisted ? "on the approved list" : "not on the approved list"}
        </p>
      ))}
      {payout && (
        <p>
          Payout: fee {inLine(payout.fee_cents)}, chargebacks{" "}
          {payout.chargeback_cents.map(inLine).join(", ") || "none"}, covering {payout.invoice_ids.join(", ")}
        </p>
      )}
      {forecast && (
        <p>
          Today&rsquo;s forecast from {forecast.as_of}: {formatMoney(forecast.cash_cents, forecast.currency)} in the
          bank, {formatMoney(forecast.sweepable_cents, forecast.currency)} free to invest, lowest week{" "}
          {formatMoney(Math.min(...forecast.weeks), forecast.currency)}
        </p>
      )}
      {documents.map((d) => <Outside key={d.id} title={`Document ${d.id}`} text={`From: ${d.sender}\n\n${d.body}`} />)}
    </>
  );
}

export function ProposalView({ proposal, evidence, me, entity, form }: {
  proposal: Proposal; evidence: Evidence; me: string | null; entity: string;
  form: (blocked: string | null) => ReactNode;
}) {
  const blocked =
    proposal.state !== "pending" ? `This item is ${proposal.state}. There is nothing to decide.`
    : !me ? "Sign in to approve or decline."
    : proposal.approvals.some((a) => a.approver === me)
      ? "You have already decided. The next approval must come from another person."
      : null;
  const now = evidence.now;
  const checks = now?.checks ?? proposal.checks;
  const otherAccount = checks.some((c) => c.rule === "known_bank_account" && c.result !== "pass");
  return (
    <article>
      <h1>{KIND[proposal.action.kind]} {proposal.id}</h1>
      <p>{plain(entity)}. Proposed by {plain(proposal.proposer)} (self-declared).</p>
      {now?.outcome === "rejected" && (
        <p className="notice bad">The rules now refuse this item. Approving will not carry it out.</p>
      )}
      {otherAccount && (
        <p className="notice bad">
          This pays an account that is not the account on record for the vendor, even where the last digits match.
        </p>
      )}
      {evidence.flags.map((f) => (
        <p key={f.id} className="notice hold">
          {f.record_id} is flagged as {f.kind.replace(/_/g, " ")} by {plain(f.raised_by)}. <bdi>{plain(f.note)}</bdi>
        </p>
      ))}
      <What action={proposal.action} evidence={evidence} />
      {now && <Effect now={now} />}
      {proposal.rationale && (
        <Outside title="The proposer&rsquo;s own words" note="Not verified" text={proposal.rationale} />
      )}
      <Signatures proposal={proposal} required={now?.required_approvals ?? proposal.required_approvals} />
      {proposal.approvals.filter((a) => a.comment || a.verdict === "decline").map((a) => (
        <p key={a.approver}>{a.approver} {a.verdict === "approve" ? "approved" : "declined"}: {plain(a.comment)}</p>
      ))}
      <Checks checks={checks} title={now ? "Rules as they stand now" : "Rules as last judged"} />
      <EvidenceView evidence={evidence} />
      {form(blocked)}
    </article>
  );
}
