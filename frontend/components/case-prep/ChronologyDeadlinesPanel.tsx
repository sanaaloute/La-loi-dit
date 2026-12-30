"use client";

import { useState } from "react";
import {
  AlertTriangle,
  CalendarClock,
  CalendarDays,
  Clock,
  Loader2,
  Plus,
  Trash2,
} from "lucide-react";
import {
  addFolderMemoryItem,
  calculateDeadline,
  deleteFolderMemoryItem,
  type CaseDeadline,
  type CaseMemory,
} from "@/lib/api";
import {
  DeadlineCard,
  ErrorBanner,
  FactStatusPill,
  INPUT_CLS,
  QuoteBlock,
  formatDateFr,
} from "@/components/case-prep/shared";

export default function ChronologyDeadlinesPanel({
  folderId,
  memory,
  onMemory,
  token,
}: {
  folderId: string;
  memory: CaseMemory;
  onMemory: (m: CaseMemory) => void;
  token: string;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Calculator
  const [calcStart, setCalcStart] = useState("");
  const [calcDur, setCalcDur] = useState(15);
  const [calcUnit, setCalcUnit] = useState<"days" | "weeks" | "months">("days");
  const [calcResult, setCalcResult] = useState<{ value: string; explanation: string } | null>(null);
  const [calcSavingLabel, setCalcSavingLabel] = useState("");

  // Manual deadline
  const [manualLabel, setManualLabel] = useState("");
  const [manualDue, setManualDue] = useState("");

  // Manual chronology event
  const [evDate, setEvDate] = useState("");
  const [evDesc, setEvDesc] = useState("");
  const [showEvForm, setShowEvForm] = useState(false);
  const [chronOrder, setChronOrder] = useState<"asc" | "desc">("asc");

  // Confirm start date per deadline
  const [startDrafts, setStartDrafts] = useState<Record<string, string>>({});

  async function guard<T>(fn: () => Promise<T>): Promise<T | undefined> {
    if (busy) return undefined;
    setBusy(true);
    setError(null);
    try {
      return await fn();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Une erreur est survenue.");
      return undefined;
    } finally {
      setBusy(false);
    }
  }

  async function runCalc() {
    if (!calcStart || calcDur < 0) return;
    const res = await guard(() => calculateDeadline(calcStart, calcDur, calcUnit, token));
    if (res && typeof res.value === "string") {
      setCalcResult({ value: res.value, explanation: res.explanation });
      setCalcSavingLabel(`Échéance de ${calcDur} ${calcUnit === "days" ? "jours" : calcUnit === "weeks" ? "semaines" : "mois"}`);
    }
  }

  async function saveCalcDeadline() {
    if (!calcResult || !calcSavingLabel.trim()) return;
    const updated = await guard(() =>
      addFolderMemoryItem(
        folderId,
        {
          kind: "deadline",
          label: calcSavingLabel.trim(),
          start_date: calcStart,
          duration_value: calcDur,
          duration_unit: calcUnit,
          notes: calcResult.explanation,
        },
        token,
      ),
    );
    if (updated) {
      onMemory(updated);
      setCalcResult(null);
    }
  }

  async function confirmStartForDeadline(dl: CaseDeadline) {
    const s = startDrafts[dl.id];
    if (!s) return;
    const updated = await guard(async () => {
      await addFolderMemoryItem(
        folderId,
        {
          kind: "deadline",
          label: dl.label,
          start_date: s,
          duration_value: dl.duration_value ?? 1,
          duration_unit: dl.duration_unit || "days",
          source_doc_id: dl.source_doc_id || undefined,
          source_quote: dl.source_quote || undefined,
          notes: dl.notes || `Échéance calculée à partir de la date de départ confirmée (${s}).`,
        },
        token,
      );
      return deleteFolderMemoryItem(folderId, "deadline", dl.id, token);
    });
    if (updated) {
      onMemory(updated);
      setStartDrafts((prev) => {
        const next = { ...prev };
        delete next[dl.id];
        return next;
      });
    }
  }

  const deadlines = [...memory.deadlines];
  const urgentCount = deadlines.filter((d) => d.status === "depasse" || d.status === "urgent").length;
  const confirmNeeded = deadlines.filter((d) => d.status === "date_depart_a_confirmer").length;

  const events = [...memory.chronology].sort((a, b) => {
    const da = a.date_iso || "9999";
    const db = b.date_iso || "9999";
    return chronOrder === "asc" ? da.localeCompare(db) : db.localeCompare(da);
  });

  return (
    <div className="space-y-5">
      {urgentCount > 0 && (
        <div className="flex items-start gap-3 rounded-2xl border border-red-700/40 bg-red-700/10 p-4">
          <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-red-700 dark:text-red-400" />
          <div className="text-xs leading-relaxed text-gray-800">
            <p className="text-sm font-semibold text-red-700 dark:text-red-400">
              Alerte délais : {urgentCount} échéance(s) dépassée(s) ou imminente(s)
            </p>
            <p className="mt-1 text-gray-700">
              Un délai manqué peut entraîner la perte d'un recours ou l'exécution forcée d'une décision. Vérifiez
              immédiatement la date de notification sur l'acte original et contactez un avocat ou le greffe du tribunal
              avant tout déplacement.
            </p>
          </div>
        </div>
      )}

      {/* Deterministic deadline calculator */}
      <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-panel">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h4 className="flex items-center gap-2 text-sm font-semibold text-gray-900">
              <CalendarClock className="h-4 w-4 text-accent" />
              Calculatrice d'échéances (calcul calendaire exact)
            </h4>
            <p className="mt-0.5 text-xs text-gray-500">
              Le calcul est fait par le serveur (jamais à la tête de l'IA). Confirmez toujours la règle de compte des
              jours (francs / ouvrables, prorogation les jours fériés) dans le texte applicable.
            </p>
          </div>
        </div>
        <div className="mt-3 grid gap-3 sm:grid-cols-[1fr_8rem_10rem_auto]">
          <label className="text-xs text-gray-600">
            Date de départ (notification / réception)
            <input
              type="date"
              value={calcStart}
              onChange={(e) => setCalcStart(e.target.value)}
              className={`${INPUT_CLS} mt-1`}
            />
          </label>
          <label className="text-xs text-gray-600">
            Durée
            <input
              type="number"
              min={0}
              max={3650}
              value={calcDur}
              onChange={(e) => setCalcDur(Number(e.target.value))}
              className={`${INPUT_CLS} mt-1`}
            />
          </label>
          <label className="text-xs text-gray-600">
            Unité
            <select
              value={calcUnit}
              onChange={(e) => setCalcUnit(e.target.value as "days" | "weeks" | "months")}
              className={`${INPUT_CLS} mt-1`}
            >
              <option value="days">Jours</option>
              <option value="weeks">Semaines</option>
              <option value="months">Mois</option>
            </select>
          </label>
          <div className="flex items-end">
            <button
              type="button"
              onClick={() => void runCalc()}
              disabled={busy || !calcStart}
              className="flex w-full items-center justify-center gap-2 rounded-xl bg-accent px-4 py-2 text-sm font-semibold text-white hover:bg-accent-hover disabled:opacity-50"
            >
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : "Calculer"}
            </button>
          </div>
        </div>

        {calcResult && (
          <div className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-accent/25 bg-accent-light/50 p-3.5">
            <div className="min-w-0 flex-1">
              <p className="text-sm font-semibold text-gray-900">Échéance : {formatDateFr(calcResult.value)} ({calcResult.value})</p>
              <p className="mt-0.5 text-[11px] text-gray-600">{calcResult.explanation}</p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <input
                value={calcSavingLabel}
                onChange={(e) => setCalcSavingLabel(e.target.value)}
                aria-label="Intitulé de l'échéance à enregistrer"
                className="rounded-lg border border-gray-300 bg-white px-2.5 py-1.5 text-xs text-gray-900"
              />
              <button
                type="button"
                onClick={() => void saveCalcDeadline()}
                disabled={busy || !calcSavingLabel.trim()}
                className="rounded-lg bg-accent px-3 py-1.5 text-xs font-semibold text-white hover:bg-accent-hover disabled:opacity-50"
              >
                Enregistrer au dossier
              </button>
            </div>
          </div>
        )}

        {/* Quick manual fixed-date deadline */}
        <div className="mt-4 flex flex-wrap items-end gap-2 border-t border-gray-100 pt-4">
          <input
            value={manualLabel}
            onChange={(e) => setManualLabel(e.target.value)}
            placeholder="Intitulé (ex. Conclusions en réplique à déposer)"
            aria-label="Intitulé de l'échéance manuelle"
            className={`${INPUT_CLS} min-w-[200px] flex-1`}
          />
          <input
            type="date"
            value={manualDue}
            onChange={(e) => setManualDue(e.target.value)}
            aria-label="Date butoir"
            className={`${INPUT_CLS} w-44`}
          />
          <button
            type="button"
            onClick={async () => {
              const updated = await guard(() =>
                addFolderMemoryItem(
                  folderId,
                  { kind: "deadline", label: manualLabel.trim(), due_date: manualDue },
                  token,
                ),
              );
              if (updated) {
                onMemory(updated);
                setManualLabel("");
                setManualDue("");
              }
            }}
            disabled={busy || !manualLabel.trim() || !manualDue}
            className="flex items-center gap-1.5 rounded-xl border border-accent/30 bg-accent-light px-3.5 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-light/70 disabled:opacity-50"
          >
            <Plus className="h-3.5 w-3.5" /> Ajouter une date butoir
          </button>
        </div>
      </div>

      <ErrorBanner message={error ?? ""} />

      {/* Deadlines list */}
      <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-panel">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h4 className="flex items-center gap-2 text-sm font-semibold text-gray-900">
            <Clock className="h-4 w-4 text-gold" />
            Échéances du dossier ({deadlines.length})
          </h4>
          {confirmNeeded > 0 && (
            <span className="rounded-full bg-amber-500/15 px-2.5 py-0.5 text-[11px] font-medium text-amber-700 dark:text-amber-300">
              {confirmNeeded} délai(s) en attente de date de notification
            </span>
          )}
        </div>
        {deadlines.length === 0 ? (
          <p className="rounded-xl bg-gray-50 px-4 py-4 text-xs text-gray-500">
            Aucun délai détecté dans vos pièces pour le moment. Ajoutez une date butoir ci-dessus ou téléversez vos actes.
          </p>
        ) : (
          <div className="space-y-3">
            {deadlines.map((dl) => (
              <div key={dl.id}>
                <DeadlineCard
                  deadline={dl}
                  action={
                    <>
                      <button
                        type="button"
                        onClick={async () => {
                          const updated = await guard(() =>
                            deleteFolderMemoryItem(folderId, "deadline", dl.id, token),
                          );
                          if (updated) onMemory(updated);
                        }}
                        className="inline-flex items-center gap-1 text-[11px] font-medium text-red-700 hover:underline dark:text-red-400"
                      >
                        <Trash2 className="h-3 w-3" /> Retirer
                      </button>
                      <span className="text-[10px] text-gray-400">Méthode : {dl.method}</span>
                    </>
                  }
                />
                {dl.status === "date_depart_a_confirmer" && dl.duration_value && (
                  <div className="mt-1 flex flex-wrap items-center gap-2 rounded-b-xl bg-amber-500/[0.07] px-3 py-2 text-xs text-gray-700">
                    <span>
                      Durée de <strong>{dl.duration_value}</strong>{" "}
                      {dl.duration_unit === "months" ? "mois" : dl.duration_unit === "weeks" ? "semaines" : "jours"} à
                      partir du :
                    </span>
                    <input
                      type="date"
                      value={startDrafts[dl.id] || ""}
                      onChange={(e) => setStartDrafts((prev) => ({ ...prev, [dl.id]: e.target.value }))}
                      aria-label="Date de notification ou de réception"
                      className="rounded-lg border border-gray-300 bg-white px-2 py-1 text-xs"
                    />
                    <button
                      type="button"
                      onClick={() => void confirmStartForDeadline(dl)}
                      disabled={busy || !startDrafts[dl.id]}
                      className="rounded-lg bg-accent px-2.5 py-1 text-[11px] font-semibold text-white disabled:opacity-50"
                    >
                      Calculer l'échéance exacte
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Chronology */}
      <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-panel">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h4 className="flex items-center gap-2 text-sm font-semibold text-gray-900">
              <CalendarDays className="h-4 w-4 text-accent" />
              Chronologie factuelle sourcée ({events.length} repères)
            </h4>
            <p className="mt-0.5 text-xs text-gray-500">
              Chaque événement renvoie à la pièce et au passage exact qui le mentionne — votre colonne vertébrale en plaidoirie.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <div className="flex rounded-lg border border-gray-200 bg-gray-50 p-0.5 text-[11px]">
              <button
                type="button"
                onClick={() => setChronOrder("asc")}
                className={`rounded-md px-2 py-1 font-medium ${chronOrder === "asc" ? "bg-accent text-white" : "text-gray-600"}`}
              >
                Plus ancien → récent
              </button>
              <button
                type="button"
                onClick={() => setChronOrder("desc")}
                className={`rounded-md px-2 py-1 font-medium ${chronOrder === "desc" ? "bg-accent text-white" : "text-gray-600"}`}
              >
                Plus récent → ancien
              </button>
            </div>
            <button
              type="button"
              onClick={() => setShowEvForm((v) => !v)}
              className="flex items-center gap-1 rounded-lg border border-accent/30 px-2.5 py-1.5 text-xs font-semibold text-accent hover:bg-accent-light"
            >
              <Plus className="h-3 w-3" /> Événement
            </button>
          </div>
        </div>

        {showEvForm && (
          <div className="mt-3 flex flex-wrap items-end gap-2 rounded-xl border border-gray-200 bg-gray-50 p-3">
            <input
              type="date"
              value={evDate}
              onChange={(e) => setEvDate(e.target.value)}
              aria-label="Date de l'événement"
              className={`${INPUT_CLS} w-44`}
            />
            <input
              value={evDesc}
              onChange={(e) => setEvDesc(e.target.value)}
              placeholder="Description de l'événement"
              aria-label="Description de l'événement"
              className={`${INPUT_CLS} min-w-[200px] flex-1`}
            />
            <button
              type="button"
              onClick={async () => {
                const updated = await guard(() =>
                  addFolderMemoryItem(
                    folderId,
                    { kind: "chronology", date_iso: evDate || undefined, date_label: evDate, description: evDesc.trim() },
                    token,
                  ),
                );
                if (updated) {
                  onMemory(updated);
                  setEvDate("");
                  setEvDesc("");
                  setShowEvForm(false);
                }
              }}
              disabled={busy || !evDesc.trim()}
              className="rounded-lg bg-accent px-3 py-2 text-xs font-semibold text-white disabled:opacity-50"
            >
              Ajouter
            </button>
          </div>
        )}

        {events.length === 0 ? (
          <p className="mt-3 rounded-xl bg-gray-50 px-4 py-4 text-xs text-gray-500">
            Aucune date datée repérée. Ajoutez des pièces datées ou un événement manuellement.
          </p>
        ) : (
          <ol className="relative mt-5 space-y-4 border-l-2 border-accent/20 pl-5">
            {events.map((ev) => {
              const isUser = ev.origin === "user" || ev.status === "allegue";
              return (
                <li key={ev.id} className="print-break-avoid relative">
                  <span
                    className={`absolute -left-[29px] top-1.5 h-3 w-3 rounded-full border-2 border-white ${
                      isUser ? "bg-amber-500" : "bg-accent"
                    }`}
                  />
                  <div className="rounded-xl border border-gray-200 bg-gray-50/50 p-3.5">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="rounded-md bg-accent px-2 py-0.5 text-xs font-bold text-white">
                          {ev.date_iso || ev.date_label}
                        </span>
                        {ev.date_iso && (
                          <span className="text-[11px] text-gray-500">{formatDateFr(ev.date_iso)}</span>
                        )}
                        {ev.origin === "chat" || ev.status === "allegue" ? (
                          <FactStatusPill status="allegue" />
                        ) : null}
                      </div>
                      <button
                        type="button"
                        onClick={async () => {
                          const updated = await guard(() =>
                            deleteFolderMemoryItem(folderId, "chronology", ev.id, token),
                          );
                          if (updated) onMemory(updated);
                        }}
                        aria-label="Supprimer cet événement"
                        className="rounded p-1 text-gray-400 hover:text-red-700"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                    <p className="mt-2 text-sm leading-relaxed text-gray-800">{ev.description}</p>
                    {ev.significance && (
                      <p className="mt-1.5 text-[11px] font-medium text-amber-700 dark:text-amber-300">
                        Portée : {ev.significance}
                      </p>
                    )}
                    {ev.source_doc_name && (
                      <p className="mt-1 text-[11px] text-gray-500">Source : {ev.source_doc_name}</p>
                    )}
                    {ev.source_quote && <QuoteBlock quote={ev.source_quote} />}
                  </div>
                </li>
              );
            })}
          </ol>
        )}
      </div>
    </div>
  );
}
