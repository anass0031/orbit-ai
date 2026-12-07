"use client";
// Chart helpers shared by SQL Studio and the AI analyst: series are always named in a legend, never colour alone.
import React from "react";

export const SERIES = ["#795CFF", "#00D4FF", "#20C997", "#F59E0B", "#EF4444"];

export function Legend({ items }: { items: { label: string; color: string }[] }) {
  return (
    <div className="flex flex-wrap items-center gap-3 text-[11px] text-orbit-muted">
      {items.map((i) => (
        <span key={i.label} className="flex items-center gap-1.5"><span className="w-2.5 h-2.5 rounded-sm" style={{ background: i.color }} />{i.label}</span>
      ))}
    </div>
  );
}
