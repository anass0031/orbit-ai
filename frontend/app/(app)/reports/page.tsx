"use client";

import { BellRing, Mail, Pencil, Play, Plus, Trash2 } from "lucide-react";
import { useSearchParams } from "next/navigation";
import React, { Suspense, useEffect, useState } from "react";
import useSWR from "swr";
import { Badge, Button, Card, ConfirmModal, Drawer, EmptyState, ErrorState, Field, LoadingState, Modal, PageContainer, Segmented, StatusPill } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { ago, dateTime } from "@/lib/format";
import { useToast } from "@/lib/toast";
import type { DashboardItem, SqlQueryItem, SubscriptionItem } from "@/lib/types";

type Form = {
  id?: string; kind: "report" | "alert"; title: string; saved_query_id: string; dashboard_id: string; params: Record<string, string>;
  schedule: { kind: string; every_minutes: number; time: string; weekdays: number[]; day_of_month: number; cron: string };
  condition: { column: string; op: string; value: string; aggregate: string };
  channels: { in_app: boolean; emails: string; format: string }; enabled: boolean;
};
const blank = (): Form => ({
  kind: "report", title: "", saved_query_id: "", dashboard_id: "", params: {},
  schedule: { kind: "daily", every_minutes: 60, time: "07:00", weekdays: [1], day_of_month: 1, cron: "0 7 * * 1-5" },
  condition: { column: "", op: "<", value: "", aggregate: "first" }, channels: { in_app: true, emails: "", format: "table" }, enabled: true,
});
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function Reports() {
  const params = useSearchParams();
  const notify = useToast();
  const { data, error, mutate } = useSWR<SubscriptionItem[]>("/reports", { refreshInterval: 30000 });
  const { data: saved } = useSWR<SqlQueryItem[]>("/sql/saved");
  const { data: boards } = useSWR<DashboardItem[]>("/dashboards");
  const [form, setForm] = useState<Form | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [history, setHistory] = useState<SubscriptionItem | null>(null);
  const [confirm, setConfirm] = useState<SubscriptionItem | null>(null);

  useEffect(() => {
    const q = params.get("query"), d = params.get("dashboard"), kind = params.get("kind");
    if (q || d) setForm({ ...blank(), kind: kind === "alert" ? "alert" : "report", saved_query_id: q || "", dashboard_id: d || "" });
  }, [params]);

  const query = saved?.find((q) => q.id === form?.saved_query_id);
  const open = (s: SubscriptionItem) => setForm({
    id: s.id, kind: s.kind, title: s.title, saved_query_id: s.saved_query_id || "", dashboard_id: s.dashboard_id || "",
    params: Object.fromEntries(Object.entries(s.params || {}).map(([k, v]) => [k, String(v)])),
    schedule: { ...blank().schedule, ...s.schedule }, condition: { column: s.condition?.column || "", op: s.condition?.op || "<",
      value: s.condition?.value != null ? String(s.condition.value) : "", aggregate: s.condition?.aggregate || "first" },
    channels: { in_app: s.channels.in_app, emails: s.channels.emails.join(", "), format: s.channels.format || "table" }, enabled: s.enabled,
  });
  const save = async () => {
    if (!form) return;
    setBusy(true);
    setErrors({});
    const body = {
      kind: form.kind, title: form.title, saved_query_id: form.saved_query_id || null, dashboard_id: form.kind === "report" ? form.dashboard_id || null : null,
      params: form.params, schedule: form.schedule, enabled: form.enabled,
      condition: form.kind === "alert" ? { ...form.condition, value: form.condition.value === "" ? null : Number(form.condition.value) } : null,
      channels: { ...form.channels, emails: form.channels.emails.split(",").map((x) => x.trim()).filter(Boolean) },
    };
    try {
      await api(form.id ? `/reports/${form.id}` : "/reports", { method: form.id ? "PUT" : "POST", body });
      notify(form.id ? "Saved" : form.kind === "alert" ? "Alert created" : "Report scheduled");
      setForm(null);
      mutate();
    } catch (e) {
      if (e instanceof ApiError) setErrors(e.fieldErrors);
      notify(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setBusy(false);
    }
  };
  const runNow = async (s: SubscriptionItem) => {
    try {
      const r = await api<{ result: { status: string; detail?: string; value?: string } }>(`/reports/${s.id}/run`, { method: "POST" });
      notify(`${s.title}: ${r.result.status}${r.result.detail ? ` — ${r.result.detail}` : r.result.value ? ` — ${r.result.value}` : ""}`,
        r.result.status === "failed" ? "error" : "success");
      mutate();
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "error");
    }
  };
  const remove = async () => {
    if (!confirm) return;
    await api(`/reports/${confirm.id}`, { method: "DELETE" }).catch(() => undefined);
    setConfirm(null);
    mutate();
  };

  return (
    <PageContainer>
      <div className="flex justify-between items-center">
        <div className="text-xs text-orbit-muted">Reports and alerts run with your rights, on the platform scheduler (UTC). E-mails need ORBIT_SMTP_HOST (Docker: Mailpit).</div>
        <div className="flex gap-2">
          <Button icon={BellRing} onClick={() => setForm({ ...blank(), kind: "alert", schedule: { ...blank().schedule, kind: "interval", every_minutes: 60 } })}>New alert</Button>
          <Button variant="primary" icon={Plus} onClick={() => setForm(blank())}>New report</Button>
        </div>
      </div>
      <Card padded={false}>
        {error ? <ErrorState error={error} className="m-4" /> : !data ? <LoadingState /> : data.length === 0 ? (
          <EmptyState icon={Mail} title="No report or alert yet" description="Schedule a saved query or a dashboard by e-mail, or watch a number with an alert." />
        ) : (
          <table className="orbit-table w-full">
            <thead><tr><th>Name</th><th>Watches</th><th>Schedule</th><th>Last run</th><th>Next run</th><th className="text-right">Actions</th></tr></thead>
            <tbody>
              {data.map((s) => (
                <tr key={s.id}>
                  <td><div className="flex items-center gap-2">{s.kind === "alert" ? <BellRing className="w-3.5 h-3.5 text-orbit-amber" /> : <Mail className="w-3.5 h-3.5 text-orbit-cyan" />}
                    <span className="text-orbit-text font-semibold">{s.title}</span>{!s.enabled && <Badge>paused</Badge>}{s.triggered && <Badge tone="red" dot>firing</Badge>}</div>
                    {s.kind === "alert" && s.condition && <div className="text-[11px] text-orbit-muted font-mono">{s.condition.op.startsWith("rows") || s.condition.op === "changed" ? s.condition.op : `${s.condition.aggregate}(${s.condition.column}) ${s.condition.op} ${s.condition.value}`}</div>}</td>
                  <td className="text-xs text-orbit-nav">{s.saved_query ? `query “${s.saved_query}”` : `dashboard “${s.dashboard}”`}</td>
                  <td className="text-xs text-orbit-nav">{s.schedule_text}</td>
                  <td className="text-xs">{s.last_status ? <button onClick={() => setHistory(s)} className="flex items-center gap-2"><StatusPill status={s.last_status === "sent" ? "succeeded" : s.last_status === "triggered" ? "warning" : s.last_status === "ok" ? "succeeded" : s.last_status} /><span className="text-orbit-muted">{ago(s.last_run_at)}</span></button> : "—"}</td>
                  <td className="text-xs text-orbit-nav">{s.enabled && s.next_run_at ? dateTime(s.next_run_at) : "—"}</td>
                  <td className="text-right"><div className="inline-flex gap-1">
                    <Button size="sm" icon={Play} onClick={() => runNow(s)}>Run now</Button>
                    <Button size="sm" variant="ghost" icon={Pencil} onClick={() => open(s)} aria-label="Edit" />
                    <Button size="sm" variant="ghost" icon={Trash2} onClick={() => setConfirm(s)} aria-label="Delete" />
                  </div></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <Modal open={!!form} onClose={() => setForm(null)} width="max-w-2xl" title={form?.id ? "Edit" : form?.kind === "alert" ? "New data alert" : "New scheduled report"}
        footer={<><Button variant="ghost" onClick={() => setForm(null)}>Cancel</Button><Button variant="primary" loading={busy} onClick={save}>Save</Button></>}>
        {form && (
          <div className="space-y-3">
            {!form.id && <Segmented value={form.kind} onChange={(v) => setForm({ ...form, kind: v })} options={[{ value: "report", label: "Report (e-mail the result)" }, { value: "alert", label: "Alert (notify on a condition)" }]} />}
            <Field label="Name" error={errors.title}><input className="orbit-input" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></Field>
            <div className="grid grid-cols-2 gap-2">
              <Field label="Saved query" error={errors.saved_query_id}>
                <select className="orbit-input" value={form.saved_query_id} onChange={(e) => setForm({ ...form, saved_query_id: e.target.value, dashboard_id: "" })}>
                  <option value="">—</option>{saved?.map((q) => <option key={q.id} value={q.id}>{q.title}</option>)}
                </select>
              </Field>
              {form.kind === "report" && (
                <Field label="…or dashboard" error={errors.dashboard_id}>
                  <select className="orbit-input" value={form.dashboard_id} onChange={(e) => setForm({ ...form, dashboard_id: e.target.value, saved_query_id: "" })}>
                    <option value="">—</option>{boards?.map((b) => <option key={b.id} value={b.id}>{b.title}</option>)}
                  </select>
                </Field>
              )}
            </div>
            {query?.params?.length ? (
              <div className="grid grid-cols-2 gap-2">{query.params.map((p) => (
                <Field key={p} label={`{{${p}}}`}><input className="orbit-input" value={form.params[p] || ""} onChange={(e) => setForm({ ...form, params: { ...form.params, [p]: e.target.value } })} /></Field>
              ))}</div>
            ) : null}
            {form.kind === "alert" && (
              <div className="p-3 rounded-lg border border-orbit-border space-y-2">
                <div className="orbit-label">Notify me when</div>
                <div className="grid grid-cols-4 gap-2">
                  <select className="orbit-input" value={form.condition.aggregate} onChange={(e) => setForm({ ...form, condition: { ...form.condition, aggregate: e.target.value } })}>
                    {["first", "min", "max", "sum", "avg", "count"].map((a) => <option key={a} value={a}>{a} of</option>)}
                  </select>
                  <input className="orbit-input font-mono" placeholder="column" value={form.condition.column} onChange={(e) => setForm({ ...form, condition: { ...form.condition, column: e.target.value } })} />
                  <select className="orbit-input" value={form.condition.op} onChange={(e) => setForm({ ...form, condition: { ...form.condition, op: e.target.value } })}>
                    {[">", ">=", "<", "<=", "=", "!=", "changed", "rows>0", "rows=0"].map((o) => <option key={o} value={o}>{o}</option>)}
                  </select>
                  <input type="number" className="orbit-input" placeholder="value" disabled={["changed", "rows>0", "rows=0"].includes(form.condition.op)} value={form.condition.value} onChange={(e) => setForm({ ...form, condition: { ...form.condition, value: e.target.value } })} />
                </div>
                {(errors["condition.column"] || errors["condition.op"] || errors["condition.value"]) && <div className="text-[11px] text-orbit-redLight">{errors["condition.column"] || errors["condition.op"] || errors["condition.value"]}</div>}
                <p className="text-[11px] text-orbit-subtle">You are notified when the condition becomes true, once, and again when it recovers.</p>
              </div>
            )}
            <div className="p-3 rounded-lg border border-orbit-border space-y-2">
              <div className="orbit-label">Schedule (UTC)</div>
              <Segmented value={form.schedule.kind} onChange={(v) => setForm({ ...form, schedule: { ...form.schedule, kind: v } })}
                options={[{ value: "interval", label: "Every N min" }, { value: "daily", label: "Daily" }, { value: "weekly", label: "Weekly" }, { value: "monthly", label: "Monthly" }, { value: "cron", label: "Cron" }]} />
              <div className="flex flex-wrap gap-2 items-end">
                {form.schedule.kind === "interval" && <Field label="Minutes"><input type="number" className="orbit-input w-28" value={form.schedule.every_minutes} onChange={(e) => setForm({ ...form, schedule: { ...form.schedule, every_minutes: Number(e.target.value) } })} /></Field>}
                {["daily", "weekly", "monthly"].includes(form.schedule.kind) && <Field label="At"><input className="orbit-input w-24 font-mono" value={form.schedule.time} onChange={(e) => setForm({ ...form, schedule: { ...form.schedule, time: e.target.value } })} /></Field>}
                {form.schedule.kind === "weekly" && <div className="flex gap-1">{DAYS.map((n, i) => {
                  const on = form.schedule.weekdays.includes(i + 1);
                  return <button key={n} onClick={() => setForm({ ...form, schedule: { ...form.schedule, weekdays: on ? form.schedule.weekdays.filter((x) => x !== i + 1) : [...form.schedule.weekdays, i + 1] } })}
                    className={on ? "px-2 py-1 rounded text-[11px] bg-orbit-purple/30 text-orbit-text" : "px-2 py-1 rounded text-[11px] border border-orbit-border text-orbit-muted"}>{n}</button>;
                })}</div>}
                {form.schedule.kind === "monthly" && <Field label="Day"><input type="number" className="orbit-input w-20" value={form.schedule.day_of_month} onChange={(e) => setForm({ ...form, schedule: { ...form.schedule, day_of_month: Number(e.target.value) } })} /></Field>}
                {form.schedule.kind === "cron" && <Field label="Cron"><input className="orbit-input w-48 font-mono" value={form.schedule.cron} onChange={(e) => setForm({ ...form, schedule: { ...form.schedule, cron: e.target.value } })} /></Field>}
              </div>
              {errors.schedule && <div className="text-[11px] text-orbit-redLight">{errors.schedule}</div>}
            </div>
            <div className="grid grid-cols-[1fr_140px] gap-2">
              <Field label="E-mail to" error={errors["channels.emails"] || errors.channels}><input className="orbit-input" placeholder="me@company.com, team@company.com" value={form.channels.emails} onChange={(e) => setForm({ ...form, channels: { ...form.channels, emails: e.target.value } })} /></Field>
              <Field label="Content"><select className="orbit-input" value={form.channels.format} onChange={(e) => setForm({ ...form, channels: { ...form.channels, format: e.target.value } })}><option value="table">Table</option><option value="csv">CSV</option><option value="both">Both</option></select></Field>
            </div>
            <div className="flex gap-4 text-xs text-orbit-text">
              <label className="flex items-center gap-2"><input type="checkbox" checked={form.channels.in_app} onChange={(e) => setForm({ ...form, channels: { ...form.channels, in_app: e.target.checked } })} />Also notify me in the app</label>
              <label className="flex items-center gap-2"><input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} />Active</label>
            </div>
          </div>
        )}
      </Modal>

      <Drawer open={!!history} onClose={() => setHistory(null)} title={history?.title || ""} subtitle="Last executions">
        <div className="space-y-1.5">{history?.history.map((h, i) => (
          <div key={i} className="text-xs p-2 rounded border border-orbit-border">
            <div className="flex items-center gap-2"><Badge tone={h.status === "failed" ? "red" : h.status === "triggered" ? "amber" : "green"}>{h.status}</Badge><span className="text-orbit-muted">{dateTime(h.at)}</span></div>
            {(h.detail || h.value) && <div className="text-orbit-text mt-1 font-mono text-[11px]">{h.detail || h.value}</div>}
          </div>
        ))}</div>
      </Drawer>
      <ConfirmModal open={!!confirm} onClose={() => setConfirm(null)} onConfirm={remove} danger confirmLabel="Delete" title="Delete?" message={<>“{confirm?.title}” stops running.</>} />
    </PageContainer>
  );
}

export default function Page() {
  return <Suspense><Reports /></Suspense>;
}
