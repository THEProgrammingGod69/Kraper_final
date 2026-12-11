'use client';

import { MotionConfig } from 'framer-motion';

/** Every animation in the app respects the reader's "reduce motion" setting. */
export default function MotionRoot({ children }: { children: React.ReactNode }) {
  return <MotionConfig reducedMotion="user">{children}</MotionConfig>;
}
