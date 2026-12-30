/**
 * Yawoto brand mark — "La Balance Neuronale".
 *
 * Unites three explicit symbols:
 * - the scales of justice and courthouse plinth (droit & juridiction),
 * - an AI four-point spark as the fulcrum's apex (intelligence artificielle),
 * - circuit-pad nodes on the crossbeam (technologie connectée).
 *
 * Drawn in `currentColor` so it adapts to gold on navy, white on blue, or navy
 * on porcelain without losing legibility down to 16px.
 */
export default function Logo({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 128 128" className={className} aria-hidden="true" fill="currentColor">
      {/* Apex AI spark */}
      <path d="M64 3C65.6 10.8 68.2 13.4 76 15C68.2 16.6 65.6 19.2 64 27C62.4 19.2 59.8 16.6 52 15C59.8 13.4 62.4 10.8 64 3Z" />
      {/* Pillar and stepped courthouse plinth */}
      <g stroke="currentColor" strokeLinecap="round" fill="none">
        <path d="M64 28V108" strokeWidth="6" />
        <path d="M22 34H106" strokeWidth="6" />
        <path d="M46 108H82" strokeWidth="6" />
        <path d="M32 118H96" strokeWidth="6" />
        {/* Suspension cords */}
        <path d="M22 34L10 68M22 34L34 68" strokeWidth="4" />
        <path d="M106 34L94 68M106 34L118 68" strokeWidth="4" />
      </g>
      {/* Circuit-pad finials */}
      <circle cx="22" cy="34" r="6" />
      <circle cx="106" cy="34" r="6" />
      {/* Balanced pans */}
      <path d="M8 68H36C35.5 80.5 28.5 87 22 87C15.5 87 8.5 80.5 8 68Z" />
      <path d="M92 68H120C119.5 80.5 112.5 87 106 87C99.5 87 92.5 80.5 92 68Z" />
    </svg>
  );
}
