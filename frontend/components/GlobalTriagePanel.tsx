"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import {
  CheckCircle2,
  ExternalLink,
  FileWarning,
  FolderOpen,
  Loader2,
  ShieldAlert,
  UploadCloud,
} from "lucide-react";
import {
  getDossierText,
  triagePastedText,
  uploadDossier,
  type DocumentTriage,
} from "@/lib/api";
import { DeadlineCard, ErrorBanner, INPUT_CLS } from "@/components/case-prep/shared";

/**
 * Standalone triage ("J'ai reçu un acte") — usable without creating a folder first.
 * Paste text OR drop a PDF / DOCX / TXT / MD file (uploaded via the secured
 * /dossiers pipeline and stored unfiled so it can be moved into a case folder).
 */
export default function GlobalTriagePanel({ token }: { token: string }) {
  const [mode, setMode] = useState<"text" | "file">("text");
  const [docName, setDocName] = useState("");
  const [text, setText] = useState("");
  const [loading, setLoading] = useState(false);
  const [progress, setProgress] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [triage, setTriage] = useState<DocumentTriage | null>(null);
  const [uploadedDossierId, setUploadedDossierId] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  async function analyzeFile(file: File | undefined) {
    if (!file || loading) return;
    setLoading(true);
    setError(null);
    setTriage(null);
    setUploadedDossierId(null);
    try {
      setProgress("Lecture et extraction du texte du document…");
      const created = await uploadDossier(file, "", token);
      if (created.status !== "ready") {
        throw new Error(created.error || "Le texte de ce document n'a pas pu être extrait (document scanné ?).");
      }
      setProgress("Analyse de l'acte, des délais et des textes applicables…");
      const full = await getDossierText(created.id, token);
      const result = await triagePastedText(full.text, created.name, token);
      setTriage(result);
      setUploadedDossierId(created.id);
      setDocName(created.name);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Échec de l'analyse du fichier.");
    } finally {
      setLoading(false);
      setProgress(null);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  async function analyzeText() {
    if (text.trim().length < 20 || loading) return;
    setLoading(true);
    setError(null);
    setTriage(null);
    setUploadedDossierId(null);
    try {
      setProgress("Analyse de l'acte, des délais et des textes applicables…");
      setTriage(await triagePastedText(text.trim(), docName.trim() || "Document reçu", token));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Échec de l'analyse.");
    } finally {
      setLoading(false);
      setProgress(null);
    }
  }

  return (
    <div className="space-y-4">
      <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-panel">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="flex items-center gap-2 font-serif text-xl font-bold text-gray-900">
              <FileWarning className="h-5 w-5 text-accent" />
              Analyser un acte ou un courrier reçu
            </h2>
            <p className="mt-1 text-xs leading-relaxed text-gray-600">
              Assignation, convocation au tribunal, lettre de licenciement, mise en demeure, décision administrative :
              comprenez en langage simple ce qu'on vous demande, les délais à ne pas dépasser et les étapes à suivre.
            </p>
          </div>
        </div>

        <div className="mt-4 flex gap-2 text-xs">
          <button
            type="button"
            onClick={() => setMode("text")}
            className={`rounded-lg px-3 py-1.5 font-medium ${mode === "text" ? "bg-accent text-white" : "border border-gray-200 text-gray-600"}`}
          >
            Coller le texte
          </button>
          <button
            type="button"
            onClick={() => setMode("file")}
            className={`rounded-lg px-3 py-1.5 font-medium ${mode === "file" ? "bg-accent text-white" : "border border-gray-200 text-gray-600"}`}
          >
            Importer un fichier (PDF, DOCX, TXT, MD)
          </button>
        </div>

        {mode === "text" ? (
          <div className="mt-3 space-y-2.5">
            <input
              value={docName}
              onChange={(e) => setDocName(e.target.value)}
              placeholder="Objet ou titre du document (optionnel)"
              aria-label="Titre du document"
              className={INPUT_CLS}
            />
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              rows={7}
              placeholder="Collez ici le contenu exact du courrier ou de l'acte reçu…"
              aria-label="Texte de l'acte"
              className={INPUT_CLS}
            />
            <button
              type="button"
              onClick={() => void analyzeText()}
              disabled={loading || text.trim().length < 20}
              className="flex items-center gap-2 rounded-xl bg-accent px-4 py-2.5 text-sm font-semibold text-white hover:bg-accent-hover disabled:opacity-50"
            >
              {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <FileWarning className="h-4 w-4" />}
              Analyser maintenant
            </button>
          </div>
        ) : (
          <div
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              void analyzeFile(e.dataTransfer.files?.[0]);
            }}
            className="mt-3 rounded-2xl border-2 border-dashed border-gray-300 bg-gray-50 p-8 text-center"
          >
            <UploadCloud className="mx-auto h-9 w-9 text-accent" />
            <p className="mt-2 text-sm font-medium text-gray-800">
              Déposez votre document ici, ou{" "}
              <button
                type="button"
                onClick={() => fileInput.current?.click()}
                disabled={loading}
                className="font-semibold text-accent hover:underline"
              >
                sélectionnez-le sur votre appareil
              </button>
            </p>
            <p className="mt-1 text-xs text-gray-500">
              PDF, DOCX, TXT ou MD. Le fichier est stocké dans vos documents non classés et pourra être rangé dans un dossier.
            </p>
            <input
              ref={fileInput}
              type="file"
              accept=".pdf,.docx,.txt,.md"
              className="hidden"
              onChange={(e) => void analyzeFile(e.target.files?.[0])}
            />
          </div>
        )}

        {loading && progress && (
          <p className="mt-3 flex items-center gap-2 rounded-xl bg-accent-light px-3.5 py-2.5 text-xs text-accent-foreground">
            <Loader2 className="h-3.5 w-3.5 animate-spin" /> {progress}
          </p>
        )}
      </div>

      <ErrorBanner message={error ?? ""} />

      {triage && (
        <div className="space-y-4">
          {uploadedDossierId && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-600/25 bg-emerald-500/[0.07] px-4 py-2.5 text-xs text-gray-700">
              <span className="flex items-center gap-1.5">
                <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                Document importé et conservé dans vos pièces.
              </span>
              <Link href="/dossiers" className="inline-flex items-center gap-1 font-semibold text-accent hover:underline">
                <FolderOpen className="h-3.5 w-3.5" /> Classer dans un dossier
              </Link>
            </div>
          )}

          <div className="card-legal border-accent/25 p-5">
            <span className="rounded-full bg-accent-light px-3 py-1 text-xs font-semibold text-accent-foreground">
              {triage.doc_kind_label}
            </span>
            <h3 className="mt-3 font-serif text-xl font-bold text-gray-900">{triage.headline}</h3>
            <p className="mt-2 text-sm leading-relaxed text-gray-700">{triage.what_it_means}</p>
          </div>

          {triage.deadlines.length > 0 && (
            <div className="card-legal border-amber-500/30 p-5">
              <h4 className="mb-1 flex items-center gap-2 text-sm font-semibold text-gray-900">
                <ShieldAlert className="h-4 w-4 text-amber-600" />
                Délais et échéances repérés ({triage.deadlines.length})
              </h4>
              <p className="mb-3 text-xs text-gray-500">
                Un délai de procédure manqué peut coûter votre droit de réponse ou de recours. Vérifiez toujours la date
                de notification ou de réception sur l'original.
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
              <h4 className="text-sm font-semibold text-gray-900">Ce qu'on vous demande de faire</h4>
              <ul className="mt-2 list-disc space-y-2 pl-5 text-xs leading-relaxed text-gray-700">
                {triage.obligations.map((o, i) => (
                  <li key={i}>{o}</li>
                ))}
              </ul>
            </div>
            <div className="card-legal p-5">
              <h4 className="text-sm font-semibold text-gray-900">Ce qui peut arriver si vous l'ignorez</h4>
              {triage.risks_if_ignored.length === 0 ? (
                <p className="mt-3 rounded-lg bg-amber-500/10 p-3 text-xs leading-relaxed text-gray-700">
                  Aucune conséquence légale spécifique n'a pu être confirmée dans les textes officiels indexés — ne
                  présumez pas qu'il ne se passe rien. Faites vérifier cet acte rapidement par un professionnel.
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
              {triage.action_plan.map((s) => (
                <div key={s.step} className="flex items-start gap-3 rounded-xl border border-gray-200 p-3.5">
                  <span
                    className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-xs font-bold text-white ${
                      s.urgency === "immediate" ? "bg-red-600" : s.urgency === "haute" ? "bg-amber-600" : "bg-accent"
                    }`}
                  >
                    {s.step}
                  </span>
                  <div>
                    <p className="text-xs font-semibold text-gray-900">{s.action}</p>
                    {s.detail && <p className="mt-1 text-xs leading-relaxed text-gray-600">{s.detail}</p>}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
