import { useRef, useState } from "react";
import {
  ArrowUp,
  CheckCircle2,
  ChevronDown,
  Database,
  Download,
  FileUp,
  Loader2,
  LogOut,
  MessageSquare,
  MessagesSquare,
  Plus,
  Repeat,
  ShieldCheck,
  ShoppingBag,
  Square,
  Sprout,
  Trash2,
  Wrench,
  type LucideIcon,
} from "lucide-react";
import { SIGNED_OUT, api, session, type SavedDataset, type ConversationInfo, type ConversationSummary, type Demo, type ProviderId, type ProviderInfo } from "../api";
import { ago, fmtCell, fmtMoney, inline } from "../format";
import { DataTable } from "./DataTable";
import { TypedHeadline } from "./Motion";
import { SavedDatasets } from "./Datasets";
import { THEMES, applyTheme, savedTheme, type ThemeId } from "../theme";

export const DEMO_ICON: Record<string, LucideIcon> = {
  parts_sales: Wrench,
  saas_subscriptions: Repeat,
  ecommerce_orders: ShoppingBag,
};

export function Brand() {
  return (
    <div className="flex items-center gap-2.5">
      <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-moss-600 text-surface shadow-soft">
        <Sprout className="h-4.5 w-4.5" strokeWidth={2.2} />
      </span>
      <div className="leading-tight">
        <div className="font-display text-lg font-semibold tracking-tight text-ink">Kavya's Analyst</div>
        <div className="text-[11px] text-ink-faint">AI data analyst</div>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ upload
export const DEFAULT_FORMATS = [".csv", ".tsv", ".txt", ".xlsx", ".xls", ".json", ".jsonl", ".parquet", ".db", ".sqlite", ".xml"];

export function UploadButton({
  onFiles,
  busy,
  formats = DEFAULT_FORMATS,
  variant = "sidebar",
}: {
  onFiles: (f: File[]) => void;
  busy: boolean;
  formats?: string[];
  variant?: "sidebar" | "hero";
}) {
  const input = useRef<HTMLInputElement>(null);
  const [drag, setDrag] = useState(false);
  const ok = (name: string) => {
    const n = name.toLowerCase().replace(/\.(gz|zst|bz2)$/, "");
    return formats.some((ext) => n.endsWith(ext));
  };
  const pick = (list: FileList | null) => {
    const files = [...(list ?? [])].filter((f) => ok(f.name));
    if (files.length) onFiles(files);
  };
  const hero = variant === "hero";
  const shown = formats.filter((f) => [".csv", ".xlsx", ".json", ".parquet", ".db"].includes(f)).map((f) => f.slice(1).toUpperCase());
  return (
    <div
      onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
      onDragLeave={() => setDrag(false)}
      onDrop={(e) => { e.preventDefault(); setDrag(false); pick(e.dataTransfer.files); }}
      onClick={() => !busy && input.current?.click()}
      role="button"
      tabIndex={0}
      onKeyDown={(e) => e.key === "Enter" && input.current?.click()}
      className={`flex cursor-pointer items-center gap-3 rounded-xl border border-dashed transition ${
        drag ? "border-moss-500 bg-moss-50" : "border-line-strong hover:border-moss-500 hover:bg-moss-50/50"
      } ${hero ? "px-5 py-5" : "px-3 py-3"}`}
    >
      <span className={`flex shrink-0 items-center justify-center rounded-lg bg-wash text-ink-soft ${hero ? "h-10 w-10" : "h-8 w-8"}`}>
        {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <FileUp className="h-4 w-4" />}
      </span>
      <div className="min-w-0 text-left">
        <div className="text-sm font-medium text-ink">Upload your own data</div>
        <div className="text-xs text-ink-faint">
          {shown.join(", ")} and more · drop files or click · several files become several tables
        </div>
      </div>
      <input ref={input} type="file" accept={formats.join(",")} multiple hidden onChange={(e) => { pick(e.target.files); e.target.value = ""; }} />
    </div>
  );
}

// ------------------------------------------------------------------ sidebar
// ------------------------------------------------------------------ model picker
function ProviderPicker({
  providers,
  value,
  onChange,
  disabled,
}: {
  providers: ProviderInfo[];
  value: ProviderId;
  onChange: (p: ProviderId) => void;
  disabled: boolean;
}) {
  return (
    <div role="radiogroup" aria-label="Model provider" className="space-y-1.5">
      {providers.map((p) => {
        const active = p.id === value;
        const off = !p.available && !active;
        return (
          <button
            key={p.id}
            role="radio"
            aria-checked={active}
            aria-disabled={off}
            disabled={disabled || active || off}
            onClick={() => onChange(p.id)}
            title={p.available ? `${p.label} · ${p.model}` : `Not available: ${p.key_hint}, then restart the server`}
            className={`flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left transition disabled:cursor-default ${
              active ? "bg-moss-50 ring-1 ring-moss-200" : off ? "cursor-not-allowed opacity-55" : "hover:bg-wash disabled:opacity-60"
            }`}
          >
            <span className={`flex h-4 w-4 shrink-0 items-center justify-center rounded-full border ${active ? "border-moss-600" : "border-line-strong"}`}>
              {active && <span className="h-2 w-2 rounded-full bg-moss-600" />}
            </span>
            <span className="min-w-0 flex-1">
              <span className="flex items-center gap-1.5 text-sm font-medium text-ink">
                {p.label}
                {p.available ? (
                  <span className="h-1.5 w-1.5 rounded-full bg-moss-500" aria-label="API key found" />
                ) : (
                  <span className="rounded-full bg-wash px-1.5 py-px text-[10px] font-medium tracking-wide text-ink-faint uppercase ring-1 ring-line">
                    Not available
                  </span>
                )}
              </span>
              <span className={`block truncate text-[11px] text-ink-faint ${p.available ? "font-mono" : ""}`}>
                {p.available ? p.model : "No API key set"}
              </span>
            </span>
          </button>
        );
      })}
    </div>
  );
}


function ConversationItem({
  c,
  active,
  disabled,
  onOpen,
  onDelete,
}: {
  c: ConversationSummary;
  active: boolean;
  disabled: boolean;
  onOpen: () => void;
  onDelete: () => void;
}) {
  const [confirm, setConfirm] = useState(false);
  if (confirm)
    return (
      <div className="flex items-center gap-2 rounded-xl bg-clay-50 px-2.5 py-2 text-xs text-clay-700 ring-1 ring-clay-100">
        <span className="min-w-0 flex-1 truncate">Delete “{c.title}”?</span>
        <button onClick={onDelete} className="rounded-md bg-clay-600 px-2 py-1 font-medium text-surface hover:bg-clay-700">
          Delete
        </button>
        <button onClick={() => setConfirm(false)} className="rounded-md px-1.5 py-1 text-ink-soft hover:bg-surface">
          Cancel
        </button>
      </div>
    );
  return (
    <div
      className={`group flex items-center rounded-xl transition ${active ? "bg-moss-50 ring-1 ring-moss-200" : "hover:bg-wash"}`}
    >
      <button onClick={onOpen} disabled={disabled} title={c.title} className="flex min-w-0 flex-1 items-center gap-2.5 px-2.5 py-2 text-left">
        <MessageSquare className={`h-4 w-4 shrink-0 ${active ? "text-moss-600" : "text-ink-faint"}`} />
        <span className="min-w-0">
          <span className="block truncate text-sm text-ink">{c.title}</span>
          <span className="block truncate text-[11px] text-ink-faint">
            {c.dataset} · {ago(c.updated_at)}
          </span>
        </span>
      </button>
      <button
        onClick={() => setConfirm(true)}
        disabled={disabled}
        aria-label={`Delete conversation ${c.title}`}
        title="Delete conversation"
        className="mr-1.5 rounded-md p-1.5 text-ink-faint opacity-0 transition group-hover:opacity-100 hover:bg-clay-50 hover:text-clay-700 focus:opacity-100 disabled:hidden"
      >
        <Trash2 className="h-3.5 w-3.5" />
      </button>
    </div>
  );
}

/** Colour theme swatches; the choice is remembered in this browser. */
function ThemePicker() {
  const [theme, setTheme] = useState<ThemeId>(savedTheme);
  const choose = (id: ThemeId) => {
    setTheme(id);
    applyTheme(id);
  };
  const label = THEMES.find((t) => t.id === theme)?.label;
  return (
    <section className="space-y-2">
      <div className="flex items-baseline justify-between px-1">
        <h3 className="text-[11px] font-semibold uppercase tracking-wider text-ink-faint">Theme</h3>
        <span className="text-[11px] text-ink-faint">{label}</span>
      </div>
      <div className="flex gap-2 px-1" role="radiogroup" aria-label="Colour theme">
        {THEMES.map((t) => (
          <button
            key={t.id}
            role="radio"
            aria-checked={theme === t.id}
            aria-label={t.label}
            title={t.label}
            onClick={() => choose(t.id)}
            className={`relative h-8 w-8 overflow-hidden rounded-full border transition hover:scale-105 ${
              theme === t.id ? "border-transparent ring-2 ring-moss-500 ring-offset-2 ring-offset-surface" : "border-line-strong"
            }`}
            style={{ background: `linear-gradient(135deg, ${t.swatch[0]} 0 50%, ${t.swatch[1]} 50% 100%)` }}
          />
        ))}
      </div>
    </section>
  );
}

export function Sidebar({
  conversations,
  current,
  loading,
  sessionCosts,
  providers,
  provider,
  onProvider,
  onHome,
  onOpen,
  onDelete,
  onDeleteAll,
  onNewChat,
  busy,
}: {
  conversations: ConversationSummary[];
  current: ConversationInfo | null;
  loading: string | null;
  sessionCosts: Record<string, number>;
  providers: ProviderInfo[];
  provider: ProviderId;
  onProvider: (p: ProviderId) => void;
  onHome: () => void;
  onOpen: (id: string) => void;
  onDelete: (id: string) => void;
  onDeleteAll: () => void;
  onNewChat: () => void;
  busy: boolean;
}) {
  const costs = Object.entries(sessionCosts);
  const [confirmAll, setConfirmAll] = useState(false);
  return (
    <aside className="flex h-full flex-col gap-5 border-r border-line bg-surface/70 px-4 py-5 backdrop-blur">
      <div className="px-1">
        <Brand />
      </div>

      <button
        onClick={onHome}
        disabled={busy}
        className="flex items-center justify-center gap-2 rounded-xl bg-moss-600 px-3 py-2 text-sm font-medium text-surface shadow-soft transition hover:bg-moss-700 disabled:opacity-60"
      >
        <Plus className="h-4 w-4" /> New analysis
      </button>

      <section className="flex min-h-0 flex-1 flex-col gap-2">
        <div className="flex items-center justify-between px-1">
          <h3 className="text-[11px] font-semibold uppercase tracking-wider text-ink-faint">Conversations</h3>
          {conversations.length > 1 && !confirmAll && (
            <button onClick={() => setConfirmAll(true)} disabled={busy} className="text-[11px] text-ink-faint hover:text-clay-700">
              Delete all
            </button>
          )}
        </div>
        {confirmAll && (
          <div className="flex items-center gap-2 rounded-xl bg-clay-50 px-2.5 py-2 text-xs text-clay-700 ring-1 ring-clay-100">
            <span className="flex-1">Delete all {conversations.length} conversations?</span>
            <button onClick={() => { setConfirmAll(false); onDeleteAll(); }} className="rounded-md bg-clay-600 px-2 py-1 font-medium text-surface hover:bg-clay-700">
              Delete all
            </button>
            <button onClick={() => setConfirmAll(false)} className="rounded-md px-1.5 py-1 text-ink-soft hover:bg-surface">Cancel</button>
          </div>
        )}
        <div className="scrollbar-soft -mx-1 min-h-0 flex-1 space-y-1 overflow-y-auto px-1 py-1">
          {conversations.length === 0 && (
            <p className="flex items-center gap-2 px-2 py-3 text-xs text-ink-faint">
              <MessagesSquare className="h-4 w-4" /> Your conversations are saved here.
            </p>
          )}
          {conversations.map((c) => (
            <ConversationItem
              key={c.id}
              c={c}
              active={current?.id === c.id}
              disabled={busy || !!loading}
              onOpen={() => onOpen(c.id)}
              onDelete={() => onDelete(c.id)}
            />
          ))}
        </div>
      </section>

      {providers.length > 0 && (
        <section className="space-y-2">
          <h3 className="px-1 text-[11px] font-semibold uppercase tracking-wider text-ink-faint">Model</h3>
          <ProviderPicker providers={providers} value={provider} onChange={onProvider} disabled={busy || !!loading} />
        </section>
      )}

      <ThemePicker />

      <div className="space-y-3">
        {current && (
          <div className="space-y-2 rounded-xl border border-line bg-surface p-3 text-xs text-ink-soft">
            <div className="flex justify-between gap-2"><span className="text-ink-faint">Model</span><span className="truncate font-mono">{current.settings.model}</span></div>
            {current.settings.endpoint && (
              <div className="flex justify-between gap-2"><span className="text-ink-faint">Endpoint</span><span className="truncate" title={current.settings.endpoint}>{current.settings.endpoint}</span></div>
            )}
            <div className="flex justify-between"><span className="text-ink-faint">Reasoning</span><span title="Chosen per question, up to this level">adaptive · up to {current.settings.effort}</span></div>
            <div className="flex justify-between"><span className="text-ink-faint">Steps</span><span title="Sized to each question, up to this many tool calls">adaptive · up to {current.settings.max_tool_calls}</span></div>
            <div className="flex justify-between border-t border-line pt-2">
              <span className="text-ink-faint">Conversation cost</span>
              <span className="text-right font-medium tabular text-ink">
                {costs.length ? costs.map(([cur, v]) => <span key={cur} className="block">{fmtMoney(v, cur)}</span>) : fmtMoney(0, current.settings.currency)}
              </span>
            </div>
          </div>
        )}
        {current && (
          <div className="grid grid-cols-2 gap-2">
            <button
              onClick={onNewChat}
              disabled={busy || !!loading}
              title="Start a fresh conversation on the same data"
              className="flex items-center justify-center gap-1.5 rounded-xl border border-line bg-surface px-2 py-2 text-xs text-ink-soft transition hover:bg-wash disabled:opacity-50"
            >
              {loading === "newchat" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plus className="h-3.5 w-3.5" />} New chat
            </button>
            <a
              href={api.exportUrl(current.id)}
              title="Download the whole conversation as an HTML file"
              className="flex items-center justify-center gap-1.5 rounded-xl border border-line bg-surface px-2 py-2 text-xs text-ink-soft transition hover:bg-wash"
            >
              <Download className="h-3.5 w-3.5" /> Export
            </a>
          </div>
        )}
        {session.required && (
          <button
            onClick={() => api.logout().finally(() => window.dispatchEvent(new Event(SIGNED_OUT)))}
            className="flex w-full items-center justify-center gap-1.5 rounded-xl px-2 py-1.5 text-xs text-ink-faint transition hover:bg-wash hover:text-ink-soft"
          >
            <LogOut className="h-3.5 w-3.5" /> Sign out
          </button>
        )}
        <p className="flex items-start gap-1.5 px-1 text-[11px] leading-snug text-ink-faint">
          <ShieldCheck className="mt-px h-3.5 w-3.5 shrink-0" />
          Read-only SQL, sandboxed Python, and every number checked against query results.
        </p>
      </div>
    </aside>
  );
}

// ------------------------------------------------------------------ welcome
export function Welcome({
  demos,
  loading,
  formats,
  onDemo,
  onFiles,
  datasets,
  keepUploads,
  onKeepUploads,
  onDataset,
  onRenameDataset,
  onDeleteDataset,
}: {
  demos: Demo[];
  loading: string | null;
  formats?: string[];
  onDemo: (id: string) => void;
  onFiles: (f: File[]) => void;
  datasets: SavedDataset[];
  keepUploads: boolean;
  onKeepUploads: (v: boolean) => void;
  onDataset: (id: string) => void;
  onRenameDataset: (id: string, name: string) => void;
  onDeleteDataset: (id: string) => void;
}) {
  const how = [
    { t: "Plans the analysis", d: "Breaks your question into checks before touching the data." },
    { t: "Runs SQL & Python", d: "Writes its own queries, reads errors and fixes them." },
    { t: "Charts & HTML reports", d: "Ask for a report and it designs one you can restyle in plain words." },
  ];
  return (
    <div className="mx-auto w-full max-w-3xl px-6 pt-16 pb-24">
      <div className="animate-rise">
        <p className="mb-3 text-sm font-medium text-moss-600">Kavya's data analyst</p>
        <TypedHeadline
          className="font-display text-[2.6rem] font-medium leading-[1.1] tracking-[-0.02em] text-ink"
          first="Ask your data a question."
          cycle={[
            "Get the answer, and the working.",
            "See every query it runs.",
            "Find what changed, and why.",
            "Get a report you can restyle.",
          ]}
        />
        <p className="mt-4 max-w-xl text-[15px] leading-relaxed text-ink-soft">
          Upload a spreadsheet, CSV, JSON, Parquet or database file and ask something like{" "}
          <em>“Why did revenue drop in Q3?”</em> or <em>“Analyse this and give me an HTML report”</em>. The agent plans,
          queries, digs into what stands out, and returns charts and a report you can verify step by step. Every
          conversation is saved, so you can come back to it.
        </p>
      </div>

      <SavedDatasets
        datasets={datasets}
        loading={loading}
        onOpen={onDataset}
        onRename={onRenameDataset}
        onDelete={onDeleteDataset}
      />

      {datasets.length > 0 && (
        <h2 className="mt-10 -mb-7 text-[11px] font-semibold tracking-wider text-ink-faint uppercase">Demo datasets</h2>
      )}
      <div className="mt-10 grid gap-3 sm:grid-cols-3">
        {demos.map((d, i) => {
          const Icon = DEMO_ICON[d.id] ?? Database;
          return (
            <button
              key={d.id}
              onClick={() => onDemo(d.id)}
              disabled={!!loading}
              style={{ animationDelay: `${80 + i * 60}ms` }}
              className="group animate-rise flex flex-col rounded-2xl border border-line bg-surface p-4 text-left shadow-soft transition hover:-translate-y-0.5 hover:border-moss-200 hover:shadow-lift"
            >
              <span className="mb-4 flex h-9 w-9 items-center justify-center rounded-xl bg-moss-50 text-moss-600 transition group-hover:bg-moss-600 group-hover:text-surface">
                {loading === d.id ? <Loader2 className="h-4 w-4 animate-spin" /> : <Icon className="h-4 w-4" />}
              </span>
              <span className="text-sm font-semibold text-ink">{d.title}</span>
              <span className="mt-0.5 text-xs text-ink-faint">{d.subtitle}</span>
              <span className="mt-4 border-t border-line pt-3 text-[13px] italic text-ink-soft">“{d.questions[0]}”</span>
            </button>
          );
        })}
      </div>

      <div className="mt-3">
        <UploadButton onFiles={onFiles} busy={loading === "upload"} formats={formats} variant="hero" />
        <label className="mt-2 flex w-fit cursor-pointer items-center gap-2 px-1 text-xs text-ink-soft select-none">
          <input
            type="checkbox"
            checked={keepUploads}
            onChange={(e) => onKeepUploads(e.target.checked)}
            className="h-3.5 w-3.5 rounded accent-moss-600"
          />
          <span>
            Save uploads to <span className="font-medium">Your datasets</span> to reuse them in future chats
          </span>
        </label>
      </div>

      <div className="mt-12 grid gap-6 sm:grid-cols-3">
        {how.map((h) => (
          <div key={h.t} className="flex gap-2.5">
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-moss-500" />
            <div>
              <div className="text-sm font-medium text-ink">{h.t}</div>
              <div className="mt-0.5 text-[13px] leading-snug text-ink-faint">{h.d}</div>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ profile
export function ProfilePanel({ session, defaultOpen }: { session: ConversationInfo; defaultOpen: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  const [tab, setTab] = useState<"columns" | "preview">("columns");
  const [ti, setTi] = useState(0);
  const t = session.tables[Math.min(ti, session.tables.length - 1)];
  const date = t.columns.find((c) => c.kind === "date");
  const missing = t.columns.filter((c) => c.nulls > 0).length;
  const totalRows = session.tables.reduce((n, x) => n + x.rows, 0);
  const chips = [
    session.tables.length > 1 ? `${session.tables.length} tables` : null,
    `${(session.tables.length > 1 ? totalRows : t.rows).toLocaleString()} rows`,
    session.tables.length > 1 ? null : `${t.columns.length} columns`,
    date && session.tables.length === 1 ? `${String(date.min).slice(0, 10)} → ${String(date.max).slice(0, 10)}` : null,
    session.tables.length > 1 ? null : missing ? `${missing} with missing values` : "no missing values",
  ].filter(Boolean) as string[];
  const columnsFrame = {
    columns: ["column", "type", "missing", "distinct", "range / values"],
    rows: t.columns.map((c) => [
      c.original ? `${c.name}  (“${c.original}”)` : c.name,
      c.type.toLowerCase(),
      c.nulls ? `${c.null_pct}%` : "—",
      c.distinct,
      c.values ? c.values.slice(0, 6).join(", ") + (c.values.length > 6 ? ", …" : "")
        : c.min !== undefined ? `${fmtCell(typeof c.min === "string" ? c.min.slice(0, 10) : c.min)} … ${fmtCell(typeof c.max === "string" ? c.max.slice(0, 10) : c.max ?? null)}`
        : (c.examples ?? []).join(", "),
    ]),
  };

  return (
    <section className="animate-rise rounded-2xl border border-line bg-surface shadow-soft">
      <button onClick={() => setOpen(!open)} className="flex w-full items-center gap-3 px-5 py-4 text-left" aria-expanded={open}>
        <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-moss-50 text-moss-600">
          <Database className="h-4 w-4" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline gap-2">
            <span className="font-display text-lg font-medium text-ink">{session.name}</span>
            <span className="truncate font-mono text-xs text-ink-faint">{session.tables.map((x) => x.table).join(", ")}</span>
          </div>
          <div className="mt-1 flex flex-wrap gap-1.5">
            {chips.map((c) => (
              <span key={c} className="rounded-full bg-wash px-2 py-0.5 text-[11px] text-ink-soft">{c}</span>
            ))}
          </div>
        </div>
        <ChevronDown className={`h-4 w-4 shrink-0 text-ink-faint transition ${open ? "rotate-180" : ""}`} />
      </button>
      {open && (
        <div className="space-y-4 border-t border-line px-5 py-4">
          <div className="space-y-1 text-sm leading-relaxed text-ink-soft">
            {session.summary.split("\n\n").map((p, i) => <p key={i}>{inline(p)}</p>)}
          </div>
          {session.tables.length > 1 && (
            <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="Tables">
              {session.tables.map((x, i) => (
                <button key={x.table} role="tab" aria-selected={i === ti} onClick={() => setTi(i)}
                  className={`rounded-lg border px-2.5 py-1 font-mono text-xs transition ${
                    i === ti ? "border-moss-200 bg-moss-50 text-moss-700" : "border-line text-ink-soft hover:bg-wash"}`}>
                  {x.table} <span className="text-ink-faint">· {x.rows.toLocaleString()}</span>
                </button>
              ))}
            </div>
          )}
          {(t.source || t.notes?.length) && (
            <p className="text-xs text-ink-faint">
              {t.source && <>From <span className="font-mono">{t.source}</span>. </>}
              {t.notes?.join(". ")}
            </p>
          )}
          <div className="flex w-fit gap-1 rounded-lg bg-wash p-1 text-xs font-medium">
            {(["columns", "preview"] as const).map((k) => (
              <button key={k} onClick={() => setTab(k)}
                className={`rounded-md px-3 py-1 capitalize transition ${tab === k ? "bg-surface text-ink shadow-soft" : "text-ink-faint hover:text-ink"}`}>
                {k}
              </button>
            ))}
          </div>
          <DataTable frame={tab === "columns" ? columnsFrame : t.preview} maxHeight={300} />
        </div>
      )}
    </section>
  );
}

// ------------------------------------------------------------------ composer
export function Composer({
  onSend,
  disabled,
  onStop,
  stopping = false,
  suggestions,
  placeholder,
}: {
  onSend: (q: string) => void;
  disabled: boolean;
  onStop?: () => void;
  stopping?: boolean;
  suggestions: string[];
  placeholder: string;
}) {
  const [value, setValue] = useState("");
  const ref = useRef<HTMLTextAreaElement>(null);
  const send = (q = value) => {
    const text = q.trim();
    if (!text || disabled) return;
    onSend(text);
    setValue("");
    if (ref.current) ref.current.style.height = "auto";
  };
  return (
    <div className="pointer-events-none sticky bottom-0 bg-gradient-to-t from-paper via-paper/95 to-transparent pt-8 pb-5">
      <div className="pointer-events-auto mx-auto w-full max-w-6xl px-6 xl:px-10">
        {suggestions.length > 0 && (
          <div className="mb-3 flex flex-wrap gap-2">
            {suggestions.map((s) => (
              <button key={s} onClick={() => send(s)} disabled={disabled}
                className="rounded-full border border-line bg-surface px-3.5 py-1.5 text-sm text-ink-soft shadow-soft transition hover:border-moss-200 hover:bg-moss-50 hover:text-moss-700 disabled:opacity-50">
                {s}
              </button>
            ))}
          </div>
        )}
        <div className="flex items-end gap-2 rounded-2xl border border-line-strong bg-surface p-2 pl-4 shadow-lift transition focus-within:border-moss-500">
          <textarea
            ref={ref}
            rows={1}
            value={value}
            disabled={disabled}
            placeholder={placeholder}
            onChange={(e) => {
              setValue(e.target.value);
              e.target.style.height = "auto";
              e.target.style.height = Math.min(e.target.scrollHeight, 160) + "px";
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                send();
              }
            }}
            className="max-h-40 min-h-[2.25rem] flex-1 resize-none bg-transparent py-1.5 text-[15px] text-ink outline-none placeholder:text-ink-faint disabled:opacity-60"
          />
          {disabled && onStop ? (
            <button
              onClick={onStop}
              disabled={stopping}
              aria-label={stopping ? "Stopping" : "Stop"}
              title={stopping ? "Stopping after the current step…" : "Stop (Esc)"}
              className="flex h-9 shrink-0 items-center justify-center gap-1.5 rounded-xl bg-ink px-3 text-xs font-medium text-surface transition hover:bg-clay-700 disabled:bg-line-strong disabled:text-ink-soft"
            >
              {stopping ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin" /> Stopping…
                </>
              ) : (
                <>
                  <Square className="h-3 w-3 fill-current" /> Stop
                </>
              )}
            </button>
          ) : (
            <button
              onClick={() => send()}
              disabled={disabled || !value.trim()}
              aria-label="Ask"
              className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-moss-600 text-surface transition hover:bg-moss-700 disabled:bg-line-strong"
            >
              {disabled ? <Loader2 className="h-4 w-4 animate-spin" /> : <ArrowUp className="h-4 w-4" strokeWidth={2.4} />}
            </button>
          )}
        </div>
        <p className="mt-2 text-center text-[11px] text-ink-faint">
          Only query results (never the full file) are sent to the model. Check important numbers before acting on them.
        </p>
      </div>
    </div>
  );
}
