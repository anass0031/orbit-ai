"use client";

import { Warehouse } from "lucide-react";
import Link from "next/link";
import useSWR from "swr";
import { Card, CardHeader, EmptyState, ErrorState, LoadingState, PageContainer, StatusPill } from "@/components/ui";
import { compact, dateTime } from "@/lib/format";
import type { WarehousePublication } from "@/lib/types";

export default function WarehousePage() {
  const { data, error, mutate } = useSWR<WarehousePublication[]>("/warehouse/publications", { refreshInterval: 15000 });
  if (error) return <PageContainer><ErrorState error={error} onRetry={() => mutate()} /></PageContainer>;
  if (!data) return <LoadingState />;
  return (
    <PageContainer>
      {data.length === 0 ? (
        <Card><EmptyState icon={Warehouse} title="Nothing published yet" description="Add a Warehouse publish step after the Gold outputs of your star schema." /></Card>
      ) : data.map((p) => (
        <Card key={p.id}>
          <CardHeader title={<span className="flex items-center gap-2"><StatusPill status={p.status} />{p.pipeline_name}</span>} subtitle={dateTime(p.started_at)}
            right={p.run_id ? <Link href={`/runs/${p.run_id}`} className="text-xs text-orbit-purpleLight hover:underline">Open the run</Link> : undefined} />
          {p.error_message && <p className="text-xs text-orbit-redLight mb-2">{p.error_message} — the warehouse kept its previous state.</p>}
          {p.tables.length > 0 && (
            <table className="orbit-table w-full">
              <thead><tr><th>Table</th><th>Role</th><th>Rows</th><th>Rows in Gold</th><th>Amount</th><th>Amount in Gold</th></tr></thead>
              <tbody>{p.tables.map((t) => (
                <tr key={t.table}><td className="font-mono">{t.table}</td><td>{t.role}</td><td>{compact(t.rows)}</td><td>{compact(t.gold_rows)}</td>
                  <td>{t.amount ?? "—"}</td><td>{t.gold_amount ?? "—"}</td></tr>
              ))}</tbody>
            </table>
          )}
        </Card>
      ))}
    </PageContainer>
  );
}
