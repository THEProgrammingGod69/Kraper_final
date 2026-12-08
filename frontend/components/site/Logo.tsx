export function LogoMark({ size = 26 }: { size?: number }) {
  // Two strokes leave one stem: Model I (solid) and Model II (the offset echo).
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" fill="none" aria-hidden>
      <defs>
        <linearGradient id="kg" x1="4" y1="4" x2="28" y2="28" gradientUnits="userSpaceOnUse">
          <stop stopColor="#EEEAFB" />
          <stop offset="1" stopColor="#8176AF" />
        </linearGradient>
      </defs>
      <rect x="0.5" y="0.5" width="31" height="31" rx="9" fill="#211E2E" stroke="rgba(192,183,232,0.25)" />
      <path d="M10 7.5v17" stroke="url(#kg)" strokeWidth="2.6" strokeLinecap="round" />
      <path d="M22.5 7.5 13 16l9.5 8.5" stroke="url(#kg)" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M26 11.5 21.3 16l4.7 4.5" stroke="#C0B7E8" strokeOpacity="0.45" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function Logo() {
  return (
    <span className="flex items-center gap-2.5">
      <LogoMark />
      <span className="text-[17px] font-semibold tracking-[-0.02em] text-white">Kraper</span>
    </span>
  );
}
