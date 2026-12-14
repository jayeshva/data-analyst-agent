import { useState } from "react";
import { ArrowUpRight, CircleCheck, CircleAlert, Info, Clock, Coins, Download, ExternalLink, FileCode2, Footprints, PanelTopClose, PanelTopOpen } from "lucide-react";
import { api, type DoneEvent, type HtmlReportInfo, type ReportEvent } from "../api";
import { Markdown, fmtDuration, fmtMoney, inline } from "../format";
import { ChartView } from "./ChartView";

function Stats({ done }: { done: DoneEvent }) {
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-faint">
      <span className="flex items-center gap-1" title="Tool calls used, of the budget this question was given">
        <Footprints className="h-3.5 w-3.5" />
        {done.budget ? `${done.tool_calls} of ${done.budget} steps` : `${done.tool_calls} steps`}
      </span>
      {done.effort && <span title="Reasoning effort chosen for this question">{done.effort} effort</span>}
      <span className="flex items-center gap-1"><Clock className="h-3.5 w-3.5" />{fmtDuration(done.elapsed_s)}</span>
      <span className="flex items-center gap-1"><Coins className="h-3.5 w-3.5" />{fmtMoney(done.cost, done.currency)}</span>
      {done.model && <span className="font-mono text-[11px]">{done.model}</span>}
    </div>
  );
}

export function ReportCard({
  report: ev,
  done,
  onAsk,
  onEvidence,
  disabled,
}: {
  report: ReportEvent;
  done?: DoneEvent;
  onAsk: (q: string) => void;
  onEvidence: (resultId: string) => void;
  disabled: boolean;
}) {
  const { report: r, charts, grounding: g } = ev;
  return (
    <article className="animate-rise overflow-hidden rounded-2xl border border-line bg-surface shadow-soft">
      {!r.answerable && (
        <div className="flex items-center gap-2 border-b border-clay-100 bg-clay-50 px-6 py-2.5 text-sm font-medium text-clay-700">
          <CircleAlert className="h-4 w-4" /> The data can't fully answer this question
        </div>
      )}
      <div className="space-y-6 p-6">
        {r.title && <div className="text-xs font-semibold uppercase tracking-wider text-moss-600">{r.title}</div>}
        <h2 className="font-display text-[1.45rem] font-medium leading-snug tracking-[-0.01em] text-ink">{inline(r.headline)}</h2>

        {r.drivers.length > 0 && (
          <ol className="space-y-3">
            {r.drivers.map((d, i) => (
              <li key={i} className="flex gap-3">
                <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-moss-50 font-display text-sm font-semibold text-moss-600">
                  {i + 1}
                </span>
                <div className="min-w-0 flex-1 text-[15px] leading-relaxed text-ink-soft">
                  {inline(d.finding)}
                  {d.evidence.map((id) => (
                    <button
                      key={id}
                      onClick={() => onEvidence(id)}
                      title="Show the query behind this finding"
                      className="ml-1.5 inline-flex translate-y-[-1px] items-center rounded border border-line bg-paper px-1.5 py-px font-mono text-[11px] text-ink-faint transition hover:border-moss-200 hover:bg-moss-50 hover:text-moss-700"
                    >
                      {id}
                    </button>
                  ))}
                </div>
              </li>
            ))}
          </ol>
        )}

        {charts.length > 0 && (
          <div className={`grid gap-4 ${charts.length > 1 ? "md:grid-cols-2" : ""}`}>
            {charts.map((c) => (
              <ChartView key={c.id} chart={c} />
            ))}
          </div>
        )}

        {r.details && <Markdown text={r.details} className="text-[15px] leading-relaxed text-ink-soft" />}

        {r.caveats.length > 0 && (
          <div className="rounded-xl bg-wash px-4 py-3">
            <div className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-ink-faint">
              <Info className="h-3.5 w-3.5" /> Caveats & definitions
            </div>
            <ul className="list-disc space-y-1 pl-5 text-sm text-ink-soft marker:text-ink-faint">
              {r.caveats.map((c, i) => (
                <li key={i}>{inline(c)}</li>
              ))}
            </ul>
          </div>
        )}
      </div>

      <footer className="flex flex-wrap items-center justify-between gap-3 border-t border-line bg-paper/60 px-6 py-3">
        {g.ok ? (
          <span className="flex items-center gap-1.5 text-xs font-medium text-moss-600">
            <CircleCheck className="h-4 w-4" />
            {g.checked.length ? `All ${g.checked.length} numbers traced to query results` : "No numbers to check"}
          </span>
        ) : (
          <span className="flex items-center gap-1.5 text-xs font-medium text-clay-700" title="These numbers did not match any value the agent was shown">
            <CircleAlert className="h-4 w-4" />
            {g.ungrounded.length} of {g.checked.length} numbers not traced: {g.ungrounded.join(", ")}
          </span>
        )}
        {done && <Stats done={done} />}
      </footer>

      {r.next_questions.length > 0 && (
        <div className="flex flex-wrap gap-2 border-t border-line px-6 py-4">
          {r.next_questions.map((q) => (
            <button
              key={q}
              disabled={disabled}
              onClick={() => onAsk(q)}
              className="group flex items-center gap-1.5 rounded-full border border-line bg-surface px-3.5 py-1.5 text-sm text-ink-soft transition hover:border-moss-200 hover:bg-moss-50 hover:text-moss-700 disabled:opacity-50"
            >
              {q}
              <ArrowUpRight className="h-3.5 w-3.5 text-ink-faint transition group-hover:text-moss-600" />
            </button>
          ))}
        </div>
      )}
    </article>
  );
}

