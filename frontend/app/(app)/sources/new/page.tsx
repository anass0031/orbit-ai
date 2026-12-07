"use client";

import { ArrowLeft, ArrowRight, CheckCircle2, ExternalLink, RefreshCw, X } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import React, { Suspense, useEffect, useMemo, useState } from "react";
import useSWR from "swr";
import { RunLogs } from "@/components/data/RunParts";
import { CONNECTOR_LABEL, ConfigForm, ConnectorIcon, MODE_LABEL, ObjectSchemaTable, TestResult } from "@/components/data/SourceParts";
import { Badge, Button, ConfirmModal, DataTable, Field, InlineAlert, LoadingState, PageContainer, StatusPill, cn } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { compact } from "@/lib/format";
import { useToast } from "@/lib/toast";
import type { ConnectorDef, IngestionRunDetail, JobMode, Source, SourceObject } from "@/lib/types";

const STEPS = ["Connector", "Connection", "Test", "Schema", "Ingestion"];
const SNAKE = /^[a-z][a-z0-9_]{0,62}$/;
const snake = (s: string) => s.trim().toLowerCase().normalize("NFKD").replace(/[^a-z0-9_]+/g, "_").replace(/^_+|_+$/g, "")
  .replace(/^(\d)/, "ds_$1").slice(0, 63);
const objectLabel = (o: SourceObject) => (o.object_type === "table" || o.object_type === "view" ? o.name.split(".").pop()! : o.name.replace(/^\/+|\/+$/g, "").split("/").pop() || o.name);

const MODE_TEXT: Record<JobMode, string> = {
  full: "Read everything once and write a new Bronze version that replaces the data.",
  incremental: "Read only rows whose watermark column is newer than the last run, and append them. Can repeat every N minutes.",
  scheduled: "A full load repeated automatically every N minutes by the scheduler.",
  streaming: "Kafka micro-batches every N seconds when new messages arrive, appended to Bronze.",
};

