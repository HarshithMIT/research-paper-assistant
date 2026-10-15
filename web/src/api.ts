export class ApiError extends Error {
  constructor(message: string, public status: number, public code: string) { super(message); }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData) && !(init.body instanceof URLSearchParams)) {
    headers.set('Content-Type', 'application/json');
  }
  if (init.method && !['GET', 'HEAD'].includes(init.method)) {
    const csrfResponse = await fetch('/api/v1/auth/csrf', { credentials: 'same-origin' });
    if (!csrfResponse.ok) throw new Error('Cannot connect. Please try again.');
    const csrf = await csrfResponse.json();
    headers.set('X-CSRF-Token', csrf.csrf_token);
  }
  const response = await fetch(`/api/v1${path}`, { ...init, headers, credentials: 'same-origin' });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new ApiError(data.error?.message ?? 'The request failed. Please try again.', response.status, data.error?.code ?? 'UNKNOWN');
  }
  if (response.status === 204) return undefined as T;
  return response.json();
}

export type Library = { library_id: string; name: string; created_at: string };
export type Paper = { paper_id: string; library_id: string; title: string; filename: string; authors: string[]; year: number | null; doi: string | null; status: string; page_count: number; size_bytes: number; created_at: string; warnings: { code: string; physical_page: number }[]; warning_version: string | null; active_generation_id: string | null; latest_job_id?: string | null; job_error?: string | null };
export type User = { id: string; email: string; quotas: { libraries: number; max_libraries: number; papers: number; max_papers: number; storage_bytes: number; max_storage_bytes: number } };
export type Page<T> = { items: T[]; next_cursor: string | null };
