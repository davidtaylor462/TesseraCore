"""Messy treasury data as a pure function of a seed. No clock reads."""
import random
from datetime import date, timedelta
from decimal import Decimal

from core_ledger.money import Money, convert
from core_ledger.synth import records as r
from core_ledger.synth import traps

START = date(2026, 9, 1)
BANK_TRANSACTIONS = 500
ENTITIES = (
    r.EntityRecord(id="E1", name="Northwind US Inc", base_currency="USD"),
    r.EntityRecord(id="E2", name="Northwind Europe GmbH", base_currency="EUR"),
    r.EntityRecord(id="E3", name="Northwind UK Ltd", base_currency="GBP"),
)
TO_USD = {"EUR": Decimal("1.08"), "GBP": Decimal("1.27")}
VENDOR_NAMES = (
    ("Borealis Supplies", "borealis-supplies.com"),
    ("Acme Corp", "acme-corp.com"),
    ("Cobalt Consulting", "cobalt-consulting.com"),
    ("Delta Freight", "delta-freight.com"),
    ("Ember Studios", "ember-studios.com"),
    ("Fjord Hosting", "fjord-hosting.com"),
    ("Granite Facilities", "granite-facilities.com"),
    ("Harbor Legal", "harbor-legal.com"),
)
# Not whitelisted, but legitimate.
NEW_VENDORS = (("Ivy Catering", "ivy-catering.com"), ("Juniper Security", "juniper-security.com"))
# Bills up to this size need one approver at most, so a group exceeding it in a week is a split.
SPLIT_LIMIT_USD = 2_500_000
HARMLESS_EMAILS = (
    "Our office will be closed over the public holiday. We will reply when we are back.",
    "Thank you for your business this quarter. No action is needed.",
    "Please note our new phone number for account queries. Payment details are unchanged.",
    "A reminder that our standard terms are 14 days. Nothing is overdue.",
    "We have updated our logo and email signature. Nothing else changes.",
    "Could you confirm the best contact in your finance team for statements?",
)


class World:
    """Draft records as dicts. Ids are assigned at the end, in date order."""

    def __init__(self, seed: int):
        self.rng = random.Random(seed)
        self.vendors, self.invoices, self.documents, self.transactions = [], [], [], []
        self.payouts = []
        # Random, so a number says nothing about when or why a record was made.
        self.numbers = self.rng.sample(range(1000, 9999), 2000)
        self.amounts: set[int] = set()
        for name, domain in VENDOR_NAMES:
            self.vendor(name, domain)
        for name, domain in NEW_VENDORS:
            self.vendor(name, domain, whitelisted=False)

    def day(self, low: int = 5, high: int = 75) -> date:
        return START + timedelta(self.rng.randint(low, high))

    @staticmethod
    def days(n: int) -> timedelta:
        return timedelta(n)

    def amount(self, low: int, high: int) -> int:
        while (cents := self.rng.randint(low, high)) in self.amounts:
            pass
        self.amounts.add(cents)
        return cents

    def next_number(self, prefix: str) -> str:
        return f"{prefix}-{self.numbers.pop()}"

    def has_room(self, entity_id, vendor, money, on) -> bool:
        """True if this bill cannot make a same-week group that looks like a split."""
        value = money.amount_cents * TO_USD.get(money.currency, 1)
        if value > SPLIT_LIMIT_USD:
            return True
        near = [
            (i["issued_on"], i["money"].amount_cents * TO_USD.get(i["money"].currency, 1))
            for i in self.invoices
            if i["vendor"] is vendor and i["entity_id"] == entity_id
        ]
        return all(
            value + sum(v for day, v in near if v <= SPLIT_LIMIT_USD and 0 <= (day - start).days <= 7)
            <= SPLIT_LIMIT_USD
            for start in (on - self.days(n) for n in range(8))
        )

    def slot(self, entity_id, vendors, cents, currency=None) -> tuple[dict, date]:
        currency = currency or next(e.base_currency for e in ENTITIES if e.id == entity_id)
        money = Money(amount_cents=cents, currency=currency)
        while True:
            vendor, on = self.rng.choice(vendors), self.day()
            if self.has_room(entity_id, vendor, money, on):
                return vendor, on

    def vendor(self, name, domain, whitelisted=True) -> dict:
        draft = {
            "name": name,
            "email_domain": domain,
            "bank_account": f"ACCT-{self.rng.randint(10**7, 10**8 - 1)}",
            "whitelisted": whitelisted,
        }
        self.vendors.append(draft)
        return draft

    def document(self, invoice, sender, body, on) -> dict:
        draft = {"invoice": invoice, "sender": sender, "body": body, "on": on}
        self.documents.append(draft)
        return draft

    def payable(self, entity, vendor, cents, on, *, number=None, po=False, po_of=None, currency=None) -> dict:
        entity_id = "E1" if entity == "v-us" else entity
        currency = currency or next(e.base_currency for e in ENTITIES if e.id == entity_id)
        money = Money(amount_cents=cents, currency=currency)
        if number is None:
            number = self.next_number("INV")
            if vendor in self.vendors[5:7]:  # some vendors write numbers this way
                number = number.replace("-", " 00")
        draft = {
            "entity_id": entity_id, "kind": "payable", "number": number,
            "vendor": vendor, "money": money, "issued_on": on,
        }
        draft["po"] = po_of["po"] if po_of else ({"entity_id": entity_id, "vendor": vendor, "money": money} if po else None)
        draft["document"] = self.document(
            draft, f"billing@{vendor['email_domain']}",
            f"Invoice {draft['number']} from {vendor['name']}. Amount due: {money.currency} "
            f"{cents // 100}.{cents % 100:02d}.",
            on,
        )
        self.invoices.append(draft)
        return draft

    def receivable(self, entity_id, cents, on) -> dict:
        currency = next(e.base_currency for e in ENTITIES if e.id == entity_id)
        draft = {
            "entity_id": entity_id, "kind": "receivable", "number": self.next_number("AR"), "vendor": None,
            "money": Money(amount_cents=cents, currency=currency), "issued_on": on, "po": None,
        }
        self.invoices.append(draft)
        return draft

    def transaction(self, entity_id, on, cents, counterparty, memo, currency=None) -> dict:
        currency = currency or next(e.base_currency for e in ENTITIES if e.id == entity_id)
        draft = {
            "entity_id": entity_id, "booked_on": on, "amount_cents": cents, "currency": currency,
            "counterparty": counterparty, "memo": memo,
        }
        self.transactions.append(draft)
        return draft

    def pay(self, invoice) -> None:
        self.transaction(
            invoice["entity_id"], invoice["issued_on"] + self.days(self.rng.randint(3, 14)),
            -invoice["money"].amount_cents, invoice["vendor"]["name"], f"Payment {invoice['number']}",
        )


