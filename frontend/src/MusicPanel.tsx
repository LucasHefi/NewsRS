import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { AudioLines, ListMusic, Music2 } from 'lucide-react'
import { apiRequest } from './api'

type Lyric = { id: string; current: { id: string; title: string; status: 'draft' | 'approved' }; source: { confirmed_current: boolean } }
type Runtime = { detected: boolean; model: string; message: string }
type Job = { id: string; title: string; status: 'queued' | 'running' | 'cancel_requested' | 'interrupted' | 'failed' | 'cancelled' | 'succeeded'; model: string; duration_seconds: number; steps: number; progress: number | null; failure_code: string | null; result_id: string | null }
type Track = { id: string; title: string; model: string; status: 'draft'; duration_seconds: number; source_title: string; article_title: string; file_present: boolean; source_current: boolean; lyric_current: boolean }
const keyName = 'newsrs-last-music-request'
const jobLabels: Record<Job['status'], string> = { queued: 'Čeká ve frontě', running: 'Generuje se', cancel_requested: 'Čeká na zastavení', interrupted: 'Přerušeno', failed: 'Chyba', cancelled: 'Zrušeno', succeeded: 'Dokončeno' }
const failures: Record<string, string> = { low_memory: 'Není dost volné paměti GPU.', worker_error: 'Hudební proces se nepodařilo dokončit.', invalid_output: 'Výstupní zvuk není platný.', source_changed: 'Text nebo zdroj se mezitím změnil.', cancel_unconfirmed: 'Zastavení nebylo potvrzeno.' }
function lastRequest(): string { try { return sessionStorage.getItem(keyName) || '' } catch { return '' } }

