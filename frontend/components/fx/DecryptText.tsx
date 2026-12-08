'use client';

import { useEffect, useRef, useState } from 'react';

const GLYPHS = 'abcdefghijklmnopqrstuvwxyz';

/**
 * Morphs from one string to another: characters resolve left to right, the
 * unresolved tail flickers through random letters. Used to show a sentence
 * being rewritten.
 */
export default function DecryptText({ from, to, play, duration = 1400, className = '' }: { from: string; to: string; play: boolean; duration?: number; className?: string }) {
  const [text, setText] = useState(from);
  const raf = useRef(0);

  useEffect(() => {
    if (!play) { setText(from); return; }
    const start = performance.now();
    const len = Math.max(from.length, to.length);
    const tick = (now: number) => {
      const p = Math.min(1, (now - start) / duration);
      const settled = Math.floor(p * len);
      let out = '';
      for (let i = 0; i < len; i++) {
        if (i < settled) out += to[i] ?? '';
        else if (i < settled + 10) {
          const c = (to[i] ?? from[i] ?? ' ');
          out += c === ' ' ? ' ' : GLYPHS[Math.floor(Math.random() * GLYPHS.length)];
        } else out += from[i] ?? '';
      }
      setText(out);
      if (p < 1) raf.current = requestAnimationFrame(tick);
      else setText(to);
    };
    raf.current = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf.current);
  }, [play, from, to, duration]);

  return <span className={className}>{text}</span>;
}
