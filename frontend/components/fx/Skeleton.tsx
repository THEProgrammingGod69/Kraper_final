'use client';

import { motion } from 'framer-motion';

/** Placeholder cards with a sweeping shimmer while results load. */
export default function SkeletonCards({ count = 3, lines = 3, className = '', height = 150 }: {
  count?: number; lines?: number; className?: string; height?: number;
}) {
  return (
    <div className={className}>
      {Array.from({ length: count }, (_, i) => (
        <motion.div key={i} initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }}
          transition={{ delay: i * 0.08, duration: 0.5, ease: [0.16, 1, 0.3, 1] }}
          className="skeleton rounded-2xl p-6" style={{ minHeight: height }} aria-hidden>
          <div className="skeleton-line h-3 w-24" />
          <div className="skeleton-line mt-4 h-4 w-3/4" />
          {Array.from({ length: lines }, (_, j) => (
            <div key={j} className="skeleton-line mt-3 h-3" style={{ width: `${92 - j * 14}%` }} />
          ))}
        </motion.div>
      ))}
    </div>
  );
}
