"use client";

import { useEffect, useMemo, useState } from "react";
import { ChevronDown, ClipboardList, ExternalLink, Search } from "lucide-react";
import AppShell from "@/components/AppShell";
import ErrorCard from "@/components/ui/ErrorCard";
import GatePanel from "@/components/ui/GatePanel";
import LoadingState from "@/components/ui/LoadingState";
import { useAuthToken } from "@/lib/useAuth";
import { listProcedures, type ProcedureGuide, type ProcedureItem, type ThemeGroup } from "@/lib/api";

function ProcedureCard({ proc }: { proc: ProcedureItem }) {
  return (
    <div className="rounded-xl border border-gray-200 bg-gray-50 p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h3 className="text-sm font-semibold text-gray-900">{proc.title}</h3>
        <div className="flex flex-wrap gap-1.5">
          {proc.cost && (
            <span className="rounded-full border border-accent/30 bg-accent/10 px-2 py-0.5 text-[10px] font-medium text-accent">
              {proc.cost}
            </span>
          )}
          {proc.delay && (
            <span className="rounded-full border border-gray-300 bg-white px-2 py-0.5 text-[10px] font-medium text-gray-600">
              Délai : {proc.delay}
            </span>
          )}
        </div>
      </div>
      {proc.theme && <p className="mt-0.5 text-[11px] text-gray-400">{proc.theme}</p>}
      {proc.description && (
        <p className="mt-2 text-xs leading-relaxed text-gray-600">{proc.description}</p>
      )}
      <div className="mt-3 flex items-center justify-between gap-2">
        {proc.public && <span className="text-[11px] text-gray-400">{proc.public}</span>}
        <a
          href={proc.url}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center gap-1 text-[11px] font-medium text-accent transition-colors hover:text-accent-hover"
        >
          Fiche officielle
          <ExternalLink className="h-3 w-3" />
        </a>
      </div>
    </div>
  );
}

