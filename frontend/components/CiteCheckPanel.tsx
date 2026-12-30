"use client";

import { useState } from "react";
import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  ExternalLink,
  FileCheck2,
  Gavel,
  Landmark,
  Loader2,
  Search,
  ShieldAlert,
} from "lucide-react";
import {
  citeCheckText,
  queryCitator,
  type AuthorityTreatmentReport,
  type CiteCheckItem,
  type CiteCheckReport,
} from "@/lib/api";
import { ErrorBanner, INPUT_CLS } from "@/components/case-prep/shared";

const VERDICT_LABELS: Record<string, { label: string; cls: string; dot: string }> = {
  verified: {
    label: "Conforme",
    cls: "border-emerald-600/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-400",
    dot: "bg-emerald-500",
  },
  quote_mismatch: {
    label: "Citation non conforme",
    cls: "border-red-700/40 bg-red-700/10 text-red-700 dark:text-red-400",
    dot: "bg-red-600",
  },
  quote_minor_diff: {
    label: "Écart de formulation",
    cls: "border-amber-600/40 bg-amber-500/10 text-amber-700 dark:text-amber-300",
    dot: "bg-amber-500",
  },
  repealed: {
    label: "Abrogé / rapporté",
    cls: "border-red-700/40 bg-red-700/10 text-red-700 dark:text-red-400",
    dot: "bg-red-600",
  },
  amended: {
    label: "Modifié — version à vérifier",
    cls: "border-amber-600/40 bg-amber-500/10 text-amber-700 dark:text-amber-300",
    dot: "bg-amber-500",
  },
  expired: {
    label: "Non en vigueur",
    cls: "border-red-700/40 bg-red-700/10 text-red-700 dark:text-red-400",
    dot: "bg-red-600",
  },
  not_yet_in_force: {
    label: "Pas encore en vigueur",
    cls: "border-amber-600/40 bg-amber-500/10 text-amber-700 dark:text-amber-300",
    dot: "bg-amber-500",
  },
  not_found: {
    label: "Non retrouvé dans le corpus",
    cls: "border-amber-600/40 bg-amber-500/10 text-amber-700 dark:text-amber-300",
    dot: "bg-amber-500",
  },
  ambiguous: {
    label: "Référence ambiguë",
    cls: "border-amber-600/40 bg-amber-500/10 text-amber-700 dark:text-amber-300",
    dot: "bg-amber-500",
  },
  hors_juridiction: {
    label: "Hors droit BF / OHADA",
    cls: "border-amber-600/40 bg-amber-500/10 text-amber-700 dark:text-amber-300",
    dot: "bg-amber-500",
  },
};

