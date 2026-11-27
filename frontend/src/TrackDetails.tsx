import { useEffect, useState } from 'react'
import { ArrowUpRight, AudioLines, BarChart3, Cpu, Clock3, FileText, ListMusic, Music2, SlidersHorizontal, Timer } from 'lucide-react'
import { apiRequest } from './api'
import { musicModelLabel } from './musicModels'
import './trackDetails.css'

type Source = { article_revision_id: string; title: string; feed_title: string; summary: string | null; url: string | null }
type NamedRevision = { id: string; name: string; sequence: number }
type TrackDetail = {
  id: string
  lyric: { id: string; title: string; body: string; sequence: number; current: boolean; available?: boolean; sources: Source[]; generation: { model_requested: string; model_returned: string | null; prompt_name: string; prompt_sequence: number } | null }
  generation: { engine: string; model: string; instruction: string; style: NamedRevision | null; preset: NamedRevision | null; full_text: boolean; steps: number; seed: number; wait_seconds: number | null; render_seconds: number | null; events: { kind: string; at: string; attempt: number }[] }
  playback: { total: number; last: string | null; days: { date: string; count: number }[] }
}
const sections = [
  { id: 'overview', label: 'Přehled', icon: AudioLines },
  { id: 'text', label: 'Text a zdroj', icon: FileText },
  { id: 'generation', label: 'Generování', icon: SlidersHorizontal },
  { id: 'playback', label: 'Přehrávání', icon: BarChart3 },
] as const
type Section = typeof sections[number]['id']
const number = new Intl.NumberFormat('cs-CZ', { maximumFractionDigits: 2 })
const dateTime = new Intl.DateTimeFormat('cs-CZ', { dateStyle: 'short', timeStyle: 'short' })
const dayLabel = new Intl.DateTimeFormat('cs-CZ', { weekday: 'short', day: 'numeric', month: 'numeric', timeZone: 'UTC' })
const events: Record<string, string> = {
  queued: 'Zařazeno ke generování', started: 'Zahájen výpočet', succeeded: 'Zvuk vytvořen',
  failed: 'Chyba', interrupted: 'Přerušeno', cancelled: 'Zrušeno', cancel_requested: 'Požádáno o zrušení',
  source_changed: 'Změnil se zdroj', vst3_recovered: 'Obnovena kopie VST3',
}

function seconds(value: number | null | undefined) {
  if (value == null) return '—'
  if (value < 60) return `${number.format(value)} s`
  const whole = Math.round(value)
  return `${Math.floor(whole / 60)} min ${whole % 60} s`
}

function safeSource(value: string | null) {
  if (!value) return null
  try {
    const url = new URL(value)
    return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password ? url.href : null
  } catch { return null }
}

