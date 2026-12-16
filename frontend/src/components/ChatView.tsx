import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  api,
  speak,
  streamChat,
  transcribe,
  type ChatEvent,
  type StoredMessage,
} from "../lib/api";
import { usePlayer, useRecorder } from "../lib/useVoice";

interface ToolChip {
  id: string;
  name: string;
  status: "running" | "ok" | "error";
  detail?: string;
}

export interface UiMessage {
  key: string;
  role: "user" | "assistant" | "error";
  text: string;
  tools: ToolChip[];
  streaming?: boolean;
}

const TOOL_LABELS: Record<string, string> = {
  cash_runway: "Cash runway",
  customer_economics: "Unit economics",
  revenue_forecast: "Revenue forecast",
  calculator: "Calculator",
  get_current_time: "Clock",
  get_weather: "Weather",
  wikipedia_summary: "Wikipedia",
  web_search: "Web search",
  break_even_analysis: "Break-even",
  loan_amortization: "Loan calculator",
  currency_convert: "Currency",
  meeting_planner: "Meeting planner",
  public_holidays: "Public holidays",
  email_security_check: "Email security",
  website_security_check: "Website security",
  npv_irr: "NPV / IRR",
  hiring_impact: "Hiring impact",
  saas_metrics: "SaaS metrics",
  pricing_optimizer: "Pricing optimizer",
  pipeline_forecast: "Pipeline forecast",
  funding_round: "Funding round",
  business_days: "Business days",
  invoice_builder: "Invoice",
  task_create: "Task added",
  task_list: "Tasks",
  task_complete: "Task completed",
};

const SUGGESTIONS = [
  "We have $420k in the bank, $38k monthly revenue and $71k monthly costs. What's our runway?",
  "What are this week's top headlines about AI regulation in the EU?",
  "Find a 45-minute slot tomorrow for Kolkata, Berlin and London.",
  "If I hire two engineers at $9k a month from March, how does our runway change?",
  "Remind me to send the Q4 board deck next Friday, high priority.",
  "भारत के बारे में संक्षेप में बताइए।",
];

let keySeq = 0;
const nextKey = () => `m${++keySeq}`;

export function fromStored(rows: StoredMessage[]): UiMessage[] {
  const out: UiMessage[] = [];
  let pendingTools: ToolChip[] = [];
  for (const r of rows) {
    if (r.role === "tool") {
      pendingTools.push({ id: String(r.id), name: r.tool ?? "tool", status: r.ok ? "ok" : "error" });
    } else if (r.role === "user") {
      out.push({ key: nextKey(), role: "user", text: r.content, tools: [] });
    } else if (r.role === "assistant") {
      out.push({ key: nextKey(), role: "assistant", text: r.content, tools: pendingTools });
      pendingTools = [];
    } else {
      out.push({ key: nextKey(), role: "error", text: "This reply was interrupted.", tools: pendingTools });
      pendingTools = [];
    }
  }
  return out;
}

interface Props {
  conversationId: string | null;
  onConversationChange: (id: string | null) => void;
  onActivity: () => void;
  onAuthError: () => void;
  maxChars: number;
  aiConfigured: boolean;
}

