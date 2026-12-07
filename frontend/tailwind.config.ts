import type { Config } from "tailwindcss";

// ORBIT AI colour tokens. Values live in app/globals.css as CSS variables
// (dark by default, light under html.light) so both themes share these names.
const config: Config = {
  darkMode: "class",
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}", "./lib/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        orbit: {
          bg: "rgb(var(--orbit-bg) / <alpha-value>)",
          sidebar: "rgb(var(--orbit-sidebar) / <alpha-value>)",
          panel: "rgb(var(--orbit-panel) / <alpha-value>)",
          card: "rgb(var(--orbit-card) / <alpha-value>)",
          cardHover: "rgb(var(--orbit-card-hover) / <alpha-value>)",
          border: "rgb(var(--orbit-border) / <alpha-value>)",
          borderStrong: "rgb(var(--orbit-border-strong) / <alpha-value>)",
          purple: "rgb(var(--orbit-purple) / <alpha-value>)",
          purpleHover: "rgb(var(--orbit-purple-hover) / <alpha-value>)",
          purpleLight: "rgb(var(--orbit-purple-light) / <alpha-value>)",
          cyan: "rgb(var(--orbit-cyan) / <alpha-value>)",
          green: "rgb(var(--orbit-green) / <alpha-value>)",
          amber: "rgb(var(--orbit-amber) / <alpha-value>)",
          red: "rgb(var(--orbit-red) / <alpha-value>)",
          redLight: "rgb(var(--orbit-red-light) / <alpha-value>)",
          text: "rgb(var(--orbit-text) / <alpha-value>)",
          muted: "rgb(var(--orbit-muted) / <alpha-value>)",
          subtle: "rgb(var(--orbit-subtle) / <alpha-value>)",
          nav: "rgb(var(--orbit-nav) / <alpha-value>)",
          overlay: "rgb(var(--orbit-overlay) / <alpha-value>)",
        },
      },
      fontFamily: {
        sans: ["Inter", "system-ui", "sans-serif"],
        mono: ["JetBrains Mono", "Fira Code", "monospace"],
      },
      boxShadow: {
        glow: "0 0 16px rgba(121,92,255,0.35)",
        glowStrong: "0 0 15px rgba(121,92,255,0.4)",
      },
    },
  },
  plugins: [],
};
export default config;
