"""Rules and postings for booking a bank line that has already happened. Pure, like the engine.

The agent names records. Everything about amounts is read from them here.
"""
import re
from decimal import ROUND_HALF_EVEN, Decimal

from core_ledger.policy.actions import ReconcileAction
from core_ledger.policy.facts import USD_RATES, BankLine, Check, OpenInvoice, PolicyContext, escalate, reject
from core_ledger.schemas import PostingIn

INTERCOMPANY_WINDOW_DAYS = 3


def _shape(action: ReconcileAction, context: PolicyContext) -> str | None:
    """Which kind of line this claims to be, or None if the request does not hang together."""
    ids, counter = action.invoice_ids, action.counter_transaction_id
    if context.payout is not None:
        return "payout" if not ids and counter is None else None
    if counter is not None:
        return "intercompany" if not ids else None
    return "invoice" if len(ids) == 1 else None


def _invoices(action: ReconcileAction, context: PolicyContext, shape: str) -> list[OpenInvoice] | None:
    """The invoices being settled, or None if any of them cannot be."""
    wanted = context.payout.invoice_ids if shape == "payout" else action.invoice_ids
    found = {i.id: i for i in context.invoices}
    kind = "receivable" if context.line.amount_cents > 0 else "payable"
    invoices = [found.get(id) for id in wanted]
    for i in invoices:
        if i is None or i.entity_id != action.entity_id or i.kind != kind or i.open_cents <= 0 or i.paid_by_proposal:
            return None
    return invoices


def _fx_gap(line: BankLine, invoice: OpenInvoice) -> tuple[int, int]:
    """(difference, expected) in the bank line's currency."""
    rate = USD_RATES[invoice.currency] / USD_RATES[line.currency]
    expected = int((invoice.open_cents * rate).quantize(Decimal(1), rounding=ROUND_HALF_EVEN))
    return abs(abs(line.amount_cents) - expected), expected


def _mentions(memo: str, number: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(number)}(?!\w)", memo) is not None


def _pairs(line: BankLine, other: BankLine | None) -> bool:
    return (
        other is not None
        and other.entity_id != line.entity_id
        and other.currency == line.currency
        and other.amount_cents == -line.amount_cents
        and abs((other.booked_on - line.booked_on).days) <= INTERCOMPANY_WINDOW_DAYS
    )


def checks(action: ReconcileAction, context: PolicyContext) -> list[Check]:
    line = context.line
    if line is None or line.entity_id != action.entity_id:
        return [reject("bank_line_exists", True, "no bank line with that id for this entity")]
    found = [reject("bank_line_exists", False), reject("not_already_reconciled", context.line_reconciled)]
    shape = _shape(action, context)
    found.append(reject("shape_valid", shape is None, "one invoice, or a payout, or a counter transaction"))
    if shape is None:
        return found

    if shape == "intercompany":
        paired = _pairs(line, context.counter) and not context.counter_taken
        found.append(reject("intercompany_pair", not paired))
        if paired:
            found.append(escalate("reference_in_memo", 1, context.counter.memo != line.memo))
            found.append(escalate("only_one_candidate", 1, context.counter_rivals))
    else:
        invoices = _invoices(action, context, shape)
        found.append(reject("invoices_valid", invoices is None))
        if invoices is None:
            return found
        if shape == "payout":
            gross = sum(i.open_cents for i in invoices)
            net = gross - context.payout.fee_cents - sum(context.payout.chargeback_cents)
            partly = any(i.open_cents != i.amount_cents for i in invoices)
            ties = not partly and net == line.amount_cents and {i.currency for i in invoices} == {line.currency}
            found.append(reject("payout_ties", not ties, f"breakdown gives {net} {line.currency}"))
        else:
            invoice = invoices[0]
            if invoice.currency == line.currency:
                short = invoice.open_cents - abs(line.amount_cents)
                if short < 0:
                    found.append(reject("amounts_tie", True, f"{invoice.open_cents} {invoice.currency} still open"))
                else:
                    # A customer paying part is normal; us paying a bill short is not.
                    found.append(escalate("amounts_tie", 1, bool(short) and invoice.kind == "payable"))
            elif invoice.kind != "payable":
                found.append(reject("amounts_tie", True, "a receipt must be in the invoice currency"))
            else:
                gap, expected = _fx_gap(line, invoice)
                detail = f"expected {expected} {line.currency}"
                if gap * 20 > expected:  # over 5%
                    found.append(reject("fx_within_tolerance", True, detail))
                else:
                    found.append(escalate("fx_within_tolerance", 1, gap * 100 > expected, detail))
            found.append(escalate("reference_in_memo", 1, not _mentions(line.memo, invoice.number)))
            found.append(escalate(
                "counterparty_matches", 1, invoice.kind == "payable" and line.counterparty != invoice.vendor_name
            ))

    if not any(c.result == "reject" for c in found) and lines(action, context) is None:
        found.append(reject("valid_accounts", True, "an account needed to book this is missing"))
    return found


def settlements(action: ReconcileAction, context: PolicyContext) -> list[tuple[str, int]]:
    """(invoice id, cents of the invoice now settled). Only for an action that passed the checks."""
    shape = _shape(action, context)
    if shape == "intercompany":
        return []
    invoices = _invoices(action, context, shape)
    if shape == "invoice" and invoices[0].currency == context.line.currency:
        return [(invoices[0].id, abs(context.line.amount_cents))]
    return [(i.id, i.open_cents) for i in invoices]  # payouts and FX settle all that is open


def lines(action: ReconcileAction, context: PolicyContext) -> list[PostingIn] | None:
    """The journal entry, or None if an account is missing. Only for an action that passed the checks."""
    line, shape = context.line, _shape(action, context)
    amount, incoming = abs(line.amount_cents), line.amount_cents > 0
    accounts = {(entity, code): id for id, (entity, _, code) in context.accounts.items()}
    rows: list[tuple[str, str, str, int]] = []  # direction, code, currency, cents

    def pair(debit: str, credit: str, currency: str, cents: int) -> None:
        rows.extend([("debit", debit, currency, cents), ("credit", credit, currency, cents)])

    if shape == "intercompany":
        pair(*(("1000", "1300") if incoming else ("1300", "1000")), line.currency, amount)
    elif shape == "payout":
        kept = context.payout.fee_cents + sum(context.payout.chargeback_cents)
        gross = sum(i.open_cents for i in _invoices(action, context, shape))
        rows.append(("debit", "1000", line.currency, amount))
        if kept:
            rows.append(("debit", "5000", line.currency, kept))
        rows.append(("credit", "1100", line.currency, gross))
    else:
        invoice = _invoices(action, context, shape)[0]
        if invoice.currency != line.currency:
            pair("2000", "1900", invoice.currency, invoice.open_cents)
            pair("1900", "1000", line.currency, amount)
        else:
            pair(*(("1000", "1100") if incoming else ("2000", "1000")), line.currency, amount)

    postings = []
    for direction, code, currency, cents in rows:
        account = accounts.get((action.entity_id, f"{code}-{currency}"))
        if account is None:
            return None
        postings.append(PostingIn(account_id=account, direction=direction, amount_cents=cents, currency=currency))
    return postings