function Wizard() {
  const params = useSearchParams();
  const router = useRouter();
  const notify = useToast();
  const { data: connectors } = useSWR<ConnectorDef[]>("/connectors");

  const [step, setStep] = useState(0);
  const [type, setType] = useState<string>(params.get("type") || "");
  const [config, setConfig] = useState<Record<string, unknown>>({});
  const [name, setName] = useState("");
  const [source, setSource] = useState<Source | null>(null);
  const [objects, setObjects] = useState<SourceObject[]>([]);
  const [objectId, setObjectId] = useState("");
  const [mode, setMode] = useState<JobMode>("full");
  const [intervalMin, setIntervalMin] = useState(15);
  const [repeat, setRepeat] = useState(false);
  const [watermark, setWatermark] = useState("");
  const [batchInterval, setBatchInterval] = useState(15);
  const [dest, setDest] = useState("");
  const [destEdited, setDestEdited] = useState(false);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [runId, setRunId] = useState<string | null>(null);
  const [streamJob, setStreamJob] = useState(false);
  const [confirmCancel, setConfirmCancel] = useState(false);

  const conn = connectors?.find((c) => c.type === type);
  const obj = objects.find((o) => o.id === objectId);
  const { data: run } = useSWR<IngestionRunDetail>(runId ? `/ingestion-runs/${runId}` : null, {
    refreshInterval: (d) => (!d || d.status === "queued" || d.status === "running" ? 1000 : 0),
  });

  // Resume for an existing source: /sources/new?source=<id>[&step=job]
  useEffect(() => {
    const sid = params.get("source");
    if (!sid) return;
    (async () => {
      const s = await api<Source>(`/sources/${sid}`);
      const objs = await api<SourceObject[]>(`/sources/${sid}/objects`);
      setSource(s);
      setType(s.connector_type);
      setName(s.name);
      setConfig(s.config);
      setObjects(objs);
      const pre = params.get("object");
      setObjectId(objs.find((o) => o.id === pre)?.id || objs[0]?.id || "");
      setStep(params.get("step") === "job" && objs.length ? 4 : 2);
    })().catch((e) => notify(e.message, "error"));
  }, [params, notify]);

  useEffect(() => {
    if (conn && !source && Object.keys(config).length === 0) {
      setConfig(Object.fromEntries(conn.fields.filter((f) => f.default !== null && f.default !== undefined).map((f) => [f.name, f.default])));
    }
    if (conn && !conn.modes.includes(mode) && !(mode === "scheduled" && conn.modes.includes("full"))) setMode(conn.modes[0]);
  }, [conn, config, source, mode]);

  useEffect(() => {
    if (!obj) return;
    if (!destEdited) setDest(snake(`${source?.name ?? ""}_${objectLabel(obj)}`));
    setWatermark((w) => (obj.schema.some((c) => c.name === w) ? w : obj.inferred_timestamp_columns[0] || ""));
  }, [obj, destEdited, source]);

  const fail = (e: unknown) => setErrors(e instanceof ApiError ? { ...e.fieldErrors, _: e.message } : { _: String(e) });

  const saveConnection = async () => {
    setErrors({});
    if (!name.trim()) return setErrors({ name: "A display name is required" });
    setBusy(true);
    try {
      setSource(source
        ? await api<Source>(`/sources/${source.id}`, { method: "PATCH", body: { name, config } })
        : await api<Source>("/sources", { method: "POST", body: { name, connector_type: type, config } }));
      setStep(2);
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  };

  const runTest = async () => {
    if (!source) return;
    setBusy(true);
    setErrors({});
    try {
      await api(`/sources/${source.id}/test`, { method: "POST" });
      setSource(await api<Source>(`/sources/${source.id}`));
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  };

  const discover = async () => {
    if (!source) return;
    setBusy(true);
    setErrors({});
    try {
      const objs = await api<SourceObject[]>(`/sources/${source.id}/discover`, { method: "POST" });
      setObjects(objs);
      if (!objs.find((o) => o.id === objectId)) setObjectId(objs.find((o) => o.schema.length)?.id || objs[0]?.id || "");
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (step === 3 && source && objects.length === 0 && !busy) discover();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step, source]);

  const createJob = async () => {
    if (!source || !obj) return;
    setBusy(true);
    setErrors({});
    try {
      if (source.status !== "active") await api(`/sources/${source.id}/activate`, { method: "POST" });
      const res = await api<{ job: { id: string }; run: { id: string } | null }>("/ingestion-jobs", {
        method: "POST",
        body: {
          source_id: source.id, source_object_id: obj.id, mode, destination_name: dest,
          watermark_column: mode === "incremental" ? watermark : null,
          schedule_interval_minutes: mode === "scheduled" || (mode === "incremental" && repeat) ? intervalMin : null,
          batch_interval_seconds: mode === "streaming" ? batchInterval : null, run_now: true,
        },
      });
      setSource(await api<Source>(`/sources/${source.id}`));
      if (res.run) setRunId(res.run.id);
      if (mode === "streaming") setStreamJob(true);
      notify(mode === "streaming" ? "Streaming job created — the first batch starts within a few seconds" : "Job created — first load started");
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  };

  const cancelWizard = async () => {
    if (source && source.status === "draft" && !params.get("source")) {
      await api(`/sources/${source.id}`, { method: "DELETE" }).catch(() => undefined);
    }
    router.push("/sources");
  };

  const canNext = useMemo(() => {
    switch (step) {
      case 0: return !!conn;
      case 1: return true;
      case 2: return !!source?.last_test_ok;
      case 3: return !!obj && obj.schema.length > 0;
      default: return false;
    }
  }, [step, conn, source, obj]);
  const jobValid = SNAKE.test(dest) && (mode !== "incremental" || !!watermark) && (mode !== "streaming" || (batchInterval >= 5 && batchInterval <= 3600))
    && (!(mode === "scheduled" || (mode === "incremental" && repeat)) || intervalMin >= 1);
  const done = !!run || streamJob;

  return (
    <PageContainer className="max-w-5xl">
      <div className="grid grid-cols-5 gap-2">
        {STEPS.map((label, i) => (
          <div key={label} className={cn("p-2.5 rounded-xl border text-[11px] font-semibold transition",
            step === i ? "bg-orbit-purple/20 border-orbit-purple text-orbit-text"
              : step > i ? "bg-orbit-green/10 border-orbit-green/40 text-orbit-green" : "bg-orbit-card border-orbit-border text-orbit-muted")}>
            <div className="text-[10px] opacity-70">Step {i + 1}</div>{label}
          </div>
        ))}
      </div>

      <div className="p-6 rounded-2xl bg-orbit-card border border-orbit-border space-y-5">
        {errors._ && <InlineAlert tone="red">{errors._}</InlineAlert>}

        {step === 0 && (
          <div className="space-y-4">
            <h3 className="text-base font-bold text-orbit-text">Choose a connector</h3>
            {!connectors ? <LoadingState /> : (
              <div className="grid sm:grid-cols-2 gap-3">
                {connectors.map((c) => (
                  <button key={c.type} onClick={() => { setType(c.type); setConfig({}); }}
                    className={cn("p-4 rounded-xl border text-left space-y-2 transition",
                      type === c.type ? "bg-orbit-purple/20 border-orbit-purple" : "bg-orbit-bg border-orbit-border hover:border-orbit-borderStrong")}>
                    <div className="flex items-center justify-between">
                      <ConnectorIcon type={c.type} />
                      <span className="flex gap-1">{c.modes.map((m) => <Badge key={m} className="text-[10px] px-1.5">{m}</Badge>)}</span>
                    </div>
                    <div className="text-sm font-bold text-orbit-text">{c.label}</div>
                    <div className="text-[11px] text-orbit-muted">{c.description}</div>
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        {step === 1 && conn && (
          <div className="space-y-4">
            <h3 className="text-base font-bold text-orbit-text">Connection details — {CONNECTOR_LABEL[conn.type]}</h3>
            <Field label="Display name" error={errors.name}>
              <input className="orbit-input" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Shop database" />
            </Field>
            <ConfigForm fields={conn.fields} config={config} onChange={setConfig} errors={errors} hasSecret={source?.has_secret} />
            {conn.category === "databases" && (
              <InlineAlert tone="cyan">ORBIT opens read-only sessions with a statement timeout and never writes to the source. A user with SELECT rights is enough.</InlineAlert>
            )}
            <InlineAlert tone="cyan">Passwords and tokens are encrypted (Fernet) before being stored and are never shown again.</InlineAlert>
          </div>
        )}

        {step === 2 && source && (
          <div className="space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-bold text-orbit-text">Test the connection</h3>
              <Button icon={RefreshCw} loading={busy} onClick={runTest}>Run the test</Button>
            </div>
            <TestResult ok={source.last_test_ok} message={source.last_test_message} at={source.last_tested_at} />
            {source.last_test_ok === false && <div className="text-xs text-orbit-muted">Go back to fix the configuration, then test again. A source can only be activated after a successful test.</div>}
          </div>
        )}

        {step === 3 && (
          <div className="space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-bold text-orbit-text">Discovered {conn?.type === "kafka" ? "topics" : conn?.type === "rest_api" ? "endpoints" : "tables"}</h3>
              <Button icon={RefreshCw} size="sm" loading={busy} onClick={discover}>Discover again</Button>
            </div>
            {busy && objects.length === 0 && <LoadingState label="Reading the schema and sampling rows…" />}
            <div className="space-y-2">
              {objects.map((o) => (
                <label key={o.id} className={cn("flex items-center justify-between p-3 rounded-xl border cursor-pointer text-xs",
                  objectId === o.id ? "bg-orbit-purple/10 border-orbit-purple/60" : "bg-orbit-bg border-orbit-border")}>
                  <span className="flex items-center gap-3">
                    <input type="radio" checked={objectId === o.id} onChange={() => setObjectId(o.id)} />
                    <span className="font-mono text-orbit-text">{o.name}</span><Badge>{o.object_type}</Badge>
                  </span>
                  <span className={o.schema.length ? "text-orbit-muted" : "text-orbit-amber"}>
                    {o.schema.length ? `${compact(o.row_estimate)} rows · ${o.schema.length} columns` : "no schema"}
                  </span>
                </label>
              ))}
            </div>
            {obj && (
              <>
                {obj.warnings.map((w) => <InlineAlert key={w}>{w}</InlineAlert>)}
                {obj.schema.length > 0 && (
                  <>
                    <ObjectSchemaTable schema={obj.schema} profile={obj.profile} primaryKey={obj.inferred_primary_key} timestampColumns={obj.inferred_timestamp_columns} />
                    <DataTable columns={obj.schema.map((c) => c.name)} rows={obj.sample_rows.slice(0, 10)} maxHeight="260px" />
                  </>
                )}
              </>
            )}
          </div>
        )}

        {step === 4 && conn && obj && (
          <div className="space-y-4">
            <h3 className="text-base font-bold text-orbit-text">Ingestion job — <span className="font-mono">{obj.name}</span> → Bronze</h3>
            <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
              {(["full", "incremental", "scheduled", "streaming"] as JobMode[]).map((m) => {
                const supported = conn.modes.includes(m) || (m === "scheduled" && conn.modes.includes("full"));
                return (
                  <button key={m} disabled={!supported || done} onClick={() => setMode(m)}
                    className={cn("p-3.5 rounded-xl border text-left space-y-1 disabled:opacity-40 disabled:cursor-not-allowed",
                      mode === m ? "bg-orbit-purple/20 border-orbit-purple" : "bg-orbit-bg border-orbit-border")}>
                    <div className="font-bold text-sm text-orbit-text">{MODE_LABEL[m]}</div>
                    <div className="text-orbit-muted">{supported ? MODE_TEXT[m] : `Not available for ${conn.label}`}</div>
                  </button>
                );
              })}
            </div>
            {mode === "incremental" && (
              <div className="grid sm:grid-cols-2 gap-3">
                <Field label="Watermark column" error={errors.watermark_column}
                  hint="Only rows with a greater value than the last load are read. Usually an updated_at column.">
                  <select className="orbit-input" value={watermark} onChange={(e) => setWatermark(e.target.value)}>
                    <option value="">Select…</option>
                    {obj.schema.map((c) => (
                      <option key={c.name} value={c.name}>{c.name} ({c.type}){obj.inferred_timestamp_columns.includes(c.name) ? " — suggested" : ""}</option>
                    ))}
                  </select>
                </Field>
                <div className="space-y-2">
                  <label className="flex items-center gap-2 text-xs text-orbit-text pt-6">
                    <input type="checkbox" checked={repeat} onChange={(e) => setRepeat(e.target.checked)} />Repeat automatically
                  </label>
                  {repeat && <Field label="Every (minutes)" error={errors.schedule_interval_minutes}>
                    <input type="number" min={1} className="orbit-input" value={intervalMin} onChange={(e) => setIntervalMin(Number(e.target.value))} />
                  </Field>}
                </div>
              </div>
            )}
            {mode === "scheduled" && (
              <Field label="Run every (minutes)" error={errors.schedule_interval_minutes} hint="The scheduler checks every minute; the first load starts now.">
                <input type="number" min={1} className="orbit-input" value={intervalMin} onChange={(e) => setIntervalMin(Number(e.target.value))} />
              </Field>
            )}
            {mode === "streaming" && (
              <Field label="Batch interval (seconds)" error={errors.batch_interval_seconds}
                hint="A batch starts at most this often, and only when the topic has unread messages. Offsets are committed after Bronze is written (at-least-once).">
                <input type="number" min={5} max={3600} className="orbit-input" value={batchInterval} onChange={(e) => setBatchInterval(Number(e.target.value))} />
              </Field>
            )}
            <Field label="Bronze dataset" error={errors.destination_name || (dest && !SNAKE.test(dest) ? "lowercase letters, digits and underscores; starts with a letter" : undefined)}>
              <div className="flex items-center gap-1.5">
                <span className="text-xs text-orbit-subtle font-mono">bronze.</span>
                <input className="orbit-input font-mono" disabled={done} value={dest} onChange={(e) => { setDest(e.target.value); setDestEdited(true); }} />
              </div>
            </Field>

            {streamJob ? (
              <InlineAlert tone="green">
                Streaming job created. The stream tick (every 10 s) starts a batch as soon as the topic has unread messages —{" "}
                <Link href="/streaming" className="underline text-orbit-text">follow it on the Kafka Streaming page</Link>.
              </InlineAlert>
            ) : !run ? (
              <Button variant="primary" icon={CheckCircle2} loading={busy} disabled={!jobValid} onClick={createJob}>
                {source?.status === "active" ? "Create the job" : "Activate the source & create the job"}
              </Button>
            ) : (
              <div className="space-y-3">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2 text-xs text-orbit-text">First load <StatusPill status={run.status} />
                    {run.records_out != null && <span className="text-orbit-muted">{run.records_out.toLocaleString()} rows</span>}</div>
                  <Link href={`/ingestion/runs/${run.id}`} className="text-xs text-orbit-purpleLight hover:text-orbit-text flex items-center gap-1">Run details <ExternalLink className="w-3 h-3" /></Link>
                </div>
                {run.error_message && <InlineAlert tone="red">{run.error_message}</InlineAlert>}
                <RunLogs logs={run.logs || []} />
              </div>
            )}
          </div>
        )}

        <div className="flex items-center justify-between pt-2 border-t border-orbit-border">
          <div className="flex gap-2">
            {done ? (
              <Button variant="primary" icon={CheckCircle2} onClick={() => router.push(source ? `/sources/${source.id}` : "/sources")}>Done</Button>
            ) : (
              <Button variant="ghost" icon={X} onClick={() => (source && source.status === "draft" && !params.get("source") ? setConfirmCancel(true) : router.push("/sources"))}>Cancel</Button>
            )}
            {step > 0 && !done && <Button icon={ArrowLeft} onClick={() => setStep((s) => s - 1)}>Back</Button>}
          </div>
          {step < STEPS.length - 1 && (
            <Button variant="primary" loading={busy && step === 1} disabled={!canNext}
              onClick={() => (step === 1 ? saveConnection() : setStep((s) => s + 1))}>Next <ArrowRight className="w-3.5 h-3.5" /></Button>
          )}
        </div>
      </div>

      <ConfirmModal open={confirmCancel} onClose={() => setConfirmCancel(false)} onConfirm={cancelWizard} danger confirmLabel="Discard"
        title="Discard this connection?" message="The draft source is deleted. Nothing was ingested." />
    </PageContainer>
  );
}

export default function NewSourcePage() {
  return <Suspense><Wizard /></Suspense>;
}
