"use client";

import {
  Activity, AlignLeft, BarChart3, BellRing, Bookmark, ChevronRight, Clock, Copy, Database, Download, Folder, History, LayoutDashboard,
  Lightbulb, Lock, Mail, Play, Plus, Save, Search, Sparkles, Square, Table2, Trash2, Wand2, X,
} from "lucide-react";
import Link from "next/link";
import dynamic from "next/dynamic";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import useSWR from "swr";
import { Legend, SERIES } from "@/components/charts";
import { WidgetChart } from "@/components/WidgetChart";
import { AddToDashboard, FavoriteStar } from "@/components/dashboards";
import {
  Badge, Button, ConfirmModal, DataTable, EmptyState, ErrorState, Field, LoadingState, Modal, Segmented, StatusPill, cn,
} from "@/components/ui";
import { API_URL, ApiError, api, session } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { InlineAlert } from "@/components/ui";
import type { SqlInfo, SqlQueryItem, SqlResult, SqlSchemaItem } from "@/lib/types";
import { ago, compact, duration } from "@/lib/format";
import { useToast } from "@/lib/toast";

const SqlEditor = dynamic(() => import("@/components/sql/SqlEditor"), { ssr: false, loading: () => <LoadingState label="Loading editor…" /> });

interface Tab { id: string; title: string; sql: string; savedId?: string | null }
interface TabRun { result?: SqlResult; error?: unknown; running?: boolean; runId?: string }
type Bottom = "results" | "chart" | "profile" | "history" | "saved";
const PARAM_RE = /\{\{\s*([a-z][a-z0-9_]*)\s*\}\}/g;
const placeholders = (sql: string) => Array.from(new Set(Array.from(sql.matchAll(PARAM_RE)).map((m) => m[1]))).sort();

const LAYER_COLOR: Record<string, string> = { bronze: "text-orbit-amber", silver: "text-orbit-nav", gold: "text-orbit-green" };
const STORE_KEY = "orbit_sql_tabs";
const newId = () => Math.random().toString(36).slice(2, 10) + Date.now().toString(36);

function loadTabs(): Tab[] | null {
  try {
    const raw = window.localStorage.getItem(STORE_KEY);
    const t = raw ? (JSON.parse(raw) as Tab[]) : null;
    return t && t.length ? t : null;
  } catch {
    return null;
  }
}

export default function SqlStudioPage() {
  const { can, me } = useAuth();
  if (!me) return <LoadingState />;
  if (!can("sql.run")) {
    return (
      <div className="p-6">
        <EmptyState icon={Lock} title="SQL Studio is not available for your role"
          description="Ask an administrator for a role that includes sql.run." />
      </div>
    );
  }
  return <Studio />;
}

