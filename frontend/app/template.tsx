'use client';

import { motion } from 'framer-motion';

/**
 * Re-mounts on every navigation: each page fades and rises in. No filter or
 * lasting transform here: either would become the containing block for the
 * pages' position:fixed elements (toasts, print root).
 */
export default function Template({ children }: { children: React.ReactNode }) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.6, ease: [0.16, 1, 0.3, 1] }}
    >
      {children}
    </motion.div>
  );
}
