import { Activity, BookOpen, Boxes, Warehouse, Cable, CalendarClock, Database, DownloadCloud, GitBranch, LayoutGrid, Radio, ShieldCheck, Upload, Users } from "lucide-react";
import type React from "react";

export interface NavItem {
  href: string;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  title: string;
  subtitle: string;
  permission?: string; // hidden from the menu, and the page is blocked, when the role lacks it
}

export const NAV: NavItem[] = [
  { href: "/dashboard", label: "Dashboard", icon: LayoutGrid, title: "Dashboard", subtitle: "Sources, ingestion, streaming, lakehouse, pipelines and data quality at a glance." },
  { href: "/sources", label: "Data Sources", icon: Cable, permission: "sources.read", title: "Data Sources", subtitle: "PostgreSQL, MySQL, REST API and Kafka sources: connection, test, schema discovery." },
  { href: "/ingestion", label: "Ingestion Jobs", icon: DownloadCloud, permission: "ingestion.read", title: "Ingestion Jobs", subtitle: "Full, incremental, scheduled and streaming loads into Bronze, with their run history." },
  { href: "/streaming", label: "Kafka Streaming", icon: Radio, permission: "streaming.read", title: "Kafka Streaming", subtitle: "Topics, throughput, consumer lag and streaming jobs." },
  { href: "/imports", label: "File Import", icon: Upload, permission: "imports.read", title: "File Import", subtitle: "Upload CSV, Excel, JSON, XML, YAML or Parquet files, review the discovered schema, load them into Bronze." },
  { href: "/datasets", label: "Lakehouse Catalog", icon: Database, permission: "datasets.read", title: "Lakehouse Catalog", subtitle: "Bronze, Silver and Gold datasets stored as versioned Parquet files in MinIO." },
  { href: "/pipelines", label: "ETL Pipelines", icon: GitBranch, permission: "pipelines.read", title: "ETL Pipelines", subtitle: "Visual pipelines executed by DuckDB: Bronze → Silver → Gold." },
  { href: "/gold-models", label: "Gold Models", icon: Boxes, permission: "datasets.read", title: "Gold Models", subtitle: "Analyse Silver, review the proposed star and snowflake schemas, and generate the Gold layer." },
  { href: "/runs", label: "Pipeline Runs", icon: Activity, permission: "runs.read", title: "Pipeline Runs", subtitle: "Every pipeline run: status, steps, logs, retry and cancel." },
  { href: "/calendar", label: "Run Calendar", icon: CalendarClock, permission: "pipelines.read", title: "Run Calendar", subtitle: "Pipeline runs of the week and the runs planned by the schedules (UTC)." },
  { href: "/quality", label: "Data Quality", icon: ShieldCheck, permission: "quality.read", title: "Data Quality", subtitle: "Rules, scores and anomalies across the lakehouse." },
  { href: "/warehouse", label: "Warehouse", icon: Warehouse, permission: "pipelines.read", title: "PostgreSQL Warehouse", subtitle: "Publications of the Gold star schema, with their checks against Gold." },
  { href: "/glossary", label: "Glossary", icon: BookOpen, permission: "glossary.read", title: "Business Glossary", subtitle: "Shared definitions of business terms, linked to datasets and columns." },
  { href: "/admin", label: "Users & Audit", icon: Users, permission: "users.manage", title: "Administration", subtitle: "Users, roles and the audit trail." },
];

export function navFor(pathname: string): NavItem | undefined {
  return NAV.find((i) => pathname === i.href || pathname.startsWith(i.href + "/"));
}

export const ROLE_OPTIONS = [
  { value: "admin", label: "Administrator" },
  { value: "data_engineer", label: "Data Engineer" },
  { value: "analyst", label: "Analyst" },
] as const;