function Studio() {
  const { can } = useAuth();
  const notify = useToast();
  const { data: schemaItems, error: catalogError } = useSWR<SqlSchemaItem[]>("/sql/schema");
  const catalog = useMemo(() => schemaItems && {
    catalog: "ORBIT lakehouse",
    schemas: (["gold", "silver", "bronze"] as const).map((name) => ({ name, tables: schemaItems.filter((t) => t.layer === name) })),
  }, [schemaItems]);
  const { data: info } = useSWR<SqlInfo>("/sql/info");
  const [tabs, setTabs] = useState<Tab[]>([{ id: "t1", title: "Query 1", sql: "" }]);
  const [active, setActive] = useState("t1");
  const [runs, setRuns] = useState<Record<string, TabRun>>({});
  const [bottom, setBottom] = useState<Bottom>("results");
  const [filter, setFilter] = useState("");
  const [open, setOpen] = useState<Record<string, boolean>>({ gold: true, silver: true, bronze: false });
  const [saveOpen, setSaveOpen] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [paramValues, setParamValues] = useState<Record<string, string>>({});
  const [askOpen, setAskOpen] = useState(false);
  const [explain, setExplain] = useState<{ loading: boolean; data?: { summary: string; steps: string[]; caveats: string[] }; error?: string } | null>(null);
  const [boardOpen, setBoardOpen] = useState(false);
  const [fixing, setFixing] = useState(false);
  const loaded = useRef(false);

  // tabs survive a reload (per browser); first visit gets an example on the first Gold dataset
  useEffect(() => {
    if (loaded.current || !catalog) return;
    loaded.current = true;
    const stored = loadTabs();
    if (stored) {
      setTabs(stored);
      setActive(stored[stored.length - 1].id);  // the newest tab (e.g. one opened from the AI Analyst)
      return;
    }
    const first = catalog.schemas.find((s) => s.name === "gold")?.tables[0] ?? catalog.schemas.flatMap((s) => s.tables)[0];
    setTabs([{ id: "t1", title: "Query 1", sql: first ? `SELECT *\nFROM ${first.qualified_name}\nLIMIT 100;` : "-- No datasets yet: ingest a source first\nSELECT 1 AS hello;" }]);
  }, [catalog]);
  useEffect(() => {
    if (!loaded.current) return;
    try { window.localStorage.setItem(STORE_KEY, JSON.stringify(tabs)); } catch { /* storage unavailable */ }
  }, [tabs]);

  const tab = tabs.find((t) => t.id === active) ?? tabs[0];
  const run = runs[tab.id] ?? {};
  const setSql = (v: string) => setTabs((ts) => ts.map((t) => (t.id === tab.id ? { ...t, sql: v } : t)));

  const schema = useMemo(() => {
    const out: Record<string, string[]> = {};
    catalog?.schemas.forEach((s) => s.tables.forEach((t) => { out[t.qualified_name] = t.columns.map((c) => c.name); }));
    return out;
  }, [catalog]);

  const execute = useCallback(async () => {
    const t = tabs.find((x) => x.id === active);
    if (!t || runs[t.id]?.running) return;
    const runId = newId();
    setRuns((r) => ({ ...r, [t.id]: { ...r[t.id], running: true, runId, error: undefined } }));
    setBottom((b) => (b === "chart" ? b : "results"));
    try {
      const params = Object.fromEntries(placeholders(t.sql).map((n) => [n, paramValues[n] ?? ""]));
      const result = await api<SqlResult>("/sql/execute", { method: "POST", body: { sql: t.sql, run_id: runId, params } });
      setRuns((r) => ({ ...r, [t.id]: { result } }));
    } catch (error) {
      setRuns((r) => ({ ...r, [t.id]: { result: r[t.id]?.result, error } }));
    }
  }, [tabs, active, runs, paramValues]);

  const cancel = async () => {
    if (!run.runId) return;
    await api(`/sql/runs/${run.runId}/cancel`, { method: "POST" }).catch(() => undefined);
  };

  const exportCsv = async () => {
    setExporting(true);
    try {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      const token = session.token();
      if (token) headers.Authorization = `Bearer ${token}`;
      const res = await fetch(`${API_URL}/api/v1/sql/export`, { method: "POST", headers, body: JSON.stringify({ sql: tab.sql, params: paramValues }) });
      if (!res.ok) {
        const body = await res.json().catch(() => null);
        throw new Error(body?.error?.message || `Export failed (${res.status})`);
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${tab.title.replace(/[^\w-]+/g, "_") || "query"}.csv`;
      a.click();
      URL.revokeObjectURL(url);
      const rows = Number(res.headers.get("X-Orbit-Rows") || 0);
      notify(res.headers.get("X-Orbit-Truncated") === "true" ? `Exported the first ${rows.toLocaleString()} rows (export limit)` : `Exported ${rows.toLocaleString()} rows`);
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setExporting(false);
    }
  };

  const addTab = (sql = "", title?: string, savedId?: string | null) => {
    const id = newId();
    setTabs((ts) => [...ts, { id, title: title || `Query ${ts.length + 1}`, sql, savedId }]);
    setActive(id);
  };
  const closeTab = (id: string) => {
    if (tabs.length === 1) return;
    const rest = tabs.filter((t) => t.id !== id);
    setTabs(rest);
    if (active === id) setActive(rest[rest.length - 1].id);
  };
  const formatSql = async () => {
    try {
      const r = await api<{ sql: string }>("/sql/format", { method: "POST", body: { sql: tab.sql } });
      setSql(r.sql);
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "error");
    }
  };
  const explainSql = async () => {
    setExplain({ loading: true });
    try {
      setExplain({ loading: false, data: await api("/sql/ai/explain", { method: "POST", body: { sql: tab.sql } }) });
    } catch (e) {
      setExplain({ loading: false, error: e instanceof Error ? e.message : String(e) });
    }
  };
  const fixSql = async (error: string) => {
    setFixing(true);
    try {
      const r = await api<{ sql: string | null; reason?: string }>("/sql/ai/fix", { method: "POST", body: { sql: tab.sql, error } });
      if (r.sql) {
        addTab(r.sql, `${tab.title} (fixed)`);
        notify("Corrected query opened in a new tab — check it, then run it");
      } else notify(r.reason || "No valid correction found", "error");
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setFixing(false);
    }
  };
  const params = placeholders(tab.sql);
  const insert = (text: string) => setSql(tab.sql.trim() ? `${tab.sql}${tab.sql.endsWith("\n") ? "" : "\n"}${text}` : text);

  const tables = catalog?.schemas.map((s) => ({ ...s, tables: s.tables.filter((t) => t.qualified_name.includes(filter.toLowerCase())) }));

  return (
    <div className="flex h-[calc(100vh-79px)] overflow-hidden">
      {/* data explorer */}
      <aside className="w-72 shrink-0 bg-orbit-panel border-r border-orbit-border flex flex-col">
        <div className="p-3.5 border-b border-orbit-border flex items-center justify-between">
          <span className="orbit-label">Data explorer</span>
          <button onClick={() => addTab()} className="text-orbit-muted hover:text-orbit-text" title="New query tab" aria-label="New query tab"><Plus className="w-4 h-4" /></button>
        </div>
        <div className="p-3">
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-orbit-muted absolute left-3 top-1/2 -translate-y-1/2" />
            <input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter datasets" className="orbit-input !pl-8" />
          </div>
        </div>
        <div className="flex-1 overflow-y-auto px-2 pb-3 text-xs">
          {catalogError ? <ErrorState error={catalogError} /> : !tables ? <LoadingState /> : (
            <>
              <div className="flex items-center gap-2 px-2 py-1.5 text-orbit-text font-medium"><Database className="w-3.5 h-3.5 text-orbit-purple" />{catalog?.catalog}</div>
              {tables.map((s) => (
                <div key={s.name} className="pl-2">
                  <button onClick={() => setOpen((o) => ({ ...o, [s.name]: !o[s.name] }))} className="w-full flex items-center gap-2 px-2 py-1.5 rounded hover:bg-orbit-overlay/5 text-orbit-text">
                    <ChevronRight className={cn("w-3.5 h-3.5 text-orbit-muted transition-transform", open[s.name] && "rotate-90")} />
                    <Folder className={cn("w-3.5 h-3.5", LAYER_COLOR[s.name])} />{s.name}
                    <span className="ml-auto text-orbit-subtle">{s.tables.length}</span>
                  </button>
                  {open[s.name] && (s.tables.length === 0 ? <div className="pl-9 py-1 text-orbit-subtle">no readable datasets</div> : s.tables.map((t) => (
                    <ExplorerTable key={t.qualified_name} table={t} onInsert={insert} onQuery={() => addTab(`SELECT *\nFROM ${t.qualified_name}\nLIMIT 100;`, t.name)} />
                  )))}
                </div>
              ))}
              <div className="px-2 pt-3 text-[11px] text-orbit-subtle">Only datasets your role can read are listed. Click a name to insert it; ▶ opens a preview query.</div>
            </>
          )}
        </div>
      </aside>

      {/* workspace */}
      <section className="flex-1 min-w-0 flex flex-col bg-orbit-bg">
        <div className="flex items-end border-b border-orbit-border bg-orbit-panel px-2 pt-1.5 overflow-x-auto">
          {tabs.map((t) => (
            <div key={t.id} onClick={() => setActive(t.id)} className={cn("flex items-center gap-2.5 px-4 py-2 text-xs font-medium rounded-t-lg cursor-pointer border-t border-x whitespace-nowrap",
              t.id === tab.id ? "bg-orbit-bg text-orbit-text border-orbit-border border-b-2 border-b-orbit-purple" : "text-orbit-muted border-transparent hover:text-orbit-text")}>
              {t.savedId && <Bookmark className="w-3 h-3 text-orbit-purpleLight" />}
              <span>{t.title}</span>
              {runs[t.id]?.running && <span className="w-1.5 h-1.5 rounded-full bg-orbit-purple animate-pulse" />}
              {tabs.length > 1 && <button onClick={(e) => { e.stopPropagation(); closeTab(t.id); }} className="text-orbit-muted hover:text-orbit-text" aria-label={`Close ${t.title}`}><X className="w-3 h-3" /></button>}
            </div>
          ))}
          <button onClick={() => addTab()} className="p-2 text-orbit-muted hover:text-orbit-text" aria-label="New query tab"><Plus className="w-4 h-4" /></button>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 border-b border-orbit-border bg-orbit-panel/60">
          <div className="flex items-center gap-2">
            {run.running
              ? <Button variant="danger" icon={Square} onClick={cancel}>Cancel</Button>
              : <Button variant="primary" icon={Play} onClick={execute} disabled={!tab.sql.trim()} title="Ctrl/⌘ + Enter">Run</Button>}
            {can("sql.save") && <Button icon={Save} onClick={() => setSaveOpen(true)} disabled={!tab.sql.trim()}>{tab.savedId ? "Update saved" : "Save"}</Button>}
            <Button icon={Copy} variant="ghost" onClick={() => { navigator.clipboard?.writeText(tab.sql); notify("SQL copied"); }}>Copy</Button>
            <Button icon={Download} variant="ghost" loading={exporting} disabled={!tab.sql.trim()} onClick={exportCsv}
              title={info ? `Up to ${info.export_max_rows.toLocaleString()} rows` : undefined}>Export CSV</Button>
            <Button icon={AlignLeft} variant="ghost" disabled={!tab.sql.trim()} onClick={formatSql} title="Format the SQL">Format</Button>
            {can("ai.use") && <Button icon={Sparkles} variant="ghost" onClick={() => setAskOpen(true)} title="Write a query from a question (local AI)">Ask AI</Button>}
            {can("ai.use") && <Button icon={Lightbulb} variant="ghost" disabled={!tab.sql.trim()} onClick={explainSql} title="Explain this query in plain language">Explain</Button>}
            {can("dashboards.write") && <Button icon={LayoutDashboard} variant="ghost" disabled={!run.result} onClick={() => setBoardOpen(true)}>Add to dashboard</Button>}
          </div>
          <div className="flex items-center gap-2 text-[11px] text-orbit-muted">
            <span>{info ? `${info.engine} · read-only · ${info.max_rows.toLocaleString()} rows max · ${info.timeout_s} s timeout` : "…"}</span>
            <Badge tone={run.running ? "purple" : "green"} dot>{run.running ? "Running" : "Ready"}</Badge>
          </div>
        </div>

        {params.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 px-4 py-2 border-b border-orbit-border bg-orbit-bg">
            <span className="orbit-label">Parameters</span>
            {params.map((n) => (
              <label key={n} className="flex items-center gap-1.5 text-[11px] font-mono text-orbit-nav">{`{{${n}}}`}
                <input className="orbit-input !py-1 !w-36 !text-xs" placeholder="value" value={paramValues[n] ?? ""} onChange={(e) => setParamValues({ ...paramValues, [n]: e.target.value })} />
              </label>
            ))}
            <span className="text-[10px] text-orbit-subtle">numbers, dates (YYYY-MM-DD), true/false or text — always passed as values, never as SQL</span>
          </div>
        )}
        {explain && (
          <div className="px-4 py-2 border-b border-orbit-border bg-orbit-purple/5 text-xs">
            <div className="flex items-center justify-between"><span className="orbit-label flex items-center gap-1"><Lightbulb className="w-3.5 h-3.5" />Explanation (AI-generated)</span>
              <button onClick={() => setExplain(null)} className="text-orbit-muted hover:text-orbit-text" aria-label="Close"><X className="w-3.5 h-3.5" /></button></div>
            {explain.loading ? <span className="text-orbit-muted">The local model is reading the query…</span> : explain.error ? <span className="text-orbit-redLight">{explain.error}</span> : explain.data && (
              <div className="mt-1 space-y-1"><p className="text-orbit-text">{explain.data.summary}</p>
                {explain.data.steps.length > 0 && <ol className="list-decimal list-inside text-orbit-text">{explain.data.steps.map((x, i) => <li key={i}>{x}</li>)}</ol>}
                {explain.data.caveats.map((x, i) => <div key={i} className="text-orbit-amber">⚠ {x}</div>)}</div>
            )}
          </div>
        )}
        <div className="h-[38%] min-h-[160px] border-b border-orbit-border overflow-hidden">
          <SqlEditor value={tab.sql} onChange={setSql} onRun={execute} schema={schema} />
        </div>

        <div className="flex items-center justify-between px-4 border-b border-orbit-border bg-orbit-panel">
          <div className="flex">
            {([["results", "Results", Table2], ["chart", "Chart", BarChart3], ["profile", "Profile", Activity], ["history", "History", History], ["saved", "Saved", Bookmark]] as const).map(([k, label, Icon]) => (
              <button key={k} onClick={() => setBottom(k)} className={cn("flex items-center gap-1.5 px-3 py-2.5 text-xs font-medium border-b-2 -mb-px",
                bottom === k ? "text-orbit-text border-orbit-purple" : "text-orbit-muted border-transparent hover:text-orbit-text")}><Icon className="w-3.5 h-3.5" />{label}</button>
            ))}
          </div>
          {run.result && (bottom === "results" || bottom === "chart") && (
            <div className="text-[11px] text-orbit-muted flex items-center gap-3">
              <span>{run.result.row_count.toLocaleString()} row(s){run.result.truncated && <span className="text-orbit-amber"> · truncated at the {run.result.row_count.toLocaleString()}-row limit</span>}</span>
              <span title={`loading datasets ${duration(run.result.load_ms)} + query ${duration(run.result.duration_ms)}`}><Clock className="w-3 h-3 inline mr-1" />{duration(run.result.load_ms + run.result.duration_ms)}</span>
              <span className="hidden xl:inline">reads {run.result.datasets.join(", ") || "no dataset"}</span>
            </div>
          )}
        </div>

        <div className="flex-1 min-h-0 overflow-auto p-4">
          {(run.result?.stale?.length ?? 0) > 0 && (
            <InlineAlert className="mb-2">Old data: {run.result!.stale!.map((s) => `${s.dataset} was last updated ${s.age_hours} h ago`).join("; ")} (limit {run.result!.stale![0].limit_hours} h).</InlineAlert>
          )}
          {bottom === "results" && <ResultsPanel run={run} onFix={can("ai.use") ? fixSql : undefined} fixing={fixing} />}
          {bottom === "profile" && (run.result ? <ResultProfile result={run.result} /> : <EmptyState icon={Activity} title="Run a query to profile its result" />)}
          {bottom === "chart" && (run.result ? <ResultChart result={run.result} /> : <EmptyState icon={BarChart3} title="Run a query to chart its result" description="Pick a category or date column for the X axis and one or more numeric columns." />)}
          {bottom === "history" && <HistoryPanel onOpen={(q) => addTab(q.sql, q.title || `History ${ago(q.created_at)}`)} />}
          {bottom === "saved" && <SavedPanel onOpen={(q) => {
            const existing = tabs.find((t) => t.savedId === q.id);
            if (existing) setActive(existing.id); else addTab(q.sql, q.title || "Saved query", q.id);
          }} onDeleted={(id) => setTabs((ts) => ts.map((t) => (t.savedId === id ? { ...t, savedId: null } : t)))} />}
        </div>
      </section>

      <SaveModal open={saveOpen} tab={tab} onClose={() => setSaveOpen(false)}
        onSaved={(q) => { setTabs((ts) => ts.map((t) => (t.id === tab.id ? { ...t, title: q.title || t.title, savedId: q.id } : t))); setSaveOpen(false); }} />
      <AskModal open={askOpen} onClose={() => setAskOpen(false)} onSql={(sql, title) => { setAskOpen(false); addTab(sql, title); }} />
      {run.result && <AddToDashboard open={boardOpen} onClose={() => setBoardOpen(false)} sql={tab.sql} title={tab.title} />}
    </div>
  );
}

function ExplorerTable({ table, onInsert, onQuery }: { table: SqlSchemaItem; onInsert: (s: string) => void; onQuery: () => void }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="pl-5">
      <div className="group flex items-center gap-1.5 px-2 py-1 rounded hover:bg-orbit-overlay/5">
        <button onClick={() => setOpen(!open)} aria-label={`Columns of ${table.name}`}><ChevronRight className={cn("w-3 h-3 text-orbit-muted transition-transform", open && "rotate-90")} /></button>
        <Table2 className="w-3.5 h-3.5 text-orbit-subtle shrink-0" />
        <button onClick={() => onInsert(table.qualified_name)} className="truncate text-orbit-nav hover:text-orbit-text text-left" title={`Insert ${table.qualified_name}`}>{table.name}</button>
        {table.model_role && <span className="px-1 rounded bg-orbit-cyan/15 text-orbit-cyan text-[9px] uppercase">{table.model_role}</span>}
        <span className="ml-auto text-[10px] text-orbit-subtle">{compact(table.rows)}</span>
        <button onClick={onQuery} className="opacity-0 group-hover:opacity-100 text-orbit-purpleLight hover:text-orbit-text" title="Preview in a new tab" aria-label={`Preview ${table.name}`}><Play className="w-3 h-3" /></button>
      </div>
      {open && (
        <div className="pl-8 pb-1 space-y-0.5">
          {(table.joins ?? []).map((j) => (
            <button key={j.column} onClick={() => onInsert(j.sql)} title={j.sql} className="w-full text-left px-2 py-0.5 rounded hover:bg-orbit-overlay/5 text-[11px] text-orbit-cyan truncate">Join {j.dimension} on {j.column}</button>
          ))}
          {table.columns.map((c) => (
            <button key={c.name} onClick={() => onInsert(c.name)} className="w-full flex items-center justify-between gap-2 px-2 py-0.5 rounded hover:bg-orbit-overlay/5 text-[11px]">
              <span className="font-mono text-orbit-nav truncate">{c.name}</span><span className="text-orbit-subtle">{c.type}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function ResultsPanel({ run, onFix, fixing }: { run: TabRun; onFix?: (error: string) => void; fixing?: boolean }) {
  if (run.running) return <LoadingState label="Running query…" />;
  if (run.error) {
    const e = run.error;
    const code = e instanceof ApiError ? e.code : "";
    const title = code === "sql_timeout" ? "Time limit reached" : code === "sql_cancelled" ? "Query cancelled" : code === "validation_failed" ? "Query refused" : "Query failed";
    return (
      <div className={cn("p-4 rounded-xl border text-xs", code === "sql_cancelled" ? "bg-orbit-overlay/[0.03] border-orbit-border" : "bg-orbit-red/10 border-orbit-red/30")}>
        <div className="font-semibold text-orbit-text">{title}</div>
        <div className="text-orbit-text mt-1 font-mono whitespace-pre-wrap break-words">{e instanceof Error ? e.message : String(e)}</div>
        {e instanceof ApiError && e.correlationId && <div className="text-[10px] text-orbit-subtle font-mono mt-2">correlation id: {e.correlationId}</div>}
        {code === "validation_failed" && <div className="text-orbit-muted mt-2">SQL Studio runs one read-only SELECT over datasets named <span className="font-mono">layer.dataset</span>.</div>}
        {onFix && code !== "sql_cancelled" && code !== "sql_timeout" && (
          <Button size="sm" icon={Wand2} className="mt-3" loading={fixing} onClick={() => onFix(e instanceof Error ? e.message : String(e))}>Fix with AI</Button>
        )}
      </div>
    );
  }
  if (!run.result) return <EmptyState icon={Play} title="Run a query" description="Ctrl/⌘ + Enter runs the editor. Results, charts and history appear here." />;
  const r = run.result;
  if (r.row_count === 0) return <EmptyState title="The query returned no rows" description={`Columns: ${r.columns.map((c) => c.name).join(", ")}`} />;
  return (
    <DataTable columns={r.columns.map((c) => c.name)} rows={r.rows} maxHeight="100%" className="max-h-full" />
  );
}

/* ── chart ──────────────────────────────────────────────────────────── */
const MAX_POINTS = 500;
function ResultChart({ result }: { result: SqlResult }) {
  const numeric = result.columns.filter((c) => c.type === "integer" || c.type === "double");
  const dims = result.columns.filter((c) => !numeric.includes(c));
  const [kind, setKind] = useState<"bar" | "line" | "area" | "pie" | "scatter" | "kpi">("bar");
  const [x, setX] = useState("");
  const [ys, setYs] = useState<string[]>([]);
  useEffect(() => {
    const dx = dims.find((c) => c.type === "date" || c.type === "timestamp") ?? dims[0] ?? result.columns[0];
    setX(dx?.name ?? "");
    setYs(numeric.filter((c) => c.name !== dx?.name).slice(0, 1).map((c) => c.name));
    setKind(dx && (dx.type === "date" || dx.type === "timestamp") ? "line" : "bar");
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [result.query_id]);
  if (!numeric.length) return <EmptyState icon={BarChart3} title="Nothing numeric to plot" description="Charts need at least one integer or double column, e.g. an aggregate like sum(amount)." />;
  const idx = (n: string) => result.columns.findIndex((c) => c.name === n);
  const xIsTime = result.columns.find((c) => c.name === x)?.type === "timestamp";
  // timestamps are stored in UTC without a zone: show them as "2026-11-01 20:12" (UTC), not converted
  const fmtX = (v: unknown) => (v === null ? "null" : xIsTime ? String(v).replace("T", " ").replace(/:00(\.0+)?$/, "") : String(v));
  const data = result.rows.slice(0, MAX_POINTS).map((row) => {
    const o: Record<string, unknown> = { __x: fmtX(row[idx(x)]) };
    ys.forEach((y) => { o[y] = row[idx(y)]; });
    return o;
  });
  const Chart = kind === "line" ? LineChart : kind === "area" ? AreaChart : BarChart;
  const axis = { stroke: "rgb(var(--orbit-subtle))", fontSize: 10, tickLine: false, axisLine: false } as const;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-3">
        <Segmented value={kind} onChange={setKind} options={[{ value: "bar", label: "Bar" }, { value: "line", label: "Line" }, { value: "area", label: "Area" },
          { value: "pie", label: "Pie" }, { value: "scatter", label: "Scatter" }, { value: "kpi", label: "KPI" }]} />
        <Field label="X axis" className="w-48">
          <select className="orbit-input" value={x} onChange={(e) => setX(e.target.value)}>{result.columns.map((c) => <option key={c.name} value={c.name}>{c.name} ({c.type})</option>)}</select>
        </Field>
        <div className="space-y-1.5">
          <span className="orbit-label">Y series (numeric)</span>
          <div className="flex flex-wrap gap-1.5">
            {numeric.map((c) => (
              <button key={c.name} onClick={() => setYs((v) => (v.includes(c.name) ? v.filter((n) => n !== c.name) : [...v, c.name].slice(-5)))}
                className={cn("px-2.5 py-1 rounded-md text-[11px] border font-mono", ys.includes(c.name) ? "bg-orbit-purple/20 text-orbit-text border-orbit-purple/40" : "text-orbit-muted border-orbit-border hover:text-orbit-text")}>{c.name}</button>
            ))}
          </div>
        </div>
      </div>
      {result.row_count > MAX_POINTS && <div className="text-[11px] text-orbit-amber">Plotting the first {MAX_POINTS} of {result.row_count.toLocaleString()} rows — aggregate in SQL for a complete picture.</div>}
      {(kind === "pie" || kind === "scatter" || kind === "kpi") ? <WidgetChart type={kind} columns={result.columns} rows={result.rows} x={x} y={ys} height={280} />
        : ys.length === 0 ? <div className="text-xs text-orbit-muted">Select at least one Y series.</div> : (
        <>
          <ResponsiveContainer width="100%" height={280}>
            <Chart data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
              <CartesianGrid stroke="rgb(var(--orbit-border))" strokeDasharray="3 3" vertical={false} />
              <XAxis dataKey="__x" {...axis} interval="preserveStartEnd" minTickGap={24} />
              <YAxis {...axis} tickFormatter={(v) => compact(v)} width={56} />
              <Tooltip cursor={{ fill: "rgb(var(--orbit-overlay) / 0.04)", stroke: "rgb(var(--orbit-border-strong))" }} contentStyle={{ background: "rgb(var(--orbit-card))", border: "1px solid rgb(var(--orbit-border))", borderRadius: 8, fontSize: 11 }}
                labelStyle={{ color: "rgb(var(--orbit-nav))" }} formatter={(v: number) => (typeof v === "number" ? v.toLocaleString() : v)} />
              {ys.map((y, i) => kind === "bar"
                ? <Bar key={y} dataKey={y} fill={SERIES[i % SERIES.length]} radius={[3, 3, 0, 0]} isAnimationActive={false} />
                : kind === "line"
                  ? <Line key={y} dataKey={y} stroke={SERIES[i % SERIES.length]} strokeWidth={2} dot={data.length < 40} isAnimationActive={false} />
                  : <Area key={y} dataKey={y} stroke={SERIES[i % SERIES.length]} fill={SERIES[i % SERIES.length]} fillOpacity={0.15} strokeWidth={2} isAnimationActive={false} />)}
            </Chart>
          </ResponsiveContainer>
          <Legend items={ys.map((y, i) => ({ label: y, color: SERIES[i % SERIES.length] }))} />
        </>
      )}
    </div>
  );
}

/* ── history & saved ────────────────────────────────────────────────── */
function HistoryPanel({ onOpen }: { onOpen: (q: SqlQueryItem) => void }) {
  const [status, setStatus] = useState("all");
  const { data, error } = useSWR<{ items: SqlQueryItem[]; total: number }>(`/sql/history?limit=50${status !== "all" ? `&status=${status}` : ""}`, { refreshInterval: 10000 });
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <Segmented value={status} onChange={setStatus} options={[{ value: "all", label: "All" }, { value: "succeeded", label: "Succeeded" }, { value: "failed", label: "Failed" }, { value: "cancelled", label: "Cancelled" }]} />
        <span className="text-[11px] text-orbit-muted">{data ? `${data.total} execution(s) — only you see your history` : ""}</span>
      </div>
      {error ? <ErrorState error={error} /> : !data ? <LoadingState /> : data.items.length === 0 ? <EmptyState icon={History} title="No queries yet" /> : (
        <div className="space-y-1.5">
          {data.items.map((q) => (
            <button key={q.id} onClick={() => onOpen(q)} className="w-full text-left px-3 py-2 rounded-lg bg-orbit-card border border-orbit-border hover:border-orbit-borderStrong">
              <div className="flex items-center gap-2 text-[11px]">
                <StatusPill status={q.status} />
                {q.source === "export" && <Badge tone="cyan">CSV export</Badge>}
                <span className="text-orbit-muted">{ago(q.created_at)}</span>
                <span className="text-orbit-muted">{q.row_count != null ? `${q.row_count.toLocaleString()} rows${q.truncated ? " (truncated)" : ""}` : ""}</span>
                <span className="text-orbit-muted">{duration(q.duration_ms)}</span>
                <span className="ml-auto text-orbit-subtle font-mono truncate max-w-[40%]">{q.datasets.join(", ")}</span>
              </div>
              <div className="font-mono text-[11px] text-orbit-text mt-1 truncate">{q.sql.replace(/\s+/g, " ")}</div>
              {q.error && <div className="text-[11px] text-orbit-redLight mt-0.5 truncate">{q.error}</div>}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function SavedPanel({ onOpen, onDeleted }: { onOpen: (q: SqlQueryItem) => void; onDeleted: (id: string) => void }) {
  const { me, can } = useAuth();
  const { data: favs, mutate: mutateFavs } = useSWR<{ kind: string; ref_id: string }[]>("/favorites");
  const notify = useToast();
  const { data, error, mutate } = useSWR<SqlQueryItem[]>("/sql/saved");
  const [confirm, setConfirm] = useState<SqlQueryItem | null>(null);
  const [busy, setBusy] = useState(false);
  const remove = async () => {
    if (!confirm) return;
    setBusy(true);
    try {
      await api(`/sql/saved/${confirm.id}`, { method: "DELETE" });
      onDeleted(confirm.id);
      notify("Saved query deleted");
      mutate();
      setConfirm(null);
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      {error ? <ErrorState error={error} /> : !data ? <LoadingState /> : data.length === 0 ? (
        <EmptyState icon={Bookmark} title="No saved queries" description="Save a query from the toolbar; saved queries are shared with every user who can run SQL." />
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-2">
          {[...data].sort((a, b) => Number(!!favs?.some((f) => f.ref_id === b.id)) - Number(!!favs?.some((f) => f.ref_id === a.id))).map((q) => {
            const mine = q.owner_id === me?.user.id || me?.user.role === "admin";
            return (
              <div key={q.id} className="p-3 rounded-lg bg-orbit-card border border-orbit-border hover:border-orbit-borderStrong cursor-pointer" onClick={() => onOpen(q)}>
                <div className="flex items-center gap-2">
                  <Bookmark className="w-3.5 h-3.5 text-orbit-purpleLight" />
                  <span className="text-xs font-semibold text-orbit-text truncate">{q.title}</span>
                  <span className="ml-auto text-[10px] text-orbit-subtle">{q.owner} · {ago(q.updated_at)}</span>
                  <FavoriteStar kind="query" id={q.id} favorites={favs} onChange={mutateFavs} />
                  {can("reports.write") && <>
                    <Link href={`/reports?query=${q.id}`} onClick={(e) => e.stopPropagation()} title="E-mail it on a schedule" className="text-orbit-muted hover:text-orbit-text"><Mail className="w-3.5 h-3.5" /></Link>
                    <Link href={`/reports?query=${q.id}&kind=alert`} onClick={(e) => e.stopPropagation()} title="Alert me on a condition" className="text-orbit-muted hover:text-orbit-amber"><BellRing className="w-3.5 h-3.5" /></Link>
                  </>}
                  {mine && <button onClick={(e) => { e.stopPropagation(); setConfirm(q); }} className="text-orbit-muted hover:text-orbit-redLight" aria-label={`Delete ${q.title}`}><Trash2 className="w-3.5 h-3.5" /></button>}
                </div>
                <div className="font-mono text-[11px] text-orbit-muted mt-1.5 line-clamp-2">{q.sql}</div>
                <div className="flex flex-wrap gap-1 mt-2">{q.datasets.map((d) => <Badge key={d} className="font-mono text-[10px]">{d}</Badge>)}</div>
                {q.refreshed_at && <div className="text-[10px] text-orbit-cyan mt-1.5">Refreshed by pipeline “{q.refreshed_by}” {ago(q.refreshed_at)} · {q.last_result?.row_count?.toLocaleString()} row(s) on the dashboard</div>}
              </div>
            );
          })}
        </div>
      )}
      <ConfirmModal open={!!confirm} onClose={() => setConfirm(null)} onConfirm={remove} danger loading={busy} confirmLabel="Delete"
        title="Delete saved query?" message={<>“{confirm?.title}” will be removed for every user.</>} />
    </>
  );
}

function SaveModal({ open, tab, onClose, onSaved }: { open: boolean; tab: Tab; onClose: () => void; onSaved: (q: SqlQueryItem) => void }) {
  const notify = useToast();
  const { mutate } = useSWR<SqlQueryItem[]>("/sql/saved");
  const [title, setTitle] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (open) { setTitle(tab.savedId ? tab.title : ""); setErr(null); } }, [open, tab]);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      const q = tab.savedId
        ? await api<SqlQueryItem>(`/sql/saved/${tab.savedId}`, { method: "PATCH", body: { title, sql: tab.sql } })
        : await api<SqlQueryItem>("/sql/saved", { method: "POST", body: { title, sql: tab.sql } });
      notify(tab.savedId ? "Saved query updated" : "Query saved (shared with all users)");
      mutate();
      onSaved(q);
    } catch (ex) {
      setErr(ex instanceof ApiError ? ex.fieldErrors.title || ex.message : String(ex));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal open={open} onClose={onClose} title={tab.savedId ? "Update saved query" : "Save query"} subtitle="Saved queries are shared with all users. Only runnable read-only queries can be saved.">
      <form onSubmit={submit} className="space-y-4">
        <Field label="Name" error={err ?? undefined}>
          <input autoFocus required maxLength={160} className="orbit-input" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Revenue by region, last 12 months" />
        </Field>
        <pre className="p-3 rounded-lg bg-orbit-bg border border-orbit-border font-mono text-[11px] text-orbit-text max-h-40 overflow-auto whitespace-pre-wrap">{tab.sql}</pre>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" loading={busy}>{tab.savedId ? "Update" : "Save"}</Button>
        </div>
      </form>
    </Modal>
  );
}

/* ── analyst helpers ────────────────────────────────────────────────── */
function AskModal({ open, onClose, onSql }: { open: boolean; onClose: () => void; onSql: (sql: string, title: string) => void }) {
  const notify = useToast();
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState<string | null>(null);
  const ask = async () => {
    setBusy(true);
    setReason(null);
    try {
      const r = await api<{ sql: string | null; reason?: string; interpretation?: string }>("/sql/ai/generate", { method: "POST", body: { question } });
      if (r.sql) {
        onSql(`-- ${question.replace(/\n/g, " ")}\n${r.sql}`, question.slice(0, 30));
        setQuestion("");
      } else setReason(r.reason || "No valid query");
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal open={open} onClose={onClose} title="Write a query with the AI" subtitle="The local model sees only the schema of the datasets you can read; its SQL is checked by the read-only guard."
      footer={<><Button variant="ghost" onClick={onClose}>Cancel</Button><Button variant="primary" icon={Sparkles} loading={busy} disabled={!question.trim()} onClick={ask}>Write the SQL</Button></>}>
      <Field label="What do you want to see?"><textarea autoFocus rows={3} className="orbit-input" value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="e.g. revenue per region and month over the last 6 months" /></Field>
      {reason && <div className="text-xs text-orbit-amber mt-2">{reason}</div>}
      {busy && <div className="text-[11px] text-orbit-muted mt-2">A local model can need up to a minute…</div>}
    </Modal>
  );
}

function ResultProfile({ result }: { result: SqlResult }) {
  const rows = result.rows;
  return (
    <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-3">
      {result.columns.map((c, i) => {
        const vals = rows.map((r) => r[i]);
        const present = vals.filter((v) => v !== null && v !== undefined);
        const nums = present.filter((v): v is number => typeof v === "number");
        const counts = new Map<string, number>();
        present.forEach((v) => counts.set(String(v), (counts.get(String(v)) || 0) + 1));
        const top = [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 5);
        const mean = nums.length ? nums.reduce((a, b) => a + b, 0) / nums.length : null;
        return (
          <div key={c.name} className="p-3 rounded-lg bg-orbit-card border border-orbit-border text-[11px]">
            <div className="flex items-center gap-2"><span className="font-mono text-xs text-orbit-text">{c.name}</span><Badge className="text-[10px]">{c.type}</Badge></div>
            <div className="grid grid-cols-3 gap-1 mt-2">
              <div><div className="text-orbit-subtle">empty</div><div className="text-orbit-text font-mono">{rows.length ? Math.round(100 * (rows.length - present.length) / rows.length) : 0}%</div></div>
              <div><div className="text-orbit-subtle">distinct</div><div className="text-orbit-text font-mono">{counts.size.toLocaleString()}</div></div>
              {mean !== null && <div><div className="text-orbit-subtle">mean</div><div className="text-orbit-text font-mono">{mean.toLocaleString(undefined, { maximumFractionDigits: 2 })}</div></div>}
            </div>
            {nums.length > 0 && <div className="text-orbit-muted font-mono mt-1">min {Math.min(...nums).toLocaleString()} · max {Math.max(...nums).toLocaleString()} · sum {nums.reduce((a, b) => a + b, 0).toLocaleString(undefined, { maximumFractionDigits: 2 })}</div>}
            {nums.length === 0 && top.length > 0 && <div className="mt-1 space-y-0.5">{top.map(([v, n]) => <div key={v} className="flex justify-between"><span className="truncate text-orbit-text">{v}</span><span className="font-mono text-orbit-muted">{n}</span></div>)}</div>}
          </div>
        );
      })}
      <div className="text-[11px] text-orbit-subtle md:col-span-2 xl:col-span-3">Computed on the {rows.length.toLocaleString()} row(s) returned{result.truncated ? " (truncated result)" : ""}. Use Lakehouse Catalog → Profile for a whole dataset.</div>
    </div>
  );
}

