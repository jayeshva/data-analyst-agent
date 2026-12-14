import { useEffect, useRef, useState } from "react";
import { BookmarkCheck, BookmarkPlus, Check, Database, Loader2, Pencil, Search, Trash2, X } from "lucide-react";
import type { ConversationInfo, SavedDataset } from "../api";
import { ago, compact } from "../format";

/** "Your datasets" on the start screen: saved uploads, each one click from a new chat. */
export function SavedDatasets({
  datasets,
  loading,
  onOpen,
  onRename,
  onDelete,
}: {
  datasets: SavedDataset[];
  loading: string | null;
  onOpen: (id: string) => void;
  onRename: (id: string, name: string) => void;
  onDelete: (id: string) => void;
}) {
  const [all, setAll] = useState(false);
  if (!datasets.length) return null;
  const card = (d: SavedDataset, open = onOpen) => (
    <DatasetCard
      key={d.id}
      d={d}
      busy={loading === `dataset:${d.id}`}
      disabled={!!loading}
      onOpen={() => open(d.id)}
      onRename={(n) => onRename(d.id, n)}
      onDelete={() => onDelete(d.id)}
    />
  );
  return (
    <section className="mt-10">
      <div className="mb-3 flex items-baseline justify-between">
        <h2 className="text-[11px] font-semibold tracking-wider text-ink-faint uppercase">Your datasets</h2>
        {datasets.length > RECENT ? (
          <button onClick={() => setAll(true)} className="text-xs font-medium text-moss-600 hover:text-moss-700">
            View all {datasets.length} →
          </button>
        ) : (
          <span className="text-xs text-ink-faint">Start a new chat on saved data</span>
        )}
      </div>
      {/* newest first: only the latest few here, the rest in the popup */}
      <div className="grid gap-3 sm:grid-cols-2">{datasets.slice(0, RECENT).map((d) => card(d))}</div>
      {all && (
        <AllDatasets
          datasets={datasets}
          onClose={() => setAll(false)}
          render={(d) =>
            card(d, (id) => {
              setAll(false);
              onOpen(id);
            })
          }
        />
      )}
    </section>
  );
}

const RECENT = 2;

/** Popup with every saved dataset: searchable, scrolls inside, closes on Esc or backdrop click. */
function AllDatasets({
  datasets,
  onClose,
  render,
}: {
  datasets: SavedDataset[];
  onClose: () => void;
  render: (d: SavedDataset) => React.ReactNode;
}) {
  const [q, setQ] = useState("");
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const key = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", key);
    box.current?.querySelector("input")?.focus();
    return () => window.removeEventListener("keydown", key);
  }, [onClose]);
  const term = q.trim().toLowerCase();
  const shown = term
    ? datasets.filter((d) => d.name.toLowerCase().includes(term) || d.files.some((f) => f.toLowerCase().includes(term)))
    : datasets;
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center p-4 pt-[10vh]" role="dialog" aria-modal="true" aria-label="Your datasets">
      <div className="absolute inset-0 bg-ink/25 backdrop-blur-[2px]" onClick={onClose} />
      <div ref={box} className="animate-rise relative flex max-h-[75vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-line bg-surface shadow-lift">
        <div className="flex items-center gap-3 border-b border-line px-5 py-4">
          <div className="min-w-0 flex-1">
            <h2 className="text-sm font-semibold text-ink">Your datasets</h2>
            <p className="text-xs text-ink-faint">{datasets.length} saved · newest first · click one to start a chat</p>
          </div>
          <button onClick={onClose} className="rounded-lg p-1.5 text-ink-faint hover:bg-wash hover:text-ink" aria-label="Close">
            <X className="h-4 w-4" />
          </button>
        </div>
        {datasets.length > 5 && (
          <div className="border-b border-line px-5 py-2.5">
            <label className="flex items-center gap-2 rounded-lg bg-paper px-3 ring-1 ring-line focus-within:ring-moss-500">
              <Search className="h-3.5 w-3.5 text-ink-faint" />
              <input
                value={q}
                onChange={(e) => setQ(e.target.value)}
                placeholder="Search by name or file"
                className="w-full bg-transparent py-2 text-sm text-ink outline-none placeholder:text-ink-faint"
              />
            </label>
          </div>
        )}
        <div className="scrollbar-soft space-y-2 overflow-y-auto p-4">
          {shown.length ? shown.map(render) : <p className="py-6 text-center text-sm text-ink-faint">No dataset matches “{q}”.</p>}
        </div>
      </div>
    </div>
  );
}

