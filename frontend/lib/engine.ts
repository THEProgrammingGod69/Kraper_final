'use client';

import { create } from 'zustand';
import { api } from './api';
import { supabase, supabaseConfigured } from './supabase';
import type { PublicConfig } from './types';

type EngineState = {
  status: 'idle' | 'connecting' | 'waking' | 'online' | 'offline';
  config: PublicConfig | null;
  attempts: number;
  userEmail: string | null;
  connect: () => Promise<void>;
  setUser: (email: string | null) => void;
};

/**
 * Connection to the Flask API. Render's free tier sleeps after 15 idle
 * minutes and needs ~30-60 s to wake, so the first /config call is retried
 * for up to ~90 s while the UI says what is happening.
 */
export const useEngine = create<EngineState>((set, get) => ({
  status: 'idle',
  config: null,
  attempts: 0,
  userEmail: null,
  setUser: (email) => set({ userEmail: email }),
  connect: async () => {
    if (get().status === 'connecting' || get().status === 'waking' || get().status === 'online') return;
    set({ status: 'connecting', attempts: 0 });
    for (let i = 0; i < 18; i++) {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 12000);
      try {
        const config = await api.config(ctrl.signal);
        clearTimeout(timer);
        set({ status: 'online', config, attempts: i + 1 });
        return;
      } catch {
        clearTimeout(timer);
        set({ status: 'waking', attempts: i + 1 });
        await new Promise((r) => setTimeout(r, 5000));
      }
    }
    set({ status: 'offline' });
  },
}));

/** Signed-in email when the API runs with Supabase; kept in sync with the session. */
export function watchAuth() {
  const sb = supabase();
  if (!sb) return () => {};
  sb.auth.getSession().then(({ data }) => useEngine.getState().setUser(data.session?.user.email ?? null));
  const { data } = sb.auth.onAuthStateChange((_e, session) => useEngine.getState().setUser(session?.user.email ?? null));
  return () => data.subscription.unsubscribe();
}

export function needsSignIn(config: PublicConfig | null, email: string | null) {
  return config?.auth === 'supabase' && supabaseConfigured && !email;
}
