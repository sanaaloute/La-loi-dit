"use client";

import { useEffect, useState } from "react";
import {
  AlertTriangle,
  BookOpen,
  Check,
  CheckCircle2,
  ClipboardCheck,
  Copy,
  ExternalLink,
  FileWarning,
  FolderPlus,
  Gavel,
  HelpCircle,
  ListChecks,
  Loader2,
  MessageSquare,
  Printer,
  Scale,
  Send,
  ShieldAlert,
  Swords,
  UserCheck,
} from "lucide-react";
import {
  generateFolderHearingKit,
  sendHearingSimulationTurn,
  startHearingSimulation,
  triageFolderDocument,
  uploadDossier,
  type CaseMemory,
  type DocumentTriage,
  type Dossier,
  type HearingKit,
  type SimulationTurnResult,
} from "@/lib/api";
import {
  DeadlineCard,
  ErrorBanner,
  INPUT_CLS,
  deadlineBadge,
} from "@/components/case-prep/shared";

type ToolKey = "kit" | "sim" | "triage";

interface ChatItem {
  id: string;
  role: "assistant" | "user";
  text: string;
  result?: SimulationTurnResult;
}

export default function HearingPrepPanel({
  folderId,
  memory,
  token,
  docs,
  initialTool = "kit",
  onDocumentsChanged,
}: {
  folderId: string;
  memory: CaseMemory;
  token: string;
  docs: Dossier[];
  initialTool?: ToolKey;
  onDocumentsChanged?: () => void;
}) {
  const [tool, setTool] = useState<ToolKey>(initialTool);

  useEffect(() => {
    setTool(initialTool);
  }, [initialTool]);

  // --- Kit state ---
  const [kit, setKit] = useState<HearingKit | null>(null);
  const [kitLoading, setKitLoading] = useState(false);
  const [kitError, setKitError] = useState<string | null>(null);
  const [checkedPieces, setCheckedPieces] = useState<Record<string, boolean>>({});

  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(`yawoto.hearingkit.checked.${folderId}`);
      if (raw) setCheckedPieces(JSON.parse(raw) as Record<string, boolean>);
    } catch {}
  }, [folderId]);

  function togglePiece(key: string) {
    setCheckedPieces((prev) => {
      const next = { ...prev, [key]: !prev[key] };
      try {
        window.localStorage.setItem(`yawoto.hearingkit.checked.${folderId}`, JSON.stringify(next));
      } catch {}
      return next;
    });
  }

  async function generateKit() {
    if (kitLoading) return;
    setKitLoading(true);
    setKitError(null);
    try {
      setKit(await generateFolderHearingKit(folderId, token));
    } catch (err) {
      setKitError(err instanceof Error ? err.message : "Génération du kit impossible.");
    } finally {
      setKitLoading(false);
    }
  }

  // --- Simulation state ---
  const [simRole, setSimRole] = useState<"juge" | "partie_adverse">("juge");
  const [simSession, setSimSession] = useState<string | null>(null);
  const [simItems, setSimItems] = useState<ChatItem[]>([]);
  const [simDone, setSimDone] = useState(false);
  const [simAnswer, setSimAnswer] = useState("");
  const [simBusy, setSimBusy] = useState(false);
  const [simError, setSimError] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  async function startSim() {
    if (simBusy) return;
    setSimBusy(true);
    setSimError(null);
    try {
      const res = await startHearingSimulation(folderId, simRole, token);
      setSimSession(res.session_id);
      setSimDone(res.done);
      setSimItems([{ id: `s-${res.turn_index}`, role: "assistant", text: res.question, result: res }]);
    } catch (err) {
      setSimError(err instanceof Error ? err.message : "Impossible de démarrer la simulation.");
    } finally {
      setSimBusy(false);
    }
  }

  async function sendSimAnswer() {
    const text = simAnswer.trim();
    if (!text || !simSession || simBusy || simDone) return;
    setSimBusy(true);
    setSimError(null);
    setSimAnswer("");
    setSimItems((prev) => [...prev, { id: `u-${Date.now()}`, role: "user", text }]);
    try {
      const res = await sendHearingSimulationTurn(folderId, simSession, text, token);
      setSimDone(res.done);
      setSimItems((prev) => [...prev, { id: `s-${res.turn_index}-${Date.now()}`, role: "assistant", text: res.question, result: res }]);
    } catch (err) {
      setSimError(err instanceof Error ? err.message : "La simulation a échoué.");
      setSimAnswer(text);
    } finally {
      setSimBusy(false);
    }
  }

  // --- Triage state ---
  const [triageMode, setTriageMode] = useState<"doc" | "text">("doc");
  const [triageDocId, setTriageDocId] = useState("");
  const [triageText, setTriageText] = useState("");
  const [triageDocName, setTriageDocName] = useState("");
  const [triage, setTriage] = useState<DocumentTriage | null>(null);
  const [triageLoading, setTriageLoading] = useState(false);
  const [triageError, setTriageError] = useState<string | null>(null);
  const [triageSavedDoc, setTriageSavedDoc] = useState(false);
  const [triageSourceKind, setTriageSourceKind] = useState<"doc" | "text">("doc");

  async function runTriage() {
    if (triageLoading) return;
    setTriageLoading(true);
    setTriageError(null);
    setTriageSavedDoc(false);
    try {
      if (triageMode === "doc") {
        if (!triageDocId) {
          setTriageError("Choisissez un document du dossier à analyser.");
          setTriageLoading(false);
          return;
        }
        setTriageSourceKind("doc");
        setTriage(await triageFolderDocument(folderId, { dossier_id: triageDocId }, token));
      } else {
        if (triageText.trim().length < 20) {
          setTriageError("Collez au moins quelques lignes du document reçu (20 caractères minimum).");
          setTriageLoading(false);
          return;
        }
        setTriageSourceKind("text");
        setTriage(await triageFolderDocument(folderId, { text: triageText.trim(), doc_name: triageDocName.trim() || "Acte reçu" }, token));
      }
    } catch (err) {
      setTriageError(err instanceof Error ? err.message : "L'analyse de cet acte a échoué.");
    } finally {
      setTriageLoading(false);
    }
  }

  async function savePastedActToFolder() {
    if (!triage || triageSourceKind !== "text" || !triageText.trim() || triageSavedDoc) return;
    setTriageLoading(true);
    setTriageError(null);
    try {
      const baseName = (triageDocName.trim() || triage.doc_name || "acte_recu").replace(/[^\w\s\-]/g, "_");
      const file = new File([triageText.trim()], `${baseName}.txt`, { type: "text/plain" });
      await uploadDossier(file, triageDocName.trim() || triage.doc_name, token, folderId);
      setTriageSavedDoc(true);
      onDocumentsChanged?.();
    } catch (err) {
      setTriageError(err instanceof Error ? err.message : "Impossible de verser cet acte au dossier.");
    } finally {
      setTriageLoading(false);
    }
  }

  const readyDocs = docs.filter((d) => d.status === "ready");

  return (
    <div className="space-y-5">
      {/* Tool selector */}
      <div className="no-print grid gap-2 sm:grid-cols-3">
        {(
          [
            { key: "kit", title: "Mon kit d'audience", sub: "Fiche simple, imprimable, en langage citoyen", icon: ClipboardCheck },
            { key: "sim", title: "Simulation d'audience", sub: "S'entraîner face à un juge ou à la partie adverse", icon: Swords },
            { key: "triage", title: "Analyser un acte reçu", sub: "« On m'a remis ce papier, que faire et avant quand ? »", icon: FileWarning },
          ] as const
        ).map((t) => (
          <button
            key={t.key}
            type="button"
            onClick={() => setTool(t.key)}
            className={`flex items-start gap-3 rounded-2xl border p-4 text-left transition-all ${
              tool === t.key
                ? "border-accent bg-accent-light/60 shadow-panel ring-1 ring-accent/30"
                : "border-gray-200 bg-white hover:border-accent/40"
            }`}
          >
            <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${tool === t.key ? "bg-accent text-white" : "bg-accent-light text-accent"}`}>
              <t.icon className="h-4 w-4" />
            </span>
            <span>
              <span className="block text-sm font-semibold text-gray-900">{t.title}</span>
              <span className="mt-0.5 block text-xs text-gray-500">{t.sub}</span>
            </span>
          </button>
        ))}
      </div>

      {/* ---------------- TOOL 1: HEARING KIT ---------------- */}
      {tool === "kit" && (
        <div className="space-y-5">
          <div className="no-print flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-gray-200 bg-white p-4 shadow-panel">
            <p className="max-w-xl text-xs leading-relaxed text-gray-600">
              Le kit croise la mémoire de votre dossier, vos pièces et les textes officiels retrouvés pour vous donner
              une feuille de route claire le jour de l'audience. Cochez vos pièces pour vérifier que votre sacoche est complète.
            </p>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => void generateKit()}
                disabled={kitLoading}
                className="flex items-center gap-2 rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-white hover:bg-accent-hover disabled:opacity-50"
              >
                {kitLoading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ClipboardCheck className="h-3.5 w-3.5" />}
                {kitLoading ? "Préparation du kit…" : kit ? "Mettre à jour mon kit" : "Générer mon kit d'audience"}
              </button>
              {kit && (
                <button
                  type="button"
                  onClick={() => window.print()}
                  className="flex items-center gap-2 rounded-xl border border-gray-300 bg-white px-4 py-2 text-xs font-semibold text-gray-700 hover:bg-gray-50"
                >
                  <Printer className="h-3.5 w-3.5" /> Imprimer / PDF
                </button>
              )}
            </div>
          </div>

          <ErrorBanner message={kitError ?? ""} />

          {!kit && !kitLoading && (
            <div className="rounded-2xl border border-dashed border-accent/30 bg-accent-light/25 px-6 py-10 text-center">
              <ClipboardCheck className="mx-auto h-10 w-10 text-accent/60" />
              <p className="mt-3 text-sm font-semibold text-gray-900">Préparez votre journée d'audience sereinement</p>
              <p className="mx-auto mt-1 max-w-lg text-xs leading-relaxed text-gray-600">
                Vous saurez exactement quoi dire, quelles pièces présenter, ce que l'adversaire risque de vous
                reprocher et comment répondre sans tomber dans la provocation. Cliquez sur « Générer mon kit d'audience ».
              </p>
            </div>
          )}

          {kit && (
            <div className="space-y-5 rounded-2xl bg-white">
              <div className="rounded-2xl bg-sidebar p-6 text-paper">
                <p className="text-xs font-semibold uppercase tracking-wider text-gold-bright">Préparation d'audience · Burkina Faso</p>
                <h3 className="mt-1 font-serif text-2xl font-bold">{kit.headline}</h3>
                <p className="mt-1 text-xs text-sidebar-text">Rôle suivi dans la mémoire du dossier : {memory.perspective}</p>
              </div>

              <div className="grid gap-4 md:grid-cols-2">
                <div className="card-legal p-5">
                  <h4 className="flex items-center gap-2 text-sm font-semibold text-gray-900">
                    <BookOpen className="h-4 w-4 text-accent" /> En langage simple, où j'en suis
                  </h4>
                  <p className="mt-2 text-sm leading-relaxed text-gray-700">{kit.in_plain_words}</p>
                </div>
                <div className="card-legal p-5">
                  <h4 className="flex items-center gap-2 text-sm font-semibold text-gray-900">
                    <Scale className="h-4 w-4 text-accent" /> Ce que le juge va décider
                  </h4>
                  <p className="mt-2 text-sm leading-relaxed text-gray-700">{kit.what_judge_decides}</p>
                </div>
              </div>

              {kit.urgent_deadlines.length > 0 && (
                <div className="card-legal border-amber-500/40 p-5">
                  <h4 className="mb-3 flex items-center gap-2 text-sm font-semibold text-amber-800 dark:text-amber-300">
                    <AlertTriangle className="h-4 w-4" /> Échéances à surveiller en priorité
                  </h4>
                  <div className="space-y-2.5">
                    {kit.urgent_deadlines.map((d) => (
                      <DeadlineCard key={d.id} deadline={d} />
                    ))}
                  </div>
                </div>
              )}

              {kit.my_key_points.length > 0 && (
                <div className="card-legal p-5">
                  <h4 className="flex items-center gap-2 text-base font-semibold text-gray-900">
                    <UserCheck className="h-5 w-5 text-accent" />
                    Mes points essentiels à dire au juge
                  </h4>
                  <div className="mt-3 space-y-3">
                    {kit.my_key_points.map((kp, i) => {
                      const auth =
                        kp.citation_index != null
                          ? kit.authorities.find((a) => a.index === kp.citation_index) ?? kit.authorities[kp.citation_index - 1]
                          : undefined;
                      return (
                        <div key={i} className="print-break-avoid rounded-xl border border-accent/20 bg-accent-light/30 p-4">
                          <p className="text-sm font-semibold leading-relaxed text-gray-900">
                            <span className="mr-2 inline-flex h-6 w-6 items-center justify-center rounded-full bg-accent text-xs font-bold text-white">
                              {i + 1}
                            </span>
                            {kp.point}
                          </p>
                          {kp.why && <p className="mt-1.5 pl-8 text-xs text-gray-600">{kp.why}</p>}
                          {auth && (
                            <div className="mt-2 ml-8 rounded-lg border border-gray-200 bg-white px-3 py-2 text-[11px] text-gray-600">
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <span className="font-semibold text-gray-800">Appui juridique : {auth.label}</span>
                                {auth.url && (
                                  <a href={auth.url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-accent hover:underline">
                                    Texte officiel <ExternalLink className="h-3 w-3" />
                                  </a>
                                )}
                              </div>
                              {auth.excerpt && <p className="mt-1 text-gray-600">{auth.excerpt}</p>}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              <div className="card-legal p-5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h4 className="flex items-center gap-2 text-base font-semibold text-gray-900">
                    <ListChecks className="h-5 w-5 text-accent" />
                    Les pièces à apporter dans mon dossier ({Object.values(checkedPieces).filter(Boolean).length}/{kit.pieces_to_bring.length})
                  </h4>
                  <span className="no-print text-[11px] text-gray-400">Cochez au fur et à mesure — sauvegardé sur cet appareil</span>
                </div>
                <div className="mt-3 space-y-2">
                  {kit.pieces_to_bring.map((p, i) => {
                    const key = p.doc_id || `extra-${i}`;
                    const checked = Boolean(checkedPieces[key]);
                    return (
                      <label
                        key={key}
                        className={`print-break-avoid flex cursor-pointer items-start gap-3 rounded-xl border px-3.5 py-3 transition-colors ${
                          checked ? "border-emerald-600/40 bg-emerald-500/[0.07]" : "border-gray-200 bg-gray-50/50"
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => togglePiece(key)}
                          className="mt-1 h-4 w-4 accent-accent"
                        />
                        <span className="min-w-0 flex-1">
                          <span className={`block text-sm font-semibold ${checked ? "text-emerald-700 line-through dark:text-emerald-400" : "text-gray-900"}`}>
                            {p.name}
                          </span>
                          <span className="mt-0.5 block text-xs text-gray-600">{p.why}</span>
                          <span className="mt-1 inline-flex flex-wrap gap-1.5">
                            {p.category_label && (
                              <span className="rounded-full bg-gray-200/70 px-2 py-0.5 text-[10px] font-medium text-gray-700">{p.category_label}</span>
                            )}
                            {p.bring_original && (
                              <span className="rounded-full bg-gold-light px-2 py-0.5 text-[10px] font-medium text-gold">Original à avoir sur soi</span>
                            )}
                          </span>
                        </span>
                      </label>
                    );
                  })}
                </div>
              </div>

              {kit.expected_attacks.length > 0 && (
                <div className="card-legal p-5">
                  <h4 className="flex items-center gap-2 text-base font-semibold text-gray-900">
                    <Swords className="h-5 w-5 text-amber-600" />
                    Ce que l'adversaire risque de dire — et ma réponse calme
                  </h4>
                  <div className="mt-3 space-y-3">
                    {kit.expected_attacks.map((ea, i) => (
                      <div key={i} className="print-break-avoid grid gap-2 rounded-xl border border-gray-200 p-3.5 md:grid-cols-2">
                        <div className="rounded-lg bg-amber-500/[0.08] p-3">
                          <p className="text-[11px] font-semibold text-amber-800 dark:text-amber-300">Argument adverse probable</p>
                          <p className="mt-1 text-xs leading-relaxed text-gray-800">{ea.attack}</p>
                        </div>
                        <div className="rounded-lg bg-emerald-500/[0.07] p-3">
                          <p className="text-[11px] font-semibold text-emerald-700 dark:text-emerald-400">Ma réponse posée et factuelle</p>
                          <p className="mt-1 text-xs leading-relaxed text-gray-800">{ea.calm_answer}</p>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {kit.judge_questions.length > 0 && (
                <div className="card-legal p-5">
                  <h4 className="flex items-center gap-2 text-base font-semibold text-gray-900">
                    <HelpCircle className="h-5 w-5 text-accent" />
                    Les questions que le juge pourrait me poser
                  </h4>
                  <div className="mt-3 space-y-2.5">
                    {kit.judge_questions.map((jq, i) => (
                      <details key={i} open={i < 2} className="print-break-avoid rounded-xl border border-gray-200 px-4 py-3">
                        <summary className="cursor-pointer text-sm font-semibold text-gray-900">
                          {i + 1}. {jq.question}
                        </summary>
                        {jq.preparation_advice && (
                          <p className="mt-2 text-xs leading-relaxed text-gray-600">
                            <strong className="text-gray-800">Comment répondre : </strong>
                            {jq.preparation_advice}
                          </p>
                        )}
                        {jq.facts_to_recall.length > 0 && (
                          <div className="mt-2 rounded-lg bg-gray-50 px-3 py-2 text-[11px] text-gray-700">
                            <strong className="text-gray-800">À avoir en tête : </strong>
                            {jq.facts_to_recall.join(" · ")}
                          </div>
                        )}
                      </details>
                    ))}
                  </div>
                </div>
              )}

              <div className="grid gap-4 lg:grid-cols-2">
                <div className="card-legal p-5">
                  <h4 className="flex items-center gap-2 text-sm font-semibold text-gray-900">
                    <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                    Mes règles d'or à l'audience
                  </h4>
                  <ol className="mt-3 space-y-2 text-xs leading-relaxed text-gray-700">
                    {kit.conduct_rules.map((r, i) => (
                      <li key={i} className="flex gap-2">
                        <span className="font-bold text-accent">{i + 1}.</span>
                        <span>{r}</span>
                      </li>
                    ))}
                  </ol>
                </div>
                {kit.glossary.length > 0 && (
                  <div className="card-legal p-5">
                    <h4 className="text-sm font-semibold text-gray-900">Les mots du droit expliqués simplement</h4>
                    <dl className="mt-3 space-y-2.5">
                      {kit.glossary.map((g) => (
                        <div key={g.term} className="text-xs leading-relaxed">
                          <dt className="font-semibold capitalize text-accent">{g.term}</dt>
                          <dd className="text-gray-600">{g.meaning}</dd>
                        </div>
                      ))}
                    </dl>
                  </div>
                )}
              </div>

              <p className="text-[11px] leading-relaxed text-gray-400">
                Cette fiche est une aide personnelle à la préparation fondée sur les pièces de votre dossier et les sources citées.
                Elle ne remplace pas la représentation d'un avocat inscrit au barreau, notamment en matière pénale ou en cas de délai très court.
              </p>
            </div>
          )}
        </div>
      )}

      {/* ---------------- TOOL 2: SIMULATION ---------------- */}
      {tool === "sim" && (
        <div className="space-y-4">
          <div className="no-print rounded-2xl border border-gray-200 bg-white p-5 shadow-panel">
            <h4 className="text-base font-semibold text-gray-900">Entraînement contradictoire en conditions réelles</h4>
            <p className="mt-1 text-xs leading-relaxed text-gray-600">
              Le juge ou l'avocat adverse pose des questions ciblées sur les points faibles de votre dossier. Après
              chaque réponse, vous recevez un retour (cohérence avec vos pièces, risques de formulation, reformulation
              plus solide sans inventer de faits) avant la question suivante.
            </p>
            <div className="mt-4 flex flex-wrap items-center gap-2">
              {(
                [
                  { key: "juge", label: "Face au juge (impartial et rigoureux)", icon: Gavel },
                  { key: "partie_adverse", label: "Face à la partie adverse (offensive)", icon: Swords },
                ] as const
              ).map((r) => (
                <button
                  key={r.key}
                  type="button"
                  onClick={() => setSimRole(r.key)}
                  className={`flex items-center gap-2 rounded-xl border px-3.5 py-2 text-xs font-semibold transition-colors ${
                    simRole === r.key ? "border-accent bg-accent-light text-accent-foreground" : "border-gray-200 text-gray-600 hover:border-accent/40"
                  }`}
                >
                  <r.icon className="h-3.5 w-3.5" />
                  {r.label}
                </button>
              ))}
              <button
                type="button"
                onClick={() => void startSim()}
                disabled={simBusy}
                className="ml-auto flex items-center gap-2 rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-white hover:bg-accent-hover disabled:opacity-50"
              >
                {simBusy && !simSession ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Scale className="h-3.5 w-3.5" />}
                {simSession ? "Recommencer une simulation" : "Démarrer l'audience simulée"}
              </button>
            </div>
          </div>

          <ErrorBanner message={simError ?? ""} />

          {simSession && (
            <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-panel">
              <div className="space-y-4">
                {simItems.map((item) => {
                  if (item.role === "user") {
                    return (
                      <div key={item.id} className="ml-auto max-w-[88%] rounded-2xl rounded-br-sm bg-accent px-4 py-3 text-sm text-white">
                        {item.text}
                      </div>
                    );
                  }
                  const fb = item.result?.feedback_on_previous;
                  return (
                    <div key={item.id} className="space-y-2.5">
                      {fb && (
                        <div className="print-break-avoid rounded-xl border border-accent/20 bg-accent-light/30 p-4">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <p className="flex items-center gap-1.5 text-xs font-semibold text-gray-900">
                              <MessageSquare className="h-3.5 w-3.5 text-accent" />
                              Retour sur votre réponse précédente
                            </p>
                            <span className="rounded-full bg-white px-2.5 py-0.5 text-xs font-bold text-accent shadow-sm">
                              Clarté &amp; appui : {fb.coherence_score}/100
                            </span>
                          </div>
                          <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-gray-200">
                            <div
                              className={`h-full rounded-full ${fb.coherence_score >= 70 ? "bg-emerald-500" : fb.coherence_score >= 50 ? "bg-accent" : "bg-amber-500"}`}
                              style={{ width: `${Math.max(4, Math.min(100, fb.coherence_score))}%` }}
                            />
                          </div>
                          <div className="mt-3 grid gap-3 text-xs md:grid-cols-2">
                            {fb.strengths.length > 0 && (
                              <div>
                                <p className="font-semibold text-emerald-700 dark:text-emerald-400">Points positifs</p>
                                <ul className="mt-1 list-disc space-y-1 pl-4 text-gray-700">
                                  {fb.strengths.map((s, i) => (
                                    <li key={i}>{s}</li>
                                  ))}
                                </ul>
                              </div>
                            )}
                            {fb.risks.length > 0 && (
                              <div>
                                <p className="font-semibold text-amber-700 dark:text-amber-300">Ce qui vous dessert</p>
                                <ul className="mt-1 list-disc space-y-1 pl-4 text-gray-700">
                                  {fb.risks.map((r, i) => (
                                    <li key={i}>{r}</li>
                                  ))}
                                </ul>
                              </div>
                            )}
                          </div>
                          {fb.fact_conflicts.length > 0 && (
                            <div className="mt-3 rounded-lg border border-red-700/30 bg-red-700/10 p-3 text-xs text-red-800 dark:text-red-300">
                              <p className="font-semibold">Attention : contradiction avec le dossier</p>
                              <ul className="mt-1 list-disc space-y-1 pl-4">
                                {fb.fact_conflicts.map((c, i) => (
                                  <li key={i}>{c}</li>
                                ))}
                              </ul>
                            </div>
                          )}
                          {fb.stronger_phrasing && (
                            <div className="mt-3 rounded-lg border border-accent/20 bg-white p-3">
                              <div className="flex items-center justify-between gap-2">
                                <p className="text-[11px] font-semibold text-accent">Formulation plus solide (sans inventer de faits)</p>
                                <button
                                  type="button"
                                  onClick={async () => {
                                    try {
                                      await navigator.clipboard.writeText(fb.stronger_phrasing);
                                      setCopiedId(item.id);
                                      setTimeout(() => setCopiedId(null), 2000);
                                    } catch {}
                                  }}
                                  className="inline-flex items-center gap-1 text-[11px] font-medium text-gray-500 hover:text-accent"
                                >
                                  {copiedId === item.id ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
                                  {copiedId === item.id ? "Copié" : "Copier"}
                                </button>
                              </div>
                              <p className="mt-1 text-xs leading-relaxed text-gray-800">« {fb.stronger_phrasing} »</p>
                            </div>
                          )}
                        </div>
                      )}
                      <div className="flex items-start gap-3">
                        <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-sidebar text-gold-bright">
                          {item.result?.role === "partie_adverse" ? <Swords className="h-4 w-4" /> : <Gavel className="h-4 w-4" />}
                        </span>
                        <div className="max-w-[86%] rounded-2xl rounded-tl-sm border border-gray-200 bg-gray-50 px-4 py-3 text-sm leading-relaxed text-gray-900">
                          <p className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-gray-500">
                            {item.result?.role === "partie_adverse" ? "Partie adverse" : "Le Juge"} · Question {item.result?.turn_index ?? 1}
                          </p>
                          {item.text}
                        </div>
                      </div>
                    </div>
                  );
                })}

                {simBusy && simItems.length > 0 && (
                  <p className="flex items-center gap-2 text-xs text-gray-500">
                    <Loader2 className="h-3.5 w-3.5 animate-spin text-accent" />
                    L'auditeur examine votre réponse au regard du dossier…
                  </p>
                )}

                {!simDone ? (
                  <div className="no-print flex items-end gap-2 border-t border-gray-200 pt-4">
                    <textarea
                      value={simAnswer}
                      onChange={(e) => setSimAnswer(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                          e.preventDefault();
                          void sendSimAnswer();
                        }
                      }}
                      rows={3}
                      disabled={simBusy}
                      placeholder="Répondez comme si vous étiez debout devant le tribunal (Ctrl/Cmd + Entrée pour envoyer)…"
                      aria-label="Votre réponse à la question simulée"
                      className={`${INPUT_CLS} resize-none`}
                    />
                    <button
                      type="button"
                      onClick={() => void sendSimAnswer()}
                      disabled={simBusy || !simAnswer.trim()}
                      className="flex h-11 items-center gap-2 rounded-xl bg-accent px-4 text-xs font-semibold text-white hover:bg-accent-hover disabled:opacity-50"
                    >
                      <Send className="h-3.5 w-3.5" /> Répondre
                    </button>
                  </div>
                ) : (
                  <p className="rounded-xl bg-gray-50 px-4 py-3 text-center text-xs font-medium text-gray-600">
                    Session de simulation terminée — relisez les reformulations proposées avant l'audience réelle.
                  </p>
                )}
              </div>
            </div>
          )}
        </div>
      )}

      {/* ---------------- TOOL 3: TRIAGE ---------------- */}
      {tool === "triage" && (
        <div className="space-y-4">
          <div className="no-print rounded-2xl border border-gray-200 bg-white p-5 shadow-panel">
            <h4 className="flex items-center gap-2 text-base font-semibold text-gray-900">
              <FileWarning className="h-5 w-5 text-accent" />
              « J'ai reçu un document du tribunal, de l'employeur ou d'un avocat adverse — c'est quoi ? »
            </h4>
            <p className="mt-1 text-xs leading-relaxed text-gray-600">
              Yawoto repère le type d'acte, extrait les délais avec calcul calendaire fiable, explique ce qu'on vous
              demande et n'affiche une conséquence juridique que si un texte officiel retrouvé la confirme.
            </p>
            <div className="mt-3 flex gap-2 text-xs">
              <button
                type="button"
                onClick={() => setTriageMode("doc")}
                className={`rounded-lg px-3 py-1.5 font-medium ${triageMode === "doc" ? "bg-accent text-white" : "border border-gray-200 text-gray-600"}`}
              >
                Un document déjà dans ce dossier
              </button>
              <button
                type="button"
                onClick={() => setTriageMode("text")}
                className={`rounded-lg px-3 py-1.5 font-medium ${triageMode === "text" ? "bg-accent text-white" : "border border-gray-200 text-gray-600"}`}
              >
                Coller le texte d'un acte reçu
              </button>
            </div>

            {triageMode === "doc" ? (
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <select
                  value={triageDocId}
                  onChange={(e) => setTriageDocId(e.target.value)}
                  aria-label="Document à analyser"
                  className={`${INPUT_CLS} min-w-[240px] flex-1`}
                >
                  <option value="">Choisir une pièce du dossier…</option>
                  {readyDocs.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.name}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  onClick={() => void runTriage()}
                  disabled={triageLoading || !triageDocId}
                  className="flex items-center gap-2 rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-white hover:bg-accent-hover disabled:opacity-50"
                >
                  {triageLoading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FileWarning className="h-3.5 w-3.5" />}
                  Analyser cet acte
                </button>
              </div>
            ) : (
              <div className="mt-3 space-y-2">
                <input
                  value={triageDocName}
                  onChange={(e) => setTriageDocName(e.target.value)}
                  placeholder="Titre approximatif (ex. assignation tribunal de Ouagadougou, lettre de licenciement…)"
                  aria-label="Titre approximatif du document"
                  className={INPUT_CLS}
                />
                <textarea
                  value={triageText}
                  onChange={(e) => setTriageText(e.target.value)}
                  rows={6}
                  placeholder="Collez ici le texte exact du document reçu (recopié ou issu de votre PDF)…"
                  aria-label="Texte de l'acte à analyser"
                  className={INPUT_CLS}
                />
                <button
                  type="button"
                  onClick={() => void runTriage()}
                  disabled={triageLoading || triageText.trim().length < 20}
                  className="flex items-center gap-2 rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-white hover:bg-accent-hover disabled:opacity-50"
                >
                  {triageLoading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FileWarning className="h-3.5 w-3.5" />}
                  Comprendre cet acte maintenant
                </button>
              </div>
            )}
          </div>

          <ErrorBanner message={triageError ?? ""} />

          {triage && (
            <div className="space-y-4">
              <div className="card-legal border-accent/25 p-5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="rounded-full bg-accent-light px-3 py-1 text-xs font-semibold text-accent-foreground">
                    {triage.doc_kind_label}
                  </span>
                  <span className="text-[11px] text-gray-400">Document : {triage.doc_name}</span>
                </div>
                <h4 className="mt-3 font-serif text-xl font-bold text-gray-900">{triage.headline}</h4>
                <p className="mt-2 text-sm leading-relaxed text-gray-700">{triage.what_it_means}</p>
                {triageSourceKind === "text" && (
                  <div className="no-print mt-4 border-t border-gray-100 pt-3">
                    {triageSavedDoc ? (
                      <p className="flex items-center gap-1.5 text-xs font-medium text-emerald-700 dark:text-emerald-400">
                        <CheckCircle2 className="h-4 w-4" /> Cet acte a été versé aux pièces de votre dossier et intégré à sa mémoire.
                      </p>
                    ) : (
                      <button
                        type="button"
                        onClick={() => void savePastedActToFolder()}
                        disabled={triageLoading}
                        className="inline-flex items-center gap-2 rounded-lg border border-accent/30 bg-accent-light px-3 py-1.5 text-xs font-semibold text-accent-foreground hover:bg-accent-light/70"
                      >
                        <FolderPlus className="h-3.5 w-3.5" /> Conserver cet acte dans les pièces du dossier
                      </button>
                    )}
                  </div>
                )}
              </div>

              {triage.deadlines.length > 0 && (
                <div className="card-legal border-amber-500/30 p-5">
                  <h4 className="mb-1 flex items-center gap-2 text-sm font-semibold text-gray-900">
                    <ShieldAlert className="h-4 w-4 text-amber-600" />
                    Délais et échéances repérés dans l'acte ({triage.deadlines.length})
                  </h4>
                  <p className="mb-3 text-[11px] text-gray-500">
                    Chaque délai est accompagné de la phrase exacte de l'acte dont il provient. Vérifiez la date de notification.
                  </p>
                  <div className="space-y-2.5">
                    {triage.deadlines.map((d) => (
                      <DeadlineCard key={d.id} deadline={d} />
                    ))}
                  </div>
                </div>
              )}

              <div className="grid gap-4 md:grid-cols-2">
                <div className="card-legal p-5">
                  <h4 className="text-sm font-semibold text-gray-900">Ce que ce document vous demande</h4>
                  <ul className="mt-3 list-disc space-y-2 pl-5 text-xs leading-relaxed text-gray-700">
                    {triage.obligations.map((o, i) => (
                      <li key={i}>{o}</li>
                    ))}
                  </ul>
                </div>
                <div className="card-legal p-5">
                  <h4 className="text-sm font-semibold text-gray-900">Ce qui peut arriver si vous l'ignorez</h4>
                  {triage.risks_if_ignored.length === 0 ? (
                    <p className="mt-3 rounded-lg bg-amber-500/10 p-3 text-xs leading-relaxed text-gray-700">
                      Aucune conséquence légale précise n'a pu être confirmée dans les textes officiels indexés — ne
                      présumez surtout pas qu'il ne se passera rien. Faites vérifier l'acte par un avocat ou au greffe rapidement.
                    </p>
                  ) : (
                    <ul className="mt-3 space-y-2.5 text-xs leading-relaxed text-gray-700">
                      {triage.risks_if_ignored.map((r, i) => {
                        const auth =
                          r.citation_index != null
                            ? triage.authorities.find((a) => a.index === r.citation_index) ?? triage.authorities[r.citation_index - 1]
                            : undefined;
                        return (
                          <li key={i} className="rounded-lg border border-gray-200 bg-gray-50 p-3">
                            <p>{r.text}</p>
                            {auth && (
                              <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2 text-[10px] text-gray-500">
                                <span className="font-medium">Source vérifiée : {auth.label}</span>
                                {auth.url && (
                                  <a href={auth.url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-0.5 font-semibold text-accent hover:underline">
                                    Lire <ExternalLink className="h-2.5 w-2.5" />
                                  </a>
                                )}
                              </div>
                            )}
                          </li>
                        );
                      })}
                    </ul>
                  )}
                </div>
              </div>

              <div className="card-legal p-5">
                <h4 className="text-sm font-semibold text-gray-900">Votre plan d'action, étape par étape</h4>
                <div className="mt-3 space-y-3">
                  {triage.action_plan.map((step) => (
                    <div key={step.step} className="flex items-start gap-3 rounded-xl border border-gray-200 p-3.5">
                      <span
                        className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-xs font-bold text-white ${
                          step.urgency === "immediate" ? "bg-red-600" : step.urgency === "haute" ? "bg-amber-600" : "bg-accent"
                        }`}
                      >
                        {step.step}
                      </span>
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <p className="text-xs font-semibold text-gray-900">{step.action}</p>
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                              step.urgency === "immediate"
                                ? "bg-red-700/10 text-red-700 dark:text-red-400"
                                : step.urgency === "haute"
                                  ? "bg-amber-500/15 text-amber-700 dark:text-amber-300"
                                  : "bg-gray-100 text-gray-600"
                            }`}
                          >
                            {step.urgency === "immediate" ? "Urgent — aujourd'hui" : step.urgency === "haute" ? "Prioritaire" : "À préparer"}
                          </span>
                        </div>
                        {step.detail && <p className="mt-1 text-xs leading-relaxed text-gray-600">{step.detail}</p>}
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              {triage.questions_to_clarify.length > 0 && (
                <div className="rounded-2xl border border-accent/20 bg-accent-light/40 p-5">
                  <h4 className="text-sm font-semibold text-gray-900">À vérifier absolument avant de prendre position</h4>
                  <ul className="mt-2 space-y-1.5 text-xs text-gray-700">
                    {triage.questions_to_clarify.map((q, i) => (
                      <li key={i} className="flex gap-2">
                        <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent" />
                        <span>{q}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