export function MusicPanel() {
  const [lyrics, setLyrics] = useState<Lyric[]>([])
  const [runtime, setRuntime] = useState<Runtime | null>(null)
  const [jobs, setJobs] = useState<Job[]>([])
  const [tracks, setTracks] = useState<Track[]>([])
  const [selected, setSelected] = useState('')
  const [style, setStyle] = useState('Czech language, melodic pop, clear vocal')
  const [duration, setDuration] = useState('45')
  const [steps, setSteps] = useState('32')
  const [seed, setSeed] = useState('42')
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [lastKey, setLastKey] = useState(lastRequest)
  const [jobsPage, setJobsPage] = useState(0)
  const [tracksPage, setTracksPage] = useState(0)
  const inFlight = useRef(false)
  const loadSequence = useRef(0)
  const pageSize = 20

  const load = useCallback(async (signal?: AbortSignal, quiet = false) => {
    const sequence = ++loadSequence.current
    if (!quiet) setLoading(true)
    try {
      const responses = await Promise.all([
        apiRequest('/api/v1/lyrics?limit=200', { signal }), apiRequest('/api/v1/music/runtime', { signal }),
        apiRequest(`/api/v1/music/jobs?limit=${pageSize + 1}&offset=${jobsPage * pageSize}`, { signal }),
        apiRequest(`/api/v1/tracks?limit=${pageSize + 1}&offset=${tracksPage * pageSize}`, { signal }),
      ])
      const [texts, engine, pending, library] = await Promise.all(responses.map(response => response.json())) as [Lyric[], Runtime, Job[], Track[]]
      if (!Array.isArray(texts) || !Array.isArray(pending) || !Array.isArray(library)) throw new Error('Odpověď serveru není platná.')
      if (signal?.aborted || sequence !== loadSequence.current) return
      setLyrics(texts); setRuntime(engine); setJobs(pending); setTracks(library)
      setSelected(value => texts.some(item => item.id === value && item.current.status === 'approved' && item.source.confirmed_current) ? value : '')
      if (!quiet) setError('')
    } catch (err) { if (!signal?.aborted && !quiet && sequence === loadSequence.current) setError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Data nelze načíst.') }
    finally { if (!signal?.aborted && sequence === loadSequence.current) setLoading(false) }
  }, [jobsPage, tracksPage])

  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal)
    const timer = window.setInterval(() => void load(controller.signal, true), 5000)
    return () => { controller.abort(); window.clearInterval(timer) }
  }, [load])

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (inFlight.current) return
    const lyric = lyrics.find(item => item.id === selected && item.current.status === 'approved' && item.source.confirmed_current)
    if (!lyric) return
    if (!globalThis.crypto?.randomUUID) { setError('Prohlížeč nedokáže vytvořit identifikátor požadavku.'); return }
    const key = globalThis.crypto.randomUUID(); setLastKey(key)
    try { sessionStorage.setItem(keyName, key) } catch { /* Identifikátor zůstává v tomto okně. */ }
    inFlight.current = true; setBusy(true); setError(''); setNotice('')
    try {
      const response = await apiRequest('/api/v1/music/jobs', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({
        request_key: key, lyric_document_id: lyric.id, lyric_revision_id: lyric.current.id, style,
        duration_seconds: Number(duration), steps: Number(steps), seed: Number(seed),
      }) })
      const data: { worker_started: boolean } = await response.json()
      setNotice(data.worker_started ? 'Úloha je ve frontě. Pracovní proces se spouští.' : 'Úloha je ve frontě; pracovní proces lze spustit níže.')
      setJobsPage(0); setTracksPage(0)
      await load(undefined, true)
    } catch (err) { setError(err instanceof TypeError ? 'Spojení selhalo. Stav pokusu lze ověřit níže; automaticky se neposílá znovu.' : err instanceof Error ? err.message : 'Úlohu nelze zařadit.') }
    finally { inFlight.current = false; setBusy(false) }
  }

  async function checkLast() {
    if (!lastKey || inFlight.current) return
    inFlight.current = true; setBusy(true); setError(''); setNotice('')
    try {
      const response = await apiRequest(`/api/v1/music/jobs/by-request/${encodeURIComponent(lastKey)}`)
      const job = await response.json() as Job
      setNotice(`Poslední pokus: ${jobLabels[job.status]}.`); await load(undefined, true)
    } catch (err) { setError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Stav nelze zjistit.') }
    finally { inFlight.current = false; setBusy(false) }
  }

  async function action(path: string) {
    if (inFlight.current) return
    inFlight.current = true; setBusy(true); setError(''); setNotice('')
    try { await apiRequest(path, { method: 'POST' }); await load(undefined, true) }
    catch (err) { setError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Akci nelze dokončit.') }
    finally { inFlight.current = false; setBusy(false) }
  }

  const approved = lyrics.filter(item => item.current.status === 'approved' && item.source.confirmed_current)
  return <>
    <div className="page-heading"><p className="eyebrow">TVORBA HUDBY</p><h1>Generování a skladby</h1><p>Vytvořte hudební návrh ze schváleného textu a poslechněte si výsledek.</p></div>
    <section className="panel"><div className="panel-heading"><div className="heading-icon"><Music2 size={20} aria-hidden /><h2>Nová hudební úloha</h2></div><button className="subtle-button enabled-button" type="button" disabled={busy || loading} onClick={() => void load()}>Obnovit</button></div>
      <form className="feed-form" onSubmit={event => void create(event)}>
        {loading ? <p>Ověřuji dostupnost místní instalace…</p> : runtime?.detected ? <p>Byla nalezena místní instalace YuE2 z Local Recording Studio. Přesné soubory se ověří při spuštění. Tento postup je zatím vyzkoušen na Linuxu s NVIDIA RTX 3070. Původ a licence vah nejsou ověřené; před veřejným použitím je prověřte.</p> : <p>Ověřovaná místní instalace YuE2 zatím nebyla nalezena. Další modely a jejich instalace se připravují.</p>}
        <label htmlFor="music-lyric">Schválený text</label><select id="music-lyric" required value={selected} onChange={event => setSelected(event.target.value)}><option value="">Vyberte text</option>{approved.map(item => <option key={item.id} value={item.id}>{item.current.title}</option>)}</select>
        <small>Výběr zatím prochází pouze 200 nejnovějších textů; starší texty nemusí být v nabídce.</small>
        {!approved.length && <p>Nejprve v části Texty schvalte návrh s aktuálním zdrojem.</p>}
        <label htmlFor="music-style">Hudební styl</label><input id="music-style" maxLength={500} value={style} onChange={event => setStyle(event.target.value)} />
        <label htmlFor="music-duration">Délka v sekundách</label><input id="music-duration" type="number" min={5} max={120} step={1} required value={duration} onChange={event => setDuration(event.target.value)} />
        <label htmlFor="music-steps">Počet kroků</label><input id="music-steps" type="number" min={1} max={64} step={1} required value={steps} onChange={event => setSteps(event.target.value)} />
        <label htmlFor="music-seed">Seed</label><input id="music-seed" type="number" min={0} max={2147483647} step={1} required value={seed} onChange={event => setSeed(event.target.value)} />
        <p>Proces běží odděleně a může zatížit grafickou kartu. Při ověřování souborů a generování může operace chvíli trvat. Po zavření aplikace může pracovní proces dokončit již zahájenou úlohu.</p>
        <button className="primary-button" type="submit" disabled={busy || loading || !selected || !runtime?.detected}>Zařadit generování</button>
        {busy && <p role="status">Probíhá ověření nebo ukládání…</p>}{notice && <p role="status">{notice}</p>}{error && <p className="error-message" role="alert">{error}</p>}
        {lastKey && <div><p>Identifikátor posledního pokusu: {lastKey}</p><button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void checkLast()}>Zjistit stav posledního pokusu</button></div>}
      </form>
    </section>
    <section className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><AudioLines size={20} aria-hidden /><h2>Fronta generování</h2></div>{jobs.some(job => job.status === 'queued') && <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void action('/api/v1/music/worker/start')}>Spustit čekající úlohu</button>}</div>
      <div className="article-content">{loading ? <p role="status">Načítání…</p> : !jobs.length ? <p>Na této stránce nejsou žádné úlohy.</p> : <ul className="article-list">{jobs.slice(0, pageSize).map(job => <li key={job.id}><div className="feed-row-title"><strong>{job.title}</strong><span className="tag">{jobLabels[job.status]}</span></div><p>{job.duration_seconds} s · {job.steps} kroků · {job.model}{job.status === 'running' && (job.progress === null ? ' · průběh není k dispozici' : ` · ${Math.round(job.progress * 100)} %`)}</p>{job.failure_code && <p className="error-message">{failures[job.failure_code] || 'Podrobnosti nejsou dostupné.'}</p>}{job.status === 'interrupted' && <p>Úloha se sama znovu nespustí.</p>}{(job.status === 'queued' || job.status === 'running') && <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void action(`/api/v1/music/jobs/${encodeURIComponent(job.id)}/cancel`)}>Zrušit úlohu</button>}</li>)}</ul>}<div className="article-pagination"><button className="subtle-button enabled-button" type="button" disabled={busy || loading || jobsPage === 0} onClick={() => setJobsPage(value => value - 1)}>Předchozí úlohy</button><span>Strana {jobsPage + 1}</span><button className="subtle-button enabled-button" type="button" disabled={busy || loading || jobs.length <= pageSize} onClick={() => setJobsPage(value => value + 1)}>Další úlohy</button></div></div>
    </section>
    <section className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><ListMusic size={20} aria-hidden /><h2>Knihovna skladeb</h2></div></div><div className="article-content">{loading ? <p role="status">Načítání…</p> : !tracks.length ? <p>Na této stránce nejsou žádné skladby.</p> : <ul className="article-list">{tracks.slice(0, pageSize).map(track => <li key={track.id}><div className="feed-row-title"><strong>{track.title}</strong><span className="tag">Návrh</span></div><p>{Math.round(track.duration_seconds)} s · {track.model} · {track.source_title}: {track.article_title}</p>{(!track.source_current || !track.lyric_current) && <p className="error-message">Zdroj nebo schválený text se od vytvoření skladby změnil.</p>}{track.file_present ? <audio controls preload="none" aria-label={`Přehrát skladbu ${track.title}`} src={`/api/v1/tracks/${encodeURIComponent(track.id)}/audio`} /> : <p className="error-message">Zvukový soubor není dostupný.</p>}</li>)}</ul>}<div className="article-pagination"><button className="subtle-button enabled-button" type="button" disabled={busy || loading || tracksPage === 0} onClick={() => setTracksPage(value => value - 1)}>Předchozí skladby</button><span>Strana {tracksPage + 1}</span><button className="subtle-button enabled-button" type="button" disabled={busy || loading || tracks.length <= pageSize} onClick={() => setTracksPage(value => value + 1)}>Další skladby</button></div></div></section>
    <p className="footer-note">Playlist, vysílání a schvalování nahrávek se připravují.</p>
  </>
}
