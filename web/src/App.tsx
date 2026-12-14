import { useCallback, useEffect, useRef, useState } from "react";
import { CircleAlert, Menu, X } from "lucide-react";
import {
  api,
  type ConversationInfo,
  type ConversationSummary,
  type Demo,
  type DoneEvent,
  type HtmlReportInfo,
  type ProviderId,
  type ProviderInfo,
  type ReportEvent,
  type SavedDataset,
  type SavedTurn,
  type StreamEvent,
} from "./api";
import { HtmlReportCard, ReportCard, TextAnswer } from "./components/ReportCard";
import { SaveDatasetButton } from "./components/Datasets";
import { Brand, Composer, ProfilePanel, Sidebar, Welcome } from "./components/Shell";
import { Trace, TraceToggle, buildSteps } from "./components/Trace";

const LAST = "analyst:last-conversation";
const KEEP = "analyst:keep-uploads"; // "save uploads to Your datasets" checkbox

interface Turn {
  id: string;
  question: string;
  events: StreamEvent[];
  report?: ReportEvent;
  done?: DoneEvent;
  notice?: string; // a divider, e.g. after a model switch
  live?: { thinking: string; text: string }; // what the model is writing right now (streamed)
}

function toTurns(saved: SavedTurn[]): Turn[] {
  return saved.map((t) => {
    if (t.kind === "notice") return { id: t.id, question: "", events: [], notice: t.text ?? "" };
    const events = t.events ?? [];
    return {
      id: t.id,
      question: t.question ?? "",
      events,
      report: events.find((e) => e.kind === "report") as ReportEvent | undefined,
      done: events.find((e) => e.kind === "done") as DoneEvent | undefined,
    };
  });
}

function htmlReports(events: StreamEvent[]): HtmlReportInfo[] {
  return events.flatMap((e) => (e.kind === "tool_result" && e.html_report && !e.is_error ? [e.html_report] : []));
}

function Divider({ text }: { text: string }) {
  return (
    <div className="flex items-center gap-3 text-xs text-ink-faint">
      <span className="h-px flex-1 bg-line" />
      <span className="max-w-md text-center">{text}</span>
      <span className="h-px flex-1 bg-line" />
    </div>
  );
}

