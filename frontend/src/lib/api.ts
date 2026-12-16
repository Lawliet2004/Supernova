// Thin typed client for the Jarvis API.

const TOKEN_KEY = "jarvis.accessToken";

export function getToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) ?? "";
  } catch {
    return "";
  }
}

export function setToken(token: string): void {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* storage unavailable: token lives for this page only */
  }
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public problems?: { field: string; problem: string }[],
  ) {
    super(message);
  }
}

// ------------------------------------------------------------ auth plumbing
/** Supplies the bearer token for API calls. Firebase mode plugs in the signed-in user's ID
 * token (``forceRefresh`` asks Firebase for a fresh one), built-in accounts their session
 * token; token mode uses the saved token. */
export type TokenSource = (forceRefresh: boolean) => Promise<string | null>;

const sharedToken: TokenSource = async () => getToken() || null;
let tokenSource: TokenSource = sharedToken;
let refreshable = false;

export function setTokenSource(source: TokenSource | null): void {
  tokenSource = source ?? sharedToken;
  refreshable = source !== null;
}

/** Codes after which a retry cannot help: the session is over on the server. */
export const SESSION_ENDED = new Set(["token_revoked", "user_disabled", "account_not_found"]);
/** 403 codes that mean "signed in, but not allowed in yet". */
export const ACCESS_BLOCKED = new Set(["email_not_verified", "account_not_allowed"]);

type AuthFailureListener = (error: ApiError) => void;
const authListeners = new Set<AuthFailureListener>();

/** Called whenever the API refuses our credentials (401) or blocks the account (403). */
export function onAuthFailure(listener: AuthFailureListener): () => void {
  authListeners.add(listener);
  return () => authListeners.delete(listener);
}

async function headers(extra: Record<string, string> = {}, forceRefresh = false): Promise<Record<string, string>> {
  const h: Record<string, string> = { ...extra };
  const t = await tokenSource(forceRefresh);
  if (t) h.Authorization = `Bearer ${t}`;
  return h;
}

async function peekCode(res: Response): Promise<string> {
  try {
    const body = await res.clone().json();
    return String((body.detail ?? body).code ?? "");
  } catch {
    return "";
  }
}

/** fetch with credentials. A 401 with a refreshable token gets one retry with a freshly
 * minted ID token (covers expiry and clock skew); auth failures are broadcast. */
async function authedFetch(path: string, init: RequestInit, extra: Record<string, string> = {}): Promise<Response> {
  let res = await fetch(path, { ...init, headers: await headers(extra) });
  if (res.status === 401 && refreshable && !SESSION_ENDED.has(await peekCode(res))) {
    res = await fetch(path, { ...init, headers: await headers(extra, true) });
  }
  if (res.status === 401 || (res.status === 403 && ACCESS_BLOCKED.has(await peekCode(res)))) {
    const err = await toError(res.clone());
    authListeners.forEach((l) => l(err));
  }
  return res;
}

