import type { Metadata, Viewport } from "next";
import AuthGate from "@/components/AuthGate";
import "./globals.css";

export const metadata: Metadata = {
  title: "Yawoto — Droit, Jurisprudence & Préparation d'audience au Burkina Faso",
  description:
    "Recherche juridique citée à la source (Burkina Faso et OHADA), mémoire d'affaire persistante, analyse de preuves, vérification de citations et préparation d'audience pour avocats et justiciables.",
  // Versioned icon URL bypasses any 1-year immutable cached legacy /icon.svg in browsers/CDN.
  icons: {
    icon: [{ url: "/logo-icon.svg?v=2", type: "image/svg+xml" }],
    shortcut: ["/logo-icon.svg?v=2"],
  },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: "#0B1B34",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="fr" suppressHydrationWarning>
      <head>
        {/* Apply the saved theme before first paint to avoid a flash. */}
        <script
          dangerouslySetInnerHTML={{
            __html: `(function(){try{var t=localStorage.getItem('yawoto-theme')||'auto';var d=t==='dark'||(t==='auto'&&window.matchMedia('(prefers-color-scheme: dark)').matches);document.documentElement.classList.toggle('dark',d);}catch(e){}})();`,
          }}
        />
      </head>
      <body className="antialiased">
        <AuthGate>{children}</AuthGate>
      </body>
    </html>
  );
}
