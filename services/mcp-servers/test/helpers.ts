import { Client, InMemoryTransport } from "@modelcontextprotocol/client";
import type { McpServer } from "@modelcontextprotocol/server";
import { LedgerApi } from "../src/ledger-api.ts";

export interface Call {
  url: string;
  method: string;
  body: unknown;
}

/** A ledger API whose fetch is scripted, recording what was sent. */
export function stubApi(reply: (call: Call) => Response | Promise<Response>) {
  const calls: Call[] = [];
  const api = new LedgerApi("http://ledger.test", async (input, init) => {
    const call = {
      url: String(input),
      method: init?.method ?? "GET",
      body: init?.body ? JSON.parse(String(init.body)) : undefined,
    };
    calls.push(call);
    return reply(call);
  });
  return { api, calls };
}

export async function connect(server: McpServer) {
  const [clientSide, serverSide] = InMemoryTransport.createLinkedPair();
  const client = new Client({ name: "test", version: "1.0.0" });
  await server.connect(serverSide);
  await client.connect(clientSide);
  return client;
}

export function textOf(result: unknown): string {
  return (result as { content: { text: string }[] }).content.map((c) => c.text).join("");
}
