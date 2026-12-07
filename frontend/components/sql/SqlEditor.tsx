"use client";
// CodeMirror SQL editor: dataset-aware autocompletion (layer.dataset + columns), Ctrl/Cmd+Enter to run.
import { sql, PostgreSQL } from "@codemirror/lang-sql";
import { tokyoNight } from "@uiw/codemirror-theme-tokyo-night";
import CodeMirror, { keymap, Prec } from "@uiw/react-codemirror";
import React, { useMemo, useRef } from "react";
import { useTheme } from "@/lib/theme";

export default function SqlEditor({ value, onChange, onRun, schema }: {
  value: string; onChange: (v: string) => void; onRun: () => void; schema: Record<string, string[]>;
}) {
  const { theme } = useTheme();
  const runRef = useRef(onRun);
  runRef.current = onRun;
  const extensions = useMemo(() => [
    sql({ dialect: PostgreSQL, schema, upperCaseKeywords: true }),
    Prec.highest(keymap.of([{ key: "Mod-Enter", run: () => { runRef.current(); return true; } }])),
  ], [schema]);
  return (
    <CodeMirror value={value} onChange={onChange} theme={theme === "dark" ? tokyoNight : "light"} extensions={extensions} height="100%"
      className="h-full" basicSetup={{ lineNumbers: true, foldGutter: false, highlightActiveLine: true, autocompletion: true }}
      aria-label="SQL editor" />
  );
}
