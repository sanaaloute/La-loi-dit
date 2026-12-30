"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  ArrowRight,
  BarChart3,
  Bell,
  CheckCircle2,
  ChevronRight,
  Clock,
  ExternalLink,
  FileText,
  FileWarning,
  FolderOpen,
  Gavel,
  Landmark,
  PenTool,
  Play,
  Scale,
  Search,
  ShieldCheck,
  ShieldAlert,
  Sparkles,
  Swords,
  Zap,
} from "lucide-react";
import AppShell from "@/components/AppShell";
import FlagBf from "@/components/FlagBf";
import Logo from "@/components/Logo";
import {
  listFreshnessEvents,
  listSessions,
  type ChatSessionSummary,
  type FreshnessEvent,
} from "@/lib/api";
import { relativeDate } from "@/lib/dates";
import { useAuthToken } from "@/lib/useAuth";
import { isLegalTextEvent } from "@/lib/veille";

const DOMAIN_CHIPS = [
  {
    label: "Droit du travail",
    icon: Scale,
    suggestion: "Je suis salarié et j'ai reçu une lettre de licenciement, quels sont mes droits et délais au Burkina Faso ?",
  },
  {
    label: "Défense pénale",
    icon: Gavel,
    suggestion: "Quels sont les droits d'une personne convoquée par le procureur ou mise en examen au Burkina Faso ?",
  },
  {
    label: "Bail & logement",
    icon: Landmark,
    suggestion: "Quelle est la procédure et quels délais en cas de litige entre bailleur et locataire ?",
  },
  {
    label: "Droit des affaires OHADA",
    icon: BarChart3,
    suggestion: "Quelles sont les obligations et responsabilités d'un gérant de SARL selon l'acte uniforme OHADA ?",
  },
];

const QUICK_ACTIONS = [
  { href: "/recherche", label: "Recherche & raisonnement", icon: Scale, chip: "bg-accent-light text-accent" },
  { href: "/dossiers", label: "Dossiers & mémoire", icon: FolderOpen, chip: "bg-gold-light text-gold" },
  { href: "/redaction?mode=citecheck", label: "Vérifier citations", icon: ShieldAlert, chip: "bg-accent-light text-accent" },
  { href: "/redaction?mode=triage", label: "Analyser un acte reçu", icon: FileWarning, chip: "bg-gold-light text-gold" },
  { href: "/redaction", label: "Rédiger un acte", icon: PenTool, chip: "bg-accent-light text-accent" },
  { href: "/explorer", label: "Sources officielles", icon: Landmark, chip: "bg-gold-light text-gold" },
];

const OFFICIAL_SOURCES = [
  { name: "Journal Officiel du Burkina Faso", host: "jobf.gov.bf", url: "https://jobf.gov.bf", initials: "JO", tile: "bg-accent-light text-accent" },
  { name: "LégiBurkina", host: "legiburkina.gov.bf", url: "https://legiburkina.gov.bf", initials: "LB", tile: "bg-gold-light text-gold" },
  { name: "Assemblée législative du peuple", host: "assembleenationale.bf", url: "https://www.assembleenationale.bf", initials: "AL", tile: "bg-accent-light text-accent" },
];

const TIP_QUERIES = [
  "Quels sont mes recours en cas de licenciement abusif ?",
  "Comment contester une décision administrative au Burkina Faso ?",
];

function formatDateTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const date = d.toLocaleDateString("fr-FR", { day: "numeric", month: "short", year: "numeric" });
  const time = d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
  return `${date}, ${time}`;
}

