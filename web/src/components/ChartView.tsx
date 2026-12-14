import { useMemo, useState } from "react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell as PieCell,
  Legend,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { BarChart3, Table2 } from "lucide-react";
import type { Cell, Chart } from "../api";
import { SERIES, compact, fmtCell } from "../format";
import { DataTable } from "./DataTable";

const MAX_SERIES = SERIES.length;
const GRID = "var(--color-line)";
const AXIS = { fontSize: 11, fill: "var(--color-ink-faint)" };

function axisTick(v: unknown): string {
  if (typeof v === "number") return Math.abs(v) >= 10_000 ? compact(v) : v.toLocaleString("en-US");
  const s = String(v ?? "");
  return /^\d{4}-\d{2}-\d{2}T/.test(s) ? s.slice(0, 10) : s.length > 16 ? s.slice(0, 15) + "…" : s;
}

/** Long -> wide when the chart splits series by a colour column. Colour follows the entity. */
function shape(chart: Chart): { rows: Record<string, Cell>[]; series: string[]; dropped: number } {
  if (!chart.color) return { rows: chart.data, series: chart.y, dropped: 0 };
  const y = chart.y[0];
  const order: string[] = [];
  const byX = new Map<string, Record<string, Cell>>();
  for (const r of chart.data) {
    const key = String(r[chart.color]);
    if (!order.includes(key)) order.push(key);
    const xv = String(r[chart.x]);
    if (!byX.has(xv)) byX.set(xv, { [chart.x]: r[chart.x] });
    byX.get(xv)![key] = r[y];
  }
  return { rows: [...byX.values()], series: order.slice(0, MAX_SERIES), dropped: Math.max(0, order.length - MAX_SERIES) };
}

function ChartTooltip({ active, payload, label }: { active?: boolean; payload?: any[]; label?: unknown }) {
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-lg border border-line bg-surface px-3 py-2 text-xs shadow-lift">
      {label !== undefined && <div className="mb-1 font-medium text-ink">{axisTick(label)}</div>}
      {payload.map((p) => (
        <div key={p.dataKey ?? p.name} className="flex items-center gap-2 text-ink-soft">
          <span className="h-2 w-2 rounded-full" style={{ background: p.color ?? p.payload?.fill }} />
          <span>{p.name}</span>
          <span className="ml-auto pl-3 font-medium tabular text-ink">{fmtCell(p.value as Cell)}</span>
        </div>
      ))}
    </div>
  );
}

