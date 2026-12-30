import { Platform } from "react-native";

// Brand palette ported from the web app (frontend/app/globals.css):
// porcelain / midnight-slate surfaces, sapphire accent, bronze gold on light
// surfaces and bright gold on dark. Yellow stays confined to warnings.
export const lightColors = {
  accent: "#1D4ED8",
  accentHover: "#1E40AF",
  accentLight: "#EBF2FF",
  gold: "#92640E",
  goldHover: "#78520A",
  goldLight: "#FCF6E3",
  ink: "#0F172A",
  inkSoft: "#475569",
  surface: "#F7F9FC",
  surfaceElevated: "#FFFFFF",
  border: "#E2E8F0",
  warnBg: "#FEF9C3",
  warnBorder: "#FACC15",
  warnText: "#854D0E",
  danger: "#B91C1C",
  dangerBg: "#FEE2E2",
  dangerBorder: "#FCA5A5",
  muted: "#64748B",
  faint: "#94A3B8",
  // Fixed deep-navy surface (web sidebar → mobile tab bar) + its text hue.
  sidebarBg: "#0B1B34",
  sidebarText: "#A6B8D6",
  // Fixed pure white for text/icons on accent or always-dark surfaces.
  paper: "#FFFFFF",
};

export type ThemeColors = typeof lightColors;

export const darkColors: ThemeColors = {
  accent: "#60A5FA",
  accentHover: "#93C5FD",
  accentLight: "#172644",
  gold: "#E8BC4A",
  goldHover: "#F6D06E",
  goldLight: "#2E2513",
  ink: "#F1F5FC",
  inkSoft: "#AFBED6",
  surface: "#09101E",
  surfaceElevated: "#111A2D",
  border: "#23324E",
  warnBg: "#3E2F0C",
  warnBorder: "#A16207",
  warnText: "#FDE68A",
  danger: "#F87171",
  dangerBg: "#451A1A",
  dangerBorder: "#7F1D1D",
  muted: "#96A6C2",
  faint: "#788AA8",
  sidebarBg: "#070E1B",
  sidebarText: "#9CAECC",
  paper: "#FFFFFF",
};

// Web headings use Tailwind's serif stack (Georgia family). RN has no generic
// "ui-serif" alias, so pick the platform serif face (iOS Georgia, Android serif).
export const serifFont: string = Platform.select({
  ios: "Georgia",
  android: "serif",
  default: "serif",
});
