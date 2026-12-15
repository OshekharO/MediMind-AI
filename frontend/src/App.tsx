import { useEffect, useRef, useState, type ComponentType, type FormEvent } from "react";
import { API_CONFIG_ERROR, apiConfigured, fetchHealth, fetchPublicMedicine, fetchPublicMedicines, sendChatMessage } from "./api";
import MedicineDirectory from "./MedicineDirectory";
import type { ChatMessage } from "./types";

const DISCLAIMER =
  "MediMind AI provides general health information for education only. It is not a doctor and cannot diagnose, prescribe, or replace advice from a qualified clinician or pharmacist.";

const SUGGESTED_PROMPTS = [
  "What can you help me with?",
  "Tell me about medicine brands in India",
  "What dosage should I take?",
];

type BackendState = "checking" | "online" | "offline";
type IconProps = { className?: string };

function nowTime(): string {
  return new Date().toLocaleTimeString("en-IN", {
    hour: "numeric",
    minute: "2-digit",
  });
}

function newId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

/* Icon set: one consistent stroke weight, drawn for this product. */

function CrossIcon({ className }: IconProps) {
  return (
    <svg viewBox="0 0 24 24" className={className} fill="currentColor" aria-hidden="true">
      <path d="M9 2h6v7h7v6h-7v7H9v-7H2V9h7z" />
    </svg>
  );
}

function ShieldCheckIcon({ className }: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      className={className}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M12 3l7 2.5V11c0 4.6-3 7.7-7 9.5C8 18.7 5 15.6 5 11V5.5L12 3z" />
      <path d="M9 11.5l2 2 4-4.5" />
    </svg>
  );
}

function ChatIcon({ className }: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      className={className}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M21 11.5a8.38 8.38 0 01-.9 3.8 8.5 8.5 0 01-7.6 4.7 8.38 8.38 0 01-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 01-.9-3.8 8.5 8.5 0 014.7-7.6 8.38 8.38 0 013.8-.9h.5a8.48 8.48 0 018 8v.5z" />
    </svg>
  );
}

function BookIcon({ className }: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      className={className}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M2 3h6a4 4 0 014 4v14a3 3 0 00-3-3H2z" />
      <path d="M22 3h-6a4 4 0 00-4 4v14a3 3 0 013-3h7z" />
    </svg>
  );
}

function InfoIcon({ className }: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      className={className}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="9" />
      <path d="M12 11v5" />
      <circle cx="12" cy="8" r="1" fill="currentColor" stroke="none" />
    </svg>
  );
}

function AlertIcon({ className }: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      className={className}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M10.3 3.9L2.6 17a2 2 0 001.7 3h15.4a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z" />
      <path d="M12 9v4" />
      <circle cx="12" cy="17" r="0.5" fill="currentColor" stroke="none" />
    </svg>
  );
}

function TrashIcon({ className }: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      className={className}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M4 7h16" />
      <path d="M9 7V4h6v3" />
      <path d="M6 7l1 13a2 2 0 002 2h6a2 2 0 002-2l1-13" />
      <path d="M10 11v6M14 11v6" />
    </svg>
  );
}

function ArrowUpIcon({ className }: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      className={className}
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M12 19V5M5 12l7-7 7 7" />
    </svg>
  );
}

function ArrowRightIcon({ className }: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      className={className}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M4 12h15M13 6l6 6-6 6" />
    </svg>
  );
}

function CheckIcon({ className }: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      className={className}
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M4 12.5l5 5L20 6.5" />
    </svg>
  );
}

const FEATURES: { Icon: ComponentType<IconProps>; title: string; desc: string }[] = [
  {
    Icon: ChatIcon,
    title: "Ask in your own words",
    desc: "General questions about medicines and brands sold in India.",
  },
  {
    Icon: BookIcon,
    title: "Answers tied to verified sources",
    desc: "Replies come only from reviewed, published records. When none exist yet, MediMind says so instead of guessing.",
  },
  {
    Icon: ShieldCheckIcon,
    title: "Guardrails on every reply",
    desc: "Dosage and diagnosis requests are refused. Emergency symptoms are escalated to urgent help.",
  },
];

const SAFETY_PROMISES = [
  "Never diagnoses or prescribes",
  "Never gives dosage instructions",
  "Never invents medicine facts",
];

