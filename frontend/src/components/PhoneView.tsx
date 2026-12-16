import { useCallback, useEffect, useState } from "react";
import { ApiError, api } from "../lib/api";

export interface PhoneLine {
  configured: boolean;
  enabled: boolean;
  key_hint: string | null;
  allowed_callers: string[];
  last_refused: string | null;
  last_refused_at: string | null;
  last_call_at: string | null;
  key?: string;
}

/** The address the voice platform calls. Vapi appends /chat/completions itself. */
export function customLlmUrl(origin: string): string {
  return `${origin.replace(/\/+$/, "")}/phone/vapi`;
}

/** True when the voice platform could not reach this address (it needs public HTTPS). */
export function isPrivateOrigin(origin: string): boolean {
  try {
    const u = new URL(origin);
    if (u.protocol !== "https:") return true;
    return /^(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|\[::1\])/.test(u.hostname);
  } catch {
    return true;
  }
}

/** Light client-side clean-up; the server does the real E.164 check. */
export function tidyNumber(raw: string): string {
  let s = raw.replace(/[\s\-().]/g, "");
  if (s.startsWith("00")) s = "+" + s.slice(2);
  return s;
}

function when(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString() : "never";
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      className="btn"
      aria-label={label}
      onClick={() => {
        void navigator.clipboard?.writeText(text).then(() => {
          setCopied(true);
          setTimeout(() => setCopied(false), 2000);
        });
      }}
    >
      {copied ? "Copied" : "Copy"}
    </button>
  );
}

