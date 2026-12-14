import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  BarChart3,
  Brain,
  ChevronDown,
  Code2,
  Database,
  FileCode2,
  Loader2,
  Sparkles,
  TriangleAlert,
  type LucideIcon,
} from "lucide-react";
import type { StreamEvent } from "../api";
import { Markdown, SqlCode } from "../format";
import { DataTable } from "./DataTable";
import { WorkingWords } from "./Motion";

type ToolCall = Extract<StreamEvent, { kind: "tool_call" }>;
type ToolResult = Extract<StreamEvent, { kind: "tool_result" }>;

export type Step =
  | { type: "note"; text: string }
  | { type: "thinking"; text: string }
  | { type: "tool"; call: ToolCall; result?: ToolResult }
  | { type: "alert"; level: "warning" | "error"; message: string };

export function buildSteps(events: StreamEvent[]): Step[] {
  const steps: Step[] = [];
  const byId = new Map<string, Extract<Step, { type: "tool" }>>();
  for (const e of events) {
    if (e.kind === "text") steps.push({ type: "note", text: e.text });
    else if (e.kind === "thinking") steps.push({ type: "thinking", text: e.text });
    else if (e.kind === "warning" || e.kind === "error") steps.push({ type: "alert", level: e.kind, message: e.message });
    else if (e.kind === "tool_call" && e.name !== "submit_report") {
      const s = { type: "tool" as const, call: e };
      byId.set(e.id, s);
      steps.push(s);
    } else if (e.kind === "tool_result" && byId.has(e.id)) byId.get(e.id)!.result = e;
  }
  return steps;
}

const TOOL_META: Record<string, { label: string; icon: LucideIcon; tone: string }> = {
  run_sql: { label: "Query", icon: Database, tone: "bg-stream-50 text-stream-600 ring-stream-100" },
  run_python: { label: "Python", icon: Code2, tone: "bg-clay-50 text-clay-600 ring-clay-100" },
  create_chart: { label: "Chart", icon: BarChart3, tone: "bg-moss-50 text-moss-600 ring-moss-100" },
  create_html_report: { label: "HTML report", icon: FileCode2, tone: "bg-ochre-100 text-ochre-600 ring-ochre-100" },
  read_html_report: { label: "Read report", icon: FileCode2, tone: "bg-wash text-ink-soft ring-line" },
};

function Dot({ icon: Icon, tone, spin }: { icon: LucideIcon; tone: string; spin?: boolean }) {
  return (
    <span className={`relative z-10 flex h-7 w-7 shrink-0 items-center justify-center rounded-full ring-4 ring-surface ${tone}`}>
      <Icon className={`h-3.5 w-3.5 ${spin ? "animate-spin" : ""}`} strokeWidth={2.2} />
    </span>
  );
}

function Code({ children, lang }: { children: React.ReactNode; lang: string }) {
  return (
    <pre className="scrollbar-soft max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-line bg-paper px-3 py-2.5 font-mono text-[12px] leading-relaxed text-ink-soft" data-lang={lang}>
      {children}
    </pre>
  );
}

