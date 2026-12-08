import { createClient, type SupabaseClient } from '@supabase/supabase-js';

const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
const key = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY;

let client: SupabaseClient | null = null;

/** Browser Supabase client, or null when the frontend was built without Supabase. */
export function supabase(): SupabaseClient | null {
  if (!url || !key || typeof window === 'undefined') return null;
  if (!client) client = createClient(url, key, { auth: { persistSession: true, autoRefreshToken: true } });
  return client;
}

export const supabaseConfigured = Boolean(url && key);
