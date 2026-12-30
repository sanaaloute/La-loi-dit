import type { Config } from "tailwindcss";

// Theme palettes are driven by CSS variables (see app/globals.css) so the
// whole UI can switch between light and dark themes by toggling the `dark`
// class on <html>. Every var holds an "R G B" triplet; `<alpha-value>` keeps
// Tailwind opacity modifiers (e.g. bg-accent/40) working.
function themed(name: string) {
  return `rgb(var(${name}) / <alpha-value>)`;
}

// "Justice saphir & or": luminous sapphire accent for actions/links, bronze
// gold on light surfaces and gold-bright on dark surfaces, slate neutrals for
// crisp reading by both lawyers and citizens.
const config: Config = {
  darkMode: "class",
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        white: themed("--c-white"),
        paper: "#ffffff",
        gray: {
          50: themed("--c-gray-50"),
          100: themed("--c-gray-100"),
          200: themed("--c-gray-200"),
          300: themed("--c-gray-300"),
          400: themed("--c-gray-400"),
          500: themed("--c-gray-500"),
          600: themed("--c-gray-600"),
          700: themed("--c-gray-700"),
          800: themed("--c-gray-800"),
          900: themed("--c-gray-900"),
        },
        accent: {
          DEFAULT: themed("--c-accent"),
          hover: themed("--c-accent-hover"),
          light: themed("--c-accent-light"),
          foreground: themed("--c-accent-fg"),
        },
        gold: {
          DEFAULT: themed("--c-gold"),
          hover: themed("--c-gold-hover"),
          light: themed("--c-gold-light"),
          bright: themed("--c-gold-bright"),
        },
        sidebar: {
          DEFAULT: themed("--c-sidebar-bg"),
          text: themed("--c-sidebar-text"),
        },
        ink: {
          DEFAULT: themed("--c-ink"),
          soft: themed("--c-ink-soft"),
        },
        warn: {
          bg: themed("--c-warn-bg"),
          border: themed("--c-warn-border"),
          text: themed("--c-warn-text"),
        },
        surface: {
          DEFAULT: themed("--c-white"),
          solid: themed("--c-white"),
          elevated: themed("--c-white"),
        },
      },
      fontFamily: {
        sans: [
          "var(--font-geist-sans)",
          "Inter",
          "-apple-system",
          "BlinkMacSystemFont",
          '"Segoe UI"',
          "Roboto",
          "sans-serif",
        ],
        serif: [
          "Georgia",
          "'Iowan Old Style'",
          "'Palatino Linotype'",
          "Palatino",
          "'Times New Roman'",
          "serif",
        ],
      },
      boxShadow: {
        panel: "0 1px 2px rgba(15, 23, 42, 0.03), 0 8px 24px -12px rgba(15, 23, 42, 0.08)",
        glow: "0 10px 30px -10px rgba(29, 78, 216, 0.32)",
      },
      animation: {
        float: "float 6s ease-in-out infinite",
      },
      keyframes: {
        float: {
          "0%, 100%": { transform: "translateY(0)" },
          "50%": { transform: "translateY(-8px)" },
        },
      },
    },
  },
  plugins: [],
};

export default config;
