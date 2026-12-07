"use client";
// One result rendered as a KPI, a chart, a heatmap, a pivot or a table — shared by dashboards, SQL Studio, the AI analyst
// and the BI explorer. `series` splits the values by one or two more columns (one coloured series per member).
import React from "react";
import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Line, LineChart, Pie, PieChart, ResponsiveContainer, Scatter, ScatterChart,
  Tooltip, XAxis, YAxis,
} from "recharts";
import { Legend, SERIES } from "@/components/charts";
import { DataTable, EmptyState, cn } from "@/components/ui";
import { compact } from "@/lib/format";
import type { SqlColumn, WidgetType } from "@/lib/types";

const AXIS = { stroke: "rgb(var(--orbit-subtle))", fontSize: 10, tickLine: false, axisLine: false } as const;
const TIP = { contentStyle: { background: "rgb(var(--orbit-card))", border: "1px solid rgb(var(--orbit-border))", borderRadius: 8, fontSize: 11 }, labelStyle: { color: "rgb(var(--orbit-nav))" } };
export const PALETTE = [...SERIES, "#A78BFA", "#38BDF8", "#FB7185", "#FBBF24", "#34D399", "#F472B6", "#94A3B8"];
const MAX_SERIES = 10; // more members are summed into "Others"
const OTHERS = "Others";
const fmt = (v: unknown) => (typeof v === "number" ? v.toLocaleString(undefined, { maximumFractionDigits: 2 }) : String(v ?? "—"));
const label = (v: unknown) => (v === null || v === undefined ? "null" : String(v));

export const isNumeric = (c?: SqlColumn) => !!c && (c.type === "integer" || c.type === "double");

/** Sensible default axes for a result: first date/text column as X, first numeric column(s) as Y. */
export function defaultAxes(columns: SqlColumn[]): { x: string | null; y: string[] } {
  const dims = columns.filter((c) => !isNumeric(c));
  const x = (dims.find((c) => c.type === "date" || c.type === "timestamp") ?? dims[0] ?? null)?.name ?? null;
  const technical = /(^id$|_id$|_key$|_sk$)/i;
  return { x, y: columns.filter((c) => isNumeric(c) && c.name !== x && !technical.test(c.name)).slice(0, 2).map((c) => c.name) };
}

export function csvOf(columns: SqlColumn[], rows: unknown[][]): string {
  const esc = (v: unknown) => (v === null || v === undefined ? "" : /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v));
  return [columns.map((c) => esc(c.name)).join(","), ...rows.map((r) => r.map(esc).join(","))].join("\n");
}

