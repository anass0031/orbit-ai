"use client";
// Dashboard building blocks: widget editor, "Add to dashboard" dialog, favourite star.
import { Star } from "lucide-react";
import Link from "next/link";
import React, { useEffect, useState } from "react";
import useSWR from "swr";
import { Button, Field, Modal, Segmented, cn } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { useToast } from "@/lib/toast";
import type { DashboardItem, SqlQueryItem, Widget, WidgetType } from "@/lib/types";

export const WIDGET_TYPES: { value: WidgetType; label: string }[] = [
  { value: "kpi", label: "KPI" }, { value: "bar", label: "Bar" }, { value: "bar_stacked", label: "Stacked" }, { value: "bar_horizontal", label: "Horizontal" },
  { value: "line", label: "Line" }, { value: "area", label: "Area" }, { value: "area_stacked", label: "Stacked area" }, { value: "pie", label: "Pie" },
  { value: "donut", label: "Donut" }, { value: "scatter", label: "Scatter" }, { value: "heatmap", label: "Heatmap" }, { value: "pivot", label: "Pivot" },
  { value: "table", label: "Table" },
];

/** Columns that split the values into coloured series (widget option "series"). */
export function seriesOf(w: Pick<Widget, "options">): string[] {
  const s = w.options?.series;
  return Array.isArray(s) ? s.map(String) : typeof s === "string" && s ? [s] : [];
}

export function emptyWidget(): Widget {
  return { id: "", title: "", type: "bar", source: { sql: "" }, x: null, y: [], width: 6, height: "md", options: {} };
}

