import type { Config } from "tailwindcss";

// Owl Creek Radio (KOWL) — dark, eerie late-night aesthetic.
// Deep ink background, warm dim amber + cold teal accents, fog grey neutrals.
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        ink: {
          DEFAULT: "#0a0e12",
          900: "#070a0d",
          800: "#0d1217",
          700: "#141b22",
          600: "#1c252e",
          500: "#27333d",
        },
        fog: {
          DEFAULT: "#9fb0bd",
          400: "#7c8d9a",
          300: "#9fb0bd",
          200: "#c2cfd9",
        },
        amber: {
          glow: "#e6a24a",
          dim: "#b9823a",
          deep: "#7d5824",
        },
        teal: {
          glow: "#4fb8b0",
          dim: "#327f79",
          deep: "#1d4f4b",
        },
        signal: {
          red: "#c4493f",
        },
      },
      fontFamily: {
        sans: [
          "ui-sans-serif",
          "system-ui",
          "-apple-system",
          "Segoe UI",
          "Roboto",
          "Helvetica Neue",
          "Arial",
          "sans-serif",
        ],
        mono: [
          "ui-monospace",
          "SFMono-Regular",
          "Menlo",
          "Consolas",
          "monospace",
        ],
      },
      boxShadow: {
        glow: "0 0 24px -6px rgba(230, 162, 74, 0.35)",
        "glow-teal": "0 0 24px -6px rgba(79, 184, 176, 0.35)",
      },
      keyframes: {
        "pulse-soft": {
          "0%, 100%": { opacity: "1" },
          "50%": { opacity: "0.45" },
        },
        flicker: {
          "0%, 19%, 21%, 23%, 80%, 100%": { opacity: "1" },
          "20%, 22%, 81%": { opacity: "0.4" },
        },
        drift: {
          "0%": { transform: "translateX(-2%)", opacity: "0.25" },
          "50%": { opacity: "0.4" },
          "100%": { transform: "translateX(2%)", opacity: "0.25" },
        },
      },
      animation: {
        "pulse-soft": "pulse-soft 2.4s ease-in-out infinite",
        flicker: "flicker 6s linear infinite",
        drift: "drift 18s ease-in-out infinite alternate",
      },
    },
  },
  plugins: [],
} satisfies Config;
