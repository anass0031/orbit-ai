"use client";
// Catalogue organised by data domain: each domain shows its Bronze → Silver → Gold datasets side by side, with what each
// one was built from. Engineers and administrators create domains, move datasets, and let ORBIT group the rest.
import { ArrowRight, ChartNoAxesCombined, ChevronDown, ChevronRight, FolderTree, Pencil, Plus, Trash2, WandSparkles } from "lucide-react";
import Link from "next/link";
import React, { useEffect, useMemo, useState } from "react";
import useSWR from "swr";
import { scoreTone } from "@/components/data/RunParts";
import { Badge, Button, Card, ConfirmModal, EmptyState, ErrorState, Field, InlineAlert, LoadingState, Modal, cn } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { ago, compact } from "@/lib/format";
import { useToast } from "@/lib/toast";

export interface DomainStat {
  id: string; name: string; description: string | null; color: string; datasets: number; rows: number;
  layers: { bronze: number; silver: number; gold: number }; last_updated_at: string | null; quality_score: number | null; sources: number;
}
export interface CatalogItem {
  id: string; qualified_name: string; layer: "bronze" | "silver" | "gold"; name: string; description: string | null; domain_id: string | null;
  model_role: string | null; row_count: number | null; quality_score: number | null; last_updated_at: string | null; current_version: number;
  tags: string[]; columns: number; built_from: string[];
}
interface Plan { existing: { dataset_id: string; qualified_name: string; domain: string }[]; new: { name: string; datasets: string[] }[]; applied: boolean }

export const DOMAIN_COLORS: Record<string, string> = {
  purple: "#795CFF", cyan: "#00D4FF", green: "#20C997", amber: "#F59E0B", red: "#EF4444", blue: "#3B82F6", pink: "#EC4899", slate: "#64748B",
};
const LAYERS = ["bronze", "silver", "gold"] as const;
const LAYER_TEXT = { bronze: "text-orbit-amber", silver: "text-orbit-nav", gold: "text-orbit-cyan" } as const;
const ROLE_TONE = { fact: "purple", dimension: "cyan", mart: "green" } as const;
const NONE = "__none";

