"use client";

import type { ReactNode } from "react";
import { AlertTriangle, CheckCircle2, Quote, ShieldAlert } from "lucide-react";
import type { CaseDeadline, RiskLevel, SupportLevel } from "@/lib/api";

export const INPUT_CLS =
  "w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm text-gray-900 placeholder:text-gray-400 focus:border-accent/60 focus:outline-none";

export function RiskPill({ level }: { level: RiskLevel | string }) {
  const map: Record<string, { label: string; cls: string }> = {
    favorable: {
      label: "Plutôt favorable",
      cls: "border-emerald-600/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-400",
    },
    equilibre: {
      label: "Équilibré / incertain",
      cls: "border-amber-600/30 bg-amber-500/10 text-amber-700 dark:text-amber-300",
    },
    defavorable: {
      label: "Plutôt défavorable",
      cls: "border-red-700/30 bg-red-700/10 text-red-700 dark:text-red-400",
    },
    incertain: {
      label: "À établir",
      cls: "border-gray-300 bg-gray-100 text-gray-700",
    },
  };
  const s = map[level] ?? map.incertain;
  return (
    <span className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${s.cls}`}>
      {s.label}
    </span>
  );
}

export function SupportBadge({ level }: { level: SupportLevel }) {
  const map: Record<SupportLevel, { label: string; cls: string }> = {
    direct: {
      label: "Fondé sur l'extrait",
      cls: "border-accent/30 bg-accent/10 text-accent",
    },
    indirect: {
      label: "Déduction à vérifier",
      cls: "border-gray-300 bg-gray-100 text-gray-700",
    },
    insufficient: {
      label: "Non vérifié",
      cls: "border-amber-600/40 bg-amber-500/10 text-amber-700 dark:text-amber-300",
    },
    contradictory: {
      label: "Contredit l'extrait",
      cls: "border-red-700/30 bg-red-700/10 text-red-700 dark:text-red-400",
    },
  };
  const s = map[level] ?? map.insufficient;
  return (
    <span className={`inline-flex shrink-0 items-center rounded-full border px-2 py-0.5 text-[10px] font-semibold ${s.cls}`}>
      {s.label}
    </span>
  );
}

export function factStatusMeta(status: string): { label: string; cls: string } {
  switch (status) {
    case "etabli":
      return {
        label: "Attesté par pièce",
        cls: "border-emerald-600/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-400",
      };
    case "allegue":
      return {
        label: "Allégué / à corroborer",
        cls: "border-amber-600/30 bg-amber-500/10 text-amber-700 dark:text-amber-300",
      };
    case "conteste":
      return {
        label: "Contesté",
        cls: "border-red-700/30 bg-red-700/10 text-red-700 dark:text-red-400",
      };
    default:
      return {
        label: "Hypothèse",
        cls: "border-gray-300 bg-gray-100 text-gray-600",
      };
  }
}

export function FactStatusPill({ status }: { status: string }) {
  const s = factStatusMeta(status);
  return (
    <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] font-semibold ${s.cls}`}>
      {s.label}
    </span>
  );
}

export function formatDateFr(iso?: string | null): string {
  if (!iso) return "";
  const d = new Date(`${iso.slice(0, 10)}T00:00:00`);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString("fr-FR", { day: "numeric", month: "long", year: "numeric" });
}

