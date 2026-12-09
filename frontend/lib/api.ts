import { guestId } from './guest';
import { supabase } from './supabase';
import type {
  Conference, Deplagiarization, Expansion, FormattingMode, IdeaCheck, JournalResult, Originality, PaperDetail, PaperListItem,
  PublicConfig, Report,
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

async function request<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method,
      headers: await headers(body !== undefined),
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal,
    });
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e;
    throw new ApiError(0, 'The research engine is unreachable. It may be waking up; try again in a moment.');
  }
  const text = await res.text();
  let data: unknown = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!res.ok) {
    const d = (data || {}) as { message?: string; error?: string };
    throw new ApiError(res.status, d.message || d.error || `Request failed (${res.status})`, d.error);
  }
  return data as T;
}

/** Fetch a binary resource with the auth headers (an <iframe src> could not send them). */
async function blob(path: string, signal?: AbortSignal): Promise<{ blob: Blob; headers: Headers }> {
  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, { headers: await headers(false), signal });
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e;
    throw new ApiError(0, 'The research engine is unreachable. It may be waking up; try again in a moment.');
  }
  if (!res.ok) {
    let message = `Request failed (${res.status})`, code: string | undefined;
    try { const d = await res.json(); message = d.message || d.error || message; code = d.error; } catch { /* not json */ }
    throw new ApiError(res.status, message, code);
  }
  return { blob: await res.blob(), headers: res.headers };
}

export type TypesetReport = { pages: number; warnings: string[] };

export type StreamEvent = { event: string; data: any };

/**
 * POST that answers with Server-Sent Events (EventSource cannot POST or send
 * headers). Calls onEvent for every event; resolves when the stream ends.
 */
export async function stream(path: string, body: unknown, onEvent: (e: StreamEvent) => void, signal?: AbortSignal) {
  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method: 'POST', headers: await headers(true), body: JSON.stringify(body ?? {}), signal,
    });
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e;
    throw new ApiError(0, 'The research engine is unreachable. It may be waking up; try again in a moment.');
  }
  if (!res.ok || !res.body) {
    let message = `Request failed (${res.status})`;
    try { const d = await res.json(); message = d.message || d.error || message; } catch { /* not json */ }
    throw new ApiError(res.status, message);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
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
}

export const api = {
  config: (signal?: AbortSignal) => request<PublicConfig>('GET', '/config', undefined, signal),
  expand: (body: unknown) => request<Expansion>('POST', '/expand', body),
  papers: () => request<{ papers: PaperListItem[] }>('GET', '/papers'),
  paper: (id: string) => request<PaperDetail>('GET', `/papers/${id}`),
  deletePaper: (id: string) => request<{ deleted: string }>('DELETE', `/papers/${id}`),
  saveSection: (id: string, key: string, content: string) =>
    request<{ content: string }>('PUT', `/papers/${id}/sections/${key}`, { content }),
  format: (id: string, mode: FormattingMode = 'IEEE') =>
    request<{ latex: string; mode: string; warnings: string[] }>('POST', `/papers/${id}/format`, { mode }),
  setFormat: (id: string, mode: FormattingMode) =>
    request<{ paper_id: string; formatting_mode: FormattingMode }>('PATCH', `/papers/${id}`, { formatting_mode: mode }),
  /** The typeset PDF (IEEE or Springer LNCS), rendered on the server. */
  pdf: async (id: string, mode: FormattingMode, signal?: AbortSignal) => {
    const { blob: b, headers: h } = await blob(`/papers/${id}/pdf?mode=${mode}`, signal);
    let report: TypesetReport | null = null;
    try { report = JSON.parse(h.get('X-Typeset-Report') || 'null'); } catch { /* header missing */ }
    return { blob: b, report };
  },
  check: (id: string) => request<Report>('POST', `/papers/${id}/plagiarism`, {}),
  conferences: (domain: string, refresh = false) =>
    request<{ status: string; data: Conference[]; count: number; message?: string }>('POST', '/conferences', { domain, refresh }),
  journals: (domain: string, refresh = false) => request<JournalResult>('POST', '/journals', { domain, refresh }),
  ideaCheck: (body: { title: string; description: string; domain?: string }) =>
    request<IdeaCheck>('POST', '/api/recommendations/analyze', body),
};

/** Opens a WikiCFP call's own website (the server looks up the organisers' link, else WikiCFP). */
export const wikicfpLink = (eventId: string | number) => `${API_BASE}/go/wikicfp/${eventId}`;

export type DeplagDone = { originality: Originality; deplagiarization: Deplagiarization | null; report: Report; sections: Record<string, string> };
