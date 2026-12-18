// Démarches administratives: life-event guides + full thematic catalog from
// service-public.gov.bf. Search + expandable guides + theme chips + procedure
// cards with cost, delay, documents and the official fiche link.
import React, { useEffect, useMemo, useState } from "react";
import {
  ActivityIndicator,
  FlatList,
  Linking,
  Pressable,
  SectionList,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { SafeAreaView } from "react-native-safe-area-context";
import { useTheme } from "../../src/theme-context";
import { useAuth } from "../../src/lib/auth";
import {
  listProcedures,
  type ProcedureGuide,
  type ProcedureItem,
  type ThematicProcedure,
} from "../../src/lib/api";

function ProcedureCard({ proc }: { proc: ProcedureItem }) {
  const { colors } = useTheme();
  return (
    <View style={[styles.procCard, { backgroundColor: colors.surfaceElevated, borderColor: colors.border }]}>
      <View style={styles.procHeader}>
        <Text style={[styles.procTitle, { color: colors.ink }]}>{proc.title}</Text>
        <View style={styles.badgeRow}>
          {proc.cost ? (
            <View style={[styles.badge, { borderColor: colors.accent }]}>
              <Text style={[styles.badgeText, { color: colors.accent }]}>{proc.cost}</Text>
            </View>
          ) : null}
          {proc.delay ? (
            <View style={[styles.badge, { borderColor: colors.border }]}>
              <Text style={[styles.badgeText, { color: colors.muted }]}>Délai : {proc.delay}</Text>
            </View>
          ) : null}
        </View>
      </View>
      {proc.theme ? <Text style={[styles.procTheme, { color: colors.muted }]}>{proc.theme}</Text> : null}
      {proc.description ? (
        <Text style={[styles.procDesc, { color: colors.muted }]}>{proc.description}</Text>
      ) : null}
      <View style={styles.procFooter}>
        {proc.public ? <Text style={[styles.procPublic, { color: colors.muted }]}>{proc.public}</Text> : null}
        <Pressable onPress={() => Linking.openURL(proc.url)} style={styles.ficheLink}>
          <Text style={[styles.ficheLinkText, { color: colors.accent }]}>Fiche officielle</Text>
          <Ionicons name="open-outline" size={12} color={colors.accent} />
        </Pressable>
      </View>
    </View>
  );
}

export default function DemarchesScreen() {
  const { colors } = useTheme();
  const { token } = useAuth();
  const [guides, setGuides] = useState<ProcedureGuide[] | null>(null);
  const [themes, setThemes] = useState<{ slug: string; procedures: ThematicProcedure[] }[]>([]);
  const [selectedTheme, setSelectedTheme] = useState("");
  const [search, setSearch] = useState("");
  const [expanded, setExpanded] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!token) return;
    let cancelled = false;
    listProcedures(token)
      .then((data) => {
        if (!cancelled) {
          setGuides(data.guides);
          setThemes(data.themes ?? []);
        }
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Une erreur est survenue.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [token]);

  const filteredGuides = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return guides ?? [];
    return (guides ?? []).filter((g) => {
      if (g.title.toLowerCase().includes(q) || g.subtitle.toLowerCase().includes(q)) return true;
      return g.procedures.some(
        (p) => p.title.toLowerCase().includes(q) || p.description.toLowerCase().includes(q),
      );
    });
  }, [guides, search]);

  const catalogProcedures = useMemo(() => {
    const q = search.trim().toLowerCase();
    const group = selectedTheme ? themes.find((t) => t.slug === selectedTheme) : null;
    const procs = group ? group.procedures : themes.flatMap((t) => t.procedures);
    if (!q) return procs.slice(0, 40);
    return procs.filter(
      (p) => p.title.toLowerCase().includes(q) || p.summary.toLowerCase().includes(q),
    ).slice(0, 40);
  }, [themes, selectedTheme, search]);

  if (loading) {
    return (
      <SafeAreaView style={[styles.container, { backgroundColor: colors.paper }]}>
        <ActivityIndicator size="large" color={colors.accent} style={styles.center} />
      </SafeAreaView>
    );
  }

  return (
    <SafeAreaView style={[styles.container, { backgroundColor: colors.paper }]}>
      <View style={styles.header}>
        <Ionicons name="list-outline" size={24} color={colors.gold} />
        <Text style={[styles.title, { color: colors.ink }]}>Démarches administratives</Text>
      </View>
      <Text style={[styles.subtitle, { color: colors.muted }]}>
        Procédures de la vie courante : documents requis, coût, délais et organismes compétents.
      </Text>
      <TextInput
        style={[styles.searchInput, { color: colors.ink, borderColor: colors.border, backgroundColor: colors.surface }]}
        placeholder="Rechercher une démarche (nationalité, permis, mariage, entreprise…)"
        placeholderTextColor={colors.muted}
        value={search}
        onChangeText={setSearch}
      />
      {error ? <Text style={[styles.errorText, { color: colors.danger }]}>{error}</Text> : null}

      <FlatList
        data={filteredGuides}
        keyExtractor={(item) => item.slug}
        ListHeaderComponent={<Text style={[styles.sectionTitle, { color: colors.ink }]}>Guides par événement de vie</Text>}
        renderItem={({ item: guide }) => {
          const isOpen = expanded === guide.slug;
          return (
            <View style={[styles.guideCard, { backgroundColor: colors.surface, borderColor: colors.border }]}>
              <Pressable onPress={() => setExpanded(isOpen ? null : guide.slug)} style={styles.guideHeader}>
                <View style={styles.guideTitleWrap}>
                  <Text style={[styles.guideTitle, { color: colors.ink }]}>{guide.title}</Text>
                  {guide.subtitle ? (
                    <Text style={[styles.guideSubtitle, { color: colors.muted }]}>{guide.subtitle}</Text>
                  ) : null}
                </View>
                <View style={styles.guideRight}>
                  <View style={[styles.badge, { borderColor: colors.accent }]}>
                    <Text style={[styles.badgeText, { color: colors.accent }]}>
                      {guide.procedures.length} procédure{guide.procedures.length > 1 ? "s" : ""}
                    </Text>
                  </View>
                  <Ionicons name={isOpen ? "chevron-up-outline" : "chevron-down-outline"} size={16} color={colors.muted} />
                </View>
              </Pressable>
              {isOpen ? (
                <View style={styles.guideProcs}>
                  {guide.procedures.map((proc) => (
                    <ProcedureCard key={proc.url} proc={proc} />
                  ))}
                </View>
              ) : null}
            </View>
          );
        }}
        ListFooterComponent={
          <>
            <Text style={[styles.sectionTitle, { color: colors.ink }]}>Catalogue thématique</Text>
            <View style={styles.themeChips}>
              <FlatList
                horizontal
                data={[{ slug: "", procedures: [] }, ...themes]}
                keyExtractor={(t) => t.slug || "tous"}
                showsHorizontalScrollIndicator={false}
                renderItem={({ item: t }) => {
                  const active = selectedTheme === t.slug;
                  return (
                    <Pressable
                      onPress={() => setSelectedTheme(active ? "" : t.slug)}
                      style={[
                        styles.themeChip,
                        { borderColor: active ? colors.accent : colors.border, backgroundColor: active ? colors.accentLight : colors.surface },
                      ]}
                    >
                      <Text style={[styles.themeChipText, { color: active ? colors.accent : colors.muted }]}>
                        {t.slug || "Tous"}
                      </Text>
                    </Pressable>
                  );
                }}
              />
            </View>
            {catalogProcedures.map((proc) => (
              <View key={proc.url} style={[styles.procCard, { backgroundColor: colors.surfaceElevated, borderColor: colors.border }]}>
                <Text style={[styles.procTitle, { color: colors.ink }]}>{proc.title}</Text>
                {proc.summary && proc.summary !== proc.title ? (
                  <Text style={[styles.procDesc, { color: colors.muted }]}>{proc.summary}</Text>
                ) : null}
                <Pressable onPress={() => Linking.openURL(proc.url)} style={styles.ficheLink}>
                  <Text style={[styles.ficheLinkText, { color: colors.accent }]}>Fiche officielle</Text>
                  <Ionicons name="open-outline" size={12} color={colors.accent} />
                </Pressable>
              </View>
            ))}
          </>
        }
      />
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1 },
  center: { flex: 1, justifyContent: "center", alignItems: "center" },
  header: { flexDirection: "row", alignItems: "center", gap: 8, paddingHorizontal: 16, paddingTop: 16 },
  title: { fontSize: 22, fontWeight: "700" },
  subtitle: { fontSize: 12, paddingHorizontal: 16, marginTop: 4 },
  searchInput: { margin: 16, borderWidth: 1, borderRadius: 10, paddingHorizontal: 12, paddingVertical: 10, fontSize: 14 },
  sectionTitle: { fontSize: 13, fontWeight: "600", paddingHorizontal: 16, marginTop: 12, marginBottom: 6 },
  guideCard: { marginHorizontal: 16, marginBottom: 10, borderWidth: 1, borderRadius: 12, overflow: "hidden" },
  guideHeader: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", padding: 12 },
  guideTitleWrap: { flex: 1, paddingRight: 8 },
  guideTitle: { fontSize: 15, fontWeight: "600" },
  guideSubtitle: { fontSize: 11, marginTop: 2 },
  guideRight: { flexDirection: "row", alignItems: "center", gap: 6 },
  guideProcs: { padding: 8, gap: 8 },
  procCard: { borderWidth: 1, borderRadius: 10, padding: 12, marginHorizontal: 16, marginBottom: 10 },
  procHeader: { flexDirection: "row", justifyContent: "space-between", alignItems: "flex-start", gap: 8 },
  procTitle: { fontSize: 14, fontWeight: "600", flex: 1 },
  procTheme: { fontSize: 11, marginTop: 2 },
  procDesc: { fontSize: 12, marginTop: 6, lineHeight: 17 },
  procFooter: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", marginTop: 8 },
  procPublic: { fontSize: 10 },
  badgeRow: { flexDirection: "row", gap: 4 },
  badge: { borderWidth: 1, borderRadius: 20, paddingHorizontal: 6, paddingVertical: 2 },
  badgeText: { fontSize: 10, fontWeight: "500" },
  ficheLink: { flexDirection: "row", alignItems: "center", gap: 4, marginTop: 8 },
  ficheLinkText: { fontSize: 11, fontWeight: "500" },
  themeChips: { paddingHorizontal: 12, paddingVertical: 10 },
  themeChip: { borderWidth: 1, borderRadius: 20, paddingHorizontal: 10, paddingVertical: 5, marginRight: 6 },
  themeChipText: { fontSize: 11 },
  errorText: { paddingHorizontal: 16, fontSize: 12 },
});