export function ChatView({
  conversationId,
  onConversationChange,
  onActivity,
  onAuthError,
  maxChars,
  aiConfigured,
}: Props) {
  const [messages, setMessages] = useState<UiMessage[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [speakReplies, setSpeakReplies] = useState<boolean>(() => {
    try {
      return localStorage.getItem("jarvis.speakReplies") !== "0";
    } catch {
      return true;
    }
  });
  const abortRef = useRef<AbortController | null>(null);
  const loadedRef = useRef<string | null>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const recorder = useRecorder();
  const { play: playAudio, cancel: cancelAudio, playing } = usePlayer();

  // Load history when switching conversations (but not for the one we just created).
  useEffect(() => {
    if (conversationId === loadedRef.current) return;
    loadedRef.current = conversationId;
    abortRef.current?.abort();
    cancelAudio();
    if (!conversationId) {
      setMessages([]);
      return;
    }
    api<{ messages: StoredMessage[] }>(`/api/conversations/${conversationId}`)
      .then((c) => setMessages(fromStored(c.messages)))
      .catch((e: unknown) => {
        if (e instanceof ApiError && e.status === 401) onAuthError();
        else setNotice("Could not load that conversation.");
      });
  }, [conversationId, onAuthError, cancelAudio]);

  useEffect(() => {
    listRef.current?.scrollTo?.({ top: listRef.current.scrollHeight, behavior: "smooth" });
  }, [messages]);

  useEffect(() => {
    try {
      localStorage.setItem("jarvis.speakReplies", speakReplies ? "1" : "0");
    } catch {
      /* ignore */
    }
  }, [speakReplies]);

  const patchLast = (fn: (m: UiMessage) => UiMessage) =>
    setMessages((ms) => (ms.length ? [...ms.slice(0, -1), fn(ms[ms.length - 1])] : ms));

  const send = useCallback(
    async (text: string, voice = false) => {
      const message = text.trim();
      if (!message || busy) return;
      cancelAudio();
      setNotice(null);
      setInput("");
      setBusy(true);
      const ctrl = new AbortController();
      abortRef.current = ctrl;
      setMessages((ms) => [
        ...ms,
        { key: nextKey(), role: "user", text: message, tools: [] },
        { key: nextKey(), role: "assistant", text: "", tools: [], streaming: true },
      ]);
      let reply = "";
      let failed = false;
      const onEvent = (ev: ChatEvent) => {
        switch (ev.type) {
          case "meta":
            if (ev.data.conversation_id !== conversationId) {
              loadedRef.current = ev.data.conversation_id;
              onConversationChange(ev.data.conversation_id);
            }
            break;
          case "token":
            reply += ev.data.text;
            patchLast((m) => ({ ...m, text: m.text + ev.data.text }));
            break;
          case "tool_start":
            patchLast((m) => ({
              ...m,
              tools: [...m.tools, { id: ev.data.id, name: ev.data.name, status: "running" }],
            }));
            break;
          case "tool_end":
            patchLast((m) => ({
              ...m,
              tools: m.tools.map((t) =>
                t.id === ev.data.id
                  ? { ...t, status: ev.data.ok ? "ok" : "error", detail: ev.data.error?.message }
                  : t,
              ),
            }));
            break;
          case "error":
            failed = true;
            patchLast((m) => ({ ...m, streaming: false }));
            setMessages((ms) => [
              ...ms,
              { key: nextKey(), role: "error", text: ev.data.message, tools: [] },
            ]);
            break;
          case "done":
            break;
        }
      };
      try {
        await streamChat({ message, conversation_id: conversationId, voice }, onEvent, ctrl.signal);
      } catch (e) {
        failed = true;
        if (ctrl.signal.aborted) {
          patchLast((m) => ({ ...m, text: m.text || "(stopped)" }));
        } else {
          if (e instanceof ApiError && e.status === 401) onAuthError();
          const msg = e instanceof ApiError ? e.message : "Connection lost. Check the server is running.";
          setMessages((ms) => [
            ...ms.filter((m) => !(m.streaming && !m.text)),
            { key: nextKey(), role: "error", text: msg, tools: [] },
          ]);
        }
      } finally {
        patchLast((m) => ({ ...m, streaming: false }));
        setBusy(false);
        abortRef.current = null;
        onActivity();
      }
      if (voice && speakReplies && reply && !failed && !ctrl.signal.aborted) {
        try {
          const audio = await speak(reply.slice(0, 4000), ctrl.signal);
          await playAudio(audio);
        } catch {
          setNotice("Could not play the spoken reply.");
        }
      }
    },
    [busy, conversationId, onActivity, onAuthError, onConversationChange, cancelAudio, playAudio, speakReplies],
  );

  const stopAll = () => {
    abortRef.current?.abort();
    cancelAudio();
  };

  const toggleMic = async () => {
    if (recorder.state === "recording") {
      const blob = await recorder.stop();
      if (!blob) return;
      setTranscribing(true);
      try {
        const text = await transcribe(blob);
        if (text) await send(text, true);
        else setNotice("I didn't catch that. Try again a little closer to the mic.");
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) onAuthError();
        setNotice(e instanceof ApiError ? e.message : "Transcription failed.");
      } finally {
        setTranscribing(false);
      }
    } else {
      stopAll(); // barge-in: talking interrupts whatever Jarvis is doing
      await recorder.start();
    }
  };

  const micLabel =
    recorder.state === "recording"
      ? "Stop recording and send"
      : recorder.state === "unsupported"
        ? "Voice input is not supported in this browser"
        : recorder.state === "denied"
          ? "Microphone permission denied"
          : "Speak to Jarvis";

  return (
    <section className="chat" aria-label="Assistant">
      <div className="chat-scroll" ref={listRef}>
        {messages.length === 0 ? (
          <div className="empty">
            <div className="empty-mark" aria-hidden="true" />
            <h1>How can I help today?</h1>
            <p className="muted">
              Ask in any language, by typing or with the microphone. Jarvis runs finance
              calculations, searches the web with sources, converts currencies, plans meetings
              across time zones and checks your domain's security.
            </p>
            {!aiConfigured && (
              <p className="banner warn" role="status">
                The server has no OpenAI API key yet. Add <code>OPENAI_API_KEY</code> to the{" "}
                <code>.env</code> file and restart the backend. The Finance tab works without it.
              </p>
            )}
            <div className="suggestions">
              {SUGGESTIONS.map((s) => (
                <button key={s} className="suggestion" onClick={() => void send(s)} disabled={busy}>
                  {s}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <ol className="messages">
            {messages.map((m) => (
              <li key={m.key} className={`msg ${m.role}`}>
                {m.tools.length > 0 && (
                  <ul className="tools" aria-label="Tools used">
                    {m.tools.map((t) => (
                      <li key={t.id} className={`chip ${t.status}`} title={t.detail}>
                        <span className="dot" aria-hidden="true" />
                        {TOOL_LABELS[t.name] ?? t.name}
                        <span className="sr-only">
                          {t.status === "running" ? " running" : t.status === "ok" ? " done" : " failed"}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
                {(m.text || m.role !== "assistant") && <div className="bubble">{m.text}</div>}
                {m.streaming && !m.text && m.tools.length === 0 && (
                  <div className="bubble typing" aria-label="Jarvis is thinking">
                    <span />
                    <span />
                    <span />
                  </div>
                )}
              </li>
            ))}
          </ol>
        )}
      </div>

      <div className="composer-wrap">
        {notice && (
          <p className="banner" role="status">
            {notice}
          </p>
        )}
        <form
          className="composer"
          onSubmit={(e) => {
            e.preventDefault();
            void send(input);
          }}
        >
          <button
            type="button"
            className={`icon-btn mic ${recorder.state}`}
            onClick={() => void toggleMic()}
            disabled={recorder.state === "unsupported" || transcribing}
            aria-pressed={recorder.state === "recording"}
            aria-label={micLabel}
            title={micLabel}
          >
            {transcribing ? <span className="spinner" aria-hidden="true" /> : <MicIcon />}
          </button>
          <label className="sr-only" htmlFor="chat-input">
            Message
          </label>
          <textarea
            id="chat-input"
            rows={1}
            value={input}
            maxLength={maxChars}
            placeholder={recorder.state === "recording" ? "Listening… click the mic to send" : "Message Jarvis"}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                void send(input);
              }
            }}
          />
          {busy || playing ? (
            <button type="button" className="btn" onClick={stopAll}>
              Stop
            </button>
          ) : (
            <button type="submit" className="btn primary" disabled={!input.trim()}>
              Send
            </button>
          )}
        </form>
        <div className="composer-foot">
          <label className="switch">
            <input
              type="checkbox"
              checked={speakReplies}
              onChange={(e) => setSpeakReplies(e.target.checked)}
            />
            Speak replies to voice messages
          </label>
          <span className="muted small">Jarvis can make mistakes. Check important numbers.</span>
        </div>
      </div>
    </section>
  );
}

function MicIcon() {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
      <rect x="9" y="3" width="6" height="12" rx="3" />
      <path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
    </svg>
  );
}
