"use client";

import { LayoutDashboard, Plus } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import React, { useState } from "react";
import useSWR from "swr";
import { FavoriteStar } from "@/components/dashboards";
import { Badge, Button, Card, EmptyState, ErrorState, Field, LoadingState, Modal, PageContainer } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { ago } from "@/lib/format";
import { useToast } from "@/lib/toast";
import type { DashboardItem } from "@/lib/types";

export default function DashboardsPage() {
  const { can } = useAuth();
  const router = useRouter();
  const notify = useToast();
  const { data, error, mutate } = useSWR<DashboardItem[]>("/dashboards");
  const { data: favs, mutate: mutateFavs } = useSWR<{ kind: string; ref_id: string }[]>("/favorites");
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const create = async () => {
    setBusy(true);
    try {
      const d = await api<{ id: string }>("/dashboards", { method: "POST", body: { title } });
      router.push(`/dashboards/${d.id}?edit=1`);
    } catch (e) {
      notify(e instanceof ApiError ? e.message : String(e), "error");
    } finally {
      setBusy(false);
    }
  };
  const isFav = (id: string) => favs?.some((f) => f.kind === "dashboard" && f.ref_id === id);
  const sorted = [...(data || [])].sort((a, b) => Number(!!isFav(b.id)) - Number(!!isFav(a.id)));
  return (
    <PageContainer>
      <div className="flex justify-between items-center">
        <div className="text-xs text-orbit-muted">Shared dashboards are visible to everyone; each widget shows only the data the viewer may read.</div>
        {can("dashboards.write") && <Button variant="primary" icon={Plus} onClick={() => { setTitle(""); setOpen(true); }}>New dashboard</Button>}
      </div>
      {error ? <ErrorState error={error} /> : !data ? <LoadingState /> : data.length === 0 ? (
        <Card><EmptyState icon={LayoutDashboard} title="No dashboard yet" description="Create one, or use “Add to dashboard” from SQL Studio or the AI analyst." /></Card>
      ) : (
        <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-4">
          {sorted.map((d) => (
            <Link key={d.id} href={`/dashboards/${d.id}`}>
              <Card className="hover:border-orbit-borderStrong h-full">
                <div className="flex items-center gap-2">
                  <LayoutDashboard className="w-4 h-4 text-orbit-purple" />
                  <span className="text-sm font-semibold text-orbit-text truncate">{d.title}</span>
                  <span className="ml-auto"><FavoriteStar kind="dashboard" id={d.id} favorites={favs} onChange={mutateFavs} /></span>
                </div>
                {d.description && <p className="text-xs text-orbit-muted mt-1 line-clamp-2">{d.description}</p>}
                <div className="flex flex-wrap gap-1.5 mt-3 text-[11px]">
                  <Badge>{d.widgets} widget(s)</Badge>
                  {d.filters.length > 0 && <Badge tone="cyan">{d.filters.length} filter(s)</Badge>}
                  {d.refresh_minutes && <Badge tone="purple">refresh {d.refresh_minutes} min</Badge>}
                  {!d.shared && <Badge tone="amber">private</Badge>}
                </div>
                <div className="text-[10px] text-orbit-subtle mt-2">{d.owner} · updated {ago(d.updated_at)}</div>
              </Card>
            </Link>
          ))}
        </div>
      )}
      <Modal open={open} onClose={() => setOpen(false)} title="New dashboard"
        footer={<><Button variant="ghost" onClick={() => setOpen(false)}>Cancel</Button><Button variant="primary" loading={busy} disabled={!title.trim()} onClick={create}>Create</Button></>}>
        <Field label="Title"><input autoFocus className="orbit-input" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Sales overview" /></Field>
      </Modal>
    </PageContainer>
  );
}