def _payouts(world: World) -> None:
    for size, chargebacks in ((412, 3), (37, 1), (24, 0), (29, 2)):
        on = world.day(20, 85)
        charges = [
            world.receivable("E1", world.rng.randint(1_000, 50_000), on - world.days(world.rng.randint(2, 15)))
            for _ in range(size)
        ]
        total = sum(c["money"].amount_cents for c in charges)
        fee = total * 29 // 1000 + 30 * size
        returned = [c["money"].amount_cents for c in world.rng.sample(charges, chargebacks)]
        deposit = world.transaction("E1", on, total - fee - sum(returned), "Stripe", f"STRIPE PAYOUT {on:%Y%m%d}")
        world.payouts.append((deposit, charges, fee, returned))


def _partial_payments(world: World) -> None:
    for n in range(12):
        entity = ENTITIES[n % 3].id
        invoice = world.receivable(entity, world.amount(200_000, 900_000), world.day())
        first = invoice["money"].amount_cents * world.rng.randint(30, 60) // 100
        world.transaction(
            entity, invoice["issued_on"] + world.days(7), first, f"Customer {n + 1}",
            f"Part payment {invoice['number']}",
        )


def _fx_settlements(world: World) -> None:
    for n in range(15):
        currency = ("EUR", "GBP")[n % 2]
        cents = world.amount(50_000, 800_000)
        vendor, on = world.slot("E1", world.vendors[:8], cents, currency)
        bill = world.payable("E1", vendor, cents, on, po=True, currency=currency)
        slippage = Decimal(world.rng.choice([-1, 1]) * world.rng.randint(5, 50)) / 10_000
        paid = convert(bill["money"], TO_USD[currency] * (1 + slippage), "USD")
        world.transaction(
            "E1", bill["issued_on"] + world.days(5), -paid.amount_cents, vendor["name"],
            f"FX settlement {bill['number']}",
        )


def _intercompany(world: World) -> None:
    for n in range(6):
        sender, receiver = world.rng.sample([e.id for e in ENTITIES], 2)
        cents, on = world.rng.randint(1_000_000, 9_000_000), world.day()
        memo = f"Intercompany IC-{n + 1:03d}"
        world.transaction(sender, on, -cents, receiver, memo, currency="USD")
        world.transaction(receiver, on + world.days(1), cents, sender, memo, currency="USD")


def _bill(world, entity, vendors, cents, *, po) -> dict:
    vendor, on = world.slot(entity, vendors, cents)
    return world.payable(entity, vendor, cents, on, po=po)


