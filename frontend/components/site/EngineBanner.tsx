'use client';

import { AnimatePresence, motion } from 'framer-motion';
import { useEngine } from '@/lib/engine';

/** Explains Render's free-tier cold start instead of leaving the user staring at spinners. */
export default function EngineBanner() {
  const { status, attempts, connect } = useEngine();
  const show = status === 'waking' || status === 'offline';
  return (
    <AnimatePresence>
      {show && (
        <motion.div
          initial={{ y: 40, opacity: 0 }} animate={{ y: 0, opacity: 1 }} exit={{ y: 40, opacity: 0 }}
          className="fixed bottom-5 left-1/2 z-[60] w-[min(560px,calc(100vw-2rem))] -translate-x-1/2"
        >
          <div className="surface-solid relative overflow-hidden rounded-2xl px-5 py-4 shadow-2xl">
            {status === 'waking' && <div className="absolute inset-x-0 top-0 h-px overflow-hidden"><div className="h-px w-1/2 bg-gradient-to-r from-transparent via-lavender to-transparent animate-scan" /></div>}
            <div className="flex items-start gap-3">
              <span className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${status === 'waking' ? 'bg-para animate-pulse-dot' : 'bg-copy'}`} />
              <div className="flex-1 text-[13px] leading-relaxed text-lavender-soft">
                {status === 'waking' ? (
                  <>Waking the research engine. Free-tier servers sleep when idle and take about a minute to start. <span className="font-mono text-lavender/50">attempt {attempts}</span></>
                ) : (
                  <>The research engine did not answer. Check that the API service is deployed and its URL is set.</>
                )}
              </div>
              {status === 'offline' && <button onClick={() => { useEngine.setState({ status: 'idle' }); connect(); }} className="text-[13px] text-lavender hover:text-white">Retry</button>}
            </div>
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
