import { Fragment, type ReactNode } from "react";
import type { Cell } from "./api";

// Categorical series colours, in fixed order. Validated with the dataviz palette checker on the
// #fffdf8 surface: lightness band, chroma floor, colour-blind separation, contrast all pass.
// Values live in index.css (--series-1..6) so each theme can supply its own.
export const SERIES = [1, 2, 3, 4, 5, 6].map((n) => `var(--series-${n})`);

export function fmtCell(v: Cell): string {
  if (v === null || v === undefined) return "—";
  if (typeof v === "boolean") return v ? "true" : "false";
  if (typeof v === "number") {
    if (Number.isInteger(v)) return v.toLocaleString("en-US");
    const abs = Math.abs(v);
    return v.toLocaleString("en-US", { maximumFractionDigits: abs >= 100 ? 2 : abs >= 1 ? 3 : 4 });
  }
  // ISO timestamps at midnight -> plain dates
  if (/^\d{4}-\d{2}-\d{2}T00:00:00(\.000)?Z?$/.test(v)) return v.slice(0, 10);
  return v;
}

export function compact(v: number): string {
  return Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(v);
}

export function fmtMoney(amount: number, currency: string): string {
  const sym = currency === "USD" ? "$" : currency === "INR" ? "₹" : `${currency} `;
  return `${sym}${amount.toFixed(amount !== 0 && Math.abs(amount) < 0.01 ? 4 : 3)}`;
}

