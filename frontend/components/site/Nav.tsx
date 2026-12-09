'use client';

import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { LogOut, Plus } from 'lucide-react';
import { Logo } from './Logo';
import Button from '@/components/ui/Button';
import { useEngine, watchAuth } from '@/lib/engine';
import { supabase } from '@/lib/supabase';

const LINKS = [
  { href: '/studio/', label: 'Studio' },
  { href: '/library/', label: 'Library' },
  { href: '/conferences/', label: 'Conferences' },
  { href: '/journals/', label: 'Journals' },
  { href: '/recommend/', label: 'Recommender' },
];

export default function Nav() {
  const path = usePathname();
  const router = useRouter();
  const { status, config, connect, userEmail } = useEngine();
  const [scrolled, setScrolled] = useState(false);

  useEffect(() => { connect(); return watchAuth(); }, [connect]);
  useEffect(() => {
    const on = () => setScrolled(window.scrollY > 8);
    on(); window.addEventListener('scroll', on, { passive: true });
    return () => window.removeEventListener('scroll', on);
  }, []);

  const dot = status === 'online' ? 'bg-orig' : status === 'offline' ? 'bg-copy' : 'bg-para animate-pulse-dot';
  const statusText = status === 'online'
    ? `${config?.demo ? 'Demo engine' : 'Engine online'}`
    : status === 'offline' ? 'Engine offline' : 'Waking engine';

  return (
    <header className={`fixed inset-x-0 top-0 z-50 transition-all duration-500 ${scrolled ? 'border-b hairline bg-ink-900/75 backdrop-blur-xl' : 'border-b border-transparent'}`}>
      <div className="mx-auto flex h-16 max-w-[1400px] items-center gap-6 px-5 md:px-8">
        <Link href="/" className="focus-ring rounded-lg"><Logo /></Link>

        <nav className="ml-4 hidden items-center gap-1 md:flex">
          {LINKS.map((l) => {
            const active = path?.startsWith(l.href.replace(/\/$/, ''));
            return (
              <Link key={l.href} href={l.href} className={`focus-ring relative rounded-lg px-3 py-1.5 text-[13.5px] transition-colors ${active ? 'text-white' : 'text-lavender/60 hover:text-white'}`}>
                {active && <motion.span layoutId="nav-pill" className="absolute inset-0 rounded-lg bg-white/[0.06]" transition={{ type: 'spring', stiffness: 380, damping: 32 }} />}
                <span className="relative">{l.label}</span>
              </Link>
            );
          })}
        </nav>

        <div className="ml-auto flex items-center gap-3">
          <div className="hidden items-center gap-2 rounded-full border hairline px-3 py-1.5 lg:flex" title={config ? `Model I: ${config.pipeline.generator.model}\nModel II: ${config.pipeline.rewriter.model}` : undefined}>
            <span className={`h-1.5 w-1.5 rounded-full ${dot}`} />
            <span className="font-mono text-[11px] text-lavender/70">{statusText}</span>
          </div>
          {config?.auth === 'supabase' && (userEmail ? (
            <button
              onClick={async () => { await supabase()?.auth.signOut(); router.push('/'); }}
              className="focus-ring hidden items-center gap-2 rounded-lg px-2 py-1 text-[12.5px] text-lavender/60 hover:text-white sm:flex"
              title="Sign out"
            >
              {userEmail.split('@')[0]}<LogOut className="h-3.5 w-3.5" />
            </button>
          ) : (
            <Link href="/login/" className="text-[13px] text-lavender/70 hover:text-white">Sign in</Link>
          ))}
          <Button href="/studio/" size="sm" icon={<Plus className="h-3.5 w-3.5" />}>New paper</Button>
        </div>
      </div>
    </header>
  );
}