export function WidgetEditor({ value, onChange }: { value: Widget; onChange: (w: Widget) => void }) {
  const { data: saved } = useSWR<SqlQueryItem[]>("/sql/saved");
  const fromSaved = !!value.source.saved_query_id;
  const set = (patch: Partial<Widget>) => onChange({ ...value, ...patch });
  return (
    <div className="space-y-3">
      <Field label="Title"><input className="orbit-input" value={value.title} onChange={(e) => set({ title: e.target.value })} /></Field>
      <Field label="Type">
        <select className="orbit-input" value={value.type} onChange={(e) => set({ type: e.target.value as WidgetType })}>
          {WIDGET_TYPES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
        </select>
      </Field>
      <Segmented value={fromSaved ? "saved" : "sql"} onChange={(v) => set({ source: v === "saved" ? { saved_query_id: saved?.[0]?.id || "" } : { sql: "" } })}
        options={[{ value: "saved", label: "Saved query" }, { value: "sql", label: "SQL" }]} />
      {fromSaved ? (
        <Field label="Saved query">
          <select className="orbit-input" value={value.source.saved_query_id} onChange={(e) => set({ source: { saved_query_id: e.target.value } })}>
            {saved?.map((q) => <option key={q.id} value={q.id}>{q.title}{q.params?.length ? ` (${q.params.map((p) => `{{${p}}}`).join(", ")})` : ""}</option>)}
          </select>
        </Field>
      ) : (
        <Field label="SQL (read-only, layer.dataset names; {{filter}} for dashboard filters)">
          <textarea rows={6} spellCheck={false} className="orbit-input font-mono text-[11px]" value={value.source.sql || ""} onChange={(e) => set({ source: { sql: e.target.value } })} />
        </Field>
      )}
      {value.type !== "table" && (
        <div className="grid grid-cols-2 gap-2">
          <Field label={value.type === "kpi" ? "—" : "X axis / labels (column)"}><input className="orbit-input font-mono" disabled={value.type === "kpi"} placeholder="auto" value={value.x || ""} onChange={(e) => set({ x: e.target.value || null })} /></Field>
          <Field label="Values (numeric columns, comma separated)"><input className="orbit-input font-mono" placeholder="auto" value={value.y.join(", ")} onChange={(e) => set({ y: e.target.value.split(",").map((x) => x.trim()).filter(Boolean) })} /></Field>
          {value.type !== "kpi" && (
            <Field label="Split by (colour / pivot columns, comma separated)" className="col-span-2">
              <input className="orbit-input font-mono" placeholder="none" value={seriesOf(value).join(", ")}
                onChange={(e) => set({ options: { ...value.options, series: e.target.value.split(",").map((x) => x.trim()).filter(Boolean).slice(0, 2) } })} />
            </Field>
          )}
        </div>
      )}
      <div className="grid grid-cols-2 gap-2">
        <Field label={`Width: ${value.width}/12`}><input type="range" min={2} max={12} value={value.width} onChange={(e) => set({ width: Number(e.target.value) })} className="w-full" /></Field>
        <Field label="Height"><Segmented value={value.height} onChange={(v) => set({ height: v })} options={[{ value: "sm", label: "S" }, { value: "md", label: "M" }, { value: "lg", label: "L" }]} /></Field>
      </div>
    </div>
  );
}

/** Add the current SQL (from SQL Studio or an AI answer) to a dashboard — an existing one or a new one. */
export function AddToDashboard({ open, onClose, sql, title, type = "bar", x, y, options }: {
  open: boolean; onClose: () => void; sql: string; title: string; type?: WidgetType; x?: string | null; y?: string[]; options?: Record<string, unknown>;
}) {
  const notify = useToast();
  const { data: boards, mutate } = useSWR<DashboardItem[]>(open ? "/dashboards" : null);
  const [target, setTarget] = useState("");
  const [newTitle, setNewTitle] = useState("");
  const [w, setW] = useState<Widget>(emptyWidget());
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  useEffect(() => {
    if (open) {
      setW({ ...emptyWidget(), title, type, source: { sql }, x: x ?? null, y: y ?? [], options: options ?? {} });
      setDone(null);
      setTarget("");
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, sql, title, type, x, y]);
  const submit = async () => {
    setBusy(true);
    try {
      let id = target;
      if (!id) {
        const d = await api<{ id: string }>("/dashboards", { method: "POST", body: { title: newTitle || `${title}`.slice(0, 60) || "New dashboard" } });
        id = d.id;
      }
      await api(`/dashboards/${id}/widgets`, { method: "POST", body: w });
      notify("Added to the dashboard");
      mutate();
      setDone(id);
    } catch (e) {
      notify(e instanceof ApiError ? e.message : String(e), "error");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal open={open} onClose={onClose} title="Add to dashboard" width="max-w-2xl"
      footer={done ? <><Button variant="ghost" onClick={onClose}>Close</Button><Link href={`/dashboards/${done}`}><Button variant="primary">Open the dashboard</Button></Link></>
        : <><Button variant="ghost" onClick={onClose}>Cancel</Button><Button variant="primary" loading={busy} onClick={submit}>Add</Button></>}>
      <div className="space-y-3">
        <Field label="Dashboard">
          <select className="orbit-input" value={target} onChange={(e) => setTarget(e.target.value)}>
            <option value="">+ New dashboard…</option>
            {boards?.map((b) => <option key={b.id} value={b.id}>{b.title}</option>)}
          </select>
        </Field>
        {!target && <Field label="New dashboard title"><input className="orbit-input" value={newTitle} placeholder={title} onChange={(e) => setNewTitle(e.target.value)} /></Field>}
        <WidgetEditor value={w} onChange={setW} />
      </div>
    </Modal>
  );
}

export function FavoriteStar({ kind, id, favorites, onChange }: { kind: string; id: string; favorites?: { kind: string; ref_id: string }[]; onChange: () => void }) {
  const on = !!favorites?.some((f) => f.kind === kind && f.ref_id === id);
  const toggle = async (e: React.MouseEvent) => {
    e.stopPropagation();
    e.preventDefault();
    await (on ? api(`/favorites/${kind}/${id}`, { method: "DELETE" }) : api("/favorites", { method: "POST", body: { kind, ref_id: id } })).catch(() => undefined);
    onChange();
  };
  return (
    <button onClick={toggle} title={on ? "Remove from favourites" : "Add to favourites"} aria-label="Favourite" className={cn("shrink-0", on ? "text-orbit-amber" : "text-orbit-subtle hover:text-orbit-amber")}>
      <Star className="w-3.5 h-3.5" fill={on ? "currentColor" : "none"} />
    </button>
  );
}
