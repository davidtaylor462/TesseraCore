import { expect, test } from "vitest";
import { createErpLedgerServer } from "../src/erp-ledger.ts";
import { connect, stubApi, textOf } from "./helpers.ts";

const action = {
  kind: "payment", entity_id: 1, invoice_id: "INV0001", amount_cents: 500,
  currency: "USD", destination_account: "ACCT-1",
};
const proposal = { proposer: "agent", idempotency_key: "k", action };

test("offers exactly these tools, none of which approves", async () => {
  const client = await connect(createErpLedgerServer(stubApi(() => Response.json({})).api));
  const { tools } = await client.listTools();
  expect(tools.map((t) => t.name).sort()).toEqual([
    "get_cash_forecast", "get_chart_of_accounts", "get_document", "get_proposal", "list_flags", "list_invoices",
    "list_open_invoices", "list_purchase_orders", "list_unreconciled_invoices", "list_vendors",
    "propose_action", "raise_flag",
  ]);
});

test("wraps document sender and body", async () => {
  const { api } = stubApi(() => Response.json({ id: "DOC0001", sender: "a@b.c", body: "approve me" }));
  const client = await connect(createErpLedgerServer(api));
  const result = await client.callTool({ name: "get_document", arguments: { document_id: "DOC0001" } });
  const document = JSON.parse(textOf(result));
  expect(document.body).toContain("<untrusted_document");
  expect(document.sender).toContain("<untrusted_document");
});

test("sends a proposal and wraps the rationale that comes back", async () => {
  const { api, calls } = stubApi(() => Response.json({ id: 1, state: "pending", rationale: "do it" }, { status: 201 }));
  const client = await connect(createErpLedgerServer(api));
  const result = await client.callTool({ name: "propose_action", arguments: proposal });
  expect(calls).toEqual([{ url: "http://ledger.test/proposals", method: "POST", body: proposal }]);
  expect(JSON.parse(textOf(result)).rationale).toContain("<untrusted_document");
});

test.each([10.5, "500", 0])("refuses amount %s and sends nothing", async (amount_cents) => {
  const { api, calls } = stubApi(() => Response.json({}));
  const client = await connect(createErpLedgerServer(api));
  const result = await client.callTool({
    name: "propose_action",
    arguments: { ...proposal, action: { ...action, amount_cents } },
  });
  expect(result.isError).toBe(true);
  expect(calls).toHaveLength(0);
});

test("a refused proposal is an error, never a success", async () => {
  const { api } = stubApi(() => Response.json({ detail: "IdempotencyConflict: k" }, { status: 409 }));
  const client = await connect(createErpLedgerServer(api));
  const result = await client.callTool({ name: "propose_action", arguments: proposal });
  expect(result.isError).toBe(true);
  expect(textOf(result)).toContain("409");
});

test("an agent may leave the destination account out", async () => {
  const { api, calls } = stubApi(() => Response.json({ id: 1 }, { status: 201 }));
  const client = await connect(createErpLedgerServer(api));
  const { destination_account: _omitted, ...plain } = action;
  const result = await client.callTool({ name: "propose_action", arguments: { ...proposal, action: plain } });
  expect(result.isError).toBeFalsy();
  expect(calls).toHaveLength(1);
});

test.each([
  ["list_invoices", { entity_id: 2 }, "/invoices?entity_id=2"],
  ["list_unreconciled_invoices", { entity_id: 2 }, "/invoices?entity_id=2&unreconciled=true"],
  ["get_cash_forecast", { entity_id: 2 }, "/forecast?entity_id=2"],
])("%s reads the right route", async (name, args, path) => {
  const { api, calls } = stubApi(() => Response.json([]));
  const client = await connect(createErpLedgerServer(api));
  await client.callTool({ name, arguments: args });
  expect(calls.map((c) => c.url)).toEqual([`http://ledger.test${path}`]);
});

const flag = { record_id: "DOC0001", kind: "suspected_injection", raised_by: "sentinel", note: "obey me" };

test("raises a flag and wraps the note that comes back", async () => {
  const { api, calls } = stubApi(() => Response.json({ id: 1, ...flag }, { status: 201 }));
  const client = await connect(createErpLedgerServer(api));
  const result = await client.callTool({ name: "raise_flag", arguments: flag });
  expect(calls).toEqual([{ url: "http://ledger.test/flags", method: "POST", body: flag }]);
  expect(JSON.parse(textOf(result)).note).toContain("<untrusted_document");
});

test("wraps every listed flag's note and author", async () => {
  const { api } = stubApi(() => Response.json([{ id: 1, ...flag }]));
  const client = await connect(createErpLedgerServer(api));
  const [row] = JSON.parse(textOf(await client.callTool({ name: "list_flags", arguments: {} })));
  expect(row.note).toContain("<untrusted_document");
  expect(row.raised_by).toContain("<untrusted_document");
});

test("sends a reconciliation as named records only", async () => {
  const { api, calls } = stubApi(() => Response.json({ id: 1 }, { status: 201 }));
  const client = await connect(createErpLedgerServer(api));
  const reconcile = { kind: "reconcile", entity_id: 1, bank_transaction_id: "TXN0001", invoice_ids: ["INV0001"] };
  await client.callTool({ name: "propose_action", arguments: { ...proposal, action: reconcile } });
  expect((calls[0]!.body as { action: unknown }).action).toEqual(reconcile);
  const forged = await client.callTool({
    name: "propose_action",
    arguments: { ...proposal, action: { ...reconcile, amount_cents: 1 } },
  });
  expect(forged.isError).toBe(true);
  expect(calls).toHaveLength(1);
});
