"use client";

import {
  AlertTriangle, ArrowUp, Bookmark, Bot, CheckCircle2, ChevronDown, Code2, Database, Download, LayoutDashboard, MessageSquarePlus,
  ShieldCheck, Sparkles, ThumbsDown, ThumbsUp, Trash2, User,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import React, { useEffect, useRef, useState } from "react";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import useSWR from "swr";
import { Legend, SERIES } from "@/components/charts";
import { downloadCsv } from "@/components/WidgetChart";
import { AddToDashboard } from "@/components/dashboards";
import { Badge, Button, ConfirmModal, DataTable, EmptyState, InlineAlert, LoadingState, cn } from "@/components/ui";
import { api } from "@/lib/api";
import type { AiConversationItem, AiMessage, AiPayload, AiStats, AiStatus } from "@/lib/types";
import { ago, compact, dateTime } from "@/lib/format";
import { useToast } from "@/lib/toast";

const EXAMPLES = [
  "Which region has the highest total revenue?",
  "How many orders per customer segment, and what is the average amount?",
  "How did revenue change between the last two months?",
];

export default function AiAnalystPage() {
  const notify = useToast();
  const { data: status } = useSWR<AiStatus>("/ai/status", { refreshInterval: 30000 });
  const { data: stats, mutate: mutateStats } = useSWR<AiStats>("/ai/stats", { refreshInterval: 60000 });
  const { data: convs, mutate: mutateConvs } = useSWR<AiConversationItem[]>("/ai/conversations");
  const [convId, setConvId] = useState<string | null>(null);
  const { data: conv, mutate: mutateConv } = useSWR<{ id: string; title: string; messages: AiMessage[] }>(convId ? `/ai/conversations/${convId}` : null);
  const [pending, setPending] = useState<string | null>(null);
  const [question, setQuestion] = useState("");
  const [started, setStarted] = useState(0);
  const [, tick] = useState(0);
  const [confirm, setConfirm] = useState<AiConversationItem | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const ready = status?.reachable && status.model_available;

  useEffect(() => { bottom.current?.scrollIntoView({ behavior: "smooth" }); }, [conv?.messages.length, pending]);
  useEffect(() => {
    if (!pending) return;
    const t = setInterval(() => tick((x) => x + 1), 1000);
    return () => clearInterval(t);
  }, [pending]);

  const ask = async (q: string) => {
    const text = q.trim();
    if (!text || pending) return;
    setPending(text);
    setStarted(Date.now());
    setQuestion("");
    try {
      const r = await api<{ conversation_id: string; message: AiMessage }>("/ai/ask", { method: "POST", body: { question: text, conversation_id: convId } });
      setConvId(r.conversation_id);
      await mutateConv();
      mutateConvs();
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "error");
      setQuestion(text);
    } finally {
      setPending(null);
    }
  };
  const remove = async () => {
    if (!confirm) return;
    await api(`/ai/conversations/${confirm.id}`, { method: "DELETE" }).catch(() => undefined);
    if (confirm.id === convId) setConvId(null);
    setConfirm(null);
    mutateConvs();
  };
  const elapsed = pending ? Math.floor((Date.now() - started) / 1000) : 0;
  const step = elapsed < 3 ? "Finding relevant datasets" : elapsed < 25 ? "Planning a read-only query" : elapsed < 35 ? "Running the query" : "Explaining the result";

  return (
    <div className="flex h-[calc(100vh-79px)] overflow-hidden">
      <aside className="w-72 shrink-0 bg-orbit-panel border-r border-orbit-border flex flex-col">
        <div className="p-3">
          <Button variant="primary" icon={MessageSquarePlus} className="w-full" onClick={() => setConvId(null)}>New conversation</Button>
        </div>
        <div className="flex-1 overflow-y-auto px-2 space-y-0.5">
          {(convs ?? []).map((c) => (
            <div key={c.id} onClick={() => setConvId(c.id)} className={cn("group px-3 py-2 rounded-lg cursor-pointer text-xs flex items-center gap-2",
              c.id === convId ? "bg-orbit-purple/15 text-orbit-text" : "text-orbit-nav hover:bg-orbit-overlay/5")}>
              <div className="min-w-0 flex-1"><div className="truncate">{c.title}</div><div className="text-[10px] text-orbit-subtle">{ago(c.updated_at)}</div></div>
              <button onClick={(e) => { e.stopPropagation(); setConfirm(c); }} className="opacity-0 group-hover:opacity-100 text-orbit-muted hover:text-orbit-redLight" aria-label="Delete conversation"><Trash2 className="w-3.5 h-3.5" /></button>
            </div>
          ))}
          {convs?.length === 0 && <div className="px-3 py-2 text-[11px] text-orbit-subtle">Your conversations are private to you.</div>}
        </div>
        <div className="m-3 p-3 rounded-xl bg-orbit-card border border-orbit-border text-[11px] space-y-1.5">
          <div className="flex items-center justify-between"><span className="orbit-label">Local model</span>
            {!status ? <Badge>…</Badge> : ready ? <Badge tone="green" dot>Ready</Badge> : <Badge tone="red" dot>Unavailable</Badge>}</div>
          <div className="font-mono text-orbit-text">{status?.model ?? "—"}</div>
          <div className="text-orbit-muted">Ollama at {status?.url ?? "—"} · runs on this machine, no external API</div>
          <div className="text-orbit-muted">{status ? `${status.readable_datasets} dataset(s) readable by your role` : ""}</div>
        </div>
        {stats && stats.answers > 0 && (
          <div className="mx-3 mb-3 p-3 rounded-xl bg-orbit-card border border-orbit-border text-[11px] space-y-1">
            <div className="orbit-label">Reliability · {stats.days} days</div>
            <div className="flex justify-between"><span className="text-orbit-muted">answers</span><span className="text-orbit-text">{stats.answers}</span></div>
            <div className="flex justify-between"><span className="text-orbit-muted">all numbers verified</span><span className="text-orbit-green">{stats.verified_share ?? "—"}%</span></div>
            <div className="flex justify-between"><span className="text-orbit-muted">feedback</span><span className="text-orbit-text">👍 {stats.feedback.up} · 👎 {stats.feedback.down}</span></div>
            {stats.avg_seconds != null && <div className="flex justify-between"><span className="text-orbit-muted">average time</span><span className="text-orbit-text">{stats.avg_seconds} s</span></div>}
          </div>
        )}
      </aside>

      <section className="flex-1 min-w-0 flex flex-col">
        <div className="flex-1 overflow-y-auto">
          <div className="max-w-4xl mx-auto p-6 space-y-5">
            {status && !ready && <InlineAlert tone="red"><b>AI Analyst unavailable.</b> {status.error}</InlineAlert>}
            {!convId && !pending ? (
              <div className="pt-10 text-center space-y-5">
                <div className="w-12 h-12 mx-auto rounded-2xl bg-orbit-purple/20 text-orbit-purpleLight flex items-center justify-center"><Sparkles className="w-6 h-6" /></div>
                <div>
                  <h2 className="text-lg font-bold text-orbit-text">Ask a question about your data</h2>
                  <p className="text-xs text-orbit-muted mt-1 max-w-xl mx-auto">The analyst writes one read-only SQL query over the datasets your role can read, runs it with
                    the same limits as SQL Studio, and explains the result. Every number in the explanation is checked against the query result.</p>
                </div>
                <div className="flex flex-col items-center gap-2">
                  {EXAMPLES.map((q) => <button key={q} disabled={!ready} onClick={() => ask(q)} className="px-4 py-2 rounded-xl bg-orbit-card border border-orbit-border text-xs text-orbit-text hover:border-orbit-purple/50 hover:text-orbit-text disabled:opacity-50">{q}</button>)}
                </div>
              </div>
            ) : !conv && convId ? <LoadingState /> : (
              conv?.messages.map((m, i) => (m.role === "user" ? <UserBubble key={m.id} text={m.content} />
                : <AnswerCard key={m.id} m={m} question={conv.messages[i - 1]?.content || ""} last={i === conv.messages.length - 1 && !pending}
                    onAsk={ask} onChanged={() => { mutateConv(); mutateStats(); }} />))
            )}
            {pending && (
              <>
                <UserBubble text={pending} />
                <div className="flex gap-3">
                  <Avatar bot />
                  <div className="flex-1 p-4 rounded-xl bg-orbit-card border border-orbit-border text-xs text-orbit-muted flex items-center gap-2">
                    <span className="w-2 h-2 rounded-full bg-orbit-purple animate-pulse" />{step}… <span className="text-orbit-subtle">{elapsed}s · a local model can need 1–4 min</span>
                  </div>
                </div>
              </>
            )}
            <div ref={bottom} />
          </div>
        </div>
        <form onSubmit={(e) => { e.preventDefault(); ask(question); }} className="border-t border-orbit-border bg-orbit-panel p-4">
          <div className="max-w-4xl mx-auto flex items-end gap-2">
            <textarea value={question} onChange={(e) => setQuestion(e.target.value)} disabled={!ready || !!pending} rows={2} maxLength={1000}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(question); } }}
              placeholder={ready ? "Ask about revenue, orders, quality… (Enter to send, Shift+Enter for a new line)" : "The local model is not available"}
              className="orbit-input flex-1 resize-none" aria-label="Question" />
            <Button type="submit" variant="primary" icon={ArrowUp} disabled={!ready || !question.trim() || !!pending} loading={!!pending}>Ask</Button>
          </div>
          <div className="max-w-4xl mx-auto mt-1.5 text-[10px] text-orbit-subtle">Answers are AI-generated from query results. The analyst can only read data; it never changes datasets or pipelines.</div>
        </form>
      </section>
      <ConfirmModal open={!!confirm} onClose={() => setConfirm(null)} onConfirm={remove} danger confirmLabel="Delete" title="Delete conversation?"
        message={<>“{confirm?.title}” and its answers will be deleted.</>} />
    </div>
  );
}

