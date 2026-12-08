'use client';

import { motion } from 'framer-motion';

/** Ring gauge for a percentage where LOWER is better (similarity / flagged). */
export function ScoreRing({ value, size = 132, label = 'similarity', sub }: { value: number; size?: number; label?: string; sub?: string }) {
  const stroke = 8;
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const v = Math.max(0, Math.min(100, value));
  const color = v <= 10 ? 'var(--color-orig)' : v <= 25 ? 'var(--color-para)' : 'var(--color-copy)';
  return (
    <div className="relative" style={{ width: size, height: size }}>
      <svg width={size} height={size} className="-rotate-90">
        <circle cx={size / 2} cy={size / 2} r={r} stroke="rgba(192,183,232,0.08)" strokeWidth={stroke} fill="none" />
        <motion.circle
          cx={size / 2} cy={size / 2} r={r} stroke={color} strokeWidth={stroke} fill="none" strokeLinecap="round"
          strokeDasharray={c}
          initial={{ strokeDashoffset: c }}
          animate={{ strokeDashoffset: c - (v / 100) * c }}
          transition={{ duration: 1.4, ease: [0.16, 1, 0.3, 1] }}
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        <span className="font-display text-[34px] leading-none text-white">{v.toFixed(1)}<span className="text-lg text-lavender/60">%</span></span>
        <span className="label-mono mt-1.5 !text-[10px]">{label}</span>
        {sub && <span className="mt-0.5 font-mono text-[10px] text-lavender/40">{sub}</span>}
      </div>
    </div>
  );
}

export function Bar({ value, tone = 'auto' }: { value: number; tone?: 'auto' | 'copy' | 'para' | 'orig' }) {
  const v = Math.max(0, Math.min(100, value));
  const color = tone !== 'auto' ? `var(--color-${tone})` : v <= 10 ? 'var(--color-orig)' : v <= 25 ? 'var(--color-para)' : 'var(--color-copy)';
  return (
    <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/[0.05]">
      <motion.div className="h-full rounded-full" style={{ background: color }} initial={{ width: 0 }} animate={{ width: `${Math.max(v, v > 0 ? 2 : 0)}%` }} transition={{ duration: 1, ease: [0.16, 1, 0.3, 1] }} />
    </div>
  );
}
