"use client";

import { ArrowDown, ArrowLeft, ArrowUp, Copy, Download, Mail, Pencil, Plus, RefreshCw, Save, Trash2, X } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import React, { Suspense, useCallback, useEffect, useState } from "react";
import useSWR from "swr";
import { WidgetChart, downloadCsv } from "@/components/WidgetChart";
import { WidgetEditor, emptyWidget, seriesOf } from "@/components/dashboards";
import { ListEditor, small } from "@/components/pipeline/fields";
import { Button, Card, ConfirmModal, ErrorState, Field, InlineAlert, LoadingState, Modal, PageContainer } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { ago } from "@/lib/format";
import { useToast } from "@/lib/toast";
import type { DashboardDef, DashboardFilter, StaleDataset, Widget, WidgetData } from "@/lib/types";

const HEIGHT = { sm: 160, md: 240, lg: 360 };

function View() {
  const { id } = useParams<{ id: string }>();
  const params = useSearchParams();
  const router = useRouter();
  const { me, can } = useAuth();
  const notify = useToast();
  const { data: d, error, mutate } = useSWR<DashboardDef>(`/dashboards/${id}`);
  const [values, setValues] = useState<Record<string, string>>({});
  const [applied, setApplied] = useState<Record<string, string>>({});
  const [result, setResult] = useState<{ values: Record<string, unknown>; widgets: Record<string, WidgetData>; stale?: StaleDataset[] } | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadedAt, setLoadedAt] = useState<string | null>(null);
  const [edit, setEdit] = useState(params.get("edit") === "1");
  const [draft, setDraft] = useState<DashboardDef | null>(null);
  const [editing, setEditing] = useState<{ index: number; widget: Widget } | null>(null);
  const [saving, setSaving] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const mine = !!d && (d.owner_id === me?.user.id || me?.user.role === "admin") && can("dashboards.write");

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setResult(await api(`/dashboards/${id}/data`, { method: "POST", body: { values: applied } }));
      setLoadedAt(new Date().toISOString());
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setLoading(false);
    }
  }, [id, applied, notify]);
  useEffect(() => { if (d) load(); }, [d, load]);
  useEffect(() => {
    if (!d?.refresh_minutes || edit) return;
    const t = setInterval(load, d.refresh_minutes * 60000);
    return () => clearInterval(t);
  }, [d?.refresh_minutes, edit, load]);
  useEffect(() => { if (edit && d) setDraft(JSON.parse(JSON.stringify(d))); }, [edit, d]);

  const save = async () => {
    if (!draft) return;
    setSaving(true);
    try {
      await api(`/dashboards/${id}`, { method: "PUT", body: draft });
      notify("Dashboard saved");
      setEdit(false);
      router.replace(`/dashboards/${id}`);
      mutate();
    } catch (e) {
      notify(e instanceof ApiError ? e.message : String(e), "error");
    } finally {
      setSaving(false);
    }
  };
  const remove = async () => {
    await api(`/dashboards/${id}`, { method: "DELETE" });
    router.push("/dashboards");
  };
  const duplicate = async () => {
    const c = await api<{ id: string }>(`/dashboards/${id}/duplicate`, { method: "POST" });
    router.push(`/dashboards/${c.id}`);
  };

  if (error) return <PageContainer><ErrorState error={error} /></PageContainer>;
  if (!d) return <LoadingState />;
  const show = edit && draft ? draft : d;
  const move = (i: number, dir: -1 | 1) => setDraft((x) => {
    if (!x) return x;
    const w = [...x.widgets];
    const j = i + dir;
    if (j < 0 || j >= w.length) return x;
    [w[i], w[j]] = [w[j], w[i]];
    return { ...x, widgets: w };
  });

  return (
    <PageContainer>
      {(result?.stale?.length ?? 0) > 0 && (
        <InlineAlert>Old data: {result!.stale!.map((s) => `${s.dataset} was last updated ${s.age_hours} h ago`).join("; ")} (limit {result!.stale![0].limit_hours} h).</InlineAlert>
      )}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <Link href="/dashboards" className="inline-flex items-center gap-1 text-xs text-orbit-muted hover:text-orbit-text"><ArrowLeft className="w-3.5 h-3.5" /> Dashboards</Link>
          {edit && draft ? <input className="block text-lg font-bold text-orbit-text bg-transparent border-b border-orbit-purple focus:outline-none mt-1" value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} />
            : <h2 className="text-lg font-bold text-orbit-text mt-1">{d.title}</h2>}
          {!edit && d.description && <p className="text-xs text-orbit-muted">{d.description}</p>}
        </div>
        <div className="flex flex-wrap gap-2">
          {!edit && <Button size="sm" icon={RefreshCw} loading={loading} onClick={load}>Refresh{loadedAt ? ` · ${ago(loadedAt)}` : ""}</Button>}
          {!edit && can("reports.write") && <Link href={`/reports?dashboard=${d.id}`}><Button size="sm" icon={Mail}>Schedule by e-mail</Button></Link>}
          {!edit && can("dashboards.write") && <Button size="sm" icon={Copy} onClick={duplicate}>Duplicate</Button>}
          {mine && !edit && <Button size="sm" variant="primary" icon={Pencil} onClick={() => setEdit(true)}>Edit</Button>}
          {edit && <>
            <Button size="sm" icon={Plus} onClick={() => setEditing({ index: -1, widget: emptyWidget() })}>Add widget</Button>
            <Button size="sm" variant="ghost" icon={X} onClick={() => { setEdit(false); router.replace(`/dashboards/${id}`); }}>Cancel</Button>
            <Button size="sm" variant="primary" icon={Save} loading={saving} onClick={save}>Save</Button>
            <Button size="sm" variant="danger" icon={Trash2} onClick={() => setConfirm(true)} aria-label="Delete" />
          </>}
        </div>
      </div>

      {edit && draft && (
        <Card>
          <div className="grid md:grid-cols-3 gap-3">
            <Field label="Description" className="md:col-span-2"><input className="orbit-input" value={draft.description || ""} onChange={(e) => setDraft({ ...draft, description: e.target.value })} /></Field>
            <Field label="Auto-refresh (minutes, empty = off)"><input type="number" className="orbit-input" value={draft.refresh_minutes ?? ""} onChange={(e) => setDraft({ ...draft, refresh_minutes: e.target.value ? Number(e.target.value) : null })} /></Field>
          </div>
          <label className="flex items-center gap-2 text-xs text-orbit-text mt-3"><input type="checkbox" checked={draft.shared} onChange={(e) => setDraft({ ...draft, shared: e.target.checked })} />Shared with every user</label>
          <div className="mt-3">
            <div className="orbit-label mb-1">Filters — use them as {"{{name}}"} in the widget queries</div>
            <ListEditor<DashboardFilter> disabled={false} items={draft.filters} empty={{ name: "", type: "string", default: "", label: "" }} addLabel="Add a filter"
              onChange={(v) => setDraft({ ...draft, filters: v })} render={(f, up) => (
                <div className="grid grid-cols-4 gap-1.5">
                  <input className={`${small} font-mono`} placeholder="name" value={f.name} onChange={(e) => up({ name: e.target.value })} />
                  <input className={small} placeholder="label" value={f.label} onChange={(e) => up({ label: e.target.value })} />
                  <select className={small} value={f.type} onChange={(e) => up({ type: e.target.value as DashboardFilter["type"] })}>{["string", "integer", "number", "date", "boolean"].map((t) => <option key={t}>{t}</option>)}</select>
                  <input className={small} placeholder="default" value={f.default == null ? "" : String(f.default)} onChange={(e) => up({ default: e.target.value })} />
                </div>
              )} />
          </div>
        </Card>
      )}

      {!edit && d.filters.length > 0 && (
        <Card padded={false} className="p-3 flex flex-wrap items-end gap-3">
          {d.filters.map((f) => (
            <Field key={f.name} label={f.label || f.name} className="w-48">
              <input type={f.type === "date" ? "date" : f.type === "integer" || f.type === "number" ? "number" : "text"} className="orbit-input"
                value={values[f.name] ?? (f.default == null ? "" : String(f.default))} onChange={(e) => setValues({ ...values, [f.name]: e.target.value })} />
            </Field>
          ))}
          <Button variant="primary" size="sm" onClick={() => setApplied(values)}>Apply</Button>
        </Card>
      )}

      {show.widgets.length === 0 ? (
        <InlineAlert tone="gray">{mine ? "Edit the dashboard and add a widget, or use “Add to dashboard” from SQL Studio or the AI analyst." : "This dashboard has no widget yet."}</InlineAlert>
      ) : (
        <div className="grid grid-cols-12 gap-4">
          {show.widgets.map((w, i) => {
            const r = result?.widgets[w.id];
            return (
              <div key={w.id || i} className="min-w-0" style={{ gridColumn: `span ${w.width} / span ${w.width}` }}>
              <Card padded={false} className="p-4 h-full">
                <div className="flex items-center gap-2 mb-2">
                  <span className="text-sm font-semibold text-orbit-text truncate">{w.title}</span>
                  {r && !r.error && <span className="text-[10px] text-orbit-subtle">{r.row_count} row(s){r.truncated ? " (truncated)" : ""}</span>}
                  <span className="ml-auto flex items-center gap-1">
                    {edit ? <>
                      <button onClick={() => move(i, -1)} className="text-orbit-muted hover:text-orbit-text" aria-label="Move up"><ArrowUp className="w-3.5 h-3.5" /></button>
                      <button onClick={() => move(i, 1)} className="text-orbit-muted hover:text-orbit-text" aria-label="Move down"><ArrowDown className="w-3.5 h-3.5" /></button>
                      <button onClick={() => setEditing({ index: i, widget: JSON.parse(JSON.stringify(w)) })} className="text-orbit-muted hover:text-orbit-text" aria-label="Edit widget"><Pencil className="w-3.5 h-3.5" /></button>
                      <button onClick={() => setDraft({ ...draft!, widgets: draft!.widgets.filter((_x, j) => j !== i) })} className="text-orbit-muted hover:text-orbit-redLight" aria-label="Remove widget"><Trash2 className="w-3.5 h-3.5" /></button>
                    </> : r && !r.error && <button onClick={() => downloadCsv(w.title, r.columns, r.rows)} className="text-orbit-muted hover:text-orbit-text" title="Download CSV"><Download className="w-3.5 h-3.5" /></button>}
                  </span>
                </div>
                {!r ? <LoadingState /> : r.error ? <InlineAlert tone="red">{r.error}</InlineAlert>
                  : <WidgetChart type={w.type} columns={r.columns} rows={r.rows} x={w.x} y={w.y} series={seriesOf(w)} height={HEIGHT[w.height]} />}
              </Card>
              </div>
            );
          })}
        </div>
      )}

      <Modal open={!!editing} onClose={() => setEditing(null)} title={editing?.index === -1 ? "Add widget" : "Edit widget"} width="max-w-2xl"
        subtitle="Saved changes are checked: read-only SQL over datasets you can read; {{filters}} must exist."
        footer={<><Button variant="ghost" onClick={() => setEditing(null)}>Cancel</Button><Button variant="primary" onClick={() => {
          if (!editing || !draft) return;
          const ws = [...draft.widgets];
          if (editing.index === -1) ws.push(editing.widget); else ws[editing.index] = editing.widget;
          setDraft({ ...draft, widgets: ws });
          setEditing(null);
        }}>Apply</Button></>}>
        {editing && <WidgetEditor value={editing.widget} onChange={(w) => setEditing({ ...editing, widget: w })} />}
      </Modal>
      <ConfirmModal open={confirm} onClose={() => setConfirm(false)} onConfirm={remove} danger confirmLabel="Delete" title="Delete this dashboard?"
        message="The dashboard is removed for everyone. Saved queries and datasets are kept." />
    </PageContainer>
  );
}

export default function Page() {
  return <Suspense><View /></Suspense>;
}