async function toError(res: Response): Promise<ApiError> {
  let code = `http_${res.status}`;
  let message = res.statusText || "Request failed";
  let problems;
  try {
    const body = await res.json();
    const d = body.detail ?? body.error ?? body;
    code = d.code ?? code;
    message = d.message ?? message;
    problems = d.problems ?? d.details;
  } catch {
    /* non-JSON error body */
  }
  return new ApiError(res.status, code, message, problems);
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await authedFetch(
    path,
    init,
    init.body && !(init.body instanceof FormData) ? { "Content-Type": "application/json" } : {},
  );
  if (!res.ok) throw await toError(res);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

// ---------------------------------------------------------------- types
export interface FirebaseWebConfig {
  apiKey: string;
  authDomain: string;
  projectId: string;
  appId?: string;
  messagingSenderId?: string;
}

export interface AuthConfig {
  provider: "none" | "token" | "firebase" | "local";
  firebase?: FirebaseWebConfig;
  methods?: ("google" | "password")[];
  require_verified_email?: boolean;
  can_revoke_sessions?: boolean;
  session_check_s?: number;
  /** Built-in accounts: whether the sign-in screen offers "Create an account". */
  signup_enabled?: boolean;
  password_min_length?: number;
}

export interface Me {
  uid: string;
  email: string | null;
  email_verified: boolean;
  name: string | null;
  picture: string | null;
  provider: string;
  usage_today: { tokens: number; token_budget: number };
}

export interface ClientConfig {
  auth_required: boolean;
  /** Missing on older servers: derive from auth_required. */
  auth?: AuthConfig;
  ai_configured: boolean;
  model: string;
  agent_engine: "langgraph" | "native";
  max_message_chars: number;
  tools: string[];
}

export interface ConversationSummary {
  id: string;
  title: string;
  updated_at: string;
}

export interface StoredMessage {
  id: number;
  role: "user" | "assistant" | "tool" | "error";
  content: string;
  tool: string | null;
  ok: boolean | null;
}

export interface ToolRunResult<T> {
  tool: string;
  ok: boolean;
  data: T | null;
  error: { code: string; message: string; details?: { field: string; problem: string }[] } | null;
}

export type ChatEvent =
  | { type: "meta"; data: { conversation_id: string; model: string; prompt_version: string } }
  | { type: "token"; data: { text: string } }
  | { type: "tool_start"; data: { id: string; name: string; arguments: unknown } }
  | {
      type: "tool_end";
      data: { id: string; name: string; ok: boolean; error?: { code: string; message: string } };
    }
  | { type: "done"; data: { usage: { input_tokens: number; output_tokens: number } } }
  | { type: "error"; data: { code: string; message: string; retryable: boolean } };

// ------------------------------------------------------------------ SSE
/** Incremental SSE parser: feed it decoded text chunks, it returns complete events. */
export function createSseParser(): (chunk: string) => ChatEvent[] {
  let buffer = "";
  return (chunk: string) => {
    buffer += chunk.replace(/\r\n/g, "\n");
    const out: ChatEvent[] = [];
    let idx: number;
    while ((idx = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      let type = "message";
      let data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) type = line.slice(6).trim();
        else if (line.startsWith("data:")) data += line.slice(5).trimStart();
      }
      if (!data) continue;
      try {
        out.push({ type, data: JSON.parse(data) } as ChatEvent);
      } catch {
        /* ignore malformed event */
      }
    }
    return out;
  };
}

export async function streamChat(
  body: { message: string; conversation_id?: string | null; voice?: boolean },
  onEvent: (e: ChatEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const res = await authedFetch(
    "/api/chat",
    { method: "POST", body: JSON.stringify(body), signal },
    { "Content-Type": "application/json" },
  );
  if (!res.ok || !res.body) throw await toError(res);
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  const parse = createSseParser();
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    for (const ev of parse(value)) onEvent(ev);
  }
}

/** GET a file (e.g. a calendar invite) with the session's credentials. */
export async function fetchBlob(path: string): Promise<Blob> {
  const res = await authedFetch(path, {});
  if (!res.ok) throw await toError(res);
  return res.blob();
}

export async function transcribe(audio: Blob): Promise<string> {
  const form = new FormData();
  form.append("audio", audio, "speech.webm");
  const res = await authedFetch("/api/voice/transcribe", { method: "POST", body: form });
  if (!res.ok) throw await toError(res);
  return ((await res.json()) as { text: string }).text;
}

export async function speak(text: string, signal: AbortSignal): Promise<Blob> {
  const res = await authedFetch(
    "/api/voice/speak",
    { method: "POST", body: JSON.stringify({ text }), signal },
    { "Content-Type": "application/json" },
  );
  if (!res.ok) throw await toError(res);
  return res.blob();
}

export function runTool<T>(name: string, args: Record<string, unknown>): Promise<ToolRunResult<T>> {
  return authedFetch(
    `/api/tools/${encodeURIComponent(name)}/run`,
    { method: "POST", body: JSON.stringify(args) },
    { "Content-Type": "application/json" },
  ).then(async (res) => {
    if (res.status === 401 || res.status === 404) throw await toError(res);
    return (await res.json()) as ToolRunResult<T>;
  });
}