export default function HomePage() {
  const [token] = useAuthToken();
  const router = useRouter();
  const [query, setQuery] = useState("");
  const [sessions, setSessions] = useState<ChatSessionSummary[]>([]);
  const [events, setEvents] = useState<FreshnessEvent[]>([]);

  useEffect(() => {
    if (!token) return;
    let cancelled = false;
    listSessions(token)
      .then((res) => {
        if (!cancelled) setSessions(res.sessions.slice(0, 3));
      })
      .catch(() => {});
    listFreshnessEvents(50, token)
      .then((rows) => {
        if (!cancelled) setEvents(rows.filter(isLegalTextEvent));
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [token]);

  const stats = useMemo(() => {
    const now = Date.now();
    const week = events.filter((e) => now - Date.parse(e.detected_at) < 7 * 24 * 3600 * 1000).length;
    const month = events.filter((e) => now - Date.parse(e.detected_at) < 30 * 24 * 3600 * 1000).length;
    return { week, month, sources: OFFICIAL_SOURCES.length };
  }, [events]);

  const latestEvent = events[0] ?? null;

  function submitSearch() {
    const q = query.trim();
    if (q) router.push(`/recherche?q=${encodeURIComponent(q)}`);
  }

  return (
    <AppShell>
      <div className="mx-auto max-w-7xl">
        {/* Hero */}
        <section className="relative overflow-hidden rounded-3xl bg-sidebar px-6 py-9 text-paper shadow-panel sm:px-10 sm:py-12">
          <div
            className="absolute inset-0 bg-gradient-to-br from-[#0B1B34] via-[#10294F] to-[#173F78]"
            aria-hidden="true"
          />
          <div className="absolute -right-20 -top-24 h-80 w-80 rounded-full bg-gold-bright/10 blur-2xl" aria-hidden="true" />
          <div className="absolute -bottom-24 left-1/3 h-64 w-64 rounded-full bg-accent/20 blur-3xl" aria-hidden="true" />
          <FlagBf className="absolute right-6 top-6 hidden h-8 w-12 rounded shadow-lg sm:block sm:right-10" />

          <div className="relative max-w-3xl">
            <div className="flex items-center gap-2.5 text-xs font-semibold uppercase tracking-widest text-gold-bright">
              <Logo className="h-6 w-6 text-gold-bright" />
              <span>Burkina Faso &amp; OHADA · Droit &amp; jurisprudence cités</span>
            </div>
            <h1 className="mt-4 font-serif text-3xl font-bold leading-tight sm:text-4xl lg:text-[2.75rem]">
              Défendez votre cause sur des preuves, pas sur des suppositions.
            </h1>
            <p className="mt-3 max-w-2xl text-sm leading-relaxed text-paper/85 sm:text-base">
              Yawoto raisonne comme un juriste : fondements légaux et jurisprudentiels vérifiés, mémoire persistante
              de votre affaire, moyens et contre-arguments — et des explications claires quand vous vous défendez seul.
            </p>

            {/* Search */}
            <div className="mt-7 flex max-w-2xl items-center gap-2 rounded-2xl bg-white p-2 shadow-lg ring-1 ring-black/5">
              <Search className="ml-2.5 h-5 w-5 shrink-0 text-gray-400" />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") submitSearch();
                }}
                placeholder="Décrivez votre situation ou posez une question de droit…"
                aria-label="Décrivez votre situation ou posez une question de droit"
                className="ring-none-focus min-w-0 flex-1 bg-transparent text-sm text-gray-900 placeholder:text-gray-400 focus:outline-none"
              />
              <button
                type="button"
                onClick={submitSearch}
                disabled={query.trim().length === 0}
                className="flex shrink-0 items-center gap-2 rounded-xl bg-accent px-4 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-accent-hover disabled:opacity-50"
              >
                <Zap className="h-4 w-4" />
                <span className="hidden sm:inline">Analyser</span>
              </button>
            </div>

            <div className="mt-4 flex max-w-2xl flex-wrap gap-2">
              {DOMAIN_CHIPS.map((chip) => (
                <Link
                  key={chip.label}
                  href={`/recherche?suggestion=${encodeURIComponent(chip.suggestion)}`}
                  className="flex items-center gap-2 rounded-full border border-paper/10 bg-paper/10 px-3.5 py-2 text-xs font-medium text-paper backdrop-blur transition-colors hover:bg-paper/20"
                >
                  <chip.icon className="h-3.5 w-3.5 text-gold-bright" />
                  {chip.label}
                </Link>
              ))}
            </div>
          </div>
        </section>

        {/* Two role-based tracks */}
        <div className="mt-6 grid gap-5 lg:grid-cols-2">
          {/* Lawyers / legal professionals */}
          <section className="card-legal flex flex-col p-6">
            <div className="flex items-center gap-3">
              <span className="flex h-11 w-11 items-center justify-center rounded-2xl bg-accent text-white shadow-glow">
                <Scale className="h-5 w-5" />
              </span>
              <div>
                <p className="text-[11px] font-semibold uppercase tracking-wider text-accent">Avocats, juristes &amp; étudiants</p>
                <h2 className="font-serif text-lg font-bold text-gray-900">Préparer une affaire comme un cabinet</h2>
              </div>
            </div>
            <ul className="mt-4 flex-1 space-y-2 text-xs leading-relaxed text-gray-700">
              <li className="flex items-start gap-2">
                <Swords className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent" />
                <span><strong>Arbre des moyens &amp; stress-test :</strong> vos arguments, ceux de l'adversaire, vos réfutations et le niveau de risque.</span>
              </li>
              <li className="flex items-start gap-2">
                <Clock className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent" />
                <span><strong>Chronologie &amp; matrice de preuves :</strong> chaque fait rattaché à une citation mot à mot de vos pièces.</span>
              </li>
              <li className="flex items-start gap-2">
                <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent" />
                <span><strong>Cite Check &amp; Citator :</strong> détectez citations erronées, textes abrogés ou modifiés et hors-juridiction.</span>
              </li>
            </ul>
            <div className="mt-5 flex flex-wrap gap-2.5">
              <Link href="/dossiers" className="inline-flex items-center gap-1.5 rounded-xl bg-accent px-4 py-2.5 text-xs font-semibold text-white hover:bg-accent-hover">
                Ouvrir un dossier d'affaire <ArrowRight className="h-3.5 w-3.5" />
              </Link>
              <Link href="/redaction?mode=citecheck" className="inline-flex items-center gap-1.5 rounded-xl border border-gray-300 px-4 py-2.5 text-xs font-semibold text-gray-700 hover:border-accent/40 hover:text-accent">
                Vérifier un brief
              </Link>
            </div>
          </section>

          {/* Self-represented citizens */}
          <section className="card-legal flex flex-col border-gold/30 p-6">
            <div className="flex items-center gap-3">
              <span className="flex h-11 w-11 items-center justify-center rounded-2xl bg-gold-light text-gold ring-1 ring-gold/20">
                <ShieldCheck className="h-5 w-5" />
              </span>
              <div>
                <p className="text-[11px] font-semibold uppercase tracking-wider text-gold">Justiciables — se défendre seul</p>
                <h2 className="font-serif text-lg font-bold text-gray-900">Comprendre, réagir à temps, être entendu</h2>
              </div>
            </div>
            <ul className="mt-4 flex-1 space-y-2 text-xs leading-relaxed text-gray-700">
              <li className="flex items-start gap-2">
                <FileWarning className="mt-0.5 h-3.5 w-3.5 shrink-0 text-gold" />
                <span><strong>« On m'a remis un acte » :</strong> traduction en langage simple de ce qu'on vous réclame et de ce qu'il risque de se passer.</span>
              </li>
              <li className="flex items-start gap-2">
                <Clock className="mt-0.5 h-3.5 w-3.5 shrink-0 text-gold" />
                <span><strong>Vos délais calculés exactement :</strong> repérés dans vos documents avec alerte d'urgence et source à l'appui.</span>
              </li>
              <li className="flex items-start gap-2">
                <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-gold" />
                <span><strong>Kit &amp; simulation d'audience :</strong> quoi dire, quelles pièces apporter et entraînement face au juge simulé.</span>
              </li>
            </ul>
            <div className="mt-5 flex flex-wrap gap-2.5">
              <Link href="/redaction?mode=triage" className="inline-flex items-center gap-1.5 rounded-xl bg-accent px-4 py-2.5 text-xs font-semibold text-white hover:bg-accent-hover">
                Analyser un acte reçu <ArrowRight className="h-3.5 w-3.5" />
              </Link>
              <Link href="/dossiers" className="inline-flex items-center gap-1.5 rounded-xl border border-gray-300 px-4 py-2.5 text-xs font-semibold text-gray-700 hover:border-accent/40 hover:text-accent">
                Préparer mon audience
              </Link>
            </div>
          </section>
        </div>

        {/* Dashboard grid */}
        <div className="mt-6 grid gap-6 xl:grid-cols-[minmax(0,1fr)_22rem]">
          <div className="space-y-6">
            <section className="card-legal p-5">
              <div className="mb-4 flex items-center justify-between">
                <h2 className="flex items-center gap-2 text-base font-semibold text-gray-900">
                  <Sparkles className="h-4 w-4 text-gold" />
                  Outils juridiques rapides
                </h2>
              </div>
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                {QUICK_ACTIONS.map((action) => (
                  <Link
                    key={action.label}
                    href={action.href}
                    className="flex items-center gap-3 rounded-xl border border-gray-200 bg-gray-50/50 px-3.5 py-3.5 transition-all hover:border-accent/40 hover:bg-white hover:shadow-panel"
                  >
                    <span className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-xl ${action.chip}`}>
                      <action.icon className="h-5 w-5" />
                    </span>
                    <span className="text-xs font-semibold leading-snug text-gray-800">{action.label}</span>
                  </Link>
                ))}
              </div>
            </section>

            <section className="card-legal p-5">
              <div className="mb-3 flex items-center justify-between">
                <h2 className="flex items-center gap-2 text-base font-semibold text-gray-900">
                  <Clock className="h-4 w-4 text-accent" />
                  Recherches récentes
                </h2>
                <Link href="/recherche?historique=1" className="flex items-center gap-1 text-xs font-medium text-accent hover:text-accent-hover">
                  Voir tout <ChevronRight className="h-3.5 w-3.5" />
                </Link>
              </div>
              {sessions.length === 0 ? (
                <p className="py-4 text-center text-xs text-gray-500">
                  Aucune recherche pour le moment — posez votre première question ci-dessus.
                </p>
              ) : (
                <ul className="divide-y divide-gray-100">
                  {sessions.map((session) => (
                    <li key={session.session_id}>
                      <Link href={`/recherche?session=${encodeURIComponent(session.session_id)}`} className="group flex items-center gap-3 py-3">
                        <Search className="h-4 w-4 shrink-0 text-gray-400" />
                        <span className="min-w-0 flex-1 truncate text-sm text-gray-800">{session.title}</span>
                        <span className="hidden shrink-0 text-xs text-gray-400 sm:block">{formatDateTime(session.updated_at)}</span>
                        <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-gray-200 text-gray-400 transition-colors group-hover:border-accent group-hover:bg-accent group-hover:text-white">
                          <Play className="h-3 w-3" />
                        </span>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>

          <div className="space-y-6">
            <section className="rounded-2xl bg-sidebar p-5 text-paper shadow-panel">
              <div className="mb-1 flex items-center justify-between gap-2">
                <h2 className="flex items-center gap-2 text-base font-semibold">
                  <Bell className="h-4 w-4 text-gold-bright" />
                  Veille juridique
                </h2>
                <span className="rounded-full bg-gold-bright px-2 py-0.5 text-[10px] font-semibold text-[#0B1B34]">
                  Suivi actif
                </span>
              </div>
              <p className="text-xs text-sidebar-text">Nouveautés et textes officiels suivis</p>
              <div className="mt-4 grid grid-cols-3 divide-x divide-paper/10 text-center">
                <div>
                  <p className="text-2xl font-bold">{stats.week}</p>
                  <p className="mt-0.5 text-[10px] leading-tight text-sidebar-text">Nouveaux textes (7 j)</p>
                </div>
                <div>
                  <p className="text-2xl font-bold">{stats.month}</p>
                  <p className="mt-0.5 text-[10px] leading-tight text-sidebar-text">Ce mois-ci</p>
                </div>
                <div>
                  <p className="text-2xl font-bold">{stats.sources}</p>
                  <p className="mt-0.5 text-[10px] leading-tight text-sidebar-text">Sources suivies</p>
                </div>
              </div>
              {latestEvent ? (
                <Link href="/explorer" className="mt-4 flex items-center gap-3 rounded-xl bg-gold-light p-3 text-gray-900 transition-colors hover:bg-gold-light/80">
                  <FileText className="h-5 w-5 shrink-0 text-gold" />
                  <span className="min-w-0 flex-1">
                    <span className="block text-xs font-semibold">Nouvelle publication détectée</span>
                    <span className="block truncate text-[11px] text-gray-600">
                      {latestEvent.source_name}
                      {latestEvent.detail ? ` — ${latestEvent.detail}` : ""}
                    </span>
                    <span className="block text-[10px] text-gray-500">{relativeDate(latestEvent.detected_at)}</span>
                  </span>
                  <ChevronRight className="h-4 w-4 shrink-0 text-gray-500" />
                </Link>
              ) : (
                <p className="mt-4 rounded-xl bg-paper/5 p-3 text-center text-[11px] text-sidebar-text">
                  Aucune publication détectée récemment.
                </p>
              )}
            </section>

            <section className="card-legal p-5">
              <div className="mb-3 flex items-center justify-between">
                <h2 className="flex items-center gap-2 text-base font-semibold text-gray-900">
                  <Landmark className="h-4 w-4 text-accent" />
                  Sources officielles
                </h2>
                <span className="flex items-center gap-1.5 text-xs text-emerald-600">
                  <span className="h-2 w-2 rounded-full bg-emerald-500" />
                  Actives
                </span>
              </div>
              <ul className="space-y-1">
                {OFFICIAL_SOURCES.map((source) => (
                  <li key={source.host}>
                    <a href={source.url} target="_blank" rel="noopener noreferrer" className="group flex items-center gap-3 rounded-xl px-2 py-2.5 transition-colors hover:bg-gray-50">
                      <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-[11px] font-bold ${source.tile}`}>
                        {source.initials}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium text-gray-900">{source.name}</span>
                        <span className="block text-xs text-gray-500">{source.host}</span>
                      </span>
                      <ExternalLink className="h-3.5 w-3.5 shrink-0 text-gray-300 transition-colors group-hover:text-accent" />
                    </a>
                  </li>
                ))}
              </ul>
            </section>
          </div>
        </div>

        <section className="mt-6 flex flex-col items-start gap-3 rounded-2xl border border-accent/15 bg-accent-light p-4 sm:flex-row sm:items-center sm:p-5">
          <Scale className="h-6 w-6 shrink-0 text-accent" />
          <div className="min-w-0 flex-1">
            <p className="text-sm font-semibold text-gray-900">Astuce : décrivez votre situation concrète, pas seulement une notion</p>
            <p className="mt-1 text-xs text-gray-600">
              {TIP_QUERIES.map((q, i) => (
                <span key={q}>
                  {i > 0 && <span className="mx-2 text-gray-400">|</span>}
                  <Link href={`/recherche?q=${encodeURIComponent(q)}`} className="text-accent hover:underline">
                    « {q} »
                  </Link>
                </span>
              ))}
            </p>
          </div>
          <Link href="/recherche" className="flex shrink-0 items-center gap-1.5 rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-white transition-colors hover:bg-accent-hover">
            Poser une question
          </Link>
        </section>
      </div>
    </AppShell>
  );
}
