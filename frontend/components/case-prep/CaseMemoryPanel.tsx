"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  BookMarked,
  ChevronRight,
  HelpCircle,
  Loader2,
  MessageSquare,
  Plus,
  RefreshCw,
  ShieldAlert,
  Scale,
  Trash2,
  Users,
} from "lucide-react";
import {
  PERSPECTIVE_OPTIONS,
  addFolderMemoryItem,
  deleteFolderMemoryItem,
  patchFolderMemory,
  refreshFolderMemory,
  type CaseMemory,
  type Dossier,
} from "@/lib/api";
import {
  ErrorBanner,
  FactStatusPill,
  INPUT_CLS,
  QuoteBlock,
} from "@/components/case-prep/shared";

export default function CaseMemoryPanel({
  folderId,
  memory,
  onMemory,
  token,
  docs,
}: {
  folderId: string;
  memory: CaseMemory;
  onMemory: (m: CaseMemory) => void;
  token: string;
  docs: Dossier[];
}) {
  const [busy, setBusy] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [factFilter, setFactFilter] = useState<"all" | "etabli" | "allegue">("all");

  // Forms
  const [showFactForm, setShowFactForm] = useState(false);
  const [factText, setFactText] = useState("");
  const [factStatus, setFactStatus] = useState("allegue");
  const [factDocId, setFactDocId] = useState("");
  const [factQuote, setFactQuote] = useState("");

  const [showIssueForm, setShowIssueForm] = useState(false);
  const [issueTitle, setIssueTitle] = useState("");
  const [issueOurs, setIssueOurs] = useState("");
  const [issueTheirs, setIssueTheirs] = useState("");

  const [partyName, setPartyName] = useState("");
  const [partyRole, setPartyRole] = useState("");
  const [notesDraft, setNotesDraft] = useState(memory.strategy_notes.join("\n"));

  useEffect(() => {
    setNotesDraft(memory.strategy_notes.join("\n"));
  }, [memory.strategy_notes, memory.version]);

  async function run<T>(fn: () => Promise<T>, isRefresh = false): Promise<T | undefined> {
    if (saving || busy) return undefined;
    if (isRefresh) setBusy(true);
    else setSaving(true);
    setError(null);
    try {
      return await fn();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Une erreur est survenue.");
      return undefined;
    } finally {
      setSaving(false);
      setBusy(false);
    }
  }

  async function handleRefresh() {
    const res = await run(() => refreshFolderMemory(folderId, token), true);
    if (res) onMemory(res);
  }

  async function handleAddFact() {
    if (!factText.trim()) return;
    const updated = await run(() =>
      addFolderMemoryItem(
        folderId,
        {
          kind: "fact",
          text: factText.trim(),
          status: factStatus,
          ...(factDocId ? { source_doc_id: factDocId } : {}),
          ...(factQuote.trim() ? { source_quote: factQuote.trim() } : {}),
        },
        token,
      ),
    );
    if (updated) {
      onMemory(updated);
      setFactText("");
      setFactQuote("");
      setFactDocId("");
      setShowFactForm(false);
    }
  }

  async function handleAddIssue() {
    if (!issueTitle.trim()) return;
    const updated = await run(() =>
      addFolderMemoryItem(
        folderId,
        {
          kind: "issue",
          title: issueTitle.trim(),
          our_position: issueOurs.trim(),
          opposing_position: issueTheirs.trim(),
        },
        token,
      ),
    );
    if (updated) {
      onMemory(updated);
      setIssueTitle("");
      setIssueOurs("");
      setIssueTheirs("");
      setShowIssueForm(false);
    }
  }

  async function handleAddParty() {
    if (!partyName.trim()) return;
    const updated = await run(() =>
      addFolderMemoryItem(
        folderId,
        { kind: "party", name: partyName.trim(), role: partyRole.trim() },
        token,
      ),
    );
    if (updated) {
      onMemory(updated);
      setPartyName("");
      setPartyRole("");
    }
  }

  async function handleSaveNotes() {
    const lines = notesDraft
      .split("\n")
      .map((l) => l.trim())
      .filter(Boolean);
    const updated = await run(() => patchFolderMemory(folderId, { strategy_notes: lines }, token));
    if (updated) onMemory(updated);
  }

  const provenCount = memory.facts.filter((f) => f.status === "etabli").length;
  const allegedCount = memory.facts.filter((f) => f.status === "allegue").length;
  const filteredFacts = memory.facts.filter((f) =>
    factFilter === "all" ? true : factFilter === "etabli" ? f.status === "etabli" : f.status !== "etabli",
  );
  const dropped = Number(memory.extraction_stats?.dropped_ungrounded ?? 0);

  return (
    <div className="space-y-5">
      {/* Header card */}
      <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-panel">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="max-w-2xl">
            <h3 className="flex items-center gap-2 text-base font-semibold text-gray-900">
              <BookMarked className="h-4 w-4 text-accent" />
              Mémoire d'affaire persistante
            </h3>
            <p className="mt-1 text-xs leading-relaxed text-gray-600">
              Cette mémoire survit aux conversations et aux redémarrages. Chaque fait extrait des pièces est lié à une
              citation mot à mot vérifiée. Les déclarations orales/chat restent marquées « Allégué » tant qu'aucune
              pièce ne les corrobore.
            </p>
          </div>
          <button
            type="button"
            onClick={() => void handleRefresh()}
            disabled={busy}
            className="flex items-center gap-2 rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-white transition-colors hover:bg-accent-hover disabled:opacity-50"
          >
            {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
            {busy ? "Extraction et vérification des citations…" : "Analyser / enrichir depuis les pièces"}
          </button>
        </div>

        <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-xl border border-gray-200 bg-gray-50 p-3">
            <p className="text-lg font-bold text-gray-900">{provenCount}</p>
            <p className="text-[11px] text-gray-500">Faits attestés par pièce</p>
          </div>
          <div className="rounded-xl border border-gray-200 bg-gray-50 p-3">
            <p className="text-lg font-bold text-gray-900">{allegedCount}</p>
            <p className="text-[11px] text-gray-500">Allégations à corroborer</p>
          </div>
          <div className="rounded-xl border border-gray-200 bg-gray-50 p-3">
            <p className="text-lg font-bold text-gray-900">{memory.chronology.length}</p>
            <p className="text-[11px] text-gray-500">Repères de chronologie</p>
          </div>
          <div className="rounded-xl border border-gray-200 bg-gray-50 p-3">
            <p className="text-lg font-bold text-gray-900">{memory.evidence_index.length}</p>
            <p className="text-[11px] text-gray-500">Pièces indexées</p>
          </div>
        </div>

        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-gray-100 pt-4">
          <label className="flex flex-wrap items-center gap-2 text-xs font-medium text-gray-700">
            Votre position dans l'affaire :
            <select
              value={memory.perspective}
              onChange={async (e) => {
                const updated = await run(() => patchFolderMemory(folderId, { perspective: e.target.value }, token));
                if (updated) onMemory(updated);
              }}
              className="rounded-lg border border-gray-300 bg-white px-2.5 py-1.5 text-xs text-gray-900"
            >
              {PERSPECTIVE_OPTIONS.map((p) => (
                <option key={p.value} value={p.value}>
                  {p.label}
                </option>
              ))}
            </select>
          </label>
          <span className="text-[11px] text-gray-400">
            Mémoire v{memory.version}
            {memory.updated_at ? ` · mise à jour le ${new Date(memory.updated_at).toLocaleString("fr-FR")}` : ""}
          </span>
        </div>

        {busy && (
          <p className="mt-3 rounded-xl bg-accent-light px-3 py-2 text-xs text-accent-foreground">
            Le moteur relit vos pièces et vérifie chaque citation proposée par l'IA avant de l'admettre. Toute affirmation
            dont le passage source n'existe pas dans la pièce est écartée automatiquement.
          </p>
        )}
        {dropped > 0 && (
          <p className="mt-3 flex items-center gap-2 rounded-xl border border-emerald-600/20 bg-emerald-500/[0.06] px-3 py-2 text-xs text-gray-700">
            <ShieldAlert className="h-3.5 w-3.5 shrink-0 text-emerald-600" />
            Contrôle anti-hallucination : <strong>{dropped}</strong> proposition(s) de l'IA sans citation retrouvée dans
            les pièces ont été écartées.
          </p>
        )}
      </div>

      <ErrorBanner message={error ?? ""} />

      {/* Conflicts between documents */}
      {memory.conflicts.length > 0 && (
        <div className="rounded-2xl border border-amber-500/40 bg-amber-500/[0.06] p-4">
          <h4 className="flex items-center gap-2 text-sm font-semibold text-amber-800 dark:text-amber-300">
            <ShieldAlert className="h-4 w-4" />
            Divergences détectées entre pièces ({memory.conflicts.length})
          </h4>
          <p className="mt-0.5 text-xs text-gray-600">
            Résolvez ces écarts avant l'audience : un avocat adverse ne manquera pas de les relever.
          </p>
          <div className="mt-3 space-y-3">
            {memory.conflicts.map((c) => (
              <div key={c.id} className="rounded-xl border border-amber-500/30 bg-white p-3.5">
                <p className="text-xs font-semibold text-gray-900">{c.topic}</p>
                <div className="mt-2 grid gap-2 sm:grid-cols-2">
                  <QuoteBlock quote={c.quote_a} source={c.doc_a_name} />
                  <QuoteBlock quote={c.quote_b} source={c.doc_b_name} />
                </div>
                <p className="mt-2 text-xs text-gray-600">{c.note}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Parties */}
      <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-panel">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h4 className="flex items-center gap-2 text-sm font-semibold text-gray-900">
            <Users className="h-4 w-4 text-accent" />
            Parties identifiées ({memory.parties.length})
          </h4>
        </div>
        {memory.parties.length > 0 ? (
          <div className="mt-3 flex flex-wrap gap-2">
            {memory.parties.map((p) => (
              <span
                key={p.id}
                className="inline-flex items-center gap-2 rounded-full border border-gray-200 bg-gray-50 px-3 py-1 text-xs text-gray-800"
              >
                <strong className="font-semibold">{p.name}</strong>
                {p.role && <span className="text-gray-500">· {p.role}</span>}
              </span>
            ))}
          </div>
        ) : (
          <p className="mt-2 text-xs text-gray-500">Aucune partie identifiée pour l'instant.</p>
        )}
        <div className="mt-3 flex flex-wrap gap-2">
          <input
            value={partyName}
            onChange={(e) => setPartyName(e.target.value)}
            placeholder="Nom ou dénomination"
            aria-label="Nom de la partie"
            className={`${INPUT_CLS} max-w-xs flex-1`}
          />
          <input
            value={partyRole}
            onChange={(e) => setPartyRole(e.target.value)}
            placeholder="Rôle (ex. bailleur, employeur…)"
            aria-label="Rôle de la partie"
            className={`${INPUT_CLS} max-w-xs flex-1`}
          />
          <button
            type="button"
            onClick={() => void handleAddParty()}
            disabled={saving || !partyName.trim()}
            className="flex items-center gap-1.5 rounded-lg border border-accent/30 bg-accent-light px-3 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-light/70 disabled:opacity-50"
          >
            <Plus className="h-3.5 w-3.5" /> Ajouter
          </button>
        </div>
      </div>

      {/* Facts */}
      <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-panel">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <h4 className="text-sm font-semibold text-gray-900">Faits du dossier ({memory.facts.length})</h4>
            <div className="flex rounded-lg border border-gray-200 bg-gray-50 p-0.5 text-[11px]">
              {(
                [
                  { k: "all", label: "Tous" },
                  { k: "etabli", label: "Attestés par pièce" },
                  { k: "allegue", label: "Allégués / à vérifier" },
                ] as const
              ).map((f) => (
                <button
                  key={f.k}
                  type="button"
                  onClick={() => setFactFilter(f.k)}
                  className={`rounded-md px-2 py-1 font-medium ${
                    factFilter === f.k ? "bg-accent text-white" : "text-gray-600"
                  }`}
                >
                  {f.label}
                </button>
              ))}
            </div>
          </div>
          <button
            type="button"
            onClick={() => setShowFactForm((v) => !v)}
            className="flex items-center gap-1.5 rounded-lg border border-accent/30 px-3 py-1.5 text-xs font-semibold text-accent hover:bg-accent-light"
          >
            <Plus className="h-3.5 w-3.5" /> Ajouter un fait
          </button>
        </div>

        {showFactForm && (
          <div className="mt-3 space-y-2.5 rounded-xl border border-accent/20 bg-accent-light/30 p-3.5">
            <textarea
              value={factText}
              onChange={(e) => setFactText(e.target.value)}
              rows={2}
              placeholder="Décrivez précisément le fait (qui, quoi, quand, combien)…"
              aria-label="Texte du fait"
              className={INPUT_CLS}
            />
            <div className="grid gap-2 sm:grid-cols-2">
              <select
                value={factStatus}
                onChange={(e) => setFactStatus(e.target.value)}
                aria-label="Nature de ce fait"
                className={INPUT_CLS}
              >
                <option value="allegue">Allégué / déclaré par moi (à corroborer)</option>
                <option value="etabli">Attesté par la pièce citée ci-dessous</option>
              </select>
              <select
                value={factDocId}
                onChange={(e) => setFactDocId(e.target.value)}
                aria-label="Pièce source (optionnel)"
                className={INPUT_CLS}
              >
                <option value="">Aucune pièce liée (déclaration personnelle)</option>
                {docs.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </select>
            </div>
            {factDocId && (
              <input
                value={factQuote}
                onChange={(e) => setFactQuote(e.target.value)}
                placeholder="Collez l'extrait exact (mot à mot) de la pièce qui prouve ce fait"
                aria-label="Citation exacte de la pièce"
                className={INPUT_CLS}
              />
            )}
            <p className="text-[11px] text-gray-500">
              Si vous citez une pièce, l'extrait est vérifié mot à mot dans le document : une citation inventée est refusée.
            </p>
            <button
              type="button"
              onClick={() => void handleAddFact()}
              disabled={saving || !factText.trim()}
              className="rounded-lg bg-accent px-4 py-2 text-xs font-semibold text-white hover:bg-accent-hover disabled:opacity-50"
            >
              Enregistrer dans la mémoire
            </button>
          </div>
        )}

        <div className="mt-3 space-y-2.5">
          {filteredFacts.length === 0 ? (
            <p className="rounded-xl bg-gray-50 px-4 py-4 text-center text-xs text-gray-500">
              Aucun fait dans cette catégorie. Déposez des pièces ou ajoutez vos propres éléments factuels.
            </p>
          ) : (
            filteredFacts.map((f) => (
              <div key={f.id} className="print-break-avoid rounded-xl border border-gray-200 bg-gray-50/50 p-3.5">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <FactStatusPill status={f.status} />
                      {f.origin === "chat" && (
                        <span className="inline-flex items-center gap-1 rounded-full bg-accent/10 px-2 py-0.5 text-[10px] font-medium text-accent">
                          <MessageSquare className="h-2.5 w-2.5" /> Dit en chat
                        </span>
                      )}
                      {f.source_doc_name && (
                        <span className="text-[11px] font-medium text-gray-500">Pièce : {f.source_doc_name}</span>
                      )}
                    </div>
                    <p className="mt-1.5 text-sm leading-relaxed text-gray-800">{f.text}</p>
                    {f.source_quote && <QuoteBlock quote={f.source_quote} />}
                  </div>
                  <button
                    type="button"
                    onClick={async () => {
                      const updated = await run(() => deleteFolderMemoryItem(folderId, "fact", f.id, token));
                      if (updated) onMemory(updated);
                    }}
                    title="Retirer ce fait de la mémoire"
                    aria-label="Retirer ce fait"
                    className="rounded-lg p-1.5 text-gray-400 hover:bg-red-50 hover:text-red-700"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            ))
          )}
        </div>
      </div>

      {/* Issues (points juridiques) */}
      <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-panel">
        <div className="flex items-center justify-between gap-2">
          <h4 className="flex items-center gap-2 text-sm font-semibold text-gray-900">
            <Scale className="h-4 w-4 text-gold" />
            Points juridiques &amp; moyens suivis ({memory.issues.length})
          </h4>
          <button
            type="button"
            onClick={() => setShowIssueForm((v) => !v)}
            className="flex items-center gap-1 rounded-lg border border-accent/30 px-2.5 py-1 text-xs font-semibold text-accent hover:bg-accent-light"
          >
            <Plus className="h-3 w-3" /> Ajouter un moyen / point
          </button>
        </div>
        {showIssueForm && (
          <div className="mt-3 space-y-2 rounded-xl border border-gray-200 bg-gray-50 p-3.5">
            <input
              value={issueTitle}
              onChange={(e) => setIssueTitle(e.target.value)}
              placeholder="Intitulé du point juridique (ex. Non-respect du délai de préavis)"
              aria-label="Titre du point juridique"
              className={INPUT_CLS}
            />
            <textarea
              value={issueOurs}
              onChange={(e) => setIssueOurs(e.target.value)}
              rows={2}
              placeholder="Notre position / argumentaire"
              aria-label="Notre position"
              className={INPUT_CLS}
            />
            <textarea
              value={issueTheirs}
              onChange={(e) => setIssueTheirs(e.target.value)}
              rows={2}
              placeholder="Position / argument adverse anticipé"
              aria-label="Position adverse"
              className={INPUT_CLS}
            />
            <button
              type="button"
              onClick={() => void handleAddIssue()}
              disabled={saving || !issueTitle.trim()}
              className="rounded-lg bg-accent px-4 py-2 text-xs font-semibold text-white disabled:opacity-50"
            >
              Ajouter à la mémoire
            </button>
          </div>
        )}
        {memory.issues.length === 0 ? (
          <p className="mt-2 text-xs text-gray-500">
            Les points juridiques sont extraits lors de l'analyse IA des pièces (« Analyser / enrichir depuis les pièces »).
          </p>
        ) : (
          <div className="mt-3 space-y-2.5">
            {memory.issues.map((iss) => (
              <div key={iss.id} className="rounded-xl border border-gray-200 p-3.5">
                <div className="flex items-start justify-between gap-2">
                  <p className="text-sm font-semibold text-gray-900">{iss.title}</p>
                  <button
                    type="button"
                    onClick={async () => {
                      const updated = await run(() => deleteFolderMemoryItem(folderId, "issue", iss.id, token));
                      if (updated) onMemory(updated);
                    }}
                    aria-label="Supprimer ce point"
                    className="rounded p-1 text-gray-400 hover:text-red-700"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
                <div className="mt-2 grid gap-2 text-xs sm:grid-cols-2">
                  <p className="rounded-lg bg-emerald-500/[0.06] p-2 text-gray-700">
                    <strong className="block text-emerald-700 dark:text-emerald-400">Notre position</strong>
                    {iss.our_position || "À formuler"}
                  </p>
                  <p className="rounded-lg bg-amber-500/[0.07] p-2 text-gray-700">
                    <strong className="block text-amber-700 dark:text-amber-300">Position adverse anticipée</strong>
                    {iss.opposing_position || "À anticiper"}
                  </p>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Open questions */}
      {memory.open_questions.length > 0 && (
        <div className="rounded-2xl border border-accent/20 bg-accent-light/40 p-5">
          <h4 className="flex items-center gap-2 text-sm font-semibold text-gray-900">
            <HelpCircle className="h-4 w-4 text-accent" />
            Questions à éclaircir pour renforcer votre dossier ({memory.open_questions.length})
          </h4>
          <p className="mt-1 text-xs text-gray-600">
            Ce sont les informations manquantes détectées dans la mémoire du dossier. Répondez-y pour ne pas être pris au dépourvu.
          </p>
          <ul className="mt-3 space-y-2">
            {memory.open_questions.map((q, i) => (
              <li key={i} className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-white px-3.5 py-2.5 text-xs text-gray-800 shadow-sm">
                <span className="min-w-0 flex-1">{q}</span>
                <Link
                  href={`/recherche?dossier=${encodeURIComponent(folderId)}&q=${encodeURIComponent(q)}`}
                  className="inline-flex items-center gap-1 font-medium text-accent hover:underline"
                >
                  Approfondir <ChevronRight className="h-3 w-3" />
                </Link>
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Strategy notes (user-only, never wiped by refresh) */}
      <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-panel">
        <h4 className="text-sm font-semibold text-gray-900">Mes notes de stratégie (conservées à chaque mise à jour)</h4>
        <p className="mt-0.5 text-xs text-gray-500">Une note par ligne. Seul vous pouvez modifier ce bloc.</p>
        <textarea
          value={notesDraft}
          onChange={(e) => setNotesDraft(e.target.value)}
          rows={4}
          placeholder={"Ex. Ne jamais reconnaître la dette sans reçu.\nEx. Insister sur la date de notification du 12 mars."}
          aria-label="Notes de stratégie"
          className={`${INPUT_CLS} mt-3`}
        />
        <button
          type="button"
          onClick={() => void handleSaveNotes()}
          disabled={saving}
          className="mt-2.5 rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-white hover:bg-accent-hover disabled:opacity-50"
        >
          Enregistrer mes notes
        </button>
      </div>
    </div>
  );
}
