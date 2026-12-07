"use client";

import { AlertTriangle, Play, Plus, Radio, Square } from "lucide-react";
import Link from "next/link";
import React, { useState } from "react";
import useSWR from "swr";
import { StreamChart } from "@/components/data/StreamChart";
import {
  Badge, Button, Card, CardHeader, DataTable, EmptyState, ErrorState, Field, InlineAlert, Kpi, LoadingState, Modal, PageContainer,
  Segmented, StatusPill, cn,
} from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { ago, compact } from "@/lib/format";
import { useToast } from "@/lib/toast";
import type { DemoProducer, KafkaCluster, KafkaMessage, KafkaTopic, KafkaTopicDetail, StreamJob, StreamMetrics } from "@/lib/types";

function rate(v: number | null | undefined) {
  return v === null || v === undefined ? "—" : `${v.toLocaleString(undefined, { maximumFractionDigits: 1 })} msg/s`;
}

function ProducerCard({ topics }: { topics: KafkaTopic[] }) {
  const { can } = useAuth();
  const notify = useToast();
  const { data: st, mutate } = useSWR<DemoProducer>("/streaming/demo-producer", { refreshInterval: 2000 });
  const [form, setForm] = useState({ topic: "", eps: 20, duration: 300, malformed: 2 });
  const [busy, setBusy] = useState(false);
  const running = st?.status === "running" || st?.status === "starting";

  const start = async () => {
    setBusy(true);
    try {
      await api("/streaming/demo-producer", { method: "POST", body: {
        topic: form.topic || st?.default_topic, events_per_second: form.eps, duration_seconds: form.duration, malformed_ratio: form.malformed / 100,
      } });
      notify("Demo producer started");
      mutate();
    } catch (e) {
      notify(e instanceof ApiError ? e.message : String(e), "error");
    } finally {
      setBusy(false);
    }
  };
  const stop = async () => {
    try {
      await api("/streaming/demo-producer/stop", { method: "POST" });
      mutate();
    } catch (e) {
      notify(e instanceof ApiError ? e.message : String(e), "error");
    }
  };

  return (
    <Card>
      <CardHeader title="Demo producer" subtitle="Sends order events (JSON) to a topic, with a share of malformed messages to show quarantine"
        right={st && <StatusPill status={st.status === "finished" || st.status === "stopped" ? "succeeded" : st.status === "lost" ? "failed" : st.status} />} />
      {st && st.status !== "idle" && (
        <div className="text-xs text-orbit-muted mb-3">
          <span className="font-mono text-orbit-text">{st.topic}</span> · {compact(st.produced)} produced · {compact(st.malformed)} malformed
          {st.delivery_errors ? ` · ${st.delivery_errors} delivery errors` : ""}{st.status === "lost" ? " · worker lost (no heartbeat)" : ""}
          {st.error && <span className="text-orbit-redLight"> · {st.error}</span>}
        </div>
      )}
      {can("streaming.write") && (
        running ? <Button variant="danger" icon={Square} onClick={stop}>Stop</Button> : (
          <div className="grid sm:grid-cols-5 gap-2 items-end">
            <Field label="Topic" className="sm:col-span-2">
              <select className="orbit-input" value={form.topic} onChange={(e) => setForm({ ...form, topic: e.target.value })}>
                <option value="">{st?.default_topic} (created if missing)</option>
                {topics.filter((t) => t.name !== st?.default_topic).map((t) => <option key={t.name}>{t.name}</option>)}
              </select>
            </Field>
            <Field label="Events / s"><input type="number" className="orbit-input" min={1} max={500} value={form.eps} onChange={(e) => setForm({ ...form, eps: Number(e.target.value) })} /></Field>
            <Field label="Duration (s)"><input type="number" className="orbit-input" min={1} max={1800} value={form.duration} onChange={(e) => setForm({ ...form, duration: Number(e.target.value) })} /></Field>
            <Field label="Malformed %"><input type="number" className="orbit-input" min={0} max={20} value={form.malformed} onChange={(e) => setForm({ ...form, malformed: Number(e.target.value) })} /></Field>
            <Button variant="primary" icon={Play} loading={busy} onClick={start} className="sm:col-span-5 w-fit">Start producing</Button>
          </div>
        )
      )}
    </Card>
  );
}