export function ago(iso: string): string {
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  if (s < 7 * 86400) return `${Math.floor(s / 86400)} d ago`;
  return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

export function fmtDuration(s: number): string {
  if (s < 60) return `${Math.round(s)}s`;
  return `${Math.floor(s / 60)}m ${Math.round(s % 60)}s`;
}

/** Inline markdown: **bold**, *italic* and `code` only. Returns React nodes, never HTML. */
export function inline(text: string): ReactNode {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`|(?<![\w*])\*[^*\s][^*]*\*(?![\w*]))/g);
  return parts.map((p, i) => {
    if (p.startsWith("**") && p.endsWith("**") && p.length > 4)
      return <strong key={i} className="font-semibold text-ink">{p.slice(2, -2)}</strong>;
    if (p.startsWith("`") && p.endsWith("`") && p.length > 2)
      return (
        <code key={i} className="rounded bg-wash px-1 py-0.5 font-mono text-[0.85em] text-ink">
          {p.slice(1, -1)}
        </code>
      );
    if (p.startsWith("*") && p.endsWith("*") && p.length > 2) return <em key={i}>{p.slice(1, -1)}</em>;
    return <Fragment key={i}>{p}</Fragment>;
  });
}

const TABLE_SEP = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;
const RULE = /^\s*([-*_])(\s*\1){2,}\s*$/;
const isRow = (line: string) => /^\s*\|.*\|\s*$/.test(line);
const NUMERIC_CELL = /^[-−+]?[$€£₹]?\s?[\d.,]+\s?(%|pp|[kKmMbB]|bn|x)?$/;

function cells(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split(/(?<!\\)\|/)
    .map((c) => c.trim().replace(/\\\|/g, "|"));
}

function MdTable({ head, align, rows }: { head: string[]; align: ("left" | "right" | "center" | null)[]; rows: string[][] }) {
  // columns with no explicit alignment: right-align when every value is a number
  const numeric = head.map((_, i) => rows.every((r) => !r[i] || NUMERIC_CELL.test(r[i].replace(/\*\*/g, ""))));
  const cls = (i: number) => {
    const a = align[i] ?? (numeric[i] ? "right" : "left");
    return a === "right" ? "text-right tabular" : a === "center" ? "text-center" : "text-left";
  };
  return (
    <div className="scrollbar-soft my-1 max-w-full overflow-x-auto rounded-lg border border-line">
      <table className="w-max min-w-full border-collapse text-[13px]">
        <thead className="bg-wash">
          <tr>
            {head.map((h, i) => (
              <th key={i} className={`whitespace-nowrap px-3 py-2 font-medium text-ink-soft ${cls(i)}`}>
                {inline(h)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, ri) => (
            <tr key={ri} className="border-t border-line/70 odd:bg-surface even:bg-paper/40">
              {head.map((_, i) => (
                <td key={i} className={`px-3 py-1.5 text-ink-soft ${cls(i)} ${i === 0 ? "" : "whitespace-nowrap"}`}>
                  {inline(r[i] ?? "")}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Block markdown: headings, paragraphs, bullet and numbered lists, tables and rules. Never HTML. */
export function Markdown({ text, className = "" }: { text: string; className?: string }) {
  const blocks: ReactNode[] = [];
  const lines = text.trim().split("\n");
  let list: { ordered: boolean; items: string[] } | null = null;
  const flush = () => {
    if (!list) return;
    const Tag = list.ordered ? "ol" : "ul";
    blocks.push(
      <Tag key={blocks.length} className={`${list.ordered ? "list-decimal" : "list-disc"} space-y-1 pl-5 marker:text-ink-faint`}>
        {list.items.map((it, i) => (
          <li key={i}>{inline(it)}</li>
        ))}
      </Tag>,
    );
    list = null;
  };
  for (let n = 0; n < lines.length; n++) {
    const line = lines[n].trimEnd();

    // table: consecutive pipe rows (blank lines between them tolerated), usually with a |---| row
    if (isRow(line)) {
      const group: string[] = [];
      let m = n;
      while (m < lines.length) {
        if (isRow(lines[m]) || TABLE_SEP.test(lines[m])) group.push(lines[m++]);
        else if (!lines[m].trim() && m + 1 < lines.length && (isRow(lines[m + 1]) || TABLE_SEP.test(lines[m + 1]))) m++;
        else break;
      }
      const sepAt = group.findIndex((l) => TABLE_SEP.test(l));
      const body = group.filter((l) => !TABLE_SEP.test(l));
      if (body.length >= 2 || sepAt === 1) {
        flush();
        const head = cells(body[0]);
        const align: ("left" | "right" | "center" | null)[] =
          sepAt >= 0
            ? cells(group[sepAt]).map((c) =>
                c.startsWith(":") && c.endsWith(":") ? "center" : c.endsWith(":") ? "right" : c.startsWith(":") ? "left" : null,
              )
            : head.map(() => null);
        blocks.push(<MdTable key={blocks.length} head={head} align={align} rows={body.slice(1).map(cells)} />);
        n = m - 1;
        continue;
      }
    }
    if (RULE.test(line)) {
      flush();
      blocks.push(<hr key={blocks.length} className="my-1 border-line" />);
      continue;
    }
    const bullet = line.match(/^\s*[-*•]\s+(.*)$/);
    const num = line.match(/^\s*\d+[.)]\s+(.*)$/);
    if (bullet || num) {
      const ordered = !!num;
      if (!list || list.ordered !== ordered) {
        flush();
        list = { ordered, items: [] };
      }
      list.items.push((bullet ?? num)![1]);
      continue;
    }
    flush();
    if (!line.trim()) continue;
    const h = line.match(/^(#{1,4})\s+(.*)$/);
    if (h) {
      const size = h[1].length <= 2 ? "text-base" : "text-[15px]";
      blocks.push(
        <p key={blocks.length} className={`${size} pt-2 font-semibold text-ink first:pt-0`} role="heading" aria-level={h[1].length + 1}>
          {inline(h[2].replace(/^\*\*(.*)\*\*$/, "$1"))}
        </p>,
      );
      continue;
    }
    blocks.push(<p key={blocks.length}>{inline(line)}</p>);
  }
  flush();
  return <div className={`min-w-0 space-y-2 ${className}`}>{blocks}</div>;
}

const SQL_KW =
  /\b(SELECT|FROM|WHERE|GROUP BY|ORDER BY|HAVING|LIMIT|WITH|AS|AND|OR|NOT|IN|IS|NULL|CASE|WHEN|THEN|ELSE|END|JOIN|LEFT|RIGHT|INNER|OUTER|ON|UNION|ALL|DISTINCT|FILTER|OVER|PARTITION BY|BETWEEN|LIKE|DESC|ASC|COUNT|SUM|AVG|MIN|MAX|ROUND|COALESCE|CAST|DATE_TRUNC|STRFTIME|YEAR|MONTH|QUARTER|NULLIF)\b/gi;

/** Light SQL highlighting: keywords, strings, numbers and comments. */
export function SqlCode({ sql }: { sql: string }) {
  const tokens = sql.split(/('(?:[^']|'')*'|--[^\n]*|\b\d+(?:\.\d+)?\b)/g);
  return (
    <>
      {tokens.map((t, i) => {
        if (t.startsWith("'")) return <span key={i} className="text-clay-700">{t}</span>;
        if (t.startsWith("--")) return <span key={i} className="text-ink-faint italic">{t}</span>;
        if (/^\d/.test(t)) return <span key={i} className="text-stream-600">{t}</span>;
        const pieces = t.split(SQL_KW);
        return (
          <Fragment key={i}>
            {pieces.map((p, j) =>
              j % 2 === 1 ? (
                <span key={j} className="font-semibold text-moss-700">
                  {p.toUpperCase()}
                </span>
              ) : (
                p
              ),
            )}
          </Fragment>
        );
      })}
    </>
  );
}
