import { createServer, type Server } from "node:http";
import { afterEach, expect, test } from "vitest";

import { api, ApiError } from "../src/lib/api";
import { formatMoney } from "../src/lib/money";

let server: Server | undefined;
afterEach(() => {
  server?.close();
  server = undefined;
});

async function serve(status: number, body: string): Promise<void> {
  server = createServer((_request, response) => response.writeHead(status).end(body));
  await new Promise<void>((done) => server!.listen(0, "127.0.0.1", done));
  process.env.TESSERA_API_URL = `http://127.0.0.1:${(server.address() as { port: number }).port}`;
}

test("money is formatted from whole minor units", () => {
  expect(formatMoney(123456789, "USD")).toBe("1,234,567.89 USD");
  expect(formatMoney(-5, "EUR")).toBe("-0.05 EUR");
  expect(formatMoney(0, "GBP")).toBe("0.00 GBP");
});

test.each([1.5, Number.NaN, 2 ** 53])("money refuses %s", (cents) => {
  expect(() => formatMoney(cents, "USD")).toThrow();
});

test("an answer is returned as sent", async () => {
  await serve(200, '{"a":1}');
  expect(await api("/x")).toEqual({ a: 1 });
});

test("a refused connection is an error, never an empty result", async () => {
  process.env.TESSERA_API_URL = "http://127.0.0.1:9";
  await expect(api("/x")).rejects.toMatchObject({ status: 0 });
});

test.each([
  [500, "boom", "the ledger API answered 500"],
  [409, '{"detail":"NotPending: executed"}', "NotPending: executed"],
  [200, "not json", "the ledger API sent something unreadable"],
])("status %s becomes an ApiError", async (status, body, detail) => {
  await serve(status, body);
  const error = await api("/x").then(() => null, (e) => e);
  expect(error).toBeInstanceOf(ApiError);
  expect(error.detail).toBe(detail);
});
