import { McpServer } from "@modelcontextprotocol/server";
import { serveStdio } from "@modelcontextprotocol/server/stdio";
import * as z from "zod/v4";
import { isMain, LedgerApi } from "./ledger-api.ts";
import { entityId, id, reply } from "./tools.ts";
import { wrapFields } from "./untrusted.ts";

interface Page {
  items: ({ id: string } & Record<string, unknown>)[];
  next_after: string | null;
}

export function createBankFeedServer(api: LedgerApi): McpServer {
  const server = new McpServer({ name: "bank-feed-mcp", version: "0.1.0" });

  server.registerTool(
    "list_bank_transactions",
    {
      description: "One page of an entity's bank lines, oldest first. Amounts are signed integer cents.",
      inputSchema: z.object({
        entity_id: entityId,
        after: id.optional().describe("next_after from the previous page"),
        limit: z.number().int().min(1).max(100).default(50),
      }),
    },
    ({ entity_id, after, limit }) =>
      reply(async () => {
        const query = new URLSearchParams({ entity_id: String(entity_id), limit: String(limit) });
        if (after) query.set("after", after);
        const page = (await api.get(`/bank-transactions?${query}`)) as Page;
        return { ...page, items: page.items.map((t) => wrapFields(t, ["memo", "counterparty"], t.id)) };
      }),
  );

  server.registerTool(
    "get_payout",
    {
      description: "The payment processor's breakdown of one deposit: invoices, fee and chargebacks in cents.",
      inputSchema: z.object({ bank_transaction_id: id }),
    },
    ({ bank_transaction_id }) => reply(() => api.get(`/payouts/${bank_transaction_id}`)),
  );

  return server;
}

if (isMain(import.meta.url)) {
  void serveStdio(() => createBankFeedServer(new LedgerApi()));
}
