// Sources browser: two-level in-screen flow —
//   1. document list grouped by corpus folder, topped by a "recent
//      publications" card (veille, last 3 months), with full-text search
//   2. document reader: full text in reading order, with an article jump
//      (chips + "Aller à l'article" input) when the document is structured
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ActivityIndicator,
  FlatList,
  Linking,
  Modal,
  Pressable,
  SectionList,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useFocusEffect } from "expo-router";
import { SafeAreaView } from "react-native-safe-area-context";
import {
  getArticle,
  getSourceContent,
  listArticles,
  listFreshnessEvents,
  listSources,
  searchEvidence,
  type ArticleIndexEntry,
  type ArticleLookupResponse,
  type EvidenceChunk,
  type FreshnessEvent,
  type SourceContent,
  type SourceListItem,
} from "../../src/lib/api";
import { useAuth } from "../../src/lib/auth";
import { localLongDate, relativeDate } from "../../src/lib/format";
import { serifFont, type ThemeColors } from "../../src/theme";
import { useTheme } from "../../src/theme-context";

const FOLDER_LABELS: Record<string, string> = {
  bf: "Burkina Faso",
  ohada: "OHADA",
  uemoa: "UEMOA",
  cima: "CIMA",
};

const FOLDER_ORDER = ["bf", "ohada", "uemoa", "cima", "autres"];

const DOMAIN_LABELS: Record<string, string> = {
  constitution: "Constitution",
  criminal_law: "Droit pénal",
  civil_law: "Droit civil",
  family_code: "Droit de la famille",
  labor_code: "Droit du travail",
  tax_law: "Droit fiscal",
  commercial_law: "Droit commercial",
  ohada_law: "Droit OHADA",
  administrative_law: "Droit administratif",
  land_law: "Droit foncier",
  procurement_law: "Marchés publics",
  environmental_law: "Droit de l'environnement",
  immigration: "Immigration",
  public_service: "Fonction publique",
  elections: "Élections",
  health_regulations: "Réglementation sanitaire",
  education_regulations: "Droit de l'éducation",
  government_procedures: "Démarches administratives",
  traffic_law: "Droit de la circulation",
  social_security: "Sécurité sociale",
  mining_law: "Droit minier",
  digital_law: "Numérique et télécommunications",
  customs_law: "Douanes",
  agriculture_law: "Agriculture et élevage",
  water_energy: "Eau et énergie",
  transport_law: "Transports",
  public_finance: "Finances publiques",
  banking_law: "Banque et monnaie",
  insurance_law: "Assurances",
  justice_organization: "Organisation judiciaire",
  decentralization: "Collectivités locales",
  consumer_law: "Consommation et concurrence",
  investment_law: "Investissements",
  cooperatives: "Coopératives et mutuelles",
  forestry_wildlife: "Forêts et faune",
  culture_tourism: "Culture et tourisme",
  defense_security: "Défense et sécurité nationale",
  press_media: "Communication et médias",
  civil_status: "État civil et nationalité",
  urbanism_housing: "Urbanisme et habitat",
  intellectual_property: "Propriété intellectuelle",
  human_rights: "Droits humains",
  youth_sports: "Jeunesse et sports",
};

function domainLabel(slug: string): string {
  return DOMAIN_LABELS[slug] ?? slug.replace(/_/g, " ");
}

function folderLabel(folder: string): string {
  return FOLDER_LABELS[folder] ?? "Autres";
}

function folderKey(folder: string): string {
  return FOLDER_LABELS[folder] ? folder : "autres";
}

/** Authorities whose publications are actual legal texts (mirrors web veille). */
const LEGAL_AUTHORITIES = new Set([
  "law",
  "official_gazette",
  "constitution",
  "case_law",
  "regulation",
]);

const VEILLE_WINDOW_MS = 90 * 24 * 3600 * 1000;
const VEILLE_ROWS = 5;

function isLegalTextEvent(ev: FreshnessEvent): boolean {
  const authority = ev.metadata?.authority;
  return typeof authority === "string" && LEGAL_AUTHORITIES.has(authority);
}