function TurnView({ turn, running, conversationId, onAsk }: { turn: Turn; running: boolean; conversationId: string; onAsk: (q: string) => void }) {
  const [open, setOpen] = useState(running);
  const [highlight, setHighlight] = useState<string>();
  const wasRunning = useRef(running);
  useEffect(() => {
    // collapse the working once the answer arrives
    if (wasRunning.current && !running) setOpen(false);
    wasRunning.current = running;
  }, [running]);

  const showEvidence = (rid: string) => {
    setOpen(true);
    setHighlight(undefined);
    requestAnimationFrame(() => {
      setHighlight(rid);
      document.getElementById(`${turn.id}-${rid}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
    });
  };

  const steps = buildSteps(turn.events).filter((s) => s.type === "tool").length;
  const failed = turn.done && ["api_error", "refusal"].includes(turn.done.stop) && !turn.report;
  const errorMsg = turn.events.find((e) => e.kind === "error") as Extract<StreamEvent, { kind: "error" }> | undefined;
  const reports = htmlReports(turn.events);
  const latest = reports.at(-1);
  // the question's step budget: planned at the start, possibly extended once
  let budget: { label: string; steps: number; effort: string } | undefined;
  for (const e of turn.events) {
    if (e.kind === "budget") budget = { label: e.label, steps: e.steps, effort: e.effort };
    else if (e.kind === "budget_extended" && budget) budget = { ...budget, steps: e.steps };
  }

  return (
    <div className="space-y-4">
      <div className="flex justify-end">
        <div className="animate-rise max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-moss-600 px-4 py-2.5 text-[15px] leading-relaxed text-surface shadow-soft">
          {turn.question}
        </div>
      </div>

      <div className="rounded-2xl border border-line bg-surface/60 px-4 py-2">
        <TraceToggle open={open} onClick={() => setOpen(!open)} count={steps} running={running} budget={budget} />
        {open && (
          <div className="pt-3 pb-2 pl-1">
            <Trace events={turn.events} running={running} live={turn.live} anchor={turn.id} highlight={highlight} />
          </div>
        )}
      </div>

      {latest && (
        <HtmlReportCard conversationId={conversationId} report={latest} earlier={reports.slice(0, -1)} defaultOpen={!running} key={latest.id} />
      )}
      {turn.report && <ReportCard report={turn.report} done={turn.done} onAsk={onAsk} onEvidence={showEvidence} disabled={running} />}
      {!turn.report && turn.done?.final_text && <TextAnswer text={turn.done.final_text} done={turn.done} />}
      {failed && (
        <div className="flex items-start gap-2 rounded-2xl border border-clay-100 bg-clay-50 px-5 py-4 text-sm text-clay-700">
          <CircleAlert className="mt-0.5 h-4 w-4 shrink-0" />
          {errorMsg?.message ?? "Something went wrong."}
        </div>
      )}
    </div>
  );
}

export default function App() {
  const [demos, setDemos] = useState<Demo[]>([]);
  const [formats, setFormats] = useState<string[]>();
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [current, setCurrent] = useState<ConversationInfo | null>(null);
  const [loading, setLoading] = useState<string | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [costs, setCosts] = useState<Record<string, number>>({});
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [provider, setProvider] = useState<ProviderId>("anthropic");
  const [navOpen, setNavOpen] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [datasets, setDatasets] = useState<SavedDataset[]>([]);
  const [keepUploads, setKeepUploads] = useState(() => localStorage.getItem(KEEP) === "1");
  const bottom = useRef<HTMLDivElement>(null);

  const refreshList = useCallback(() => api.conversations().then(setConversations).catch(() => undefined), []);
  const refreshDatasets = useCallback(() => api.datasets().then(setDatasets).catch(() => undefined), []);

  const show = useCallback((c: ConversationInfo) => {
    setCurrent(c);
    setTurns(toTurns(c.turns));
    setCosts(c.costs ?? {});
    setProvider(c.settings.provider);
    setNavOpen(false);
    localStorage.setItem(LAST, c.id);
  }, []);

  const load = useCallback(
    async (key: string, fetcher: () => Promise<ConversationInfo>) => {
      setLoading(key);
      setError(null);
      try {
        show(await fetcher());
        refreshList();
      } catch (e) {
        setError((e as Error).message);
      } finally {
        setLoading(null);
      }
    },
    [show, refreshList],
  );

  useEffect(() => {
    api.demos().then(setDemos).catch(() => setError("Can't reach the backend. Start it with `npm run dev` (or `make api`)."));
    api.formats().then((f) => setFormats(f.extensions)).catch(() => undefined);
    refreshDatasets();
    api.providers().then((r) => {
      setProviders(r.providers);
      setProvider((p) => (current ? p : r.default));
    }).catch(() => undefined);
    api.conversations().then((list) => {
      setConversations(list);
      const last = localStorage.getItem(LAST);
      if (last && list.some((c) => c.id === last)) load(last, () => api.conversation(last));
    }).catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const openConversation = (id: string) => {
    if (id === current?.id) return setNavOpen(false);
    load(id, () => api.conversation(id));
  };
  const openDemo = (id: string) => load(id, () => api.openDemo(id, provider));
  const upload = (files: File[]) =>
    load("upload", () => api.upload(files, provider, keepUploads)).then(() => {
      if (keepUploads) refreshDatasets();
    });
  const openDataset = (id: string) => load(`dataset:${id}`, () => api.openDataset(id, provider));
  const chooseKeep = (v: boolean) => {
    setKeepUploads(v);
    localStorage.setItem(KEEP, v ? "1" : "0");
  };
  const saveDataset = async () => {
    if (!current) return;
    try {
      const d = await api.saveDataset(current.id);
      setCurrent({ ...current, saved_dataset: d.id });
      refreshDatasets();
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const stop = useCallback(() => {
    if (!current || !running || stopping) return;
    setStopping(true);
    api.stop(current.id).catch((e) => {
      setStopping(false);
      setError((e as Error).message);
    });
  }, [current, running, stopping]);

  useEffect(() => {
    if (!running) setStopping(false);
  }, [running]);

  // Esc stops a running question (unless a popup or text field wants the key)
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || !running || document.querySelector('[role="dialog"]')) return;
      stop();
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [running, stop]);

  const renameDataset = (id: string, name: string) =>
    api.renameDataset(id, name).then(refreshDatasets).catch((e) => setError((e as Error).message));
  const deleteDataset = (id: string) =>
    api
      .deleteDataset(id)
      .then(() => {
        if (current?.saved_dataset === id) setCurrent({ ...current, saved_dataset: null });
        return refreshDatasets();
      })
      .catch((e) => setError((e as Error).message));
  const newChat = () => current && load("newchat", () => api.newChat(current.id, provider));
  const home = () => {
    setCurrent(null);
    setTurns([]);
    setError(null);
    setNavOpen(false);
    localStorage.removeItem(LAST);
  };

  const remove = async (id: string) => {
    try {
      await api.remove(id);
      if (current?.id === id) home();
      refreshList();
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const removeAll = async () => {
    try {
      await api.removeAll();
      home();
      refreshList();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const ask = useCallback(
    async (question: string) => {
      if (!current || running) return;
      const id = `t${Date.now()}`;
      setTurns((t) => [...t, { id, question, events: [] }]);
      setRunning(true);
      setError(null);
      const update = (fn: (t: Turn) => Turn) => setTurns((all) => all.map((t) => (t.id === id ? fn(t) : t)));
      try {
        await api.ask(current.id, question, (ev) => {
          if (ev.kind === "saved") {
            setCurrent((c) => (c ? { ...c, title: ev.title } : c));
            refreshList();
            return;
          }
          if (ev.kind === "delta") {
            update((t) => {
              const live = t.live ?? { thinking: "", text: "" };
              return { ...t, live: { ...live, [ev.channel]: live[ev.channel] + ev.text } };
            });
            return;
          }
          update((t) => ({
            ...t,
            // a finished step replaces the live preview (thinking/text arrive whole once the call ends)
            live: ["thinking", "text", "tool_call", "error", "done"].includes(ev.kind) ? undefined : t.live,
            events: [...t.events, ev],
            report: ev.kind === "report" ? ev : t.report,
            done: ev.kind === "done" ? ev : t.done,
          }));
          if (ev.kind === "done" && ev.session_costs) setCosts(ev.session_costs);
        });
      } catch (e) {
        const message = (e as Error).message;
        update((t) => ({
          ...t,
          events: [...t.events, { kind: "error", message }],
          done: { kind: "done", stop: "api_error", tool_calls: 0, llm_calls: 0, elapsed_s: 0, cost: 0, currency: "USD", final_text: "" },
        }));
      } finally {
        setRunning(false);
      }
    },
    [current, running, refreshList],
  );

  const chooseProvider = async (p: ProviderId) => {
    setProvider(p);
    if (!current) return;
    try {
      const r = await api.switchProvider(current.id, p);
      setCurrent({ ...current, settings: r.settings });
      setTurns(toTurns(r.turns));
    } catch (e) {
      setError((e as Error).message);
    }
  };

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns.length, turns.at(-1)?.events.length]);

  const sidebar = (
    <Sidebar
      conversations={conversations}
      current={current}
      loading={loading}
      sessionCosts={costs}
      providers={providers}
      provider={provider}
      onProvider={chooseProvider}
      onHome={home}
      onOpen={openConversation}
      onDelete={remove}
      onDeleteAll={removeAll}
      onNewChat={newChat}
      busy={running}
    />
  );

  const asked = turns.some((t) => !t.notice);

  return (
    <div className="flex h-dvh overflow-hidden bg-paper bg-[radial-gradient(1200px_600px_at_80%_-10%,var(--color-glow)_0%,transparent_60%)]">
      <div className="hidden h-full w-72 shrink-0 overflow-hidden lg:block">{sidebar}</div>

      {navOpen && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div className="absolute inset-0 bg-ink/20" onClick={() => setNavOpen(false)} />
          <div className="absolute inset-y-0 left-0 w-72 shadow-lift">{sidebar}</div>
        </div>
      )}

      <main className="flex h-full min-w-0 flex-1 flex-col overflow-hidden">
        {/* fixed header: outside the scrolling area, so it never moves with the chat */}
        <header className={`z-20 flex shrink-0 items-center gap-3 border-b border-line bg-surface/80 px-4 py-3 backdrop-blur lg:px-6 ${current ? "" : "lg:hidden"}`}>
          <div className="lg:hidden">
            <Brand />
          </div>
          {current && (
            <div className="hidden min-w-0 flex-1 lg:block">
              <h1 className="truncate text-sm font-semibold text-ink">{current.title || current.name}</h1>
              <p className="truncate text-xs text-ink-faint">
                {current.name} · {current.tables.length} {current.tables.length === 1 ? "table" : "tables"}
                {running && " · working…"}
              </p>
            </div>
          )}
          {current && (
            <div className="ml-auto">
              <SaveDatasetButton current={current} onSave={saveDataset} />
            </div>
          )}
          <button onClick={() => setNavOpen(!navOpen)} className="rounded-lg p-2 text-ink-soft hover:bg-wash lg:hidden" aria-label="Menu">
            {navOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
          </button>
        </header>

        <div className="scrollbar-soft min-h-0 min-w-0 flex-1 overflow-x-hidden overflow-y-auto">
          {error && (
            <div className="mx-auto mt-6 flex max-w-6xl items-start gap-2 rounded-xl border border-clay-100 bg-clay-50 px-4 py-3 text-sm text-clay-700">
              <CircleAlert className="mt-0.5 h-4 w-4 shrink-0" /> {error}
            </div>
          )}

          {!current ? (
            <Welcome
              demos={demos}
              loading={loading}
              formats={formats}
              onDemo={openDemo}
              onFiles={upload}
              datasets={datasets}
              keepUploads={keepUploads}
              onKeepUploads={chooseKeep}
              onDataset={openDataset}
              onRenameDataset={renameDataset}
              onDeleteDataset={deleteDataset}
            />
          ) : (
            <div className="mx-auto w-full min-w-0 max-w-6xl space-y-8 px-6 pt-8 pb-4 xl:px-10">
              <ProfilePanel key={current.id} session={current} defaultOpen={!asked} />
              {turns.map((t, i) =>
                t.notice ? (
                  <Divider key={t.id} text={t.notice} />
                ) : (
                  <TurnView key={t.id} turn={t} conversationId={current.id} running={running && i === turns.length - 1} onAsk={ask} />
                ),
              )}
              <div ref={bottom} />
            </div>
          )}
        </div>

        {current && (
          <Composer
            onSend={ask}
            disabled={running}
            onStop={stop}
            stopping={stopping}
            suggestions={asked ? [] : current.questions.length ? current.questions : [
              "Analyse this dataset and give me a chart-based overview",
              "What are the main trends and outliers?",
              "Create an HTML report I can share",
            ]}
            placeholder={asked ? "Ask a follow-up, or ask to change the report…" : "Ask a question about your data…"}
          />
        )}
      </main>
    </div>
  );
}
