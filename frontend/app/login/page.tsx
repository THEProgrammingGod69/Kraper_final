'use client';

import { motion } from 'framer-motion';
import { useRouter } from 'next/navigation';
import { useState } from 'react';
import Button from '@/components/ui/Button';
import { Input, Label } from '@/components/ui/Field';
import DotField from '@/components/fx/DotField';
import { LogoMark } from '@/components/site/Logo';
import { useEngine } from '@/lib/engine';
import { supabase, supabaseConfigured } from '@/lib/supabase';

export default function LoginPage() {
  const router = useRouter();
  const config = useEngine((s) => s.config);
  const [mode, setMode] = useState<'in' | 'up'>('in');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ text: string; tone: 'ok' | 'err' } | null>(null);
  const guest = config?.auth === 'guest' || !supabaseConfigured;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const sb = supabase();
    if (!sb) return;
    setBusy(true); setMsg(null);
    const { error, data } = mode === 'in'
      ? await sb.auth.signInWithPassword({ email, password })
      : await sb.auth.signUp({ email, password });
    setBusy(false);
    if (error) return setMsg({ text: error.message, tone: 'err' });
    if (mode === 'up' && !data.session) return setMsg({ text: 'Check your inbox to confirm the address, then sign in.', tone: 'ok' });
    router.push('/studio/');
  };

  return (
    <div className="relative grid min-h-screen place-items-center overflow-hidden px-5 pt-16">
      <div className="absolute inset-0 opacity-70 [mask-image:radial-gradient(ellipse_at_center,#000_15%,transparent_65%)]"><DotField /></div>
      <motion.div initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.8, ease: [0.16, 1, 0.3, 1] }}
        className="surface-solid relative w-full max-w-[400px] rounded-3xl p-8">
        <LogoMark size={36} />
        {guest ? (
          <>
            <h1 className="mt-6 font-display text-[34px] leading-tight text-white">No account needed.</h1>
            <p className="mt-3 text-[14px] leading-relaxed text-lavender/60">This deployment runs in guest mode: your papers are kept against this browser. Accounts switch on when the server is connected to Supabase.</p>
            <Button href="/studio/" className="mt-8 w-full">Open the studio</Button>
          </>
        ) : (
          <>
            <h1 className="mt-6 font-display text-[34px] leading-tight text-white">{mode === 'in' ? 'Welcome back.' : 'Create an account.'}</h1>
            <form onSubmit={submit} className="mt-7 space-y-4">
              <div><Label>Email</Label><Input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" /></div>
              <div><Label>Password</Label><Input type="password" required minLength={6} value={password} onChange={(e) => setPassword(e.target.value)} autoComplete={mode === 'in' ? 'current-password' : 'new-password'} /></div>
              {msg && <p className={`text-[13px] ${msg.tone === 'ok' ? 'text-orig' : 'text-copy'}`}>{msg.text}</p>}
              <Button type="submit" loading={busy} className="w-full">{mode === 'in' ? 'Sign in' : 'Sign up'}</Button>
            </form>
            <p className="mt-6 text-center text-[13px] text-lavender/50">
              {mode === 'in' ? 'New here?' : 'Have an account?'}{' '}
              <button onClick={() => { setMode(mode === 'in' ? 'up' : 'in'); setMsg(null); }} className="text-lavender hover:text-white">{mode === 'in' ? 'Create an account' : 'Sign in'}</button>
            </p>
          </>
        )}
      </motion.div>
    </div>
  );
}