export function deadlineBadge(deadline: Pick<CaseDeadline, "status" | "days_left">): { label: string; cls: string; urgent: boolean } {
  const days = deadline.days_left;
  switch (deadline.status) {
    case "depasse":
      return {
        label: days !== null && days !== undefined ? `Délai dépassé (il y a ${Math.abs(days)} j)` : "Délai dépassé",
        cls: "border-red-700/40 bg-red-700/10 text-red-700 dark:text-red-400",
        urgent: true,
      };
    case "urgent":
      return {
        label: days === 0 ? "Échéance aujourd'hui" : `Urgent — J-${days ?? "?"}`,
        cls: "border-red-600/40 bg-red-500/10 text-red-700 dark:text-red-400",
        urgent: true,
      };
    case "proche":
      return {
        label: `Proche — J-${days ?? "?"}`,
        cls: "border-amber-600/40 bg-amber-500/10 text-amber-700 dark:text-amber-300",
        urgent: false,
      };
    case "a_venir":
      return {
        label: days !== null && days !== undefined ? `À venir (J-${days})` : "À venir",
        cls: "border-emerald-600/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-400",
        urgent: false,
      };
    default:
      return {
        label: "Date de départ à confirmer",
        cls: "border-amber-600/40 bg-amber-500/10 text-amber-700 dark:text-amber-300",
        urgent: false,
      };
  }
}

export function DeadlineCard({
  deadline,
  action,
}: {
  deadline: CaseDeadline;
  action?: ReactNode;
}) {
  const b = deadlineBadge(deadline);
  return (
    <div
      className={`print-break-avoid rounded-xl border p-3.5 ${
        b.urgent
          ? "border-red-700/30 bg-red-500/[0.04]"
          : "border-gray-200 bg-white"
      }`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold text-gray-900">{deadline.label}</p>
          <p className="mt-0.5 text-xs text-gray-600">
            {deadline.due_date ? (
              <>
                Date butoir (calendaire) : <span className="font-semibold text-gray-900">{formatDateFr(deadline.due_date)}</span>{" "}
                <span className="text-gray-500">({deadline.due_date})</span>
              </>
            ) : (
              "Date butoir non calculable sans la date de notification / réception."
            )}
          </p>
        </div>
        <span className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${b.cls}`}>
          {b.urgent && <AlertTriangle className="h-3 w-3" />}
          {b.label}
        </span>
      </div>
      {deadline.notes && <p className="mt-2 text-[11px] leading-relaxed text-gray-500">{deadline.notes}</p>}
      {deadline.source_quote && (
        <details className="mt-2 group">
          <summary className="cursor-pointer text-[11px] font-medium text-accent hover:underline">
            Voir le passage source{deadline.source_doc_name ? ` — ${deadline.source_doc_name}` : ""}
          </summary>
          <blockquote className="mt-1.5 rounded-r-lg border-l-2 border-accent bg-gray-50 px-3 py-2 text-xs italic text-gray-700">
            « {deadline.source_quote} »
          </blockquote>
        </details>
      )}
      {action && <div className="mt-2.5 flex flex-wrap items-center gap-2 border-t border-gray-100 pt-2.5">{action}</div>}
    </div>
  );
}

export function QuoteBlock({ quote, source }: { quote: string; source?: string }) {
  if (!quote) return null;
  return (
    <blockquote className="mt-2 rounded-r-lg border-l-2 border-accent/60 bg-gray-50 px-3 py-2 text-xs leading-relaxed text-gray-700">
      <Quote className="mr-1 inline h-3 w-3 text-accent/70" />
      « {quote} »
      {source && <span className="mt-1 block not-italic text-[10px] font-medium text-gray-500">— {source}</span>}
    </blockquote>
  );
}

export function ErrorBanner({ message, onClose }: { message: string; onClose?: () => void }) {
  if (!message) return null;
  return (
    <div className="flex items-start gap-2 rounded-xl border border-red-700/30 bg-red-700/10 px-3.5 py-2.5 text-xs text-red-700 dark:text-red-300">
      <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" />
      <p className="min-w-0 flex-1">{message}</p>
      {onClose && (
        <button type="button" onClick={onClose} className="text-xs font-semibold underline">
          Fermer
        </button>
      )}
    </div>
  );
}

export function InfoNote({ children }: { children: ReactNode }) {
  return (
    <div className="flex items-start gap-2 rounded-xl border border-accent/20 bg-accent-light/60 px-3.5 py-2.5 text-xs text-gray-700">
      <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent" />
      <div className="min-w-0 flex-1 leading-relaxed">{children}</div>
    </div>
  );
}