export function DomainCatalog({ layer, only }: { layer: string; only: Set<string> | null }) {
  const { can } = useAuth();
  const manage = can("domains.manage");
  const notify = useToast();
  const { data, error, mutate } = useSWR<{ domains: DomainStat[]; datasets: CatalogItem[] }>("/domains/catalog");
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [target, setTarget] = useState("");
  const [follow, setFollow] = useState(true);
  const [editing, setEditing] = useState<DomainStat | "new" | null>(null);
  const [removing, setRemoving] = useState<DomainStat | null>(null);
  const [organizing, setOrganizing] = useState(false);

  const items = useMemo(() => (data?.datasets ?? []).filter((d) => (layer === "all" || d.layer === layer) && (!only || only.has(d.id))), [data, layer, only]);
  const names = useMemo(() => Object.fromEntries((data?.datasets ?? []).map((d) => [d.qualified_name, d.id])), [data]);
  if (error) return <ErrorState error={error} onRetry={() => mutate()} />;
  if (!data) return <LoadingState />;

  const sections: { id: string; domain: DomainStat | null; items: CatalogItem[] }[] = [
    ...data.domains.map((d) => ({ id: d.id, domain: d, items: items.filter((i) => i.domain_id === d.id) })),
    { id: NONE, domain: null, items: items.filter((i) => !i.domain_id) },
  ].filter((s) => s.items.length || (s.domain && !only && layer === "all"));
  const isOpen = (id: string) => open[id] ?? true;
  const toggle = (id: string) => setSelected((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });

  const move = async () => {
    try {
      const r = await api<{ moved: string[] }>("/domains/assign", { method: "POST", body: { dataset_ids: [...selected], domain_id: target === NONE ? null : target, follow_lineage: follow && target !== NONE } });
      notify(`${r.moved.length} dataset${r.moved.length > 1 ? "s" : ""} moved`);
      setSelected(new Set());
      mutate();
    } catch (e) {
      notify(e instanceof ApiError ? e.message : String(e), "error");
    }
  };

  return (
    <div className="space-y-4">
      {manage && (
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" icon={Plus} onClick={() => setEditing("new")}>New domain</Button>
          <Button size="sm" icon={WandSparkles} onClick={() => setOrganizing(true)}>Organize automatically</Button>
          {selected.size > 0 && (
            <div className="ml-auto flex flex-wrap items-center gap-2 px-3 py-1.5 rounded-lg bg-orbit-purple/10 border border-orbit-purple/30 text-xs">
              <span className="text-orbit-text font-medium">{selected.size} selected</span>
              <select className="orbit-input w-auto py-1" value={target} onChange={(e) => setTarget(e.target.value)}>
                <option value="">Move to…</option>
                {data.domains.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                <option value={NONE}>No domain</option>
              </select>
              <label className="flex items-center gap-1 text-orbit-muted" title="Also move what these datasets were built from or produce, when it has no domain">
                <input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} />with lineage
              </label>
              <Button size="sm" variant="primary" disabled={!target} onClick={move}>Move</Button>
              <Button size="sm" variant="ghost" onClick={() => setSelected(new Set())}>Cancel</Button>
            </div>
          )}
        </div>
      )}
      {!sections.length ? (
        <Card><EmptyState icon={FolderTree} title="Nothing matches" description="Change the layer or the search." /></Card>
      ) : sections.map((s) => {
        const color = s.domain ? DOMAIN_COLORS[s.domain.color] ?? DOMAIN_COLORS.purple : "#64748B";
        const gold = s.items.filter((i) => i.layer === "gold" && i.model_role === "fact");
        return (
          <Card key={s.id} padded={false} className="overflow-hidden">
            <div className="flex flex-wrap items-center gap-3 px-4 py-3 border-b border-orbit-border" style={{ boxShadow: `inset 3px 0 0 ${color}` }}>
              <button onClick={() => setOpen((o) => ({ ...o, [s.id]: !isOpen(s.id) }))} className="flex items-center gap-2 min-w-0 text-left">
                {isOpen(s.id) ? <ChevronDown className="w-4 h-4 text-orbit-subtle" /> : <ChevronRight className="w-4 h-4 text-orbit-subtle" />}
                <span className="w-2.5 h-2.5 rounded-full shrink-0" style={{ background: color }} />
                <span className="text-sm font-semibold text-orbit-text truncate">{s.domain?.name ?? "No domain"}</span>
              </button>
              {s.domain?.description && <span className="text-xs text-orbit-muted truncate max-w-md">{s.domain.description}</span>}
              {!s.domain && <span className="text-xs text-orbit-muted">{manage ? "Select datasets to move them, or use Organize automatically" : "Not grouped yet"}</span>}
              <div className="ml-auto flex items-center gap-3 text-[11px] text-orbit-subtle">
                {LAYERS.map((l) => <span key={l}><span className={cn("font-semibold", LAYER_TEXT[l])}>{s.items.filter((i) => i.layer === l).length}</span> {l}</span>)}
                {s.domain && s.domain.quality_score !== null && <span>quality <span className={cn("font-semibold", scoreTone(s.domain.quality_score))}>{s.domain.quality_score}</span></span>}
                {s.domain?.last_updated_at && <span>updated {ago(s.domain.last_updated_at)}</span>}
                {gold.length > 0 && <Link href={`/explore?dataset=${gold[0].id}`} className="flex items-center gap-1 text-orbit-purpleLight hover:underline"><ChartNoAxesCombined className="w-3.5 h-3.5" />Explore</Link>}
                {manage && s.domain && (
                  <>
                    <button onClick={() => setEditing(s.domain)} className="hover:text-orbit-text" title="Edit the domain" aria-label="Edit the domain"><Pencil className="w-3.5 h-3.5" /></button>
                    <button onClick={() => setRemoving(s.domain)} className="hover:text-orbit-redLight" title="Delete the domain" aria-label="Delete the domain"><Trash2 className="w-3.5 h-3.5" /></button>
                  </>
                )}
              </div>
            </div>
            {isOpen(s.id) && (
              s.items.length === 0 ? <div className="px-4 py-5 text-xs text-orbit-subtle">No dataset yet — move datasets here, or give this domain to a source (Data Sources) so its loads land here.</div> : (
                <div className="grid lg:grid-cols-3 divide-y lg:divide-y-0 lg:divide-x divide-orbit-border">
                  {LAYERS.map((l) => {
                    const col = s.items.filter((i) => i.layer === l);
                    return (
                      <div key={l} className="p-3 space-y-2 min-w-0">
                        <div className="flex items-center justify-between orbit-label">
                          <span className={LAYER_TEXT[l]}>{l}</span>
                          {l !== "gold" && col.length > 0 && <ArrowRight className="w-3 h-3 text-orbit-subtle hidden lg:block" />}
                        </div>
                        {col.length === 0 ? <div className="text-[11px] text-orbit-subtle italic">—</div> : col.map((d) => (
                          <DatasetTile key={d.id} d={d} selectable={manage} selected={selected.has(d.id)} onSelect={() => toggle(d.id)} known={names} />
                        ))}
                      </div>
                    );
                  })}
                </div>
              )
            )}
          </Card>
        );
      })}
      {editing && <DomainEditor domain={editing === "new" ? null : editing} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); mutate(); }} />}
      <ConfirmModal open={!!removing} onClose={() => setRemoving(null)} danger confirmLabel="Delete" title={`Delete the domain ${removing?.name ?? ""}?`}
        message="Its datasets are kept: they simply go back to “No domain”."
        onConfirm={async () => {
          try {
            await api(`/domains/${removing!.id}`, { method: "DELETE" });
            notify("Domain deleted");
            mutate();
          } catch (e) {
            notify(e instanceof ApiError ? e.message : String(e), "error");
          }
          setRemoving(null);
        }} />
      {organizing && <OrganizeModal onClose={() => setOrganizing(false)} onDone={() => { setOrganizing(false); mutate(); }} />}
    </div>
  );
}