function DatasetCard({
  d,
  busy,
  disabled,
  onOpen,
  onRename,
  onDelete,
}: {
  d: SavedDataset;
  busy: boolean;
  disabled: boolean;
  onOpen: () => void;
  onRename: (name: string) => void;
  onDelete: () => void;
}) {
  const [mode, setMode] = useState<"idle" | "rename" | "confirm">("idle");
  const [name, setName] = useState(d.name);
  const files = d.files.length === 1 ? d.files[0] : `${d.files.length} files`;

  if (mode === "confirm")
    return (
      <div className="flex items-center gap-2 rounded-2xl bg-clay-50 px-4 py-3 text-sm text-clay-700 ring-1 ring-clay-100">
        <span className="min-w-0 flex-1 truncate">Delete “{d.name}”? Chats made from it keep their data.</span>
        <button onClick={onDelete} className="rounded-md bg-clay-600 px-2 py-1 text-xs font-medium text-surface hover:bg-clay-700">
          Delete
        </button>
        <button onClick={() => setMode("idle")} className="rounded-md px-1.5 py-1 text-xs text-ink-soft hover:bg-surface">
          Cancel
        </button>
      </div>
    );

  return (
    <div className="group animate-rise flex items-center gap-3 rounded-2xl border border-line bg-surface p-3 shadow-soft transition hover:border-moss-200 hover:shadow-lift">
      <button onClick={onOpen} disabled={disabled || mode === "rename"} className="flex min-w-0 flex-1 items-center gap-3 text-left">
        <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-stream-50 text-stream-600 transition group-hover:bg-moss-600 group-hover:text-surface">
          {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Database className="h-4 w-4" />}
        </span>
        <span className="min-w-0 flex-1">
          {mode === "rename" ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (name.trim()) onRename(name.trim());
                setMode("idle");
              }}
              onClick={(e) => e.stopPropagation()}
              className="flex items-center gap-1"
            >
              <input
                autoFocus
                value={name}
                onChange={(e) => setName(e.target.value)}
                onKeyDown={(e) => e.key === "Escape" && setMode("idle")}
                maxLength={120}
                className="w-full rounded-md border border-line bg-paper px-2 py-1 text-sm text-ink outline-none focus:border-moss-500"
              />
              <button type="submit" className="rounded-md p-1 text-moss-600 hover:bg-moss-50" aria-label="Save name">
                <Check className="h-4 w-4" />
              </button>
              <button type="button" onClick={() => setMode("idle")} className="rounded-md p-1 text-ink-faint hover:bg-wash" aria-label="Cancel">
                <X className="h-4 w-4" />
              </button>
            </form>
          ) : (
            <span className="block truncate text-sm font-semibold text-ink" title={d.name}>
              {d.name}
            </span>
          )}
          <span className="mt-0.5 block truncate text-xs text-ink-faint" title={d.files.join(", ")}>
            {d.tables} {d.tables === 1 ? "table" : "tables"} · {compact(d.rows)} rows · {files} · saved {ago(d.created_at)}
          </span>
        </span>
      </button>
      {mode === "idle" && (
        <div className="flex shrink-0 gap-0.5 opacity-0 transition group-focus-within:opacity-100 group-hover:opacity-100">
          <button onClick={() => setMode("rename")} className="rounded-md p-1.5 text-ink-faint hover:bg-wash hover:text-ink" aria-label="Rename" title="Rename">
            <Pencil className="h-3.5 w-3.5" />
          </button>
          <button onClick={() => setMode("confirm")} className="rounded-md p-1.5 text-ink-faint hover:bg-clay-50 hover:text-clay-700" aria-label="Delete" title="Delete">
            <Trash2 className="h-3.5 w-3.5" />
          </button>
        </div>
      )}
    </div>
  );
}

/** Header button: keep this chat's uploaded data in "Your datasets". */
export function SaveDatasetButton({ current, onSave }: { current: ConversationInfo; onSave: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  if (!current.can_save) return null;
  if (current.saved_dataset)
    return (
      <span className="flex shrink-0 items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs text-moss-600" title="This data is in Your datasets">
        <BookmarkCheck className="h-4 w-4" /> Saved
      </span>
    );
  return (
    <button
      onClick={async () => {
        setBusy(true);
        try {
          await onSave();
        } finally {
          setBusy(false);
        }
      }}
      disabled={busy}
      title="Keep this data in Your datasets, to start new chats on it later"
      className="flex shrink-0 items-center gap-1.5 rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs font-medium text-ink-soft transition hover:border-moss-200 hover:bg-moss-50 hover:text-moss-700 disabled:opacity-60"
    >
      {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <BookmarkPlus className="h-3.5 w-3.5" />} Save dataset
    </button>
  );
}
