import { createServer, type Server } from "node:http";
import { afterEach, expect, test } from "vitest";

import { decide } from "../src/lib/decide";
import { allowed } from "../src/lib/guard";
import { whoIs } from "../src/lib/session";

const HASH = "a".repeat(64);
let server: Server | undefined;
let seen: { auth?: string; body: string; url?: string }[] = [];

afterEach(() => {
  server?.close();
  server = undefined;
  seen = [];
});

async function serve(status: number, body: unknown): Promise<void> {
  server = createServer((request, response) => {
    let text = "";
    request.on("data", (chunk) => (text += chunk));
    request.on("end", () => {
      seen.push({ auth: request.headers.authorization, body: text, url: request.url });
      response.writeHead(status).end(JSON.stringify(body));
    });
  });
  await new Promise<void>((done) => server!.listen(0, "127.0.0.1", done));
  process.env.TESSERA_API_URL = `http://127.0.0.1:${(server.address() as { port: number }).port}`;
}

test("the decision carries the token and the hash that was shown", async () => {
  await serve(200, { state: "executed" });
  expect(await decide(7, "approve", HASH, "ok", "tok")).toEqual({ ok: true, message: "Approved and carried out." });
  expect(seen[0]).toEqual({
    auth: "Bearer tok", url: "/proposals/7/decisions",
    body: JSON.stringify({ verdict: "approve", action_hash: HASH, comment: "ok" }),
  });
});

test("a first approval of two says another person is needed", async () => {
  await serve(200, { state: "pending" });
  const result = await decide(7, "approve", HASH, "", "tok");
  expect(result.ok).toBe(true);
  expect(result.message).toContain("Another person");
});

test("an approval the rules then refuse is not reported as success", async () => {
  await serve(200, { state: "rejected" });
  expect((await decide(7, "approve", HASH, "", "tok")).ok).toBe(false);
});

test.each([
  [401, "a valid approver token is required", "sign in again"],
  [409, `HashMismatch: 7`, "changed"],
  [409, "NotPending: executed", "already been decided"],
  [409, "AlreadyDecided: cfo", "another person"],
  [500, "x", "may not have been recorded"],
])("a %s refusal is shown, never success", async (status, detail, words) => {
  await serve(status, { detail });
  const result = await decide(7, "approve", HASH, "", "tok");
  expect(result.ok).toBe(false);
  expect(result.message).toContain(words);
});

test("an id or token that is not what we issue sends nothing", async () => {
  await serve(200, { state: "executed" });
  expect((await decide(Number.NaN, "approve", HASH, "", "tok")).ok).toBe(false);
  expect((await decide(7, "approve", HASH, "", "bad\r\ntoken")).ok).toBe(false);
  expect(seen).toEqual([]);
});

test("whoIs names a good token and refuses others", async () => {
  await serve(200, { name: "cfo" });
  expect(await whoIs("tok")).toBe("cfo");
  server!.close();
  await serve(401, { detail: "no" });
  expect(await whoIs("tok")).toBeNull();
  expect(await whoIs("has space")).toBeNull();
});

test.each([
  ["GET", "127.0.0.1:3000", null, true],
  ["GET", "localhost:3000", null, true],
  ["POST", "127.0.0.1:3000", "http://127.0.0.1:3000", true],
  ["GET", "evil.example:3000", null, false],
  ["GET", null, null, false],
  ["POST", "127.0.0.1:3000", "http://evil.example", false],
  ["POST", "127.0.0.1:3000", null, false],
  ["POST", "127.0.0.1:3000", "http://localhost:3000", false],
  ["POST", "evil.example:3000", "http://evil.example:3000", false],
])("%s host=%s origin=%s allowed=%s", (method, host, origin, expected) => {
  expect(allowed(method, host, origin)).toBe(expected);
});
