'use client';

import { AnimatePresence, motion } from 'framer-motion';
import { useEffect, useState } from 'react';
import { AlertTriangle, Loader2, RefreshCw } from 'lucide-react';
import { api, type TypesetReport } from '@/lib/api';
import type { FormattingMode } from '@/lib/types';

/**
 * The paper as the server typesets it (core/typeset): IEEE conference or
 * Springer LNCS, with Model III's figures and tables floated into place.
 * The PDF is fetched with the auth headers and shown from a blob URL.
 */
export default function TypesetView({ id, mode, revision }: { id: string; mode: FormattingMode; revision: unknown }) {
  const [url, setUrl] = useState<string | null>(null);
  const [report, setReport] = useState<TypesetReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    const ctrl = new AbortController();
    let made: string | null = null;
    setLoading(true); setError(null);
    api.pdf(id, mode, ctrl.signal)
      .then(({ blob, report: r }) => {
        made = URL.createObjectURL(blob);
        setUrl(made); setReport(r);
      })
      .catch((e: Error) => { if (e.name !== 'AbortError') setError(e.message); })
      .finally(() => { if (!ctrl.signal.aborted) setLoading(false); });
    return () => { ctrl.abort(); if (made) URL.revokeObjectURL(made); };
  }, [id, mode, revision, retry]);

  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center justify-between font-mono text-[11px] text-lavender/50">
        <span>
          {mode === 'IEEE' ? 'IEEE conference · US Letter · two columns · Times 10 pt' : 'Springer LNCS · A4 · one column · Times 10 pt'}
          {report ? ` · ${report.pages} page${report.pages === 1 ? '' : 's'}` : ''}
        </span>
        <button onClick={() => setRetry((n) => n + 1)} className="flex items-center gap-1.5 hover:text-white" title="Typeset again">
          <RefreshCw className={`h-3 w-3 ${loading ? 'animate-spin' : ''}`} />refresh
        </button>
      </div>
      {report?.warnings?.length ? (
        <div className="flex gap-2 rounded-lg border border-para/30 bg-para/[0.06] px-3 py-2 text-[12px] text-para">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>{report.warnings.join(' · ')}</span>
        </div>
      ) : null}
      <div className="relative h-[calc(100vh-13rem)] min-h-[560px] overflow-hidden rounded-[6px] bg-[#525659] shadow-[0_40px_120px_-40px_rgba(0,0,0,0.75),0_0_0_1px_rgba(255,255,255,0.06)]">
        <AnimatePresence>
          {url && !error && (
            <motion.iframe key={url} src={`${url}#view=FitH`} title={`Typeset paper (${mode})`} className="absolute inset-0 h-full w-full border-0"
              initial={{ opacity: 0, scale: 0.99 }} animate={{ opacity: 1, scale: 1 }} exit={{ opacity: 0 }} transition={{ duration: 0.45, ease: [0.16, 1, 0.3, 1] }} />
          )}
        </AnimatePresence>
        <AnimatePresence>
        {(loading || error) && (
          <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: 0.25 }}
            className="absolute inset-0 z-10 grid place-items-center bg-ink-900/70 backdrop-blur-sm">
            {error ? (
              <div className="max-w-sm text-center">
                <p className="text-[14px] text-white">Could not typeset the paper</p>
                <p className="mt-1 text-[12.5px] text-copy">{error}</p>
                <button onClick={() => setRetry((n) => n + 1)} className="mt-4 rounded-lg border hairline px-3 py-1.5 text-[12.5px] text-lavender hover:text-white">Try again</button>
              </div>
            ) : (
              <p className="flex items-center gap-2 font-mono text-[12px] text-lavender/70"><Loader2 className="h-4 w-4 animate-spin" />typesetting {mode === 'IEEE' ? 'IEEE' : 'Springer LNCS'}…</p>
            )}
          </motion.div>
        )}
        </AnimatePresence>
      </div>
    </div>
  );
}
