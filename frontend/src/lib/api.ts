const API_BASE = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000";

/** One entry of FastAPI's list of validation errors. */
interface ValidationProblem {
  /** Where the value is, ending with the field's name: ["body", "phone_number"]. */
  loc?: unknown[];
  msg?: string;
}

// Messages raised by the server's own checks arrive with this in front.
const problemText = (problem: ValidationProblem) =>
  String(problem.msg ?? "").replace(/^Value error, /, "");

/** FastAPI returns a string for HTTPException and a list for validation errors. */
function readError(body: unknown): string {
  const detail = (body as { detail?: unknown })?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return (detail as ValidationProblem[]).map(problemText).filter(Boolean).join(" ");
  }
  return "Something went wrong. Please try again.";
}

/** For validation errors: what is wrong with each field, by the field's name. */
function readFieldErrors(body: unknown): Record<string, string> {
  const detail = (body as { detail?: unknown })?.detail;
  const fields: Record<string, string> = {};
  if (!Array.isArray(detail)) return fields;
  for (const problem of detail as ValidationProblem[]) {
    const field = problem.loc?.[problem.loc.length - 1];
    const text = problemText(problem);
    if (typeof field === "string" && text && !(field in fields)) fields[field] = text;
  }
  return fields;
}

/** Fired when the session can't be renewed, so the app can drop the signed-in user. */
export const SESSION_EXPIRED_EVENT = "auth:session-expired";

// Endpoints whose 401 means "bad credentials" rather than "access token expired".
const NO_REFRESH = new Set(["/auth/login", "/auth/register", "/auth/refresh", "/auth/logout"]);

type RefreshResult = "renewed" | "expired" | "unavailable";

let refreshing: Promise<RefreshResult> | null = null;

/** Renews the access token. Concurrent callers share one request, since each refresh rotates the token. */
function refreshSession(): Promise<RefreshResult> {
  if (!refreshing) {
    refreshing = fetch(`${API_BASE}/api/v1/auth/refresh`, { method: "POST", credentials: "include" })
      .then((response): RefreshResult => {
        if (response.ok) return "renewed";
        // Only a 401 means the session is over; a 429 or 5xx may work again in a moment.
        return response.status === 401 ? "expired" : "unavailable";
      })
      .catch((): RefreshResult => "unavailable")
      .finally(() => {
        refreshing = null;
      });
  }
  return refreshing;
}

/** A failed API call. `status` lets callers treat some failures differently, such as a 403. */
export class ApiError extends Error {
  readonly status: number;
  /** For a value the server did not accept: the message for each field, by the field's name. */
  readonly fields: Readonly<Record<string, string>>;

  constructor(message: string, status: number, fields: Record<string, string> = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.fields = fields;
  }
}

/** What to tell the user about a failed call: the server's own message when there is one. */
export function errorMessage(
  error: unknown,
  fallback = "Something went wrong. Please try again.",
): string {
  // fetch() fails with a TypeError when the server cannot be reached.
  if (error instanceof TypeError) {
    return "Could not reach the server. Check your connection and try again.";
  }
  return error instanceof Error ? error.message : fallback;
}

/** Sends a request, renews the session once on a 401, and throws for any failed response. */
async function sendRequest(path: string, options: RequestInit = {}): Promise<Response> {
  const send = () =>
    fetch(`${API_BASE}/api/v1${path}`, {
      ...options,
      // The session lives in httpOnly cookies, so they must be sent with every request.
      credentials: "include",
      headers: { "Content-Type": "application/json", ...options.headers },
    });

  let response = await send();
  if (response.status === 401 && !NO_REFRESH.has(path)) {
    const result = await refreshSession();
    if (result === "renewed") {
      response = await send();
    } else if (result === "expired") {
      window.dispatchEvent(new Event(SESSION_EXPIRED_EVENT));
    }
  }

  if (response.status === 429) {
    throw new ApiError("Too many attempts. Please wait a minute and try again.", 429);
  }
  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null);
    throw new ApiError(readError(body), response.status, readFieldErrors(body));
  }
  return response;
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await sendRequest(path, options);
  return response.json() as Promise<T>;
}

/**
 * POSTs JSON and returns the response unread, for endpoints that answer with a stream.
 * A failed request throws the same errors as the `api` methods.
 */
export function postForStream(path: string, body: unknown, signal: AbortSignal): Promise<Response> {
  return sendRequest(path, { method: "POST", body: JSON.stringify(body), signal });
}

export const api = {
  get: <T>(path: string) => request<T>(path),
  post: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: "POST", body: JSON.stringify(body ?? {}) }),
  put: <T>(path: string, body: unknown) =>
    request<T>(path, { method: "PUT", body: JSON.stringify(body) }),
  delete: <T>(path: string) => request<T>(path, { method: "DELETE" }),
  /** POSTs a file as the whole body of the request, not as a form. */
  upload: <T>(path: string, file: Blob, contentType: string) =>
    request<T>(path, { method: "POST", body: file, headers: { "Content-Type": contentType } }),
};
