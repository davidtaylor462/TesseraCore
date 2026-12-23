/** Calls the ledger API. Server side only: the browser never talks to the ledger. */
export class ApiError extends Error {
  readonly status: number; // 0 when the API could not be reached
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const base = process.env.TESSERA_API_URL ?? "http://127.0.0.1:8000";
  let response: Response;
  try {
    response = await fetch(base + path, { ...init, cache: "no-store", signal: AbortSignal.timeout(15_000) });
  } catch {
    throw new ApiError(0, "the ledger API cannot be reached");
  }
  const body: unknown = await response.json().catch(() => undefined);
  if (!response.ok) {
    const detail = (body as { detail?: unknown } | undefined)?.detail;
    throw new ApiError(
      response.status,
      typeof detail === "string" ? detail : `the ledger API answered ${response.status}`,
    );
  }
  if (body === undefined) throw new ApiError(response.status, "the ledger API sent something unreadable");
  return body as T;
}
