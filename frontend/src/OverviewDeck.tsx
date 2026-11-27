import { Cover } from './Cover'
import { useEffect, useRef, useState } from 'react'
import { ChartNoAxesColumnIncreasing, FileText, Headphones, Square, X } from 'lucide-react'
import { OverviewLyric, OverviewPlaylist } from './OverviewStatus'
import { OverviewTransport, formatTime, type PlaylistPlayer } from './PlaylistPlayback'
import { entryNeedsReview, type Entry } from './playlistValidation'
import { useStreamAudioStatus } from './useStreamAudioStatus'
import type { OutputStatus } from './LinuxAudioOutput'
import { UpdatedValue } from './UpdatedValue'

const outputPath = '/api/v1/linux-audio-output'
type Monitor = { state: string; enabled: boolean; selected: string | null; volume: number; message?: string }
type Preview = { phase: string; entry_id?: string; position: number; duration: number | null; volume?: number; message?: string }

function MonitorRange({ label, value, maximum, disabled, commit }: {
  label: string; value: number; maximum: number; disabled: boolean; commit: (value: number) => void
}) {
  const [draft, setDraft] = useState<number | null>(null)
  function apply() {
    if (draft !== null) { commit(draft); setDraft(null) }
  }
  return <label>{label}<input type="range" min={0} max={maximum} step={1} disabled={disabled}
    value={Math.min(maximum, draft ?? value)} onChange={event => setDraft(Number(event.target.value))}
    onPointerUp={apply} onKeyUp={apply} onBlur={apply} onPointerCancel={() => setDraft(null)}/></label>
}

function Statistics({ entry }: { entry: Entry }) {
  const { data, readFailed } = useStreamAudioStatus<{ id: string; playback: { total: number; last: string | null } }>(
    '/api/v1/tracks/' + entry.artifact_id + '/detail', 5000)
  const summary = !readFailed && data?.id === entry.artifact_id ? data.playback : null
  return <div className="deck-stats"><ChartNoAxesColumnIncreasing size={23} aria-hidden/><div>
    <strong>{summary ? <><UpdatedValue value={summary.total}/> přehrání</> : 'Přehrání nezjištěno'}</strong>
    {summary?.last && <small>Naposledy {new Date(summary.last).toLocaleString()}</small>}
  </div></div>
}

function LyricDrawer({ entry, close }: { entry: Entry; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const closing = useRef(false)
  const timeout = useRef<number | null>(null)
  const [isClosing, setClosing] = useState(false)
  useEffect(() => { const element = dialog.current; element?.showModal(); return () => element?.close() }, [])
  useEffect(() => () => { if (timeout.current !== null) window.clearTimeout(timeout.current) }, [])
  function finish() {
    if (timeout.current !== null) { window.clearTimeout(timeout.current); timeout.current = null }
    // Leave the top layer before the parent restores focus to the trigger.
    if (dialog.current?.open) dialog.current.close()
    close()
  }
  function requestClose() {
    if (closing.current) return
    closing.current = true
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) { finish(); return }
    setClosing(true)
    // Fallback also closes the dialog when animations are interrupted or disabled.
    timeout.current = window.setTimeout(finish, 220)
  }
  return <dialog className={`deck-drawer${isClosing ? ' deck-drawer-closing' : ''}`} ref={dialog} onCancel={event => { event.preventDefault(); requestClose() }}
    onAnimationEnd={event => { if (event.target === event.currentTarget && event.animationName === 'newsrs-queue-exit' && closing.current) finish() }} aria-labelledby="deck-lyric-heading">
    <div className="deck-drawer-heading"><h2 id="deck-lyric-heading">Text skladby</h2><button autoFocus type="button" aria-label="Zavřít text skladby" onClick={requestClose}><X/></button></div>
    <h3>{entry.title}</h3><OverviewLyric entryId={entry.id} artifactId={entry.artifact_id}/>
  </dialog>
}