function DatasetTile({ d, selectable, selected, onSelect, known }: { d: CatalogItem; selectable: boolean; selected: boolean; onSelect: () => void; known: Record<string, string> }) {
  return (
    <div className={cn("group relative rounded-lg border bg-orbit-bg/60 hover:bg-orbit-cardHover transition", selected ? "border-orbit-purple" : "border-orbit-border hover:border-orbit-purple/40")}>
      {selectable && (
        <input type="checkbox" checked={selected} onChange={onSelect} aria-label={`Select ${d.qualified_name}`}
          className={cn("absolute top-2.5 right-2.5", selected ? "" : "opacity-0 group-hover:opacity-100")} />
      )}
      <Link href={`/datasets/${d.id}`} className="block p-2.5 pr-7">
        <div className="flex items-center gap-1.5 min-w-0">
          <span className="font-mono text-[12px] text-orbit-text truncate">{d.name}</span>
          {d.model_role && <Badge tone={ROLE_TONE[d.model_role as keyof typeof ROLE_TONE] ?? "gray"} className="text-[9px] py-0">{d.model_role}</Badge>}
        </div>
        <div className="flex items-center gap-2.5 mt-1 text-[10px] text-orbit-subtle">
          <span>{compact(d.row_count)} rows</span>
          <span>{d.columns} cols</span>
          {d.quality_score !== null && <span className={scoreTone(d.quality_score)}>Q {d.quality_score}</span>}
          <span className="ml-auto">{ago(d.last_updated_at)}</span>
        </div>
      </Link>
      {d.built_from.length > 0 && (
        <div className="px-2.5 pb-2 -mt-1 text-[10px] text-orbit-subtle truncate">
          from {d.built_from.slice(0, 3).map((n, i) => (
            <React.Fragment key={n}>{i > 0 && ", "}{known[n] ? <Link href={`/datasets/${known[n]}`} className="text-orbit-muted hover:text-orbit-text">{n}</Link> : n}</React.Fragment>
          ))}{d.built_from.length > 3 ? ` +${d.built_from.length - 3}` : ""}
        </div>
      )}
    </div>
  );
}

