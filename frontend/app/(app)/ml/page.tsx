"use client";

import { Archive, Beaker, BrainCircuit, CheckCircle2, FlaskConical, GitCompare, Package, Play, Plus, RotateCcw, Square, Tag, Trophy, Wand2 } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import React, { Suspense, useEffect, useMemo, useState } from "react";
import {
  Bar, BarChart, CartesianGrid, ReferenceLine, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis, ZAxis,
} from "recharts";
import useSWR, { mutate as refresh } from "swr";
import { RunLogs } from "@/components/data/RunParts";
import {
  Badge, Button, Card, CardHeader, Drawer, EmptyState, ErrorState, Field, InlineAlert, Kpi, LoadingState, MaturityChip, Modal,
  PageContainer, Segmented, StatusPill, cn,
} from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Experiment, MlCatalog, MlDataset, RegisteredModel } from "@/lib/types";
import { ago, dateTime, duration } from "@/lib/format";
import { useToast } from "@/lib/toast";

type Tab = "experiments" | "compare" | "registry";
const IDENTIFIER = /(^|_)(id|email|key|uuid)$/i;
const LOWER_IS_BETTER = new Set(["mae", "rmse", "mape", "baseline_mae", "baseline_rmse"]);
const METRIC_LABEL: Record<string, string> = {
  accuracy: "Accuracy", balanced_accuracy: "Balanced accuracy", precision_macro: "Precision (macro)", recall_macro: "Recall (macro)",
  f1_macro: "F1 (macro)", f1_weighted: "F1 (weighted)", roc_auc: "ROC AUC", baseline_accuracy: "Baseline accuracy",
  r2: "R²", mae: "MAE", rmse: "RMSE", mape: "MAPE", baseline_mae: "Baseline MAE", baseline_rmse: "Baseline RMSE",
  train_rows: "Train rows", test_rows: "Test rows", fit_seconds: "Fit time (s)",
};
const num = (v: unknown, d = 3) => (typeof v === "number" ? (Math.abs(v) >= 1000 ? v.toLocaleString(undefined, { maximumFractionDigits: 1 }) : v.toFixed(d)) : "—");

function headline(e: Experiment): { label: string; value: string; vs?: string; good?: boolean } {
  const m = e.metrics as Record<string, number>;
  if (e.status !== "succeeded") return { label: "", value: "—" };
  if (e.task === "classification") return { label: "accuracy", value: num(m.accuracy), vs: `baseline ${num(m.baseline_accuracy)}`, good: m.accuracy > m.baseline_accuracy };
  return { label: "R²", value: num(m.r2), vs: `MAE ${num(m.mae, 2)} vs ${num(m.baseline_mae, 2)}`, good: m.mae < m.baseline_mae };
}

