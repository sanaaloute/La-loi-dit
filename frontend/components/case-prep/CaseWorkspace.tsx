"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import {
  BookMarked,
  CalendarClock,
  FileCheck2,
  Loader2,
  MessageSquare,
  Scale,
  UploadCloud,
} from "lucide-react";
import {
  getFolderMemory,
  type CaseMemory,
  type Dossier,
  type DossierFolder,
} from "@/lib/api";
import CiteCheckPanel from "@/components/CiteCheckPanel";
import { ErrorBanner } from "@/components/case-prep/shared";
import CaseMemoryPanel from "@/components/case-prep/CaseMemoryPanel";
import ChronologyDeadlinesPanel from "@/components/case-prep/ChronologyDeadlinesPanel";
import HearingPrepPanel from "@/components/case-prep/HearingPrepPanel";
import StrategyPanel from "@/components/case-prep/StrategyPanel";

export type WorkspaceTab = "memoire" | "chronologie" | "moyens" | "audience" | "citecheck";

export default function CaseWorkspace({
  folder,
  token,
  docs,
  onSwitchToPieces,
  onDocumentsChanged,
  initialTab = "memoire",
  initialHearingTool = "kit",
}: {
  folder: DossierFolder;
  token: string;
  docs: Dossier[];
  onSwitchToPieces: () => void;
  onDocumentsChanged?: () => void;
  initialTab?: WorkspaceTab;
  initialHearingTool?: "kit" | "sim" | "triage";
}) {
  const [activeTab, setActiveTab] = useState<WorkspaceTab>(initialTab);
  const [hearingTool, setHearingTool] = useState<"kit" | "sim" | "triage">(initialHearingTool);
  const [memory, setMemory] = useState<CaseMemory | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setActiveTab(initialTab);
    setHearingTool(initialHearingTool);
  }, [initialTab, initialHearingTool, folder.id]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    getFolderMemory(folder.id, token)
      .then((m) => {
        if (!cancelled) setMemory(m);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Impossible de charger la mémoire du dossier.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [folder.id, token, docs.length]);

  const tabs: { key: WorkspaceTab; label: string; icon: typeof Scale; badge?: number }[] = [
    { key: "memoire", label: "Mémoire du dossier", icon: BookMarked, badge: memory?.facts.length },
    { key: "chronologie", label: "Chronologie & Délais", icon: CalendarClock, badge: memory?.deadlines.length },
    { key: "moyens", label: "Moyens & Preuves", icon: Scale },
    { key: "audience", label: "Préparation d'audience", icon: MessageSquare },
    { key: "citecheck", label: "Cite Check & Citator", icon: FileCheck2 },
  ];

  return (
    <div className="space-y-4">
      {/* Quick action bar */}
      <div className="no-print flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-accent/20 bg-accent-light/35 px-4 py-3">
        <p className="text-xs text-gray-700">
          <strong className="font-semibold text-gray-900">Espace de défense :</strong> mémoire persistante, preuves sourcées et entraînement d'audience croisés avec le droit burkinabè et OHADA.
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={onSwitchToPieces}
            className="inline-flex items-center gap-1.5 rounded-lg border border-gray-300 bg-white px-3 py-1.5 text-xs font-semibold text-gray-700 hover:border-accent/40"
          >
            <UploadCloud className="h-3.5 w-3.5 text-accent" />
            Déposer / voir les pièces ({docs.length})
          </button>
          <Link
            href={`/recherche?dossier=${encodeURIComponent(folder.id)}`}
            className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-xs font-semibold text-white hover:bg-accent-hover"
          >
            <MessageSquare className="h-3.5 w-3.5" />
            Discuter avec mémoire du dossier
          </Link>
        </div>
      </div>

      {/* Tabs */}
      <div className="no-print flex gap-1.5 overflow-x-auto border-b border-gray-200 pb-0.5">
        {tabs.map((t) => {
          const active = activeTab === t.key;
          return (
            <button
              key={t.key}
              type="button"
              onClick={() => {
                if (t.key === "audience" && activeTab !== "audience") setHearingTool("kit");
                setActiveTab(t.key);
              }}
              className={`flex shrink-0 items-center gap-1.5 border-b-2 px-3 py-2.5 text-xs font-semibold transition-colors sm:text-sm ${
                active
                  ? "border-accent text-accent"
                  : "border-transparent text-gray-500 hover:border-gray-300 hover:text-gray-900"
              }`}
            >
              <t.icon className={`h-4 w-4 ${active ? "text-accent" : "text-gray-400"}`} />
              {t.label}
              {t.badge !== undefined && t.badge > 0 && (
                <span className={`rounded-full px-1.5 py-0.5 text-[10px] font-bold ${active ? "bg-accent/10 text-accent" : "bg-gray-100 text-gray-600"}`}>
                  {t.badge}
                </span>
              )}
            </button>
          );
        })}
      </div>

      {error && (
        <ErrorBanner message={error} onClose={() => setError(null)} />
      )}

      {loading && !memory ? (
        <div className="flex items-center justify-center gap-2 rounded-2xl border border-gray-200 bg-white px-6 py-16 text-sm text-gray-500">
          <Loader2 className="h-4 w-4 animate-spin text-accent" />
          Chargement de la mémoire de votre dossier…
        </div>
      ) : memory ? (
        <>
          {activeTab === "memoire" && (
            <CaseMemoryPanel folderId={folder.id} memory={memory} onMemory={setMemory} token={token} docs={docs} />
          )}
          {activeTab === "chronologie" && (
            <ChronologyDeadlinesPanel folderId={folder.id} memory={memory} onMemory={setMemory} token={token} />
          )}
          {activeTab === "moyens" && <StrategyPanel folderId={folder.id} memory={memory} token={token} />}
          {activeTab === "audience" && (
            <HearingPrepPanel
              folderId={folder.id}
              memory={memory}
              token={token}
              docs={docs}
              initialTool={hearingTool}
              onDocumentsChanged={onDocumentsChanged}
            />
          )}
          {activeTab === "citecheck" && <CiteCheckPanel folderId={folder.id} />}
        </>
      ) : null}
    </div>
  );
}
