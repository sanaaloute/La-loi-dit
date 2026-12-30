"use client";

import { useState } from "react";
import {
  AlertTriangle,
  Brain,
  ChevronDown,
  ExternalLink,
  GitBranch,
  Landmark,
  Layers,
  ListChecks,
  Scale,
  ShieldAlert,
  Swords,
} from "lucide-react";
import type { EvidenceChunk, LegalReasoningChain } from "@/lib/api";
import { RiskPill } from "@/components/case-prep/shared";

/**
 * Structured legal reasoning chain ("chaîne de raisonnement juridique"):
 * renders the auditable IRAC / subsomption plan produced before synthesis —
 * issues, supporting excerpts (linked to real evidence), subsumption, opposing
 * arguments, rebuttals, qualitative risk, hierarchy-of-norms & temporal notes.
 */
export default function LegalReasoningCard({
  chain,
  evidence = [],
}: {
  chain: LegalReasoningChain;
  evidence?: EvidenceChunk[];
}) {
  const [open, setOpen] = useState(false);
  const issueCount = chain.issues?.length ?? 0;
  if (!chain || (issueCount === 0 && !chain.qualification)) return null;

  return (
    <div className="print-break-avoid overflow-hidden rounded-xl border border-accent/20 bg-accent-light/30">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="flex w-full items-center justify-between gap-3 px-3.5 py-2.5 text-left transition-colors hover:bg-accent-light/60"
      >
        <span className="flex min-w-0 flex-wrap items-center gap-2">
          <Brain className="h-4 w-4 shrink-0 text-accent" />
          <span className="text-xs font-semibold text-gray-900">Raisonnement juridique structuré</span>
          <span className="rounded-full border border-accent/20 bg-white px-2 py-0.5 text-[10px] font-medium text-accent">
            {issueCount} point{issueCount > 1 ? "s" : ""} juridique{issueCount > 1 ? "s" : ""}
          </span>
          <span className="hidden text-[11px] text-gray-500 sm:inline">
            Règle → Subsomption → Contre-arguments
          </span>
        </span>
        <ChevronDown className={`h-4 w-4 shrink-0 text-gray-500 transition-transform ${open ? "rotate-180" : ""}`} />
      </button>

      {open && (
        <div className="space-y-3 border-t border-accent/15 bg-white px-3.5 py-3">
          {chain.qualification && (
            <div className="rounded-lg bg-gray-50 px-3 py-2 text-xs leading-relaxed text-gray-700">
              <span className="font-semibold text-gray-900">Qualification du problème : </span>
              {chain.qualification}
            </div>
          )}
          {chain.competence_and_burden && (
            <div className="flex items-start gap-2 rounded-lg border border-gray-200 px-3 py-2 text-xs text-gray-700">
              <Landmark className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent" />
              <span>
                <strong className="font-semibold text-gray-900">Compétence &amp; preuve : </strong>
                {chain.competence_and_burden}
              </span>
            </div>
          )}

          {chain.hierarchy_notes && chain.hierarchy_notes.length > 0 && (
            <div className="rounded-lg border border-accent/15 bg-accent-light/40 px-3 py-2">
              <p className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold text-accent">
                <Scale className="h-3.5 w-3.5" />
                Hiérarchie des normes, versions &amp; temporalité
              </p>
              <ul className="space-y-1 text-[11px] leading-relaxed text-gray-700">
                {chain.hierarchy_notes.map((n, i) => (
                  <li key={i} className="flex gap-1.5">
                    <span className="text-accent">•</span>
                    <span>{n}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          <div className="space-y-2.5">
            {chain.issues.map((iss, idx) => {
              const sources = (iss.rule_indices || [])
                .filter((n) => n >= 1 && n <= (evidence.length || chain.evidence_labels.length))
                .map((n) => ({ n, chunk: evidence[n - 1], label: chain.evidence_labels?.[n - 1] || `Extrait ${n}` }));
              return (
                <div key={idx} className="rounded-xl border border-gray-200 bg-gray-50/60 p-3">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <p className="min-w-0 flex-1 text-xs font-semibold text-gray-900">
                      <span className="mr-1.5 inline-flex h-5 w-5 items-center justify-center rounded-full bg-accent text-[10px] font-bold text-white">
                        {idx + 1}
                      </span>
                      {iss.title}
                    </p>
                    <RiskPill level={iss.risk_level} />
                  </div>

                  {sources.length > 0 && (
                    <div className="mt-2 flex flex-wrap items-center gap-1.5">
                      <span className="text-[10px] font-medium uppercase tracking-wide text-gray-500">Fondements :</span>
                      {sources.map(({ n, chunk, label }) =>
                        chunk?.url ? (
                          <a
                            key={n}
                            href={chunk.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-1 rounded-md border border-accent/25 bg-white px-2 py-0.5 text-[10px] font-medium text-accent hover:bg-accent-light"
                            title={label}
                          >
                            Extrait {n}
                            <ExternalLink className="h-2.5 w-2.5" />
                          </a>
                        ) : (
                          <span
                            key={n}
                            title={label}
                            className="rounded-md border border-gray-200 bg-white px-2 py-0.5 text-[10px] font-medium text-gray-700"
                          >
                            Extrait {n} — {label.slice(0, 40)}
                          </span>
                        ),
                      )}
                    </div>
                  )}

                  <div className="mt-2 space-y-1.5 text-xs leading-relaxed">
                    {iss.subsumption && (
                      <p className="text-gray-800">
                        <span className="font-semibold text-accent">Application (subsomption) : </span>
                        {iss.subsumption}
                      </p>
                    )}
                    {iss.opposing_argument && (
                      <p className="rounded-lg border-l-2 border-amber-500 bg-white px-2.5 py-1.5 text-gray-700">
                        <Swords className="mr-1 inline h-3 w-3 text-amber-600" />
                        <span className="font-semibold text-gray-900">Contre-argument adverse : </span>
                        {iss.opposing_argument}
                      </p>
                    )}
                    {iss.rebuttal && (
                      <p className="rounded-lg border-l-2 border-emerald-500 bg-white px-2.5 py-1.5 text-gray-700">
                        <span className="font-semibold text-emerald-700 dark:text-emerald-400">Réfutation : </span>
                        {iss.rebuttal}
                      </p>
                    )}
                    {iss.risk_note && (
                      <p className="text-[11px] text-gray-500">
                        <strong className="font-medium text-gray-700">Appréciation du risque : </strong>
                        {iss.risk_note}
                      </p>
                    )}
                    {iss.missing_facts && iss.missing_facts.length > 0 && (
                      <p className="flex flex-wrap items-center gap-1.5 text-[11px] text-amber-700 dark:text-amber-300">
                        <AlertTriangle className="h-3 w-3" />
                        <span className="font-medium">Faits à établir :</span>
                        {iss.missing_facts.join(" · ")}
                      </p>
                    )}
                  </div>
                </div>
              );
            })}
          </div>

          {chain.gaps && chain.gaps.length > 0 && (
            <div className="flex items-start gap-2 rounded-lg border border-amber-500/25 bg-amber-500/[0.06] px-3 py-2 text-xs text-gray-700">
              <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-600" />
              <div>
                <p className="font-semibold text-gray-900">Points que les textes indexés ne couvrent pas</p>
                <ul className="mt-0.5 list-disc pl-4">
                  {chain.gaps.map((g, i) => (
                    <li key={i}>{g}</li>
                  ))}
                </ul>
              </div>
            </div>
          )}

          {chain.next_steps && chain.next_steps.length > 0 && (
            <div className="rounded-lg border border-gray-200 px-3 py-2">
              <p className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold text-gray-900">
                <ListChecks className="h-3.5 w-3.5 text-accent" />
                Prochaines actions recommandées
              </p>
              <ul className="space-y-0.5 text-xs text-gray-700">
                {chain.next_steps.map((s, i) => (
                  <li key={i}>
                    {i + 1}. {s}
                  </li>
                ))}
              </ul>
            </div>
          )}

          <p className="flex items-center gap-1 text-[10px] text-gray-400">
            {chain.source === "llm" ? <GitBranch className="h-3 w-3" /> : <Layers className="h-3 w-3" />}
            Ce plan guide la rédaction de la réponse ; seules les sources officielles citées [n] font foi sur le droit.
          </p>
        </div>
      )}
    </div>
  );
}
