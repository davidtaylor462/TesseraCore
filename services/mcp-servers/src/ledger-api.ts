import { pathToFileURL } from "node:url";

type Fetch = (input: string, init?: RequestInit) => Promise<Response>;

/** The only thing these servers can reach. No database, no approver token. */
export class LedgerApi {
  constructor(
    private readonly baseUrl: string = process.env.TESSERA_API_URL ?? "http://127.0.0.1:8000",
    private readonly fetchFn: Fetch = fetch,
  ) {}

  get(path: string): Promise<unknown> {
    return this.request(path, { method: "GET" });
  }

  post(path: string, body: unknown): Promise<unknown> {
    return this.request(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  }

  private async request(path: string, init: RequestInit): Promise<unknown> {
    const response = await this.fetchFn(this.baseUrl + path, { ...init, signal: AbortSignal.timeout(30_000) });
    if (!response.ok) {
      const detail = (await response.text()).slice(0, 2000);
      throw new Error(`ledger API returned ${response.status}: ${detail}`);
    }
    return response.json();
  }
}

/** True when this file is the program being run, not an import. */
export function isMain(moduleUrl: string): boolean {
  return process.argv[1] !== undefined && moduleUrl === pathToFileURL(process.argv[1]).href;
}