export function OverviewDeck({ player, openOutput }: { player: PlaylistPlayer; openOutput: () => void }) {
  const [firstEntry, setFirstEntry] = useState<Entry | null>(null)
  const [lyric, setLyric] = useState<Entry | null>(null)
  const trigger = useRef<HTMLButtonElement | null>(null)
  const output = useStreamAudioStatus<OutputStatus>(outputPath, 2500)
  const monitor = useStreamAudioStatus<Monitor>(outputPath + '/monitor', 1500)
  const preview = useStreamAudioStatus<Preview>(outputPath + '/preview', 700)
  const devices = output.data?.state === 'ready' ? output.data : null
  const selected = monitor.data?.selected
  const available = !!(devices?.selected && selected && devices.selected !== selected && !output.readFailed &&
    !monitor.readFailed && devices.devices.some(device => device.kind === 'physical' && device.id === selected) &&
    (!devices.playback.locked || devices.playback.native?.device === devices.selected))
  const active = ['starting','playing'].includes(preview.data?.phase ?? '') ? preview.data : null
  const current = player.current
  const displayed = current ?? firstEntry
  function textButton(entry: Entry, showLabel = false) {
    return <button type="button" title="Text skladby" aria-label={'Text skladby ' + entry.title} aria-haspopup="dialog"
      onClick={event => { trigger.current = event.currentTarget; setLyric(entry) }}><FileText size={18}/>{showLabel && 'Text skladby'}</button>
  }
  function queueEntry(entry: Entry, fresh: boolean) {
    const playing = active?.entry_id === entry.id
    const label = (playing ? 'Zastavit odposlech ' : 'Odposlechnout ') + entry.title
    return <><div className="deck-row">
      <Cover entry={entry} small/>
      <div className="deck-song"><button type="button" className="deck-song-title" title={'Přehrát od skladby ' + entry.title}
        aria-label={'Přehrát od skladby ' + entry.title} disabled={!fresh || entryNeedsReview(entry) || player.phase === 'starting'}
        onClick={() => player.startFrom(entry.id)}>{entry.title}</button><small>{[entry.source_title, entry.style_name].filter(Boolean).join(' · ')}</small></div>
      <div className="deck-row-actions"><button type="button" aria-label={label} title={label} aria-pressed={playing} disabled={preview.pending || (!playing && (!available || !fresh || entryNeedsReview(entry)))}
        onClick={() => void preview.change(playing ? '/stop' : '/start', 'POST', playing ? undefined : { entry_id: entry.id })}>{playing ? <Square size={16}/> : <Headphones size={18}/>}</button>{textButton(entry)}</div>
      <time>{entry.duration_seconds > 0 ? formatTime(entry.duration_seconds) : '—'}</time>
    </div>{entryNeedsReview(entry) && <small>Vyžaduje kontrolu</small>}</>
  }
  return <div className="overview-layout deck-layout">
    <section className="panel deck-now"><h2>Právě hraje</h2><Cover entry={displayed}/>
      <div className="deck-title"><div><h3>{displayed?.title || 'Přehrávání je zastavené'}</h3>
        {displayed && <small>{[displayed.source_title, displayed.style_name].filter(Boolean).join(' · ')}
          {!current && player.phase === 'idle' && <span role="status"> · Zastaveno, první ve frontě</span>}</small>}</div>{displayed && textButton(displayed, true)}</div>
      {(player.phase === 'starting' || player.buffering || player.phase === 'paused') && <small role="status">{player.phase === 'paused' ? 'Pozastaveno' : 'Načítám skladbu…'}</small>}
      <OverviewTransport player={player} listedDuration={displayed?.duration_seconds}/>
      <div className="deck-footer"><button className="deck-monitor" type="button" role="switch" aria-label="Odposlech" aria-checked={!!monitor.data?.enabled}
        disabled={monitor.pending || (!available && !monitor.data?.enabled)} onClick={() => void monitor.change('', 'PUT', { enabled: !monitor.data?.enabled })}>
        <Headphones size={19}/> Odposlech <span aria-hidden="true"/></button>{displayed && <Statistics key={displayed.artifact_id} entry={displayed}/>}</div>
      {available && monitor.data?.enabled && <small className="deck-monitor-state" role="status">{active ? 'Odposlech přehrává náhled' : monitor.data.state === 'active' ? 'Odposlech je aktivní' : monitor.data.state === 'starting' ? 'Připojuji odposlech…' : 'Odposlech čeká na playlist'} · {monitor.data.volume} %</small>}
      {(!available || monitor.data?.state === 'error') && <div className="deck-device"><small>{monitor.data?.message || 'Samostatný odposlech není dostupný.'}</small><button type="button" onClick={openOutput}>Nastavení výstupu</button></div>}
      {monitor.problem && <p role="alert">{monitor.problem}</p>}
    </section>
    <section className="panel deck-queue"><h2>Fronta přehrávání</h2>
      <OverviewPlaylist currentId={current?.id ?? null} repeat={player.repeat} renderEntry={queueEntry} onFirstEntry={setFirstEntry}/>
      {active && <div className="deck-preview"><strong>Odposlech skladby</strong>
        <button type="button" disabled={preview.pending} onClick={() => void preview.change('/stop', 'POST')}>Zastavit odposlech</button>
        <MonitorRange label={'Pozice · ' + formatTime(active.position)} maximum={active.duration || 0} value={active.position}
          disabled={!active.duration || preview.pending} commit={position => void preview.change('/start', 'POST', { entry_id: active.entry_id, position })}/>
        <MonitorRange label={'Hlasitost náhledu · ' + (active.volume ?? monitor.data?.volume ?? 0) + ' %'} maximum={100} value={active.volume ?? monitor.data?.volume ?? 0}
          disabled={preview.pending} commit={volume => void preview.change('/volume', 'PUT', { entry_id: active.entry_id, volume })}/></div>}
      {(preview.problem || preview.data?.message) && <p role="alert">{preview.problem || preview.data?.message}</p>}
    </section>
    {lyric && <LyricDrawer entry={lyric} close={() => { setLyric(null); requestAnimationFrame(() => trigger.current?.focus()) }}/>}
  </div>
}
