// Typed client for the FastAPI backend (src/analyst/server.py).

export type Cell = string | number | boolean | null;

export interface Frame {
  columns: string[];
  rows: Cell[][];
}

export interface ColumnProfile {
  name: string;
  type: string;
  kind: "number" | "date" | "text" | "bool";
  nulls: number;
  null_pct: number;
  distinct: number;
  min?: string | number;
  max?: string | number;
  mean?: number;
  values?: string[];
  examples?: string[];
  original?: string;
}

export interface TableInfo {
  table: string;
  rows: number;
  columns: ColumnProfile[];
  source?: string | null;
  notes?: string[];
  preview: Frame;
}

export type ProviderId = "anthropic" | "gemini" | "sarvam";

export interface ProviderInfo {
  id: ProviderId;
  label: string;
  model: string;
  effort: string;
  currency: string;
  available: boolean;
  key_hint: string;
}

export interface SessionSettings {
  provider: ProviderId;
  provider_label: string;
  model: string;
  effort: string;
  currency: string;
  max_tool_calls: number;
  endpoint?: string;
}

export interface ConversationSummary {
  id: string;
  title: string;
  dataset: string;
  provider: ProviderId;
  created_at: string;
  updated_at: string;
  turns: number;
}

/** A saved turn: the question and every event streamed while answering it (or a notice). */
export interface SavedTurn {
  id: string;
  kind?: "notice";
  text?: string;
  question?: string;
  events?: StreamEvent[];
  created_at: string;
  provider?: string;
  model?: string;
}

export interface ConversationInfo {
  id: string;
  title: string;
  name: string; // dataset
  summary: string;
  tables: TableInfo[];
  questions: string[];
  settings: SessionSettings;
  costs: Record<string, number>;
  turns: SavedTurn[];
  can_save: boolean; // uploaded data (demos are always available)
  saved_dataset: string | null; // id in "Your datasets", if this data is saved there
}

export interface SavedDataset {
  id: string;
  name: string;
  tables: number;
  rows: number;
  files: string[];
  size_mb: number;
  created_at: string;
}

export interface Demo {
  id: string;
  title: string;
  subtitle: string;
  questions: string[];
  size_mb: number;
}

export interface Chart {
  id: string;
  result_id: string;
  chart_type: "bar" | "horizontal_bar" | "line" | "area" | "scatter" | "pie";
  x: string;
  y: string[];
  color: string | null;
  title: string;
  y_label: string | null;
  data: Record<string, Cell>[];
}

export interface Report {
  answerable: boolean;
  headline: string;
  drivers: { finding: string; evidence: string[] }[];
  caveats: string[];
  next_questions: string[];
  chart_ids: string[];
  title?: string;
  details?: string;
  html_report_id?: string;
}

export interface HtmlReportInfo {
  id: string;
  title: string;
  grounding: { ok: boolean; checked: string[]; ungrounded: string[] };
  revises: string | null;
  created_at: string;
  chars: number;
}

export type StreamEvent =
  | { kind: "thinking"; text: string }
  | { kind: "text"; text: string }
  | { kind: "warning"; message: string }
  | { kind: "budget"; steps: number; effort: string; label: string }
  | { kind: "budget_extended"; steps: number }
  | { kind: "error"; message: string }
  | { kind: "tool_call"; id: string; name: string; input: Record<string, unknown>; step: number }
  | {
      kind: "tool_result";
      id: string;
      name: string;
      content: string;
      is_error: boolean;
      result?: Frame & { id: string; sql?: string; total_rows: number; truncated: boolean; elapsed_ms: number };
      python?: { ok: boolean; stdout: string; error: string | null; elapsed_ms: number };
      chart?: Chart;
      html_report?: HtmlReportInfo;
    }
  | { kind: "report"; report: Report; charts: Chart[]; grounding: { ok: boolean; checked: string[]; ungrounded: string[] } }
  | { kind: "saved"; title: string }
  | { kind: "delta"; channel: "thinking" | "text"; text: string }
  | {
      kind: "done";
      turn_id?: string;
      stop: "completed" | "text_only" | "step_limit" | "refusal" | "api_error" | "stopped";
      tool_calls: number;
      llm_calls: number;
      budget?: number; // tool calls this question was given (adaptive)
      effort?: string; // reasoning effort used for this question
      elapsed_s: number;
      cost: number;
      currency: string;
      provider?: string;
      model?: string;
      session_costs?: Record<string, number>;
      final_text: string;
    };

export type ReportEvent = Extract<StreamEvent, { kind: "report" }>;
export type DoneEvent = Extract<StreamEvent, { kind: "done" }>;