export function downloadCsv(name: string, columns: SqlColumn[], rows: unknown[][]) {
  const url = URL.createObjectURL(new Blob([csvOf(columns, rows)], { type: "text/csv;charset=utf-8" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = `${name.replace(/[^\w-]+/g, "_") || "data"}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

/** Long result (x, series…, value) → one row per x with one key per series member; small members grouped in "Others". */
export function pivotSeries(rows: unknown[][], xi: number, si: number[], yi: number): { data: Record<string, unknown>[]; keys: string[] } {
  const totals = new Map<string, number>();
  const keyOf = (r: unknown[]) => si.map((i) => label(r[i])).join(" · ");
  for (const r of rows) totals.set(keyOf(r), (totals.get(keyOf(r)) ?? 0) + Math.abs(Number(r[yi]) || 0));
  const ranked = [...totals.entries()].sort((a, b) => b[1] - a[1]).map(([k]) => k);
  const kept = new Set(ranked.slice(0, MAX_SERIES));
  const keys = ranked.length > MAX_SERIES ? [...ranked.slice(0, MAX_SERIES), OTHERS] : ranked;
  const byX = new Map<string, Record<string, unknown>>();
  for (const r of rows) {
    const x = label(r[xi]);
    const o = byX.get(x) ?? { __x: x };
    const k = kept.has(keyOf(r)) ? keyOf(r) : OTHERS;
    o[k] = (Number(o[k]) || 0) + (Number(r[yi]) || 0);
    byX.set(x, o);
  }
  return { data: [...byX.values()], keys };
}

export function WidgetChart({ type, columns, rows, x, y, series, height = 240 }: {
  type: WidgetType; columns: SqlColumn[]; rows: unknown[][]; x?: string | null; y?: string[]; series?: string | string[] | null; height?: number;
}) {
  if (!columns.length) return <EmptyState title="No data" />;
  const axes = defaultAxes(columns);
  const has = (n: string) => columns.some((c) => c.name === n);
  const xName = x && has(x) ? x : axes.x;
  const ys = (y && y.length ? y : axes.y).filter(has);
  const split = (Array.isArray(series) ? series : series ? [series] : []).filter((s) => has(s) && s !== xName).slice(0, 2);
  const idx = (n: string) => columns.findIndex((c) => c.name === n);
  if (type === "table") return <DataTable columns={columns.map((c) => c.name)} rows={rows.slice(0, 500)} maxHeight={`${height}px`} />;
  if (type === "kpi") return <KpiBlock columns={columns} rows={rows} ys={ys} height={height} />;
  if (!ys.length) return <EmptyState title="Nothing numeric to plot" description="Choose a numeric column for the values, or show a table." />;
  if (type === "pivot") return <PivotTable rows={rows} x={xName} split={split} ys={ys} idx={idx} height={height} />;
  if (type === "heatmap") return <Heatmap rows={rows} x={xName} split={split} y={ys[0]} idx={idx} height={height} />;

  if (type === "pie" || type === "donut") {
    const yk = ys[0];
    const totals = new Map<string, number>();
    rows.forEach((r) => {
      const k = xName ? label(r[idx(xName)]) : yk;
      totals.set(k, (totals.get(k) ?? 0) + (Number(r[idx(yk)]) || 0));
    });
    const ranked = [...totals.entries()].sort((a, b) => b[1] - a[1]);
    const slices = ranked.slice(0, MAX_SERIES).map(([name, value]) => ({ name, value }));
    if (ranked.length > MAX_SERIES) slices.push({ name: OTHERS, value: ranked.slice(MAX_SERIES).reduce((s, [, v]) => s + v, 0) });
    const sum = slices.reduce((s, p) => s + p.value, 0) || 1;
    return (
      <div>
        <ResponsiveContainer width="100%" height={height}>
          <PieChart>
            <Pie data={slices} dataKey="value" nameKey="name" innerRadius={type === "donut" ? "55%" : 0} outerRadius="80%" isAnimationActive={false} stroke="rgb(var(--orbit-card))">
              {slices.map((_, i) => <Cell key={i} fill={PALETTE[i % PALETTE.length]} />)}
            </Pie>
            <Tooltip {...TIP} formatter={(v: number) => `${fmt(v)} (${((100 * v) / sum).toFixed(1)}%)`} />
          </PieChart>
        </ResponsiveContainer>
        <Legend items={slices.map((d, i) => ({ label: `${d.name} · ${((100 * d.value) / sum).toFixed(0)}%`, color: PALETTE[i % PALETTE.length] }))} />
      </div>
    );
  }
  if (type === "scatter") {
    const [a, b] = ys.length >= 2 ? ys : [xName || ys[0], ys[0]];
    const groups = split.length ? pivotPoints(rows, split.map(idx), idx(a), idx(b)) : [{ key: b, pts: rows.slice(0, 1000).map((r) => ({ x: r[idx(a)], y: r[idx(b)] })) }];
    return (
      <div>
        <ResponsiveContainer width="100%" height={height}>
          <ScatterChart margin={{ top: 8, right: 8, left: 0, bottom: 8 }}>
            <CartesianGrid stroke="rgb(var(--orbit-border))" strokeDasharray="3 3" />
            <XAxis type="number" dataKey="x" name={a} {...AXIS} tickFormatter={(v) => compact(v)} />
            <YAxis type="number" dataKey="y" name={b} {...AXIS} width={56} tickFormatter={(v) => compact(v)} />
            <Tooltip {...TIP} />
            {groups.map((g, i) => <Scatter key={g.key} name={g.key} data={g.pts} fill={PALETTE[i % PALETTE.length]} fillOpacity={0.75} isAnimationActive={false} />)}
          </ScatterChart>
        </ResponsiveContainer>
        {groups.length > 1 && <Legend items={groups.map((g, i) => ({ label: g.key, color: PALETTE[i % PALETTE.length] }))} />}
      </div>
    );
  }

  // bar / line / area families: one series per measure, or (with a split) one series per member of the split columns
  let data: Record<string, unknown>[];
  let keys: string[];
  if (split.length && xName) {
    ({ data, keys } = pivotSeries(rows.slice(0, 5000), idx(xName), split.map(idx), idx(ys[0])));
  } else {
    data = rows.slice(0, 500).map((r) => {
      const o: Record<string, unknown> = { __x: xName ? label(r[idx(xName)]) : "" };
      ys.forEach((n) => { o[n] = r[idx(n)]; });
      return o;
    });
    keys = ys;
  }
  const stacked = type === "bar_stacked" || type === "area_stacked";
  const horizontal = type === "bar_horizontal";
  const color = (i: number) => (keys[i] === OTHERS ? "#94A3B8" : PALETTE[i % PALETTE.length]);
  const legend = keys.length > 1 && <Legend items={keys.map((k, i) => ({ label: k, color: color(i) }))} />;
  const tooltip = <Tooltip cursor={{ fill: "rgb(var(--orbit-overlay) / 0.04)", stroke: "rgb(var(--orbit-border-strong))" }} {...TIP} formatter={(v: number) => fmt(v)} />;

  if (horizontal) {
    const h = Math.max(height, Math.min(1400, data.length * (keys.length > 1 ? 26 : 22) + 40));
    return (
      <div>
        <ResponsiveContainer width="100%" height={h}>
          <BarChart data={data} layout="vertical" margin={{ top: 0, right: 16, left: 0, bottom: 0 }} barCategoryGap={4}>
            <CartesianGrid stroke="rgb(var(--orbit-border))" strokeDasharray="3 3" horizontal={false} />
            <XAxis type="number" {...AXIS} tickFormatter={(v) => compact(v)} />
            <YAxis type="category" dataKey="__x" {...AXIS} width={140} interval={0} tickFormatter={(s: string) => (s.length > 22 ? `${s.slice(0, 21)}…` : s)} />
            {tooltip}
            {keys.map((k, i) => <Bar key={k} dataKey={k} fill={color(i)} stackId={split.length ? "s" : undefined} radius={split.length ? 0 : [0, 3, 3, 0]} isAnimationActive={false} />)}
          </BarChart>
        </ResponsiveContainer>
        {legend}
      </div>
    );
  }
  const Chart = type === "line" ? LineChart : type === "area" || type === "area_stacked" ? AreaChart : BarChart;
  return (
    <div>
      <ResponsiveContainer width="100%" height={height}>
        <Chart data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
          <CartesianGrid stroke="rgb(var(--orbit-border))" strokeDasharray="3 3" vertical={false} />
          <XAxis dataKey="__x" {...AXIS} interval="preserveStartEnd" minTickGap={20} />
          <YAxis {...AXIS} width={56} tickFormatter={(v) => compact(v)} />
          {tooltip}
          {keys.map((n, i) => type === "line"
            ? <Line key={n} dataKey={n} stroke={color(i)} strokeWidth={2} dot={data.length < 40} connectNulls isAnimationActive={false} />
            : type === "area" || type === "area_stacked"
              ? <Area key={n} dataKey={n} stroke={color(i)} fill={color(i)} fillOpacity={stacked ? 0.55 : 0.15} strokeWidth={2} stackId={stacked ? "s" : undefined} isAnimationActive={false} />
              : <Bar key={n} dataKey={n} fill={color(i)} radius={stacked ? 0 : [3, 3, 0, 0]} stackId={stacked ? "s" : undefined} isAnimationActive={false} />)}
        </Chart>
      </ResponsiveContainer>
      {legend}
    </div>
  );
}

function pivotPoints(rows: unknown[][], si: number[], ai: number, bi: number) {
  const groups = new Map<string, { x: unknown; y: unknown }[]>();
  rows.slice(0, 2000).forEach((r) => {
    const k = si.map((i) => label(r[i])).join(" · ");
    groups.set(k, [...(groups.get(k) ?? []), { x: r[ai], y: r[bi] }]);
  });
  return [...groups.entries()].slice(0, MAX_SERIES).map(([key, pts]) => ({ key, pts }));
}

function KpiBlock({ columns, rows, ys, height }: { columns: SqlColumn[]; rows: unknown[][]; ys: string[]; height: number }) {
  const list = (ys.length ? ys : [columns.find(isNumeric)?.name ?? columns[0].name]).slice(0, 4);
  return (
    <div className={cn("grid gap-3 items-center", list.length > 1 ? "grid-cols-2" : "grid-cols-1")} style={{ minHeight: Math.min(height, 140) }}>
      {list.map((col) => {
        const v = rows[0]?.[columns.findIndex((c) => c.name === col)];
        return (
          <div key={col} className="flex flex-col items-center justify-center text-center">
            <div className="text-3xl font-bold text-orbit-text">{fmt(v)}</div>
            <div className="text-[11px] text-orbit-muted mt-1">{col}{rows.length > 1 ? ` · first of ${rows.length} rows` : ""}</div>
          </div>
        );
      })}
    </div>
  );
}

/** Rows = x (and the 2nd split column), columns = the 1st split column (or the measures), with totals. */
function PivotTable({ rows, x, split, ys, idx, height }: { rows: unknown[][]; x: string | null; split: string[]; ys: string[]; idx: (n: string) => number; height: number }) {
  const rowKeys = [x, ...split.slice(1)].filter(Boolean) as string[];
  const colKey = split[0];
  const rk = (r: unknown[]) => rowKeys.map((k) => label(r[idx(k)])).join(" · ");
  const cols = colKey ? [...new Set(rows.map((r) => label(r[idx(colKey)])))].sort() : ys;
  const cells = new Map<string, Map<string, number>>();
  for (const r of rows) {
    const row = cells.get(rk(r)) ?? new Map<string, number>();
    if (colKey) row.set(label(r[idx(colKey)]), (row.get(label(r[idx(colKey)])) ?? 0) + (Number(r[idx(ys[0])]) || 0));
    else ys.forEach((y) => row.set(y, (row.get(y) ?? 0) + (Number(r[idx(y)]) || 0)));
    cells.set(rk(r), row);
  }
  const rowNames = [...cells.keys()];
  const colTotal = (c: string) => rowNames.reduce((s, r) => s + (cells.get(r)?.get(c) ?? 0), 0);
  const max = Math.max(1, ...rowNames.flatMap((r) => cols.map((c) => Math.abs(cells.get(r)?.get(c) ?? 0))));
  const showTotals = !!colKey || ys.length === 1;
  return (
    <div className="overflow-auto rounded-lg border border-orbit-border" style={{ maxHeight: Math.max(height, 240) }}>
      <table className="w-full text-[11px] tabular-nums">
        <thead className="sticky top-0 bg-orbit-panel z-10">
          <tr>
            <th className="text-left px-2.5 py-2 font-semibold text-orbit-subtle border-b border-orbit-border sticky left-0 bg-orbit-panel">{rowKeys.join(" · ") || "—"}{colKey ? ` ╲ ${colKey}` : ""}</th>
            {cols.map((c) => <th key={c} className="text-right px-2.5 py-2 font-semibold text-orbit-subtle border-b border-orbit-border whitespace-nowrap">{c}</th>)}
            {showTotals && colKey && <th className="text-right px-2.5 py-2 font-semibold text-orbit-text border-b border-orbit-border">Total</th>}
          </tr>
        </thead>
        <tbody>
          {rowNames.map((r) => {
            const total = cols.reduce((s, c) => s + (cells.get(r)?.get(c) ?? 0), 0);
            return (
              <tr key={r} className="hover:bg-orbit-overlay/[0.03]">
                <td className="px-2.5 py-1.5 text-orbit-text border-b border-orbit-border/60 whitespace-nowrap sticky left-0 bg-orbit-card">{r}</td>
                {cols.map((c) => {
                  const v = cells.get(r)?.get(c);
                  return <td key={c} className="text-right px-2.5 py-1.5 border-b border-orbit-border/60 text-orbit-text"
                    style={v ? { background: `rgb(var(--orbit-purple) / ${(0.05 + (0.3 * Math.abs(v)) / max).toFixed(3)})` } : undefined}>{v === undefined ? "" : fmt(v)}</td>;
                })}
                {showTotals && colKey && <td className="text-right px-2.5 py-1.5 border-b border-orbit-border/60 font-semibold text-orbit-text">{fmt(total)}</td>}
              </tr>
            );
          })}
        </tbody>
        {showTotals && rowNames.length > 1 && (
          <tfoot className="sticky bottom-0 bg-orbit-panel">
            <tr>
              <td className="px-2.5 py-2 font-semibold text-orbit-text sticky left-0 bg-orbit-panel">Total</td>
              {cols.map((c) => <td key={c} className="text-right px-2.5 py-2 font-semibold text-orbit-text">{fmt(colTotal(c))}</td>)}
              {colKey && <td className="text-right px-2.5 py-2 font-bold text-orbit-text">{fmt(cols.reduce((s, c) => s + colTotal(c), 0))}</td>}
            </tr>
          </tfoot>
        )}
      </table>
    </div>
  );
}

/** Colour grid: rows = the split column(s), columns = x, colour intensity = value. */
function Heatmap({ rows, x, split, y, idx, height }: { rows: unknown[][]; x: string | null; split: string[]; y: string; idx: (n: string) => number; height: number }) {
  if (!x) return <EmptyState title="Choose an axis" description="A heatmap needs a column for its columns and another one for its rows." />;
  const xs = [...new Set(rows.map((r) => label(r[idx(x)])))];
  const rk = (r: unknown[]) => (split.length ? split.map((s) => label(r[idx(s)])).join(" · ") : y);
  const cells = new Map<string, number>();
  rows.forEach((r) => cells.set(`${rk(r)}\u0000${label(r[idx(x)])}`, (cells.get(`${rk(r)}\u0000${label(r[idx(x)])}`) ?? 0) + (Number(r[idx(y)]) || 0)));
  const ys = [...new Set(rows.map(rk))];
  const vals = [...cells.values()];
  const lo = Math.min(...vals);
  const hi = Math.max(...vals);
  const t = (v: number) => (hi === lo ? 0.6 : (v - lo) / (hi - lo));
  return (
    <div className="overflow-auto" style={{ maxHeight: Math.max(height, 240) }}>
      <table className="text-[10px] tabular-nums border-separate" style={{ borderSpacing: 2 }}>
        <thead>
          <tr>
            <th />
            {xs.map((c) => <th key={c} className="px-1 py-1 font-medium text-orbit-subtle whitespace-nowrap">{c}</th>)}
          </tr>
        </thead>
        <tbody>
          {ys.map((r) => (
            <tr key={r}>
              <td className="pr-2 text-right text-orbit-muted whitespace-nowrap max-w-[180px] truncate" title={r}>{r}</td>
              {xs.map((c) => {
                const v = cells.get(`${r}\u0000${c}`);
                return (
                  <td key={c} title={`${r} · ${c}: ${v === undefined ? "—" : fmt(v)}`}
                    className={cn("min-w-[44px] h-8 px-1 text-center rounded", v !== undefined && t(v) > 0.55 ? "text-white" : "text-orbit-text")}
                    style={{ background: v === undefined ? "rgb(var(--orbit-overlay) / 0.03)" : `rgb(var(--orbit-purple) / ${(0.08 + 0.87 * t(v)).toFixed(3)})` }}>
                    {v === undefined ? "" : compact(v)}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <div className="flex items-center gap-2 mt-2 text-[10px] text-orbit-subtle">
        <span>{compact(lo)}</span>
        <span className="h-2 w-32 rounded" style={{ background: "linear-gradient(90deg, rgb(var(--orbit-purple) / 0.08), rgb(var(--orbit-purple) / 0.95))" }} />
        <span>{compact(hi)}</span>
        <span className="ml-1">{y}</span>
      </div>
    </div>
  );
}