export default function DemarchesPage() {
  const [token] = useAuthToken();
  const [guides, setGuides] = useState<ProcedureGuide[] | null>(null);
  const [themes, setThemes] = useState<ThemeGroup[]>([]);
  const [selectedTheme, setSelectedTheme] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [expanded, setExpanded] = useState<string | null>(null);

  useEffect(() => {
    if (!token) return;
    let cancelled = false;
    listProcedures(token)
      .then((data) => {
        if (!cancelled) {
          setGuides(data.guides);
          setThemes(data.themes ?? []);
          if (data.themes?.length && !selectedTheme) setSelectedTheme(data.themes[0].slug);
        }
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Une erreur est survenue.");
      });
    return () => {
      cancelled = true;
    };
  }, [token]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return guides ?? [];
    return (guides ?? []).filter((g) => {
      if (g.title.toLowerCase().includes(q) || g.subtitle.toLowerCase().includes(q)) return true;
      return g.procedures.some(
        (p) =>
          p.title.toLowerCase().includes(q) ||
          p.description.toLowerCase().includes(q) ||
          p.theme.toLowerCase().includes(q),
      );
    });
  }, [guides, search]);

  return (
    <AppShell>
      {!token ? (
        <GatePanel body="Connectez-vous pour consulter les démarches administratives." />
      ) : error ? (
        <ErrorCard message={error}>
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="inline-flex items-center gap-2 rounded-lg border border-gray-300 bg-gray-50 px-4 py-2 text-sm font-medium text-gray-700 transition-colors hover:bg-gray-100"
          >
            Réessayer
          </button>
        </ErrorCard>
      ) : !guides ? (
        <LoadingState label="Chargement des démarches…" />
      ) : (
        <div className="mx-auto max-w-5xl">
          <header className="mb-5">
            <h1 className="flex items-center gap-2.5 font-serif text-2xl font-bold text-gray-900 sm:text-3xl">
              <ClipboardList className="h-7 w-7 text-gold" />
              Démarches administratives
            </h1>
            <p className="mt-1 text-sm text-gray-500">
              Les procédures de la vie courante, étape par étape : documents requis, coût, délais et
              organismes compétents. Source : service-public.gov.bf.
            </p>
          </header>

          <div className="relative mb-6">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-400" />
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Rechercher une démarche (nationalité, permis de construire, mariage, entreprise…)"
              className="w-full rounded-xl border border-gray-300 bg-white py-2.5 pl-10 pr-3 text-sm text-gray-900 placeholder:text-gray-400 focus:border-accent/60 focus:outline-none"
            />
          </div>

          {filtered.length === 0 ? (
            <p className="py-10 text-center text-sm text-gray-500">
              Aucune démarche ne correspond à votre recherche.
            </p>
          ) : (
            <div className="space-y-3">
              {filtered.map((guide) => {
                const isOpen = expanded === guide.slug;
                return (
                  <section
                    key={guide.slug}
                    className="rounded-xl border border-gray-200 bg-white shadow-panel"
                  >
                    <button
                      type="button"
                      onClick={() => setExpanded(isOpen ? null : guide.slug)}
                      className="flex w-full items-center justify-between gap-3 p-4 text-left"
                    >
                      <div>
                        <h2 className="text-sm font-semibold text-gray-900">{guide.title}</h2>
                        {guide.subtitle && (
                          <p className="mt-0.5 text-xs text-gray-500">{guide.subtitle}</p>
                        )}
                      </div>
                      <span className="flex shrink-0 items-center gap-2">
                        <span className="rounded-full border border-accent/30 bg-accent/10 px-2.5 py-0.5 text-[11px] font-medium text-accent">
                          {guide.procedures.length} procédure{guide.procedures.length > 1 ? "s" : ""}
                        </span>
                        <ChevronDown
                          className={`h-4 w-4 text-gray-400 transition-transform ${isOpen ? "rotate-180" : ""}`}
                        />
                      </span>
                    </button>
                    {isOpen && (
                      <div className="grid gap-3 border-t border-gray-100 p-4 sm:grid-cols-2">
                        {guide.procedures.map((proc) => (
                          <ProcedureCard key={proc.url} proc={proc} />
                        ))}
                      </div>
                    )}
                  </section>
                );
              })}
            </div>
          )}

          {themes.length > 0 && (
            <section className="mt-8">
              <h2 className="mb-3 flex items-center gap-2 text-sm font-semibold text-gray-900">
                <span className="h-1.5 w-1.5 rounded-full bg-accent" />
                Catalogue thématique
              </h2>
              <div className="mb-4 flex flex-wrap items-center gap-2">
                <label htmlFor="theme-select" className="text-xs font-medium text-gray-500">
                  Thème
                </label>
                <select
                  id="theme-select"
                  value={selectedTheme}
                  onChange={(e) => setSelectedTheme(e.target.value)}
                  className="max-w-full rounded-lg border border-gray-300 bg-white px-3 py-1.5 text-xs text-gray-700 focus:border-accent/60 focus:outline-none"
                >
                  {themes.map((t) => (
                    <option key={t.slug} value={t.slug}>
                      {t.slug} ({t.procedures.length})
                    </option>
                  ))}
                </select>
              </div>
              <div className="grid gap-3 sm:grid-cols-2">
                {(themes.find((t) => t.slug === selectedTheme)?.procedures ?? [])
                  .filter((p) => {
                    const q = search.trim().toLowerCase();
                    if (!q) return true;
                    return (
                      p.title.toLowerCase().includes(q) || p.summary.toLowerCase().includes(q)
                    );
                  })
                  .slice(0, 24)
                  .map((proc) => (
                    <div key={proc.url} className="rounded-xl border border-gray-200 bg-gray-50 p-4">
                      <h3 className="text-sm font-semibold text-gray-900">{proc.title}</h3>
                      {proc.summary && proc.summary !== proc.title && (
                        <p className="mt-1 text-xs leading-relaxed text-gray-600">{proc.summary}</p>
                      )}
                      <a
                        href={proc.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="mt-2 inline-flex items-center gap-1 text-[11px] font-medium text-accent transition-colors hover:text-accent-hover"
                      >
                        Fiche officielle
                        <ExternalLink className="h-3 w-3" />
                      </a>
                    </div>
                  ))}
              </div>
            </section>
          )}
        </div>
      )}
    </AppShell>
  );
}
