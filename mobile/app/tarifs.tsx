import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ActivityIndicator,
  AppState,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from "react-native";
import { Ionicons } from "@expo/vector-icons";
import * as WebBrowser from "expo-web-browser";
import { useFocusEffect, useRouter } from "expo-router";
import { SafeAreaView } from "react-native-safe-area-context";
import {
  createPaymentIntent,
  listPlans,
  myPayments,
  paymentStatus,
  type PaymentRecord,
  type Plan,
} from "../src/lib/api";
import { useAuth } from "../src/lib/auth";
import { serifFont, type ThemeColors } from "../src/theme";
import { useTheme } from "../src/theme-context";

const POLL_INTERVAL_MS = 5_000;

const TIER_LABELS: Record<string, string> = {
  gratuit: "Gratuit",
  pro: "Pro",
  cabinet: "Cabinet",
};

const STATUS_LABELS: Record<string, string> = {
  pending: "En attente",
  paid: "Payé",
  failed: "Échoué",
  cancelled: "Annulé",
};

function formatPrice(xof: number): string {
  return xof.toLocaleString("fr-FR");
}

function formatDate(iso: string): string {
  if (!iso || iso.length < 10) return "—";
  return `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(0, 4)}`;
}

export default function TarifsScreen() {
  const router = useRouter();
  const { profile, refreshProfile } = useAuth();
  const { colors } = useTheme();
  const styles = useMemo(() => makeStyles(colors), [colors]);

  const [plans, setPlans] = useState<Plan[] | null>(null);
  const [paymentsEnabled, setPaymentsEnabled] = useState(false);
  const [payments, setPayments] = useState<PaymentRecord[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busyTier, setBusyTier] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  // The purchase being followed: set at intent creation or picked up from the
  // history when the screen opens (the backend remembers it, not the phone).
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [justPaid, setJustPaid] = useState<string | null>(null); // tier label
  const polling = useRef(false);

  const reload = useCallback(() => {
    setLoadError(null);
    Promise.allSettled([listPlans(), myPayments()]).then(([p, pay]) => {
      if (p.status === "fulfilled") {
        setPlans(p.value.plans);
        setPaymentsEnabled(p.value.payments_enabled);
      } else {
        setLoadError(p.reason instanceof Error ? p.reason.message : "Chargement impossible.");
      }
      const history = pay.status === "fulfilled" ? pay.value : [];
      setPayments(history);
      // Resume an unfinished purchase (app restarted mid-checkout…).
      setPendingId((current) => {
        if (current) return current;
        const open = history.find((r) => r.status === "pending");
        return open ? open.id : null;
      });
    });
  }, []);

  useFocusEffect(
    useCallback(() => {
      reload();
    }, [reload]),
  );

  // Follow the pending purchase: poll the status endpoint (which also
  // reconciles a missed webhook server-side) until the outcome is terminal.
  useEffect(() => {
    if (!pendingId) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const poll = async () => {
      if (polling.current) return;
      polling.current = true;
      try {
        const status = await paymentStatus(pendingId);
        if (cancelled) return;
        if (status.status === "pending") {
          timer = setTimeout(() => void poll(), POLL_INTERVAL_MS);
          return;
        }
        setPendingId(null);
        if (status.status === "paid") {
          setJustPaid(TIER_LABELS[status.tier_target] ?? status.tier_target);
          void refreshProfile();
        }
        reload();
      } catch {
        if (!cancelled) timer = setTimeout(() => void poll(), POLL_INTERVAL_MS);
      } finally {
        polling.current = false;
      }
    };

    void poll();
    // Re-poll immediately when the user comes back from the checkout page.
    const sub = AppState.addEventListener("change", (state) => {
      if (state === "active") void poll();
    });
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
      sub.remove();
    };
  }, [pendingId, reload, refreshProfile]);

  async function handleSubscribe(plan: Plan) {
    if (busyTier) return;
    setBusyTier(plan.tier);
    setActionError(null);
    try {
      const intent = await createPaymentIntent(plan.tier);
      setPendingId(intent.payment_id);
      setPayments((prev) => [
        {
          id: intent.payment_id,
          reference: intent.reference,
          tier_target: intent.tier,
          amount_xof: intent.amount_xof,
          status: "pending",
          checkout_url: intent.checkout_url,
          created_at: new Date().toISOString(),
          paid_at: "",
        },
        ...prev,
      ]);
      await WebBrowser.openBrowserAsync(intent.checkout_url, {
        toolbarColor: colors.surfaceElevated,
      });
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Impossible d'initier le paiement.");
    } finally {
      setBusyTier(null);
    }
  }

  const pendingPayment = pendingId ? payments.find((p) => p.id === pendingId) : null;

  return (
    <SafeAreaView style={styles.safe} edges={["top"]}>
      <View style={styles.header}>
        <Pressable onPress={() => router.back()} style={styles.backButton} accessibilityLabel="Retour">
          <Ionicons name="chevron-back" size={20} color={colors.ink} />
        </Pressable>
        <Ionicons name="card-outline" size={17} color={colors.gold} />
        <Text style={styles.headerTitle}>Tarifs</Text>
      </View>
      <ScrollView contentContainerStyle={styles.scroll}>
        <Text style={styles.intro}>
          Chaque offre comprend un volume de crédits IA renouvelé tous les 30 jours. Payez par
          mobile money, en toute sécurité.
        </Text>

        {justPaid && (
          <View style={styles.successBanner}>
            <Ionicons name="checkmark-circle" size={18} color={colors.accent} />
            <Text style={styles.successText}>
              Paiement confirmé — votre offre {justPaid} est active. Vos crédits IA sont
              disponibles immédiatement.
            </Text>
          </View>
        )}

        {pendingPayment && (
          <View style={styles.pendingCard}>
            <View style={styles.pendingHeader}>
              <ActivityIndicator size="small" color={colors.warnText} />
              <Text style={styles.pendingTitle}>Paiement en cours</Text>
            </View>
            <Text style={styles.pendingText}>
              {TIER_LABELS[pendingPayment.tier_target] ?? pendingPayment.tier_target} —{" "}
              {formatPrice(pendingPayment.amount_xof)} FCFA. Validez la transaction sur votre
              téléphone (code USSD ou OTP de votre opérateur) ; cette page se mettra à jour
              automatiquement.
            </Text>
            {pendingPayment.checkout_url ? (
              <Pressable
                style={styles.resumeButton}
                onPress={() =>
                  void WebBrowser.openBrowserAsync(pendingPayment.checkout_url, {
                    toolbarColor: colors.surfaceElevated,
                  })
                }
              >
                <Ionicons name="open-outline" size={14} color={colors.accent} />
                <Text style={styles.resumeButtonText}>Reprendre le paiement</Text>
              </Pressable>
            ) : null}
          </View>
        )}

        {loadError && !plans ? (
          <View style={styles.pendingCard}>
            <Text style={styles.pendingText}>{loadError}</Text>
            <Pressable style={styles.resumeButton} onPress={reload}>
              <Ionicons name="refresh" size={14} color={colors.accent} />
              <Text style={styles.resumeButtonText}>Réessayer</Text>
            </Pressable>
          </View>
        ) : !plans ? (
          <ActivityIndicator color={colors.accent} style={{ marginTop: 24 }} />
        ) : (
          <>
            {!paymentsEnabled && (
              <View style={styles.noteCard}>
                <Text style={styles.noteText}>
                  Les paiements mobile money sont en cours d&apos;activation — les offres payantes
                  seront disponibles très bientôt.
                </Text>
              </View>
            )}
            {actionError && (
              <View style={styles.errorBanner}>
                <Text style={styles.errorText}>{actionError}</Text>
              </View>
            )}
            {plans.map((plan) => {
              const isCurrent = profile?.tier === plan.tier;
              const busy = busyTier === plan.tier;
              return (
                <View
                  key={plan.tier}
                  style={[styles.planCard, plan.highlight && styles.planCardHighlight]}
                >
                  {plan.highlight && (
                    <View style={styles.badge}>
                      <Text style={styles.badgeText}>Recommandé</Text>
                    </View>
                  )}
                  <Text style={styles.planLabel}>{plan.label}</Text>
                  <Text style={styles.planTagline}>{plan.tagline}</Text>
                  <Text style={styles.planPrice}>
                    {formatPrice(plan.price_xof)}{" "}
                    <Text style={styles.planPriceUnit}>
                      {plan.price_xof > 0 ? `${plan.currency} / ${plan.period_days} jours` : ""}
                    </Text>
                  </Text>
                  <View style={styles.planQuota}>
                    <Ionicons name="sparkles-outline" size={13} color={colors.accent} />
                    <Text style={styles.planQuotaText}>
                      {formatPrice(plan.monthly_credits)} crédits IA / 30 jours
                    </Text>
                  </View>
                  <View style={styles.planQuota}>
                    <Ionicons name="chatbubble-ellipses-outline" size={13} color={colors.accent} />
                    <Text style={styles.planQuotaText}>
                      {formatPrice(plan.daily_request_budget)} requêtes / jour
                    </Text>
                  </View>
                  <View style={styles.perkList}>
                    {plan.perks.map((perk) => (
                      <View key={perk} style={styles.perkRow}>
                        <Ionicons name="checkmark" size={14} color={colors.accent} />
                        <Text style={styles.perkText}>{perk}</Text>
                      </View>
                    ))}
                  </View>
                  {isCurrent ? (
                    <View style={styles.currentButton}>
                      <Text style={styles.currentButtonText}>Votre offre actuelle</Text>
                    </View>
                  ) : plan.purchasable ? (
                    <Pressable
                      style={[styles.subscribeButton, (!paymentsEnabled || busyTier !== null) && { opacity: 0.5 }]}
                      disabled={!paymentsEnabled || busyTier !== null}
                      onPress={() => void handleSubscribe(plan)}
                    >
                      {busy ? (
                        <ActivityIndicator size="small" color="#fff" />
                      ) : (
                        <Ionicons name="card" size={15} color="#fff" />
                      )}
                      <Text style={styles.subscribeButtonText}>Passer à {plan.label}</Text>
                    </Pressable>
                  ) : (
                    <View style={styles.baseButton}>
                      <Text style={styles.baseButtonText}>Offre de base</Text>
                    </View>
                  )}
                </View>
              );
            })}
          </>
        )}

        <Text style={styles.operatorsNote}>
          Moyens de paiement : Orange Money, Moov Money, Telecel Money, Coris Money. Après le
          paiement, votre abonnement est activé automatiquement.
        </Text>

        {payments.length > 0 && (
          <View style={styles.historyCard}>
            <Text style={styles.cardTitle}>Paiements</Text>
            {payments.slice(0, 10).map((p) => (
              <View key={p.id} style={styles.historyRow}>
                <View style={{ flex: 1 }}>
                  <Text style={styles.historyTitle}>
                    {TIER_LABELS[p.tier_target] ?? p.tier_target} — {formatPrice(p.amount_xof)} FCFA
                  </Text>
                  <Text style={styles.historyDate}>{formatDate(p.created_at)}</Text>
                </View>
                <Text
                  style={[
                    styles.historyStatus,
                    p.status === "paid" && { color: colors.accent },
                    p.status === "failed" && { color: colors.danger },
                    p.status === "cancelled" && { color: colors.muted },
                    p.status === "pending" && { color: colors.warnText },
                  ]}
                >
                  {STATUS_LABELS[p.status] ?? p.status}
                </Text>
              </View>
            ))}
          </View>
        )}
      </ScrollView>
    </SafeAreaView>
  );
}