export function PhoneView({ onAuthError }: { onAuthError: () => void }) {
  const [line, setLine] = useState<PhoneLine | null>(null);
  const [newKey, setNewKey] = useState<string | null>(null);
  const [number, setNumber] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const origin = window.location.origin;
  const url = customLlmUrl(origin);

  const fail = useCallback(
    (e: unknown, fallback: string) => {
      if (e instanceof ApiError && e.status === 401) onAuthError();
      else setError(e instanceof ApiError ? e.message : fallback);
    },
    [onAuthError],
  );

  useEffect(() => {
    api<PhoneLine>("/api/phone")
      .then(setLine)
      .catch((e: unknown) => fail(e, "Could not load the phone line."));
  }, [fail]);

  const run = async (work: () => Promise<void>, fallback: string) => {
    setError(null);
    setBusy(true);
    try {
      await work();
    } catch (e) {
      fail(e, fallback);
    } finally {
      setBusy(false);
    }
  };

  const createKey = () =>
    run(async () => {
      if (line?.configured && !window.confirm("Replace the key? The old key stops working at once, so calls fail until you paste the new key into Vapi.")) return;
      const res = await api<PhoneLine>("/api/phone/key", { method: "POST" });
      setNewKey(res.key ?? null);
      setLine({ ...res, key: undefined });
    }, "Could not create a key.");

  const patch = (body: Partial<Pick<PhoneLine, "enabled" | "allowed_callers">>) =>
    run(async () => {
      setLine(await api<PhoneLine>("/api/phone", { method: "PATCH", body: JSON.stringify(body) }));
    }, "Could not save the change.");

  const addNumber = async (raw: string) => {
    const n = tidyNumber(raw);
    if (!n || !line) return;
    await patch({ allowed_callers: [...line.allowed_callers, n] });
    setNumber("");
  };

  const removeLine = () =>
    run(async () => {
      if (!window.confirm("Delete the phone line? Its key and allowed numbers are removed and calls stop working.")) return;
      await api("/api/phone", { method: "DELETE" });
      setNewKey(null);
      setLine(await api<PhoneLine>("/api/phone"));
    }, "Could not delete the line.");

  return (
    <section className="finance phone" aria-label="Phone line">
      <header className="page-head">
        <h1>Phone line</h1>
        <p className="muted">
          Call Jarvis from your phone's dialpad. A voice platform (Vapi) owns the phone number and turns speech into
          text and back; Jarvis does the thinking, with all its tools. Each call is saved as a conversation in the
          Assistant history.
        </p>
      </header>
      <div className="card-grid">
        {error && (
          <p className="banner warn" role="alert">
            {error}
          </p>
        )}

        <section className="card" aria-labelledby="phone-key-title">
          <header>
            <h2 id="phone-key-title">Line key</h2>
            <p className="small muted">The voice platform sends this key with every call, so Jarvis knows the call is for your account.</p>
          </header>
          {line === null ? (
            <span className="spinner" aria-label="Loading" />
          ) : !line.configured ? (
            <div>
              <button className="btn primary" disabled={busy} onClick={() => void createKey()}>
                Create line key
              </button>
            </div>
          ) : (
            <>
              <dl className="kv">
                <div>
                  <dt>Status</dt>
                  <dd>
                    <span className={`pill ${line.enabled ? "good" : "neutral"}`}>{line.enabled ? "On" : "Off"}</span>
                  </dd>
                </div>
                <div>
                  <dt>Key</dt>
                  <dd>
                    <code>jph_…{line.key_hint}</code>
                  </dd>
                </div>
                <div>
                  <dt>Last call</dt>
                  <dd>{when(line.last_call_at)}</dd>
                </div>
              </dl>
              <div className="phone-actions">
                <label className="switch">
                  <input
                    type="checkbox"
                    checked={line.enabled}
                    disabled={busy}
                    onChange={(e) => void patch({ enabled: e.target.checked })}
                  />
                  Answer calls
                </label>
                <button className="btn" disabled={busy} onClick={() => void createKey()}>
                  Replace key
                </button>
                <button className="btn" disabled={busy} onClick={() => void removeLine()}>
                  Delete line
                </button>
              </div>
            </>
          )}
          {newKey && (
            <div className="phone-secret" role="status">
              <p className="small">
                <strong>Copy this key now.</strong> It is shown only once; Jarvis keeps only a fingerprint of it.
              </p>
              <div className="phone-copy">
                <code className="copyable">{newKey}</code>
                <CopyButton text={newKey} label="Copy line key" />
              </div>
            </div>
          )}
        </section>

        {line?.configured && (
          <section className="card" aria-labelledby="phone-callers-title">
            <header>
              <h2 id="phone-callers-title">Allowed callers</h2>
              <p className="small muted">
                Jarvis answers only these numbers and politely hangs up on everyone else. Caller ID can be faked, so
                keep the line's number private and switch the line off when you don't need it.
              </p>
            </header>
            <form
              className="phone-add"
              onSubmit={(e) => {
                e.preventDefault();
                void addNumber(number);
              }}
            >
              <label className="sr-only" htmlFor="phone-number">
                Phone number in international format
              </label>
              <input
                id="phone-number"
                type="tel"
                inputMode="tel"
                autoComplete="tel"
                placeholder="+91 98765 43210"
                value={number}
                maxLength={40}
                onChange={(e) => setNumber(e.target.value)}
              />
              <button className="btn primary" disabled={busy || !number.trim()}>
                Allow
              </button>
            </form>
            {line.allowed_callers.length === 0 ? (
              <p className="small muted">No numbers yet, so every call is refused. Add your mobile number with its country code.</p>
            ) : (
              <ul className="task-list">
                {line.allowed_callers.map((n) => (
                  <li key={n} className="task">
                    <span className="task-title">
                      <code>{n}</code>
                    </span>
                    <button
                      className="icon-btn ghost"
                      aria-label={`Remove ${n}`}
                      disabled={busy}
                      onClick={() => void patch({ allowed_callers: line.allowed_callers.filter((c) => c !== n) })}
                    >
                      ×
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {line.last_refused && (
              <p className="banner small">
                {line.last_refused === "unknown" ? (
                  <>
                    A call was refused at {when(line.last_refused_at)} because the platform did not send the caller's
                    number. In Vapi, make sure call metadata is sent to the Custom LLM, and test with a real phone call:
                    the browser "Talk" button has no number.
                  </>
                ) : (
                  <>
                    Refused a call from <code>{line.last_refused}</code> at {when(line.last_refused_at)}.{" "}
                    {line.last_refused.startsWith("+") && (
                      <button className="link-btn" disabled={busy} onClick={() => void addNumber(line.last_refused ?? "")}>
                        Allow this number
                      </button>
                    )}
                  </>
                )}
              </p>
            )}
          </section>
        )}

        <section className="card" aria-labelledby="phone-setup-title">
          <header>
            <h2 id="phone-setup-title">Set up the number in Vapi</h2>
            <p className="small muted">One-time setup, about 10 minutes. Vapi charges per minute of calls; its first US number is free.</p>
          </header>
          {isPrivateOrigin(origin) && (
            <p className="banner warn">
              You opened Jarvis at <code>{origin}</code>, which Vapi can't reach: it needs a public HTTPS address. Deploy
              Jarvis, or run <code className="copyable">cloudflared tunnel --url http://localhost:8000</code> and open
              Jarvis from the <code>https://….trycloudflare.com</code> address it prints. Then come back to this page
              there, so the address below is right.
            </p>
          )}
          <ol className="phone-steps">
            <li>
              <strong>Paste the key.</strong> In the Vapi dashboard go to <em>Integrations → Custom LLM</em>, paste your
              line key as the API key and save.
            </li>
            <li>
              <strong>Create the assistant.</strong> Under <em>Assistants</em>, create one. In <em>Model</em> choose{" "}
              <em>Custom LLM</em>, type <code>jarvis</code> as the model name and paste this as the Custom LLM URL:
              <div className="phone-copy">
                <code className="copyable">{url}</code>
                <CopyButton text={url} label="Copy Custom LLM URL" />
              </div>
              Set the first message to <em>"Hi, this is Jarvis. How can I help?"</em>. If there is a request timeout
              setting, raise it to 60 seconds: some tools, like web research, take a while. Then publish.
            </li>
            <li>
              <strong>Get a number.</strong> Under <em>Phone Numbers</em>, choose <em>Create Phone Number → Free Vapi
              Number</em>, pick a US area code, and under <em>Inbound Settings</em> choose your Jarvis assistant. Save.
            </li>
            <li>
              <strong>Call it.</strong> Add your mobile number above, then dial the number from your phone. From outside
              the US this is an international call at your carrier's rates; a local number needs a number imported from
              another telephony provider.
            </li>
          </ol>
        </section>
      </div>
    </section>
  );
}
