import { guestId } from './guest';
import { supabase } from './supabase';
import type {
  Conference, Deplagiarization, Expansion, Originality, PaperDetail, PaperListItem, PublicConfig, Report,
} from './types';

/**
 * Where the Flask API lives.
 *  - unset          -> http://127.0.0.1:5002 (local dev)
 *  - "/" or "same-origin" -> '' : the API serves this frontend (single Render service)
 *  - a host or URL  -> that origin (bare hosts get https://)
 */
function normaliseBase(raw?: string) {
  const v = (raw ?? '').trim();
  if (v === '/' || v === 'same-origin') return '';
  let base = (v || 'http://127.0.0.1:5002').replace(/\/+$/, '');
  if (!/^https?:\/\//.test(base)) base = `https://${base}`;
  return base;
}

export const API_BASE = normaliseBase(process.env.NEXT_PUBLIC_API_URL);

export class ApiError extends Error {
  constructor(public status: number, message: string, public code?: string) {
    super(message);
  }
}

async function headers(json = true): Promise<Record<string, string>> {
  const h: Record<string, string> = { 'X-Guest-Id': guestId() };
  if (json) h['Content-Type'] = 'application/json';
  const sb = supabase();
  if (sb) {
    const { data } = await sb.auth.getSession();
    if (data.session) h.Authorization = `Bearer ${data.session.access_token}`;
  }
  return h;
}

const UNREACHABLE = 'The research engine is unreachable. It may be waking up; try again in a moment.';

/**
 * One signal that fires when the caller aborts or after `timeoutMs`. The
 * returned `timedOut()` tells the two apart so a timeout can be reported as
 * an ApiError instead of a silent AbortError.
 */
function withTimeout(signal?: AbortSignal, timeoutMs?: number) {
  if (!timeoutMs) return { signal, timedOut: () => false, clear: () => {} };
  const ctrl = new AbortController();
  let expired = false;
  const timer = setTimeout(() => { expired = true; ctrl.abort(); }, timeoutMs);
  const onAbort = () => ctrl.abort();
  signal?.addEventListener('abort', onAbort, { once: true });
  return {
    signal: ctrl.signal,
    timedOut: () => expired,
    clear: () => { clearTimeout(timer); signal?.removeEventListener('abort', onAbort); },
  };
}

type RequestOptions = { signal?: AbortSignal; timeoutMs?: number };

async function request<T>(method: string, path: string, body?: unknown, opts: RequestOptions = {}): Promise<T> {
  const t = withTimeout(opts.signal, opts.timeoutMs);
  try {
    let res: Response;
    try {
      res = await fetch(`${API_BASE}${path}`, {
        method,
        headers: await headers(body !== undefined),
        body: body !== undefined ? JSON.stringify(body) : undefined,
        signal: t.signal,
      });
    } catch (e) {
      if (t.timedOut()) throw new ApiError(408, 'The engine took too long to answer.', 'Timeout');
      if ((e as Error).name === 'AbortError') throw e;
      throw new ApiError(0, UNREACHABLE);
    }
    const text = await res.text();
    let data: unknown = null;
    try { data = text ? JSON.parse(text) : null; } catch { data = text; }
    if (!res.ok) {
      const d = (data || {}) as { message?: string; error?: string };
      throw new ApiError(res.status, d.message || d.error || `Request failed (${res.status})`, d.error);
    }
    return data as T;
  } catch (e) {
    if (t.timedOut() && !(e instanceof ApiError)) throw new ApiError(408, 'The engine took too long to answer.', 'Timeout');
    throw e;
  } finally {
    t.clear();
  }
}

export type StreamEvent = { event: string; data: any };

/**
 * POST that answers with Server-Sent Events (EventSource cannot POST or send
 * headers). Calls onEvent for every event; resolves when the stream ends.
 *
 * The server sends a keepalive comment every 15 s, so silence longer than
 * `idleMs` means the connection is dead (a proxy dropped it, the instance
 * restarted): the stream is cancelled and an ApiError with code 'Stalled' is
 * thrown, instead of the UI waiting forever.
 */
export async function stream(
  path: string, body: unknown, onEvent: (e: StreamEvent) => void, signal?: AbortSignal, idleMs = 75_000,
) {
  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method: 'POST', headers: await headers(true), body: JSON.stringify(body ?? {}), signal,
    });
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e;
    throw new ApiError(0, UNREACHABLE);
  }
  if (!res.ok || !res.body) {
    let message = `Request failed (${res.status})`;
    try { const d = await res.json(); message = d.message || d.error || message; } catch { /* not json */ }
    throw new ApiError(res.status, message);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let lastByte = Date.now();
  let stalled = false;
  const watchdog = setInterval(() => {
    if (Date.now() - lastByte > idleMs) { stalled = true; reader.cancel().catch(() => {}); }
  }, 2_000);
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      lastByte = Date.now();
      buffer += decoder.decode(value, { stream: true });
      let idx: number;
      while ((idx = buffer.indexOf('\n\n')) !== -1) {
        const chunk = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        let event = 'message';
        const lines: string[] = [];
        for (const line of chunk.split('\n')) {
          if (line.startsWith(':')) continue;
          if (line.startsWith('event:')) event = line.slice(6).trim();
          else if (line.startsWith('data:')) lines.push(line.slice(5).trimStart());
        }
        if (!lines.length) continue;
        let data: unknown = lines.join('\n');
        try { data = JSON.parse(data as string); } catch { /* keep text */ }
        onEvent({ event, data });
      }
    }
  } catch (e) {
    if (!stalled) throw e;
  } finally {
    clearInterval(watchdog);
  }
  if (stalled) throw new ApiError(0, 'The live connection went quiet. The paper keeps generating on the server; open it from the library in a minute.', 'Stalled');
}

export const api = {
  config: (signal?: AbortSignal) => request<PublicConfig>('GET', '/config', undefined, { signal }),
  /** The server falls back to a direct mapping after ~45 s, so 100 s only trips on a dead connection. */
  expand: (body: unknown, signal?: AbortSignal) => request<Expansion>('POST', '/expand', body, { signal, timeoutMs: 100_000 }),
  papers: () => request<{ papers: PaperListItem[] }>('GET', '/papers'),
  paper: (id: string) => request<PaperDetail>('GET', `/papers/${id}`),
  deletePaper: (id: string) => request<{ deleted: string }>('DELETE', `/papers/${id}`),
  saveSection: (id: string, key: string, content: string) =>
    request<{ content: string }>('PUT', `/papers/${id}/sections/${key}`, { content }),
  format: (id: string, mode = 'IEEE') =>
    request<{ latex: string; mode: string; warnings: string[] }>('POST', `/papers/${id}/format`, { mode }),
  check: (id: string) => request<Report>('POST', `/papers/${id}/plagiarism`, {}),
  conferences: (domain: string, refresh = false) =>
    request<{ status: string; data: Conference[]; count: number; message?: string }>('POST', '/conferences', { domain, refresh }),
};

export type DeplagDone = { originality: Originality; deplagiarization: Deplagiarization | null; report: Report; sections: Record<string, string> };
