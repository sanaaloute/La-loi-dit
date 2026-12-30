/**
 * Yawoto brand mark — Balance de la justice.
 *
 * Classic judicial balance: suspension ring at the apex, central pillar,
 * level crossbeam, suspended pans and stepped plinth.
 *
 * Drawn in `currentColor` so it adapts to gold on navy, white on blue, or navy
 * on porcelain without losing legibility down to 16px.
 */
export default function Logo({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 128 128" className={className} aria-hidden="true" fill="currentColor">
      <g stroke="currentColor" strokeLinecap="round" fill="none">
        <circle cx="64" cy="14" r="7" strokeWidth="5" />
        <path d="M64 21V108" strokeWidth="6.5" />
        <path d="M22 36H106" strokeWidth="6.5" />
        <path d="M46 108H82" strokeWidth="6.5" />
        <path d="M32 118H96" strokeWidth="6.5" />
        <path d="M22 36L10 70M22 36L34 70" strokeWidth="4" />
        <path d="M106 36L94 70M106 36L118 70" strokeWidth="4" />
      </g>
      <circle cx="22" cy="36" r="4" />
      <circle cx="106" cy="36" r="4" />
      <path d="M8 70H36C35.5 82.5 28.5 89 22 89C15.5 89 8.5 82.5 8 70Z" />
      <path d="M92 70H120C119.5 82.5 112.5 89 106 89C99.5 89 92.5 82.5 92 70Z" />
    </svg>
  );
}
