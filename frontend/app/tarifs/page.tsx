"use client";

import { useEffect, useState } from "react";
import { BadgeCheck, Check, CreditCard, Loader2, Smartphone } from "lucide-react";
import AppShell from "@/components/AppShell";
import ErrorCard from "@/components/ui/ErrorCard";
import LoadingState from "@/components/ui/LoadingState";

import { useAuthToken } from "@/lib/useAuth";
import {
  createPaymentIntent,
  listPlans,
  me,
  PENDING_PAYMENT_KEY,
  type Plan,
  type Tier,
} from "@/lib/api";

function formatPrice(xof: number): string {
  return xof.toLocaleString("fr-FR");
}

export default function TarifsPage() {
  const [token] = useAuthToken();
  const [plans, setPlans] = useState<Plan[] | null>(null);
  const [paymentsEnabled, setPaymentsEnabled] = useState(false);
  const [currentTier, setCurrentTier] = useState<Tier | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busyTier, setBusyTier] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    listPlans()
      .then((data) => {
        if (cancelled) return;
        setPlans(data.plans);
        setPaymentsEnabled(data.payments_enabled);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Une erreur est survenue.");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!token) {
      setCurrentTier(null);
      return;
    }
    let cancelled = false;
    me(token)
      .then((p) => {
        if (!cancelled) setCurrentTier(p.tier);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [token]);

  async function handleSubscribe(plan: Plan) {
    if (busyTier) return;
    if (!token) {
      // Subscribe requires an account: the settings page hosts the auth card.
      window.location.href = "/compte";
      return;
    }
    setBusyTier(plan.tier);
    setActionError(null);
    try {
      const intent = await createPaymentIntent(plan.tier, token);
      // Remember the purchase so the return page can follow it after the
      // Yengapay hosted checkout redirects back here.
      window.localStorage.setItem(PENDING_PAYMENT_KEY, intent.payment_id);
      window.location.href = intent.checkout_url;
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Impossible d'initier le paiement.");
      setBusyTier(null);
    }
  }

  return (
    <AppShell disclaimer="Paiement sécurisé par YengaPay. Les crédits IA se renouvellent à chaque période de 30 jours et ne se reportent pas.">
      {error ? (
        <ErrorCard message={error}>
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="inline-flex items-center gap-2 rounded-lg border border-gray-300 bg-gray-50 px-4 py-2 text-sm font-medium text-gray-700 transition-colors hover:bg-gray-100"
          >
            Réessayer
          </button>
        </ErrorCard>
      ) : !plans ? (
        <LoadingState label="Chargement des offres…" />
      ) : (
        <div className="mx-auto max-w-5xl">
          <header className="mb-8 text-center">
            <h1 className="font-serif text-2xl font-bold text-gray-900 sm:text-3xl">
              Des offres adaptées à votre pratique
            </h1>
            <p className="mx-auto mt-2 max-w-2xl text-sm text-gray-500">
              Chaque offre comprend un volume de crédits IA renouvelé tous les 30 jours.
              Payez par mobile money, en toute sécurité.
            </p>
          </header>

          {!paymentsEnabled && (
            <div className="mx-auto mb-6 max-w-2xl rounded-xl border border-warn-border/60 bg-warn-bg px-4 py-3 text-center text-sm text-warn-text">
              Les paiements mobile money sont en cours d&apos;activation — les offres payantes
              seront disponibles très bientôt.
            </div>
          )}
          {actionError && (
            <div className="mx-auto mb-6 max-w-2xl rounded-xl border border-red-700/30 bg-red-700/10 px-4 py-3 text-center text-sm text-red-700">
              {actionError}
            </div>
          )}

          <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
            {plans.map((plan) => {
              const isCurrent = currentTier === plan.tier;
              const busy = busyTier === plan.tier;
              return (
                <section
                  key={plan.tier}
                  className={`relative flex flex-col rounded-xl border bg-white p-6 shadow-panel ${
                    plan.highlight ? "border-accent ring-2 ring-accent/30" : "border-gray-200"
                  }`}
                >
                  {plan.highlight && (
                    <span className="absolute -top-3 left-1/2 -translate-x-1/2 rounded-full bg-accent px-3 py-0.5 text-xs font-semibold text-white">
                      Recommandé
                    </span>
                  )}
                  <h2 className="text-lg font-semibold text-gray-900">{plan.label}</h2>
                  <p className="mt-1 min-h-10 text-xs text-gray-500">{plan.tagline}</p>
                  <p className="mt-3">
                    <span className="text-3xl font-bold text-gray-900">{formatPrice(plan.price_xof)}</span>
                    <span className="ml-1 text-sm text-gray-500">
                      {plan.price_xof > 0 ? `${plan.currency} / ${plan.period_days} jours` : ""}
                    </span>
                  </p>
                  <div className="mt-4 space-y-1.5 border-t border-gray-100 pt-4 text-sm text-gray-700">
                    <p className="flex items-center gap-2">
                      <BadgeCheck className="h-4 w-4 shrink-0 text-accent" />
                      {formatPrice(plan.monthly_credits)} crédits IA / 30 jours
                    </p>
                    <p className="flex items-center gap-2">
                      <BadgeCheck className="h-4 w-4 shrink-0 text-accent" />
                      {formatPrice(plan.daily_request_budget)} requêtes / jour
                    </p>
                  </div>
                  <ul className="mt-4 flex-1 space-y-2 text-sm text-gray-600">
                    {plan.perks.map((perk) => (
                      <li key={perk} className="flex items-start gap-2">
                        <Check className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
                        {perk}
                      </li>
                    ))}
                  </ul>
                  <div className="mt-6">
                    {isCurrent ? (
                      <span className="block rounded-lg border border-accent/40 bg-accent/10 px-4 py-2.5 text-center text-sm font-medium text-accent">
                        Votre offre actuelle
                      </span>
                    ) : plan.purchasable ? (
                      <button
                        type="button"
                        disabled={!paymentsEnabled || busyTier !== null}
                        onClick={() => void handleSubscribe(plan)}
                        className={`flex w-full items-center justify-center gap-2 rounded-lg px-4 py-2.5 text-sm font-medium text-white transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
                          plan.highlight ? "bg-accent hover:bg-accent/90" : "bg-gray-800 hover:bg-gray-700"
                        }`}
                      >
                        {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <CreditCard className="h-4 w-4" />}
                        {token ? `Passer à ${plan.label}` : "Se connecter pour s'abonner"}
                      </button>
                    ) : (
                      <span className="block rounded-lg border border-gray-200 px-4 py-2.5 text-center text-sm text-gray-400">
                        Offre de base
                      </span>
                    )}
                  </div>
                </section>
              );
            })}
          </div>

          <p className="mx-auto mt-8 flex max-w-2xl items-start justify-center gap-2 text-center text-xs text-gray-500">
            <Smartphone className="mt-0.5 h-4 w-4 shrink-0" />
            Moyens de paiement : Orange Money, Moov Money, Telecel Money, Coris Money.
            Après le paiement, votre abonnement est activé automatiquement.
          </p>
        </div>
      )}
    </AppShell>
  );
}
