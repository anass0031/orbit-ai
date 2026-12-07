"use client";

import { ArrowLeft, Pause, Pencil, Play, Plus, Power, RefreshCw, RotateCcw, Trash2 } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import React, { useState } from "react";
import useSWR from "swr";
import {
  CONNECTOR_LABEL, ConfigForm, ConnectorIcon, MODE_LABEL, ObjectSchemaTable, TestResult, jobSchedule,
} from "@/components/data/SourceParts";
import {
  Badge, Button, Card, CardHeader, ConfirmModal, DataTable, EmptyState, ErrorState, InlineAlert, LoadingState, Modal,
  PageContainer, StatusPill, cn,
} from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { ago, compact, dateTime, duration } from "@/lib/format";
import { useToast } from "@/lib/toast";
import { SourceDomainPicker } from "@/components/data/DomainCatalog";
import type { ConnectorDef, IngestionJob, IngestionRun, Page, Source, SourceObject } from "@/lib/types";

export default function SourceDetailPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { can } = useAuth();
  const notify = useToast();
  const write = can("sources.write");
  const runJobs = can("ingestion.run");
  const { data: s, error, mutate } = useSWR<Source>(`/sources/${id}`);
  const { data: objects, mutate: mutateObjects } = useSWR<SourceObject[]>(`/sources/${id}/objects`);
  const { data: jobs, mutate: mutateJobs } = useSWR<IngestionJob[]>(`/ingestion-jobs?source_id=${id}`, { refreshInterval: 5000 });
  const { data: runs } = useSWR<Page<IngestionRun>>(`/ingestion-runs?source_id=${id}&limit=10`, { refreshInterval: 5000 });
  const { data: connectors } = useSWR<ConnectorDef[]>("/connectors");
  const [busy, setBusy] = useState<string | null>(null);
  const [openObject, setOpenObject] = useState<string | null>(null);
  const [edit, setEdit] = useState<Record<string, unknown> | null>(null);
  const [editErrors, setEditErrors] = useState<Record<string, string>>({});
  const [confirm, setConfirm] = useState<null | { title: string; message: string; run: () => Promise<void> }>(null);

  const act = async (key: string, fn: () => Promise<unknown>, ok?: string) => {
    setBusy(key);
    try {
      await fn();
      if (ok) notify(ok);
      await Promise.all([mutate(), mutateObjects(), mutateJobs()]);
    } catch (e) {
      notify(e instanceof ApiError ? e.message : String(e), "error");
    } finally {
      setBusy(null);
    }
  };

  const saveConfig = async () => {
    setEditErrors({});
    try {
      await api(`/sources/${id}`, { method: "PATCH", body: { config: edit } });
      notify("Configuration saved — test the connection again to reactivate the source");
      setEdit(null);
      mutate();
    } catch (e) {
      if (e instanceof ApiError) setEditErrors({ ...e.fieldErrors, _: e.message });
    }
  };

  if (error) return <PageContainer><ErrorState error={error} onRetry={() => mutate()} /></PageContainer>;
  if (!s) return <LoadingState />;
  const conn = connectors?.find((c) => c.type === s.connector_type);
  const objName = (oid?: string | null) => objects?.find((o) => o.id === oid)?.name || "—";

  return (
    <PageContainer>
      <Link href="/sources" className="inline-flex items-center gap-1 text-xs text-orbit-muted hover:text-orbit-text"><ArrowLeft className="w-3.5 h-3.5" /> All sources</Link>

      <Card>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex items-center gap-3">
            <ConnectorIcon type={s.connector_type} className="w-10 h-10" />
            <div>
              <div className="flex items-center gap-2"><h2 className="text-base font-bold text-orbit-text">{s.name}</h2><StatusPill status={s.status} /></div>
              <div className="text-xs text-orbit-muted">{CONNECTOR_LABEL[s.connector_type]} · created {dateTime(s.created_at)} · last sync {ago(s.last_sync_at)}</div>
              <div className="mt-1"><SourceDomainPicker sourceId={s.id} domainId={s.domain_id} onChanged={() => mutate()} /></div>
            </div>
          </div>
          {write && (
            <div className="flex flex-wrap gap-2">
              <Button size="sm" icon={RefreshCw} loading={busy === "test"} onClick={() => act("test", () => api(`/sources/${id}/test`, { method: "POST" }))}>Test</Button>
              <Button size="sm" icon={RefreshCw} loading={busy === "discover"} onClick={() => act("discover", () => api(`/sources/${id}/discover`, { method: "POST" }), "Schema discovered")}>Discover</Button>
              <Button size="sm" icon={Pencil} onClick={() => { setEdit({ ...s.config }); setEditErrors({}); }}>Edit</Button>
              {(s.connector_type === "postgres" || s.connector_type === "mysql") && (
                <Button size="sm" variant={s.write_enabled ? "danger" : "secondary"} loading={busy === "write"}
                  title="Database output nodes of the ETL pipelines can write into this database"
                  onClick={() => act("write", () => api(`/sources/${id}/write-access`, { method: "POST", body: { enabled: !s.write_enabled } }),
                    s.write_enabled ? "Pipelines can no longer write here" : "Pipelines may now write into this database")}>
                  {s.write_enabled ? "Forbid pipeline writes" : "Allow pipelines to write"}
                </Button>
              )}
              {s.status === "active" ? (
                <Button size="sm" icon={Power} onClick={() => act("status", () => api(`/sources/${id}/disable`, { method: "POST" }), "Source disabled")}>Disable</Button>
              ) : (
                <Button size="sm" variant="primary" icon={Power} disabled={!s.last_test_ok} loading={busy === "status"}
                  onClick={() => act("status", () => api(`/sources/${id}/activate`, { method: "POST" }), "Source activated")}>Activate</Button>
              )}
              <Button size="sm" variant="danger" icon={Trash2} onClick={() => setConfirm({
                title: "Delete this source?", message: "Its discovered objects, jobs and run history are deleted. Bronze datasets already written are kept.",
                run: async () => { await api(`/sources/${id}`, { method: "DELETE" }); notify("Source deleted"); router.push("/sources"); },
              })}>Delete</Button>
            </div>
          )}
        </div>
        <div className="grid md:grid-cols-2 gap-4 mt-4">
          <TestResult ok={s.last_test_ok} message={s.last_test_message} at={s.last_tested_at} />
          <div className="grid grid-cols-2 gap-x-4 gap-y-1.5 text-[11px]">
            {Object.entries(s.config).filter(([, v]) => v !== "" && v !== null && v !== undefined).slice(0, 10).map(([k, v]) => (
              <div key={k} className="min-w-0"><span className="text-orbit-subtle">{k}</span> <span className="font-mono text-orbit-text break-all">{String(v)}</span></div>
            ))}
          </div>
        </div>
      </Card>

      <Card>
        <CardHeader title="Ingestion jobs" subtitle="Each job loads one object into a Bronze dataset"
          right={runJobs && s.status === "active" && objects?.length ? (
            <Link href={`/sources/new?source=${id}&step=job`}><Button size="sm" variant="primary" icon={Plus}>New job</Button></Link>
          ) : undefined} />
        {s.status !== "active" && <InlineAlert className="mb-3">The source must be active (after a successful test) to run jobs.</InlineAlert>}
        {!jobs ? <LoadingState /> : jobs.length === 0 ? <div className="text-xs text-orbit-muted">No job yet.</div> : (
          <table className="orbit-table w-full">
            <thead><tr><th>Job</th><th>Mode</th><th>Schedule</th><th>Watermark / position</th><th>Next run</th><th>Last run</th><th /></tr></thead>
            <tbody>
              {jobs.map((j) => (
                <tr key={j.id}>
                  <td><div className="text-orbit-text">{j.name}</div><div className="text-[11px] text-orbit-subtle font-mono">{objName(j.source_object_id)} → bronze.{j.destination_name}</div></td>
                  <td><Badge tone={j.mode === "streaming" ? "cyan" : j.mode === "incremental" ? "purple" : "gray"}>{MODE_LABEL[j.mode]}</Badge>
                    {j.status === "paused" && <Badge tone="amber" className="ml-1">paused</Badge>}</td>
                  <td className="text-[11px] text-orbit-muted">{jobSchedule(j)}</td>
                  <td className="text-[11px] font-mono text-orbit-muted max-w-[200px] truncate" title={j.watermark_value || undefined}>
                    {j.mode === "incremental" ? `${j.watermark_column} > ${j.watermark_value ?? "(first load)"}` : j.mode === "streaming" ? j.watermark_value || "—" : "—"}
                  </td>
                  <td className="text-[11px] text-orbit-muted">{j.next_run_at && j.status === "active" ? dateTime(j.next_run_at) : "—"}</td>
                  <td className="text-[11px] text-orbit-muted">{ago(j.last_run_at)}</td>
                  <td className="text-right whitespace-nowrap">
                    {runJobs && (
                      <span className="inline-flex gap-1">
                        {j.mode !== "streaming" && <Button size="sm" icon={Play} loading={busy === `run-${j.id}`} disabled={j.status !== "active" || s.status !== "active"}
                          onClick={() => act(`run-${j.id}`, () => api(`/ingestion-jobs/${j.id}/run`, { method: "POST" }), "Run started")}>Run</Button>}
                        <Button size="sm" icon={j.status === "active" ? Pause : Play}
                          onClick={() => act(`p-${j.id}`, () => api(`/ingestion-jobs/${j.id}/${j.status === "active" ? "pause" : "resume"}`, { method: "POST" }))}>
                          {j.status === "active" ? "Pause" : "Resume"}</Button>
                        {j.mode === "incremental" && j.watermark_value && <Button size="sm" icon={RotateCcw} title="Next run reloads every row"
                          onClick={() => setConfirm({ title: "Reset the watermark?", message: "The next run reads every row again and appends them to Bronze (duplicates of rows already loaded).",
                            run: () => act("reset", () => api(`/ingestion-jobs/${j.id}/reset-watermark`, { method: "POST" }), "Watermark reset") })}>Reset</Button>}
                        <button className="p-1.5 text-orbit-subtle hover:text-orbit-redLight" aria-label="Delete job" onClick={() => setConfirm({
                          title: "Delete this job?", message: "Its run history is deleted. The Bronze dataset is kept.",
                          run: () => act("del", () => api(`/ingestion-jobs/${j.id}`, { method: "DELETE" }), "Job deleted"),
                        })}><Trash2 className="w-3.5 h-3.5" /></button>
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <Card>
        <CardHeader title="Recent runs" right={<Link href="/ingestion" className="text-xs text-orbit-purpleLight hover:underline">All runs</Link>} />
        {!runs ? <LoadingState /> : runs.items.length === 0 ? <div className="text-xs text-orbit-muted">No run yet.</div> : (
          <table className="orbit-table w-full">
            <thead><tr><th>Job</th><th>Trigger</th><th>Status</th><th>Started</th><th>Duration</th><th className="text-right">Rows</th></tr></thead>
            <tbody>
              {runs.items.map((r) => (
                <tr key={r.id} className="cursor-pointer" onClick={() => router.push(`/ingestion/runs/${r.id}`)}>
                  <td className="text-orbit-text">{r.job_name}</td>
                  <td className="text-[11px] text-orbit-muted">{r.trigger}</td>
                  <td><StatusPill status={r.status} /></td>
                  <td className="text-orbit-muted">{ago(r.started_at || r.queued_at)}</td>
                  <td className="font-mono">{duration(r.duration_ms)}</td>
                  <td className="text-right font-mono">{compact(r.records_out)}{r.records_quarantined ? <span className="text-orbit-amber"> +{r.records_quarantined}⚠</span> : null}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <Card>
        <CardHeader title="Discovered objects" subtitle="Schema read from the source; click an object for its columns and sample rows" />
        {!objects ? <LoadingState /> : objects.length === 0 ? (
          <EmptyState title="Nothing discovered yet" description={write ? "Use Discover to read the tables, endpoints or topics of this source." : undefined} />
        ) : (
          <div className="space-y-2">
            {objects.map((o) => (
              <div key={o.id} className="rounded-xl border border-orbit-border">
                <button className={cn("w-full flex items-center justify-between p-3 text-xs", openObject === o.id && "border-b border-orbit-border")}
                  onClick={() => setOpenObject(openObject === o.id ? null : o.id)}>
                  <span className="flex items-center gap-2"><span className="font-mono text-orbit-text">{o.name}</span><Badge>{o.object_type}</Badge>
                    {o.warnings.length > 0 && <Badge tone="amber">{o.warnings.length} warning(s)</Badge>}</span>
                  <span className="text-orbit-muted">{o.schema.length ? `${compact(o.row_estimate)} rows · ${o.schema.length} columns · ${ago(o.discovered_at)}` : "no schema"}</span>
                </button>
                {openObject === o.id && (
                  <div className="p-3 space-y-3">
                    {o.warnings.map((w) => <InlineAlert key={w}>{w}</InlineAlert>)}
                    {o.schema.length > 0 && <ObjectSchemaTable schema={o.schema} profile={o.profile} primaryKey={o.inferred_primary_key} timestampColumns={o.inferred_timestamp_columns} />}
                    {o.sample_rows.length > 0 && <DataTable columns={o.schema.map((c) => c.name)} rows={o.sample_rows.slice(0, 10)} maxHeight="240px" />}
                    {runJobs && s.status === "active" && o.schema.length > 0 && (
                      <Link href={`/sources/new?source=${id}&step=job&object=${o.id}`}><Button size="sm" icon={Plus}>Create a job for this object</Button></Link>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </Card>

      <Modal open={!!edit} onClose={() => setEdit(null)} title="Edit connection" width="max-w-2xl"
        subtitle="Leave a password / token empty to keep the stored value. The source must be tested again after a change."
        footer={<><Button variant="ghost" onClick={() => setEdit(null)}>Cancel</Button><Button variant="primary" onClick={saveConfig}>Save</Button></>}>
        {editErrors._ && <InlineAlert tone="red">{editErrors._}</InlineAlert>}
        {edit && conn && <ConfigForm fields={conn.fields} config={edit} onChange={setEdit} errors={editErrors} hasSecret={s.has_secret} />}
      </Modal>
      <ConfirmModal open={!!confirm} onClose={() => setConfirm(null)} danger title={confirm?.title || ""} message={confirm?.message || ""} confirmLabel="Confirm"
        onConfirm={async () => { const c = confirm; setConfirm(null); if (c) await c.run(); }} />
    </PageContainer>
  );
}
