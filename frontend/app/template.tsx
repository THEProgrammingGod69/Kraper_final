'use client';

import { motion } from 'framer-motion';

/**
 * Re-mounts on every navigation: a thin progress line sweeps across the top
 * and the page fades and rises in. No filter or lasting transform on the page
 * wrapper: either would become the containing block for the pages'
 * position:fixed elements (toasts, print root).
 */
export default function Template({ children }: { children: React.ReactNode }) {
  return (
    <>
      <motion.div
        aria-hidden
        className="pointer-events-none fixed inset-x-0 top-0 z-[60] h-[2px] origin-left bg-gradient-to-r from-violet via-lavender to-orig"
        initial={{ scaleX: 0, opacity: 1 }}
        animate={{ scaleX: 1, opacity: 0 }}
        transition={{ scaleX: { duration: 0.7, ease: [0.16, 1, 0.3, 1] }, opacity: { duration: 0.4, delay: 0.6 } }}
      />
      <motion.div
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.6, ease: [0.16, 1, 0.3, 1] }}
      >
        {children}
      </motion.div>
    </>
  );
}
