import type { Config } from "tailwindcss";

// Neutral scale follows the approved design (slate-blue dark theme). 400-600 are muted text shades used without
// dark: variants, so they switch per theme through CSS variables to keep contrast readable in both modes.
const v = (name: string) => `rgb(var(${name}) / <alpha-value>)`;

export default {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
  darkMode: "class",
  theme: {
    extend: {
      colors: {
        brand: { DEFAULT: "#00a862", dark: "#008a50", mist: "#eafaf2", bright: "#22c27a" },
        ink: "#111827",
        zinc: {
          50: "#f4f6fa", 100: "#eceff5", 200: "#d9dfe8", 300: "#c3cbd8",
          400: v("--z400"), 500: v("--z500"), 600: v("--z600"),
          700: "#2a3444", 800: "#1e2633", 900: "#111723", 950: "#0b0f17",
        },
        chart: { 1: "#4f8cff", 2: "#22c27a", 3: "#f5b25b", 4: "#c084fc", 5: "#ff7a80", 6: "#2dd4bf" },
      },
      fontFamily: {
        sans: ["Inter Variable", "Inter", "ui-sans-serif", "system-ui", "-apple-system", "Segoe UI", "Roboto", "sans-serif"],
        mono: ["JetBrains Mono", "ui-monospace", "SFMono-Regular", "Menlo", "Consolas", "monospace"],
      },
    },
  },
  plugins: [],
} satisfies Config;
