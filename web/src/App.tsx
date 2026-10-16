import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { ArrowRight, BookOpen, ChevronRight, FileText, Folder, LibraryBig, LogOut, Plus, Search, ShieldCheck, Upload, X, Pencil, Trash2, ExternalLink, Check, LoaderCircle } from 'lucide-react';
import { api, ApiError, type Library, type Paper, type User, type Page } from './api';

const message = (e: unknown) => e instanceof Error ? e.message : 'Something went wrong. Try again.';
const size = (n: number) => n < 1024 * 1024 ? `${Math.round(n / 1024)} KB` : `${(n / 1024 / 1024).toFixed(1)} MB`;

function Modal({ title, close, children }: { title: string; close: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { ref.current?.showModal(); }, []);
  return <dialog ref={ref} onCancel={close} aria-labelledby="dialog-title">
    <div className="modal-heading"><h2 id="dialog-title">{title}</h2><button className="icon-button" onClick={close} aria-label="Close dialog"><X size={20} /></button></div>
    {children}
  </dialog>;
}

function Auth({ onLogin }: { onLogin: () => void }) {
  const resetToken = window.location.hash.startsWith('#reset=') ? window.location.hash.slice(7) : '';
  const [mode, setMode] = useState<'login' | 'register' | 'forgot' | 'reset'>(resetToken ? 'reset' : 'login');
  const [error, setError] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setBusy(true); setError(''); setNote('');
    const data = new FormData(e.currentTarget);
    const email = String(data.get('email') ?? '');
    const password = String(data.get('password') ?? '');
    try {
      if (mode === 'forgot') {
        await api('/auth/forgot-password', { method: 'POST', body: JSON.stringify({ email }) });
        setNote('If this account exists, a recovery link is available in the local mailbox. Open the project terminal and run: python scripts/local_mail.py your-email@example.com');
      } else if (mode === 'reset') {
        await api('/auth/reset-password', { method: 'POST', body: JSON.stringify({ token: resetToken, password }) });
        history.replaceState(null, '', '/'); setMode('login'); setNote('Password updated. Sign in with your new password.');
      } else {
        if (mode === 'register') await api('/auth/register', { method: 'POST', body: JSON.stringify({ email, password }) });
        await api('/auth/session/login', { method: 'POST', body: new URLSearchParams({ username: email, password }) });
        onLogin();
      }
    } catch (e) { setError(message(e)); } finally { setBusy(false); }
  }
  return <main className="auth-shell">
    <section className="auth-intro"><Brand /><div><span className="eyebrow">YOUR RESEARCH, IN CONTEXT</span>
      <h1>Good research starts<br />with the evidence.</h1><p>A private home for your papers.<br />Built for the questions that come next.</p>
      <div className="intro-feature"><BookOpen size={22} /><span>Collect papers in focused libraries</span></div>
      <div className="intro-feature"><ShieldCheck size={22} /><span>Keep your sources on your computer</span></div>
    </div><span className="quiet">Research Paper Assistant · Local development edition</span></section>
    <section className="auth-form-wrap"><form className="auth-form" onSubmit={submit}>
      <span className="eyebrow">YOUR PRIVATE WORKSPACE</span>
      <h2>{mode === 'register' ? 'Create your account' : mode === 'forgot' ? 'Recover your account' : mode === 'reset' ? 'Choose a new password' : 'Welcome back'}</h2>
      <p className="muted">{mode === 'register' ? 'Make room for your next research question.' : mode === 'forgot' ? 'Recovery links expire after 30 minutes.' : 'Pick up where your reading left off.'}</p>
      {mode !== 'reset' && <label>Email address<input name="email" type="email" placeholder="you@example.com" autoComplete="email" required maxLength={320} /></label>}
      {mode !== 'forgot' && <label>Password<input name="password" type="password" autoComplete={mode === 'login' ? 'current-password' : 'new-password'} required minLength={mode === 'login' ? 1 : 12} maxLength={128} placeholder={mode === 'login' ? 'Your password' : 'At least 12 characters'} /></label>}
      {error && <p className="error" role="alert">{error}</p>}{note && <p className="notice" role="status">{note}</p>}
      <button className="primary full" disabled={busy}>{busy ? 'Please wait…' : mode === 'register' ? 'Create account' : mode === 'forgot' ? 'Request recovery link' : mode === 'reset' ? 'Update password' : 'Sign in'}<ArrowRight size={17} /></button>
      <div className="auth-links"><button type="button" className="text-button" onClick={() => { setMode(mode === 'register' ? 'login' : 'register'); setError(''); setNote(''); }}>{mode === 'register' ? 'Already have an account? Sign in' : 'New here? Create an account'}</button>
      {mode === 'login' && <button type="button" className="text-button" onClick={() => setMode('forgot')}>Forgot password?</button>}
      {(mode === 'forgot' || mode === 'reset') && <button type="button" className="text-button" onClick={() => setMode('login')}>Back to sign in</button>}</div>
      <p className="privacy-note"><ShieldCheck size={16} />Original PDFs stay on this computer. Hosted answers require a separate data notice and consent.</p>
    </form></section>
  </main>;
}

