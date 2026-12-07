"use client";

import { Check, Clock, Database, Globe, KeyRound, Radio } from "lucide-react";
import React from "react";
import { Badge, Field, cn } from "@/components/ui";
import { dateTime } from "@/lib/format";
import type { ColumnSchema, ConnectorField, ProfileColumn } from "@/lib/types";

const CONNECTOR_ICON: Record<string, React.ComponentType<{ className?: string }>> = {
  postgres: Database, mysql: Database, rest_api: Globe, kafka: Radio,
};
export const CONNECTOR_LABEL: Record<string, string> = {
  postgres: "PostgreSQL", mysql: "MySQL", rest_api: "REST API", kafka: "Apache Kafka",
};
export const MODE_LABEL: Record<string, string> = {
  full: "Full load", incremental: "Incremental", scheduled: "Scheduled full load", streaming: "Streaming",
};

export function ConnectorIcon({ type, className }: { type: string; className?: string }) {
  const Icon = CONNECTOR_ICON[type] || Database;
  return (
    <div className={cn("w-8 h-8 rounded-lg bg-orbit-bg border border-orbit-border text-orbit-cyan flex items-center justify-center shrink-0", className)}>
      <Icon className="w-4 h-4" />
    </div>
  );
}

/** A field is shown only when its `show_if` condition holds (e.g. the token only for bearer authentication). */
export function fieldVisible(field: ConnectorField, config: Record<string, unknown>, fields: ConnectorField[]): boolean {
  if (!field.show_if) return true;
  const dep = fields.find((f) => f.name === field.show_if!.field);
  const value = config[field.show_if.field] ?? dep?.default;
  return field.show_if.values.includes(String(value ?? ""));
}

/** Connection form generated from the connector's field list. */
export function ConfigForm({ fields, config, onChange, errors, hasSecret }: {
  fields: ConnectorField[]; config: Record<string, unknown>; onChange: (c: Record<string, unknown>) => void;
  errors: Record<string, string>; hasSecret?: boolean;
}) {
  const set = (name: string, value: unknown) => onChange({ ...config, [name]: value });
  return (
    <div className="grid sm:grid-cols-2 gap-3">
      {fields.filter((f) => fieldVisible(f, config, fields)).map((f) => (
        <Field key={f.name} label={f.label + (f.required ? "" : " (optional)")} error={errors[f.name]} hint={f.help || undefined}
          className={f.type === "textarea" ? "sm:col-span-2" : undefined}>
          {f.options ? (
            <select className="orbit-input" value={String(config[f.name] ?? f.default ?? "")} onChange={(e) => set(f.name, e.target.value)}>
              {!f.default && <option value="">Select…</option>}
              {f.options.map((o) => <option key={o}>{o}</option>)}
            </select>
          ) : f.type === "textarea" ? (
            <textarea rows={3} className="orbit-input font-mono" value={String(config[f.name] ?? "")} placeholder={f.placeholder || undefined}
              onChange={(e) => set(f.name, e.target.value)} />
          ) : f.type === "boolean" ? (
            <select className="orbit-input" value={String(config[f.name] ?? f.default ?? false)} onChange={(e) => set(f.name, e.target.value === "true")}>
              <option value="true">Yes</option><option value="false">No</option>
            </select>
          ) : (
            <input className="orbit-input" type={f.secret ? "password" : f.type === "number" ? "number" : "text"}
              autoComplete={f.secret ? "new-password" : "off"}
              placeholder={f.secret && hasSecret ? "•••••••• (unchanged)" : f.placeholder || undefined}
              value={String(config[f.name] ?? "")}
              onChange={(e) => set(f.name, f.type === "number" ? (e.target.value === "" ? "" : Number(e.target.value)) : e.target.value)} />
          )}
        </Field>
      ))}
    </div>
  );
}

export function TestResult({ ok, message, at }: { ok: boolean | null | undefined; message?: string | null; at?: string | null }) {
  if (ok === null || ok === undefined) return <div className="text-xs text-orbit-subtle">Not tested yet.</div>;
  return (
    <div className={cn("p-3 rounded-lg border text-xs flex items-start gap-2", ok ? "bg-orbit-green/10 border-orbit-green/30" : "bg-orbit-red/10 border-orbit-red/30")}>
      {ok ? <Check className="w-4 h-4 text-orbit-green shrink-0" /> : <span className="text-orbit-redLight font-bold shrink-0">✕</span>}
      <div className="min-w-0">
        <div className="text-orbit-text font-medium">{ok ? "Connection test passed" : "Connection test failed"}</div>
        <div className="text-orbit-muted mt-0.5 break-words">{message}</div>
        {at && <div className="text-orbit-subtle text-[10px] mt-1">{dateTime(at)}</div>}
      </div>
    </div>
  );
}

/** Schema of a discovered table / endpoint / topic, with keys, watermark candidates and a light profile. */
export function ObjectSchemaTable({ schema, profile, primaryKey = [], timestampColumns = [] }: {
  schema: ColumnSchema[]; profile?: ProfileColumn[]; primaryKey?: string[]; timestampColumns?: string[];
}) {
  const prof = Object.fromEntries((profile || []).map((p) => [p.name, p]));
  return (
    <div className="overflow-x-auto rounded-lg border border-orbit-border">
      <table className="orbit-table w-full">
        <thead className="bg-orbit-panel">
          <tr><th>Column</th><th>Type</th><th>Key / nullable</th><th>Distinct</th><th>Null %</th><th>Min → max</th></tr>
        </thead>
        <tbody>
          {schema.map((c) => {
            const p = prof[c.name];
            return (
              <tr key={c.name}>
                <td className="font-mono text-orbit-text">{c.name}</td>
                <td>
                  <span className="font-mono text-orbit-cyan">{c.type}</span>
                  {c.source_type && <span className="ml-1.5 text-[10px] font-mono text-orbit-subtle">{c.source_type}</span>}
                </td>
                <td className="space-x-1 whitespace-nowrap">
                  {primaryKey.includes(c.name) && <Badge tone="purple" className="text-[10px] px-1.5"><KeyRound className="w-3 h-3" />{c.primary_key ? "PK" : "likely PK"}</Badge>}
                  {timestampColumns.includes(c.name) && <Badge tone="cyan" className="text-[10px] px-1.5"><Clock className="w-3 h-3" />watermark candidate</Badge>}
                  <span className={cn("text-[10px] font-mono", c.nullable === false ? "text-orbit-green" : "text-orbit-subtle")}>{c.nullable === false ? "NOT NULL" : "NULLABLE"}</span>
                </td>
                <td className="font-mono text-orbit-muted">{p?.distinct?.toLocaleString() ?? "—"}</td>
                <td className={cn("font-mono", (p?.null_pct ?? 0) > 20 ? "text-orbit-amber" : "text-orbit-muted")}>{p?.null_pct != null ? `${p.null_pct.toFixed(1)}%` : "—"}</td>
                <td className="font-mono text-orbit-muted max-w-[260px] truncate" title={p ? `${p.min} → ${p.max}` : undefined}>
                  {p ? `${String(p.min ?? "—").slice(0, 19)} → ${String(p.max ?? "—").slice(0, 19)}` : "—"}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function jobSchedule(j: { mode: string; schedule_interval_minutes?: number | null; config?: { batch_interval_seconds?: number } }): string {
  if (j.mode === "streaming") return `batches every ${j.config?.batch_interval_seconds ?? 30} s`;
  if (j.schedule_interval_minutes) return `every ${j.schedule_interval_minutes} min`;
  return "on demand";
}
