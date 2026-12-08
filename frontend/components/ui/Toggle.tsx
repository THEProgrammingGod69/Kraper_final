'use client';

export default function Toggle({ checked, onChange, label }: { checked: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      onClick={() => onChange(!checked)}
      className={`focus-ring relative h-6 w-11 shrink-0 rounded-full border transition-colors duration-300 ${checked ? 'border-lavender/50 bg-lavender/80' : 'hairline-strong bg-ink-950'}`}
    >
      <span className={`absolute top-0.5 h-[18px] w-[18px] rounded-full shadow transition-all duration-300 ease-[cubic-bezier(.16,1,.3,1)] ${checked ? 'left-[22px] bg-ink-900' : 'left-0.5 bg-lavender/60'}`} />
    </button>
  );
}