function Brand() { return <div className="brand"><span className="brand-icon"><BookOpen size={23} /></span><span>Research Paper<br /><strong>Assistant</strong></span></div>; }

type UploadRow = { id: string; file: File; status: 'uploading' | 'done' | 'failed'; detail: string };
type DialogState = { kind: 'create' | 'rename' | 'delete-library' | 'account' } | { kind: 'edit' | 'delete-paper'; paper: Paper } | null;
type Passage = { chunk_id: string; physical_page: number; start_offset: number; end_offset: number; excerpt: string; source_hash: string };
type LibraryPassage = Passage & { paper_id: string; paper_title: string; generation_id: string };
type ProcessingNotice = { version: string; external_inference_enabled: boolean; accepted: boolean; provider: string; generator_model: string; text: string };
type SemanticIndex = { state: 'not_built' | 'building' | 'ready' | 'failed'; job_id: string | null; error: string | null; model: string; dimensions: number };
type Answer = { answer_id?: string; question?: string; created_at?: string; stale?: boolean; status: 'answered' | 'abstained' | 'needs_clarification'; message: string; retrieval_mode: string; model: string | null; claims: { text: string; supporting_quote: string; citation: { physical_page: number; printed_page_label: string | null; excerpt: string } }[] };
const statusText: Record<string, string> = { uploaded: 'Waiting for processing', parsing: 'Reading PDF', indexing: 'Indexing', needs_review: 'Needs review', failed: 'Could not process', ready: 'Searchable' };

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [startupError, setStartupError] = useState('');
  const [libraries, setLibraries] = useState<Library[]>([]);
  const [selected, setSelected] = useState('');
  const [papers, setPapers] = useState<Paper[]>([]);
  const [query, setQuery] = useState('');
  const [error, setError] = useState('');
  const [note, setNote] = useState('');
  const [dialog, setDialog] = useState<DialogState>(null);
  const [modalError, setModalError] = useState('');
  const [busy, setBusy] = useState(false);
  const [paperLoading, setPaperLoading] = useState(false);
  const [uploads, setUploads] = useState<UploadRow[]>([]);
  const [detail, setDetail] = useState<Paper | null>(null);
  const [passages, setPassages] = useState<Passage[]>([]);
  const [searching, setSearching] = useState(false);
  const [libraryPassages, setLibraryPassages] = useState<LibraryPassage[]>([]);
  const [librarySearchStatus, setLibrarySearchStatus] = useState<'idle' | 'searching' | 'done'>('idle');
  const [librarySearchError, setLibrarySearchError] = useState('');
  const librarySearchSeq = useRef(0);
  const [detailError, setDetailError] = useState('');
  const [processingNotice, setProcessingNotice] = useState<ProcessingNotice | null>(null);
  const [semanticIndex, setSemanticIndex] = useState<SemanticIndex | null>(null);
  const [indexing, setIndexing] = useState(false);
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [answerHistory, setAnswerHistory] = useState<Answer[]>([]);
  const [feedbackMessage, setFeedbackMessage] = useState('');
  const [feedbackIssue, setFeedbackIssue] = useState<'unsupported' | 'wrong_citation' | 'incomplete' | 'other'>('other');
  const [asking, setAsking] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const active = libraries.find(x => x.library_id === selected);
  const uploading = uploads.some(x => x.status === 'uploading');

  async function initialize() {
    setStartupError('');
    try {
      const me = await api<User>('/me'); setUser(me);
      setProcessingNotice(await api<ProcessingNotice>('/processing-notice'));
      const page = await api<Page<Library>>('/libraries?limit=100'); setLibraries(page.items);
      setSelected(old => page.items.some(x => x.library_id === old) ? old : page.items[0]?.library_id ?? '');
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) setUser(null);
      else setStartupError(message(e));
    } finally { setLoading(false); }
  }
  useEffect(() => { void initialize(); }, []);
  useEffect(() => {
    librarySearchSeq.current += 1;
    setLibraryPassages([]); setLibrarySearchStatus('idle'); setLibrarySearchError('');
    setDetail(null); setPapers([]); setQuery(''); setUploads([]);
    if (!selected) return;
    let cancelled = false;
    setPaperLoading(true); setError('');
    api<Page<Paper>>(`/libraries/${selected}/papers?limit=100`).then(page => {
      if (!cancelled) setPapers(page.items);
    }).catch(e => { if (!cancelled) setError(message(e)); }).finally(() => { if (!cancelled) setPaperLoading(false); });
    return () => { cancelled = true; };
  }, [selected]);
  useEffect(() => {
    if (!selected || !papers.some(p => !['ready', 'failed', 'needs_review'].includes(p.status))) return;
    const timer = window.setInterval(() => {
      api<Page<Paper>>(`/libraries/${selected}/papers?limit=100`).then(page => setPapers(page.items)).catch(() => {});
    }, 3000);
    return () => window.clearInterval(timer);
  }, [selected, papers]);
  useEffect(() => {
    if (!detail || semanticIndex?.state !== 'building') return;
    const timer = window.setInterval(() => {
      api<SemanticIndex>(`/papers/${detail.paper_id}/semantic-index`).then(setSemanticIndex).catch(() => {});
    }, 3000);
    return () => window.clearInterval(timer);
  }, [detail, semanticIndex?.state]);

  async function refresh() {
    librarySearchSeq.current += 1;
    setLibraryPassages([]); setLibrarySearchStatus('idle'); setLibrarySearchError('');
    await initialize();
    if (selected) {
      const page = await api<Page<Paper>>(`/libraries/${selected}/papers?limit=100`);
      setPapers(page.items);
    }
  }
  function openDialog(value: DialogState) { setModalError(''); setDialog(value); }
  async function openPaper(paper: Paper) {
    setDetailError(''); setPassages([]); setAnswer(null); setAnswerHistory([]); setFeedbackMessage(''); setSemanticIndex(null);
    try {
      const current = await api<Paper>(`/papers/${paper.paper_id}`);
      setDetail(current);
      if (current.status === 'ready') {
        const [history, index] = await Promise.all([
          api<{ items: Answer[] }>(`/papers/${paper.paper_id}/answers?limit=20`),
          api<SemanticIndex>(`/papers/${paper.paper_id}/semantic-index`),
        ]);
        setAnswerHistory(history.items);
        setSemanticIndex(index);
      }
    }
    catch (e) { setError(message(e)); }
  }
  async function buildIndex() {
    if (!detail) return;
    setIndexing(true); setDetailError('');
    try {
      setSemanticIndex(await api<SemanticIndex>(`/papers/${detail.paper_id}/semantic-index`, { method: 'POST' }));
    } catch (e) { setDetailError(message(e)); } finally { setIndexing(false); }
  }
  async function searchPaper(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); if (!detail) return;
    const query = String(new FormData(e.currentTarget).get('query') || '').trim();
    if (!query) return;
    setSearching(true); setDetailError('');
    try {
      const data = await api<{ items: Passage[] }>(`/papers/${detail.paper_id}/passages?query=${encodeURIComponent(query)}`);
      setPassages(data.items);
      if (!data.items.length) setDetailError('No matching passages in this paper.');
    } catch (e) { setDetailError(message(e)); } finally { setSearching(false); }
  }
  async function searchLibrary(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!selected) return;
    const searchText = String(new FormData(e.currentTarget).get('query') || '').trim();
    if (!searchText) return;
    const sequence = ++librarySearchSeq.current;
    setLibraryPassages([]); setLibrarySearchError(''); setLibrarySearchStatus('searching');
    try {
      const data = await api<{ items: LibraryPassage[] }>(`/libraries/${selected}/passages?query=${encodeURIComponent(searchText)}`);
      if (librarySearchSeq.current === sequence) {
        setLibraryPassages(data.items); setLibrarySearchStatus('done');
      }
    } catch (e) {
      if (librarySearchSeq.current === sequence) {
        setLibrarySearchError(message(e)); setLibrarySearchStatus('idle');
      }
    }
  }
  async function askPaper(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); if (!detail) return;
    const question = String(new FormData(e.currentTarget).get('question') || '').trim();
    if (!question) return;
    setAsking(true); setDetailError(''); setAnswer(null);
    try {
      const result = await api<Answer>(`/papers/${detail.paper_id}/answers`, { method: 'POST', body: JSON.stringify({ question }) });
      setAnswer(result); setFeedbackMessage('');
      if (result.answer_id) {
        const history = await api<{ items: Answer[] }>(`/papers/${detail.paper_id}/answers?limit=20`);
        setAnswerHistory(history.items);
      }
    } catch (e) { setDetailError(message(e)); } finally { setAsking(false); }
  }
  async function rateAnswer(verdict: 'helpful' | 'not_helpful') {
    if (!answer?.answer_id) return;
    try {
      await api(`/answers/${answer.answer_id}/feedback`, { method: 'POST', body: JSON.stringify({ verdict, issue: verdict === 'not_helpful' ? feedbackIssue : null }) });
      setFeedbackMessage('Feedback saved. Thank you.');
    } catch (e) { setDetailError(message(e)); }
  }
  async function uploadOne(row: UploadRow, libraryId: string) {
    setUploads(old => old.map(x => x.id === row.id ? { ...x, status: 'uploading', detail: 'Uploading…' } : x));
    const body = new FormData(); body.append('file', row.file);
    try {
      const result = await api<{ duplicate: boolean }>(`/libraries/${libraryId}/papers`, { method: 'POST', headers: { 'Idempotency-Key': row.id }, body });
      setUploads(old => old.map(x => x.id === row.id ? { ...x, status: 'done', detail: result.duplicate ? 'Already in this library' : 'Uploaded · waiting for processing' } : x));
    } catch (e) { setUploads(old => old.map(x => x.id === row.id ? { ...x, status: 'failed', detail: message(e) } : x)); }
  }
  async function addFiles(files: FileList | null) {
    if (!files || !selected) return;
    const rows: UploadRow[] = Array.from(files).map(file => ({ id: crypto.randomUUID(), file, status: 'uploading', detail: 'Waiting to upload…' }));
    setUploads(old => [...old, ...rows]); setError('');
    for (const row of rows) await uploadOne(row, selected);
    try { await refresh(); } catch (e) { setError(message(e)); }
    if (fileInput.current) fileInput.current.value = '';
  }
  async function submitDialog(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); if (!dialog) return;
    const data = new FormData(e.currentTarget);
    setBusy(true); setModalError('');
    try {
      if (dialog.kind === 'create') {
        const row = await api<Library>('/libraries', { method: 'POST', body: JSON.stringify({ name: data.get('name') }) });
        await initialize(); setSelected(row.library_id); setNote('Library created.');
      } else if (dialog.kind === 'rename') {
        await api(`/libraries/${selected}`, { method: 'PATCH', body: JSON.stringify({ name: data.get('name') }) });
        await initialize(); setNote('Library renamed.');
      } else if (dialog.kind === 'delete-library') {
        await api(`/libraries/${selected}`, { method: 'DELETE', body: JSON.stringify({ confirm: true }) });
        setSelected(''); await initialize(); setNote('Library deleted.');
      } else if (dialog.kind === 'delete-paper') {
        await api(`/papers/${dialog.paper.paper_id}`, { method: 'DELETE' }); setDetail(null); await refresh(); setNote('Paper deleted.');
      } else if (dialog.kind === 'edit') {
        const updated = await api<Paper>(`/papers/${dialog.paper.paper_id}`, { method: 'PATCH', body: JSON.stringify({ title: data.get('title'), authors: String(data.get('authors')).split(';').map(s => s.trim()).filter(Boolean), year: data.get('year') ? Number(data.get('year')) : null, doi: data.get('doi') || null }) });
        setDetail(updated); await refresh(); setNote('Paper details updated.');
      } else if (dialog.kind === 'account') {
        await api('/account', { method: 'DELETE', body: JSON.stringify({ confirm: true, password: data.get('password') }) });
        setUser(null); setLibraries([]); setSelected(''); setNote('');
      }
      setDialog(null);
    } catch (e) { setModalError(message(e)); } finally { setBusy(false); }
  }
  if (loading) return <main className="loading-screen" role="status"><LoaderCircle className="spin" /> Opening your workspace…</main>;
  if (startupError) return <main className="loading-screen"><p role="alert">{startupError}</p><button className="primary" onClick={() => void initialize()}>Try again</button></main>;
  if (!user) return <Auth onLogin={() => void initialize()} />;
  const visible = papers.filter(p => `${p.title} ${p.authors.join(' ')} ${p.filename}`.toLowerCase().includes(query.toLowerCase()));

  return <div className="workspace">
    <a className="skip-link" href="#main">Skip to library</a>
    <aside className="sidebar"><Brand /><div className="sidebar-label">WORKSPACE</div>
      <div className="nav-heading"><LibraryBig size={18} /><span>My libraries</span><span className="count">{libraries.length}</span></div>
      <nav aria-label="Libraries">{libraries.map(lib => <button disabled={uploading} key={lib.library_id} className={`library-nav ${lib.library_id === selected ? 'active' : ''}`} onClick={() => { setSelected(lib.library_id); setNote(''); }}><Folder size={17} /><span>{lib.name}</span>{lib.library_id === selected && <ChevronRight size={15} />}</button>)}</nav>
      <button className="add-library" disabled={uploading || user.quotas.libraries >= user.quotas.max_libraries} onClick={() => openDialog({ kind: 'create' })}><Plus size={17} /> New library</button>
      <div className="sidebar-bottom"><div className="storage-caption"><span>Library storage</span><span>{size(user.quotas.storage_bytes)} / 2 GB</span></div><progress value={user.quotas.storage_bytes} max={user.quotas.max_storage_bytes} aria-label="Storage used" /><p className="quiet">{user.quotas.papers} of {user.quotas.max_papers} papers · {user.quotas.libraries} of {user.quotas.max_libraries} libraries</p>
        <div className="profile"><span className="avatar">{user.email[0].toUpperCase()}</span><div><strong>Personal workspace</strong><span title={user.email}>{user.email}</span></div><button className="icon-button" aria-label="Sign out" disabled={uploading} onClick={async () => { try { await api('/auth/session/logout', { method: 'POST' }); setUser(null); setSelected(''); } catch (e) { setError(message(e)); } }}><LogOut size={17} /></button></div>
        <button className="text-button account-delete" onClick={() => openDialog({ kind: 'account' })} disabled={uploading}>Delete account</button>
      </div>
    </aside>
    <div className="workspace-body"><header className="topbar"><div>Workspace <ChevronRight size={14} /> <strong>{active?.name ?? 'My libraries'}</strong></div><span className="local-tag"><span /> Local workspace</span></header>
      <main id="main"><div className="page-heading"><div><span className="eyebrow">YOUR RESEARCH LIBRARY</span><h1>{active?.name ?? 'Make space for discovery.'}</h1><p className="muted">{active ? 'Keep your papers together. Keep their context intact.' : 'Create a library to collect papers around a question, course, or idea.'}</p></div>
        {active && <button className="primary" disabled={uploading} onClick={() => fileInput.current?.click()}><Upload size={17} /> Add papers</button>}
      </div>
      <input ref={fileInput} type="file" accept="application/pdf,.pdf" multiple hidden onChange={e => void addFiles(e.target.files)} />
      <div className="privacy-strip"><ShieldCheck size={18} /><p><strong>Your original PDFs stay here.</strong> {processingNotice?.external_inference_enabled ? 'Hosted answers can use selected excerpts after you accept the data notice.' : 'No external AI provider is connected. Add an API key to enable hosted answers.'}</p></div>
      {error && <div className="error" role="alert">{error}</div>}{note && <div className="success" role="status">{note}</div>}
      {uploads.length > 0 && <section className="upload-results" aria-label="Upload results" aria-live="polite">{uploads.map(row => <div key={row.id} className={`upload-row ${row.status}`}>
        {row.status === 'done' ? <Check size={17} /> : row.status === 'uploading' ? <LoaderCircle className="spin" size={17} /> : <X size={17} />}<span><strong>{row.file.name}</strong><small>{row.detail}</small></span>
        {row.status === 'failed' && <button className="text-button" disabled={uploading} onClick={async () => { await uploadOne(row, selected); try { await refresh(); } catch (e) { setError(message(e)); } }}>Retry</button>}
      </div>)}</section>}
      {!active ? <section className="empty-state first-library"><div className="empty-icon"><LibraryBig size={36} strokeWidth={1.4} /></div><span className="eyebrow">A HOME FOR YOUR SOURCES</span><h2>Every good question starts somewhere.</h2><p>Organize a topic into a private library,<br />then add the papers you want to explore.</p><button className="primary" onClick={() => openDialog({ kind: 'create' })}><Plus size={17} /> Create your first library</button><span className="quiet">Up to 5 libraries · 100 papers in your workspace</span></section>
        : <section className="paper-section"><div className="paper-toolbar"><h2>Papers <span className="count">{papers.length}</span></h2><div className="toolbar-actions"><label className="search"><Search size={17} /><input aria-label="Search papers" value={query} onChange={e => setQuery(e.target.value)} placeholder="Search this library" /></label><button className="icon-button" aria-label="Rename library" disabled={uploading} onClick={() => openDialog({ kind: 'rename' })}><Pencil size={16} /></button><button className="icon-button" aria-label="Delete library" disabled={uploading} onClick={() => openDialog({ kind: 'delete-library' })}><Trash2 size={16} /></button></div></div>
        {paperLoading ? <div className="empty-state" role="status"><LoaderCircle className="spin" /> Loading papers…</div> : !papers.length ? <div className="empty-state"><div className="empty-icon"><FileText size={34} strokeWidth={1.4} /></div><h2>Your next idea belongs here.</h2><p>Add research papers to start building this library.<br />Choose one PDF or upload a whole reading list.</p><button className="secondary" disabled={uploading} onClick={() => fileInput.current?.click()}><Plus size={17} /> Choose PDF files</button><span className="quiet">PDF only · Up to 25 MB and 100 pages per file</span></div>
        : !visible.length ? <div className="empty-state"><Search size={28} /><h2>No papers match “{query}”</h2><button className="text-button" onClick={() => setQuery('')}>Clear search</button></div>
        : <div className="paper-list"><div className="table-labels"><span>PAPER</span><span>STATUS</span><span>ADDED</span><span /></div>{visible.map(paper => <article className="paper-row" key={paper.paper_id}><button className="paper-name" onClick={() => void openPaper(paper)}><span className="pdf-icon"><FileText size={22} /></span><span><strong>{paper.title}</strong><small>{paper.authors.length ? `${paper.authors.join(', ')} · ` : ''}{paper.page_count} pages · {size(paper.size_bytes)}</small></span></button><span className={`status-tag status-${paper.status}`}>{statusText[paper.status] ?? paper.status}</span><time dateTime={paper.created_at}>{new Date(paper.created_at).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}</time><button className="icon-button" aria-label={`Open details for ${paper.title}`} onClick={() => void openPaper(paper)}><ChevronRight size={18} /></button></article>)}</div>}
        {papers.some(p => p.status === 'ready') && <div className="library-passage-search"><h3>Search passages across this library</h3><p className="muted">Keyword search stays on this computer. Results link to the original PDF page.</p><form onSubmit={e => void searchLibrary(e)} className="passage-form"><input name="query" aria-label="Search library passages" required maxLength={200} placeholder="Find a method, result, or limitation" /><button className="secondary" disabled={librarySearchStatus === 'searching'}>{librarySearchStatus === 'searching' ? 'Searching…' : 'Search passages'}</button></form>{librarySearchError && <p className="error" role="alert">{librarySearchError}</p>}{librarySearchStatus === 'done' && !libraryPassages.length && <p className="muted" role="status">No matching passages in ready papers.</p>}{libraryPassages.length > 0 && <div aria-live="polite">{libraryPassages.map(item => <article className="passage" key={item.chunk_id}><div><span>{item.paper_title} · Physical page {item.physical_page}</span><a href={`/api/v1/papers/${item.paper_id}/file#page=${item.physical_page}`} target="_blank" rel="noreferrer">Open PDF page <ExternalLink size={13} /></a></div><p>{item.excerpt}</p></article>)}</div>}</div>}
        </section>}
      <footer className="workspace-footer"><span>Built around your sources.</span><span><ShieldCheck size={14} /> Private by default</span></footer>
      </main>
    </div>
    {detail && !dialog && <Modal title="Paper details" close={() => setDetail(null)}><div className="paper-detail"><div className="pdf-icon"><FileText size={25} /></div><h3>{detail.title}</h3><dl><dt>Authors</dt><dd>{detail.authors.join(', ') || 'Not provided'}</dd><dt>Year</dt><dd>{detail.year || 'Not provided'}</dd><dt>DOI</dt><dd>{detail.doi || 'Not provided'}</dd><dt>Original file</dt><dd>{detail.filename}</dd><dt>Length</dt><dd>{detail.page_count} pages · {size(detail.size_bytes)}</dd><dt>Status</dt><dd>{statusText[detail.status] ?? detail.status}</dd></dl>
      {detail.warnings.length > 0 && <p className="notice">Low text extraction on {detail.warnings.length} page{detail.warnings.length === 1 ? '' : 's'}: {detail.warnings.map(w => w.physical_page).join(', ')}. Tables and complex layouts may be unreliable.</p>}
      {detail.status === 'needs_review' && <div className="review-action"><p>Some pages have little readable text. Review the original PDF before making the extracted passages searchable.</p><button className="secondary" onClick={async () => { try { await api(`/papers/${detail.paper_id}/acknowledge`, { method: 'POST', body: JSON.stringify({ warning_version: detail.warning_version }) }); setDetail(null); await refresh(); setNote('Processing resumed.'); } catch (e) { setDetailError(message(e)); } }}>Acknowledge and continue</button></div>}
      {detail.status === 'failed' && <div className="review-action"><p>Processing failed: {detail.job_error === 'OCR_REQUIRED' ? 'This PDF appears to contain only scanned pages. OCR is not available yet.' : detail.job_error ?? 'Please try again.'}</p>{detail.job_error !== 'OCR_REQUIRED' && detail.latest_job_id && <button className="secondary" onClick={async () => { try { await api(`/papers/${detail.paper_id}/retry`, { method: 'POST', body: JSON.stringify({ failed_job_id: detail.latest_job_id }) }); setDetail(null); await refresh(); setNote('Processing restarted.'); } catch (e) { setDetailError(message(e)); } }}>Retry processing</button>}</div>}
      {detail.status === 'ready' && <>
        <div className="passage-search"><h4>Search extracted passages</h4><p className="muted">Find text in this paper and open its original page.</p><form onSubmit={e => void searchPaper(e)} className="passage-form"><input name="query" aria-label="Search passage text" required maxLength={200} placeholder="Search for a method, result, or limitation" /><button className="secondary" disabled={searching}>{searching ? 'Searching…' : 'Search'}</button></form>{passages.map(item => <article className="passage" key={item.chunk_id}><div><span>Physical page {item.physical_page}</span><a href={`/api/v1/papers/${detail.paper_id}/file#page=${item.physical_page}`} target="_blank" rel="noreferrer">Open PDF page <ExternalLink size={13} /></a></div><p>{item.excerpt}</p></article>)}</div>
        <div className="passage-search"><h4>Ask this paper</h4><p className="muted">Answers use hybrid retrieval when this paper's semantic index is ready; otherwise they use keyword search. Check the linked PDF page for each claim.</p>
          {!processingNotice?.external_inference_enabled ? <p className="notice">Hosted answers are not configured yet. See the project README for API key setup.</p>
            : !processingNotice.accepted ? <div className="notice"><p>{processingNotice.text}</p><button className="secondary" onClick={async () => { try { await api('/processing-notice/accept', { method: 'POST', body: JSON.stringify({ version: processingNotice.version }) }); setProcessingNotice({ ...processingNotice, accepted: true }); } catch (e) { setDetailError(message(e)); } }}>Accept and enable questions</button></div>
              : <><div className="review-action"><p>{semanticIndex?.state === 'ready' ? 'Semantic index ready. Questions now use hybrid retrieval.' : semanticIndex?.state === 'building' ? 'Building the semantic index. Keyword answers remain available.' : semanticIndex?.error === 'PROVIDER_LIMIT_REACHED' ? 'Gemini quota or rate limit reached. Check your project limits before retrying; keyword answers remain available.' : semanticIndex?.state === 'failed' ? 'Semantic indexing failed. You can retry; keyword answers remain available.' : 'Build a semantic index for this paper to improve passage retrieval. This sends its extracted passages to Google Gemini.'}</p>{semanticIndex?.state !== 'ready' && semanticIndex?.state !== 'building' && <button className="secondary" disabled={indexing} onClick={() => void buildIndex()}>{indexing ? 'Starting…' : semanticIndex?.state === 'failed' ? 'Retry semantic index' : 'Build semantic index'}</button>}</div><form onSubmit={e => void askPaper(e)} className="passage-form"><input name="question" aria-label="Question for this paper" required minLength={3} maxLength={500} placeholder="What does the paper say about…?" /><button className="secondary" disabled={asking}>{asking ? 'Answering…' : 'Ask'}</button></form></>}
          {answer && <div className="answer-result" role="status">{answer.stale && <p className="notice">This saved answer uses an older extraction. Ask again for current citations.</p>}{answer.status === 'answered' ? answer.claims.map((claim, index) => <article className="passage" key={index}><p>{claim.text}</p><div><span>Evidence: “{claim.supporting_quote}”</span>{!answer.stale && <a href={`/api/v1/papers/${detail.paper_id}/file#page=${claim.citation.physical_page}`} target="_blank" rel="noreferrer">Page {claim.citation.physical_page} <ExternalLink size={13} /></a>}</div></article>) : <p className="notice">{answer.message}</p>}<p className="quiet">{answer.retrieval_mode.replace('_', ' ')} · {answer.model ?? 'No model call'}</p>{answer.answer_id && <><label className="feedback-category">If it needs work, choose why<select aria-label="Issue category" value={feedbackIssue} onChange={e => setFeedbackIssue(e.target.value as typeof feedbackIssue)}><option value="other">Other issue</option><option value="unsupported">Claim not supported</option><option value="wrong_citation">Wrong citation</option><option value="incomplete">Incomplete answer</option></select></label><div className="dialog-actions"><button className="text-button" onClick={() => void rateAnswer('helpful')}>Helpful</button><button className="text-button" onClick={() => void rateAnswer('not_helpful')}>Needs work</button>{answer.status === 'answered' && !answer.stale && <a className="text-button" href={`/api/v1/answers/${answer.answer_id}/export`} download={`answer-${answer.answer_id}.md`}>Export Markdown</a>}</div></>}{feedbackMessage && <p className="success">{feedbackMessage}</p>}</div>}
          {answerHistory.length > 0 && <div className="answer-history"><h4>Recent questions</h4>{answerHistory.map(saved => <button className="text-button" key={saved.answer_id} onClick={() => { setAnswer(saved); setFeedbackMessage(''); }}>{saved.question} · {saved.created_at ? new Date(saved.created_at).toLocaleDateString() : ''}</button>)}</div>}
        </div>
      </>}
      {detailError && <p className="error" role="alert">{detailError}</p>}
      <a className="primary" href={`/api/v1/papers/${detail.paper_id}/file`} target="_blank" rel="noreferrer">Open original PDF <ExternalLink size={16} /></a><div className="dialog-actions"><button className="secondary" onClick={() => openDialog({ kind: 'edit', paper: detail })}><Pencil size={15} /> Edit details</button><button className="danger-text" onClick={() => openDialog({ kind: 'delete-paper', paper: detail })}><Trash2 size={15} /> Delete paper</button></div></div></Modal>}
    {dialog && <Modal close={() => { if (!busy) setDialog(null); }} title={dialog.kind === 'create' ? 'Create a library' : dialog.kind === 'rename' ? 'Rename library' : dialog.kind === 'edit' ? 'Edit paper details' : dialog.kind === 'account' ? 'Delete your account?' : dialog.kind === 'delete-paper' ? 'Delete this paper?' : 'Delete this library?'}>
      <form onSubmit={submitDialog}>
        {(dialog.kind === 'create' || dialog.kind === 'rename') && <><p className="muted">Give this collection a name that makes sense to you.</p><label>Library name<input autoFocus name="name" required maxLength={120} defaultValue={dialog.kind === 'rename' ? active?.name : ''} placeholder="e.g. Retrieval-augmented generation" /></label></>}
        {dialog.kind === 'edit' && <><label>Title<input autoFocus name="title" required maxLength={500} defaultValue={dialog.paper.title} /></label><label>Authors <span className="muted">(separate with semicolons)</span><input name="authors" defaultValue={dialog.paper.authors.join('; ')} /></label><div className="form-grid"><label>Year<input name="year" type="number" min={1000} max={9999} defaultValue={dialog.paper.year ?? ''} /></label><label>DOI<input name="doi" maxLength={255} defaultValue={dialog.paper.doi ?? ''} /></label></div><p className="muted">These details do not change the original PDF.</p></>}
        {dialog.kind === 'delete-library' && <p>“{active?.name}” and its papers will become unavailable immediately. Stored files will be removed. This cannot be undone.</p>}
        {dialog.kind === 'delete-paper' && <p>“{dialog.paper.title}” will become unavailable immediately and its stored file will be removed. This cannot be undone.</p>}
        {dialog.kind === 'account' && <><p>This removes your libraries and papers and signs you out. This cannot be undone.</p><label>Confirm your password<input autoFocus type="password" name="password" required autoComplete="current-password" /></label></>}
        {modalError && <p className="error" role="alert">{modalError}</p>}
        <div className="dialog-actions"><button type="button" className="secondary" disabled={busy} onClick={() => setDialog(null)}>Cancel</button><button disabled={busy} className={['delete-library', 'delete-paper', 'account'].includes(dialog.kind) ? 'danger' : 'primary'}>{busy ? 'Saving…' : dialog.kind === 'create' ? 'Create library' : ['rename', 'edit'].includes(dialog.kind) ? 'Save changes' : 'Confirm deletion'}</button></div>
      </form>
    </Modal>}
  </div>;
}