function CiteItemCard({ item }: { item: CiteCheckItem }) {
  const v = VERDICT_LABELS[item.verdict] ?? VERDICT_LABELS.not_found;
  const border =
    item.signal === "red"
      ? "border-red-700/35 bg-red-500/[0.03]"
      : item.signal === "amber"
        ? "border-amber-500/35 bg-amber-500/[0.03]"
        : "border-emerald-600/30 bg-emerald-500/[0.02]";
  return (
    <div className={`print-break-avoid rounded-xl border p-4 ${border}`}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold text-gray-900">{item.reference_text}</p>
          {(item.resolved_document_name || item.resolved_law_number) && (
            <p className="mt-0.5 text-xs text-gray-500">
              Source retrouvée : {item.resolved_document_name || "Texte officiel"}
              {item.resolved_law_number ? ` (loi n°${item.resolved_law_number})` : ""}
              {item.publication_date ? ` · ${item.publication_date}` : ""}
            </p>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${v.cls}`}>
            <span className={`h-2 w-2 rounded-full ${v.dot}`} />
            {v.label}
          </span>
          {item.source_url && (
            <a
              href={item.source_url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 rounded-lg border border-gray-200 px-2 py-1 text-[11px] font-medium text-accent hover:bg-accent-light"
            >
              Source officielle
              <ExternalLink className="h-3 w-3" />
            </a>
          )}
        </div>
      </div>

      <p className="mt-2 text-xs font-medium leading-relaxed text-gray-800">{item.summary}</p>

      {item.details.length > 0 && (
        <ul className="mt-2 space-y-1.5">
          {item.details.map((d, i) => (
            <li key={i} className="rounded-lg bg-gray-50 px-3 py-1.5 text-xs leading-relaxed text-gray-700">
              {d}
            </li>
          ))}
        </ul>
      )}

      {item.quoted_text && (
        <p className="mt-2 text-[11px] text-gray-500">
          Passage vérifié : « <span className="italic text-gray-700">{item.quoted_text}</span> »
          {typeof item.quote_match_ratio === "number" && item.verdict !== "verified" && (
            <span> · Similarité mesurée : {Math.round(item.quote_match_ratio * 100)} %</span>
          )}
        </p>
      )}

      {item.source_excerpt && (
        <details className="mt-2">
          <summary className="cursor-pointer text-[11px] font-medium text-accent hover:underline">
            Lire l'extrait officiel retrouvé
          </summary>
          <blockquote className="mt-1.5 rounded-r-lg border-l-2 border-accent bg-gray-50 px-3 py-2 text-xs leading-relaxed text-gray-700">
            {item.source_excerpt}
          </blockquote>
        </details>
      )}

      {item.related_instruments.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-1.5 border-t border-gray-200/70 pt-2.5">
          {item.related_instruments.map((r, i) => (
            <span
              key={i}
              className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${
                r.kind === "Abrogation"
                  ? "border-red-700/30 bg-red-700/10 text-red-700 dark:text-red-400"
                  : r.kind === "Modification"
                    ? "border-amber-600/30 bg-amber-500/10 text-amber-700 dark:text-amber-300"
                    : "border-gray-300 bg-gray-100 text-gray-600"
              }`}
            >
              {r.kind} : {r.label}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

export default function CiteCheckPanel({ folderId }: { folderId?: string | null }) {
  const [tab, setTab] = useState<"brief" | "citator">("brief");

  // Brief cite-check state
  const [text, setText] = useState("");
  const [scenarioDate, setScenarioDate] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [report, setReport] = useState<CiteCheckReport | null>(null);

  // Citator state
  const [reference, setReference] = useState("");
  const [article, setArticle] = useState("");
  const [citLoading, setCitLoading] = useState(false);
  const [citError, setCitError] = useState<string | null>(null);
  const [citReport, setCitReport] = useState<AuthorityTreatmentReport | null>(null);

  async function runCheck() {
    if (!text.trim() || loading) return;
    setLoading(true);
    setError(null);
    try {
      setReport(await citeCheckText(text.trim(), null, scenarioDate || null, folderId));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Vérification impossible.");
    } finally {
      setLoading(false);
    }
  }

  async function runCitator() {
    if (!reference.trim() || citLoading) return;
    setCitLoading(true);
    setCitError(null);
    try {
      setCitReport(await queryCitator(reference.trim(), article.trim() || null));
    } catch (err) {
      setCitError(err instanceof Error ? err.message : "Recherche citator impossible.");
    } finally {
      setCitLoading(false);
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex gap-1.5 rounded-xl border border-gray-200 bg-gray-50 p-1">
          {(
            [
              { key: "brief", label: "Vérifier un brief / une réponse", icon: FileCheck2 },
              { key: "citator", label: "Citator (statut & jurisprudence)", icon: Landmark },
            ] as const
          ).map((t) => (
            <button
              key={t.key}
              type="button"
              onClick={() => setTab(t.key)}
              className={`flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
                tab === t.key ? "bg-accent text-white shadow-sm" : "text-gray-600 hover:text-gray-900"
              }`}
            >
              <t.icon className="h-3.5 w-3.5" />
              {t.label}
            </button>
          ))}
        </div>
        <span className="text-[11px] text-gray-500">
          Contrôle déterministe : liens vers le texte officiel, citations mot à mot, abrogations &amp; modifications
        </span>
      </div>

      {tab === "brief" ? (
        <div className="space-y-4">
          <div className="rounded-2xl border border-gray-200 bg-white p-4 shadow-panel">
            <label htmlFor="citecheck-input" className="block text-sm font-semibold text-gray-900">
              Collez vos conclusions, mémoire, requête ou une réponse générée
            </label>
            <p className="mt-0.5 text-xs text-gray-500">
              Le moteur repère les articles, numéros de loi (ex. 028-2008/AN) et passages entre « … », puis confronte
              chaque citation au texte officiel indexé et au graphe des modifications / abrogations.
            </p>
            <textarea
              id="citecheck-input"
              value={text}
              onChange={(e) => setText(e.target.value)}
              rows={7}
              placeholder={'Ex. « En vertu de l\'article 123 du Code du travail, le préavis est de six mois… » — ou collez un extrait complet de votre mémoire.'}
              className={`${INPUT_CLS} mt-3 resize-y`}
            />
            <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
              <label className="flex items-center gap-2 text-xs text-gray-600">
                Date des faits (optionnel) :
                <input
                  type="date"
                  value={scenarioDate}
                  onChange={(e) => setScenarioDate(e.target.value)}
                  className="rounded-lg border border-gray-300 bg-white px-2 py-1 text-xs text-gray-900"
                />
              </label>
              <button
                type="button"
                onClick={() => void runCheck()}
                disabled={loading || text.trim().length < 3}
                className="flex items-center gap-2 rounded-xl bg-accent px-4 py-2 text-sm font-semibold text-white transition-colors hover:bg-accent-hover disabled:opacity-50"
              >
                {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <ShieldAlert className="h-4 w-4" />}
                {loading ? "Vérification dans le corpus…" : "Vérifier toutes les citations"}
              </button>
            </div>
          </div>

          <ErrorBanner message={error ?? ""} />

          {report && (
            <div className="space-y-3">
              <div
                className={`rounded-2xl border p-4 ${
                  report.overall_signal === "red"
                    ? "border-red-700/40 bg-red-700/10"
                    : report.overall_signal === "amber"
                      ? "border-amber-500/40 bg-amber-500/10"
                      : "border-emerald-600/40 bg-emerald-500/10"
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <p className="flex items-center gap-2 text-sm font-semibold text-gray-900">
                    {report.overall_signal === "red" ? (
                      <AlertTriangle className="h-4 w-4 text-red-700 dark:text-red-400" />
                    ) : report.overall_signal === "green" ? (
                      <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                    ) : (
                      <AlertTriangle className="h-4 w-4 text-amber-600" />
                    )}
                    Bilan de vérification
                  </p>
                  <div className="flex flex-wrap gap-2 text-xs font-semibold">
                    <span className="rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-emerald-700 dark:text-emerald-400">
                      {report.counts.green ?? 0} conforme(s)
                    </span>
                    <span className="rounded-full bg-amber-500/15 px-2.5 py-0.5 text-amber-700 dark:text-amber-300">
                      {report.counts.amber ?? 0} à vérifier
                    </span>
                    <span className="rounded-full bg-red-700/15 px-2.5 py-0.5 text-red-700 dark:text-red-400">
                      {report.counts.red ?? 0} à risque
                    </span>
                  </div>
                </div>
                <p className="mt-2 text-xs leading-relaxed text-gray-700">{report.overall_summary}</p>
              </div>

              {report.items.map((it) => (
                <CiteItemCard key={it.id} item={it} />
              ))}

              <p className="rounded-xl bg-gray-50 px-3 py-2 text-[11px] leading-relaxed text-gray-500">
                {report.disclaimer}
              </p>
            </div>
          )}
        </div>
      ) : (
        <div className="space-y-4">
          <div className="rounded-2xl border border-gray-200 bg-white p-4 shadow-panel">
            <label htmlFor="citator-ref" className="block text-sm font-semibold text-gray-900">
              Traitement d'un texte ou d'une disposition dans le droit
            </label>
            <p className="mt-0.5 text-xs text-gray-500">
              Comme Shepard's / KeyCite adapté au Burkina Faso et à l'OHADA : retrouve l'état d'un code ou d'une loi,
              les textes qui l'amendent ou l'abrogent, les autres versions du corpus et la jurisprudence liée.
            </p>
            <div className="mt-3 grid gap-3 sm:grid-cols-[minmax(0,1fr)_11rem]">
              <input
                id="citator-ref"
                value={reference}
                onChange={(e) => setReference(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void runCitator();
                }}
                placeholder="Ex. Code du travail, loi n°028-2008/AN, Code des personnes…"
                className={INPUT_CLS}
              />
              <input
                value={article}
                onChange={(e) => setArticle(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void runCitator();
                }}
                placeholder="Article (optionnel)"
                aria-label="Numéro d'article (optionnel)"
                className={INPUT_CLS}
              />
            </div>
            <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap gap-1.5 text-[11px]">
                {["Code du travail", "loi 028-2008/AN", "Code des personnes et de la famille"].map((ex) => (
                  <button
                    key={ex}
                    type="button"
                    onClick={() => setReference(ex)}
                    className="rounded-full border border-gray-200 px-2.5 py-0.5 text-gray-600 hover:border-accent/40 hover:text-accent"
                  >
                    {ex}
                  </button>
                ))}
              </div>
              <button
                type="button"
                onClick={() => void runCitator()}
                disabled={citLoading || reference.trim().length < 2}
                className="flex items-center gap-2 rounded-xl bg-accent px-4 py-2 text-sm font-semibold text-white transition-colors hover:bg-accent-hover disabled:opacity-50"
              >
                {citLoading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
                Interroger le citator
              </button>
            </div>
          </div>

          <ErrorBanner message={citError ?? ""} />

          {citReport && (
            <div className="space-y-4 rounded-2xl border border-gray-200 bg-white p-5 shadow-panel">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <p className="flex items-center gap-2 text-base font-semibold text-gray-900">
                    <BookOpen className="h-4 w-4 text-accent" />
                    {citReport.document_name || citReport.reference}
                  </p>
                  <p className="mt-1 text-xs text-gray-500">
                    {citReport.law_number ? `Loi n°${citReport.law_number} · ` : ""}
                    {citReport.article ? `Article ${citReport.article} · ` : ""}
                    {citReport.publication_date ? `Publié le ${citReport.publication_date}` : "Date de publication non renseignée"}
                  </p>
                </div>
                <span
                  className={`rounded-full border px-3 py-1 text-xs font-semibold ${
                    citReport.status === "repealed" || citReport.repealing_instruments.length > 0
                      ? "border-red-700/40 bg-red-700/10 text-red-700 dark:text-red-400"
                      : citReport.status === "amended" || citReport.amending_instruments.length > 0
                        ? "border-amber-600/40 bg-amber-500/10 text-amber-700 dark:text-amber-300"
                        : "border-emerald-600/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-400"
                  }`}
                >
                  Statut indexé : {citReport.status || "inconnu"}
                </span>
              </div>

              <p className="rounded-xl bg-gray-50 px-3.5 py-2.5 text-xs leading-relaxed text-gray-700">{citReport.summary}</p>

              {citReport.source_url && (
                <a
                  href={citReport.source_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 text-xs font-medium text-accent hover:underline"
                >
                  Ouvrir la source officielle du texte
                  <ExternalLink className="h-3 w-3" />
                </a>
              )}

              {(citReport.repealing_instruments.length > 0 || citReport.amending_instruments.length > 0) && (
                <div className="grid gap-3 sm:grid-cols-2">
                  {citReport.repealing_instruments.length > 0 && (
                    <div className="rounded-xl border border-red-700/30 bg-red-700/5 p-3">
                      <p className="mb-2 text-xs font-semibold text-red-700 dark:text-red-400">Texte(s) d'abrogation</p>
                      <ul className="space-y-1 text-xs text-gray-700">
                        {citReport.repealing_instruments.map((r, i) => (
                          <li key={i}>{r.label}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {citReport.amending_instruments.length > 0 && (
                    <div className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-3">
                      <p className="mb-2 text-xs font-semibold text-amber-700 dark:text-amber-300">Texte(s) modificatif(s)</p>
                      <ul className="space-y-1 text-xs text-gray-700">
                        {citReport.amending_instruments.map((r, i) => (
                          <li key={i}>{r.label}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}

              {citReport.related_versions.length > 0 && (
                <div>
                  <p className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-gray-900">
                    <Landmark className="h-3.5 w-3.5 text-accent" />
                    Autres versions / textes apparentés dans le corpus
                  </p>
                  <div className="space-y-1.5">
                    {citReport.related_versions.map((v, i) => (
                      <div key={i} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-gray-200 px-3 py-2 text-xs">
                        <span className="font-medium text-gray-800">{String(v.name ?? "")}</span>
                        <span className="text-[11px] text-gray-500">
                          {v.law_number ? `n°${String(v.law_number)}` : ""}
                          {v.publication_date ? ` · ${String(v.publication_date)}` : ""}
                          {v.status ? ` · ${String(v.status)}` : ""}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              <div>
                <p className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-gray-900">
                  <Gavel className="h-3.5 w-3.5 text-gold" />
                  Jurisprudence liée retrouvée ({citReport.related_case_law.length})
                </p>
                {citReport.related_case_law.length === 0 ? (
                  <p className="rounded-lg bg-gray-50 px-3 py-2 text-xs text-gray-500">
                    Aucune décision de jurisprudence indexée retrouvée pour cette requête (le corpus jurisprudentiel
                    burkinabè indexé reste limité ; ne présumez jamais l'absence de jurisprudence dans la réalité).
                  </p>
                ) : (
                  <div className="space-y-2">
                    {citReport.related_case_law.map((c, i) => (
                      <div key={i} className="rounded-lg border border-gray-200 bg-gray-50 p-3 text-xs">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <p className="font-semibold text-gray-900">{c.label}</p>
                          {c.url && (
                            <a
                              href={c.url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="inline-flex items-center gap-1 text-[11px] font-medium text-accent hover:underline"
                            >
                              Lire <ExternalLink className="h-3 w-3" />
                            </a>
                          )}
                        </div>
                        <p className="mt-1 leading-relaxed text-gray-600">{c.excerpt}</p>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
