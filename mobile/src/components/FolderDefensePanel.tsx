import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  ActivityIndicator,
  Linking,
  Pressable,
  Share,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { Ionicons } from "@expo/vector-icons";
import {
  MOBILE_PERSPECTIVES,
  addFolderMemoryItem,
  calculateDeadlineMobile,
  deleteFolderMemoryItem,
  citeCheckTextMobile,
  generateFolderHearingKitMobile,
  getFolderMemory,
  patchFolderMemory,
  perspectiveLabelShort,
  refreshFolderMemoryJob,
  triageFolderDocumentMobile,
  type CaseDeadline,
  type CaseMemory,
  type CiteCheckReport,
  type DocumentTriage,
  type Dossier,
  type DossierFolder,
  type HearingKit,
} from "../lib/api";
import { useAuth } from "../lib/auth";
import { serifFont, type ThemeColors } from "../theme";
import { useTheme } from "../theme-context";

type SubTab = "memoire" | "delais" | "kit" | "triage" | "citecheck";

function formatDateFr(iso?: string | null): string {
  if (!iso) return "";
  const d = new Date(`${iso.slice(0, 10)}T00:00:00`);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString("fr-FR", { day: "numeric", month: "long", year: "numeric" });
}

function deadlineBadge(dl: Pick<CaseDeadline, "status" | "days_left">): { label: string; tone: "red" | "amber" | "green" } {
  switch (dl.status) {
    case "depasse":
      return { label: dl.days_left != null ? `Dépassé (il y a ${Math.abs(dl.days_left)} j)` : "Dépassé", tone: "red" };
    case "urgent":
      return { label: dl.days_left === 0 ? "Aujourd'hui !" : `Urgent (J-${dl.days_left ?? "?"})`, tone: "red" };
    case "proche":
      return { label: `Proche (J-${dl.days_left ?? "?"})`, tone: "amber" };
    case "a_venir":
      return { label: `À venir (J-${dl.days_left ?? "?"})`, tone: "green" };
    default:
      return { label: "Date de départ à confirmer", tone: "amber" };
  }
}

export function formatKitShareText(kit: HearingKit): string {
  const lines = [
    kit.headline.toUpperCase(),
    "",
    "EN LANGAGE SIMPLE",
    kit.in_plain_words,
    "",
    "CE QUE LE JUGE VA DÉCIDER",
    kit.what_judge_decides,
  ];
  if (kit.urgent_deadlines.length) {
    lines.push("", "DÉLAIS À SURVEILLER");
    for (const d of kit.urgent_deadlines.slice(0, 5)) {
      lines.push(`- ${d.label} : ${d.due_date ? formatDateFr(d.due_date) : "date de départ à confirmer"}`);
    }
  }
  if (kit.my_key_points.length) {
    lines.push("", "MES POINTS ESSENTIELS À DIRE");
    kit.my_key_points.forEach((k, i) => lines.push(`${i + 1}. ${k.point}`));
  }
  if (kit.pieces_to_bring.length) {
    lines.push("", "PIÈCES À APPORTER (originaux)");
    kit.pieces_to_bring.forEach((p) => lines.push(`[ ] ${p.name}`));
  }
  if (kit.expected_attacks.length) {
    lines.push("", "SI L'ADVERSAIRE DIT… / MA RÉPONSE CALME");
    kit.expected_attacks.forEach((ea) => {
      lines.push(`- Adversaire : ${ea.attack}\n  Moi : ${ea.calm_answer}`);
    });
  }
  if (kit.conduct_rules.length) {
    lines.push("", "MES RÈGLES D'OR À L'AUDIENCE");
    kit.conduct_rules.forEach((r, i) => lines.push(`${i + 1}. ${r}`));
  }
  lines.push("", "Fiche préparée avec Yawoto — ne remplace pas un avocat.");
  return lines.join("\n");
}