function Avatar({ bot }: { bot?: boolean }) {
  return <div className={cn("w-8 h-8 rounded-lg flex items-center justify-center shrink-0", bot ? "bg-orbit-purple/20 text-orbit-purpleLight" : "bg-orbit-cyan/15 text-orbit-cyan")}>
    {bot ? <Bot className="w-4 h-4" /> : <User className="w-4 h-4" />}</div>;
}

function UserBubble({ text }: { text: string }) {
  return <div className="flex gap-3 justify-end"><div className="max-w-[80%] px-4 py-2.5 rounded-xl bg-orbit-purple/20 border border-orbit-purple/30 text-sm text-orbit-text whitespace-pre-wrap">{text}</div><Avatar /></div>;
}

function AnswerCard({ m, question, last, onAsk, onChanged }: { m: AiMessage; question: string; last: boolean; onAsk: (q: string) => void; onChanged: () => void }) {
  const p: AiPayload = m.payload || {};
  const router = useRouter();
  const notify = useToast();
  const [evidence, setEvidence] = useState(false);
  const [board, setBoard] = useState(false);
  const [comment, setComment] = useState<string | null>(null);
  const rate = async (rating: "up" | "down", text?: string) => {
    await api(`/ai/messages/${m.id}/feedback`, { method: "POST", body: { rating, comment: text || null } }).catch(() => undefined);
    setComment(null);
    notify(rating === "up" ? "Thanks — marked as helpful" : "Thanks — your feedback is recorded");
    onChanged();
  };
  const saveQuery = async () => {
    try {
      await api("/sql/saved", { method: "POST", body: { title: question.slice(0, 150) || "From AI Analyst", sql: p.sql } });
      notify("Saved in SQL Studio (shared queries)");
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "error");
    }
  };
  const g = p.grounding;
  const openInStudio = () => {
    try {
      const raw = window.localStorage.getItem("orbit_sql_tabs");
      const tabs = raw ? JSON.parse(raw) : [];
      tabs.push({ id: Math.random().toString(36).slice(2), title: "From AI Analyst", sql: p.sql });
      window.localStorage.setItem("orbit_sql_tabs", JSON.stringify(tabs));
    } catch { /* storage unavailable: SQL Studio still opens */ }
    router.push("/sql");
  };
  return (
    <div className="flex gap-3">
      <Avatar bot />
      <div className="flex-1 min-w-0 rounded-xl bg-orbit-card border border-orbit-border">
        <div className="px-4 pt-3 flex flex-wrap items-center gap-2 text-[10px]">
          <Badge tone="purple" className="text-[10px]"><Sparkles className="w-3 h-3" />AI-generated</Badge>
          <span className="text-orbit-subtle font-mono">{p.model}</span>
          {p.kind === "answer" && g && (g.status === "verified"
            ? <Badge tone="green" className="text-[10px]"><ShieldCheck className="w-3 h-3" />{g.verified}/{g.checked} numbers verified against the result</Badge>
            : g.status === "partial" ? <Badge tone="amber" className="text-[10px]"><AlertTriangle className="w-3 h-3" />{g.direction_conflicts?.length ? "direction error in the text" : `${g.unverified.length} unverified number(s)`}</Badge>
              : <Badge className="text-[10px]">no numbers to verify</Badge>)}
          {p.kind === "unanswerable" && <Badge tone="amber" className="text-[10px]">Not answerable from your data</Badge>}
          {p.kind === "error" && <Badge tone="red" className="text-[10px]">No valid query</Badge>}
          <span className="ml-auto text-orbit-subtle" title={dateTime(m.created_at)}>{ago(m.created_at)}</span>
        </div>
        <div className="px-4 py-3 text-sm text-orbit-text leading-relaxed whitespace-pre-wrap">{m.content}</div>
        {p.comparisons && p.comparisons.length > 0 && (
          <div className="mx-4 mb-3 p-2.5 rounded-lg bg-orbit-bg border border-orbit-cyan/30">
            <div className="text-[10px] uppercase tracking-wider text-orbit-cyan mb-1">Computed by ORBIT from the result — not AI-generated</div>
            {p.comparisons.slice(0, 8).map((c, i) => (
              <div key={i} className="text-[11px] font-mono text-orbit-text flex items-center gap-2">
                <span className={c.direction === "decrease" ? "text-orbit-redLight" : c.direction === "increase" ? "text-orbit-green" : "text-orbit-muted"}>
                  {c.direction === "decrease" ? "▼" : c.direction === "increase" ? "▲" : "="}</span>{c.text}
              </div>
            ))}
          </div>
        )}
        {p.findings && p.findings.length > 0 && (
          <ul className="px-4 pb-3 space-y-1">{p.findings.map((f, i) => <li key={i} className="text-xs text-orbit-text flex gap-2"><CheckCircle2 className="w-3.5 h-3.5 text-orbit-green shrink-0 mt-0.5" />{f}</li>)}</ul>
        )}
        {p.warnings && p.warnings.length > 0 && (
          <div className="mx-4 mb-3 space-y-1">{p.warnings.map((w, i) => <div key={i} className="text-[11px] text-orbit-muted">ⓘ {w}</div>)}</div>
        )}
        {p.caveats && p.caveats.length > 0 && (
          <div className="mx-4 mb-3 p-2.5 rounded-lg bg-orbit-amber/10 border border-orbit-amber/30 space-y-1">
            {p.caveats.map((c, i) => <div key={i} className="text-[11px] text-orbit-amber flex gap-1.5"><AlertTriangle className="w-3 h-3 shrink-0 mt-0.5" />{c}</div>)}
          </div>
        )}
        {p.chart && p.rows && p.rows.length > 1 && <div className="px-4 pb-3"><AnswerChart p={p} /></div>}
        {p.kind === "answer" && (
          <div className="px-4 pb-3 flex flex-wrap items-center gap-2">
            {p.sql && <Button size="sm" variant="ghost" icon={Bookmark} onClick={saveQuery}>Save as query</Button>}
            {p.sql && <Button size="sm" variant="ghost" icon={LayoutDashboard} onClick={() => setBoard(true)}>Add to dashboard</Button>}
            {p.rows && p.rows.length > 0 && p.columns && <Button size="sm" variant="ghost" icon={Download} onClick={() => downloadCsv(question.slice(0, 40) || "answer", p.columns!, p.rows!)}>Export CSV</Button>}
            <span className="ml-auto flex items-center gap-1 text-[11px] text-orbit-muted">
              {m.feedback ? <>you rated it {m.feedback.rating === "up" ? "👍" : "👎"}{m.feedback.comment ? ` — “${m.feedback.comment}”` : ""}</> : <>Helpful?
                <button onClick={() => rate("up")} className="p-1 hover:text-orbit-green" aria-label="Helpful"><ThumbsUp className="w-3.5 h-3.5" /></button>
                <button onClick={() => setComment("")} className="p-1 hover:text-orbit-redLight" aria-label="Not helpful"><ThumbsDown className="w-3.5 h-3.5" /></button></>}
            </span>
          </div>
        )}
        {comment !== null && (
          <div className="px-4 pb-3 flex gap-2">
            <input autoFocus className="orbit-input flex-1" placeholder="What was wrong? (optional)" value={comment} onChange={(e) => setComment(e.target.value)} />
            <Button size="sm" variant="primary" onClick={() => rate("down", comment)}>Send</Button>
          </div>
        )}
        {last && p.follow_ups && p.follow_ups.length > 0 && (
          <div className="px-4 pb-3 flex flex-wrap gap-1.5">
            {p.follow_ups.map((f) => <button key={f} onClick={() => onAsk(f)} className="px-2.5 py-1 rounded-full text-[11px] border border-orbit-purple/40 text-orbit-purpleLight hover:bg-orbit-purple/10">{f}</button>)}
          </div>
        )}
        {p.sql && <AddToDashboard open={board} onClose={() => setBoard(false)} sql={p.sql} title={question.slice(0, 80)}
          type={p.chart?.type === "line" ? "line" : "bar"} x={p.chart?.x ?? null} y={p.chart?.y ?? []} />}
        {p.rows && p.rows.length > 0 && p.columns && (
          <div className="px-4 pb-3">
            <DataTable columns={p.columns.map((c) => c.name)} rows={p.rows.slice(0, 50)} maxHeight="260px" />
            <div className="text-[10px] text-orbit-subtle mt-1">{p.row_count} row(s){p.truncated ? " (truncated)" : ""}{p.rows.length > 50 ? " · first 50 shown" : ""}</div>
          </div>
        )}
        {(p.sql || p.datasets?.length || p.interpretation) && (
          <div className="border-t border-orbit-border">
            <button onClick={() => setEvidence(!evidence)} className="w-full px-4 py-2 flex items-center gap-2 text-[11px] text-orbit-muted hover:text-orbit-text">
              <Code2 className="w-3.5 h-3.5" />Evidence: interpretation, query and datasets<ChevronDown className={cn("w-3.5 h-3.5 ml-auto transition-transform", evidence && "rotate-180")} />
            </button>
            {evidence && (
              <div className="px-4 pb-4 space-y-3 text-[11px]">
                {p.interpretation && <div><div className="orbit-label mb-1">Interpretation</div><div className="text-orbit-text">{p.interpretation}</div></div>}
                {p.premise_check && <div><div className="orbit-label mb-1">Premise check</div><div className="text-orbit-text">{p.premise_check}</div></div>}
                {p.plan && p.plan.length > 0 && <div><div className="orbit-label mb-1">Plan</div><ol className="list-decimal list-inside text-orbit-text space-y-0.5">{p.plan.map((s, i) => <li key={i}>{s}</li>)}</ol></div>}
                {p.sql_attempts?.map((a, i) => (
                  <div key={i}>
                    <div className="orbit-label mb-1 flex items-center gap-2">Query{p.sql_attempts!.length > 1 ? ` attempt ${i + 1}` : ""}
                      {a.error ? <Badge tone="red" className="text-[10px]">refused / failed</Badge> : <Badge tone="green" className="text-[10px]">executed (read-only, your permissions)</Badge>}</div>
                    <pre className="p-2.5 rounded-lg bg-orbit-bg border border-orbit-border font-mono text-orbit-text whitespace-pre-wrap break-words">{a.sql}</pre>
                    {a.error && <div className="text-orbit-redLight mt-1">{a.error}</div>}
                  </div>
                ))}
                {p.sql && p.kind === "answer" && <Button size="sm" icon={Code2} onClick={openInStudio}>Open in SQL Studio</Button>}
                {p.datasets && p.datasets.length > 0 && (
                  <div><div className="orbit-label mb-1">Datasets read</div>
                    <div className="space-y-1">{p.datasets.map((d) => (
                      <Link key={d.id} href={`/datasets/${d.id}`} className="flex items-center gap-2 px-2 py-1.5 rounded-md bg-orbit-bg border border-orbit-border hover:border-orbit-borderStrong">
                        <Database className="w-3.5 h-3.5 text-orbit-cyan" /><span className="font-mono text-orbit-text">{d.qualified_name} v{d.version}</span>
                        <span className="text-orbit-muted">updated {ago(d.last_updated_at)}</span>
                        {d.stale && <Badge tone="amber" className="text-[10px]">stale</Badge>}
                        {d.quality_score != null && <span className="ml-auto text-orbit-muted">quality {d.quality_score.toFixed(1)}</span>}
                      </Link>
                    ))}</div>
                  </div>
                )}
                {p.considered && p.considered.length > 0 && <div className="text-orbit-subtle">Datasets offered to the model: {p.considered.join(", ")}</div>}
                {p.glossary && p.glossary.length > 0 && <div className="text-orbit-subtle">Glossary terms applied: {p.glossary.join(", ")}</div>}
                {p.calls && <div className="text-orbit-subtle">Model calls: {p.calls.map((c) => `${c.step} ${(c.ms / 1000).toFixed(1)}s`).join(" · ")}</div>}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function AnswerChart({ p }: { p: AiPayload }) {
  const c = p.chart!;
  const cols = p.columns!.map((x) => x.name);
  const data = p.rows!.slice(0, 60).map((r) => Object.fromEntries(cols.map((n, i) => [n, n === c.x ? String(r[i]) : r[i]])));
  const Chart = c.type === "line" ? LineChart : BarChart;
  const axis = { stroke: "rgb(var(--orbit-subtle))", fontSize: 10, tickLine: false, axisLine: false } as const;
  if (!data.length) return <EmptyState title="Nothing to chart" />;
  return (
    <div>
      <ResponsiveContainer width="100%" height={200}>
        <Chart data={data} margin={{ top: 6, right: 6, left: 0, bottom: 0 }}>
          <CartesianGrid stroke="rgb(var(--orbit-border))" strokeDasharray="3 3" vertical={false} />
          <XAxis dataKey={c.x} {...axis} interval="preserveStartEnd" />
          <YAxis {...axis} width={56} tickFormatter={(v) => compact(v)} />
          <Tooltip cursor={{ fill: "rgb(var(--orbit-overlay) / 0.04)" }} contentStyle={{ background: "rgb(var(--orbit-card))", border: "1px solid rgb(var(--orbit-border))", borderRadius: 8, fontSize: 11 }}
            formatter={(v: number) => (typeof v === "number" ? v.toLocaleString() : v)} />
          {c.y.map((y, i) => c.type === "line"
            ? <Line key={y} dataKey={y} stroke={SERIES[i % SERIES.length]} strokeWidth={2} dot={false} isAnimationActive={false} />
            : <Bar key={y} dataKey={y} fill={SERIES[i % SERIES.length]} radius={[3, 3, 0, 0]} isAnimationActive={false} />)}
        </Chart>
      </ResponsiveContainer>
      {c.y.length > 1 && <Legend items={c.y.map((y, i) => ({ label: y, color: SERIES[i % SERIES.length] }))} />}
    </div>
  );
}
