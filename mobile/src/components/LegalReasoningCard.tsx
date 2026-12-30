import React, { useMemo, useState } from "react";
import { Linking, Pressable, StyleSheet, Text, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import type { EvidenceChunk, LegalReasoningChain } from "../lib/api";
import type { ThemeColors } from "../theme";
import { useTheme } from "../theme-context";

export function asReasoningChain(raw: unknown): LegalReasoningChain | null {
  if (!raw || typeof raw !== "object") return null;
  const obj = raw as Partial<LegalReasoningChain>;
  if (!Array.isArray(obj.issues)) return null;
  const strs = (v: unknown): string[] =>
    Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
  return {
    method: typeof obj.method === "string" ? obj.method : "",
    qualification: typeof obj.qualification === "string" ? obj.qualification : "",
    competence_and_burden: typeof obj.competence_and_burden === "string" ? obj.competence_and_burden : "",
    hierarchy_notes: strs(obj.hierarchy_notes),
    issues: obj.issues.filter(
      (i): i is LegalReasoningChain["issues"][number] =>
        Boolean(i) && typeof (i as { title?: unknown }).title === "string",
    ),
    gaps: strs(obj.gaps),
    next_steps: strs(obj.next_steps),
    evidence_labels: strs(obj.evidence_labels),
    source: typeof obj.source === "string" ? obj.source : "heuristic",
  };
}

function riskLabel(level: string): string {
  switch (level) {
    case "favorable":
      return "Plutôt favorable";
    case "equilibre":
      return "Équilibré";
    case "defavorable":
      return "Défavorable";
    default:
      return "À établir";
  }
}

export default function LegalReasoningCard({
  chain,
  evidence = [],
}: {
  chain: LegalReasoningChain;
  evidence?: EvidenceChunk[];
}) {
  const { colors } = useTheme();
  const styles = useMemo(() => makeStyles(colors), [colors]);
  const [open, setOpen] = useState(false);
  if (!chain.issues.length && !chain.qualification) return null;

  return (
    <View style={styles.card}>
      <Pressable
        onPress={() => setOpen((v) => !v)}
        style={styles.header}
        accessibilityRole="button"
        accessibilityLabel="Raisonnement juridique structuré"
      >
        <View style={styles.headerLeft}>
          <Ionicons name="git-network-outline" size={15} color={colors.accent} />
          <Text style={styles.title}>Raisonnement juridique</Text>
          <View style={styles.countPill}>
            <Text style={styles.countPillText}>{chain.issues.length} point(s)</Text>
          </View>
        </View>
        <Ionicons name={open ? "chevron-up" : "chevron-down"} size={16} color={colors.muted} />
      </Pressable>

      {open && (
        <View style={styles.body}>
          {chain.qualification ? (
            <View style={styles.infoBox}>
              <Text style={styles.bodyText}>
                <Text style={styles.bold}>Qualification : </Text>
                {chain.qualification}
              </Text>
            </View>
          ) : null}

          {chain.hierarchy_notes.slice(0, 3).map((n, i) => (
            <Text key={`h-${i}`} style={styles.smallNote}>
              • {n}
            </Text>
          ))}

          {chain.issues.map((iss, idx) => {
            const labels = iss.rule_indices
              .filter((n) => n >= 1 && n <= (chain.evidence_labels.length || evidence.length))
              .map((n) => ({ n, label: chain.evidence_labels[n - 1] || `Extrait ${n}`, url: evidence[n - 1]?.url }));
            return (
              <View key={`i-${idx}`} style={styles.issueCard}>
                <View style={styles.issueTop}>
                  <Text style={styles.issueTitle}>
                    {idx + 1}. {iss.title}
                  </Text>
                  <View
                    style={[
                      styles.riskPill,
                      iss.risk_level === "favorable"
                        ? styles.riskFav
                        : iss.risk_level === "defavorable"
                          ? styles.riskBad
                          : styles.riskNeutral,
                    ]}
                  >
                    <Text style={styles.riskText}>{riskLabel(iss.risk_level)}</Text>
                  </View>
                </View>

                {labels.length > 0 && (
                  <View style={styles.chipsRow}>
                    {labels.map((l) =>
                      l.url ? (
                        <Pressable
                          key={l.n}
                          onPress={() => {
                            void Linking.openURL(l.url as string).catch(() => {});
                          }}
                          style={styles.chipLink}
                        >
                          <Text style={styles.chipLinkText} numberOfLines={1}>
                            Extrait {l.n}
                          </Text>
                        </Pressable>
                      ) : (
                        <View key={l.n} style={styles.chipPlain}>
                          <Text style={styles.chipPlainText} numberOfLines={1}>
                            Extrait {l.n}
                          </Text>
                        </View>
                      ),
                    )}
                  </View>
                )}

                {iss.subsumption ? (
                  <Text style={styles.bodyText}>
                    <Text style={styles.boldAccent}>Application : </Text>
                    {iss.subsumption}
                  </Text>
                ) : null}
                {iss.opposing_argument ? (
                  <View style={styles.oppBox}>
                    <Text style={styles.bodyText}>
                      <Text style={styles.bold}>Contre-argument adverse : </Text>
                      {iss.opposing_argument}
                    </Text>
                  </View>
                ) : null}
                {iss.rebuttal ? (
                  <View style={styles.rebBox}>
                    <Text style={styles.bodyText}>
                      <Text style={styles.bold}>Réponse : </Text>
                      {iss.rebuttal}
                    </Text>
                  </View>
                ) : null}
                {iss.missing_facts.length > 0 ? (
                  <Text style={styles.mutedText}>Faits à établir : {iss.missing_facts.join(" · ")}</Text>
                ) : null}
              </View>
            );
          })}

          {chain.gaps.length > 0 && (
            <View style={styles.gapBox}>
              <Text style={styles.bold}>Points non couverts par les sources indexées</Text>
              {chain.gaps.map((g, i) => (
                <Text key={i} style={styles.bodyText}>
                  • {g}
                </Text>
              ))}
            </View>
          )}

          {chain.next_steps.length > 0 && (
            <View style={styles.infoBox}>
              <Text style={styles.bold}>Prochaines actions</Text>
              {chain.next_steps.map((s, i) => (
                <Text key={i} style={styles.bodyText}>
                  {i + 1}. {s}
                </Text>
              ))}
            </View>
          )}
        </View>
      )}
    </View>
  );
}

const makeStyles = (colors: ThemeColors) =>
  StyleSheet.create({
    card: {
      borderWidth: 1,
      borderColor: colors.accent,
      borderRadius: 14,
      backgroundColor: colors.accentLight,
      overflow: "hidden",
    },
    header: {
      flexDirection: "row",
      alignItems: "center",
      justifyContent: "space-between",
      paddingHorizontal: 12,
      paddingVertical: 10,
      gap: 8,
    },
    headerLeft: { flexDirection: "row", alignItems: "center", gap: 6, flexWrap: "wrap", flex: 1 },
    title: { fontSize: 12, fontWeight: "700", color: colors.ink },
    countPill: {
      backgroundColor: colors.surfaceElevated,
      borderRadius: 999,
      paddingHorizontal: 7,
      paddingVertical: 2,
    },
    countPillText: { fontSize: 10, fontWeight: "600", color: colors.accent },
    body: {
      borderTopWidth: 1,
      borderTopColor: colors.border,
      backgroundColor: colors.surfaceElevated,
      padding: 12,
      gap: 9,
    },
    infoBox: { backgroundColor: colors.surface, borderRadius: 10, padding: 10, gap: 3 },
    bodyText: { fontSize: 12, lineHeight: 18, color: colors.ink },
    bold: { fontWeight: "700", color: colors.ink },
    boldAccent: { fontWeight: "700", color: colors.accent },
    smallNote: { fontSize: 11, lineHeight: 16, color: colors.inkSoft },
    issueCard: { borderWidth: 1, borderColor: colors.border, borderRadius: 12, padding: 10, gap: 6, backgroundColor: colors.surface },
    issueTop: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: 6 },
    issueTitle: { fontSize: 12, fontWeight: "700", color: colors.ink, flex: 1 },
    riskPill: { borderRadius: 999, paddingHorizontal: 8, paddingVertical: 2 },
    riskFav: { backgroundColor: "rgba(5,150,105,0.14)" },
    riskBad: { backgroundColor: colors.dangerBg },
    riskNeutral: { backgroundColor: colors.warnBg },
    riskText: { fontSize: 10, fontWeight: "600", color: colors.ink },
    chipsRow: { flexDirection: "row", flexWrap: "wrap", gap: 5 },
    chipLink: { borderWidth: 1, borderColor: colors.accent, borderRadius: 6, paddingHorizontal: 7, paddingVertical: 2, backgroundColor: colors.accentLight },
    chipLinkText: { fontSize: 10, fontWeight: "600", color: colors.accent, maxWidth: 180 },
    chipPlain: { borderWidth: 1, borderColor: colors.border, borderRadius: 6, paddingHorizontal: 7, paddingVertical: 2 },
    chipPlainText: { fontSize: 10, color: colors.inkSoft, maxWidth: 180 },
    oppBox: { borderLeftWidth: 3, borderLeftColor: colors.warnBorder, paddingLeft: 8 },
    rebBox: { borderLeftWidth: 3, borderLeftColor: colors.accent, paddingLeft: 8 },
    mutedText: { fontSize: 11, color: colors.muted },
    gapBox: { borderWidth: 1, borderColor: colors.warnBorder, backgroundColor: colors.warnBg, borderRadius: 10, padding: 10, gap: 4 },
  });