export default function App() {
  const [view, setView] = useState<"chat" | "directory">("chat");
  const [theme, setTheme] = useState<"light" | "dark">(() => {
    if (typeof window === "undefined") return "light";
    const saved = window.localStorage.getItem("medimind-theme");
    if (saved === "dark" || saved === "light") return saved;
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  });
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastFailed, setLastFailed] = useState<string | null>(null);
  const [backend, setBackend] = useState<BackendState>(apiConfigured ? "checking" : "offline");

  const endOfMessagesRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    const root = document.documentElement;
    if (theme === "dark") root.classList.add("dark");
    else root.classList.remove("dark");
    window.localStorage.setItem("medimind-theme", theme);
  }, [theme]);

  useEffect(() => {
    if (!apiConfigured) {
      // Production build without VITE_API_BASE_URL: do not probe a
      // same-origin URL that will never answer. Backend state starts
      // "offline" and the configuration banner below explains why.
      return;
    }
    let cancelled = false;
    fetchHealth()
      .then(() => {
        if (!cancelled) setBackend("online");
      })
      .catch(() => {
        if (!cancelled) setBackend("offline");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    endOfMessagesRef.current?.scrollIntoView({ behavior: reduced ? "auto" : "smooth" });
  }, [messages, loading]);

  async function handleFollowUp(medicineId: string, claimType: string) {
    if (loading) return;
    setLoading(true);
    try {
      const detail = await fetchPublicMedicine(medicineId);
      const claims = detail.claims.filter((c) => c.claim_type === claimType);
      let reply: string;
      if (claims.length === 0) {
        reply = `${detail.generic_name}: no published ${claimType.replace("_", " ")} information is available yet. MediMind only shows clinical information that has been independently verified and published.`;
      } else {
        reply = `${detail.generic_name} — ${claimType.replace("_", " ")}:\n\n` +
          claims.map((c) => `• ${c.claim_text}${c.source_reference ? ` (source: ${c.source_reference})` : ""}`).join("\n");
      }
      setMessages((prev) => [...prev, { id: newId(), role: "assistant", content: reply, time: nowTime() }]);
    } catch {
      setMessages((prev) => [...prev, { id: newId(), role: "assistant", content: "That medicine record could not be opened. Please try again.", time: nowTime() }]);
    } finally {
      setLoading(false);
    }
  }

  async function requestReply(text: string, appendUserMessage: boolean) {
    if (appendUserMessage) {
      setMessages((prev) => [
        ...prev,
        { id: newId(), role: "user", content: text, time: nowTime() },
      ]);
    }
    setError(null);
    setLoading(true);
    const assistantId = newId();
    // The directory lookup runs concurrently but must never block the chat
    // reply: the reply renders (and the typing indicator clears) as soon as
    // the chat responds; matching medicine cards attach when the lookup
    // settles. Against an unconfigured backend the lookup used to hold the
    // indicator for its full timeout even though the reply was ready.
    const medicinesPromise = fetchPublicMedicines({ q: text, limit: 5 }).catch(() => null);
    try {
      const response = await sendChatMessage(text, sessionId);
      setSessionId(response.session_id);
      setBackend("online");
      setLastFailed(null);
      setMessages((prev) => [
        ...prev,
        {
          id: assistantId,
          role: "assistant",
          content: response.reply,
          time: nowTime(),
          emergencyNotice: response.emergency_notice ?? undefined,
          medicines: undefined,
          generalEducational: response.is_general_educational ?? undefined,
          evidenceUnavailable: response.evidence_unavailable ?? undefined,
          citations: response.citations?.length ? response.citations : undefined,
        },
      ]);
      void medicinesPromise.then((medicinePage) => {
        const medicines = medicinePage?.items?.length ? medicinePage.items : undefined;
        if (!medicines) return;
        setMessages((prev) =>
          prev.map((m) => (m.id === assistantId ? { ...m, medicines } : m)),
        );
      });
    } catch (err) {
      setBackend("offline");
      setError(err instanceof Error ? err.message : "Something went wrong. Please try again.");
      setLastFailed(text);
    } finally {
      setLoading(false);
      inputRef.current?.focus();
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = input.trim();
    if (!text || loading) return;
    setInput("");
    void requestReply(text, true);
  }

  function handleSuggestedPrompt(prompt: string) {
    if (loading) return;
    setInput("");
    void requestReply(prompt, true);
  }

  function handleRetry() {
    if (!lastFailed || loading) return;
    void requestReply(lastFailed, false);
  }

  function handleClear() {
    if (messages.length === 0) return;
    if (!window.confirm("Clear the conversation? This cannot be undone.")) return;
    setMessages([]);
    setSessionId(null);
    setError(null);
    setLastFailed(null);
    setInput("");
    inputRef.current?.focus();
  }

  const backendLabel =
    backend === "online"
      ? "Online"
      : backend === "offline"
        ? "Offline"
        : "Connecting";

  const backendDotClass =
    backend === "online"
      ? "bg-emerald-400"
      : backend === "offline"
        ? "bg-red-400"
        : "bg-white/50";

  return (
    <div className="flex min-h-screen flex-col lg:h-dvh">
      <header className="bg-ink text-white shadow-lift">
        <div className="mx-auto flex w-full max-w-6xl flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 py-3.5 sm:px-6">
          <div className="flex items-center gap-3">
            <span className="grid h-11 w-11 place-items-center rounded-[14px] bg-brand-500 shadow-lift ring-1 ring-white/25">
              <CrossIcon className="h-6 w-6 text-white" />
            </span>
            <div>
              <p className="font-display text-lg leading-tight font-bold tracking-tight">
                MediMind AI
              </p>
              <p className="text-xs text-white/70">
                Health information assistant
              </p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <nav aria-label="MediMind views" className="flex items-center gap-2">
              <button
                type="button"
                aria-pressed={view === "chat"}
                onClick={() => setView("chat")}
                className={`min-h-11 rounded-full px-3.5 text-xs font-semibold transition ${
                  view === "chat"
                    ? "bg-white text-brand-950"
                    : "border border-white/20 bg-white/10 text-white hover:bg-white/20"
                }`}
              >
                Chat
              </button>
              <button
                type="button"
                aria-pressed={view === "directory"}
                onClick={() => setView("directory")}
                className={`min-h-11 rounded-full px-3.5 text-xs font-semibold transition ${
                  view === "directory"
                    ? "bg-white text-brand-950"
                    : "border border-white/20 bg-white/10 text-white hover:bg-white/20"
                }`}
              >
                <span className="sm:hidden">Directory</span>
                <span className="hidden sm:inline">Medicine directory</span>
              </button>
            </nav>
            <button
              type="button"
              aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
              onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
              className="grid min-h-11 min-w-11 place-items-center rounded-full border border-white/20 bg-white/10 text-white transition hover:bg-white/20"
            >
              {theme === "dark" ? "☀" : "☾"}
            </button>
            <p
              className="flex items-center gap-2 rounded-full border border-white/20 bg-white/10 px-3.5 py-1.5 text-xs font-semibold"
              role="status"
              aria-live="polite"
            >
              <span aria-hidden="true" className={`h-2 w-2 rounded-full ${backendDotClass}`} />
              {backendLabel}
            </p>
          </div>
        </div>
      </header>

      <main className="mx-auto grid w-full max-w-6xl flex-1 items-stretch gap-6 px-4 py-6 sm:px-6 lg:min-h-0 lg:grid-cols-[360px_minmax(0,1fr)] lg:grid-rows-[minmax(0,1fr)] lg:gap-8 lg:py-10">
        <aside aria-labelledby="scope-heading" className="order-2 flex h-full flex-col gap-6 lg:order-1 lg:min-h-0 lg:overflow-y-auto [&>*]:shrink-0">
          <section>
            <h1
              id="scope-heading"
              className="font-display text-[32px] leading-[1.15] font-bold tracking-tight text-balance text-ink"
            >
              Medicine questions, answered with care.
            </h1>
            <p className="mt-4 max-w-[42ch] text-[15px] leading-relaxed text-slate-600">
              MediMind explains medicines from reviewed sources, in plain
              language. Search the directory for identity-verified
              medicines, or ask a general question in chat. When no
              verified record exists, it says so instead of inventing
              facts.
            </p>
          </section>

          <section aria-labelledby="features-heading" className="flex-1">
            <h2 id="features-heading" className="font-display text-base font-bold text-ink">
              What MediMind does
            </h2>
            <ul className="mt-4 space-y-4">
              {FEATURES.map(({ Icon, title, desc }) => (
                <li key={title} className="flex gap-3.5">
                  <span className="grid h-10 w-10 shrink-0 place-items-center rounded-2xl bg-white text-brand-700 shadow-sm ring-1 ring-brand-100">
                    <Icon className="h-5 w-5" />
                  </span>
                  <div>
                    <p className="leading-snug font-bold text-slate-900">{title}</p>
                    <p className="mt-0.5 text-sm leading-relaxed text-slate-600">{desc}</p>
                  </div>
                </li>
              ))}
            </ul>
          </section>

          <section
            aria-labelledby="safety-heading"
            className="relative overflow-hidden rounded-[24px] bg-brand-900 p-6 text-white shadow-panel"
          >
            <CrossIcon
              className="absolute -right-8 -bottom-10 h-44 w-44 rotate-12 text-white/5"
            />
            <div className="relative">
              <div className="flex items-center gap-3">
                <span className="grid h-10 w-10 place-items-center rounded-2xl bg-white/10 ring-1 ring-white/20">
                  <ShieldCheckIcon className="h-5 w-5 text-brand-200" />
                </span>
                <h2 id="safety-heading" className="font-display text-lg font-bold">
                  Our safety promise
                </h2>
              </div>
              <p className="mt-3 text-sm leading-relaxed text-brand-100/90">
                {DISCLAIMER}
              </p>
              <ul className="mt-4 space-y-2 text-sm text-brand-50">
                {SAFETY_PROMISES.map((promise) => (
                  <li key={promise} className="flex items-start gap-2">
                    <CheckIcon className="mt-0.5 h-4 w-4 shrink-0 text-brand-300" />
                    <span>{promise}</span>
                  </li>
                ))}
              </ul>
            </div>
          </section>

          <section className="mt-auto flex items-start gap-4 rounded-[24px] border border-red-200 bg-white p-5 shadow-sm">
            <span className="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-red-50 text-red-600 ring-1 ring-red-100">
              <AlertIcon className="h-5 w-5" />
            </span>
            <div>
              <h2 className="font-display font-bold text-slate-900">In an emergency</h2>
              <p className="mt-1 text-sm leading-relaxed text-slate-600">
                Call <strong className="text-red-700">112</strong> or go to
                the nearest hospital immediately. Do not wait for a chat
                reply.
              </p>
            </div>
          </section>
        </aside>

        {view === "directory" ? (
          <MedicineDirectory />
        ) : (
        <section
          aria-labelledby="chat-heading"
          className="order-1 flex h-[calc(100dvh-168px)] min-h-[480px] flex-col overflow-hidden rounded-[28px] border border-slate-200/80 bg-white shadow-panel lg:order-2 lg:h-full lg:min-h-0"
        >
          <div className="h-1.5 bg-brand-600" aria-hidden="true" />

          <div className="flex items-center justify-between gap-3 px-4 py-4 sm:px-6">
            <div className="flex items-center gap-3">
              <span className="grid h-11 w-11 shrink-0 place-items-center rounded-2xl bg-brand-600 text-white ring-4 ring-brand-50">
                <CrossIcon className="h-6 w-6" />
              </span>
              <div>
                <h2 id="chat-heading" className="font-display leading-tight font-bold text-ink">
                  Chat with MediMind
                </h2>
                <p className="flex items-center gap-1.5 text-xs text-slate-500">
                  <span
                    aria-hidden="true"
                    className={`h-1.5 w-1.5 rounded-full ${
                      backend === "online"
                        ? "bg-emerald-500"
                        : backend === "offline"
                          ? "bg-red-500"
                          : "bg-slate-400"
                    }`}
                  />
                  {backend === "online"
                    ? "Online"
                    : !apiConfigured
                      ? "Backend not configured"
                      : backend === "offline"
                        ? "Offline · start the API to chat"
                        : "Connecting to the backend"}
                </p>
              </div>
            </div>
            <button
              type="button"
              aria-label="Clear conversation"
              onClick={handleClear}
              disabled={messages.length === 0 || loading}
              className="flex min-h-11 items-center gap-2 rounded-full border border-slate-200 bg-white px-3.5 text-sm font-semibold text-slate-700 transition hover:border-slate-300 hover:bg-slate-50 disabled:opacity-45"
            >
              <TrashIcon className="h-4 w-4" />
              <span className="hidden sm:inline">Clear</span>
            </button>
          </div>

          <p className="flex items-start gap-2 border-y border-brand-100 bg-brand-50 px-4 py-2.5 text-[13px] leading-snug text-brand-950 sm:px-6">
            <InfoIcon className="mt-px h-4 w-4 shrink-0 text-brand-700" />
            Educational information only. MediMind cannot diagnose,
            prescribe, or replace your doctor, prescription label, or
            pharmacist.
          </p>

          {!apiConfigured ? (
            <div
              role="alert"
              className="mx-4 mt-4 flex items-start gap-3 rounded-2xl border border-red-200 bg-red-50 px-4 py-3 sm:mx-6"
            >
              <AlertIcon className="mt-0.5 h-5 w-5 shrink-0 text-red-600" />
              <p className="text-sm leading-relaxed text-red-950">{API_CONFIG_ERROR}</p>
            </div>
          ) : null}

          <div
            role="log"
            aria-live="polite"
            aria-label="Conversation"
            className="chat-scroll min-h-0 flex-1 space-y-5 overflow-y-auto bg-[#fbfdfc] px-4 py-5 sm:px-6"
          >
            {messages.length === 0 && !loading ? (
              <div className="flex min-h-full flex-col items-center justify-center py-8 text-center">
                <div
                  className="relative mb-6 grid h-24 w-24 shrink-0 place-items-center"
                  aria-hidden="true"
                >
                  <span className="absolute inset-0 rounded-full bg-brand-50 ring-1 ring-brand-100" />
                  <span className="absolute inset-3 rounded-full bg-white shadow-lift ring-1 ring-brand-100" />
                  <CrossIcon className="relative h-9 w-9 text-brand-600" />
                </div>
                <h3 className="font-display text-lg font-bold text-ink">
                  Ask your first question
                </h3>
                <p className="mt-1.5 max-w-md text-sm leading-relaxed text-slate-600">
                  Ask a general question about medicines in India. The
                  third prompt shows the safety refusal working.
                </p>
                <div className="mt-5 w-full max-w-md space-y-2">
                  {SUGGESTED_PROMPTS.map((prompt) => (
                    <button
                      key={prompt}
                      type="button"
                      onClick={() => handleSuggestedPrompt(prompt)}
                      className="flex min-h-11 w-full items-center justify-between gap-3 rounded-2xl border border-slate-200 bg-white px-4 py-3 text-left text-sm font-semibold text-slate-800 shadow-sm transition hover:border-brand-300 hover:bg-brand-50"
                    >
                      <span>{prompt}</span>
                      <ArrowRightIcon className="h-4 w-4 shrink-0 text-brand-600" />
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              messages.map((message) =>
                message.role === "user" ? (
                  <div key={message.id} className="msg-in flex flex-col items-end">
                    <p className="mb-1 text-xs font-bold text-brand-800">
                      You
                      {message.time ? (
                        <span className="ml-2 font-medium tabular-nums text-slate-500">
                          {message.time}
                        </span>
                      ) : null}
                    </p>
                    <div className="max-w-[85%] rounded-3xl rounded-br-md bg-brand-700 px-4 py-3 leading-relaxed whitespace-pre-wrap break-words text-white shadow-lift sm:max-w-[75%]">
                      {message.content}
                    </div>
                  </div>
                ) : (
                  <div key={message.id} className="msg-in flex items-start gap-3">
                    <span className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-brand-600 text-white ring-4 ring-brand-50">
                      <CrossIcon className="h-[18px] w-[18px]" />
                    </span>
                    <div className="max-w-[85%] min-w-0 sm:max-w-[75%]">
                      <p className="mb-1 text-xs">
                        <span className="font-bold text-ink">MediMind AI</span>
                        {message.time ? (
                          <span className="ml-2 tabular-nums text-slate-500">
                            {message.time}
                          </span>
                        ) : null}
                      </p>
                      <div className="rounded-3xl rounded-tl-md border border-slate-200/80 bg-white px-4 py-3 leading-relaxed whitespace-pre-wrap break-words text-slate-800 shadow-sm dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100">
                        {message.content}
                      </div>
                      {message.medicines && message.medicines.length > 0 ? (
                        <div className="mt-3 space-y-2">
                          {message.medicines.map((med) => (
                            <button
                              key={med.id}
                              type="button"
                              onClick={() => {
                                const url = new URL(window.location.href);
                                url.searchParams.set("medicine", med.id);
                                window.history.pushState({ medicine: med.id }, "", url.toString());
                                setView("directory");
                              }}
                              className="block w-full rounded-2xl border border-brand-100 bg-brand-50 px-4 py-3 text-left transition hover:border-brand-300 hover:bg-brand-100 dark:border-brand-900 dark:bg-brand-950/40"
                            >
                              <p className="font-bold text-brand-950 dark:text-brand-100">
                                {med.generic_name}
                                {med.strength_text ? ` · ${med.strength_text}` : ""}
                                {med.dosage_form ? ` · ${med.dosage_form}` : ""}
                              </p>
                              <p className="mt-1 text-xs text-brand-900 dark:text-brand-200">
                                {med.jurisdiction} ·{" "}
                                {med.clinical_status === "available"
                                  ? `Clinical info published (${med.published_claims_count} verified claim${med.published_claims_count === 1 ? "" : "s"})`
                                  : "Identity verified; clinical info not published"}
                              </p>
                              {med.ingredients.length > 0 ? (
                                <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">
                                  {med.ingredients.map((i) => i.name).join(", ")}
                                </p>
                              ) : null}
                              {med.brands.length > 0 ? (
                                <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">
                                  {med.brands.length === 1 ? "Brand: " : "Brands: "}
                                  {med.brands.join(", ")}
                                </p>
                              ) : null}
                              <div className="mt-2 flex flex-wrap gap-1.5">
                                {[
                                  { type: "indication", label: "Indications" },
                                  { type: "side_effect", label: "Side effects" },
                                  { type: "warning", label: "Warnings" },
                                  { type: "interaction", label: "Interactions" },
                                  { type: "contraindication", label: "Contraindications" },
                                  { type: "storage", label: "Storage" },
                                ].map((a) => (
                                  <button
                                    key={a.type}
                                    type="button"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      void handleFollowUp(med.id, a.type);
                                    }}
                                    className="min-h-9 rounded-full border border-brand-200 bg-white px-3 py-1 text-xs font-semibold text-brand-800 transition hover:bg-brand-50 dark:border-brand-800 dark:bg-brand-950/40 dark:text-brand-200"
                                  >
                                    {a.label}
                                  </button>
                                ))}
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    setView("directory");
                                  }}
                                  className="min-h-9 rounded-full border border-slate-200 bg-white px-3 py-1 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                                >
                                  Open details
                                </button>
                              </div>
                            </button>
                          ))}
                          <p className="text-xs text-slate-500 dark:text-slate-400">
                            Tap a card to open it in the Medicine directory.
                          </p>
                        </div>
                      ) : null}
                      {message.emergencyNotice ? (
                        <p className="mt-2 flex items-start gap-2 rounded-2xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-sm leading-relaxed text-red-950">
                          <AlertIcon className="mt-0.5 h-4 w-4 shrink-0 text-red-600" />
                          <span>{message.emergencyNotice}</span>
                        </p>
                      ) : null}
                      {message.generalEducational ? (
                        <p className="mt-2 inline-block rounded-full border border-amber-200 bg-amber-50 px-2.5 py-1 text-xs font-semibold text-amber-900">
                          General educational information — not verified MediMind evidence
                        </p>
                      ) : null}
                      {message.evidenceUnavailable ? (
                        <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
                          No verified MediMind evidence was available for this question.
                        </p>
                      ) : null}
                      {message.citations && message.citations.length > 0 ? (
                        <ul className="mt-2 space-y-1 text-xs text-slate-600 dark:text-slate-300">
                          {message.citations.map((c) => (
                            <li key={c.id}>
                              <span className="font-semibold">[{c.id}]</span>{" "}
                              {c.generic_name ?? "Medicine"}
                              {c.claim_type ? ` · ${c.claim_type}` : ""}
                              {c.source_title ? ` — ${c.source_title}` : ""}
                              {c.source_url && /^https?:\/\//i.test(c.source_url) ? (
                                <>
                                  {" · "}
                                  <a
                                    href={c.source_url}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    className="font-semibold text-teal-700 underline hover:text-teal-900"
                                  >
                                    Source
                                  </a>
                                </>
                              ) : null}
                            </li>
                          ))}
                        </ul>
                      ) : null}
                      <button
                        type="button"
                        onClick={() => {
                          if (navigator.clipboard) void navigator.clipboard.writeText(message.content);
                        }}
                        className="mt-2 text-xs font-semibold text-slate-500 transition hover:text-brand-700"
                      >
                        Copy response
                      </button>
                    </div>
                  </div>
                ),
              )
            )}

            {loading ? (
              <div className="flex items-start gap-3" role="status">
                <span className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-brand-600 text-white ring-4 ring-brand-50">
                  <CrossIcon className="h-[18px] w-[18px]" />
                </span>
                <div>
                  <p className="mb-1 text-xs font-bold text-ink">MediMind AI</p>
                  <div className="flex items-center gap-1.5 rounded-3xl rounded-tl-md border border-slate-200/80 bg-white px-4 py-3 shadow-sm">
                    <span className="sr-only">MediMind is preparing a response</span>
                    <span aria-hidden="true" className="typing-dot h-2 w-2 rounded-full bg-brand-600" />
                    <span aria-hidden="true" className="typing-dot h-2 w-2 rounded-full bg-brand-600" />
                    <span aria-hidden="true" className="typing-dot h-2 w-2 rounded-full bg-brand-600" />
                    <span aria-hidden="true" className="ml-2 text-sm text-slate-500">
                      Preparing a response
                    </span>
                  </div>
                </div>
              </div>
            ) : null}

            <div ref={endOfMessagesRef} />
          </div>

          {error ? (
            <div
              role="alert"
              className="mx-4 mb-4 flex flex-wrap items-center gap-3 rounded-2xl border border-red-200 bg-red-50 px-4 py-3 sm:mx-6"
            >
              <AlertIcon className="h-5 w-5 shrink-0 text-red-600" />
              <p className="min-w-0 flex-1 text-sm leading-relaxed text-red-950">{error}</p>
              <button
                type="button"
                onClick={handleRetry}
                disabled={loading || !lastFailed}
                className="min-h-11 rounded-full bg-red-700 px-4 text-sm font-semibold text-white transition hover:bg-red-800 disabled:opacity-50"
              >
                Retry
              </button>
            </div>
          ) : null}

          <form onSubmit={handleSubmit} className="mt-auto border-t border-slate-100 bg-white px-4 pt-3 pb-4 sm:px-6">
            <div className="mb-2 flex items-baseline justify-between gap-4">
              <label htmlFor="chat-input" className="text-sm font-bold text-ink">
                Your message
              </label>
              <span className="text-xs tabular-nums text-slate-400">
                {input.length}/4000
              </span>
            </div>
            <div className="flex items-end gap-2 rounded-3xl border border-slate-300 bg-[#f2f7f5] py-1.5 pr-1.5 pl-5 transition focus-within:border-brand-500 focus-within:bg-white focus-within:ring-4 focus-within:ring-brand-100">
              <textarea
                id="chat-input"
                ref={inputRef}
                value={input}
                onChange={(event) => setInput(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.shiftKey) {
                    event.preventDefault();
                    if (!loading && input.trim()) {
                      const text = input.trim();
                      setInput("");
                      void requestReply(text, true);
                    }
                  }
                }}
                placeholder="Ask about medicine information in India"
                maxLength={4000}
                rows={1}
                disabled={loading}
                autoComplete="off"
                className="max-h-32 min-w-0 flex-1 resize-none bg-transparent py-2 text-[15px] text-slate-900 outline-none placeholder:text-slate-400 focus:outline-none disabled:opacity-60"
              />
              <button
                type="submit"
                disabled={loading || input.trim().length === 0}
                aria-label="Send message"
                className="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-brand-700 text-white shadow-lift transition hover:bg-brand-800 active:scale-95 disabled:opacity-40 disabled:active:scale-100"
              >
                <ArrowUpIcon className="h-5 w-5" />
              </button>
            </div>
            <p className="mt-2.5 text-xs text-slate-500">
              Enter to send, Shift+Enter for a new line. MediMind cannot diagnose, prescribe, or
              give dosage advice.
            </p>
          </form>
        </section>
        )}
      </main>

      <footer className="mx-auto w-full max-w-6xl px-4 pb-8">
        <p className="mx-auto max-w-2xl text-center text-xs leading-relaxed text-slate-500">
          MediMind AI · Educational information from reviewed sources.
          Identity-verified medicines appear in the directory; clinical
          information appears only when published and verified. Not
          medical advice: consult a clinician or pharmacist for personal
          guidance.
        </p>
      </footer>
    </div>
  );
}
