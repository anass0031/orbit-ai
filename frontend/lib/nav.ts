import {
  Activity, Bell, ChartNoAxesCombined, BookOpen, Boxes, Warehouse, BrainCircuit, Cable, CalendarClock, Database, DownloadCloud, GitBranch, LayoutDashboard, LayoutGrid, Mail, Radio,
  ShieldCheck, Sparkles, Terminal, Upload, Users,
} from "lucide-react";
import type React from "react";

export type NavGroup = "overview" | "ingestion" | "lakehouse" | "pipelines" | "analytics" | "ai" | "admin";

// Sidebar sections, in display order. A section whose pages are all hidden by the role is not shown.
export const NAV_GROUPS: { id: NavGroup; label: string }[] = [
  { id: "overview", label: "Overview" },
  { id: "ingestion", label: "Ingestion" },
  { id: "lakehouse", label: "Lakehouse & Modeling" },
  { id: "pipelines", label: "Pipelines & Quality" },
  { id: "analytics", label: "Analytics" },
  { id: "ai", label: "AI & Machine Learning" },
  { id: "admin", label: "Administration" },
];

export interface NavItem {
  group: NavGroup;
  href: string;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  title: string;
  subtitle: string;
  permission?: string; // hidden from the menu, and the page is blocked, when the role lacks it
}

export const NAV: NavItem[] = [
  { group: "overview", href: "/dashboard", label: "Dashboard", icon: LayoutGrid, title: "Dashboard", subtitle: "Sources, ingestion, streaming, lakehouse, pipelines, data quality and analytics at a glance." },
  { group: "overview", href: "/notifications", label: "Notifications", icon: Bell, title: "Notifications", subtitle: "Pipeline failures, retries, warnings, SLA alerts and AI summaries sent to you." },
  { group: "ingestion", href: "/sources", label: "Data Sources", icon: Cable, permission: "sources.read", title: "Data Sources", subtitle: "PostgreSQL, MySQL, REST API and Kafka sources: connection, test, schema discovery." },
  { group: "ingestion", href: "/ingestion", label: "Ingestion Jobs", icon: DownloadCloud, permission: "ingestion.read", title: "Ingestion Jobs", subtitle: "Full, incremental, scheduled and streaming loads into Bronze, with their run history." },
  { group: "ingestion", href: "/streaming", label: "Kafka Streaming", icon: Radio, permission: "streaming.read", title: "Kafka Streaming", subtitle: "Topics, throughput, consumer lag and streaming jobs." },
  { group: "ingestion", href: "/imports", label: "File Import", icon: Upload, permission: "imports.read", title: "File Import", subtitle: "Upload CSV, Excel, JSON, XML, YAML or Parquet files, review the discovered schema, load them into Bronze." },
  { group: "lakehouse", href: "/datasets", label: "Lakehouse Catalog", icon: Database, permission: "datasets.read", title: "Lakehouse Catalog", subtitle: "Bronze, Silver and Gold datasets grouped by business domain, stored as versioned Parquet files in MinIO." },
  { group: "lakehouse", href: "/gold-models", label: "Gold Models", icon: Boxes, permission: "datasets.read", title: "Gold Models", subtitle: "Analyse Silver, review the proposed star and snowflake schemas, and generate the Gold layer." },
  { group: "lakehouse", href: "/warehouse", label: "Warehouse", icon: Warehouse, permission: "pipelines.read", title: "PostgreSQL Warehouse", subtitle: "Publications of the Gold star schema, with their checks against Gold." },
  { group: "lakehouse", href: "/glossary", label: "Glossary", icon: BookOpen, permission: "glossary.read", title: "Business Glossary", subtitle: "Shared definitions of business terms, linked to datasets and columns — also used by the AI analyst." },
  { group: "pipelines", href: "/pipelines", label: "ETL Pipelines", icon: GitBranch, permission: "pipelines.read", title: "ETL Pipelines", subtitle: "Visual pipelines executed by DuckDB, from any source to any destination, scheduled and automated." },
  { group: "pipelines", href: "/runs", label: "Pipeline Runs", icon: Activity, permission: "runs.read", title: "Pipeline Runs", subtitle: "Every pipeline run: status, steps, logs, retry and cancel." },
  { group: "pipelines", href: "/calendar", label: "Run Calendar", icon: CalendarClock, permission: "pipelines.read", title: "Run Calendar", subtitle: "Pipeline runs of the week and the runs planned by the schedules (UTC)." },
  { group: "pipelines", href: "/quality", label: "Data Quality", icon: ShieldCheck, permission: "quality.read", title: "Data Quality", subtitle: "Rules, scores and anomalies across the lakehouse." },
  { group: "analytics", href: "/explore", label: "BI Explorer", icon: ChartNoAxesCombined, permission: "sql.run", title: "BI Explorer", subtitle: "Drag dimensions, measures and filters onto a Gold table: bars, lines, stacked, pie, heatmap, pivot — no SQL to write." },
  { group: "analytics", href: "/sql", label: "SQL Studio", icon: Terminal, permission: "sql.run", title: "SQL Studio", subtitle: "Read-only SQL over the datasets your role can read: results, charts, history, saved queries, CSV export." },
  { group: "analytics", href: "/dashboards", label: "Dashboards", icon: LayoutDashboard, permission: "dashboards.read", title: "Dashboards", subtitle: "Dashboards built by analysts from saved queries and SQL: KPIs, charts and tables, with filters." },
  { group: "analytics", href: "/reports", label: "Reports & Alerts", icon: Mail, permission: "reports.write", title: "Reports & Alerts", subtitle: "E-mail a query or a dashboard on a schedule, and get alerted when a number crosses a threshold." },
  { group: "ai", href: "/ai-analyst", label: "AI Analyst", icon: Sparkles, permission: "ai.use", title: "AI Analyst", subtitle: "Questions in plain language, answered with read-only SQL by a local Ollama model — every number is checked." },
  { group: "ai", href: "/ml", label: "ML Training", icon: BrainCircuit, permission: "ml.read", title: "Machine Learning", subtitle: "Classification and regression experiments, comparison with a naive baseline, and the model registry." },
  { group: "admin", href: "/admin", label: "Users & Audit", icon: Users, permission: "users.manage", title: "Administration", subtitle: "Users, roles and the audit trail." },
];

export function navFor(pathname: string): NavItem | undefined {
  return NAV.find((i) => pathname === i.href || pathname.startsWith(i.href + "/"));
}

export const ROLE_OPTIONS = [
  { value: "admin", label: "Administrator" },
  { value: "data_engineer", label: "Data Engineer" },
  { value: "analyst", label: "Analyst" },
] as const;