/** Thought summaries often come as "**Title**\n\nparagraph" blocks: the titles name the step. */
function splitThought(text: string): { titles: string[]; body: string } {
  const titles: string[] = [];
  const body = text
    .split("\n")
    .filter((line) => {
      const m = line.trim().match(/^(?:\*\*|#{1,4}\s*)(.+?)(?:\*\*)?$/);
      if (m && line.trim().length < 90 && (line.trim().startsWith("**") ? line.trim().endsWith("**") : true)) {
        titles.push(m[1].replace(/\*\*/g, "").trim());
        return false;
      }
      return true;
    })
    .join("\n")
    .trim();
  return { titles, body };
}

function Thinking({ text, defaultOpen = false }: { text: string; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  const { titles, body } = splitThought(text);
  const long = body.length > 260;
  return (
    <div className="min-w-0 flex-1 space-y-1.5 pt-0.5">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="text-[11px] font-semibold tracking-wider text-stream-600 uppercase">Thinking</span>
        {titles.map((t, i) => (
          <span key={i} className="rounded-full bg-stream-50 px-2 py-0.5 text-xs text-ink-soft ring-1 ring-stream-100">
            {t}
          </span>
        ))}
      </div>
      {body && (
        <div className="rounded-lg border-l-2 border-stream-100 pl-3 text-[13px] leading-relaxed text-ink-soft italic">
          <div className={!open && long ? "line-clamp-3" : ""}>
            <Markdown text={body} />
          </div>
          {long && (
            <button onClick={() => setOpen(!open)} className="mt-1 text-xs font-medium not-italic text-moss-600 hover:text-moss-700">
              {open ? "Show less" : "Show full reasoning"}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

/** What the agent is doing during a quiet stretch, read from its last event. */
function statusOf(events: StreamEvent[]): string {
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i];
    if (e.kind === "warning" && e.message.startsWith("Sent the report back")) return "Correcting numbers in the report";
    if (e.kind === "tool_result") {
      if (e.name === "submit_report") return "Revising the report";
      if (e.name === "run_sql" && e.result) return `Reading ${e.result.id} (${e.result.total_rows.toLocaleString()} rows) and deciding the next step`;
      if (e.name === "run_python") return "Reading the Python output";
      if (e.name === "create_chart") return "Reviewing the chart and planning what's next";
      if (e.name === "create_html_report") return "Checking the HTML report";
      return "Reading the result and deciding the next step";
    }
    if (e.kind === "thinking") return "Acting on its reasoning";
    if (e.kind === "budget") return `Planning the approach · ${e.label.toLowerCase()}, up to ${e.steps} steps`;
  }
  return "Planning the approach";
}

function ToolStep({ step, anchor, highlight }: { step: Extract<Step, { type: "tool" }>; anchor: string; highlight?: string }) {
  const { call, result } = step;
  const meta = TOOL_META[call.name] ?? { label: call.name, icon: Code2, tone: "bg-wash text-ink-soft ring-line" };
  const input = call.input as Record<string, any>;
  const pending = !result;
  const rid = result?.result?.id;
  const id = rid ? `${anchor}-${rid}` : undefined;
  const meta2 = result?.result
    ? `${result.result.total_rows.toLocaleString()}${result.result.truncated ? "+" : ""} rows · ${result.result.elapsed_ms} ms`
    : result?.python
      ? `${result.python.elapsed_ms} ms`
      : "";

  return (
    <li id={id} className={`relative flex gap-3 rounded-xl ${highlight && rid === highlight ? "flash" : ""}`}>
      <Dot icon={pending ? Loader2 : result?.is_error ? AlertTriangle : meta.icon} spin={pending}
           tone={result?.is_error ? "bg-clay-50 text-clay-600" : meta.tone} />
      <div className="min-w-0 flex-1 space-y-2 pb-1">
        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 pt-1">
          <span className="text-[11px] font-semibold uppercase tracking-wide text-ink-faint">
            Step {call.step} · {meta.label}
          </span>
          {rid && <span className="rounded bg-wash px-1.5 py-px font-mono text-[11px] text-ink-soft">{rid}</span>}
          {meta2 && <span className="text-[11px] text-ink-faint">{meta2}</span>}
        </div>
        {input.purpose && <p className="text-sm text-ink">{input.purpose}</p>}

        {call.name === "run_sql" && (
          <Code lang="sql">
            <SqlCode sql={String(input.sql ?? "")} />
          </Code>
        )}
        {call.name === "run_python" && <Code lang="python">{String(input.code ?? "")}</Code>}
        {call.name === "create_chart" && !result?.is_error && (
          <p className="text-sm text-ink-soft">
            {String(input.chart_type).replace("_", " ")} chart of <b className="font-medium">{(input.y ?? []).join(", ")}</b> by{" "}
            <b className="font-medium">{input.x}</b> — “{input.title}”
          </p>
        )}

        {call.name === "create_html_report" && (
          <p className="text-sm text-ink-soft">
            {input.revises ? <>Revised <b className="font-medium">{input.revises}</b> as</> : "Wrote"} “{input.title}” ·{" "}
            {String(input.html ?? "").length.toLocaleString()} characters of HTML
            {result?.html_report && <> → <b className="font-medium">{result.html_report.id}</b></>}
          </p>
        )}
        {call.name === "read_html_report" && <p className="text-sm text-ink-soft">Re-read {input.report_id} to revise it</p>}

        {result?.is_error && (
          <div className="rounded-lg border border-clay-100 bg-clay-50 px-3 py-2 text-xs text-clay-700">
            <div className="mb-1 font-semibold">Error — passed back to the agent to fix</div>
            <pre className="whitespace-pre-wrap font-mono">{result.content.slice(0, 1200)}</pre>
          </div>
        )}
        {result?.result && !result.is_error && <DataTable frame={result.result} total={result.result.total_rows} maxHeight={220} />}
        {result?.python && !result.is_error && (
          <Code lang="text">{result.python.stdout || "(no output)"}</Code>
        )}
      </div>
    </li>
  );
}

export function Trace({
  events,
  running,
  live,
  anchor,
  highlight,
}: {
  events: StreamEvent[];
  running: boolean;
  live?: { thinking: string; text: string };
  anchor: string;
  highlight?: string;
}) {
  const steps = buildSteps(events);
  const lastThought = steps.map((s) => s.type).lastIndexOf("thinking");
  return (
    <ol className="relative space-y-4 before:absolute before:top-3 before:bottom-3 before:left-[13px] before:w-px before:bg-line">
      {steps.map((s, i) => {
        if (s.type === "tool") return <ToolStep key={i} step={s} anchor={anchor} highlight={highlight} />;
        if (s.type === "note")
          return (
            <li key={i} className="relative flex gap-3">
              <Dot icon={Sparkles} tone="bg-ochre-100 text-ochre-600" />
              <div className="min-w-0 flex-1 pt-1 text-sm leading-relaxed text-ink-soft">
                <Markdown text={s.text} />
              </div>
            </li>
          );
        if (s.type === "thinking")
          return (
            <li key={i} className="relative flex gap-3">
              <Dot icon={Brain} tone="bg-stream-50 text-stream-600" />
              <Thinking text={s.text} defaultOpen={running && i === lastThought} />
            </li>
          );
        return (
          <li key={i} className="relative flex gap-3">
            <Dot icon={TriangleAlert} tone={s.level === "error" ? "bg-clay-100 text-clay-700" : "bg-ochre-100 text-ochre-600"} />
            <p className={`pt-1 text-sm ${s.level === "error" ? "text-clay-700" : "text-ochre-600"}`}>{s.message}</p>
          </li>
        );
      })}
      {running && (
        <li className="relative flex gap-3">
          <Dot icon={Loader2} spin tone="bg-moss-50 text-moss-600" />
          <LivePreview live={live} status={statusOf(events)} />
        </li>
      )}
    </ol>
  );
}

/** What the model is writing right now, streamed token by token; replaced by the finished step. */
function LivePreview({ live, status }: { live?: { thinking: string; text: string }; status: string }) {
  const box = useRef<HTMLDivElement>(null);
  const thinking = live?.thinking.trim() ?? "";
  const text = live?.text.trim() ?? "";
  useEffect(() => {
    const el = box.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [thinking, text]);
  if (!thinking && !text)
    return (
      <div className="min-w-0 flex-1 pt-1">
        <WorkingWords className="text-sm" />
        <p className="mt-0.5 text-xs text-ink-faint">{status}</p>
      </div>
    );
  return (
    <div className="min-w-0 flex-1 pt-1">
      <p className="mb-1 text-xs font-medium tracking-wide text-ink-faint uppercase">
        {text ? "Writing" : "Thinking"}
      </p>
      <div
        ref={box}
        className="max-h-56 overflow-y-auto rounded-lg border border-line bg-wash/60 px-3 py-2 text-sm leading-relaxed whitespace-pre-wrap"
      >
        {thinking && <span className="text-ink-faint italic">{thinking}</span>}
        {thinking && text && "\n\n"}
        {text && <span className="text-ink-soft">{text}</span>}
        <span className="ml-0.5 inline-block h-3.5 w-1.5 animate-pulse rounded-sm bg-moss-500 align-middle" />
      </div>
    </div>
  );
}

export function TraceToggle({
  open,
  onClick,
  count,
  running,
  budget,
}: {
  open: boolean;
  onClick: () => void;
  count: number;
  running: boolean;
  budget?: { label: string; steps: number; effort: string };
}) {
  return (
    <button
      onClick={onClick}
      className="group flex w-full items-center gap-2 rounded-lg px-1 py-1 text-left text-sm text-ink-soft hover:text-ink"
      aria-expanded={open}
    >
      <ChevronDown className={`h-4 w-4 text-ink-faint transition ${open ? "" : "-rotate-90"}`} />
      <span className="font-medium">{running ? "Working" : "How I got this answer"}</span>
      <span className="text-ink-faint">
        · {running && budget ? `${count} of ${budget.steps}` : count} {count === 1 && !(running && budget) ? "step" : "steps"}
      </span>
      {running && <Loader2 className="h-3.5 w-3.5 animate-spin text-moss-500" />}
      {budget && (
        <span
          className="ml-auto rounded-full bg-wash px-2 py-0.5 text-[11px] text-ink-faint"
          title={`Planned for this question: up to ${budget.steps} tool calls, ${budget.effort} reasoning effort`}
        >
          {budget.label} · {budget.effort} effort
        </span>
      )}
    </button>
  );
}