function DomainEditor({ domain, onClose, onSaved }: { domain: DomainStat | null; onClose: () => void; onSaved: () => void }) {
  const notify = useToast();
  const [name, setName] = useState(domain?.name ?? "");
  const [description, setDescription] = useState(domain?.description ?? "");
  const [color, setColor] = useState(domain?.color ?? "");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const save = async () => {
    setBusy(true);
    try {
      const body = { name, description, ...(color ? { color } : {}) };
      await api(domain ? `/domains/${domain.id}` : "/domains", { method: domain ? "PATCH" : "POST", body });
      notify(domain ? "Domain updated" : "Domain created");
      onSaved();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal open onClose={onClose} title={domain ? "Edit the domain" : "New domain"} subtitle="A business group: its Bronze, Silver and Gold datasets are shown together."
      footer={<><Button variant="ghost" onClick={onClose}>Cancel</Button><Button variant="primary" loading={busy} disabled={!name.trim()} onClick={save}>Save</Button></>}>
      {err && <InlineAlert tone="red">{err}</InlineAlert>}
      <Field label="Name"><input className="orbit-input" value={name} autoFocus placeholder="e.g. Shop sales" onChange={(e) => setName(e.target.value)} /></Field>
      <Field label="Description"><textarea rows={3} className="orbit-input" value={description} onChange={(e) => setDescription(e.target.value)} /></Field>
      <Field label="Colour">
        <div className="flex gap-2">
          {Object.entries(DOMAIN_COLORS).map(([k, v]) => (
            <button key={k} type="button" onClick={() => setColor(k)} aria-label={k} title={k}
              className={cn("w-6 h-6 rounded-full border-2 transition", color === k ? "border-orbit-text scale-110" : "border-transparent")} style={{ background: v }} />
          ))}
        </div>
      </Field>
    </Modal>
  );
}

function OrganizeModal({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const notify = useToast();
  const [plan, setPlan] = useState<Plan | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<Plan>("/domains/organize", { method: "POST", body: { apply: false } }).then(setPlan).catch((e) => setErr(e instanceof ApiError ? e.message : String(e)));
  }, []);
  const apply = async () => {
    setBusy(true);
    try {
      await api("/domains/organize", { method: "POST", body: { apply: true } });
      notify("Datasets organised");
      onDone();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
      setBusy(false);
    }
  };
  const byDomain = (plan?.existing ?? []).reduce<Record<string, string[]>>((acc, m) => ({ ...acc, [m.domain]: [...(acc[m.domain] ?? []), m.qualified_name] }), {});
  const nothing = plan && !plan.existing.length && !plan.new.length;
  return (
    <Modal open onClose={onClose} width="max-w-2xl" title="Organize automatically"
      subtitle="Datasets without a domain are grouped by their lineage (built from / used by) and their star-schema links. Nothing changes until you apply."
      footer={<><Button variant="ghost" onClick={onClose}>Cancel</Button><Button variant="primary" loading={busy} disabled={!plan || !!nothing} onClick={apply}>Apply</Button></>}>
      {err && <InlineAlert tone="red">{err}</InlineAlert>}
      {!plan && !err ? <LoadingState /> : nothing ? <EmptyState icon={FolderTree} title="Everything already has a domain" /> : plan && (
        <div className="space-y-4">
          {Object.keys(byDomain).length > 0 && (
            <div className="space-y-2">
              <div className="orbit-label">Added to existing domains</div>
              {Object.entries(byDomain).map(([d, list]) => <PlanGroup key={d} name={d} datasets={list} />)}
            </div>
          )}
          {plan.new.length > 0 && (
            <div className="space-y-2">
              <div className="orbit-label">New domains</div>
              {plan.new.map((g) => <PlanGroup key={g.name} name={g.name} datasets={g.datasets} isNew />)}
              <p className="text-[11px] text-orbit-subtle">You can rename them afterwards.</p>
            </div>
          )}
        </div>
      )}
    </Modal>
  );
}