/**
 * The article lookup returns every chunk tagged with the article — the parent
 * (full text) AND its child excerpts (alinéas). Render only the "maximal"
 * chunks: a chunk whose content is contained in another returned chunk is a
 * child excerpt and would duplicate the parent's text (web app parity).
 */
function maximalChunks(data: ArticleLookupResponse) {
  const chunks = data.chunks;
  return chunks.filter(
    (c, i) =>
      !chunks.some(
        (o, j) =>
          j !== i &&
          o.content.includes(c.content) &&
          (o.content.length > c.content.length || j < i),
      ),
  );
}

export default function ExplorerScreen() {
  const { token } = useAuth();
  const { colors } = useTheme();
  const styles = useMemo(() => makeStyles(colors), [colors]);

  // Level 1: documents + search + veille.
  const [sources, setSources] = useState<SourceListItem[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<EvidenceChunk[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [events, setEvents] = useState<FreshnessEvent[] | null>(null);

  // Level 2: document reader (full text + article index for jumping).
  const [doc, setDoc] = useState<SourceListItem | null>(null);
  const [content, setContent] = useState<SourceContent | null>(null);
  const [contentLoading, setContentLoading] = useState(false);
  const [contentError, setContentError] = useState<string | null>(null);
  const [articles, setArticles] = useState<ArticleIndexEntry[] | null>(null);

  // Article view inside the reader (null = full text).
  const [selectedArticle, setSelectedArticle] = useState<string | null>(null);
  const [articleData, setArticleData] = useState<ArticleLookupResponse | null>(null);
  const [articleLoading, setArticleLoading] = useState(false);
  const [articleError, setArticleError] = useState<string | null>(null);
  const [jumpInput, setJumpInput] = useState("");
  const [jumpError, setJumpError] = useState<string | null>(null);
  // Sequence guard: a slow response must never overwrite a newer state
  // (or reopen the reader after the user went back).
  const articleRequestRef = useRef(0);

  const reload = useCallback(() => {
    if (!token) return;
    setLoading(true);
    setLoadError(null);
    listSources()
      .then(setSources)
      .catch((err) =>
        setLoadError(err instanceof Error ? err.message : "Une erreur est survenue."),
      )
      .finally(() => setLoading(false));
    listFreshnessEvents(100)
      .then((rows) => setEvents(rows.filter(isLegalTextEvent)))
      .catch(() => setEvents(null));
  }, [token]);

  useFocusEffect(
    useCallback(() => {
      reload();
    }, [reload]),
  );

  // Debounced full-text search (min 2 chars); replaces the document list.
  useEffect(() => {
    const q = query.trim();
    if (q.length < 2) {
      setResults(null);
      setSearching(false);
      return;
    }
    setSearching(true);
    const t = setTimeout(() => {
      searchEvidence(q)
        .then((res) => setResults(res.results))
        .catch(() => setResults([]))
        .finally(() => setSearching(false));
    }, 400);
    return () => clearTimeout(t);
  }, [query]);

  const [selectedDomain, setSelectedDomain] = useState("");
  const [domainPickerOpen, setDomainPickerOpen] = useState(false);

  const domainFacets = useMemo(() => {
    const counts = new Map<string, number>();
    for (const s of sources ?? []) {
      for (const d of s.legal_domains ?? []) counts.set(d, (counts.get(d) ?? 0) + 1);
    }
    return [...counts.entries()].sort((a, b) => b[1] - a[1]);
  }, [sources]);

  const sections = useMemo(() => {
    if (!sources) return [];
    const groups = new Map<string, SourceListItem[]>();
    for (const s of sources) {
      if (selectedDomain && !(s.legal_domains ?? []).includes(selectedDomain)) continue;
      const key = folderKey(s.folder);
      const list = groups.get(key);
      if (list) list.push(s);
      else groups.set(key, [s]);
    }
    return FOLDER_ORDER.filter((f) => groups.has(f)).map((f) => ({
      title: folderLabel(f),
      data: groups.get(f) ?? [],
    }));
  }, [sources, selectedDomain]);

  const recentEvents = useMemo(() => {
    const cutoff = Date.now() - VEILLE_WINDOW_MS;
    return (events ?? [])
      .filter((ev) => {
        const t = Date.parse(ev.detected_at);
        return !Number.isNaN(t) && t >= cutoff;
      })
      .slice(0, VEILLE_ROWS);
  }, [events]);

  function loadArticle(documentId: string, articleNumber: string) {
    const requestId = ++articleRequestRef.current;
    setSelectedArticle(articleNumber);
    setArticleData(null);
    setArticleError(null);
    setArticleLoading(true);
    getArticle(documentId, articleNumber)
      .then((res) => {
        if (articleRequestRef.current === requestId) setArticleData(res);
      })
      .catch((err) => {
        if (articleRequestRef.current === requestId) {
          setArticleError(err instanceof Error ? err.message : "Une erreur est survenue.");
        }
      })
      .finally(() => {
        if (articleRequestRef.current === requestId) setArticleLoading(false);
      });
  }

  function openDocument(item: SourceListItem, initialArticle?: string) {
    setDoc(item);
    setContent(null);
    setContentError(null);
    setContentLoading(true);
    setArticles(null);
    setSelectedArticle(null);
    setArticleData(null);
    setArticleError(null);
    setJumpInput("");
    setJumpError(null);
    listArticles(item.document_id)
      .then(setArticles)
      .catch(() => setArticles([]));
    getSourceContent(item.document_id)
      .then(setContent)
      .catch((err) =>
        setContentError(err instanceof Error ? err.message : "Une erreur est survenue."),
      )
      .finally(() => setContentLoading(false));
    if (initialArticle) loadArticle(item.document_id, initialArticle);
  }

  function jumpToArticle() {
    const target = jumpInput.trim();
    if (!target || !doc || !articles) return;
    const entry = articles.find(
      (a) => a.article.toLowerCase() === target.toLowerCase(),
    );
    if (!entry) {
      setJumpError(`Article ${target} introuvable dans ce document.`);
      return;
    }
    setJumpError(null);
    setJumpInput("");
    loadArticle(doc.document_id, entry.article);
  }

  function backFromDocument() {
    articleRequestRef.current += 1; // a late response must not reopen the reader
    setDoc(null);
    setContent(null);
    setContentError(null);
    setArticles(null);
    setSelectedArticle(null);
    setArticleData(null);
    setArticleError(null);
    setJumpError(null);
  }

  function backToFullText() {
    articleRequestRef.current += 1;
    setSelectedArticle(null);
    setArticleData(null);
    setArticleError(null);
    setArticleLoading(false);
  }

  function openSearchHit(item: EvidenceChunk) {
    if (!item.document_id || !item.article) return;
    const known = (sources ?? []).find((s) => s.document_id === item.document_id);
    const target: SourceListItem =
      known ?? {
        document_id: item.document_id,
        document_name: item.document_name,
        version: 1,
        chunk_count: 0,
        folder: "",
        status: "",
        authority: typeof item.authority === "string" ? item.authority : "",
        document_type: "",
        law_number: "",
        publication_date: item.publication_date ?? "",
        legal_domains: [],
      };
    openDocument(target, item.article);
  }

  // -------------------------------------------------------------------------
  // Level 2 — document reader (full text, article jump)
  // -------------------------------------------------------------------------
  if (doc) {
    const blocks = content?.blocks ?? [];
    const articleChunks = articleData ? maximalChunks(articleData) : [];
    const hasArticles = (articles?.length ?? 0) > 0;
    return (
      <SafeAreaView style={styles.safe} edges={["top"]}>
        <View style={styles.header}>
          <Pressable onPress={backFromDocument} style={styles.backButton} accessibilityLabel="Retour">
            <Ionicons name="chevron-back" size={18} color={colors.accent} />
            <Text style={styles.backText}>Retour</Text>
          </Pressable>
          <Text style={styles.headerTitle} numberOfLines={1}>
            {doc.document_name}
          </Text>
        </View>

        {hasArticles && (
          <View style={styles.jumpSection}>
            <View style={styles.jumpInputRow}>
              <Ionicons name="locate-outline" size={15} color={colors.faint} />
              <TextInput
                value={jumpInput}
                onChangeText={(text) => {
                  setJumpInput(text);
                  setJumpError(null);
                }}
                onSubmitEditing={jumpToArticle}
                placeholder="Aller à l'article…"
                placeholderTextColor={colors.faint}
                autoCapitalize="none"
                autoCorrect={false}
                returnKeyType="go"
                keyboardType="numbers-and-punctuation"
                style={styles.jumpInput}
              />
              {jumpInput.length > 0 && (
                <Pressable onPress={() => setJumpInput("")} accessibilityLabel="Effacer">
                  <Ionicons name="close-circle" size={15} color={colors.faint} />
                </Pressable>
              )}
            </View>
            {jumpError ? <Text style={styles.jumpErrorText}>{jumpError}</Text> : null}
            <FlatList
              horizontal
              data={articles ?? []}
              keyExtractor={(a) => a.article}
              showsHorizontalScrollIndicator={false}
              keyboardShouldPersistTaps="handled"
              contentContainerStyle={styles.chipRow}
              renderItem={({ item }) => {
                const active = selectedArticle === item.article;
                return (
                  <Pressable
                    onPress={() => doc && loadArticle(doc.document_id, item.article)}
                    style={[styles.articleChip, active && styles.articleChipActive]}
                  >
                    <Text style={[styles.articleChipText, active && styles.articleChipTextActive]}>
                      {item.article}
                    </Text>
                  </Pressable>
                );
              }}
            />
          </View>
        )}

        {selectedArticle !== null ? (
          // ---------------------------------------------------------------
          // Article view: clean full text of one article.
          // ---------------------------------------------------------------
          articleLoading ? (
            <View style={styles.centerFill}>
              <ActivityIndicator color={colors.accent} />
              <Text style={styles.mutedText}>Chargement de l'article…</Text>
            </View>
          ) : articleError ? (
            <View style={styles.centerFill}>
              <Ionicons name="alert-circle-outline" size={32} color={colors.faint} />
              <Text style={styles.mutedText}>{articleError}</Text>
              <Pressable onPress={backToFullText} style={styles.retryButton}>
                <Text style={styles.retryText}>Revenir au texte intégral</Text>
              </Pressable>
            </View>
          ) : articleData ? (
            <FlatList
              data={articleChunks}
              keyExtractor={(c) => c.chunk_id}
              contentContainerStyle={styles.readerList}
              ListHeaderComponent={
                <View style={styles.readerHeader}>
                  <Text style={styles.readerArticleTitle}>Article {articleData.article}</Text>
                  {articleChunks[0]?.section ? (
                    <Text style={styles.readerSection}>{articleChunks[0].section}</Text>
                  ) : null}
                </View>
              }
              renderItem={({ item }) => (
                <Text style={styles.blockText} selectable>
                  {item.content}
                </Text>
              )}
              ListFooterComponent={
                <Pressable onPress={backToFullText} style={styles.fullTextLink}>
                  <Ionicons name="document-text-outline" size={14} color={colors.accent} />
                  <Text style={styles.fullTextLinkText}>Revenir au texte intégral</Text>
                </Pressable>
              }
            />
          ) : null
        ) : contentLoading ? (
          <View style={styles.centerFill}>
            <ActivityIndicator color={colors.accent} />
            <Text style={styles.mutedText}>Chargement du texte…</Text>
          </View>
        ) : contentError ? (
          <View style={styles.centerFill}>
            <Ionicons name="alert-circle-outline" size={32} color={colors.faint} />
            <Text style={styles.mutedText}>{contentError}</Text>
            <Pressable onPress={() => openDocument(doc)} style={styles.retryButton}>
              <Text style={styles.retryText}>Réessayer</Text>
            </Pressable>
          </View>
        ) : blocks.length === 0 ? (
          <View style={styles.centerFill}>
            <Ionicons name="document-outline" size={32} color={colors.faint} />
            <Text style={styles.mutedText}>Aucun texte disponible pour ce document.</Text>
          </View>
        ) : (
          // ---------------------------------------------------------------
          // Full-text view: blocks in reading order, page markers on change.
          // ---------------------------------------------------------------
          <FlatList
            data={blocks}
            keyExtractor={(b, i) => `${b.page ?? "x"}-${i}`}
            contentContainerStyle={styles.readerList}
            renderItem={({ item, index }) => {
              const prev = index > 0 ? blocks[index - 1] : null;
              const showPage = item.page != null && item.page !== prev?.page;
              return (
                <View>
                  {showPage && <Text style={styles.pageMarker}>Page {item.page}</Text>}
                  <Text style={styles.blockText} selectable>
                    {item.text}
                  </Text>
                </View>
              );
            }}
          />
        )}
      </SafeAreaView>
    );
  }

  // ---------------------------------------------------------------------------
  // Level 1 — document list + veille card + search
  // ---------------------------------------------------------------------------
  const searchActive = query.trim().length >= 2;

  return (
    <SafeAreaView style={styles.safe} edges={["top"]}>
      <View style={styles.header}>
        <Ionicons name="library" size={17} color={colors.gold} />
        <Text style={styles.headerBrandTitle}>Sources officielles</Text>
      </View>
      <View style={styles.searchRow}>
        <Ionicons name="search" size={16} color={colors.faint} />
        <TextInput
          value={query}
          onChangeText={setQuery}
          placeholder="Rechercher dans les textes…"
          placeholderTextColor={colors.faint}
          autoCapitalize="none"
          autoCorrect={false}
          returnKeyType="search"
          style={styles.searchInput}
        />
        {query.length > 0 && (
          <Pressable onPress={() => setQuery("")} accessibilityLabel="Effacer la recherche">
            <Ionicons name="close-circle" size={16} color={colors.faint} />
          </Pressable>
        )}
      </View>

      {searchActive ? (
        searching && results === null ? (
          <View style={styles.centerFill}>
            <ActivityIndicator color={colors.accent} />
            <Text style={styles.mutedText}>Recherche…</Text>
          </View>
        ) : !results || results.length === 0 ? (
          <View style={styles.centerFill}>
            {searching ? (
              <ActivityIndicator color={colors.accent} />
            ) : (
              <>
                <Ionicons name="search" size={32} color={colors.faint} />
                <Text style={styles.mutedText}>Aucun passage ne correspond à cette recherche.</Text>
              </>
            )}
          </View>
        ) : (
          <FlatList
            data={results}
            keyExtractor={(c) => c.chunk_id}
            contentContainerStyle={styles.list}
            keyboardShouldPersistTaps="handled"
            renderItem={({ item }) => {
              const openable = Boolean(item.document_id && item.article);
              return (
                <Pressable
                  onPress={openable ? () => openSearchHit(item) : undefined}
                  style={styles.resultCard}
                >
                  <View style={styles.resultHeader}>
                    <Ionicons name="document-text-outline" size={14} color={colors.accent} />
                    <Text style={styles.resultDoc} numberOfLines={1}>
                      {item.document_name}
                    </Text>
                    {item.article ? (
                      <View style={styles.resultArticleBadge}>
                        <Text style={styles.resultArticleText} numberOfLines={1}>
                          Art. {item.article}
                        </Text>
                      </View>
                    ) : null}
                  </View>
                  <Text style={styles.resultContent} numberOfLines={3}>
                    {item.content}
                  </Text>
                </Pressable>
              );
            }}
          />
        )
      ) : loading && sources === null ? (
        <View style={styles.centerFill}>
          <ActivityIndicator color={colors.accent} />
          <Text style={styles.mutedText}>Chargement des textes…</Text>
        </View>
      ) : loadError ? (
        <View style={styles.centerFill}>
          <Ionicons name="alert-circle-outline" size={32} color={colors.faint} />
          <Text style={styles.mutedText}>{loadError}</Text>
          <Pressable onPress={reload} style={styles.retryButton}>
            <Text style={styles.retryText}>Réessayer</Text>
          </Pressable>
        </View>
      ) : !sources || sources.length === 0 ? (
        <View style={styles.centerFill}>
          <Ionicons name="library-outline" size={32} color={colors.faint} />
          <Text style={styles.mutedText}>Aucun texte indexé pour le moment.</Text>
        </View>
      ) : (
        <SectionList
          sections={sections}
          keyExtractor={(s) => s.document_id}
          contentContainerStyle={styles.list}
          stickySectionHeadersEnabled={false}
          refreshing={loading}
          onRefresh={reload}
          ListHeaderComponent={
            <>
              <Pressable onPress={() => setDomainPickerOpen(true)} style={styles.domainDropdown}>
                <Text style={styles.domainDropdownText} numberOfLines={1}>
                  {selectedDomain ? `${domainLabel(selectedDomain)} (${domainFacets.find(([s]) => s === selectedDomain)?.[1] ?? 0})` : "Tous les domaines"}
                </Text>
                <Ionicons name="chevron-down-outline" size={14} color={colors.muted} />
              </Pressable>
              {recentEvents.length > 0 ? (
              <View style={styles.veilleCard}>
                <View style={styles.veilleHeader}>
                  <Ionicons name="notifications" size={15} color={colors.gold} />
                  <Text style={styles.veilleTitle}>Nouveautés récentes</Text>
                </View>
                {recentEvents.map((ev, i) => (
                  <Pressable
                    key={`${ev.source_name}-${ev.detected_at}-${i}`}
                    onPress={() => {
                      if (ev.url) void Linking.openURL(ev.url).catch(() => {});
                    }}
                    style={styles.veilleRow}
                  >
                    <View style={styles.veilleTextBlock}>
                      <Text style={styles.veilleSource} numberOfLines={1}>
                        {ev.source_name}
                      </Text>
                      {ev.detail ? (
                        <Text style={styles.veilleDetail} numberOfLines={2}>
                          {ev.detail}
                        </Text>
                      ) : null}
                    </View>
                    <Text style={styles.veilleDate}>{relativeDate(ev.detected_at)}</Text>
                  </Pressable>
                ))}
              </View>
            ) : null}
          </>
          }
          renderSectionHeader={({ section }) => (
            <Text style={styles.sectionHeader}>{section.title}</Text>
          )}
          renderItem={({ item }) => {
            const meta = [
              item.publication_date ? localLongDate(item.publication_date) : "",
              item.law_number ? `n° ${item.law_number}` : "",
            ]
              .filter(Boolean)
              .join(" — ");
            return (
              <Pressable onPress={() => openDocument(item)} style={styles.docRow}>
                <View style={styles.docTextBlock}>
                  <Text style={styles.docTitle} numberOfLines={2}>
                    {item.document_name}
                  </Text>
                  {meta.length > 0 && <Text style={styles.docMeta}>{meta}</Text>}
                </View>
                {item.document_type ? (
                  <View style={styles.typeBadge}>
                    <Text style={styles.typeBadgeText} numberOfLines={1}>
                      {item.document_type}
                    </Text>
                  </View>
                ) : null}
                {(item.legal_domains ?? []).slice(0, 2).map((d) => (
                  <View key={d} style={styles.domainBadge}>
                    <Text style={styles.domainBadgeText} numberOfLines={1}>
                      {domainLabel(d)}
                    </Text>
                  </View>
                ))}
                <Ionicons name="chevron-forward" size={14} color={colors.faint} />
              </Pressable>
            );
          }}
        />
      )}
      <Modal
        visible={domainPickerOpen}
        transparent
        animationType="fade"
        onRequestClose={() => setDomainPickerOpen(false)}
      >
        <Pressable style={styles.modalBackdrop} onPress={() => setDomainPickerOpen(false)}>
          <View style={[styles.modalCard, { backgroundColor: colors.surfaceElevated, borderColor: colors.border }]}>
            <Text style={styles.modalTitle}>Filtrer par domaine</Text>
            <FlatList
              data={[{ slug: "", label: "Tous les domaines" }, ...domainFacets.map(([slug, count]) => ({ slug, label: `${domainLabel(slug)} (${count})` }))]}
              keyExtractor={(item) => item.slug || "tous"}
              renderItem={({ item }) => {
                const active = selectedDomain === item.slug;
                return (
                  <Pressable
                    onPress={() => {
                      setSelectedDomain(item.slug);
                      setDomainPickerOpen(false);
                    }}
                    style={styles.modalRow}
                  >
                    <Text style={[styles.modalRowText, { color: active ? colors.accent : colors.ink }]}>
                      {item.label}
                    </Text>
                    {active ? <Ionicons name="checkmark" size={16} color={colors.accent} /> : null}
                  </Pressable>
                );
              }}
            />
          </View>
        </Pressable>
      </Modal>
    </SafeAreaView>
  );
}

const makeStyles = (colors: ThemeColors) => StyleSheet.create({
  safe: { flex: 1, backgroundColor: colors.surface },
  header: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    paddingHorizontal: 16,
    paddingVertical: 12,
    borderBottomWidth: 1,
    borderBottomColor: colors.border,
    backgroundColor: colors.surfaceElevated,
  },
  headerTitle: { flex: 1, fontSize: 15, fontWeight: "700", color: colors.ink },
  headerBrandTitle: { fontFamily: serifFont, fontSize: 20, fontWeight: "700", color: colors.ink },
  backButton: {
    flexDirection: "row",
    alignItems: "center",
    gap: 2,
    paddingVertical: 4,
    paddingRight: 8,
  },
  backText: { fontSize: 15, color: colors.accent },
  centerFill: { flex: 1, alignItems: "center", justifyContent: "center", gap: 8, padding: 24 },
  mutedText: { fontSize: 13, color: colors.muted, textAlign: "center" },
  retryButton: {
    borderWidth: 1,
    borderColor: colors.accent,
    borderRadius: 10,
    paddingHorizontal: 14,
    paddingVertical: 8,
    marginTop: 4,
  },
  retryText: { fontSize: 13, fontWeight: "500", color: colors.accent },
  searchRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    margin: 12,
    marginBottom: 4,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 10,
    backgroundColor: colors.surfaceElevated,
    paddingHorizontal: 12,
    paddingVertical: 8,
  },
  searchInput: { flex: 1, fontSize: 14, color: colors.ink, padding: 0 },
  list: { padding: 12, gap: 6, paddingBottom: 24 },
  sectionHeader: {
    fontSize: 12,
    fontWeight: "600",
    textTransform: "uppercase",
    letterSpacing: 0.5,
    color: colors.muted,
    marginTop: 10,
    marginBottom: 2,
  },
  veilleCard: {
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 12,
    backgroundColor: colors.surfaceElevated,
    padding: 12,
    marginBottom: 8,
    gap: 8,
  },
  veilleHeader: { flexDirection: "row", alignItems: "center", gap: 6 },
  veilleTitle: { fontFamily: serifFont, fontSize: 15, fontWeight: "700", color: colors.ink },
  veilleRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    borderTopWidth: StyleSheet.hairlineWidth,
    borderTopColor: colors.border,
    paddingTop: 8,
  },
  veilleTextBlock: { flex: 1, gap: 2 },
  veilleSource: { fontSize: 13, fontWeight: "600", color: colors.ink },
  veilleDetail: { fontSize: 12, lineHeight: 16, color: colors.muted },
  veilleDate: { fontSize: 11, color: colors.faint },
  docRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 12,
    backgroundColor: colors.surfaceElevated,
    paddingHorizontal: 12,
    paddingVertical: 12,
  },
  docTextBlock: { flex: 1 },
  docTitle: { fontSize: 14, fontWeight: "500", color: colors.ink },
  docMeta: { fontSize: 11, color: colors.muted, marginTop: 2 },
  typeBadge: {
    maxWidth: 110,
    borderWidth: 1,
    borderColor: colors.accent,
    backgroundColor: colors.accentLight,
    borderRadius: 999,
    paddingHorizontal: 8,
    paddingVertical: 2,
  },
  domainChip: {
    borderWidth: 1,
    borderRadius: 20,
    paddingHorizontal: 10,
    paddingVertical: 5,
    marginRight: 6,
  },
  domainChipText: { fontSize: 11 },
  domainBadge: {
    borderWidth: 1,
    borderColor: colors.accent,
    backgroundColor: colors.accentLight,
    borderRadius: 999,
    paddingHorizontal: 8,
    paddingVertical: 2,
    marginRight: 4,
  },
  domainBadgeText: { fontSize: 10, fontWeight: "500", color: colors.accent },
  domainDropdown: {
    flexDirection: "row",
    alignItems: "center",
    alignSelf: "flex-start",
    gap: 6,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 8,
    paddingHorizontal: 10,
    paddingVertical: 6,
    marginBottom: 8,
  },
  domainDropdownText: { fontSize: 12, color: colors.ink, maxWidth: 260 },
  modalBackdrop: {
    flex: 1,
    backgroundColor: "rgba(0, 0, 0, 0.5)",
    justifyContent: "center",
    padding: 24,
  },
  modalCard: {
    borderWidth: 1,
    borderRadius: 12,
    padding: 16,
    maxHeight: "70%",
  },
  modalTitle: { fontSize: 15, fontWeight: "700", color: colors.ink, marginBottom: 10 },
  modalRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingVertical: 10,
    borderBottomWidth: 1,
    borderBottomColor: colors.border,
  },
  modalRowText: { fontSize: 13 },
  typeBadgeText: { fontSize: 10, fontWeight: "500", color: colors.accent },
  resultCard: {
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 12,
    backgroundColor: colors.surfaceElevated,
    padding: 12,
    gap: 6,
  },
  resultHeader: { flexDirection: "row", alignItems: "center", gap: 6 },
  resultDoc: { flex: 1, fontSize: 12, fontWeight: "500", color: colors.inkSoft },
  resultArticleBadge: {
    borderWidth: 1,
    borderColor: colors.accent,
    backgroundColor: colors.accentLight,
    borderRadius: 999,
    paddingHorizontal: 8,
    paddingVertical: 2,
  },
  resultArticleText: { fontSize: 10, fontWeight: "600", color: colors.accent },
  resultContent: { fontSize: 13, lineHeight: 19, color: colors.inkSoft },
  jumpSection: {
    borderBottomWidth: 1,
    borderBottomColor: colors.border,
    backgroundColor: colors.surfaceElevated,
    paddingBottom: 8,
  },
  jumpInputRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    marginHorizontal: 12,
    marginTop: 8,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 10,
    backgroundColor: colors.surface,
    paddingHorizontal: 12,
    paddingVertical: 7,
  },
  jumpInput: { flex: 1, fontSize: 13, color: colors.ink, padding: 0 },
  jumpErrorText: { fontSize: 11, color: colors.danger, marginHorizontal: 14, marginTop: 4 },
  chipRow: { paddingHorizontal: 12, paddingTop: 8, gap: 6 },
  articleChip: {
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.surface,
    borderRadius: 999,
    paddingHorizontal: 10,
    paddingVertical: 4,
  },
  articleChipActive: { borderColor: colors.accent, backgroundColor: colors.accentLight },
  articleChipText: { fontSize: 11, fontWeight: "500", color: colors.inkSoft },
  articleChipTextActive: { color: colors.accent },
  readerList: { padding: 16, gap: 12, paddingBottom: 32 },
  readerHeader: { gap: 4, marginBottom: 2 },
  readerArticleTitle: { fontFamily: serifFont, fontSize: 20, fontWeight: "700", color: colors.ink },
  readerSection: { fontSize: 12, fontWeight: "600", color: colors.accent },
  blockText: { fontSize: 14, lineHeight: 22, color: colors.ink },
  pageMarker: {
    fontSize: 11,
    fontWeight: "600",
    color: colors.faint,
    textTransform: "uppercase",
    letterSpacing: 0.5,
    marginTop: 4,
  },
  fullTextLink: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 6,
    borderWidth: 1,
    borderColor: colors.accent,
    borderRadius: 10,
    paddingVertical: 10,
    marginTop: 8,
  },
  fullTextLinkText: { fontSize: 13, fontWeight: "500", color: colors.accent },
});
