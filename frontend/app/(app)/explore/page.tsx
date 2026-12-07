"use client";
// BI explorer: pick a Gold table, drop fields on the shelves (axis, colour, detail, values, filters), choose a chart.
// Every change is one read-only SQL query run with the user's rights; the result can be exported or saved to a dashboard.
import {
  Calendar, ChartArea, ChartBar, ChartBarStacked, ChartColumnStacked, ChartLine, ChartPie, ChartScatter, Code2, Copy, Donut, Download,
  Filter, Gauge, Grid3x3, Hash, LayoutDashboard, Palette, Plus, RotateCcw, Rows3, Search, Sigma, Sparkles, Table2, Type, X,
} from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import React, { Suspense, useEffect, useMemo, useRef, useState } from "react";
import useSWR from "swr";
import { AddToDashboard } from "@/components/dashboards";
import { Button, Card, DataTable, EmptyState, Field, InlineAlert, LoadingState, Modal, Segmented, Spinner, cn } from "@/components/ui";
import { WidgetChart, downloadCsv } from "@/components/WidgetChart";
import { ApiError, api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { compact } from "@/lib/format";
import type { SqlColumn, WidgetType } from "@/lib/types";

/* ── types ──────────────────────────────────────────────────────────── */
interface XField { id: string; label: string; group: string; type: string; kind: "dimension" | "measure"; default_aggregation: string | null; date: boolean }
interface XFields { dataset_id: string; dataset: string; role: string | null; groups: string[]; fields: XField[]; max_limit: number }
interface XDataset { id: string; qualified_name: string; layer: string; name: string; model_role: string | null; domain_id: string | null; row_count: number | null }
interface XDomain { id: string; name: string; color: string }
interface Dim { field: string; grain?: string }
interface Measure { field: string; aggregation: string }
interface FilterSpec { field: string; op: string; value?: string | number; values?: (string | number)[] }
interface Spec { axis: Dim | null; color: Dim | null; detail: Dim | null; measures: Measure[]; filters: FilterSpec[]; sort: string; limit: number }
interface XResult { sql: string; dimensions: string[]; measures: string[]; columns: SqlColumn[]; rows: unknown[][]; row_count: number; truncated: boolean; duration_ms: number }
type Slot = "axis" | "color" | "detail";
type Chart = WidgetType | "auto";

const GRAINS = [{ value: "day", label: "Day" }, { value: "week", label: "Week" }, { value: "month", label: "Month" }, { value: "quarter", label: "Quarter" }, { value: "year", label: "Year" }];
const AGG_LABEL: Record<string, string> = { sum: "Sum", avg: "Average", min: "Min", max: "Max", median: "Median", count: "Count", count_distinct: "Distinct count" };
const NUM_AGGS = ["sum", "avg", "min", "max", "median", "count", "count_distinct"];
const TEXT_AGGS = ["count_distinct", "count"];
const LIMITS = [10, 25, 50, 100, 500, 1000, 5000];
const EMPTY: Spec = { axis: null, color: null, detail: null, measures: [], filters: [], sort: "auto", limit: 1000 };
const CHARTS: { value: Chart; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { value: "auto", label: "Automatic", icon: Sparkles },
  { value: "table", label: "Table", icon: Table2 }, { value: "pivot", label: "Pivot table", icon: Rows3 }, { value: "kpi", label: "KPI", icon: Gauge },
  { value: "bar", label: "Columns", icon: ChartColumnStacked }, { value: "bar_stacked", label: "Stacked columns", icon: ChartColumnStacked },
  { value: "bar_horizontal", label: "Bars", icon: ChartBar }, { value: "line", label: "Line", icon: ChartLine },
  { value: "area", label: "Area", icon: ChartArea }, { value: "area_stacked", label: "Stacked area", icon: ChartBarStacked },
  { value: "pie", label: "Pie", icon: ChartPie }, { value: "donut", label: "Donut", icon: Donut },
  { value: "scatter", label: "Scatter", icon: ChartScatter }, { value: "heatmap", label: "Heatmap", icon: Grid3x3 },
];
const DOT: Record<string, string> = { purple: "#795CFF", cyan: "#00D4FF", green: "#20C997", amber: "#F59E0B", red: "#EF4444", blue: "#3B82F6", pink: "#EC4899", slate: "#64748B" };

const dimsOf = (s: Spec) => [s.axis, s.color, s.detail].filter(Boolean) as Dim[];
const isNum = (f?: XField) => !!f && (f.type === "integer" || f.type === "double");

function autoChart(s: Spec, fields: Record<string, XField>): WidgetType {
  const dims = dimsOf(s);
  if (!dims.length) return "kpi";
  if (!s.measures.length) return "table";
  const first = fields[dims[0].field];
  if (dims.length >= 3) return "pivot";
  if (first?.date) return dims.length === 2 ? "line" : "area";
  if (dims.length === 2) return fields[dims[1].field]?.date ? "heatmap" : "bar_stacked";
  return "bar_horizontal";
}

function filterText(f: FilterSpec, field?: XField): string {
  const name = field?.label ?? f.field;
  const v = f.values?.length ? (f.values.length > 3 ? `${f.values.slice(0, 3).join(", ")} +${f.values.length - 3}` : f.values.join(", ")) : String(f.value ?? "");
  const op = { in: "is", not_in: "is not", eq: "=", neq: "≠", gt: ">", gte: "≥", lt: "<", lte: "≤", between: "between", contains: "contains", is_null: "is empty", not_null: "is not empty" }[f.op] ?? f.op;
  return f.op === "between" ? `${name} between ${f.values?.[0]} and ${f.values?.[1]}` : `${name} ${op} ${f.op.endsWith("null") ? "" : v}`;
}

/* ── page ───────────────────────────────────────────────────────────── */
export default function ExplorePage() {
  return <Suspense fallback={<LoadingState />}><Explorer /></Suspense>;
}

function Explorer() {
  const router = useRouter();
  const params = useSearchParams();
  const { can } = useAuth();
  const { data: datasets } = useSWR<XDataset[]>("/explore/datasets");
  const { data: domains } = useSWR<XDomain[]>("/domains");
  const datasetId = params.get("dataset") || datasets?.find((d) => d.layer === "gold" && d.model_role === "fact")?.id || datasets?.[0]?.id || "";
  const { data: model, error: modelError } = useSWR<XFields>(datasetId ? `/explore/${datasetId}/fields` : null);
  const fields = useMemo(() => Object.fromEntries((model?.fields ?? []).map((f) => [f.id, f])), [model]);
  const [spec, setSpec] = useState<Spec>(EMPTY);
  const [chart, setChart] = useState<Chart>("auto");
  const [view, setView] = useState<"chart" | "table" | "sql">("chart");
  const [result, setResult] = useState<XResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [editFilter, setEditFilter] = useState<{ index: number | null; field: string } | null>(null);
  const [saveOpen, setSaveOpen] = useState(false);
  const seq = useRef(0);

  // a new table: start with "main measure by month" (or by the first named dimension) so something useful shows at once
  useEffect(() => {
    if (!model) return;
    const measure = model.fields.find((f) => f.kind === "measure" && f.id !== "__rows") ?? model.fields.find((f) => f.id === "__rows");
    const date = model.fields.find((f) => f.date);
    const named = model.fields.find((f) => f.kind === "dimension" && f.type === "string" && f.group !== model.fields[0]?.group) ?? model.fields.find((f) => f.kind === "dimension" && f.type === "string");
    const axis = date ? { field: date.id, grain: "month" } : named ? { field: named.id } : null;
    setSpec({ ...EMPTY, axis, measures: measure ? [{ field: measure.id, aggregation: measure.default_aggregation || "sum" }] : [] });
    setChart("auto");
    setResult(null);
  }, [model]);

  const dims = dimsOf(spec);
  const actual: WidgetType = chart === "auto" ? autoChart(spec, fields) : chart;
  const body = useMemo(() => ({
    dimensions: dimsOf(spec).map((d) => ({ field: d.field, grain: fields[d.field]?.date ? d.grain || "month" : undefined })),
    measures: spec.measures, filters: spec.filters, limit: spec.limit,
    sort: spec.sort !== "auto" ? { by: spec.sort.slice(spec.sort.indexOf(":") + 1), direction: spec.sort.startsWith("asc:") ? "asc" : "desc" } : undefined,
  }), [spec, fields]);
  const bodyKey = JSON.stringify(body);

  useEffect(() => {
    if (!model || model.dataset_id !== datasetId) return;
    if (!body.dimensions.length && !body.measures.length) {
      setResult(null);
      setError(null);
      return;
    }
    const n = ++seq.current;
    setBusy(true);
    const t = setTimeout(() => {
      api<XResult>(`/explore/${datasetId}/query`, { method: "POST", body })
        .then((r) => { if (n === seq.current) { setResult(r); setError(null); } })
        .catch((e) => { if (n === seq.current) setError(e instanceof ApiError ? e.message : String(e)); })
        .finally(() => { if (n === seq.current) setBusy(false); });
    }, 300);
    return () => clearTimeout(t);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bodyKey, datasetId, model]);

  const place = (fieldId: string, target: Slot | "value" | "filter") => {
    const f = fields[fieldId];
    if (!f) return;
    if (target === "filter") return setEditFilter({ index: null, field: fieldId });
    if (target === "value") {
      const agg = f.kind === "measure" ? f.default_aggregation || "sum" : "count_distinct";
      return setSpec((s) => (s.measures.length >= 6 ? s : { ...s, measures: [...s.measures, { field: fieldId, aggregation: agg }] }));
    }
    if (f.id === "__rows") return;
    setSpec((s) => ({ ...s, [target]: { field: fieldId, grain: f.date ? "month" : undefined } }));
  };
  const onDrop = (target: Slot | "value" | "filter") => (e: React.DragEvent) => {
    e.preventDefault();
    const id = e.dataTransfer.getData("text/orbit-field");
    if (id) place(id, target);
  };

  const byDomain = useMemo(() => {
    const names = Object.fromEntries((domains ?? []).map((d) => [d.id, d.name]));
    const groups = new Map<string, XDataset[]>();
    (datasets ?? []).forEach((d) => {
      const k = d.domain_id ? names[d.domain_id] ?? "No domain" : "No domain";
      groups.set(k, [...(groups.get(k) ?? []), d]);
    });
    return [...groups.entries()].sort(([a], [b]) => (a === "No domain" ? 1 : b === "No domain" ? -1 : a.localeCompare(b)));
  }, [datasets, domains]);
  const current = datasets?.find((d) => d.id === datasetId);
  const domain = domains?.find((d) => d.id === current?.domain_id);

  if (datasets && !datasets.length) {
    return <div className="p-6"><Card><EmptyState icon={Sigma} title="Nothing to explore yet" description="Generate a Gold model (Gold Models) or run a pipeline: the tables you can read appear here." /></Card></div>;
  }
  return (
    <div className="flex min-h-[calc(100vh-77px)]">
      {/* ── fields ── */}
      <aside className="w-[290px] shrink-0 border-r border-orbit-border bg-orbit-panel flex flex-col max-h-[calc(100vh-77px)] sticky top-0">
        <div className="p-3 space-y-2 border-b border-orbit-border">
          <Field label="Table">
            <select className="orbit-input" value={datasetId} onChange={(e) => router.replace(`/explore?dataset=${e.target.value}`)}>
              {byDomain.map(([name, items]) => (
                <optgroup key={name} label={name}>
                  {items.map((d) => <option key={d.id} value={d.id}>{d.qualified_name}{d.model_role ? ` · ${d.model_role}` : ""}</option>)}
                </optgroup>
              ))}
            </select>
          </Field>
          {current && (
            <div className="flex items-center gap-2 text-[11px] text-orbit-muted">
              {domain && <span className="flex items-center gap-1"><span className="w-2 h-2 rounded-full" style={{ background: DOT[domain.color] ?? DOT.purple }} />{domain.name}</span>}
              <span>{compact(current.row_count)} rows</span>
              <Link href={`/datasets/${current.id}`} className="ml-auto text-orbit-purpleLight hover:underline">Open in catalog</Link>
            </div>
          )}
        </div>
        {modelError ? <div className="p-3"><InlineAlert tone="red">{modelError instanceof ApiError ? modelError.message : String(modelError)}</InlineAlert></div>
          : !model ? <LoadingState className="mt-10" label="Reading the model…" /> : <FieldList model={model} onPlace={place} />}
      </aside>

      {/* ── shelves + result ── */}
      <section className="flex-1 min-w-0 p-5 space-y-4">
        <Card padded={false} className="p-4 space-y-3">
          <div className="grid lg:grid-cols-3 gap-3">
            {(["axis", "color", "detail"] as Slot[]).map((slot) => (
              <Shelf key={slot} title={slot === "axis" ? "Axis (rows)" : slot === "color" ? "Colour / split" : "Detail (3rd dimension)"}
                icon={slot === "axis" ? Rows3 : slot === "color" ? Palette : Grid3x3} onDrop={onDrop(slot)}
                hint={slot === "axis" ? "Drop a dimension: month, city…" : slot === "color" ? "One series per member" : "Pivot rows or combined colours"}>
                {spec[slot] && (
                  <Chip tone="cyan" onRemove={() => setSpec((s) => ({ ...s, [slot]: null }))}>
                    <span className="truncate">{fields[spec[slot]!.field]?.group} · {fields[spec[slot]!.field]?.label ?? spec[slot]!.field}</span>
                    {fields[spec[slot]!.field]?.date && (
                      <select className="bg-transparent text-[11px] text-orbit-cyan focus:outline-none" value={spec[slot]!.grain || "month"}
                        onChange={(e) => setSpec((s) => ({ ...s, [slot]: { ...s[slot]!, grain: e.target.value } }))}>
                        {GRAINS.map((g) => <option key={g.value} value={g.value}>{g.label}</option>)}
                      </select>
                    )}
                  </Chip>
                )}
              </Shelf>
            ))}
          </div>
          <div className="grid lg:grid-cols-2 gap-3">
            <Shelf title="Values" icon={Sigma} onDrop={onDrop("value")} hint="Drop measures (sum, average…) or count a dimension">
              {spec.measures.map((m, i) => {
                const f = fields[m.field];
                const aggs = m.field === "__rows" ? ["count"] : isNum(f) && f?.kind === "measure" ? NUM_AGGS : TEXT_AGGS;
                return (
                  <Chip key={i} tone="purple" onRemove={() => setSpec((s) => ({ ...s, measures: s.measures.filter((_, j) => j !== i) }))}>
                    {m.field !== "__rows" && (
                      <select className="bg-transparent text-[11px] text-orbit-purpleLight focus:outline-none" value={m.aggregation}
                        onChange={(e) => setSpec((s) => ({ ...s, measures: s.measures.map((x, j) => (j === i ? { ...x, aggregation: e.target.value } : x)) }))}>
                        {aggs.map((a) => <option key={a} value={a}>{AGG_LABEL[a]}</option>)}
                      </select>
                    )}
                    <span className="truncate">{f?.label ?? m.field}</span>
                  </Chip>
                );
              })}
            </Shelf>
            <Shelf title="Filters" icon={Filter} onDrop={onDrop("filter")} hint="Drop any field to keep only some values">
              {spec.filters.map((fl, i) => (
                <Chip key={i} tone="amber" onClick={() => setEditFilter({ index: i, field: fl.field })} onRemove={() => setSpec((s) => ({ ...s, filters: s.filters.filter((_, j) => j !== i) }))}>
                  <span className="truncate">{filterText(fl, fields[fl.field])}</span>
                </Chip>
              ))}
            </Shelf>
          </div>
        </Card>

        <Card padded={false} className="p-4 space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex flex-wrap items-center gap-1 p-1 rounded-lg bg-orbit-bg border border-orbit-border">
              {CHARTS.map((c) => {
                const Icon = c.icon;
                const on = chart === c.value;
                return (
                  <button key={c.value} onClick={() => setChart(c.value)} title={c.label} aria-label={c.label}
                    className={cn("p-1.5 rounded-md transition", on ? "bg-orbit-purple/25 text-orbit-text" : "text-orbit-subtle hover:text-orbit-text hover:bg-orbit-overlay/[0.05]")}>
                    <Icon className="w-4 h-4" />
                  </button>
                );
              })}
            </div>
            {chart === "auto" && <span className="text-[11px] text-orbit-subtle">→ {CHARTS.find((c) => c.value === actual)?.label}</span>}
            <div className="ml-auto flex flex-wrap items-center gap-2">
              <select className="orbit-input w-auto py-1.5" value={spec.sort} onChange={(e) => setSpec((s) => ({ ...s, sort: e.target.value }))} aria-label="Sort">
                <option value="auto">Sort: automatic</option>
                {(result ? [...result.measures, ...result.dimensions] : []).flatMap((n) => [
                  <option key={`d${n}`} value={`desc:${n}`}>{n} ↓</option>, <option key={`a${n}`} value={`asc:${n}`}>{n} ↑</option>])}
              </select>
              <select className="orbit-input w-auto py-1.5" value={spec.limit} onChange={(e) => setSpec((s) => ({ ...s, limit: Number(e.target.value) }))} aria-label="Limit">
                {LIMITS.map((l) => <option key={l} value={l}>{l < 1000 ? `Top ${l}` : `${l.toLocaleString()} rows`}</option>)}
              </select>
              <Button size="sm" variant="ghost" icon={RotateCcw} onClick={() => { setSpec(EMPTY); setChart("auto"); }}>Clear</Button>
            </div>
          </div>
          <div className="flex items-center justify-between gap-3">
            <Segmented value={view} onChange={setView} options={[{ value: "chart", label: "Chart" }, { value: "table", label: "Data" }, { value: "sql", label: "SQL" }]} />
            <div className="flex items-center gap-2 text-[11px] text-orbit-subtle">
              {busy && <Spinner className="w-3.5 h-3.5" />}
              {result && <span>{result.row_count.toLocaleString()} rows · {result.duration_ms} ms{result.truncated ? " · limited" : ""}</span>}
              {result && <Button size="sm" icon={Download} onClick={() => downloadCsv(current?.name || "explore", result.columns, result.rows)}>CSV</Button>}
              {result && can("dashboards.write") && <Button size="sm" variant="primary" icon={LayoutDashboard} onClick={() => setSaveOpen(true)}>Save to dashboard</Button>}
            </div>
          </div>
          {error && <InlineAlert tone="red">{error}</InlineAlert>}
          {!dims.length && !spec.measures.length ? (
            <EmptyState icon={Sigma} title="Build a view" description="Drop a dimension on Axis and a measure on Values — or click the + buttons next to the fields." />
          ) : !result ? <LoadingState label="Computing…" /> : view === "sql" ? <SqlView sql={result.sql} />
            : view === "table" ? <DataTable columns={result.columns.map((c) => c.name)} rows={result.rows} maxHeight="520px" />
            : result.rows.length === 0 ? <EmptyState title="No rows" description="Nothing matches these filters." />
            : <WidgetChart type={actual} columns={result.columns} rows={result.rows} x={result.dimensions[0] ?? null} y={result.measures}
                series={result.dimensions.slice(1)} height={420} />}
          {result?.truncated && <div className="text-[11px] text-orbit-amber">Only the first {spec.limit.toLocaleString()} rows are shown: raise the limit or add a filter.</div>}
        </Card>
      </section>

      {editFilter && model && (
        <FilterEditor datasetId={datasetId} field={fields[editFilter.field]} initial={editFilter.index !== null ? spec.filters[editFilter.index] : undefined}
          onClose={() => setEditFilter(null)}
          onSave={(f) => {
            setSpec((s) => ({ ...s, filters: editFilter.index !== null ? s.filters.map((x, j) => (j === editFilter.index ? f : x)) : [...s.filters, f] }));
            setEditFilter(null);
          }} />
      )}
      {result && (
        <AddToDashboard open={saveOpen} onClose={() => setSaveOpen(false)} sql={result.sql} type={actual}
          title={`${result.measures.join(", ") || "Rows"}${result.dimensions.length ? ` by ${result.dimensions.join(", ")}` : ""}`.slice(0, 110)}
          x={result.dimensions[0] ?? null} y={result.measures}
          options={{ series: result.dimensions.slice(1), explore: { dataset_id: datasetId, body } }} />
      )}
    </div>
  );
}

/* ── field list ─────────────────────────────────────────────────────── */
function FieldList({ model, onPlace }: { model: XFields; onPlace: (id: string, target: Slot | "value" | "filter") => void }) {
  const [q, setQ] = useState("");
  const [closed, setClosed] = useState<Record<string, boolean>>({});
  const shown = model.fields.filter((f) => !q || `${f.group} ${f.label}`.toLowerCase().includes(q.toLowerCase()));
  const measures = shown.filter((f) => f.kind === "measure");
  return (
    <div className="flex-1 overflow-y-auto">
      <div className="p-3 pb-1 flex items-center gap-2">
        <Search className="w-3.5 h-3.5 text-orbit-subtle" />
        <input className="orbit-input py-1.5" placeholder="Search fields…" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <div className="px-2 pb-4 space-y-3">
        {measures.length > 0 && (
          <div>
            <div className="px-2 py-1.5 orbit-label flex items-center gap-1.5"><Sigma className="w-3 h-3" />Measures</div>
            {measures.map((f) => <FieldRow key={f.id} f={f} onPlace={onPlace} />)}
          </div>
        )}
        {model.groups.map((g) => {
          const items = shown.filter((f) => f.group === g && f.kind === "dimension");
          if (!items.length) return null;
          return (
            <div key={g}>
              <button className="w-full px-2 py-1.5 orbit-label flex items-center justify-between hover:text-orbit-text" onClick={() => setClosed((c) => ({ ...c, [g]: !c[g] }))}>
                <span className="truncate">{g}</span><span className="text-orbit-subtle">{closed[g] ? "+" : "−"} {items.length}</span>
              </button>
              {!closed[g] && items.map((f) => <FieldRow key={f.id} f={f} onPlace={onPlace} />)}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function FieldRow({ f, onPlace }: { f: XField; onPlace: (id: string, target: Slot | "value" | "filter") => void }) {
  const Icon = f.kind === "measure" ? Hash : f.date ? Calendar : Type;
  const actions: { t: Slot | "value" | "filter"; label: string }[] = f.kind === "measure"
    ? [{ t: "value", label: "Value" }, ...(f.id === "__rows" ? [] : [{ t: "filter" as const, label: "Filter" }])]
    : [{ t: "axis", label: "Axis" }, { t: "color", label: "Colour" }, { t: "value", label: "Count" }, { t: "filter", label: "Filter" }];
  return (
    <div draggable onDragStart={(e) => { e.dataTransfer.setData("text/orbit-field", f.id); e.dataTransfer.effectAllowed = "copy"; }}
      className="group flex items-center gap-2 px-2 py-1.5 rounded-md hover:bg-orbit-overlay/[0.05] cursor-grab active:cursor-grabbing"
      onDoubleClick={() => onPlace(f.id, f.kind === "measure" ? "value" : "axis")} title={`${f.group} · ${f.label} (${f.type}) — drag it to a shelf, or double-click`}>
      <Icon className={cn("w-3.5 h-3.5 shrink-0", f.kind === "measure" ? "text-orbit-purpleLight" : f.date ? "text-orbit-amber" : "text-orbit-cyan")} />
      <span className="text-[12px] text-orbit-text truncate flex-1">{f.label}</span>
      <span className="hidden group-hover:flex items-center gap-0.5 shrink-0">
        {actions.map((a) => (
          <button key={a.t} onClick={() => onPlace(f.id, a.t)} className="px-1.5 py-0.5 rounded text-[10px] text-orbit-muted hover:text-orbit-text hover:bg-orbit-purple/20">{a.label}</button>
        ))}
      </span>
    </div>
  );
}

/* ── shelves ────────────────────────────────────────────────────────── */
function Shelf({ title, icon: Icon, hint, onDrop, children }: {
  title: string; icon: React.ComponentType<{ className?: string }>; hint: string; onDrop: (e: React.DragEvent) => void; children?: React.ReactNode;
}) {
  const [over, setOver] = useState(false);
  const empty = !React.Children.toArray(children).some(Boolean);
  return (
    <div onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={(e) => { setOver(false); onDrop(e); }}
      className={cn("rounded-lg border border-dashed p-2 min-h-[64px] transition", over ? "border-orbit-purple bg-orbit-purple/10" : "border-orbit-borderStrong bg-orbit-bg/50")}>
      <div className="orbit-label flex items-center gap-1.5 mb-1.5"><Icon className="w-3 h-3" />{title}</div>
      {empty ? <div className="text-[11px] text-orbit-subtle flex items-center gap-1"><Plus className="w-3 h-3" />{hint}</div>
        : <div className="flex flex-wrap gap-1.5">{children}</div>}
    </div>
  );
}

function Chip({ tone, children, onRemove, onClick }: { tone: "cyan" | "purple" | "amber"; children: React.ReactNode; onRemove: () => void; onClick?: () => void }) {
  const tones = { cyan: "bg-orbit-cyan/10 border-orbit-cyan/40", purple: "bg-orbit-purple/15 border-orbit-purple/40", amber: "bg-orbit-amber/10 border-orbit-amber/40" };
  return (
    <span className={cn("inline-flex max-w-full items-center gap-1.5 pl-2 pr-1 py-1 rounded-md border text-[11px] text-orbit-text", tones[tone], onClick && "cursor-pointer")} onClick={onClick}>
      {children}
      <button onClick={(e) => { e.stopPropagation(); onRemove(); }} className="text-orbit-subtle hover:text-orbit-text" aria-label="Remove"><X className="w-3 h-3" /></button>
    </span>
  );
}

function SqlView({ sql }: { sql: string }) {
  return (
    <div className="relative">
      <pre className="p-4 rounded-lg bg-orbit-bg border border-orbit-border text-[11px] font-mono text-orbit-text overflow-auto max-h-[420px] whitespace-pre-wrap">{sql}</pre>
      <div className="absolute top-2 right-2 flex gap-1">
        <Button size="sm" icon={Copy} onClick={() => navigator.clipboard?.writeText(sql)}>Copy</Button>
        <Link href="/sql"><Button size="sm" icon={Code2}>SQL Studio</Button></Link>
      </div>
      <p className="text-[11px] text-orbit-subtle mt-2">The explorer only writes read-only SQL. It runs with your access rights, like SQL Studio.</p>
    </div>
  );
}

/* ── filter editor ──────────────────────────────────────────────────── */
function FilterEditor({ datasetId, field, initial, onClose, onSave }: {
  datasetId: string; field?: XField; initial?: FilterSpec; onClose: () => void; onSave: (f: FilterSpec) => void;
}) {
  const kind = !field ? "text" : field.date ? "date" : isNum(field) ? "number" : "text";
  const [op, setOp] = useState(initial?.op ?? (kind === "text" ? "in" : kind === "date" ? "between" : "gte"));
  const [chosen, setChosen] = useState<string[]>((initial?.values ?? []).map(String));
  const [a, setA] = useState(String(initial?.op === "between" ? initial.values?.[0] ?? "" : initial?.value ?? ""));
  const [b, setB] = useState(String(initial?.values?.[1] ?? ""));
  const [q, setQ] = useState("");
  const [deb, setDeb] = useState("");
  useEffect(() => { const t = setTimeout(() => setDeb(q), 250); return () => clearTimeout(t); }, [q]);
  const { data: vals, isLoading } = useSWR<{ values: { value: unknown; count: number }[]; truncated: boolean }>(
    field && kind === "text" && (op === "in" || op === "not_in") ? `/explore/${datasetId}/values?field=${encodeURIComponent(field.id)}${deb ? `&q=${encodeURIComponent(deb)}` : ""}` : null);
  if (!field) return null;
  const input = kind === "date" ? "date" : kind === "number" ? "number" : "text";
  const ops = kind === "text" ? [["in", "is one of"], ["not_in", "is not one of"], ["contains", "contains"], ["is_null", "is empty"], ["not_null", "is not empty"]]
    : [["between", "between"], ["gte", "≥"], ["lte", "≤"], ["gt", ">"], ["lt", "<"], ["eq", "="], ["neq", "≠"], ["is_null", "is empty"], ["not_null", "is not empty"]];
  const valid = op.endsWith("null") || (op === "in" || op === "not_in" ? chosen.length > 0 : op === "between" ? !!a && !!b : !!a);
  const save = () => onSave(op === "in" || op === "not_in" ? { field: field.id, op, values: chosen }
    : op === "between" ? { field: field.id, op, values: kind === "number" ? [Number(a), Number(b)] : [a, b] }
    : op.endsWith("null") ? { field: field.id, op } : { field: field.id, op, value: kind === "number" ? Number(a) : a });
  return (
    <Modal open onClose={onClose} title={`Filter · ${field.group} · ${field.label}`} width="max-w-md"
      footer={<><Button variant="ghost" onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!valid} onClick={save}>Apply</Button></>}>
      <Field label="Condition">
        <select className="orbit-input" value={op} onChange={(e) => setOp(e.target.value)}>{ops.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
      </Field>
      {(op === "in" || op === "not_in") ? (
        <div className="space-y-2">
          <input className="orbit-input" placeholder="Search values…" value={q} onChange={(e) => setQ(e.target.value)} />
          <div className="flex items-center justify-between text-[11px] text-orbit-subtle">
            <span>{chosen.length} selected</span>
            <span className="flex gap-2">
              <button className="hover:text-orbit-text" onClick={() => setChosen([...new Set([...chosen, ...(vals?.values ?? []).map((v) => String(v.value))])])}>Select shown</button>
              <button className="hover:text-orbit-text" onClick={() => setChosen([])}>Clear</button>
            </span>
          </div>
          <div className="max-h-64 overflow-y-auto rounded-lg border border-orbit-border divide-y divide-orbit-border/60">
            {isLoading ? <LoadingState className="py-6" /> : (vals?.values ?? []).map((v) => {
              const s = String(v.value);
              const on = chosen.includes(s);
              return (
                <label key={s} className="flex items-center gap-2 px-3 py-1.5 text-xs cursor-pointer hover:bg-orbit-overlay/[0.04]">
                  <input type="checkbox" checked={on} onChange={() => setChosen((c) => (on ? c.filter((x) => x !== s) : [...c, s]))} />
                  <span className="flex-1 truncate text-orbit-text">{s}</span>
                  <span className="text-orbit-subtle tabular-nums">{v.count.toLocaleString()}</span>
                </label>
              );
            })}
          </div>
          {vals?.truncated && <div className="text-[11px] text-orbit-subtle">Most frequent values shown — search to find the others.</div>}
        </div>
      ) : op.endsWith("null") ? null : op === "between" ? (
        <div className="grid grid-cols-2 gap-2">
          <Field label="From"><input className="orbit-input" type={input} value={a} onChange={(e) => setA(e.target.value)} /></Field>
          <Field label="To"><input className="orbit-input" type={input} value={b} onChange={(e) => setB(e.target.value)} /></Field>
        </div>
      ) : (
        <Field label="Value"><input className="orbit-input" type={op === "contains" ? "text" : input} value={a} onChange={(e) => setA(e.target.value)} /></Field>
      )}
    </Modal>
  );
}
