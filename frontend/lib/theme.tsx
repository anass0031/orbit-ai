"use client";
// Dark / light theme. The choice is kept in localStorage; THEME_SCRIPT applies it
// before React loads so the page never flashes the wrong theme. Dark is the default.
import { Moon, Sun } from "lucide-react";
import React, { createContext, useCallback, useContext, useEffect, useState } from "react";

export type Theme = "dark" | "light";
const STORAGE_KEY = "orbit-theme";

export const THEME_SCRIPT = `(function(){try{var t=localStorage.getItem("${STORAGE_KEY}");if(t!=="light"){t="dark"}var c=document.documentElement.classList;c.remove("light","dark");c.add(t)}catch(e){}})();`;

const ThemeContext = createContext<{ theme: Theme; setTheme: (t: Theme) => void; toggle: () => void }>({
  theme: "dark", setTheme: () => {}, toggle: () => {},
});

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const [theme, setThemeState] = useState<Theme>("dark");

  useEffect(() => {
    setThemeState(document.documentElement.classList.contains("light") ? "light" : "dark");
  }, []);

  const setTheme = useCallback((t: Theme) => {
    const c = document.documentElement.classList;
    c.remove("light", "dark");
    c.add(t);
    try { localStorage.setItem(STORAGE_KEY, t); } catch { /* private mode: theme just isn't remembered */ }
    setThemeState(t);
  }, []);

  const toggle = useCallback(() => setTheme(theme === "dark" ? "light" : "dark"), [theme, setTheme]);

  return <ThemeContext.Provider value={{ theme, setTheme, toggle }}>{children}</ThemeContext.Provider>;
}

export const useTheme = () => useContext(ThemeContext);

export function ThemeToggle({ className = "" }: { className?: string }) {
  const { theme, toggle } = useTheme();
  const next = theme === "dark" ? "light" : "dark";
  const Icon = theme === "dark" ? Sun : Moon;
  return (
    <button type="button" onClick={toggle} className={`text-orbit-subtle hover:text-orbit-text p-1 ${className}`}
      aria-label={`Switch to ${next} theme`} title={`Switch to ${next} theme`}>
      <Icon className="w-4 h-4" />
    </button>
  );
}