function KeyValue({ items }: { items: [string, React.ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[130px_1fr] gap-x-4 gap-y-2 text-xs">
      {items.map(([k, v]) => (
        <React.Fragment key={k}><dt className="text-orbit-muted">{k}</dt><dd className="text-orbit-text min-w-0">{v}</dd></React.Fragment>
      ))}
    </dl>
  );
}

function MlPage() {
  const { can } = useAuth();
  const params = useSearchParams();
  const router = useRouter();
  const [tab, setTab] = useState<Tab>("experiments");
  const [selected, setSelected] = useState<string[]>([]);
  const [autoOpen, setAutoOpen] = useState(false);
  const [newOpen, setNewOpen] = useState(false);
  const { data: summary } = useSWR<{ experiments: number; running: number; succeeded: number; models: number; production: number }>("/ml/summary", { refreshInterval: 5000 });
  const { data: exps, error, mutate } = useSWR<Experiment[]>("/ml/experiments", {
    refreshInterval: (d) => (d?.some((e) => e.status === "queued" || e.status === "running") ? 2000 : 15000) });
  const open = params.get("experiment");
  const openExp = (id: string) => router.replace(`/ml?experiment=${id}`, { scroll: false });
  // topbar "New training run" links to /ml?new=1
  useEffect(() => {
    if (params.get("new") === "1" && can("ml.write")) {
      setNewOpen(true);
      router.replace("/ml", { scroll: false });
    }
  }, [params, can, router]);

  return (
    <PageContainer>
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <Kpi label="Experiments" value={summary?.experiments ?? "—"} icon={Beaker} sub={summary ? `${summary.succeeded} succeeded` : ""} />
        <Kpi label="Running now" value={summary?.running ?? "—"} icon={Play} sub="queued or training" />
        <Kpi label="Registered models" value={summary?.models ?? "—"} icon={Package} sub={summary ? `${summary.production} in production stage` : ""} />
        <Kpi label="Use the models" value={<MaturityChip maturity="implemented" />} icon={BrainCircuit} sub="try a prediction, score a dataset, ML steps in pipelines" />
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <Segmented value={tab} onChange={setTab} options={[{ value: "experiments", label: "Experiments" },
          { value: "compare", label: `Compare${selected.length ? ` (${selected.length})` : ""}` }, { value: "registry", label: "Model registry" }]} />
        <div className="flex gap-2">
          {can("ml.write") && <Button icon={Wand2} onClick={() => setAutoOpen(true)}>AutoML</Button>}
          {can("ml.write") && <Button variant="primary" icon={Plus} onClick={() => setNewOpen(true)}>New training run</Button>}
        </div>
      </div>

      {tab === "experiments" && (
        <Card padded={false}>
          <div className="p-5 pt-3">
            {error ? <ErrorState error={error} onRetry={() => mutate()} /> : !exps ? <LoadingState /> : exps.length === 0 ? (
              <EmptyState icon={Beaker} title="No experiments yet"
                description={can("ml.write") ? "Train a first model on a lakehouse dataset: pick a target column, features and a model." : "Analysts train models here; you can review the results."}
                action={can("ml.write") ? <Button variant="primary" icon={Plus} onClick={() => setNewOpen(true)}>New training run</Button> : undefined} />
            ) : (
              <div className="overflow-x-auto">
                <table className="orbit-table w-full">
                  <thead><tr><th className="w-8" title="Select to compare" /><th>Experiment</th><th>Model</th><th>Dataset</th><th>Target</th><th>Result (test set)</th><th>Status</th><th>Started</th></tr></thead>
                  <tbody>
                    {exps.map((e) => {
                      const h = headline(e);
                      return (
                        <tr key={e.id} className="cursor-pointer" onClick={() => openExp(e.id)}>
                          <td onClick={(ev) => ev.stopPropagation()}>
                            <input type="checkbox" aria-label={`Compare ${e.name}`} checked={selected.includes(e.id)} disabled={e.status !== "succeeded"}
                              onChange={(ev) => setSelected((s) => (ev.target.checked ? [...s, e.id] : s.filter((x) => x !== e.id)))} />
                          </td>
                          <td className="max-w-[260px]"><div className="font-semibold text-orbit-text truncate">{e.name}</div>
                            {e.registered.length > 0 && <div className="text-[10px] text-orbit-purpleLight">{e.registered.map((r) => `${r.name} v${r.version} · ${r.stage}`).join(", ")}</div>}</td>
                          <td><Badge tone={e.task === "classification" ? "purple" : "cyan"}>{e.model_label}</Badge></td>
                          <td className="font-mono text-[11px] text-orbit-nav">{e.dataset} v{e.dataset_version}</td>
                          <td className="font-mono text-[11px] text-orbit-text">{e.target}</td>
                          <td>{e.status === "succeeded" ? <span className="text-xs"><b className={h.good ? "text-orbit-green" : "text-orbit-amber"}>{h.label} {h.value}</b> <span className="text-orbit-muted">· {h.vs}</span></span>
                            : e.error_message ? <span className="text-[11px] text-orbit-redLight line-clamp-1" title={e.error_message}>{e.error_message}</span> : "—"}</td>
                          <td><StatusPill status={e.status} /></td>
                          <td className="text-orbit-nav text-xs" title={dateTime(e.queued_at)}>{ago(e.started_at || e.queued_at)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </Card>
      )}
      {tab === "compare" && <Compare ids={selected} all={exps ?? []} onOpen={openExp} />}
      {tab === "registry" && <Registry />}

      <NewExperiment open={newOpen} onClose={() => setNewOpen(false)} onStarted={(id) => { setNewOpen(false); mutate(); openExp(id); }} />
      <AutoMLModal open={autoOpen} onClose={() => setAutoOpen(false)} onDone={(ids) => { setAutoOpen(false); mutate(); setSelected(ids); setTab("compare"); }} />
      <ExperimentDrawer id={open} onClose={() => router.replace("/ml", { scroll: false })} onChanged={() => mutate()} onOpen={openExp} />
    </PageContainer>
  );
}

/* ── new experiment ─────────────────────────────────────────────────── */
function NewExperiment({ open, onClose, onStarted }: { open: boolean; onClose: () => void; onStarted: (id: string) => void }) {
  const notify = useToast();
  const { data: catalog } = useSWR<MlCatalog>(open ? "/ml/catalog" : null);
  const { data: datasets } = useSWR<MlDataset[]>(open ? "/ml/datasets" : null);
  const [dsId, setDsId] = useState("");
  const [version, setVersion] = useState<number | "">("");
  const [target, setTarget] = useState("");
  const [task, setTask] = useState<"classification" | "regression">("regression");
  const [modelType, setModelType] = useState("");
  const [features, setFeatures] = useState<string[]>([]);
  const [strategy, setStrategy] = useState<"random" | "time">("random");
  const [testSize, setTestSize] = useState(0.2);
  const [seed, setSeed] = useState(42);
  const [cv, setCv] = useState(0);
  const [timeCol, setTimeCol] = useState("");
  const [params, setParams] = useState<Record<string, string>>({});
  const [name, setName] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  const ds = datasets?.find((d) => d.id === dsId);
  const cols = ds?.columns ?? [];
  const models = catalog?.models.filter((m) => m.task === task) ?? [];
  const model = catalog?.models.find((m) => m.type === modelType);
  const timeCols = cols.filter((c) => c.type === "timestamp" || c.type === "date");

  useEffect(() => { if (ds) { setVersion(ds.current_version); setTarget(""); setFeatures([]); } }, [dsId]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const c = cols.find((x) => x.name === target);
    if (!c) return;
    setTask(c.type === "integer" || c.type === "double" ? "regression" : "classification");
    setFeatures(cols.filter((x) => x.name !== target && !IDENTIFIER.test(x.name)).map((x) => x.name));
  }, [target]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (models.length && !models.some((m) => m.type === modelType)) setModelType(models[0].type); }, [task, catalog]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setParams(Object.fromEntries((model?.params ?? []).map((p) => [p.name, p.default === null ? "" : String(p.default)]))); }, [modelType]); // eslint-disable-line react-hooks/exhaustive-deps

  const submit = async () => {
    setBusy(true);
    setErrors({});
    try {
      const r = await api<{ id: string }>("/ml/experiments", { method: "POST", body: {
        name: name || undefined, dataset_id: dsId, dataset_version: version || null, task, model_type: modelType, target, features,
        split: { ...(strategy === "time" ? { strategy, test_size: testSize, time_column: timeCol } : { strategy, test_size: testSize, random_state: seed, stratify: true }), cv_folds: cv },
        params: Object.fromEntries(Object.entries(params).map(([k, v]) => [k, v === "" ? null : Number(v)])),
      } });
      notify("Training started");
      onStarted(r.id);
    } catch (e) {
      if (e instanceof ApiError) setErrors(e.fieldErrors);
      notify(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open={open} onClose={onClose} width="max-w-3xl" title="New training run" subtitle="The exact dataset version, split, seed and parameters are recorded so the run can be reproduced."
      footer={<><Button variant="ghost" onClick={onClose}>Cancel</Button>
        <Button variant="primary" icon={Play} loading={busy} disabled={!ds?.eligible || !target || !modelType || !features.length} onClick={submit}>Train model</Button></>}>
      {!datasets || !catalog ? <LoadingState /> : (
        <div className="space-y-4">
          <div className="grid grid-cols-3 gap-3">
            <Field label="Dataset" error={errors.dataset_id} className="col-span-2">
              <select className="orbit-input" value={dsId} onChange={(e) => setDsId(e.target.value)}>
                <option value="">Select a dataset…</option>
                {datasets.map((d) => <option key={d.id} value={d.id} disabled={!d.eligible}>{d.qualified_name} · {d.rows?.toLocaleString() ?? "?"} rows{d.eligible ? "" : ` — ${d.reasons.join(", ")}`}</option>)}
              </select>
            </Field>
            <Field label="Version" error={errors.version} hint="immutable snapshot">
              <select className="orbit-input" value={version} disabled={!ds} onChange={(e) => setVersion(Number(e.target.value))}>
                {ds?.versions.map((v) => <option key={v} value={v}>v{v}{v === ds.current_version ? " (current)" : ""}</option>)}
              </select>
            </Field>
          </div>
          {ds && (
            <>
              <div className="grid grid-cols-3 gap-3">
                <Field label="Target (what to predict)" error={errors.target}>
                  <select className="orbit-input" value={target} onChange={(e) => setTarget(e.target.value)}>
                    <option value="">Select…</option>{cols.map((c) => <option key={c.name} value={c.name}>{c.name} ({c.type})</option>)}
                  </select>
                </Field>
                <Field label="Task" error={errors.task} hint="suggested from the target type">
                  <Segmented value={task} onChange={setTask} options={[{ value: "regression", label: "Regression" }, { value: "classification", label: "Classification" }]} />
                </Field>
                <Field label="Model" error={errors.model_type}>
                  <select className="orbit-input" value={modelType} onChange={(e) => setModelType(e.target.value)}>
                    {models.map((m) => <option key={m.type} value={m.type}>{m.label}</option>)}
                  </select>
                </Field>
              </div>
              {target && (
                <Field label={`Features (${features.length} selected)`} error={errors.features} hint="Identifier-like columns (…_id, emails, keys) are unselected by default: they rarely generalise. The target is never a feature.">
                  <div className="flex flex-wrap gap-1.5 p-2 rounded-lg bg-orbit-bg border border-orbit-border max-h-32 overflow-y-auto">
                    {cols.filter((c) => c.name !== target).map((c) => (
                      <button type="button" key={c.name} onClick={() => setFeatures((f) => (f.includes(c.name) ? f.filter((x) => x !== c.name) : [...f, c.name]))}
                        className={cn("px-2 py-1 rounded-md text-[11px] border font-mono", features.includes(c.name) ? "bg-orbit-purple/20 text-orbit-text border-orbit-purple/40" : "text-orbit-muted border-orbit-border")}>
                        {c.name}<span className="text-orbit-subtle ml-1">{c.type}</span>
                      </button>
                    ))}
                  </div>
                </Field>
              )}
              <div className="grid grid-cols-5 gap-3">
                <Field label="Split" error={errors["split.strategy"]}>
                  <Segmented value={strategy} onChange={setStrategy} options={[{ value: "random", label: "Random" }, { value: "time", label: "Time" }]} />
                </Field>
                <Field label="Test share" error={errors["split.test_size"]}><input type="number" step={0.05} min={0.1} max={0.5} className="orbit-input" value={testSize} onChange={(e) => setTestSize(Number(e.target.value))} /></Field>
                <Field label="Cross-validation" error={errors["split.cv_folds"]} hint="k-fold on the training rows">
                  <select className="orbit-input" value={cv} onChange={(e) => setCv(Number(e.target.value))}><option value={0}>off</option>{[3, 5, 10].map((k) => <option key={k} value={k}>{k} folds</option>)}</select>
                </Field>
                {strategy === "random" ? (
                  <Field label="Random seed" hint="same seed → same split"><input type="number" className="orbit-input" value={seed} onChange={(e) => setSeed(Number(e.target.value))} /></Field>
                ) : (
                  <Field label="Time column" error={errors["split.time_column"]} hint="newest rows become the test set" className="col-span-2">
                    <select className="orbit-input" value={timeCol} onChange={(e) => setTimeCol(e.target.value)}>
                      <option value="">Select…</option>{timeCols.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}
                    </select>
                  </Field>
                )}
              </div>
              {model && (
                <div className="grid grid-cols-3 gap-3">
                  {model.params.map((p) => (
                    <Field key={p.name} label={p.name} error={errors[`params.${p.name}`]} hint={`${p.min}–${p.max}${p.kind === "int?" ? ", empty = unlimited" : ""}`}>
                      <input type="number" className="orbit-input" value={params[p.name] ?? ""} step={p.kind === "float" ? "any" : 1} onChange={(e) => setParams((x) => ({ ...x, [p.name]: e.target.value }))} />
                    </Field>
                  ))}
                </div>
              )}
              <Field label="Experiment name (optional)"><input className="orbit-input" value={name} onChange={(e) => setName(e.target.value)} placeholder={`${model?.label ?? "Model"} → ${target || "target"}`} /></Field>
            </>
          )}
        </div>
      )}
    </Modal>
  );
}

/* ── experiment drawer ──────────────────────────────────────────────── */
function ExperimentDrawer({ id, onClose, onChanged, onOpen }: { id: string | null; onClose: () => void; onChanged: () => void; onOpen: (id: string) => void }) {
  const { can } = useAuth();
  const notify = useToast();
  const { data: e, error, mutate } = useSWR<Experiment>(id ? `/ml/experiments/${id}` : null, {
    refreshInterval: (d) => (!d || d.status === "queued" || d.status === "running" ? 1500 : 0) });
  const [regOpen, setRegOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const act = async (path: string, msg: string) => {
    setBusy(true);
    try {
      const r = await api<{ id?: string }>(`/ml/experiments/${id}/${path}`, { method: "POST" });
      notify(msg);
      onChanged();
      if (path === "rerun" && r?.id) onOpen(r.id); else mutate();
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    } finally {
      setBusy(false);
    }
  };
  const m = (e?.metrics ?? {}) as Record<string, unknown>;
  return (
    <Drawer open={!!id} onClose={onClose} width="w-[780px]" title={e?.name ?? "Experiment"}
      subtitle={e && <span className="flex items-center gap-2"><StatusPill status={e.status} /> {e.model_label} · {e.task} · {duration(e.duration_ms)}</span>}>
      {error ? <ErrorState error={error} /> : !e ? <LoadingState /> : (
        <>
          <div className="flex flex-wrap gap-2">
            {can("ml.write") && (e.status === "running" || e.status === "queued") && <Button size="sm" variant="danger" icon={Square} loading={busy} onClick={() => act("cancel", "Cancellation requested")}>Cancel</Button>}
            {can("ml.write") && e.status !== "running" && e.status !== "queued" && <Button size="sm" icon={RotateCcw} loading={busy} onClick={() => act("rerun", "Re-run started on the same dataset version and seed")}>Reproduce</Button>}
            {can("ml.register") && e.status === "succeeded" && <Button size="sm" variant="primary" icon={Tag} onClick={() => setRegOpen(true)}>Register model</Button>}
          </div>
          {e.error_message && <InlineAlert tone="red">{e.error_message}</InlineAlert>}
          <KeyValue items={[
            ["Dataset", <Link key="d" className="font-mono text-orbit-cyan hover:text-orbit-text" href={`/datasets/${e.dataset_id}`}>{e.dataset} v{e.dataset_version}</Link>],
            ["Target", <span key="t" className="font-mono">{e.target}</span>],
            ["Split", e.split.strategy === "time" ? `time on ${e.split.time_column}, newest ${Math.round(e.split.test_size * 100)}% = test` : `random, ${Math.round(e.split.test_size * 100)}% test, seed ${e.split.random_state}${e.split.stratify ? ", stratified" : ""}`],
            ["Parameters", <span key="p" className="font-mono">{Object.entries(e.params).map(([k, v]) => `${k}=${v ?? "∅"}`).join(" · ")}</span>],
            ["Features", <span key="f" className="font-mono text-[11px]">{e.features.join(", ")}</span>],
            ["Artifact", e.artifact_location ? <span key="a" className="font-mono text-[11px] break-all">{e.artifact_location}</span> : "—"],
          ]} />
          {e.status === "succeeded" && (e.task === "regression" ? <RegressionResult m={m} /> : <ClassificationResult m={m} />)}
          {e.status === "succeeded" && typeof m.cv_mean === "number" && (
            <InlineAlert tone={(m.cv_std as number) > 0.1 ? "amber" : "gray"}>
              {String(m.cv_folds)}-fold cross-validation ({String(m.cv_metric)}): <b>{(m.cv_mean as number).toFixed(3)} ± {(m.cv_std as number).toFixed(3)}</b> · folds {(m.cv_scores as number[]).map((x) => x.toFixed(3)).join(" / ")}
              {(m.cv_std as number) > 0.1 ? " — the score varies a lot between folds: treat the test score with care." : " — stable across folds."}
            </InlineAlert>
          )}
          {e.feature_importance.length > 0 && (
            <div>
              <div className="orbit-label mb-1">Feature importance <span className="normal-case text-orbit-subtle">({e.model_type.includes("regression") || e.model_type === "logistic_regression" ? "|coefficient| share" : "impurity-based share"}, one-hot columns summed per feature)</span></div>
              <ResponsiveContainer width="100%" height={Math.max(120, e.feature_importance.length * 26)}>
                <BarChart layout="vertical" data={e.feature_importance} margin={{ left: 10, right: 30 }}>
                  <XAxis type="number" hide domain={[0, "dataMax"]} />
                  <YAxis type="category" dataKey="feature" width={150} tick={{ fill: "rgb(var(--orbit-nav))", fontSize: 11 }} axisLine={false} tickLine={false} />
                  <Tooltip cursor={{ fill: "rgb(var(--orbit-overlay) / 0.04)" }} contentStyle={{ background: "rgb(var(--orbit-card))", border: "1px solid rgb(var(--orbit-border))", borderRadius: 8, fontSize: 11 }}
                    formatter={(v: number) => [`${(v * 100).toFixed(1)}%`, "share"]} />
                  <Bar dataKey="importance" fill="#795CFF" radius={[0, 4, 4, 0]} isAnimationActive={false} label={{ position: "right", fill: "rgb(var(--orbit-nav))", fontSize: 10, formatter: (v: number) => `${(v * 100).toFixed(0)}%` }} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
          <div><div className="orbit-label mb-2">Training log</div><RunLogs logs={e.logs ?? []} /></div>
          <RegisterModal open={regOpen} exp={e} onClose={() => setRegOpen(false)} onDone={() => { setRegOpen(false); mutate(); onChanged(); }} />
        </>
      )}
    </Drawer>
  );
}

function MetricTiles({ items }: { items: { label: string; value: string; sub?: string; good?: boolean }[] }) {
  return (
    <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
      {items.map((i) => (
        <div key={i.label} className="p-3 rounded-lg bg-orbit-bg border border-orbit-border">
          <div className="orbit-label">{i.label}</div>
          <div className={cn("text-lg font-bold mt-1", i.good === undefined ? "text-orbit-text" : i.good ? "text-orbit-green" : "text-orbit-amber")}>{i.value}</div>
          {i.sub && <div className="text-[10px] text-orbit-subtle">{i.sub}</div>}
        </div>
      ))}
    </div>
  );
}

function RegressionResult({ m }: { m: Record<string, unknown> }) {
  const n = m as Record<string, number>;
  const pts = (m.sample_predictions as { actual: number; predicted: number }[]) ?? [];
  const lo = Math.min(...pts.map((p) => Math.min(p.actual, p.predicted)));
  const hi = Math.max(...pts.map((p) => Math.max(p.actual, p.predicted)));
  return (
    <>
      <MetricTiles items={[
        { label: "R² (test)", value: num(n.r2), good: n.r2 > 0, sub: "1 = perfect, 0 = as good as the mean" },
        { label: "MAE", value: num(n.mae, 2), good: n.mae < n.baseline_mae, sub: `baseline ${num(n.baseline_mae, 2)}` },
        { label: "RMSE", value: num(n.rmse, 2), good: n.rmse < n.baseline_rmse, sub: `baseline ${num(n.baseline_rmse, 2)}` },
        { label: "Rows", value: `${n.train_rows?.toLocaleString()} / ${n.test_rows?.toLocaleString()}`, sub: "train / test" },
      ]} />
      <div className="text-[11px] text-orbit-muted">Baseline = {String(m.baseline)}. Green means the model beats it.</div>
      {pts.length > 0 && (
        <div>
          <div className="orbit-label mb-1">Actual vs predicted (test set sample) — points on the diagonal are perfect predictions</div>
          <ResponsiveContainer width="100%" height={240}>
            <ScatterChart margin={{ top: 8, right: 12, left: 0, bottom: 8 }}>
              <CartesianGrid stroke="rgb(var(--orbit-border))" strokeDasharray="3 3" />
              <XAxis type="number" dataKey="actual" name="actual" domain={[lo, hi]} stroke="rgb(var(--orbit-subtle))" fontSize={10} tickFormatter={(v) => num(v, 0)} />
              <YAxis type="number" dataKey="predicted" name="predicted" domain={[lo, hi]} stroke="rgb(var(--orbit-subtle))" fontSize={10} width={56} tickFormatter={(v) => num(v, 0)} />
              <ZAxis range={[18, 18]} />
              <ReferenceLine segment={[{ x: lo, y: lo }, { x: hi, y: hi }]} stroke="rgb(var(--orbit-subtle))" strokeDasharray="4 4" />
              <Tooltip cursor={{ stroke: "rgb(var(--orbit-border-strong))" }} contentStyle={{ background: "rgb(var(--orbit-card))", border: "1px solid rgb(var(--orbit-border))", borderRadius: 8, fontSize: 11 }} formatter={(v: number) => num(v, 2)} />
              <Scatter data={pts} fill="#00D4FF" fillOpacity={0.7} isAnimationActive={false} />
            </ScatterChart>
          </ResponsiveContainer>
        </div>
      )}
    </>
  );
}

function ClassificationResult({ m }: { m: Record<string, unknown> }) {
  const n = m as Record<string, number>;
  const cm = m.confusion_matrix as { labels: string[]; matrix: number[][] } | undefined;
  const per = (m.per_class as { label: string; precision: number; recall: number; f1: number; support: number }[]) ?? [];
  const max = cm ? Math.max(1, ...cm.matrix.flat()) : 1;
  return (
    <>
      <MetricTiles items={[
        { label: "Accuracy (test)", value: num(n.accuracy), good: n.accuracy > n.baseline_accuracy, sub: `baseline ${num(n.baseline_accuracy)} (${String(m.baseline)})` },
        { label: "F1 (macro)", value: num(n.f1_macro), sub: `weighted ${num(n.f1_weighted)}` },
        { label: "ROC AUC", value: num(n.roc_auc), sub: n.roc_auc !== undefined ? "one-vs-rest" : "not available" },
        { label: "Rows", value: `${n.train_rows?.toLocaleString()} / ${n.test_rows?.toLocaleString()}`, sub: "train / test" },
      ]} />
      {cm && (
        <div>
          <div className="orbit-label mb-2">Confusion matrix (rows = actual, columns = predicted)</div>
          <table className="text-[11px] border-collapse">
            <thead><tr><th />{cm.labels.map((l) => <th key={l} className="px-2 py-1 text-orbit-muted font-medium">{l}</th>)}</tr></thead>
            <tbody>{cm.matrix.map((row, i) => (
              <tr key={cm.labels[i]}><th className="px-2 py-1 text-right text-orbit-muted font-medium">{cm.labels[i]}</th>
                {row.map((v, j) => (
                  <td key={j} className={cn("w-16 h-9 text-center font-mono border border-orbit-bg", i === j ? "text-orbit-text" : "text-orbit-text")}
                    style={{ background: i === j ? `rgba(32,201,151,${0.12 + 0.6 * v / max})` : `rgba(239,68,68,${v ? 0.08 + 0.5 * v / max : 0})` }}>{v}</td>
                ))}</tr>
            ))}</tbody>
          </table>
        </div>
      )}
      {per.length > 0 && (
        <table className="orbit-table w-full"><thead><tr><th>Class</th><th>Precision</th><th>Recall</th><th>F1</th><th>Support</th></tr></thead>
          <tbody>{per.map((p) => <tr key={p.label}><td className="text-orbit-text">{p.label}</td><td>{num(p.precision)}</td><td>{num(p.recall)}</td><td>{num(p.f1)}</td><td>{p.support}</td></tr>)}</tbody></table>
      )}
    </>
  );
}

function RegisterModal({ open, exp, onClose, onDone }: { open: boolean; exp: Experiment; onClose: () => void; onDone: () => void }) {
  const notify = useToast();
  const [name, setName] = useState("");
  const [desc, setDesc] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (open) { setName(exp.registered[0]?.name ?? `${exp.target}_${exp.task === "classification" ? "classifier" : "regressor"}`.toLowerCase().replace(/[^a-z0-9_-]/g, "_")); setErr(null); } }, [open, exp]);
  const submit = async () => {
    setBusy(true);
    try {
      const r = await api<{ name: string; version: number }>(`/ml/experiments/${exp.id}/register`, { method: "POST", body: { name, description: desc || null } });
      notify(`Registered ${r.name} v${r.version}`);
      onDone();
    } catch (e) {
      setErr(e instanceof ApiError ? e.fieldErrors.name || e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal open={open} onClose={onClose} title="Register model version" subtitle="Adds this trained artifact to the registry as the next version of a named model."
      footer={<><Button variant="ghost" onClick={onClose}>Cancel</Button><Button variant="primary" loading={busy} onClick={submit}>Register</Button></>}>
      <Field label="Model name" error={err ?? undefined} hint="lowercase, e.g. order_amount_regressor — reuse a name to add a new version">
        <input className="orbit-input font-mono" value={name} onChange={(e) => setName(e.target.value)} />
      </Field>
      <Field label="Description (optional)"><textarea className="orbit-input" rows={3} value={desc} onChange={(e) => setDesc(e.target.value)} /></Field>
    </Modal>
  );
}

/* ── compare & registry ─────────────────────────────────────────────── */
function Compare({ ids, all, onOpen }: { ids: string[]; all: Experiment[]; onOpen: (id: string) => void }) {
  const exps = all.filter((e) => ids.includes(e.id));
  const tasks = new Set(exps.map((e) => e.task));
  const keys = useMemo(() => {
    const k = new Set<string>();
    exps.forEach((e) => Object.entries(e.metrics).forEach(([key, v]) => { if (typeof v === "number" && METRIC_LABEL[key]) k.add(key); }));
    return Object.keys(METRIC_LABEL).filter((key) => k.has(key));
  }, [exps]);
  if (exps.length < 2) return <Card><EmptyState icon={GitCompare} title="Select two or more successful experiments" description="Tick the boxes in the Experiments tab to compare their test metrics side by side." /></Card>;
  return (
    <Card>
      <CardHeader title="Compare experiments" subtitle="Test-set metrics. The best value per row is highlighted (lower is better for errors)." />
      {tasks.size > 1 && <InlineAlert tone="amber" className="mb-3">These experiments mix classification and regression; only metrics they share are comparable.</InlineAlert>}
      <div className="overflow-x-auto">
        <table className="orbit-table w-full">
          <thead><tr><th>Metric</th>{exps.map((e) => <th key={e.id}><button className="text-left hover:text-orbit-text" onClick={() => onOpen(e.id)}>{e.name}<div className="normal-case font-normal text-orbit-subtle">{e.model_label} · {e.dataset} v{e.dataset_version}</div></button></th>)}</tr></thead>
          <tbody>
            {keys.map((k) => {
              const vals = exps.map((e) => e.metrics[k] as number | undefined);
              const nums = vals.filter((v): v is number => typeof v === "number");
              const best = !k.startsWith("baseline") && !["train_rows", "test_rows", "fit_seconds"].includes(k) && nums.length > 1
                ? (LOWER_IS_BETTER.has(k) ? Math.min(...nums) : Math.max(...nums)) : null;
              return (
                <tr key={k}><td className="text-orbit-muted">{METRIC_LABEL[k]}</td>
                  {vals.map((v, i) => <td key={i} className={cn("font-mono", v === best && "text-orbit-green font-bold")}>{num(v)}</td>)}</tr>
              );
            })}
            <tr><td className="text-orbit-muted">Parameters</td>{exps.map((e) => <td key={e.id} className="font-mono text-[10px]">{Object.entries(e.params).map(([k, v]) => `${k}=${v ?? "∅"}`).join(" ")}</td>)}</tr>
          </tbody>
        </table>
      </div>
    </Card>
  );
}

function Registry() {
  const { can } = useAuth();
  const notify = useToast();
  const { data, error, mutate } = useSWR<RegisteredModel[]>("/ml/models");
  const [tryV, setTryV] = useState<{ id: string; name: string; version: number; experiment_id: string } | null>(null);
  const [scoreV, setScoreV] = useState<{ id: string; name: string; version: number } | null>(null);
  const stage = async (id: string, s: string) => {
    const model = data?.find((m) => m.versions.some((v) => v.id === id));
    const previous = model?.versions.find((v) => v.stage === "production" && v.id !== id);
    try {
      await api(`/ml/models/${id}/stage`, { method: "POST", body: { stage: s } });
      notify(s === "production" ? `Promoted to production${previous ? ` (v${previous.version} was archived)` : ""}` : `Moved to ${s}`);
      mutate();
      refresh("/ml/summary");
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "error");
    }
  };
  if (error) return <ErrorState error={error} />;
  if (!data) return <LoadingState />;
  if (!data.length) return <Card><EmptyState icon={Package} title="No registered models" description="Open a successful experiment and click “Register model”." /></Card>;
  return (
    <div className="space-y-4">
      <InlineAlert tone="gray">Stages record the team’s decision; model <b>serving</b> (a prediction API) is <b>planned</b>, so “production” does not deploy anything yet.</InlineAlert>
      {data.map((m) => (
        <Card key={m.name}>
          <CardHeader title={<span className="font-mono">{m.name}</span>} subtitle={`${m.task} · ${m.versions.length} version(s)`} />
          <table className="orbit-table w-full">
            <thead><tr><th>Version</th><th>Stage</th><th>Key metric</th><th>Trained on</th><th>By</th><th>Registered</th><th className="text-right">Stage</th></tr></thead>
            <tbody>
              {m.versions.map((v) => (
                <tr key={v.id}>
                  <td className="text-orbit-text font-semibold">v{v.version}{v.description && <div className="text-[10px] text-orbit-subtle font-normal">{v.description}</div>}</td>
                  <td><StatusPill status={v.stage} /></td>
                  <td className="font-mono text-xs">{m.task === "classification" ? `accuracy ${num(v.metrics.accuracy)}` : `R² ${num(v.metrics.r2)} · MAE ${num(v.metrics.mae, 2)}`}</td>
                  <td className="font-mono text-[11px] text-orbit-nav">{v.dataset} v{v.dataset_version}</td>
                  <td className="text-xs text-orbit-nav">{v.created_by ?? "—"}</td>
                  <td className="text-xs text-orbit-nav">{ago(v.created_at)}</td>
                  <td className="text-right">
                    <div className="inline-flex gap-1 mr-1">
                      <Button size="sm" icon={FlaskConical} onClick={() => setTryV({ id: v.id, name: m.name, version: v.version, experiment_id: v.experiment_id })}>Try</Button>
                      {can("ml.write") && <Button size="sm" onClick={() => setScoreV({ id: v.id, name: m.name, version: v.version })}>Score a dataset</Button>}
                    </div>
                    {can("ml.register") && (
                      <div className="inline-flex gap-1">
                        {v.stage !== "staging" && v.stage !== "production" && <Button size="sm" onClick={() => stage(v.id, "staging")}>Staging</Button>}
                        {v.stage !== "production" && <Button size="sm" variant="primary" icon={CheckCircle2} onClick={() => stage(v.id, "production")}>Production</Button>}
                        {v.stage !== "archived" && <Button size="sm" variant="ghost" icon={Archive} onClick={() => stage(v.id, "archived")} aria-label="Archive" />}
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      ))}
      <PredictModal target={tryV} onClose={() => setTryV(null)} />
      <ScoreModal target={scoreV} onClose={() => setScoreV(null)} />
    </div>
  );
}

export default function Page() {
  return <Suspense><MlPage /></Suspense>;
}

/* ── analyst: use the models ────────────────────────────────────────── */
function PredictModal({ target, onClose }: { target: { id: string; name: string; version: number; experiment_id: string } | null; onClose: () => void }) {
  const notify = useToast();
  const { data: e } = useSWR<Experiment>(target ? `/ml/experiments/${target.experiment_id}` : null);
  const [row, setRow] = useState<Record<string, string>>({});
  const [res, setRes] = useState<{ predictions: { prediction: string | number; probability?: number; probabilities?: Record<string, number> }[]; target: string; task: string } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { setRow({}); setRes(null); }, [target]);
  const go = async () => {
    setBusy(true);
    try {
      setRes(await api(`/ml/models/${target!.id}/predict`, { method: "POST", body: { rows: [row] } }));
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    } finally {
      setBusy(false);
    }
  };
  const p = res?.predictions[0];
  return (
    <Modal open={!!target} onClose={onClose} width="max-w-2xl" title={target ? `Try ${target.name} v${target.version}` : ""} subtitle="Type the inputs of one case: the model predicts it (what-if)."
      footer={<><Button variant="ghost" onClick={onClose}>Close</Button><Button variant="primary" icon={Play} loading={busy} onClick={go}>Predict</Button></>}>
      {!e ? <LoadingState /> : (
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-2">{e.features.map((f) => (
            <Field key={f} label={f}><input className="orbit-input" value={row[f] ?? ""} onChange={(ev) => setRow({ ...row, [f]: ev.target.value })} /></Field>
          ))}</div>
          {p && (
            <div className="p-3 rounded-lg bg-orbit-bg border border-orbit-purple/40">
              <div className="orbit-label">Predicted {res!.target}</div>
              <div className="text-2xl font-bold text-orbit-text">{typeof p.prediction === "number" ? p.prediction.toLocaleString(undefined, { maximumFractionDigits: 2 }) : p.prediction}</div>
              {p.probabilities && <div className="text-[11px] text-orbit-muted mt-1">{Object.entries(p.probabilities).sort((a, b) => b[1] - a[1]).map(([k, v]) => `${k} ${(v * 100).toFixed(1)}%`).join(" · ")}</div>}
            </div>
          )}
        </div>
      )}
    </Modal>
  );
}

function ScoreModal({ target, onClose }: { target: { id: string; name: string; version: number } | null; onClose: () => void }) {
  const notify = useToast();
  const { data: datasets } = useSWR<MlDataset[]>(target ? "/ml/datasets" : null);
  const [ds, setDs] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<{ dataset_id: string; qualified_name: string; version: number; rows: number } | null>(null);
  useEffect(() => { setDs(""); setName(target ? `${target.name}_scored` : ""); setDone(null); }, [target]);
  const go = async () => {
    setBusy(true);
    try {
      setDone(await api(`/ml/models/${target!.id}/score`, { method: "POST", body: { dataset_id: ds, output_name: name } }));
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal open={!!target} onClose={onClose} title={target ? `Score a dataset with ${target.name} v${target.version}` : ""} subtitle="Every row gets a prediction column; the result is written as a new Gold dataset version."
      footer={done ? <><Button variant="ghost" onClick={onClose}>Close</Button><Link href={`/datasets/${done.dataset_id}`}><Button variant="primary">Open {done.qualified_name}</Button></Link></>
        : <><Button variant="ghost" onClick={onClose}>Cancel</Button><Button variant="primary" loading={busy} disabled={!ds || !name} onClick={go}>Score</Button></>}>
      {done ? <div className="text-sm text-orbit-text">{done.rows.toLocaleString()} rows scored → <span className="font-mono">{done.qualified_name} v{done.version}</span></div> : (
        <div className="space-y-3">
          <Field label="Dataset to score"><select className="orbit-input" value={ds} onChange={(e) => setDs(e.target.value)}><option value="">Select…</option>{datasets?.map((d) => <option key={d.id} value={d.id}>{d.qualified_name}</option>)}</select></Field>
          <Field label="Output (gold.<name>)"><input className="orbit-input font-mono" value={name} onChange={(e) => setName(e.target.value)} /></Field>
        </div>
      )}
    </Modal>
  );
}

function AutoMLModal({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: (ids: string[]) => void }) {
  const notify = useToast();
  const { data: datasets } = useSWR<MlDataset[]>(open ? "/ml/datasets" : null);
  const [dsId, setDsId] = useState("");
  const [target, setTarget] = useState("");
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<{ group: string; metric: string; leader_id: string | null; experiments: Experiment[] } | null>(null);
  const ds = datasets?.find((d) => d.id === dsId);
  const col = ds?.columns.find((c) => c.name === target);
  const task = col && (col.type === "integer" || col.type === "double") ? "regression" : "classification";
  useEffect(() => { if (open) { setRes(null); } }, [open]);
  const go = async () => {
    setBusy(true);
    try {
      setRes(await api("/ml/automl", { method: "POST", body: { dataset_id: dsId, task, target, split: { cv_folds: 0 } } }));
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    } finally {
      setBusy(false);
    }
  };
  const ranked = res ? [...res.experiments].sort((a, b) => ((b.metrics[res.metric] as number) ?? -1e9) - ((a.metrics[res.metric] as number) ?? -1e9)) : [];
  return (
    <Modal open={open} onClose={onClose} width="max-w-2xl" title="AutoML" subtitle="Trains every model of the task on the same split, with default parameters, and ranks them on the test set."
      footer={res ? <><Button variant="ghost" onClick={onClose}>Close</Button><Button variant="primary" icon={GitCompare} onClick={() => onDone(res.experiments.map((e) => e.id))}>Compare them</Button></>
        : <><Button variant="ghost" onClick={onClose}>Cancel</Button><Button variant="primary" icon={Wand2} loading={busy} disabled={!dsId || !target} onClick={go}>Train all models</Button></>}>
      {!res ? (
        <div className="space-y-3">
          <Field label="Dataset"><select className="orbit-input" value={dsId} onChange={(e) => { setDsId(e.target.value); setTarget(""); }}><option value="">Select…</option>{datasets?.filter((d) => d.eligible).map((d) => <option key={d.id} value={d.id}>{d.qualified_name}</option>)}</select></Field>
          {ds && <Field label="Target (what to predict)" hint={target ? `→ ${task}; every other usable column is a feature` : undefined}>
            <select className="orbit-input" value={target} onChange={(e) => setTarget(e.target.value)}><option value="">Select…</option>{ds.columns.map((c) => <option key={c.name} value={c.name}>{c.name} ({c.type})</option>)}</select>
          </Field>}
          {busy && <div className="text-[11px] text-orbit-muted">Training several models…</div>}
        </div>
      ) : (
        <table className="orbit-table w-full">
          <thead><tr><th>#</th><th>Model</th><th>{res.metric}</th><th>Status</th></tr></thead>
          <tbody>{ranked.map((e, i) => (
            <tr key={e.id}><td>{i === 0 && e.id === res.leader_id ? <Trophy className="w-4 h-4 text-orbit-amber" /> : i + 1}</td><td className="text-orbit-text">{e.model_label}</td>
              <td className="font-mono">{typeof e.metrics[res.metric] === "number" ? (e.metrics[res.metric] as number).toFixed(3) : "—"}</td><td><StatusPill status={e.status} /></td></tr>
          ))}</tbody>
        </table>
      )}
    </Modal>
  );
}