export function TextAnswer({ text, done }: { text: string; done?: DoneEvent }) {
  return (
    <article className="animate-rise space-y-4 rounded-2xl border border-line bg-surface p-6 shadow-soft">
      <Markdown text={text} className="text-[15px] leading-relaxed text-ink-soft" />
      {done && <Stats done={done} />}
    </article>
  );
}

/** An HTML report the agent designed itself. Previewed in a sandboxed frame (no scripts). */
export function HtmlReportCard({
  conversationId,
  report,
  earlier,
  defaultOpen,
}: {
  conversationId: string;
  report: HtmlReportInfo;
  earlier: HtmlReportInfo[];
  defaultOpen: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const g = report.grounding;
  const url = api.htmlReportUrl(conversationId, report.id);
  return (
    <article className="animate-rise overflow-hidden rounded-2xl border border-line bg-surface shadow-soft">
      <div className="flex flex-wrap items-center gap-3 px-5 py-4">
        <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-ochre-100 text-ochre-600">
          <FileCode2 className="h-4 w-4" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="truncate font-medium text-ink">{report.title}</div>
          <div className="text-xs text-ink-faint">
            HTML report <span className="font-mono">{report.id}</span>
            {report.revises && <> · revision of <span className="font-mono">{report.revises}</span></>}
            {" · "}
            {g.ok ? (
              <span className="text-moss-600">{g.checked.length ? `all ${g.checked.length} numbers traced` : "no numbers to check"}</span>
            ) : (
              <span className="text-clay-700" title={g.ungrounded.join(", ")}>{g.ungrounded.length} numbers not traced</span>
            )}
          </div>
        </div>
        <div className="flex items-center gap-1.5">
          <button onClick={() => setOpen(!open)} className="flex items-center gap-1 rounded-lg border border-line px-2.5 py-1.5 text-xs text-ink-soft transition hover:bg-wash">
            {open ? <PanelTopClose className="h-3.5 w-3.5" /> : <PanelTopOpen className="h-3.5 w-3.5" />} {open ? "Hide" : "Preview"}
          </button>
          <a href={url} target="_blank" rel="noopener" className="flex items-center gap-1 rounded-lg border border-line px-2.5 py-1.5 text-xs text-ink-soft transition hover:bg-wash">
            <ExternalLink className="h-3.5 w-3.5" /> Open
          </a>
          <a href={api.htmlReportUrl(conversationId, report.id, true)} className="flex items-center gap-1 rounded-lg bg-moss-600 px-2.5 py-1.5 text-xs font-medium text-surface transition hover:bg-moss-700">
            <Download className="h-3.5 w-3.5" /> Download
          </a>
        </div>
      </div>
      {open && (
        <iframe
          title={report.title}
          src={url}
          sandbox=""
          className="block h-[560px] w-full resize-y border-t border-line bg-white"
        />
      )}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-line bg-paper/60 px-5 py-2.5 text-xs text-ink-faint">
        <span>Want changes? Ask, e.g. “make it dark”, “use our brand colours”, “add a table of top customers”.</span>
        {earlier.length > 0 && (
          <span className="ml-auto">
            Earlier:{" "}
            {earlier.map((e) => (
              <a key={e.id} href={api.htmlReportUrl(conversationId, e.id)} target="_blank" rel="noopener" className="ml-1 font-mono text-ink-soft underline-offset-2 hover:underline">
                {e.id}
              </a>
            ))}
          </span>
        )}
      </div>
    </article>
  );
}
