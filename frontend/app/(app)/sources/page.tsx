"use client";

import { Cable, Plus } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import useSWR from "swr";
import { CONNECTOR_LABEL, ConnectorIcon } from "@/components/data/SourceParts";
import { Button, Card, EmptyState, ErrorState, FilterChips, LoadingState, PageContainer, StatusPill } from "@/components/ui";
import { useAuth } from "@/lib/auth";
import { ago, compact } from "@/lib/format";
import type { Source } from "@/lib/types";

export default function SourcesPage() {
  const router = useRouter();
  const { can } = useAuth();
  const [type, setType] = useState("all");
  const { data, error, mutate } = useSWR<Source[]>(`/sources${type !== "all" ? `?connector_type=${type}` : ""}`, { refreshInterval: 10000 });

  return (
    <PageContainer>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <FilterChips value={type} onChange={setType} options={[
          { value: "all", label: "All" }, { value: "postgres", label: "PostgreSQL" }, { value: "mysql", label: "MySQL" },
          { value: "rest_api", label: "REST API" }, { value: "kafka", label: "Kafka" },
        ]} />
        {can("sources.write") && <Link href="/sources/new"><Button variant="primary" icon={Plus}>Connect a source</Button></Link>}
      </div>
      <Card padded={false}>
        {error ? <div className="p-4"><ErrorState error={error} onRetry={() => mutate()} /></div> : !data ? <LoadingState /> : data.length === 0 ? (
          <EmptyState icon={Cable} title="No source connected yet"
            description="Connect the demo PostgreSQL shop database, the MySQL inventory, the support-desk REST API or a Kafka topic." />
        ) : (
          <table className="orbit-table w-full">
            <thead><tr><th>Source</th><th>Status</th><th>Last test</th><th className="text-right">Objects</th><th className="text-right">Jobs</th><th>Last run</th><th>Last sync</th></tr></thead>
            <tbody>
              {data.map((s) => (
                <tr key={s.id} className="cursor-pointer" onClick={() => router.push(`/sources/${s.id}`)}>
                  <td>
                    <span className="flex items-center gap-3">
                      <ConnectorIcon type={s.connector_type} />
                      <span><span className="text-orbit-text font-semibold block">{s.name}</span>
                        <span className="text-[11px] text-orbit-muted">{CONNECTOR_LABEL[s.connector_type]}</span></span>
                    </span>
                  </td>
                  <td><StatusPill status={s.status} /></td>
                  <td className="text-[11px]">
                    {s.last_test_ok == null ? <span className="text-orbit-subtle">not tested</span>
                      : <span className={s.last_test_ok ? "text-orbit-green" : "text-orbit-redLight"}>{s.last_test_ok ? "passed" : "failed"} · {ago(s.last_tested_at)}</span>}
                  </td>
                  <td className="text-right font-mono">{s.objects}</td>
                  <td className="text-right font-mono">{s.jobs}</td>
                  <td>{s.last_run ? <span className="flex items-center gap-2"><StatusPill status={s.last_run.status} />
                    <span className="text-[11px] text-orbit-muted font-mono">{compact(s.last_run.records_out)} rows</span></span> : <span className="text-orbit-subtle">—</span>}</td>
                  <td className="text-orbit-muted">{ago(s.last_sync_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </PageContainer>
  );
}