export function TrackDetails({ id, duration, requested, model, onOpenLyric, onOpenModels, onOpenStyles }: {
  id: string; duration: number; requested?: number | null; model: string
  onOpenLyric: (id: string) => void; onOpenModels: (model: string) => void; onOpenStyles: () => void
}) {
  const [section, setSection] = useState<Section>('overview')
  const [detail, setDetail] = useState<TrackDetail | null>(null)
  const [error, setError] = useState(false)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    setError(false)
    void apiRequest(`/api/v1/tracks/${encodeURIComponent(id)}/detail`, {
      signal: AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]), cache: 'no-store',
    }).then(response => response.json()).then((value: TrackDetail) => {
      if (value?.id !== id || !value.lyric?.id || !Array.isArray(value.lyric.sources) ||
          !Array.isArray(value.generation?.events) || !Array.isArray(value.playback?.days)) throw new Error()
      if (!controller.signal.aborted) setDetail(value)
    }).catch(() => { if (!controller.signal.aborted) setError(true) })
    return () => controller.abort()
  }, [id, attempt])

  const generation = detail?.generation
  const lyric = detail?.lyric
  const playback = detail?.playback
  const modelName = generation?.engine === 'vst3' ? 'Úprava VST3' : musicModelLabel(model)
  const styleName = generation?.style?.name ?? (generation?.instruction ? 'Vlastní styl' : '—')
  const target = generation?.full_text ? 'Celý text' : seconds(requested)
  const longest = Math.max(duration, requested ?? 0, 1)
  const mostPlayed = Math.max(1, ...(playback?.days.map(day => day.count) ?? []))
  return <section className="track-detail" aria-label="Detail skladby">
    <nav className="track-detail-tabs" aria-label="Části detailu skladby">
      {sections.map(({ id: key, label, icon: Icon }) => <button key={key} className="track-detail-tab" type="button" aria-pressed={section === key} onClick={() => setSection(key)}><Icon size={16} aria-hidden />{label}</button>)}
    </nav>
    {!detail && (error ? <div className="track-detail-feedback" role="alert">Detail se nepodařilo načíst. <button className="song-link" type="button" onClick={() => setAttempt(value => value + 1)}>Načíst znovu</button></div> : <p className="track-detail-feedback" role="status">Načítám detail skladby…</p>)}
    {section === 'overview' && <>
      <dl className="track-metrics">
        <div><dt><Clock3 size={15} aria-hidden /> Délka skladby</dt><dd>{seconds(duration)}</dd></div>
        <div><dt><AudioLines size={15} aria-hidden /> Požadovaná délka</dt><dd>{target}</dd></div>
        <div><dt><Timer size={15} aria-hidden /> Čas generování</dt><dd>{seconds(generation?.render_seconds)}</dd></div>
      </dl>
      {detail && <div className="track-detail-links">
        <button className="track-detail-link" type="button" onClick={() => setSection('text')}><FileText size={17} aria-hidden /><span><small>Text a zdroj</small>{lyric?.title}</span><ArrowUpRight size={14} aria-hidden /></button>
        <button className="track-detail-link" type="button" onClick={() => setSection('generation')}><Cpu size={17} aria-hidden /><span><small>Hudební model</small>{modelName}</span><ArrowUpRight size={14} aria-hidden /></button>
        <button className="track-detail-link" type="button" onClick={() => setSection('generation')}><Music2 size={17} aria-hidden /><span><small>Hudební styl</small>{styleName}</span><ArrowUpRight size={14} aria-hidden /></button>
      </div>}
    </>}
    {section === 'text' && lyric && <div className="track-detail-text">
      <div className="track-detail-heading"><div><h3>{lyric.title}</h3><small>Použité znění · verze {lyric.sequence}</small></div>{lyric.available !== false && <button type="button" className="song-link" onClick={() => onOpenLyric(lyric.id)}>Otevřít text v knihovně <ArrowUpRight size={15} aria-hidden /></button>}</div>
      {lyric.available === false && <p className="track-detail-note">Text byl smazán z knihovny. Použité znění je stále u skladby.</p>}
      {!lyric.current && <p className="track-detail-note">Tato skladba vznikla ze starší verze textu.</p>}
      {lyric.generation && <p className="track-detail-note">Textový model {lyric.generation.model_returned || lyric.generation.model_requested} · {lyric.generation.prompt_name} · verze {lyric.generation.prompt_sequence}</p>}
      <p className="track-lyric-body">{lyric.body}</p>
      <h3>Zdroje zpráv</h3>
      {lyric.sources.map(source => {
        const url = safeSource(source.url)
        return <details key={source.article_revision_id} className="track-source"><summary>{source.feed_title} · {source.title}</summary>{source.summary && <p>{source.summary}</p>}{url && <a className="song-link" href={url} target="_blank" rel="noreferrer">Otevřít původní zprávu <ArrowUpRight size={15} aria-hidden /></a>}</details>
      })}
    </div>}
    {section === 'generation' && generation && <div className="track-detail-generation">
      <dl className="track-metrics track-generation-metrics">
        <div><dt>Čekání ve frontě</dt><dd>{seconds(generation.wait_seconds)}</dd></div>
        <div><dt>Výpočet posledního pokusu</dt><dd>{seconds(generation.render_seconds)}</dd></div>
        {generation.engine !== 'vst3' && <div><dt>Kroky · seed</dt><dd>{generation.steps} · {generation.seed}</dd></div>}
      </dl>
      {requested != null && <figure className="track-duration-chart" aria-label="Porovnání požadované a skutečné délky zvuku">
        <figcaption>Délka zvuku</figcaption>
        {[{ name: 'Požadovaná', value: requested }, { name: 'Skutečná', value: duration }].map(({ name, value }, index) => <div key={name}><span>{name}</span><span className="track-bar" aria-hidden><span data-actual={index === 1} style={{ width: `${value / longest * 100}%` }} /></span><strong>{number.format(value)} s</strong></div>)}
      </figure>}
      {generation.engine !== 'vst3' && <dl className="track-generation-settings">
        <div><dt><Cpu size={16} aria-hidden /> Hudební model</dt><dd>{modelName} <button type="button" className="song-link" onClick={() => onOpenModels(generation.model)}>Otevřít model <ArrowUpRight size={14} aria-hidden /></button></dd></div>
        <div><dt><Music2 size={16} aria-hidden /> Hudební styl</dt><dd>{styleName}{generation.style && ` · verze ${generation.style.sequence}`} <button type="button" className="song-link" onClick={onOpenStyles}>Hudební styly <ArrowUpRight size={14} aria-hidden /></button></dd></div>
        {generation.preset && <div><dt><SlidersHorizontal size={16} aria-hidden /> Předvolba</dt><dd>{generation.preset.name} · verze {generation.preset.sequence}</dd></div>}
      </dl>}
      {generation.instruction && <details className="track-source"><summary>Použité zadání pro hudbu</summary><p>{generation.instruction}</p></details>}
      {generation.events.length > 0 && <details className="track-source"><summary>Časová osa generování</summary><ol className="track-event-list">{generation.events.map((event, index) => <li key={index}><span>{Object.hasOwn(events, event.kind) ? events[event.kind] : event.kind}</span><time dateTime={event.at}>{dateTime.format(new Date(event.at))}</time></li>)}</ol></details>}
    </div>}
    {section === 'playback' && playback && <>
      <dl className="track-metrics track-playback-metrics">
        <div><dt><ListMusic size={15} aria-hidden /> Spuštění z playlistu</dt><dd>{playback.total.toLocaleString('cs-CZ')}</dd></div>
        <div><dt><Clock3 size={15} aria-hidden /> Naposledy spuštěno</dt><dd>{playback.last ? dateTime.format(new Date(playback.last)) : '—'}</dd></div>
      </dl>
      <figure className="track-playback-chart" aria-label="Počty spuštění skladby z playlistu po dnech">
        <figcaption>Spuštění za posledních 7 dní <small>UTC</small></figcaption>
        <div className="track-chart-days">{playback.days.map(day => <div key={day.date} className="track-chart-day"><strong>{day.count}</strong><span className="track-chart-column" aria-hidden><span style={{ height: `${day.count / mostPlayed * 100}%` }} /></span><time dateTime={day.date}>{dayLabel.format(new Date(day.date))}</time></div>)}</div>
      </figure>
    </>}
  </section>
}
