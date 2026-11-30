"use client";

import { CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { StreamBucket } from "@/lib/types";

/** Produced / consumed messages per second (left axis) and consumer lag (right axis), per time bucket. */
export function StreamChart({ buckets, height = 240 }: { buckets: StreamBucket[]; height?: number }) {
  const rows = buckets.map((b) => ({
    ...b, t: new Date(b.start).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" }),
  }));
  return (
    <div style={{ height }}>
      <ResponsiveContainer width="100%" height="100%">
        <ComposedChart data={rows} margin={{ top: 8, right: 4, bottom: 0, left: -12 }}>
          <CartesianGrid stroke="#1E293B" vertical={false} />
          <XAxis dataKey="t" tick={{ fill: "#64748B", fontSize: 10 }} tickLine={false} axisLine={{ stroke: "#1E293B" }} minTickGap={24} />
          <YAxis yAxisId="rate" tick={{ fill: "#64748B", fontSize: 10 }} tickLine={false} axisLine={false} />
          <YAxis yAxisId="lag" orientation="right" allowDecimals={false} tick={{ fill: "#64748B", fontSize: 10 }} tickLine={false} axisLine={false} />
          <Tooltip contentStyle={{ background: "#151F32", border: "1px solid #1E293B", borderRadius: 8, fontSize: 11 }} labelStyle={{ color: "#F8FAFC" }} />
          <Legend wrapperStyle={{ fontSize: 11 }} />
          <Line yAxisId="rate" type="monotone" dataKey="produced_per_s" name="produced / s" stroke="#00D4FF" strokeWidth={2} dot={false} isAnimationActive={false} />
          <Line yAxisId="rate" type="monotone" dataKey="consumed_per_s" name="consumed / s" stroke="#20C997" strokeWidth={2} dot={false} isAnimationActive={false} />
          <Line yAxisId="lag" type="stepAfter" dataKey="lag" name="lag (messages)" stroke="#F59E0B" strokeWidth={1.5} strokeDasharray="4 3" dot={false} connectNulls isAnimationActive={false} />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}