export function ChartView({ chart }: { chart: Chart }) {
  const [table, setTable] = useState(false);
  const { rows, series, dropped } = useMemo(() => shape(chart), [chart]);
  const multi = series.length > 1;
  const common = { data: rows, margin: { top: 8, right: 12, bottom: 4, left: 4 } };
  const tooltip = <Tooltip content={<ChartTooltip />} cursor={{ fill: "color-mix(in srgb, var(--color-ink) 6%, transparent)", stroke: GRID }} />;
  const legend = multi ? <Legend iconType="circle" iconSize={8} wrapperStyle={{ fontSize: 12, color: "var(--color-ink-soft)", paddingTop: 4 }} /> : null;
  const yAxis = <YAxis tick={AXIS} tickFormatter={axisTick} axisLine={false} tickLine={false} width={52} />;
  const xAxis = <XAxis dataKey={chart.x} tick={AXIS} tickFormatter={axisTick} axisLine={{ stroke: GRID }} tickLine={false} minTickGap={8} />;
  const grid = <CartesianGrid stroke={GRID} vertical={false} />;

  let body: React.ReactNode;
  switch (chart.chart_type) {
    case "line":
      body = (
        <LineChart {...common}>
          {grid}
          {xAxis}
          {yAxis}
          {tooltip}
          {legend}
          {series.map((s, i) => (
            <Line key={s} type="linear" dataKey={s} name={s} stroke={SERIES[i]} strokeWidth={2} dot={false}
                  activeDot={{ r: 4, stroke: "var(--color-surface)", strokeWidth: 2 }} strokeLinecap="round" />
          ))}
        </LineChart>
      );
      break;
    case "area":
      body = (
        <AreaChart {...common}>
          {grid}
          {xAxis}
          {yAxis}
          {tooltip}
          {legend}
          {series.map((s, i) => (
            <Area key={s} type="linear" dataKey={s} name={s} stroke={SERIES[i]} strokeWidth={2} fill={SERIES[i]}
                  fillOpacity={0.1} activeDot={{ r: 4, stroke: "var(--color-surface)", strokeWidth: 2 }} />
          ))}
        </AreaChart>
      );
      break;
    case "scatter":
      body = (
        <ScatterChart {...common}>
          <CartesianGrid stroke={GRID} />
          <XAxis dataKey={chart.x} type="number" name={chart.x} tick={AXIS} tickFormatter={axisTick} axisLine={{ stroke: GRID }} tickLine={false} />
          <YAxis dataKey={series[0]} type="number" name={series[0]} tick={AXIS} tickFormatter={axisTick} axisLine={false} tickLine={false} width={52} />
          {tooltip}
          <Scatter data={rows} fill={SERIES[0]} stroke="var(--color-surface)" strokeWidth={2} />
        </ScatterChart>
      );
      break;
    case "pie":
      body = (
        <PieChart>
          {tooltip}
          <Legend iconType="circle" iconSize={8} wrapperStyle={{ fontSize: 12, color: "var(--color-ink-soft)" }} />
          <Pie data={rows.slice(0, MAX_SERIES)} dataKey={series[0]} nameKey={chart.x} innerRadius="55%" outerRadius="85%"
               stroke="var(--color-surface)" strokeWidth={2} paddingAngle={1}>
            {rows.slice(0, MAX_SERIES).map((_, i) => <PieCell key={i} fill={SERIES[i]} />)}
          </Pie>
        </PieChart>
      );
      break;
    case "horizontal_bar":
      body = (
        <BarChart {...common} layout="vertical" barGap={2}>
          <CartesianGrid stroke={GRID} horizontal={false} />
          <XAxis type="number" tick={AXIS} tickFormatter={axisTick} axisLine={false} tickLine={false} />
          <YAxis type="category" dataKey={chart.x} tick={AXIS} tickFormatter={axisTick} axisLine={{ stroke: GRID }} tickLine={false} width={110} />
          {tooltip}
          {legend}
          {series.map((s, i) => (
            <Bar key={s} dataKey={s} name={s} fill={SERIES[i]} maxBarSize={24} radius={[0, 4, 4, 0]} />
          ))}
        </BarChart>
      );
      break;
    default:
      body = (
        <BarChart {...common} barGap={2}>
          {grid}
          <XAxis dataKey={chart.x} tick={AXIS} tickFormatter={axisTick} axisLine={{ stroke: GRID }} tickLine={false}
                 interval={0} angle={rows.length > 6 ? -35 : 0} textAnchor={rows.length > 6 ? "end" : "middle"}
                 height={rows.length > 6 ? 56 : 30} />
          {yAxis}
          {tooltip}
          {legend}
          {series.map((s, i) => (
            <Bar key={s} dataKey={s} name={s} fill={SERIES[i]} maxBarSize={24} radius={[4, 4, 0, 0]} />
          ))}
        </BarChart>
      );
  }

  const tableFrame = { columns: Object.keys(chart.data[0] ?? {}), rows: chart.data.map((r) => Object.values(r)) };
  const height = chart.chart_type === "horizontal_bar" ? Math.min(420, Math.max(220, rows.length * 30 + 60)) : 260;

  return (
    <figure className="rounded-xl border border-line bg-surface p-4">
      <figcaption className="mb-3 flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="text-sm font-medium leading-snug text-ink">{chart.title}</div>
          <div className="mt-0.5 text-xs text-ink-faint">
            {chart.y_label ?? series.join(", ")} · from <span className="font-mono">{chart.result_id}</span>
            {dropped > 0 && ` · showing ${MAX_SERIES} of ${MAX_SERIES + dropped} series (all in table)`}
          </div>
        </div>
        <button
          onClick={() => setTable((t) => !t)}
          className="flex shrink-0 items-center gap-1 rounded-md border border-line px-2 py-1 text-xs text-ink-soft transition hover:bg-wash"
          aria-label={table ? "Show chart" : "Show data table"}
        >
          {table ? <BarChart3 className="h-3.5 w-3.5" /> : <Table2 className="h-3.5 w-3.5" />}
          {table ? "Chart" : "Table"}
        </button>
      </figcaption>
      {table ? (
        <DataTable frame={tableFrame} maxHeight={height} />
      ) : (
        <div style={{ height }}>
          <ResponsiveContainer width="100%" height="100%">
            {body as React.ReactElement}
          </ResponsiveContainer>
        </div>
      )}
    </figure>
  );
}
