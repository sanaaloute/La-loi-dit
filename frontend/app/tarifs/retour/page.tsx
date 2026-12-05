"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { AlertTriangle, CheckCircle2, Loader2, XCircle } from "lucide-react";
import AppShell from "@/components/AppShell";
import GatePanel from "@/components/ui/GatePanel";
import LoadingState from "@/components/ui/LoadingState";

import { useAuthToken } from "@/lib/useAuth";
import {
  PENDING_PAYMENT_KEY,
  paymentStatus,
  type PaymentStatusResponse,
} from "@/lib/api";

const POLL_INTERVAL_MS = 4_000;
const POLL_MAX_WAIT_MS = 5 * 60 * 1_000;

const TIER_LABELS: Record<string, string> = {
  gratuit: "Gratuit",
  pro: "Pro",
  cabinet: "Cabinet",
};

type ViewState =
  | { kind: "loading" }
  | { kind: "missing" }
  | { kind: "error"; message: string }
  | { kind: "status"; payment: PaymentStatusResponse };

/** Landing page after the Yengapay hosted checkout redirects back to us. */
export default function RetourPaiementPage() {
  const [token] = useAuthToken();
  const [state, setState] = useState<ViewState>({ kind: "loading" });
  const startedAt = useRef(Date.now());

  useEffect(() => {
    if (!token) return;
    const paymentId = window.localStorage.getItem(PENDING_PAYMENT_KEY);
    if (!paymentId) {
      setState({ kind: "missing" });
      return;
    }
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    async function poll(id: string) {
      try {
        const payment = await paymentStatus(id, token);
        if (cancelled) return;
        setState({ kind: "status", payment });
        if (payment.status === "pending") {
          if (Date.now() - startedAt.current >= POLL_MAX_WAIT_MS) return; // keep last known state
          timer = setTimeout(() => void poll(id), POLL_INTERVAL_MS);
        } else {
          // Terminal outcome: the flow is over, forget the payment id.
          window.localStorage.removeItem(PENDING_PAYMENT_KEY);
        }
      } catch (err) {
        if (cancelled) return;
        setState({
          kind: "error",
          message: err instanceof Error ? err.message : "Impossible de vérifier le paiement.",
        });
      }
    }

    void poll(paymentId);
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [token]);

  return (
    <AppShell disclaimer="Paiement sécurisé par YengaPay.">
      {!token ? (
        <GatePanel body="Connectez-vous pour vérifier l'état de votre paiement." />
      ) : state.kind === "loading" ? (
        <LoadingState label="Vérification de votre paiement…" />
      ) : (
        <div className="mx-auto mt-10 max-w-lg">
          {state.kind === "missing" && (
            <div className="rounded-xl border border-gray-200 bg-white p-6 text-center shadow-panel">
              <AlertTriangle className="mx-auto mb-3 h-8 w-8 text-warn-text" />
              <h1 className="mb-2 text-lg font-semibold text-gray-900">Aucun paiement en cours</h1>
              <p className="mb-5 text-sm text-gray-500">
                Nous ne retrouvons pas de paiement récent sur ce navigateur. Vous pouvez suivre
                vos paiements depuis votre compte, ou choisir une offre.
              </p>
              <Link
                href="/tarifs"
                className="inline-flex items-center gap-2 rounded-lg bg-accent px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-accent/90"
              >
                Voir les offres
              </Link>
            </div>
          )}

          {state.kind === "error" && (
            <div className="rounded-xl border border-red-700/30 bg-white p-6 text-center shadow-panel">
              <AlertTriangle className="mx-auto mb-3 h-8 w-8 text-red-700" />
              <h1 className="mb-2 text-lg font-semibold text-gray-900">Vérification impossible</h1>
              <p className="mb-5 text-sm text-gray-500">{state.message}</p>
              <button
                type="button"
                onClick={() => window.location.reload()}
                className="inline-flex items-center gap-2 rounded-lg border border-gray-300 bg-gray-50 px-4 py-2 text-sm font-medium text-gray-700 transition-colors hover:bg-gray-100"
              >
                Réessayer
              </button>
            </div>
          )}

          {state.kind === "status" && state.payment.status === "paid" && (
            <div className="rounded-xl border border-gray-200 bg-white p-6 text-center shadow-panel">
              <CheckCircle2 className="mx-auto mb-3 h-10 w-10 text-accent" />
              <h1 className="mb-2 text-lg font-semibold text-gray-900">Paiement confirmé</h1>
              <p className="mb-5 text-sm text-gray-500">
                Merci ! Votre offre{" "}
                <strong>{TIER_LABELS[state.payment.tier_target] ?? state.payment.tier_target}</strong>{" "}
                est active — vos crédits IA sont disponibles immédiatement.
              </p>
              <div className="flex flex-wrap items-center justify-center gap-3">
                <Link
                  href="/recherche"
                  className="inline-flex items-center gap-2 rounded-lg bg-accent px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-accent/90"
                >
                  Commencer à utiliser
                </Link>
                <Link
                  href="/compte"
                  className="inline-flex items-center gap-2 rounded-lg border border-gray-300 bg-gray-50 px-4 py-2 text-sm font-medium text-gray-700 transition-colors hover:bg-gray-100"
                >
                  Voir mon compte
                </Link>
              </div>
            </div>
          )}

          {state.kind === "status" && state.payment.status === "pending" && (
            <div className="rounded-xl border border-gray-200 bg-white p-6 text-center shadow-panel">
              <Loader2 className="mx-auto mb-3 h-10 w-10 animate-spin text-accent" />
              <h1 className="mb-2 text-lg font-semibold text-gray-900">Finalisation du paiement…</h1>
              <p className="mb-5 text-sm text-gray-500">
                Validez la transaction sur votre téléphone (composez le code USSD ou saisissez le
                code OTP envoyé par votre opérateur). Cette page se mettra à jour automatiquement.
              </p>
              {state.payment.checkout_url && (
                <a
                  href={state.payment.checkout_url}
                  className="inline-flex items-center gap-2 rounded-lg border border-accent/40 bg-accent/10 px-4 py-2 text-sm font-medium text-accent transition-colors hover:bg-accent/20"
                >
                  Reprendre le paiement
                </a>
              )}
            </div>
          )}

          {state.kind === "status" &&
            (state.payment.status === "failed" || state.payment.status === "cancelled") && (
              <div className="rounded-xl border border-gray-200 bg-white p-6 text-center shadow-panel">
                <XCircle className="mx-auto mb-3 h-10 w-10 text-red-700" />
                <h1 className="mb-2 text-lg font-semibold text-gray-900">
                  {state.payment.status === "cancelled" ? "Paiement annulé" : "Le paiement n'a pas abouti"}
                </h1>
                <p className="mb-5 text-sm text-gray-500">
                  Aucun montant n&apos;a été débité pour cet essai. Vérifiez votre solde mobile
                  money puis réessayez.
                </p>
                <Link
                  href="/tarifs"
                  className="inline-flex items-center gap-2 rounded-lg bg-accent px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-accent/90"
                >
                  Réessayer
                </Link>
              </div>
            )}
        </div>
      )}
    </AppShell>
  );
}
