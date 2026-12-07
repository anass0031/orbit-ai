"use client";

import { DownloadCloud, Play, Plus } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import React, { useState } from "react";
import useSWR from "swr";
import { MODE_LABEL, jobSchedule } from "@/components/data/SourceParts";
import {
  Badge, Button, Card, CardHeader, EmptyState, ErrorState, FilterChips, Kpi, LoadingState, PageContainer, Pagination, StatusPill,
} from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { ago, compact, dateTime, duration, pct } from "@/lib/format";
import { useToast } from "@/lib/toast";
import type { Dashboard, IngestionJob, IngestionRun, Page, Source } from "@/lib/types";

const LIMIT = 25;

export default function IngestionPage() {
  const router = useRouter();
  const { can } = useAuth();
  const notify = useToast();
  const [status, setStatus] = useState("all");
  const [offset, setOffset] = useState(0);
  const { data: stats } = useSWR<Dashboard>("/dashboard", { refreshInterval: 15000 });
  const { data: jobs, mutate: mutateJobs } = useSWR<IngestionJob[]>("/ingestion-jobs", { refreshInterval: 5000 });
  const { data: sources } = useSWR<Source[]>("/sources");
  const { data: runs, error, mutate } = useSWR<Page<IngestionRun>>(
    `/ingestion-runs?limit=${LIMIT}&offset=${offset}${status !== "all" ? `&status=${status}` : ""}`, { refreshInterval: 3000 });
  const [busy, setBusy] = useState<string | null>(null);
  const srcName = (sid: string) => sources?.find((s) => s.id === sid)?.name || "—";

  const run = async (j: IngestionJob) => {
    setBusy(j.id);
    try {
      const r = await api<{ id: string }>(`/ingestion-jobs/${j.id}/run`, { method: "POST" });
      notify("Run started");
      mutate();
      mutateJobs();
      router.push(`/ingestion/runs/${r.id}`);
    } catch (e) {
      notify(e instanceof ApiError ? e.message : String(e), "error");
    } finally {
      setBusy(null);
    }
  };

  const ing = stats?.ingestion;
  return (
    <PageContainer>
      {ing && (
        <div className="grid grid-cols-2 lg:grid-cols-5 gap-4">
          <Kpi label="Runs (7 days)" value={compact(ing.total)} sub={`${ing.counts.failed} failed · ${ing.counts.running + ing.counts.queued} active`} />
          <Kpi label="Success rate" value={pct(ing.success_rate)} subTone={ing.success_rate !== null && ing.success_rate < 90 ? "red" : "green"} sub="succeeded / (succeeded + failed)" />
          <Kpi label="Rows loaded" value={compact(ing.records_loaded)} sub={`${compact(ing.records_quarantined)} set aside`} />
          <Kpi label="Jobs" value={compact(ing.jobs.total)} sub={`${ing.jobs.active} active · ${ing.jobs.scheduled} scheduled`} />
          <Kpi label="Streaming jobs" value={compact(ing.jobs.streaming)} sub={stats?.streaming.current.total_lag != null ? `lag ${compact(stats.streaming.current.total_lag)} msg` : "lag —"} />
        </div>
      )}

      <Card>
        <CardHeader title="Jobs" subtitle="Scheduled and incremental jobs are started by the scheduler; streaming jobs by the stream tick"
          right={can("sources.write") ? <Link href="/sources/new"><Button size="sm" variant="primary" icon={Plus}>Connect a source</Button></Link> : undefined} />
        {!jobs ? <LoadingState /> : jobs.length === 0 ? (
          <EmptyState icon={DownloadCloud} title="No ingestion job" description="Connect a source, discover its tables / endpoints / topics, then create a job." />
        ) : (
          <table className="orbit-table w-full">
            <thead><tr><th>Job</th><th>Source</th><th>Mode</th><th>Schedule</th><th>Next run</th><th>Last run</th><th /></tr></thead>
            <tbody>
              {jobs.map((j) => (
                <tr key={j.id}>
                  <td><div className="text-orbit-text">{j.name}</div><div className="text-[11px] font-mono text-orbit-subtle">bronze.{j.destination_name}</div></td>
                  <td><Link href={`/sources/${j.source_id}`} className="text-orbit-purpleLight hover:underline">{srcName(j.source_id)}</Link></td>
                  <td><Badge tone={j.mode === "streaming" ? "cyan" : j.mode === "incremental" ? "purple" : "gray"}>{MODE_LABEL[j.mode]}</Badge>
                    {j.status === "paused" && <Badge tone="amber" className="ml-1">paused</Badge>}</td>
                  <td className="text-[11px] text-orbit-muted">{jobSchedule(j)}</td>
                  <td className="text-[11px] text-orbit-muted">{j.next_run_at && j.status === "active" ? dateTime(j.next_run_at) : "—"}</td>
                  <td className="text-[11px] text-orbit-muted">{ago(j.last_run_at)}</td>
                  <td className="text-right">
                    {can("ingestion.run") && j.mode !== "streaming" && (
                      <Button size="sm" icon={Play} loading={busy === j.id} disabled={j.status !== "active"} onClick={() => run(j)}>Run now</Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <Card>
        <CardHeader title="Run history" subtitle="Refreshed every 3 seconds"
          right={<FilterChips value={status} onChange={(v) => { setStatus(v); setOffset(0); }} options={[
            { value: "all", label: "All" }, { value: "running", label: "Running" }, { value: "succeeded", label: "Succeeded" },
            { value: "failed", label: "Failed" }, { value: "cancelled", label: "Cancelled" },
          ]} />} />
        {error ? <ErrorState error={error} onRetry={() => mutate()} /> : !runs ? <LoadingState /> : runs.items.length === 0 ? (
          <div className="text-xs text-orbit-muted">No run.</div>
        ) : (
          <>
            <table className="orbit-table w-full">
              <thead><tr><th>Job</th><th>Trigger</th><th>Status</th><th>Started</th><th>Duration</th><th className="text-right">Rows</th><th>Watermark / offsets</th></tr></thead>
              <tbody>
                {runs.items.map((r) => (
                  <tr key={r.id} className="cursor-pointer" onClick={() => router.push(`/ingestion/runs/${r.id}`)}>
                    <td>
                      <div className="text-orbit-text">{r.job_name}</div>
                      {r.status === "failed" && <div className="text-[11px] text-orbit-redLight truncate max-w-md">{r.error_message}</div>}
                    </td>
                    <td className="text-[11px] text-orbit-muted">{r.trigger}{r.attempt > 1 ? ` · attempt ${r.attempt}` : ""}</td>
                    <td><StatusPill status={r.status} /></td>
                    <td className="text-orbit-muted">{ago(r.started_at || r.queued_at)}</td>
                    <td className="font-mono">{duration(r.duration_ms)}</td>
                    <td className="text-right font-mono">{compact(r.records_out)}{r.records_quarantined ? <span className="text-orbit-amber"> +{r.records_quarantined}⚠</span> : null}</td>
                    <td className="text-[11px] font-mono text-orbit-subtle max-w-[220px] truncate" title={r.watermark_to || undefined}>{r.watermark_to || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <Pagination total={runs.total} limit={LIMIT} offset={offset} onChange={setOffset} />
          </>
        )}
      </Card>
    </PageContainer>
  );
}
