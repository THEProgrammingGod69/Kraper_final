'use client';

import { motion } from 'framer-motion';

/** Grid of selectable option tiles (radio semantics). */
export default function Choice<T extends string>({ options, value, onChange, cols = 3, name }: {
  options: readonly { value: T; label: string; desc?: string }[]; value: string; onChange: (v: T) => void; cols?: number; name: string;
}) {
  return (
    <div role="radiogroup" aria-label={name} className={`grid gap-2 ${cols === 3 ? 'sm:grid-cols-3' : cols === 2 ? 'sm:grid-cols-2' : 'sm:grid-cols-6'}`}>
      {options.map((o) => {
        const active = o.value === value;
        return (
          <button
            key={o.value}
            type="button"
            role="radio"
            aria-checked={active}
            onClick={() => onChange(o.value)}
            className={`focus-ring relative rounded-xl border px-3.5 py-3 text-left transition-colors duration-200 ${active ? 'border-lavender/40 bg-lavender/[0.06]' : 'hairline bg-ink-950/30 hover:border-[var(--line-strong)] hover:bg-white/[0.02]'}`}
          >
            {active && <motion.span layoutId={`choice-${name}`} className="absolute inset-0 rounded-xl ring-1 ring-lavender/50" transition={{ type: 'spring', stiffness: 400, damping: 32 }} />}
            <span className="flex items-center gap-2 text-[13.5px] font-medium text-white">
              <span className={`h-1.5 w-1.5 rounded-full ${active ? 'bg-lavender' : 'bg-lavender/20'}`} />{o.label}
            </span>
            {o.desc && <span className="mt-1 block pl-3.5 text-[12px] leading-snug text-lavender/50">{o.desc}</span>}
          </button>
        );
      })}
    </div>
  );
}