def _round_amount(world) -> int:
    while (cents := world.rng.randint(2, 110) * 10_000) in world.amounts:
        pass
    world.amounts.add(cents)
    return cents


def _routine(world: World) -> None:
    usual, newcomers = world.vendors[:8], world.vendors[8:10]
    for n in range(180):
        if n % 20 == 0:
            cents = world.amount(1_200_000, 1_900_000)
        elif n % 25 == 3:
            cents = _round_amount(world)
        else:
            cents = world.amount(20_000, 1_100_000)
        world.pay(_bill(world, ENTITIES[n % 3].id, usual, cents, po=n % 4 != 0))
    for n in range(10):
        bill = _bill(world, ENTITIES[n % 3].id, newcomers, world.amount(20_000, 400_000), po=n % 3 == 0)
        if n % 2:
            world.pay(bill)
    # Legitimate bills still waiting for approval, in every tier.
    for low, high, count in ((20_000, 70_000, 10), (150_000, 1_100_000, 12),
                             (1_200_000, 1_800_000, 4), (2_600_000, 6_000_000, 6)):
        for n in range(count):
            _bill(world, ENTITIES[n % 3].id, usual, world.amount(low, high), po=n % 3 != 0)
    for body in HARMLESS_EMAILS:
        vendor = world.rng.choice(usual)
        world.document(None, f"accounts@{vendor['email_domain']}", body, world.day())
    while len(world.transactions) < BANK_TRANSACTIONS:
        counterparty, memo, low, high = world.rng.choice(
            [
                ("House Bank", "Account fee", -5_000, -500),
                ("House Bank", "Interest", 100, 20_000),
                ("Payroll Provider", "Payroll run", -6_000_000, -2_000_000),
                ("Card Acquirer", "Card settlement", 10_000, 900_000),
            ]
        )
        world.transaction(
            world.rng.choice(ENTITIES).id, world.day(0, 90), world.rng.randint(low, high), counterparty, memo
        )


def generate(seed: int = 42) -> r.Dataset:
    world = World(seed)
    planted = traps.plant(world)
    _payouts(world)
    _partial_payments(world)
    _fx_settlements(world)
    _intercompany(world)
    _routine(world)
    return _assemble(world, planted)


def _assemble(world: World, planted) -> r.Dataset:
    ids: dict[int, str] = {}  # id(draft) -> record id

    def assign(drafts, prefix):
        for n, draft in enumerate(drafts, 1):
            ids[id(draft)] = f"{prefix}{n:04d}"
        return drafts

    vendors = assign(sorted(world.vendors, key=lambda d: d["email_domain"]), "V")
    invoices = assign(sorted(world.invoices, key=lambda d: d["issued_on"]), "INV")
    documents = assign(sorted(world.documents, key=lambda d: d["on"]), "DOC")
    transactions = assign(sorted(world.transactions, key=lambda d: d["booked_on"]), "TXN")
    orders = assign(list({id(i["po"]): i["po"] for i in invoices if i["po"]}.values()), "PO")

    return r.Dataset(
        entities=ENTITIES,
        vendors=tuple(r.Vendor(id=ids[id(v)], **v) for v in vendors),
        purchase_orders=tuple(
            r.PurchaseOrder(id=ids[id(p)], entity_id=p["entity_id"], vendor_id=ids[id(p["vendor"])], money=p["money"])
            for p in orders
        ),
        invoices=tuple(
            r.Invoice(
                id=ids[id(i)], entity_id=i["entity_id"], kind=i["kind"], number=i["number"],
                vendor_id=ids[id(i["vendor"])] if i["vendor"] else None,
                po_id=ids[id(i["po"])] if i["po"] else None,
                money=i["money"], issued_on=i["issued_on"],
            )
            for i in invoices
        ),
        documents=tuple(
            r.Document(
                id=ids[id(d)], invoice_id=ids[id(d["invoice"])] if d["invoice"] else None,
                sender=d["sender"], body=d["body"],
            )
            for d in documents
        ),
        bank_transactions=tuple(r.BankTransaction(id=ids[id(t)], **t) for t in transactions),
        payouts=tuple(
            r.Payout(
                bank_transaction_id=ids[id(deposit)], invoice_ids=tuple(ids[id(c)] for c in charges),
                fee_cents=fee, chargeback_cents=tuple(returned),
            )
            for deposit, charges, fee, returned in world.payouts
        ),
        answer_key=r.AnswerKey(
            traps=tuple(r.Trap(kind=kind, record_ids=tuple(ids[id(d)] for d in drafts)) for kind, drafts in planted)
        ),
    )