const makeStyles = (colors: ThemeColors) =>
  StyleSheet.create({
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
    backButton: { padding: 2, marginLeft: -6, marginRight: 2 },
    headerTitle: { fontFamily: serifFont, fontSize: 20, fontWeight: "700", color: colors.ink },
    scroll: { padding: 16, gap: 14, paddingBottom: 32 },
    intro: { fontSize: 13, color: colors.muted, lineHeight: 19 },
    successBanner: {
      flexDirection: "row",
      alignItems: "flex-start",
      gap: 8,
      borderWidth: 1,
      borderColor: colors.accent,
      backgroundColor: colors.surfaceElevated,
      borderRadius: 12,
      padding: 12,
    },
    successText: { flex: 1, fontSize: 13, color: colors.ink, lineHeight: 18 },
    pendingCard: {
      gap: 8,
      borderWidth: 1,
      borderColor: colors.warnBorder,
      backgroundColor: colors.warnBg,
      borderRadius: 12,
      padding: 14,
    },
    pendingHeader: { flexDirection: "row", alignItems: "center", gap: 8 },
    pendingTitle: { fontSize: 14, fontWeight: "600", color: colors.warnText },
    pendingText: { fontSize: 13, color: colors.warnText, lineHeight: 18 },
    resumeButton: {
      flexDirection: "row",
      alignItems: "center",
      alignSelf: "flex-start",
      gap: 6,
      borderWidth: 1,
      borderColor: colors.accent,
      borderRadius: 10,
      paddingHorizontal: 12,
      paddingVertical: 8,
      marginTop: 2,
    },
    resumeButtonText: { fontSize: 13, fontWeight: "500", color: colors.accent },
    noteCard: {
      borderWidth: 1,
      borderColor: colors.warnBorder,
      backgroundColor: colors.warnBg,
      borderRadius: 12,
      padding: 12,
    },
    noteText: { fontSize: 13, color: colors.warnText, lineHeight: 18 },
    errorBanner: {
      borderWidth: 1,
      borderColor: colors.dangerBorder,
      backgroundColor: colors.dangerBg,
      borderRadius: 12,
      padding: 12,
    },
    errorText: { fontSize: 13, color: colors.danger },
    planCard: {
      borderWidth: 1,
      borderColor: colors.border,
      backgroundColor: colors.surfaceElevated,
      borderRadius: 14,
      padding: 16,
      gap: 6,
    },
    planCardHighlight: { borderColor: colors.accent, borderWidth: 2 },
    badge: {
      position: "absolute",
      top: -10,
      alignSelf: "center",
      backgroundColor: colors.accent,
      borderRadius: 999,
      paddingHorizontal: 10,
      paddingVertical: 3,
    },
    badgeText: { fontSize: 11, fontWeight: "700", color: "#fff" },
    planLabel: { fontSize: 17, fontWeight: "700", color: colors.ink },
    planTagline: { fontSize: 12, color: colors.muted, lineHeight: 17 },
    planPrice: { fontSize: 24, fontWeight: "700", color: colors.ink, marginTop: 4 },
    planPriceUnit: { fontSize: 12, fontWeight: "400", color: colors.muted },
    planQuota: { flexDirection: "row", alignItems: "center", gap: 6, marginTop: 2 },
    planQuotaText: { fontSize: 13, color: colors.ink },
    perkList: { marginTop: 8, gap: 6 },
    perkRow: { flexDirection: "row", alignItems: "flex-start", gap: 8 },
    perkText: { flex: 1, fontSize: 13, color: colors.inkSoft, lineHeight: 18 },
    subscribeButton: {
      flexDirection: "row",
      alignItems: "center",
      justifyContent: "center",
      gap: 8,
      backgroundColor: colors.accent,
      borderRadius: 10,
      paddingVertical: 12,
      marginTop: 10,
    },
    subscribeButtonText: { fontSize: 14, fontWeight: "600", color: "#fff" },
    currentButton: {
      alignItems: "center",
      borderWidth: 1,
      borderColor: colors.accent,
      borderRadius: 10,
      paddingVertical: 12,
      marginTop: 10,
    },
    currentButtonText: { fontSize: 14, fontWeight: "600", color: colors.accent },
    baseButton: {
      alignItems: "center",
      borderWidth: 1,
      borderColor: colors.border,
      borderRadius: 10,
      paddingVertical: 12,
      marginTop: 10,
    },
    baseButtonText: { fontSize: 14, color: colors.faint },
    operatorsNote: { fontSize: 12, color: colors.muted, lineHeight: 17, textAlign: "center" },
    historyCard: {
      borderWidth: 1,
      borderColor: colors.border,
      backgroundColor: colors.surfaceElevated,
      borderRadius: 14,
      padding: 16,
      gap: 10,
    },
    cardTitle: {
      fontSize: 12,
      fontWeight: "600",
      textTransform: "uppercase",
      letterSpacing: 0.5,
      color: colors.muted,
    },
    historyRow: { flexDirection: "row", alignItems: "center", gap: 10 },
    historyTitle: { fontSize: 13, color: colors.ink },
    historyDate: { fontSize: 11, color: colors.faint, marginTop: 1 },
    historyStatus: { fontSize: 12, fontWeight: "600" },
  });