function PlanGroup({ name, datasets, isNew }: { name: string; datasets: string[]; isNew?: boolean }) {
  return (
    <div className="p-3 rounded-lg bg-orbit-bg border border-orbit-border">
      <div className="flex items-center gap-2 text-xs font-semibold text-orbit-text">{name}{isNew && <Badge tone="green" className="text-[9px]">new</Badge>}<span className="ml-auto text-orbit-subtle font-normal">{datasets.length}</span></div>
      <div className="flex flex-wrap gap-1 mt-1.5">{datasets.map((d) => <span key={d} className="px-1.5 py-0.5 rounded bg-orbit-card border border-orbit-border font-mono text-[10px] text-orbit-muted">{d}</span>)}</div>
    </div>
  );
}

/** Domain of one dataset: a coloured label, and a selector for engineers and administrators. */
export function DomainPicker({ datasetId, domainId, onChanged }: { datasetId: string; domainId: string | null | undefined; onChanged: () => void }) {
  const { can } = useAuth();
  const notify = useToast();
  const { data: domains, mutate } = useSWR<DomainStat[]>("/domains");
  const current = domains?.find((d) => d.id === domainId);
  const color = current ? DOMAIN_COLORS[current.color] ?? DOMAIN_COLORS.purple : "#64748B";
  if (!can("domains.manage")) {
    return <span className="inline-flex items-center gap-1.5 text-[11px] text-orbit-muted"><span className="w-2 h-2 rounded-full" style={{ background: color }} />{current?.name ?? "No domain"}</span>;
  }
  const change = async (value: string) => {
    try {
      await api("/domains/assign", { method: "POST", body: { dataset_ids: [datasetId], domain_id: value || null } });
      notify(value ? `Moved to ${domains?.find((d) => d.id === value)?.name}` : "Removed from its domain");
      mutate();
      onChanged();
    } catch (e) {
      notify(e instanceof ApiError ? e.message : String(e), "error");
    }
  };
  return (
    <label className="inline-flex items-center gap-1.5 text-[11px] text-orbit-muted" title="Data domain">
      <span className="w-2 h-2 rounded-full" style={{ background: color }} />
      <select className="bg-transparent text-orbit-text focus:outline-none cursor-pointer" value={domainId ?? ""} onChange={(e) => change(e.target.value)} aria-label="Data domain">
        <option value="">No domain</option>
        {domains?.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
      </select>
    </label>
  );
}

/** Domain of a source: every Bronze dataset it loads lands in this domain (and the existing ones without a domain move there). */
export function SourceDomainPicker({ sourceId, domainId, onChanged }: { sourceId: string; domainId: string | null | undefined; onChanged: () => void }) {
  const { can } = useAuth();
  const notify = useToast();
  const { data: domains } = useSWR<DomainStat[]>("/domains");
  const current = domains?.find((d) => d.id === domainId);
  const color = current ? DOMAIN_COLORS[current.color] ?? DOMAIN_COLORS.purple : "#64748B";
  const change = async (value: string) => {
    try {
      const r = await api<{ datasets: string[] }>(`/domains/sources/${sourceId}`, { method: "PUT", body: { domain_id: value || null } });
      notify(value ? `Its loads now land in ${domains?.find((d) => d.id === value)?.name}${r.datasets.length ? ` (${r.datasets.length} dataset(s) moved)` : ""}` : "No domain for this source");
      onChanged();
    } catch (e) {
      notify(e instanceof ApiError ? e.message : String(e), "error");
    }
  };
  return (
    <span className="inline-flex items-center gap-1.5 text-[11px] text-orbit-muted" title="Domain given to the Bronze datasets loaded from this source">
      <span className="w-2 h-2 rounded-full" style={{ background: color }} />domain:
      {can("domains.manage") ? (
        <select className="bg-transparent text-orbit-text focus:outline-none cursor-pointer" value={domainId ?? ""} onChange={(e) => change(e.target.value)} aria-label="Domain of the source">
          <option value="">none</option>
          {domains?.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </select>
      ) : <span className="text-orbit-text">{current?.name ?? "none"}</span>}
    </span>
  );
}
