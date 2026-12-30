"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { BookMarked, Loader2, Trash2 } from "lucide-react";
import {
  deleteSingleMemory,
  eraseMemories,
  getPreferences,
  listMemories,
  putPreferences,
  type MemoryEntry,
} from "@/lib/api";
import { PERSONA_LABELS, notifyPersonaChanged, readPersona, type PersonaKey } from "@/lib/persona";

/**
 * Settings panel exposing persistent user memory and answer style:
 * - persona mode ("citoyen" plain language vs "juriste" rigorous moyens),
 * - list of long-term semantic facts & summaries with per-item deletion,
 * - full erase control (privacy & confidence for sensitive legal matters).
 */
export default function AssistantMemoryPanel({ token }: { token: string }) {
  const [memories, setMemories] = useState<MemoryEntry[] | null>(null);
  const [persona, setPersona] = useState<PersonaKey | null>(null);
  const [busy, setBusy] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [res, prefs] = await Promise.all([
        listMemories(token),
        getPreferences(token).catch(() => ({ preferences: {} })),
      ]);
      setMemories(res.memories);
      setPersona(readPersona(prefs.preferences ?? {}));
    } catch {
      setMemories([]);
    }
  }, [token]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function handlePersonaChange(p: PersonaKey) {
    setBusy(true);
    setMsg(null);
    try {
      await putPreferences({ persona: p }, token);
      setPersona(p);
      notifyPersonaChanged(p);
      setMsg("Profil de réponse enregistré — vos prochaines réponses suivront ce mode.");
    } catch (err) {
      setMsg(err instanceof Error ? err.message : "Impossible d'enregistrer le profil.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="rounded-xl border border-gray-200 bg-white p-5 shadow-panel sm:p-6">
      <h2 className="mb-1.5 flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-gray-700">
        <BookMarked className="h-3.5 w-3.5 text-accent" />
        Mémoire persistante &amp; style de réponse
      </h2>
      <p className="mb-4 text-xs leading-relaxed text-gray-500">
        Yawoto retient les éléments durables que vous lui confiez sur votre situation (ex. statut de salarié, dates de
        vie de votre affaire) afin de les retrouver dans vos prochaines sessions. Vous gardez le contrôle : supprimez
        chaque souvenir individuellement ou effacez tout. Pour la mémoire liée à une affaire précise (pièces, faits,
        chronologie), ouvrez le dossier correspondant dans{" "}
        <Link href="/dossiers" className="font-medium text-accent hover:underline">
          Mes dossiers
        </Link>
        .
      </p>

      <div className="rounded-xl border border-gray-200 bg-gray-50 p-3.5">
        <p className="text-xs font-semibold text-gray-900">Style de réponse préféré</p>
        <div className="mt-2 flex flex-wrap gap-2">
          {(["citoyen", "juriste", "etudiant"] as const).map((p) => (
            <button
              key={p}
              type="button"
              onClick={() => void handlePersonaChange(p)}
              disabled={busy}
              className={`rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors ${
                persona === p
                  ? "border-accent bg-accent text-white"
                  : "border-gray-300 bg-white text-gray-700 hover:border-accent/40"
              }`}
            >
              {PERSONA_LABELS[p]}
              {p === "citoyen" ? " — langage simple" : p === "juriste" ? " — moyens & subsomption" : ""}
            </button>
          ))}
        </div>
      </div>

      {msg && <p className="mt-3 text-xs text-accent">{msg}</p>}

      <div className="mt-4">
        <div className="mb-2 flex items-center justify-between">
          <p className="text-xs font-semibold text-gray-900">
            Souvenirs enregistrés {memories ? `(${memories.length})` : ""}
          </p>
          {memories && memories.length > 0 && (
            <button
              type="button"
              onClick={async () => {
                if (!window.confirm("Effacer tous les souvenirs à long terme que Yawoto garde sur vous ?")) return;
                setBusy(true);
                try {
                  await eraseMemories(token);
                  setMemories([]);
                  setMsg("Tous les souvenirs ont été effacés.");
                } catch (err) {
                  setMsg(err instanceof Error ? err.message : "Échec de l'effacement.");
                } finally {
                  setBusy(false);
                }
              }}
              disabled={busy}
              className="text-xs font-medium text-red-700 hover:underline disabled:opacity-50"
            >
              Tout effacer
            </button>
          )}
        </div>

        {memories === null ? (
          <p className="flex items-center gap-2 text-xs text-gray-400">
            <Loader2 className="h-3 w-3 animate-spin" /> Chargement…
          </p>
        ) : memories.length === 0 ? (
          <p className="rounded-lg bg-gray-50 px-3 py-3 text-xs text-gray-500">
            Aucun souvenir personnel enregistré pour le moment. Lorsque vous mentionnez un fait durable vous concernant
            (« je suis salarié depuis 5 ans… »), il apparaîtra ici.
          </p>
        ) : (
          <ul className="max-h-72 space-y-1.5 overflow-y-auto pr-1">
            {memories.map((m) => (
              <li key={m.id} className="flex items-start justify-between gap-2 rounded-lg border border-gray-200 px-3 py-2 text-xs">
                <div className="min-w-0 flex-1">
                  <span className="mr-1.5 rounded bg-gray-100 px-1.5 py-0.5 text-[10px] font-medium text-gray-500">
                    {m.kind === "summary" ? "Résumé" : "Fait déclaré"}
                  </span>
                  <span className="text-gray-800">{m.content}</span>
                </div>
                <button
                  type="button"
                  onClick={async () => {
                    setDeletingId(m.id);
                    try {
                      await deleteSingleMemory(m.id, token);
                      setMemories((prev) => prev?.filter((x) => x.id !== m.id) ?? null);
                    } catch {} finally {
                      setDeletingId(null);
                    }
                  }}
                  disabled={deletingId === m.id}
                  aria-label="Supprimer ce souvenir"
                  className="rounded p-1 text-gray-400 hover:bg-red-50 hover:text-red-700"
                >
                  {deletingId === m.id ? <Loader2 className="h-3 w-3 animate-spin" /> : <Trash2 className="h-3 w-3" />}
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