/** Whether this server asks for a password (set by the sign-in gate in main.tsx). */
export const session = { required: false };

/** Fired when the server says the session ended, so the app can show the sign-in screen. */
export const SIGNED_OUT = "analyst:signed-out";

async function json<T>(res: Response): Promise<T> {
  if (res.status === 401 && session.required) window.dispatchEvent(new Event(SIGNED_OUT));
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (body?.detail) msg = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* not JSON */
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

const post = (url: string, body: unknown) =>
  fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export const api = {
  auth: () => fetch("/api/auth").then((r) => json<{ required: boolean; ok: boolean }>(r)),

  login: (password: string) => post("/api/login", { password }).then((r) => json<{ ok: boolean }>(r)),

  logout: () => fetch("/api/logout", { method: "POST" }).then((r) => json<{ ok: boolean }>(r)),

  demos: () => fetch("/api/demos").then((r) => json<Demo[]>(r)),

  providers: () => fetch("/api/providers").then((r) => json<{ default: ProviderId; providers: ProviderInfo[] }>(r)),

  formats: () => fetch("/api/formats").then((r) => json<{ extensions: string[]; max_upload_mb: number }>(r)),

  conversations: () => fetch("/api/conversations").then((r) => json<ConversationSummary[]>(r)),

  conversation: (id: string) => fetch(`/api/conversations/${id}`).then((r) => json<ConversationInfo>(r)),

  openDemo: (demo: string, provider: ProviderId) =>
    post("/api/conversations", { demo, provider }).then((r) => json<ConversationInfo>(r)),

  newChat: (copyFrom: string, provider: ProviderId) =>
    post("/api/conversations", { copy_from: copyFrom, provider }).then((r) => json<ConversationInfo>(r)),

  stop: (id: string) => post(`/api/conversations/${id}/stop`, {}).then((r) => json<{ stopping: boolean }>(r)),

  datasets: () => fetch("/api/datasets").then((r) => json<SavedDataset[]>(r)),

  saveDataset: (conversationId: string, name?: string) =>
    post("/api/datasets", { conversation_id: conversationId, name }).then((r) => json<SavedDataset>(r)),

  renameDataset: (id: string, name: string) =>
    fetch(`/api/datasets/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    }).then((r) => json<SavedDataset>(r)),

  deleteDataset: (id: string) => fetch(`/api/datasets/${id}`, { method: "DELETE" }).then((r) => json<{ ok: boolean }>(r)),

  openDataset: (dataset: string, provider: ProviderId) =>
    post("/api/conversations", { dataset, provider }).then((r) => json<ConversationInfo>(r)),

  upload: (files: File[], provider: ProviderId, save = false) => {
    const body = new FormData();
    files.forEach((f) => body.append("files", f));
    body.append("provider", provider);
    body.append("save", String(save));
    return fetch("/api/conversations/upload", { method: "POST", body }).then((r) => json<ConversationInfo>(r));
  },

  switchProvider: (id: string, provider: ProviderId) =>
    post(`/api/conversations/${id}/provider`, { provider }).then((r) => json<{ settings: SessionSettings; turns: SavedTurn[] }>(r)),

  rename: (id: string, title: string) =>
    fetch(`/api/conversations/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title }),
    }).then((r) => json<{ ok: boolean }>(r)),

  remove: (id: string) => fetch(`/api/conversations/${id}`, { method: "DELETE" }).then((r) => json<{ ok: boolean }>(r)),

  removeAll: () => fetch("/api/conversations", { method: "DELETE" }).then((r) => json<{ deleted: number }>(r)),

  htmlReportUrl: (id: string, rid: string, download = false) =>
    `/api/conversations/${id}/html/${rid}${download ? "?download=1" : ""}`,

  exportUrl: (id: string, turn?: string) =>
    `/api/conversations/${id}/report.html?download=1${turn ? `&turn=${turn}` : ""}`,

  /** POSTs the question and calls onEvent for each Server-Sent Event as it arrives. */
  async ask(id: string, question: string, onEvent: (e: StreamEvent) => void, signal?: AbortSignal) {
    const res = await fetch(`/api/conversations/${id}/ask`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
      signal,
    });
    if (!res.ok || !res.body) await json(res);
    const reader = res.body!.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buffer.indexOf("\n\n")) >= 0) {
        const chunk = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        const line = chunk.split("\n").find((l) => l.startsWith("data: "));
        if (line) onEvent(JSON.parse(line.slice(6)) as StreamEvent);
      }
    }
  },
};
