/**
 * AskMorTrack.jsx
 * Floating chat assistant. Ask questions about your own transactions in plain
 * language ("How much did I spend on food last month?"). The backend answers
 * with an LLM that can only call read-only, user-scoped tools, and every answer
 * shows which tools it used so you can see where the numbers came from.
 */

import { useEffect, useRef, useState } from "react";
import { askAssistant, getAssistantStatus } from "../api/ai.js";

const SUGGESTIONS = [
  "How much did I spend this month?",
  "What are my top 3 expense categories since September?",
  "Compare my food spending over the last 6 months",
  "Find that birthday gift I bought",
];

const TOOL_LABELS = {
  get_summary: "summary",
  breakdown_by_category: "category breakdown",
  monthly_trend: "monthly trend",
  find_transactions: "transaction search",
  semantic_search: "semantic search",
  list_categories: "your categories",
};

const SparkIcon = () => (
  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
       strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z" />
    <path d="M19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9z" />
  </svg>
);

/** Render **bold** as <strong>; everything else stays plain text (React escapes it). */
function renderBold(text) {
  // split() with a capture group puts the bold parts at odd indexes
  return String(text ?? "")
    .split(/\*\*(.+?)\*\*/g)
    .map((part, i) => (i % 2 ? <strong key={i}>{part}</strong> : part));
}

export default function AskMorTrack() {
  const [open, setOpen] = useState(false);
  const [messages, setMessages] = useState([]); // { role, content, tools? , error? }
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [enabled, setEnabled] = useState(null); // null = unknown
  const listRef = useRef(null);
  const inputRef = useRef(null);

  useEffect(() => {
    if (!open || enabled !== null) return;
    getAssistantStatus()
      .then((s) => setEnabled(Boolean(s?.enabled)))
      .catch(() => setEnabled(false));
  }, [open, enabled]);

  useEffect(() => {
    if (open) inputRef.current?.focus();
  }, [open]);

  useEffect(() => {
    listRef.current?.scrollTo({ top: listRef.current.scrollHeight, behavior: "smooth" });
  }, [messages, loading]);

  useEffect(() => {
    const onKey = (e) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  async function send(text) {
    const question = text.trim();
    if (!question || loading) return;
    const next = [...messages, { role: "user", content: question }];
    setMessages(next);
    setInput("");
    setLoading(true);
    try {
      const history = next
        .filter((m) => !m.error)
        .map(({ role, content }) => ({ role, content }));
      const res = await askAssistant(history);
      setMessages((m) => [...m, { role: "assistant", content: res.answer, tools: res.tools_used }]);
    } catch (err) {
      setMessages((m) => [...m, { role: "assistant", content: err.message, error: true }]);
    } finally {
      setLoading(false);
    }
  }

  return (
    <>
      <button
        type="button"
        className={`ask-fab ${open ? "ask-fab--open" : ""}`}
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-controls="ask-panel"
      >
        <SparkIcon />
        <span>{open ? "Close" : "Ask MorTrack"}</span>
      </button>

      {open && (
        <section id="ask-panel" className="ask-panel" role="dialog" aria-label="Ask MorTrack assistant">
          <header className="ask-panel__header">
            <div>
              <strong>Ask MorTrack</strong>
              <span className="ask-panel__sub">Answers come only from your own transactions</span>
            </div>
            {messages.length > 0 && (
              <button type="button" className="ask-panel__clear" onClick={() => setMessages([])}>
                New chat
              </button>
            )}
          </header>

          <div className="ask-panel__messages" ref={listRef} aria-live="polite">
            {enabled === false && (
              <p className="ask-panel__notice">
                The assistant isn't configured on the server yet (missing LLM_API_KEY).
              </p>
            )}

            {messages.length === 0 && enabled !== false && (
              <div className="ask-panel__empty">
                <p>Ask anything about your spending and income.</p>
                <div className="ask-panel__suggestions">
                  {SUGGESTIONS.map((s) => (
                    <button key={s} type="button" className="ask-chip" onClick={() => send(s)}>
                      {s}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {messages.map((m, i) => (
              <div key={i} className={`ask-msg ask-msg--${m.role} ${m.error ? "ask-msg--error" : ""}`}>
                <div className="ask-msg__bubble">
                  {m.role === "assistant" ? renderBold(m.content) : m.content}
                </div>
                {m.tools?.length > 0 && (
                  <div className="ask-msg__tools" title={JSON.stringify(m.tools, null, 2)}>
                    Used: {[...new Set(m.tools.map((t) => TOOL_LABELS[t.tool] || t.tool))].join(", ")}
                  </div>
                )}
              </div>
            ))}

            {loading && (
              <div className="ask-msg ask-msg--assistant">
                <div className="ask-msg__bubble ask-typing" aria-label="Thinking">
                  <span /><span /><span />
                </div>
              </div>
            )}
          </div>

          <form
            className="ask-panel__form"
            onSubmit={(e) => {
              e.preventDefault();
              send(input);
            }}
          >
            <input
              ref={inputRef}
              className="ask-panel__input"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="e.g. How much on coffee in November?"
              maxLength={1000}
              disabled={loading || enabled === false}
              aria-label="Your question"
            />
            <button
              type="submit"
              className="btn btn--primary ask-panel__send"
              disabled={loading || !input.trim() || enabled === false}
            >
              Send
            </button>
          </form>
        </section>
      )}
    </>
  );
}
