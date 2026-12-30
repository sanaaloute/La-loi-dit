"use client";

import { useCallback, useEffect, useState } from "react";
import {
  ExternalLink,
  GitBranch,
  Layers,
  Loader2,
  Play,
  RefreshCw,
  ShieldAlert,
  Swords,
} from "lucide-react";
import {
  PERSPECTIVE_OPTIONS,
  generateFolderStrategy,
  getFolderEvidenceMatrix,
  type ArgumentItem,
  type ArgumentTreeResult,
  type CaseMemory,
  type EvidenceMatrixResult,
} from "@/lib/api";
import { ErrorBanner, INPUT_CLS, RiskPill, SupportBadge } from "@/components/case-prep/shared";

function ArgumentList({
  items,
  branchAuthorities,
  emptyText,
}: {
  items: ArgumentItem[];
  branchAuthorities: ArgumentTreeResult["branches"][number]["authorities"];
  emptyText: string;
}) {
  if (!items.length) return <p className="text-xs text-gray-500">{emptyText}</p>;
  return (
    <ul className="space-y-2.5">
      {items.map((a, idx) => {
        const linked = (a.evidence_indices || [])
          .map((n) => branchAuthorities.find((b) => b.index === n) ?? branchAuthorities[n - 1])
          .filter((b): b is NonNullable<typeof b> => Boolean(b));
        return (
          <li key={idx} className="rounded-xl border border-gray-200 bg-gray-50/60 p-3">
            <div className="flex items-start justify-between gap-2">
              <p className="min-w-0 flex-1 text-xs leading-relaxed text-gray-800">{a.text}</p>
              <SupportBadge level={a.support_level} />
            </div>
            {linked.length > 0 && (
              <div className="mt-2 flex flex-wrap gap-1.5">
                {linked.map((b, j) =>
                  b.url ? (
                    <a
                      key={j}
                      href={b.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex max-w-[16rem] items-center gap-1 truncate rounded-md border border-accent/25 bg-white px-2 py-0.5 text-[10px] font-medium text-accent hover:bg-accent-light"
                      title={b.label}
                    >
                      <span className="truncate">{b.label}</span>
                      <ExternalLink className="h-2.5 w-2.5 shrink-0" />
                    </a>
                  ) : (
                    <span
                      key={j}
                      title={b.label}
                      className="rounded-md border border-gray-200 bg-white px-2 py-0.5 text-[10px] font-medium text-gray-600"
                    >
                      {b.label.slice(0, 48)}
                    </span>
                  ),
                )}
              </div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

export default function StrategyPanel({
  folderId,
  memory,
  token,
}: {
  folderId: string;
  memory: CaseMemory;
  token: string;
}) {
  const [persp, setPersp] = useState(memory.perspective === "indetermine" ? "defendeur" : memory.perspective);
  const [tree, setTree] = useState<ArgumentTreeResult | null>(null);
  const [treeLoading, setTreeLoading] = useState(false);
  const [treeError, setTreeError] = useState<string | null>(null);

  const [matrix, setMatrix] = useState<EvidenceMatrixResult | null>(null);
  const [matrixLoading, setMatrixLoading] = useState(false);
  const [matrixError, setMatrixError] = useState<string | null>(null);

  const loadMatrix = useCallback(async () => {
    setMatrixLoading(true);
    setMatrixError(null);
    try {
      setMatrix(await getFolderEvidenceMatrix(folderId, token));
    } catch (err) {
      setMatrixError(err instanceof Error ? err.message : "Impossible de charger la matrice.");
    } finally {
      setMatrixLoading(false);
    }
  }, [folderId, token]);

  useEffect(() => {
    void loadMatrix();
  }, [loadMatrix]);

  async function generateTree() {
    if (treeLoading) return;
    setTreeLoading(true);
    setTreeError(null);
    try {
      setTree(await generateFolderStrategy(folderId, persp, token));
    } catch (err) {
      setTreeError(err instanceof Error ? err.message : "Génération de la stratégie impossible.");
    } finally {
      setTreeLoading(false);
    }
  }

  const strengthCls: Record<string, string> = {
    forte: "border-emerald-600/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-400",
    moyenne: "border-accent/30 bg-accent/10 text-accent",
    faible: "border-amber-600/30 bg-amber-500/10 text-amber-700 dark:text-amber-300",
    aucune: "border-red-700/30 bg-red-700/10 text-red-700 dark:text-red-400",
  };
  const strengthLabel: Record<string, string> = {
    forte: "Preuve forte",
    moyenne: "Preuve moyenne",
    faible: "Preuve fragile",
    aucune: "Preuve manquante",
  };

  return (
    <div className="space-y-6">
      {/* Argument tree */}
      <section className="rounded-2xl border border-gray-200 bg-white p-5 shadow-panel">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="max-w-2xl">
            <h3 className="flex items-center gap-2 text-base font-semibold text-gray-900">
              <GitBranch className="h-4 w-4 text-accent" />
              Arbre des moyens &amp; simulation contradictoire
            </h3>
            <p className="mt-1 text-xs leading-relaxed text-gray-600">
              Pour chaque question litigieuse : nos moyens, les meilleurs arguments adverses, nos réfutations et un
              niveau de risque qualitatif (jamais de faux pourcentage de victoire). Les arguments contradictoires avec
              les textes cités sont automatiquement écartés par le vérificateur d'affirmations.
            </p>
          </div>
          <div className="flex flex-wrap items-end gap-2">
            <label className="text-xs text-gray-600">
              Perspective défendue
              <select value={persp} onChange={(e) => setPersp(e.target.value)} className={`${INPUT_CLS} mt-1`}>
                {PERSPECTIVE_OPTIONS.filter((p) => p.value !== "indetermine").map((p) => (
                  <option key={p.value} value={p.value}>
                    {p.label}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button"
              onClick={() => void generateTree()}
              disabled={treeLoading}
              className="flex items-center gap-2 rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-white transition-colors hover:bg-accent-hover disabled:opacity-50"
            >
              {treeLoading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
              {treeLoading ? "Recherche des textes & stress-test…" : tree ? "Regénérer la stratégie" : "Générer les moyens & contre-arguments"}
            </button>
          </div>
        </div>

        {treeLoading && (
          <p className="mt-3 rounded-xl bg-accent-light px-3 py-2 text-xs text-accent-foreground">
            Le moteur interroge le corpus officiel et la jurisprudence disponible pour chaque moyen, puis vérifie chaque
            argument contre son extrait source. Cette étape peut prendre 1 à 3 minutes.
          </p>
        )}
      </section>

      <ErrorBanner message={treeError ?? ""} />

      {tree && (
        <div className="space-y-4">
          {tree.strategy_summary && (
            <div className="rounded-2xl border border-accent/25 bg-accent-light/40 p-5">
              <h4 className="text-sm font-semibold text-gray-900">Note de stratégie</h4>
              <p className="mt-2 whitespace-pre-line text-xs leading-relaxed text-gray-800">{tree.strategy_summary}</p>
            </div>
          )}

          {tree.branches.map((b, bi) => (
            <article key={b.id} className="overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-panel">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-gray-200 bg-gray-50/70 px-5 py-3.5">
                <h4 className="min-w-0 flex-1 text-sm font-semibold text-gray-900">
                  <span className="mr-2 text-accent">Moyen / Question {bi + 1}</span>— {b.title}
                </h4>
                <RiskPill level={b.risk_level} />
              </div>

              <div className="grid gap-4 p-5 lg:grid-cols-2">
                <div className="rounded-xl border border-emerald-600/20 p-3.5">
                  <p className="mb-2.5 text-xs font-semibold text-emerald-700 dark:text-emerald-400">
                    Nos moyens &amp; arguments
                  </p>
                  <ArgumentList items={b.our_arguments} branchAuthorities={b.authorities} emptyText="Aucun moyen vérifié produit pour cette branche." />
                </div>
                <div className="rounded-xl border border-amber-500/25 p-3.5">
                  <p className="mb-2.5 flex items-center gap-1.5 text-xs font-semibold text-amber-700 dark:text-amber-300">
                    <Swords className="h-3.5 w-3.5" />
                    Ce que l'adversaire va plaider contre nous
                  </p>
                  <ArgumentList
                    items={b.opposing_arguments}
                    branchAuthorities={b.authorities}
                    emptyText={tree.generated_by === "deterministic" ? "Simulation des moyens adverses disponible quand le modèle génératif est actif." : "Aucun moyen adverse identifié dans cette passe."}
                  />
                </div>
              </div>

              {b.rebuttals.length > 0 && (
                <div className="px-5 pb-4">
                  <div className="rounded-xl border border-accent/20 bg-accent-light/25 p-3.5">
                    <p className="mb-2 text-xs font-semibold text-accent-foreground">Nos réfutations &amp; ripostes</p>
                    <ArgumentList items={b.rebuttals} branchAuthorities={b.authorities} emptyText="" />
                  </div>
                </div>
              )}

              <div className="grid gap-4 px-5 pb-4 sm:grid-cols-2">
                {b.risk_factors.length > 0 && (
                  <div className="rounded-xl bg-amber-500/[0.07] p-3">
                    <p className="mb-1 text-xs font-semibold text-amber-800 dark:text-amber-300">Points de vigilance / risques</p>
                    <ul className="list-disc space-y-1 pl-4 text-[11px] text-gray-700">
                      {b.risk_factors.map((r, i) => (
                        <li key={i}>{r}</li>
                      ))}
                    </ul>
                  </div>
                )}
                {b.missing_evidence.length > 0 && (
                  <div className="rounded-xl bg-gray-50 p-3">
                    <p className="mb-1 text-xs font-semibold text-gray-900">Preuves ou pièces à réunir</p>
                    <ul className="list-disc space-y-1 pl-4 text-[11px] text-gray-700">
                      {b.missing_evidence.map((m, i) => (
                        <li key={i}>{m}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>

              {b.authorities.length > 0 && (
                <details className="border-t border-gray-200 px-5 py-3">
                  <summary className="cursor-pointer text-xs font-medium text-accent hover:underline">
                    Textes &amp; autorités retrouvés ({b.authorities.length})
                  </summary>
                  <div className="mt-2 space-y-2">
                    {b.authorities.map((a) => (
                      <div key={a.chunk_id} className="rounded-lg border border-gray-200 bg-gray-50 p-2.5 text-xs">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-semibold text-gray-800">
                            [{a.index}] {a.label}
                            {a.authority === "case_law" ? " · Jurisprudence" : ""}
                          </span>
                          {a.url && (
                            <a href={a.url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-[11px] text-accent hover:underline">
                              Ouvrir <ExternalLink className="h-3 w-3" />
                            </a>
                          )}
                        </div>
                        <p className="mt-1 text-gray-600">{a.excerpt}</p>
                      </div>
                    ))}
                  </div>
                </details>
              )}
            </article>
          ))}

          {tree.negotiation_options.length > 0 && (
            <div className="rounded-2xl border border-emerald-600/20 bg-emerald-500/[0.05] p-5">
              <h4 className="text-sm font-semibold text-gray-900">Options de conciliation / négociation à envisager</h4>
              <ul className="mt-2 list-disc space-y-1.5 pl-5 text-xs text-gray-700">
                {tree.negotiation_options.map((n, i) => (
                  <li key={i}>{n}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}

      {/* Evidence matrix */}
      <section className="rounded-2xl border border-gray-200 bg-white p-5 shadow-panel">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="flex items-center gap-2 text-base font-semibold text-gray-900">
              <Layers className="h-4 w-4 text-accent" />
              Matrice de preuves (faits à prouver × pièces du dossier)
            </h3>
            <p className="mt-1 text-xs text-gray-500">
              Rapprochement instantané et déterministe : chaque extrait de preuve ou de contradiction est une phrase
              exacte de vos documents, jamais une paraphrase de l'IA.
            </p>
          </div>
          <button
            type="button"
            onClick={() => void loadMatrix()}
            disabled={matrixLoading}
            className="flex items-center gap-1.5 rounded-xl border border-gray-300 px-3 py-2 text-xs font-semibold text-gray-700 hover:bg-gray-50 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${matrixLoading ? "animate-spin" : ""}`} />
            Actualiser
          </button>
        </div>

        <ErrorBanner message={matrixError ?? ""} />

        {matrixLoading && !matrix ? (
          <p className="mt-4 flex items-center gap-2 text-xs text-gray-500">
            <Loader2 className="h-3.5 w-3.5 animate-spin" /> Construction de la matrice à partir des pièces…
          </p>
        ) : matrix ? (
          <div className="mt-4 space-y-4">
            <p className="rounded-xl bg-gray-50 px-3.5 py-2.5 text-xs text-gray-700">{matrix.summary}</p>
            {matrix.rows.map((row) => (
              <div key={row.id} className="rounded-xl border border-gray-200 p-4">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <p className="min-w-0 flex-1 text-sm font-semibold text-gray-900">{row.fact_to_prove}</p>
                  <span className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${strengthCls[row.strength] ?? strengthCls.faible}`}>
                    {strengthLabel[row.strength] ?? row.strength}
                  </span>
                </div>
                <div className="mt-3 grid gap-3 lg:grid-cols-2">
                  <div className="space-y-2">
                    <p className="text-xs font-semibold text-emerald-700 dark:text-emerald-400">
                      Pièces à l'appui ({row.supporting_items.length})
                    </p>
                    {row.supporting_items.length === 0 ? (
                      <p className="text-xs text-gray-500">Aucune pièce trouvée qui corroborerait directement ce point.</p>
                    ) : (
                      row.supporting_items.map((s, i) => (
                        <div key={i} className="rounded-lg border border-emerald-600/15 bg-emerald-500/[0.03] p-2.5 text-xs">
                          <p className="text-[11px] font-semibold text-gray-800">{s.doc_name}</p>
                          <p className="mt-1 italic text-gray-700">« {s.quote} »</p>
                        </div>
                      ))
                    )}
                  </div>
                  <div className="space-y-2">
                    <p className="flex items-center gap-1 text-xs font-semibold text-amber-700 dark:text-amber-300">
                      <ShieldAlert className="h-3.5 w-3.5" />
                      Passages contraires ou à nuancer ({row.contradicting_items.length})
                    </p>
                    {row.contradicting_items.length === 0 ? (
                      <p className="text-xs text-gray-500">Aucune divergence repérée sur ce point dans les pièces analysées.</p>
                    ) : (
                      row.contradicting_items.map((s, i) => (
                        <div key={i} className="rounded-lg border border-amber-500/25 bg-amber-500/[0.05] p-2.5 text-xs">
                          <p className="text-[11px] font-semibold text-gray-800">{s.doc_name}</p>
                          <p className="mt-1 italic text-gray-700">« {s.quote} »</p>
                          <p className="mt-1 text-[11px] text-gray-500">{s.note}</p>
                        </div>
                      ))
                    )}
                  </div>
                </div>
                <p className="mt-3 border-t border-gray-100 pt-2 text-xs text-gray-600">
                  <strong className="text-gray-800">Conseil probant : </strong>
                  {row.gap_note}
                </p>
              </div>
            ))}
          </div>
        ) : null}
      </section>
    </div>
  );
}