export default function FolderDefensePanel({
  folder,
  docs,
}: {
  folder: DossierFolder;
  docs: Dossier[];
}) {
  const { token } = useAuth();
  const { colors } = useTheme();
  const styles = useMemo(() => makeStyles(colors), [colors]);

  const [tab, setTab] = useState<SubTab>("memoire");
  const [memory, setMemory] = useState<CaseMemory | null>(null);
  const [memLoading, setMemLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Deadlines calculator & manual form
  const [calcStart, setCalcStart] = useState("");
  const [calcDur, setCalcDur] = useState("15");
  const [calcUnit, setCalcUnit] = useState<"days" | "weeks" | "months">("days");
  const [calcResult, setCalcResult] = useState<{ value: string; explanation: string } | null>(null);
  const [manualLabel, setManualLabel] = useState("");
  const [manualDue, setManualDue] = useState("");
  const [confirmDates, setConfirmDates] = useState<Record<string, string>>({});

  // Hearing kit
  const [kit, setKit] = useState<HearingKit | null>(null);
  const [kitLoading, setKitLoading] = useState(false);
  const [checkedPieces, setCheckedPieces] = useState<Record<string, boolean>>({});

  // Triage
  const [triageMode, setTriageMode] = useState<"doc" | "text">("doc");
  const [triageDocId, setTriageDocId] = useState("");
  const [triageText, setTriageText] = useState("");
  const [triage, setTriage] = useState<DocumentTriage | null>(null);

  // Cite check
  const [ccText, setCcText] = useState("");
  const [ccReport, setCcReport] = useState<CiteCheckReport | null>(null);

  const loadMemory = useCallback(async () => {
    if (!token) return;
    setMemLoading(true);
    setError(null);
    try {
      setMemory(await getFolderMemory(folder.id, token));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de charger la mémoire.");
    } finally {
      setMemLoading(false);
    }
  }, [folder.id, token]);

  useEffect(() => {
    void loadMemory();
  }, [loadMemory]);

  const readyDocs = docs.filter((d) => d.status === "ready");

  async function runTask<T>(fn: () => Promise<T>): Promise<T | undefined> {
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

  function toneStyle(tone: "red" | "amber" | "green") {
    if (tone === "red") return { bg: colors.dangerBg, fg: colors.danger, border: colors.dangerBorder };
    if (tone === "amber") return { bg: colors.warnBg, fg: colors.warnText, border: colors.warnBorder };
    return { bg: "rgba(5,150,105,0.12)", fg: "#047857", border: "rgba(5,150,105,0.35)" };
  }

  async function confirmDeadlineStart(d: CaseDeadline) {
    const s = (confirmDates[d.id] || "").trim();
    if (!s) return;
    const knownIds = new Set((memory?.deadlines || []).map((x) => x.id));
    knownIds.add(d.id);
    const result = await runTask(async () => {
      await addFolderMemoryItem(
        folder.id,
        {
          kind: "deadline",
          label: d.label,
          start_date: s,
          duration_value: d.duration_value ?? 1,
          duration_unit: d.duration_unit || "days",
          source_doc_id: d.source_doc_id || undefined,
          source_quote: d.source_quote || undefined,
          notes: d.notes || undefined,
        },
        token,
      );
      const updated = await deleteFolderMemoryItem(folder.id, "deadline", d.id, token);
      const confirmed =
        updated.deadlines.find((x) => !knownIds.has(x.id) && x.due_date) ||
        updated.deadlines.find((x) => x.start_date === s && x.label === d.label);
      return { updated, confirmed };
    });
    if (!result) return;
    const { updated, confirmed } = result;
    setMemory(updated);
    const applyList = (list: CaseDeadline[]) =>
      confirmed ? list.map((x) => (x.id === d.id ? confirmed : x)) : list.filter((x) => x.id !== d.id);
    setKit((prev) => (prev ? { ...prev, urgent_deadlines: applyList(prev.urgent_deadlines) } : prev));
    setTriage((prev) => (prev ? { ...prev, deadlines: applyList(prev.deadlines) } : prev));
    setConfirmDates((prev) => {
      const next = { ...prev };
      delete next[d.id];
      return next;
    });
  }

  function renderDeadlineCard(d: CaseDeadline) {
    const b = deadlineBadge(d);
    const t = toneStyle(b.tone);
    return (
      <View key={d.id} style={[styles.card, b.tone === "red" && { borderColor: colors.dangerBorder }]}>
        <View style={styles.rowBetween}>
          <Text style={[styles.cardTitle, { flex: 1, marginRight: 6 }]}>{d.label}</Text>
          <View style={[styles.pill, { backgroundColor: t.bg, borderColor: t.border }]}>
            <Text style={[styles.pillText, { color: t.fg }]}>{b.label}</Text>
          </View>
        </View>
        <Text style={styles.small}>
          {d.due_date
            ? `Date butoir calendaire : ${formatDateFr(d.due_date)} (${d.due_date})`
            : "Échéance non calculable sans la date de notification."}
        </Text>
        {d.source_quote ? <Text style={styles.quote}>« {d.source_quote} »</Text> : null}
        {d.source_doc_name ? <Text style={styles.muted}>Pièce : {d.source_doc_name}</Text> : null}
        {d.status === "date_depart_a_confirmer" && d.duration_value ? (
          <View style={styles.confirmBox}>
            <Text style={styles.small}>Date de notification / réception :</Text>
            <View style={styles.row}>
              <TextInput
                value={confirmDates[d.id] || ""}
                onChangeText={(v) => setConfirmDates((prev) => ({ ...prev, [d.id]: v }))}
                placeholder="AAAA-MM-JJ"
                placeholderTextColor={colors.faint}
                style={[styles.input, { flex: 1 }]}
                autoCapitalize="none"
              />
              <Pressable
                onPress={() => void confirmDeadlineStart(d)}
                disabled={busy || !(confirmDates[d.id] || "").trim()}
                style={[styles.primaryBtnSmall, (busy || !(confirmDates[d.id] || "").trim()) && { opacity: 0.5 }]}
              >
                <Text style={styles.primaryBtnTextSmall}>Calculer</Text>
              </Pressable>
            </View>
          </View>
        ) : null}
      </View>
    );
  }

  return (
    <View style={styles.wrap}>
      {/* Sub navigation (wraps, no horizontal scroll trap) */}
      <View style={styles.subTabs}>
        {(
          [
            { k: "memoire", label: "Mémoire" },
            { k: "delais", label: "Délais & dates" },
            { k: "kit", label: "Kit d'audience" },
            { k: "triage", label: "Analyser un acte" },
            { k: "citecheck", label: "Cite Check" },
          ] as const
        ).map((t) => (
          <Pressable
            key={t.k}
            onPress={() => setTab(t.k)}
            style={[styles.subTabBtn, tab === t.k && styles.subTabBtnActive]}
          >
            <Text style={[styles.subTabText, tab === t.k && styles.subTabTextActive]}>{t.label}</Text>
          </Pressable>
        ))}
      </View>

      {error ? (
        <View style={styles.errorBox}>
          <Text style={styles.errorText}>{error}</Text>
          <Pressable onPress={() => setError(null)}>
            <Text style={styles.linkText}>Fermer</Text>
          </Pressable>
        </View>
      ) : null}

      {memLoading && !memory ? (
        <View style={styles.loadingRow}>
          <ActivityIndicator size="small" color={colors.accent} />
          <Text style={styles.muted}>Chargement de la mémoire du dossier…</Text>
        </View>
      ) : null}

      {/* ---------------- MÉMOIRE ---------------- */}
      {tab === "memoire" && memory && (
        <View style={styles.section}>
          <View style={styles.card}>
            <View style={styles.rowBetween}>
              <Text style={styles.cardTitle}>Mémoire d'affaire persistante</Text>
              <Pressable
                onPress={async () => {
                  if (!token) return;
                  setBusy(true);
                  setError(null);
                  try {
                    setMemory(await refreshFolderMemoryJob(folder.id, token));
                  } catch (err) {
                    setError(err instanceof Error ? err.message : "Échec de la mise à jour.");
                  } finally {
                    setBusy(false);
                  }
                }}
                disabled={busy || memLoading}
                style={styles.primaryBtnSmall}
              >
                <Text style={styles.primaryBtnTextSmall}>{busy ? "En cours…" : "Enrichir (IA)"}</Text>
              </Pressable>
            </View>
            <Text style={styles.muted}>
              Faits liés à une citation exacte de vos pièces. Vos propres notes restent conservées.
            </Text>
            <View style={styles.statsRow}>
              <View style={styles.statBox}>
                <Text style={styles.statNum}>{memory.facts.filter((f) => f.status === "etabli").length}</Text>
                <Text style={styles.muted}>Attestés</Text>
              </View>
              <View style={styles.statBox}>
                <Text style={styles.statNum}>{memory.facts.filter((f) => f.status === "allegue").length}</Text>
                <Text style={styles.muted}>Allégués</Text>
              </View>
              <View style={styles.statBox}>
                <Text style={styles.statNum}>{memory.chronology.length}</Text>
                <Text style={styles.muted}>Dates</Text>
              </View>
            </View>
            <Text style={[styles.bold, styles.small]}>Votre position : {perspectiveLabelShort(memory.perspective)}</Text>
            <View style={styles.chipsWrap}>
              {MOBILE_PERSPECTIVES.filter((p) => p.value !== "indetermine").map((p) => (
                <Pressable
                  key={p.value}
                  onPress={async () => {
                    const updated = await runTask(() => patchFolderMemory(folder.id, { perspective: p.value }, token));
                    if (updated) setMemory(updated);
                  }}
                  style={[styles.chip, memory.perspective === p.value && styles.chipActive]}
                >
                  <Text style={[styles.chipText, memory.perspective === p.value && styles.chipTextActive]}>{p.label}</Text>
                </Pressable>
              ))}
            </View>
          </View>

          {memory.conflicts.map((c) => (
            <View key={c.id} style={[styles.card, { borderColor: colors.warnBorder, backgroundColor: colors.warnBg }]}>
              <Text style={[styles.bold, { color: colors.warnText }]}>Divergence entre pièces : {c.topic}</Text>
              <Text style={styles.small}>« {c.quote_a} » ({c.doc_a_name})</Text>
              <Text style={styles.small}>« {c.quote_b} » ({c.doc_b_name})</Text>
            </View>
          ))}

          <Text style={styles.sectionTitle}>Faits ({memory.facts.length})</Text>
          {memory.facts.slice(0, 25).map((f) => (
            <View key={f.id} style={styles.card}>
              <View style={[styles.pill, f.status === "etabli" ? { backgroundColor: "rgba(5,150,105,0.12)", borderColor: "rgba(5,150,105,0.35)" } : { backgroundColor: colors.warnBg, borderColor: colors.warnBorder }]}>
                <Text style={styles.pillTextDark}>{f.status === "etabli" ? "Attesté par pièce" : "Allégué / à corroborer"}</Text>
              </View>
              <Text style={styles.bodyText}>{f.text}</Text>
              {f.source_quote && f.source_quote !== f.text ? <Text style={styles.quote}>« {f.source_quote} »</Text> : null}
              {f.source_doc_name ? <Text style={styles.muted}>{f.source_doc_name}</Text> : null}
            </View>
          ))}

          {memory.open_questions.length > 0 && (
            <View style={styles.card}>
              <Text style={styles.bold}>À éclaircir pour renforcer le dossier</Text>
              {memory.open_questions.slice(0, 6).map((q, i) => (
                <Text key={i} style={styles.bodyText}>• {q}</Text>
              ))}
            </View>
          )}
        </View>
      )}

      {/* ---------------- DÉLAIS & CHRONOLOGIE ---------------- */}
      {tab === "delais" && (
        <View style={styles.section}>
          <View style={styles.card}>
            <Text style={styles.cardTitle}>Calculatrice d'échéances exacte</Text>
            <Text style={styles.muted}>Calcul fait par le serveur — jamais deviné par l'IA.</Text>
            <TextInput
              value={calcStart}
              onChangeText={setCalcStart}
              placeholder="Date de départ AAAA-MM-JJ (ex. 2026-12-12)"
              placeholderTextColor={colors.faint}
              style={styles.input}
              autoCapitalize="none"
            />
            <View style={styles.row}>
              <TextInput
                value={calcDur}
                onChangeText={setCalcDur}
                keyboardType="number-pad"
                placeholder="Durée"
                placeholderTextColor={colors.faint}
                style={[styles.input, { width: 90 }]}
              />
              {(
                [
                  ["days", "Jours"],
                  ["weeks", "Semaines"],
                  ["months", "Mois"],
                ] as const
              ).map(([u, lbl]) => (
                <Pressable
                  key={u}
                  onPress={() => setCalcUnit(u)}
                  style={[styles.chip, calcUnit === u && styles.chipActive]}
                >
                  <Text style={[styles.chipText, calcUnit === u && styles.chipTextActive]}>{lbl}</Text>
                </Pressable>
              ))}
            </View>
            <Pressable
              onPress={async () => {
                const d = Number(calcDur);
                if (!calcStart.trim() || !Number.isFinite(d) || d < 0) {
                  setError("Indiquez une date AAAA-MM-JJ et une durée en chiffres.");
                  return;
                }
                const res = await runTask(() => calculateDeadlineMobile(calcStart.trim(), d, calcUnit, token));
                if (res && typeof res.value === "string") {
                  setCalcResult({ value: res.value, explanation: res.explanation });
                }
              }}
              disabled={busy}
              style={styles.primaryBtn}
            >
              <Text style={styles.primaryBtnText}>Calculer</Text>
            </Pressable>
            {calcResult && (
              <View style={styles.resultBox}>
                <Text style={styles.cardTitle}>Échéance : {formatDateFr(calcResult.value)} ({calcResult.value})</Text>
                <Text style={styles.muted}>{calcResult.explanation}</Text>
                <Pressable
                  onPress={async () => {
                    const d = Number(calcDur);
                    const updated = await runTask(() =>
                      addFolderMemoryItem(
                        folder.id,
                        {
                          kind: "deadline",
                          label: `Échéance de ${d} ${calcUnit === "days" ? "jours" : calcUnit === "weeks" ? "semaines" : "mois"}`,
                          start_date: calcStart.trim(),
                          duration_value: d,
                          duration_unit: calcUnit,
                        },
                        token,
                      ),
                    );
                    if (updated) {
                      setMemory(updated);
                      setCalcResult(null);
                    }
                  }}
                  style={styles.secondaryBtn}
                >
                  <Text style={styles.secondaryBtnText}>Enregistrer dans la mémoire</Text>
                </Pressable>
              </View>
            )}
          </View>

          <View style={styles.card}>
            <Text style={styles.cardTitle}>Ajouter une date butoir fixe</Text>
            <TextInput value={manualLabel} onChangeText={setManualLabel} placeholder="Ex. Conclusions à déposer" placeholderTextColor={colors.faint} style={styles.input} />
            <TextInput value={manualDue} onChangeText={setManualDue} placeholder="AAAA-MM-JJ" placeholderTextColor={colors.faint} style={styles.input} autoCapitalize="none" />
            <Pressable
              onPress={async () => {
                if (!manualLabel.trim() || !manualDue.trim()) return;
                const updated = await runTask(() =>
                  addFolderMemoryItem(folder.id, { kind: "deadline", label: manualLabel.trim(), due_date: manualDue.trim() }, token),
                );
                if (updated) {
                  setMemory(updated);
                  setManualLabel("");
                  setManualDue("");
                }
              }}
              style={styles.secondaryBtn}
            >
              <Text style={styles.secondaryBtnText}>Ajouter</Text>
            </Pressable>
          </View>

          <Text style={styles.sectionTitle}>Échéances ({memory?.deadlines.length ?? 0})</Text>
          {(memory?.deadlines || []).map(renderDeadlineCard)}

          <Text style={styles.sectionTitle}>Chronologie datée ({memory?.chronology.length ?? 0})</Text>
          {(memory?.chronology || []).slice(0, 40).map((e) => (
            <View key={e.id} style={styles.card}>
              <Text style={styles.accentBold}>{e.date_iso || e.date_label}</Text>
              <Text style={styles.bodyText}>{e.description}</Text>
              {e.source_doc_name ? <Text style={styles.muted}>Source : {e.source_doc_name}</Text> : null}
            </View>
          ))}
        </View>
      )}

      {/* ---------------- KIT D'AUDIENCE ---------------- */}
      {tab === "kit" && (
        <View style={styles.section}>
          <View style={styles.row}>
            <Pressable
              onPress={async () => {
                if (!token) return;
                setKitLoading(true);
                setError(null);
                try {
                  setKit(await generateFolderHearingKitMobile(folder.id, token));
                } catch (err) {
                  setError(err instanceof Error ? err.message : "Impossible de générer le kit.");
                } finally {
                  setKitLoading(false);
                }
              }}
              disabled={kitLoading}
              style={[styles.primaryBtn, { flex: 1 }]}
            >
              {kitLoading ? <ActivityIndicator size="small" color="#fff" /> : <Text style={styles.primaryBtnText}>{kit ? "Mettre à jour" : "Générer mon kit d'audience"}</Text>}
            </Pressable>
            {kit ? (
              <Pressable
                onPress={() => {
                  void Share.share({ title: kit.headline, message: formatKitShareText(kit) }).catch(() => {});
                }}
                style={styles.shareBtn}
              >
                <Ionicons name="share-social-outline" size={18} color={colors.accent} />
                <Text style={styles.secondaryBtnText}>Partager</Text>
              </Pressable>
            ) : null}
          </View>

          {!kit && !kitLoading && (
            <View style={styles.card}>
              <Text style={styles.muted}>
                Une fiche simple en langage courant : quoi dire au juge, quelles pièces apporter (à cocher), ce que l'adversaire risque de dire, comment répondre calmement et les règles à suivre.
              </Text>
            </View>
          )}

          {kit && (
            <View style={styles.section}>
              <View style={styles.navyBanner}>
                <Text style={styles.navyEyebrow}>PRÉPARATION D'AUDIENCE</Text>
                <Text style={styles.navyTitle}>{kit.headline}</Text>
              </View>
              <View style={styles.card}>
                <Text style={styles.bold}>En langage simple</Text>
                <Text style={styles.bodyText}>{kit.in_plain_words}</Text>
              </View>
              <View style={styles.card}>
                <Text style={styles.bold}>Ce que le juge va décider</Text>
                <Text style={styles.bodyText}>{kit.what_judge_decides}</Text>
              </View>
              {kit.urgent_deadlines.length > 0 && (
                <>
                  <Text style={styles.sectionTitle}>Délais à surveiller</Text>
                  {kit.urgent_deadlines.map(renderDeadlineCard)}
                </>
              )}
              <Text style={styles.sectionTitle}>Mes points essentiels à dire</Text>
              {kit.my_key_points.map((k, i) => (
                <View key={i} style={styles.card}>
                  <Text style={styles.bodyText}>
                    <Text style={styles.accentBold}>{i + 1}. </Text>
                    {k.point}
                  </Text>
                  {k.why ? <Text style={styles.muted}>{k.why}</Text> : null}
                </View>
              ))}

              <Text style={styles.sectionTitle}>Pièces à apporter (toucher pour cocher)</Text>
              {kit.pieces_to_bring.map((p, i) => {
                const key = p.doc_id || `x-${i}`;
                const checked = Boolean(checkedPieces[key]);
                return (
                  <Pressable
                    key={key}
                    onPress={() => setCheckedPieces((prev) => ({ ...prev, [key]: !prev[key] }))}
                    style={[styles.card, styles.row, checked && { borderColor: "#059669" }]}
                  >
                    <Ionicons name={checked ? "checkbox" : "square-outline"} size={20} color={checked ? "#059669" : colors.muted} />
                    <View style={{ flex: 1 }}>
                      <Text style={[styles.cardTitle, checked && { color: "#047857" }]}>{p.name}</Text>
                      <Text style={styles.small}>{p.why}</Text>
                    </View>
                  </Pressable>
                );
              })}

              {kit.expected_attacks.map((ea, i) => (
                <View key={i} style={styles.card}>
                  <Text style={[styles.small, { color: colors.warnText, fontWeight: "700" }]}>L'adversaire dira : {ea.attack}</Text>
                  <Text style={[styles.bodyText, { marginTop: 4 }]}>Ma réponse calme : {ea.calm_answer}</Text>
                </View>
              ))}

              <Text style={styles.sectionTitle}>Questions possibles du juge</Text>
              {kit.judge_questions.map((q, i) => (
                <View key={i} style={styles.card}>
                  <Text style={styles.cardTitle}>{i + 1}. {q.question}</Text>
                  {q.preparation_advice ? <Text style={styles.small}>{q.preparation_advice}</Text> : null}
                  {q.facts_to_recall.length > 0 ? <Text style={styles.muted}>À retenir : {q.facts_to_recall.join(" · ")}</Text> : null}
                </View>
              ))}

              <View style={styles.card}>
                <Text style={styles.cardTitle}>Mes règles d'or à l'audience</Text>
                {kit.conduct_rules.map((r, i) => (
                  <Text key={i} style={styles.bodyText}>{i + 1}. {r}</Text>
                ))}
              </View>
            </View>
          )}
        </View>
      )}

      {/* ---------------- ANALYSER UN ACTE ---------------- */}
      {tab === "triage" && (
        <View style={styles.section}>
          <View style={styles.card}>
            <Text style={styles.cardTitle}>Comprendre un document reçu</Text>
            <View style={styles.chipsWrap}>
              <Pressable onPress={() => setTriageMode("doc")} style={[styles.chip, triageMode === "doc" && styles.chipActive]}>
                <Text style={[styles.chipText, triageMode === "doc" && styles.chipTextActive]}>Pièce du dossier</Text>
              </Pressable>
              <Pressable onPress={() => setTriageMode("text")} style={[styles.chip, triageMode === "text" && styles.chipActive]}>
                <Text style={[styles.chipText, triageMode === "text" && styles.chipTextActive]}>Coller le texte</Text>
              </Pressable>
            </View>

            {triageMode === "doc" ? (
              <View style={styles.chipsWrap}>
                {readyDocs.map((d) => (
                  <Pressable key={d.id} onPress={() => setTriageDocId(d.id)} style={[styles.chip, triageDocId === d.id && styles.chipActive]}>
                    <Text style={[styles.chipText, triageDocId === d.id && styles.chipTextActive]}>{d.name}</Text>
                  </Pressable>
                ))}
                {readyDocs.length === 0 && <Text style={styles.muted}>Aucune pièce lisible dans ce dossier.</Text>}
              </View>
            ) : (
              <TextInput
                value={triageText}
                onChangeText={setTriageText}
                multiline
                numberOfLines={5}
                placeholder="Collez le texte exact du courrier ou de l'acte reçu…"
                placeholderTextColor={colors.faint}
                style={[styles.input, { height: 130, textAlignVertical: "top" }]}
              />
            )}

            <Pressable
              onPress={async () => {
                if (!token) return;
                if (triageMode === "doc" && !triageDocId) {
                  setError("Choisissez une pièce ci-dessus.");
                  return;
                }
                if (triageMode === "text" && triageText.trim().length < 20) {
                  setError("Collez au moins quelques lignes (20 caractères min).");
                  return;
                }
                setBusy(true);
                setError(null);
                try {
                  const payload = triageMode === "doc" ? { dossier_id: triageDocId } : { text: triageText.trim(), doc_name: "Acte reçu" };
                  setTriage(await triageFolderDocumentMobile(folder.id, payload, token));
                } catch (err) {
                  setError(err instanceof Error ? err.message : "Échec de l'analyse.");
                } finally {
                  setBusy(false);
                }
              }}
              disabled={busy}
              style={styles.primaryBtn}
            >
              {busy ? <ActivityIndicator size="small" color="#fff" /> : <Text style={styles.primaryBtnText}>Analyser cet acte</Text>}
            </Pressable>
          </View>

          {triage && (
            <View style={styles.section}>
              <View style={styles.card}>
                <View style={[styles.pill, { backgroundColor: colors.accentLight, borderColor: colors.accent, alignSelf: "flex-start" }]}>
                  <Text style={[styles.pillText, { color: colors.accent }]}>{triage.doc_kind_label}</Text>
                </View>
                <Text style={[styles.cardTitle, { marginTop: 8 }]}>{triage.headline}</Text>
                <Text style={styles.bodyText}>{triage.what_it_means}</Text>
              </View>
              {triage.deadlines.length > 0 && (
                <>
                  <Text style={styles.sectionTitle}>Délais repérés ({triage.deadlines.length})</Text>
                  {triage.deadlines.map(renderDeadlineCard)}
                </>
              )}
              <View style={styles.card}>
                <Text style={styles.cardTitle}>Ce qu'on vous demande</Text>
                {triage.obligations.map((o, i) => (
                  <Text key={i} style={styles.bodyText}>• {o}</Text>
                ))}
              </View>
              <View style={styles.card}>
                <Text style={styles.cardTitle}>Ce qui peut arriver si vous ignorez cet acte</Text>
                {triage.risks_if_ignored.length === 0 ? (
                  <Text style={styles.bodyText}>
                    Aucune conséquence précise confirmée dans les textes indexés — ne présumez pas qu'il ne se passera rien. Faites vérifier l'acte rapidement.
                  </Text>
                ) : (
                  triage.risks_if_ignored.map((r, i) => {
                    const auth = r.citation_index != null ? triage.authorities[r.citation_index - 1] : undefined;
                    return (
                      <View key={i} style={{ gap: 3 }}>
                        <Text style={styles.bodyText}>• {r.text}</Text>
                        {auth ? <Text style={styles.muted}>Source : {auth.label}</Text> : null}
                      </View>
                    );
                  })
                )}
              </View>
              <View style={styles.card}>
                <Text style={styles.cardTitle}>Plan d'action</Text>
                {triage.action_plan.map((a) => (
                  <Text key={a.step} style={styles.bodyText}>
                    <Text style={styles.accentBold}>{a.step}. {a.action} </Text>
                    {a.detail ? `— ${a.detail}` : ""}
                  </Text>
                ))}
              </View>
              <Pressable
                onPress={() => {
                  const txt = [
                    triage.headline,
                    "",
                    triage.what_it_means,
                    "",
                    "DÉLAIS",
                    ...triage.deadlines.map((d) => `- ${d.label} : ${d.due_date || "date de départ à confirmer"}`),
                    "",
                    "PLAN D'ACTION",
                    ...triage.action_plan.map((a) => `${a.step}. ${a.action} — ${a.detail}`),
                    "",
                    "Généré avec Yawoto",
                  ].join("\n");
                  void Share.share({ title: triage.doc_kind_label, message: txt }).catch(() => {});
                }}
                style={styles.secondaryBtn}
              >
                <Text style={styles.secondaryBtnText}>Partager le résumé</Text>
              </Pressable>
            </View>
          )}
        </View>
      )}

      {/* ---------------- CITE CHECK ---------------- */}
      {tab === "citecheck" && (
        <View style={styles.section}>
          <View style={styles.card}>
            <Text style={styles.cardTitle}>Vérifier les citations d'un texte</Text>
            <Text style={styles.muted}>Collez vos conclusions ou une réponse IA : vérification mot à mot contre les textes officiels.</Text>
            <TextInput
              value={ccText}
              onChangeText={setCcText}
              multiline
              numberOfLines={6}
              placeholder="Ex. Selon l'article 123 du Code du travail : « … »"
              placeholderTextColor={colors.faint}
              style={[styles.input, { height: 140, textAlignVertical: "top" }]}
            />
            <Pressable
              onPress={async () => {
                if (ccText.trim().length < 3) return;
                const res = await runTask(() => citeCheckTextMobile(ccText.trim(), token));
                if (res) setCcReport(res);
              }}
              disabled={busy}
              style={styles.primaryBtn}
            >
              {busy ? <ActivityIndicator size="small" color="#fff" /> : <Text style={styles.primaryBtnText}>Vérifier les citations</Text>}
            </Pressable>
          </View>

          {ccReport && (
            <View style={styles.section}>
              <View style={styles.card}>
                <View style={styles.chipsWrap}>
                  <View style={[styles.pill, { backgroundColor: "rgba(5,150,105,0.14)", borderColor: "transparent" }]}>
                    <Text style={styles.pillTextDark}>{ccReport.counts.green || 0} conforme(s)</Text>
                  </View>
                  <View style={[styles.pill, { backgroundColor: colors.warnBg, borderColor: "transparent" }]}>
                    <Text style={styles.pillText}>{ccReport.counts.amber || 0} à vérifier</Text>
                  </View>
                  <View style={[styles.pill, { backgroundColor: colors.dangerBg, borderColor: "transparent" }]}>
                    <Text style={[styles.pillText, { color: colors.danger }]}>{ccReport.counts.red || 0} à risque</Text>
                  </View>
                </View>
                <Text style={styles.small}>{ccReport.overall_summary}</Text>
              </View>
              {ccReport.items.map((it) => {
                const t = toneStyle(it.signal === "red" ? "red" : it.signal === "amber" ? "amber" : "green");
                return (
                  <View key={it.id} style={styles.card}>
                    <View style={styles.rowBetween}>
                      <Text style={[styles.cardTitle, { flex: 1, marginRight: 6 }]}>{it.reference_text}</Text>
                      <View style={[styles.pill, { backgroundColor: t.bg, borderColor: t.border }]}>
                        <Text style={[styles.pillText, { color: t.fg }]}>{it.signal === "green" ? "Conforme" : it.signal === "red" ? "À risque" : "À vérifier"}</Text>
                      </View>
                    </View>
                    <Text style={styles.bodyText}>{it.summary}</Text>
                    {it.details.map((d, i) => (
                      <Text key={i} style={styles.small}>• {d}</Text>
                    ))}
                    {it.source_url ? (
                      <Pressable onPress={() => { void Linking.openURL(it.source_url as string).catch(() => {}); }}>
                        <Text style={styles.linkText}>Ouvrir la source officielle</Text>
                      </Pressable>
                    ) : null}
                  </View>
                );
              })}
            </View>
          )}
        </View>
      )}
    </View>
  );
}

const makeStyles = (colors: ThemeColors) =>
  StyleSheet.create({
    wrap: { gap: 12, marginTop: 4 },
    subTabs: { flexDirection: "row", flexWrap: "wrap", gap: 6 },
    subTabBtn: {
      borderWidth: 1,
      borderColor: colors.border,
      backgroundColor: colors.surfaceElevated,
      borderRadius: 999,
      paddingHorizontal: 11,
      paddingVertical: 7,
    },
    subTabBtnActive: { backgroundColor: colors.accent, borderColor: colors.accent },
    subTabText: { fontSize: 12, fontWeight: "600", color: colors.inkSoft },
    subTabTextActive: { color: "#FFFFFF" },
    section: { gap: 10 },
    card: { backgroundColor: colors.surfaceElevated, borderWidth: 1, borderColor: colors.border, borderRadius: 14, padding: 13, gap: 6 },
    cardTitle: { fontSize: 14, fontWeight: "700", color: colors.ink, fontFamily: serifFont },
    bodyText: { fontSize: 13, lineHeight: 20, color: colors.ink },
    small: { fontSize: 12, lineHeight: 18, color: colors.inkSoft },
    muted: { fontSize: 11, lineHeight: 16, color: colors.muted },
    quote: { fontSize: 12, lineHeight: 18, fontStyle: "italic", color: colors.inkSoft, borderLeftWidth: 2, borderLeftColor: colors.accent, paddingLeft: 8, marginTop: 2 },
    bold: { fontSize: 13, fontWeight: "700", color: colors.ink },
    accentBold: { fontSize: 13, fontWeight: "700", color: colors.accent },
    sectionTitle: { fontSize: 14, fontWeight: "700", color: colors.ink, marginTop: 6 },
    row: { flexDirection: "row", alignItems: "center", gap: 8, flexWrap: "wrap" },
    rowBetween: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: 8 },
    statsRow: { flexDirection: "row", gap: 8, marginVertical: 4 },
    statBox: { flex: 1, backgroundColor: colors.surface, borderRadius: 10, padding: 10, alignItems: "center" },
    statNum: { fontSize: 20, fontWeight: "700", color: colors.ink },
    chipsWrap: { flexDirection: "row", flexWrap: "wrap", gap: 6, marginTop: 4 },
    chip: { borderWidth: 1, borderColor: colors.border, borderRadius: 999, paddingHorizontal: 10, paddingVertical: 5, backgroundColor: colors.surface },
    chipActive: { backgroundColor: colors.accentLight, borderColor: colors.accent },
    chipText: { fontSize: 11, color: colors.inkSoft, fontWeight: "500" },
    chipTextActive: { color: colors.accent, fontWeight: "700" },
    pill: { alignSelf: "flex-start", borderWidth: 1, borderRadius: 999, paddingHorizontal: 8, paddingVertical: 3 },
    pillText: { fontSize: 10, fontWeight: "700", color: colors.warnText },
    pillTextDark: { fontSize: 10, fontWeight: "700", color: colors.ink },
    input: {
      borderWidth: 1,
      borderColor: colors.border,
      borderRadius: 10,
      backgroundColor: colors.surface,
      color: colors.ink,
      paddingHorizontal: 11,
      paddingVertical: 9,
      fontSize: 13,
    },
    primaryBtn: { backgroundColor: colors.accent, borderRadius: 12, paddingVertical: 11, paddingHorizontal: 14, alignItems: "center", justifyContent: "center", flexDirection: "row", gap: 6 },
    primaryBtnSmall: { backgroundColor: colors.accent, borderRadius: 10, paddingVertical: 7, paddingHorizontal: 12 },
    primaryBtnText: { color: "#FFFFFF", fontSize: 13, fontWeight: "700" },
    primaryBtnTextSmall: { color: "#FFFFFF", fontSize: 11, fontWeight: "700" },
    secondaryBtn: { borderWidth: 1, borderColor: colors.accent, borderRadius: 12, paddingVertical: 9, paddingHorizontal: 12, alignItems: "center", flexDirection: "row", justifyContent: "center", gap: 6 },
    secondaryBtnText: { color: colors.accent, fontSize: 12, fontWeight: "700" },
    shareBtn: { borderWidth: 1, borderColor: colors.accent, borderRadius: 12, paddingHorizontal: 12, flexDirection: "row", alignItems: "center", justifyContent: "center", gap: 4 },
    resultBox: { backgroundColor: colors.accentLight, borderRadius: 12, padding: 10, gap: 6 },
    confirmBox: { marginTop: 6, paddingTop: 8, borderTopWidth: 1, borderTopColor: colors.border, gap: 6 },
    navyBanner: { backgroundColor: "#0B1B34", borderRadius: 16, padding: 16 },
    navyEyebrow: { color: "#E8BC4A", fontSize: 10, fontWeight: "700", letterSpacing: 1 },
    navyTitle: { color: "#FFFFFF", fontSize: 19, fontWeight: "700", fontFamily: serifFont, marginTop: 4 },
    loadingRow: { flexDirection: "row", alignItems: "center", gap: 8, paddingVertical: 10 },
    errorBox: { backgroundColor: colors.dangerBg, borderColor: colors.dangerBorder, borderWidth: 1, borderRadius: 12, padding: 11, gap: 4 },
    errorText: { color: colors.danger, fontSize: 12, lineHeight: 17 },
    linkText: { color: colors.accent, fontSize: 12, fontWeight: "700", marginTop: 4 },
  });