function TopicModal({ name, onClose }: { name: string | null; onClose: () => void }) {
  const { data: t, error } = useSWR<KafkaTopicDetail>(name ? `/streaming/topics/${encodeURIComponent(name)}` : null, { refreshInterval: 5000 });
  const { data: msgs } = useSWR<KafkaMessage[]>(name ? `/streaming/topics/${encodeURIComponent(name)}/messages?limit=20` : null);
  return (
    <Modal open={!!name} onClose={onClose} title={name || ""} width="max-w-5xl"
      subtitle={t ? `${compact(t.end_offset)} messages written · ${compact(t.retained)} retained · ${rate(t.messages_per_s)}` : undefined}>
      {error ? <ErrorState error={error} /> : !t ? <LoadingState /> : (
        <>
          <div className="orbit-label">Partitions</div>
          <DataTable columns={["partition", "leader", "low", "high", "retained"]}
            rows={t.partitions.map((p) => ({ partition: p.id, leader: p.leader, low: p.low, high: p.high, retained: p.retained }))} />
          <div className="orbit-label">Consumer groups (committed position and lag)</div>
          {t.groups.length === 0 ? <div className="text-xs text-orbit-muted">No group has committed offsets on this topic.</div> : (
            <DataTable columns={["group", "state", "lag", "offsets"]} rows={t.groups.map((g) => ({
              group: g.group_id, state: g.state, lag: g.lag, offsets: g.offsets.map((o) => `p${o.partition}:${o.committed}`).join(" "),
            }))} />
          )}
          <div className="orbit-label">Latest messages</div>
          {!msgs ? <LoadingState /> : (
            <div className="space-y-1 max-h-72 overflow-auto">
              {msgs.map((m) => (
                <div key={`${m.partition}-${m.offset}`} className={cn("p-2 rounded border text-[11px] font-mono", m.valid_json ? "border-orbit-border" : "border-orbit-amber/50")}>
                  <span className="text-orbit-subtle">p{m.partition} #{m.offset} key={m.key ?? "∅"} </span>
                  {!m.valid_json && <span className="text-orbit-amber">[{m.problem}] </span>}
                  <span className="text-orbit-text break-all">{m.value}</span>
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </Modal>
  );
}

export default function StreamingPage() {
  const { can } = useAuth();
  const notify = useToast();
  const [win, setWin] = useState<"15m" | "1h" | "24h">("15m");
  const { data: cluster } = useSWR<KafkaCluster>("/streaming/cluster", { refreshInterval: 15000 });
  const { data: metrics } = useSWR<StreamMetrics>(`/streaming/metrics?window=${win}`, { refreshInterval: 10000 });
  const { data: topics, error: topicsError, mutate: mutateTopics } = useSWR<{ items: KafkaTopic[] }>(cluster?.reachable ? "/streaming/topics" : null, { refreshInterval: 10000 });
  const { data: jobs } = useSWR<StreamJob[]>("/streaming/jobs", { refreshInterval: 5000 });
  const [openTopic, setOpenTopic] = useState<string | null>(null);
  const [create, setCreate] = useState(false);
  const [topicForm, setTopicForm] = useState({ name: "", partitions: 3, retention_hours: 168 });
  const [errors, setErrors] = useState<Record<string, string>>({});

  const createTopic = async () => {
    setErrors({});
    try {
      await api("/streaming/topics", { method: "POST", body: topicForm });
      notify(`Topic ${topicForm.name} created`);
      setCreate(false);
      mutateTopics();
    } catch (e) {
      if (e instanceof ApiError) setErrors({ ...e.fieldErrors, _: e.message });
    }
  };

  const cur = metrics?.current;
  return (
    <PageContainer>
      {cluster && !cluster.reachable && (
        <InlineAlert tone="red">Kafka broker {cluster.bootstrap} is not reachable: {cluster.error}</InlineAlert>
      )}
      {metrics && !metrics.sampler.running && (
        <InlineAlert>
          <AlertTriangle className="w-3.5 h-3.5 inline mr-1" />
          No offset sample for {metrics.sampler.age_seconds === null ? "ever" : `${metrics.sampler.age_seconds} s`} — the stream tick (Celery beat in the worker) is not running,
          so metrics are not updated and streaming batches do not start.
        </InlineAlert>
      )}

      <div className="grid grid-cols-2 lg:grid-cols-5 gap-4">
        <Kpi label="Broker" value={cluster ? (cluster.reachable ? (cluster.health === "healthy" ? "Healthy" : "Degraded") : "Down") : "…"}
          subTone={cluster?.reachable && cluster.health === "healthy" ? "green" : "red"}
          sub={cluster?.reachable ? `${cluster.brokers?.length} broker · ${cluster.topics} topics · ${cluster.partitions} partitions` : cluster?.bootstrap} />
        <Kpi label="Produced" value={rate(cur?.produced_per_s)} sub={`average over ${(cur?.rate_span_seconds ?? 300) / 60} min`} />
        <Kpi label="Consumed (into Bronze)" value={rate(cur?.consumed_per_s)} sub="committed by streaming jobs" />
        <Kpi label="Total lag" value={cur?.total_lag == null ? "—" : `${compact(cur.total_lag)} msg`}
          subTone={(cur?.total_lag ?? 0) > 1000 ? "red" : "muted"} sub="unread messages of streaming jobs" />
        <Kpi label="Last offset sample" value={metrics?.sampler.last_sample_at ? ago(metrics.sampler.last_sample_at) : "never"}
          subTone={metrics?.sampler.running ? "green" : "red"} sub="stream tick every 10 s" />
      </div>

      <Card>
        <CardHeader title="Throughput and lag" subtitle={metrics ? `${compact(metrics.totals.produced)} produced · ${compact(metrics.totals.consumed)} consumed in this window` : undefined}
          right={<Segmented value={win} onChange={setWin} options={[{ value: "15m", label: "15 min" }, { value: "1h", label: "1 h" }, { value: "24h", label: "24 h" }]} />} />
        {!metrics ? <LoadingState /> : <StreamChart buckets={metrics.buckets} />}
        <div className="text-[11px] text-orbit-subtle mt-2">Rates are differences of sampled Kafka offsets divided by the elapsed time; lag = end offset − committed position.</div>
      </Card>

      <Card>
        <CardHeader title="Streaming jobs" subtitle="Each job reads one topic with its own consumer group and appends micro-batches to Bronze"
          right={can("sources.write") ? <Link href="/sources/new?type=kafka"><Button size="sm" icon={Plus}>Connect a Kafka topic</Button></Link> : undefined} />
        {!jobs ? <LoadingState /> : jobs.length === 0 ? (
          <div className="text-xs text-orbit-muted">No streaming job. Connect a Kafka source, discover its topics, then create a job in Streaming mode.</div>
        ) : (
          <table className="orbit-table w-full">
            <thead><tr><th>Job</th><th>Topic → Bronze</th><th className="text-right">Lag</th><th>Last batch</th><th className="text-right">Last hour</th><th>Next batch</th></tr></thead>
            <tbody>
              {jobs.map((j) => (
                <tr key={j.id}>
                  <td><div className="text-orbit-text">{j.name}</div><div className="text-[11px] text-orbit-subtle font-mono">{j.consumer_group}</div>
                    {j.status === "paused" && <Badge tone="amber">paused</Badge>}</td>
                  <td className="text-[11px] font-mono"><button className="text-orbit-purpleLight hover:underline" onClick={() => j.topic && setOpenTopic(j.topic)}>{j.topic}</button> → {j.destination}</td>
                  <td className={cn("text-right font-mono", (j.lag ?? 0) > 0 ? "text-orbit-amber" : "text-orbit-green")}>{j.lag ?? "—"}</td>
                  <td>{j.last_run ? <Link href={`/ingestion/runs/${j.last_run.id}`} className="flex items-center gap-2"><StatusPill status={j.last_run.status} />
                    <span className="text-[11px] text-orbit-muted">{compact(j.last_run.records_out)} rows · {ago(j.last_run.finished_at || j.last_run.queued_at)}</span></Link> : <span className="text-orbit-subtle">—</span>}</td>
                  <td className="text-right text-[11px] font-mono">{j.last_hour.batches} batches · {compact(j.last_hour.records)} rows
                    {j.last_hour.quarantined ? <span className="text-orbit-amber"> · {j.last_hour.quarantined} set aside</span> : null}
                    {j.last_hour.failed ? <span className="text-orbit-redLight"> · {j.last_hour.failed} failed</span> : null}</td>
                  <td className="text-[11px] text-orbit-muted">{j.status === "active" ? (j.lag ? ago(j.next_batch_at) : "when messages arrive") : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <div className="grid lg:grid-cols-2 gap-4">
        <Card>
          <CardHeader title="Topics" right={can("streaming.write") && cluster?.reachable ? <Button size="sm" icon={Plus} onClick={() => { setCreate(true); setErrors({}); }}>New topic</Button> : undefined} />
          {topicsError ? <ErrorState error={topicsError} /> : !cluster?.reachable ? <div className="text-xs text-orbit-muted">Broker unreachable.</div> : !topics ? <LoadingState /> : topics.items.length === 0 ? (
            <EmptyState icon={Radio} title="No topic" description="Start the demo producer: it creates the demo topic." />
          ) : (
            <table className="orbit-table w-full">
              <thead><tr><th>Topic</th><th className="text-right">Partitions</th><th className="text-right">Messages</th><th className="text-right">Rate</th><th>Readers</th></tr></thead>
              <tbody>
                {topics.items.map((t) => (
                  <tr key={t.name} className="cursor-pointer" onClick={() => setOpenTopic(t.name)}>
                    <td className="font-mono text-orbit-text">{t.name}{t.health !== "healthy" && <Badge tone="red" className="ml-1">degraded</Badge>}</td>
                    <td className="text-right font-mono">{t.partitions}</td>
                    <td className="text-right font-mono">{compact(t.end_offset)}</td>
                    <td className="text-right font-mono text-[11px]">{rate(t.messages_per_s)}</td>
                    <td className="text-[11px] text-orbit-muted">{t.jobs.length ? t.jobs.map((j) => j.name).join(", ") : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
        <ProducerCard topics={topics?.items || []} />
      </div>

      <TopicModal name={openTopic} onClose={() => setOpenTopic(null)} />
      <Modal open={create} onClose={() => setCreate(false)} title="New topic"
        footer={<><Button variant="ghost" onClick={() => setCreate(false)}>Cancel</Button><Button variant="primary" onClick={createTopic}>Create</Button></>}>
        {errors._ && <InlineAlert tone="red">{errors._}</InlineAlert>}
        <Field label="Name" error={errors.name} hint="Letters, digits, '.', '_' or '-'"><input className="orbit-input font-mono" value={topicForm.name} onChange={(e) => setTopicForm({ ...topicForm, name: e.target.value })} /></Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Partitions" error={errors.partitions}><input type="number" className="orbit-input" value={topicForm.partitions} onChange={(e) => setTopicForm({ ...topicForm, partitions: Number(e.target.value) })} /></Field>
          <Field label="Retention (hours)" error={errors.retention_hours}><input type="number" className="orbit-input" value={topicForm.retention_hours} onChange={(e) => setTopicForm({ ...topicForm, retention_hours: Number(e.target.value) })} /></Field>
        </div>
      </Modal>
    </PageContainer>
  );
}
