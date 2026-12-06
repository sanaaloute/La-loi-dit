"use client";

import { useEffect, useState } from "react";
import { Megaphone, Save } from "lucide-react";
import ErrorCard from "@/components/ui/ErrorCard";
import LoadingState from "@/components/ui/LoadingState";
import { adminApi, type AppRelease } from "@/lib/api";
import { INPUT_CLASS, PRIMARY_BUTTON_CLASS, SectionCard } from "./ui";

const FIELD_LABEL_CLASS = "mb-1 block text-xs font-medium text-gray-600";

export default function AppReleaseTab() {
  const [current, setCurrent] = useState<AppRelease | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedAt, setSavedAt] = useState<string | null>(null);

  const [version, setVersion] = useState("");
  const [notes, setNotes] = useState("");
  const [iosUrl, setIosUrl] = useState("");
  const [androidUrl, setAndroidUrl] = useState("");

  function fillForm(release: AppRelease) {
    setVersion(release.latest_version);
    setNotes(release.release_notes);
    setIosUrl(release.store_url_ios);
    setAndroidUrl(release.store_url_android);
  }

  async function load() {
    setLoading(true);
    setError(null);
    try {
      const release = await adminApi.appRelease();
      setCurrent(release);
      fillForm(release);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Une erreur est survenue.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
  }, []);

  async function save() {
    setSaving(true);
    setError(null);
    try {
      const release = await adminApi.updateAppRelease({
        latest_version: version,
        release_notes: notes,
        store_url_ios: iosUrl,
        store_url_android: androidUrl,
      });
      setCurrent(release);
      fillForm(release);
      setSavedAt(new Date().toLocaleTimeString("fr-FR"));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Une erreur est survenue.");
    } finally {
      setSaving(false);
    }
  }

  if (loading) return <LoadingState label="Chargement de la version publiée…" />;

  return (
    <div className="space-y-5">
      {error && (
        <ErrorCard message={error}>
          <button
            type="button"
            onClick={() => void load()}
            className="inline-flex items-center gap-2 rounded-lg border border-gray-300 bg-gray-50 px-4 py-2 text-sm font-medium text-gray-700 transition-colors hover:bg-gray-100"
          >
            Réessayer
          </button>
        </ErrorCard>
      )}

      <SectionCard title="Version des applications mobiles">
        <p className="mb-4 text-sm text-gray-500">
          Les applications vérifient cette version à chaque ouverture et proposent la mise à jour
          tant que la leur est inférieure. N'annoncez une version qu'une fois réellement disponible
          sur l'App Store et Google Play, sinon les utilisateurs aboutissent sur une fiche sans
          mise à jour. Laissez la version vide pour désactiver l'invite.
        </p>

        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <label htmlFor="release-version" className={FIELD_LABEL_CLASS}>
              Dernière version publiée
            </label>
            <input
              id="release-version"
              type="text"
              inputMode="decimal"
              placeholder="ex. 1.2.1 — vide = aucune invite"
              value={version}
              onChange={(e) => setVersion(e.target.value)}
              className={INPUT_CLASS}
            />
          </div>
          <div className="sm:col-span-2">
            <label htmlFor="release-notes" className={FIELD_LABEL_CLASS}>
              Notes de version (affichées dans l'invite)
            </label>
            <textarea
              id="release-notes"
              rows={3}
              placeholder="Nouveautés de cette version…"
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              className={INPUT_CLASS}
            />
          </div>
          <div>
            <label htmlFor="release-ios-url" className={FIELD_LABEL_CLASS}>
              Fiche App Store
            </label>
            <input
              id="release-ios-url"
              type="url"
              placeholder="https://apps.apple.com/app/id6826883491"
              value={iosUrl}
              onChange={(e) => setIosUrl(e.target.value)}
              className={INPUT_CLASS}
            />
          </div>
          <div>
            <label htmlFor="release-android-url" className={FIELD_LABEL_CLASS}>
              Fiche Google Play
            </label>
            <input
              id="release-android-url"
              type="url"
              placeholder="https://play.google.com/store/apps/details?id=net.neobytech.yawoto"
              value={androidUrl}
              onChange={(e) => setAndroidUrl(e.target.value)}
              className={INPUT_CLASS}
            />
          </div>
        </div>

        <div className="mt-4 flex flex-wrap items-center gap-3">
          <button type="button" onClick={() => void save()} disabled={saving} className={PRIMARY_BUTTON_CLASS}>
            <Save className="h-4 w-4" />
            {saving ? "Enregistrement…" : "Publier"}
          </button>
          {savedAt && !error && (
            <span className="text-xs text-accent">Publié à {savedAt} — effet immédiat.</span>
          )}
        </div>
      </SectionCard>

      {current && (
        <SectionCard title="Ce que voient les applications">
          <div className="flex items-start gap-3">
            <Megaphone className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
            <div className="min-w-0 text-sm text-gray-600">
              {current.latest_version ? (
                <>
                  <p>
                    Version annoncée :{" "}
                    <span className="font-semibold text-gray-900">{current.latest_version}</span>
                  </p>
                  {current.release_notes && <p className="mt-1 whitespace-pre-line">{current.release_notes}</p>}
                  <p className="mt-2 break-all text-xs text-gray-400">iOS : {current.store_url_ios}</p>
                  <p className="break-all text-xs text-gray-400">Android : {current.store_url_android}</p>
                </>
              ) : (
                <p>Aucune version annoncée : l'invite de mise à jour est désactivée.</p>
              )}
            </div>
          </div>
        </SectionCard>
      )}
    </div>
  );
}
