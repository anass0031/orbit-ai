"use client";

import { ArrowLeft, RotateCcw, Square } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import React, { useState } from "react";
import useSWR from "swr";
import { RunLogs } from "@/components/data/RunParts";
import { MODE_LABEL } from "@/components/data/SourceParts";
import { Badge, Button, Card, CardHeader, ErrorState, InlineAlert, LoadingState, PageContainer, StatusPill } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { compact, dateTime, duration } from "@/lib/format";
import { useToast } from "@/lib/toast";
import type { IngestionJob, IngestionRunDetail } from "@/lib/types";

interface Quarantine { location: string | null; count: number | null; rows: { reason?: string; row?: unknown; record?: unknown }[] }

export default function IngestionRunPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { can } = useAuth();
  const notify = useToast();
  const [busy, setBusy] = useState(false);
  const { data: run, error, mutate } = useSWR<IngestionRunDetail>(`/ingestion-runs/${id}`, {
    refreshInterval: (d) => (!d || d.status === "queued" || d.status === "running" ? 1000 : 0),
  });
  const { data: job } = useSWR<IngestionJob>(run ? `/ingestion-jobs/${run.job_id}` : null);
  const { data: q } = useSWR<Quarantine>(run?.records_quarantined ? `/ingestion-runs/${id}/quarantine?limit=20` : null);

  const act = async (action: "retry" | "cancel") => {
    setBusy(true);
    try {
      const r = await api<{ id: string }>(`/ingestion-runs/${id}/${action}`, { method: "POST" });
      if (action === "retry") router.push(`/ingestion/runs/${r.id}`);
      else { notify("Cancellation requested"); mutate(); }
    } catch (e) {
      notify(e instanceof ApiError ? e.message : String(e), "error");
    } finally {
      setBusy(false);
    }
  };

  if (error) return <PageContainer><ErrorState error={error} onRetry={() => mutate()} /></PageContainer>;
  if (!run) return <LoadingState />;
  const active = run.status === "queued" || run.status === "running";

  return (
    <PageContainer>
      <Link href="/ingestion" className="inline-flex items-center gap-1 text-xs text-orbit-muted hover:text-orbit-text"><ArrowLeft className="w-3.5 h-3.5" /> Ingestion jobs</Link>
      <Card>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-base font-bold text-orbit-text">{run.job_name}</h2>
              {run.job_mode && <Badge tone="purple">{MODE_LABEL[run.job_mode]}</Badge>}
              <StatusPill status={run.status} />
              {run.attempt > 1 && <Badge tone="amber">attempt {run.attempt}</Badge>}
            </div>
            <div className="text-xs text-orbit-muted mt-1">
              Trigger: {run.trigger} · queued {dateTime(run.queued_at)} · started {dateTime(run.started_at)} · duration {duration(run.duration_ms)}
            </div>
            <div className="text-xs text-orbit-muted mt-0.5">
              {job && <Link href={`/sources/${job.source_id}`} className="text-orbit-purpleLight hover:underline">{run.source_name}</Link>} → <span className="font-mono">{run.destination}</span>
            </div>
          </div>
          {can("ingestion.run") && (
            <div className="flex gap-2">
              {active && <Button variant="danger" icon={Square} loading={busy} disabled={run.cancel_requested} onClick={() => act("cancel")}>
                {run.cancel_requested ? "Cancelling…" : "Cancel"}</Button>}
              {(run.status === "failed" || run.status === "cancelled") && <Button variant="primary" icon={RotateCcw} loading={busy} onClick={() => act("retry")}>Retry</Button>}
            </div>
          )}
        </div>
        {run.error_message && <InlineAlert tone="red" className="mt-3">{run.error_class}: {run.error_message}</InlineAlert>}
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mt-4 text-xs">
          {[
            ["Rows read", compact(run.records_in)], ["Rows written", compact(run.records_out)],
            ["Set aside (quarantine)", compact(run.records_quarantined ?? 0)],
            [run.job_mode === "streaming" ? "Kafka offsets" : "Watermark", run.watermark_to ? `${run.watermark_from ?? "start"} → ${run.watermark_to}` : "—"],
          ].map(([k, v]) => (
            <div key={k} className="p-3 rounded-lg bg-orbit-bg border border-orbit-border min-w-0">
              <div className="orbit-label">{k}</div><div className="text-orbit-text mt-1 font-mono break-all">{v}</div>
            </div>
          ))}
        </div>
      </Card>

      {q && q.rows.length > 0 && (
        <Card>
          <CardHeader title={`Records set aside (${q.count})`} subtitle={q.location || undefined} />
          <ul className="space-y-1.5 text-[11px] font-mono">
            {q.rows.map((r, i) => (
              <li key={i} className="p-2 rounded bg-orbit-bg border border-orbit-border">
                {r.reason && <div className="text-orbit-amber">{r.reason}</div>}
                <div className="text-orbit-muted break-all">{JSON.stringify(r.row ?? r.record ?? r).slice(0, 400)}</div>
              </li>
            ))}
          </ul>
        </Card>
      )}

      <Card>
        <CardHeader title="Logs" subtitle={active ? "Live — refreshed every second" : `${run.logs.length} line(s)`} />
        <RunLogs logs={run.logs} className="max-h-[420px]" />
      </Card>
    </PageContainer>
  );
}
