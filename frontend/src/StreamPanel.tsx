import { SectionJump } from './SectionJump'
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { AudioLines, Radio } from 'lucide-react'
import { apiRequest } from './api'
import { ObsStatus, type useObsMonitor } from './ObsStatus'
import { VisualScenes } from './VisualScenes'
import { compareObsVideo } from './obsVideoCompare'
import { ObsVideoApply } from './ObsVideoApply'
import { ObsOutputInspect } from './ObsOutputInspect'
import { ObsVstPanel } from './ObsVstPanel'
import { LinuxAudioOutput, type OutputStatus } from './LinuxAudioOutput'
import { useStreamAudioStatus } from './useStreamAudioStatus'
import { isObsSnapshotFresh } from './obsAlert'
import { ObsStreamControl } from './ObsStreamControl'
import { StreamDashboard } from './StreamDashboard'
import { StreamMetricsHistory } from './StreamMetricsHistory'

type Draft = {
  name: string; account_label: string; platform: 'youtube' | 'twitch' | 'kick' | 'custom'; protocol: 'rtmp' | 'rtmps'
  width: number; height: number; fps_numerator: number; fps_denominator: number; video_codec: 'h264' | 'hevc' | 'av1'
  encoder: 'unknown' | 'x264' | 'nvenc' | 'other'; encoder_preset: 'automatic' | 'fast' | 'balanced' | 'quality'; color_space: 'rec709_sdr'; rate_control: 'cbr' | 'vbr'; video_kbps: number; keyframe_seconds: number
  audio_codec: 'aac' | 'mp3' | 'opus'; audio_kbps: number; audio_sample_rate: 44100 | 48000; audio_channels: 1 | 2; audio_track: number
  reserve_percent: number; measured_upload_kbps: number | null; measured_at: string | null
}
type Profile = { id: string; revision: number; created_at: string; updated_at: string; draft: Draft }
type Issue = { code: string; severity: 'unsupported' | 'warning' | 'unknown'; message: string; source: string | null }
type Validation = { verdict: 'unsupported' | 'unknown'; issues: Issue[]; estimate_kbps: number; aspect_ratio: string; fps: { numerator: number; denominator: number }; catalog_checked: string; catalog_stale: boolean }
type Revision = { revision: number; created_at: string; draft: Draft }
const empty: Draft = { name: '', account_label: '', platform: 'youtube', protocol: 'rtmps', width: 1280, height: 720, fps_numerator: 30, fps_denominator: 1, video_codec: 'h264', encoder: 'unknown', encoder_preset: 'balanced', color_space: 'rec709_sdr', rate_control: 'cbr', video_kbps: 6000, keyframe_seconds: 2, audio_codec: 'aac', audio_kbps: 128, audio_sample_rate: 44100, audio_channels: 2, audio_track: 1, reserve_percent: 20, measured_upload_kbps: null, measured_at: null }
const platformNames = { youtube: 'YouTube', twitch: 'Twitch', kick: 'Kick', custom: 'Jiný cíl' }

function datetimeLocal(value: string | null) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60000)
  return local.toISOString().slice(0, 16)
}

export function StreamPanel({ onDirtyChange, obs, initialArea = 'operation' }: { onDirtyChange: (dirty: boolean) => void; obs: ReturnType<typeof useObsMonitor>; initialArea?: 'operation' | 'scenes' | 'profiles' }) {
  const [profiles, setProfiles] = useState<Profile[]>([])
  const [draft, setDraft] = useState<Draft>({ ...empty })
  const [baseline, setBaseline] = useState<Draft>({ ...empty })
  const [selected, setSelected] = useState<Profile | null>(null)
  const [validation, setValidation] = useState<Validation | null>(null)
  const [history, setHistory] = useState<Revision[] | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [saveUncertain, setSaveUncertain] = useState(false)
  const [verifiedAfterSave, setVerifiedAfterSave] = useState(false)
  const [message, setMessage] = useState('')
  const [visualDirty, setVisualDirty] = useState(false)
  const [area, setArea] = useState<'operation' | 'scenes' | 'profiles'>(initialArea)
  const active = useRef(false)
  const dirty = JSON.stringify(draft) !== JSON.stringify(baseline)
  const snapshot = obs.state.snapshot
  const comparison = compareObsVideo(draft, snapshot)
  const comparisonLabel = (value: 'same' | 'different' | 'unknown') => value === 'same' ? 'Shoda' : value === 'different' ? 'Liší se' : 'Nelze porovnat'

  useEffect(() => { onDirtyChange(dirty || visualDirty || saveUncertain) }, [dirty, visualDirty, saveUncertain, onDirtyChange])
  useEffect(() => {
    if (!dirty && !saveUncertain) return
    const guard = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', guard)
    return () => window.removeEventListener('beforeunload', guard)
  }, [dirty, saveUncertain])

  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      const response = await apiRequest('/api/v1/stream-profiles?limit=100', { signal, cache: 'no-store' })
      const result: unknown = await response.json()
      if (!Array.isArray(result)) throw new Error('Seznam profilů není platný.')
      if (!signal?.aborted) { setProfiles(result as Profile[]); setVerifiedAfterSave(true) }
    } catch (err) { if (!signal?.aborted) setError(err instanceof Error ? err.message : 'Profily nelze načíst.') }
    finally { if (!signal?.aborted) setLoading(false) }
  }, [])
  useEffect(() => { const controller = new AbortController(); void load(controller.signal); return () => controller.abort() }, [load])

  function update<K extends keyof Draft>(key: K, value: Draft[K]) { setDraft(current => ({ ...current, [key]: value })); setValidation(null); setMessage('') }
  function switchTo(profile: Profile | null) {
    if (dirty && !window.confirm('Máte neuložené změny. Chcete je zahodit a otevřít jiný návrh?')) return
    const next = profile ? { ...profile.draft } : { ...empty }
    setSelected(profile); setDraft(next); setBaseline({ ...next }); setValidation(null); setHistory(null); setError(''); setMessage('')
  }
  async function check() {
    if (active.current) return
    active.current = true; setBusy(true); setError(''); setMessage('')
    try { const response = await apiRequest('/api/v1/stream-profiles/validate', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(draft) }); setValidation(await response.json() as Validation) }
    catch (err) { setError(err instanceof TypeError ? 'Backend není dostupný.' : err instanceof Error ? err.message : 'Návrh nelze zkontrolovat.') }
    finally { active.current = false; setBusy(false) }
  }
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (active.current || saveUncertain) return
    active.current = true; setBusy(true); setError(''); setMessage(''); setVerifiedAfterSave(false)
    try {
      const response = await fetch(selected ? `/api/v1/stream-profiles/${encodeURIComponent(selected.id)}` : '/api/v1/stream-profiles', {
        method: selected ? 'PUT' : 'POST', headers: { 'Content-Type': 'application/json' }, signal: AbortSignal.timeout(10000),
        body: JSON.stringify(selected ? { ...draft, expected_revision: selected.revision } : draft),
      })
      if (!response.ok) {
        if (response.status === 408 || response.status >= 500) throw new TypeError('Výsledek není známý.')
        const body: unknown = await response.json().catch(() => null)
        throw new Error(typeof body === 'object' && body !== null && 'detail' in body && typeof body.detail === 'string' ? body.detail : 'Profil nelze uložit.')
      }
      const saved = await response.json() as Profile
      const expected = { ...draft, name: draft.name.trim(), account_label: draft.account_label.trim() }
      const sameField = (key: keyof Draft) => key === 'measured_at' && expected.measured_at !== null && saved.draft.measured_at !== null
        ? Date.parse(expected.measured_at) === Date.parse(saved.draft.measured_at) : saved.draft[key] === expected[key]
      if (!saved || typeof saved.id !== 'string' || !Number.isInteger(saved.revision) || !saved.draft ||
          (selected ? saved.id !== selected.id || saved.revision !== selected.revision + 1 : saved.revision !== 1) ||
          !(Object.keys(expected) as (keyof Draft)[]).every(sameField)) throw new TypeError('Výsledek není známý.')
      setSelected(saved); setDraft({ ...saved.draft }); setBaseline({ ...saved.draft }); setHistory(null); setMessage('Návrh je uložený v aplikaci. Do OBS se nic nezapsalo.')
      await load()
    } catch (err) { const unknown = err instanceof TypeError || err instanceof SyntaxError || (err instanceof DOMException && err.name === 'TimeoutError'); if (unknown) setSaveUncertain(true); setError(unknown ? 'Uložení mohlo proběhnout. Obnovte a zkontrolujte seznam návrhů před dalším pokusem.' : err instanceof Error ? err.message : 'Profil nelze uložit.') }
    finally { active.current = false; setBusy(false) }
  }
  async function showHistory() {
    if (!selected || active.current) return
    active.current = true; setBusy(true); setError('')
    try { const response = await apiRequest(`/api/v1/stream-profiles/${encodeURIComponent(selected.id)}/history`, { cache: 'no-store' }); setHistory(await response.json() as Revision[]) }
    catch (err) { setError(err instanceof Error ? err.message : 'Historii nelze načíst.') }
    finally { active.current = false; setBusy(false) }
  }
  function preset(width: number, height: number, bitrate: number) {
    setDraft(current => ({ ...current, width, height, video_kbps: bitrate, fps_numerator: 30, fps_denominator: 1, video_codec: 'h264', rate_control: 'cbr' }))
    setValidation(null); setMessage('Příklad je vložen do návrhu. Před použitím jej zkontrolujte.')
  }

  const currentScene = obs.state.snapshot && isObsSnapshotFresh(obs.state.snapshot.checked_at, Date.now()) ? obs.state.snapshot.current_scene : null
  return <>
    <div className="text-page-heading stream-page-heading"><div className="page-heading"><h1>Vysílání</h1></div>
    <nav className="stream-areas" aria-label="Oblasti vysílání">
      <button type="button" className="subtle-button enabled-button" aria-pressed={area === 'operation'} onClick={() => setArea('operation')}>Provoz</button>
      <button id="stream-area-scenes" type="button" className="subtle-button enabled-button" aria-pressed={area === 'scenes'} onClick={() => setArea('scenes')}>Scény a zvuk{visualDirty ? ' · neuloženo' : ''}</button>
      <button id="stream-area-profiles" type="button" className="subtle-button enabled-button" aria-pressed={area === 'profiles'} onClick={() => setArea('profiles')}>Profily{dirty ? ' · neuloženo' : ''}</button>
    </nav><SectionJump /></div>
    <div data-section-scope hidden={area !== 'operation'}>
      <div className="broadcast-workspace">
        <section className="panel broadcast-scene"><h2>Aktivní scéna</h2>
          <div className="scene-slate" data-known={Boolean(currentScene)}><Radio aria-hidden size={54}/><strong>{currentScene || 'Scéna není ověřena'}</strong></div>
          <button type="button" className="outline-action" onClick={() => setArea('scenes')}>Otevřít scény</button>
        </section>
        {area === 'operation' && <BroadcastSound onOpen={() => setArea('scenes')}/>}
      </div>
      <details className="workspace-details broadcast-controls"><summary>Vysílání OBS <span>Ovládání vysílání</span></summary><ObsStreamControl/></details>
      <details className="workspace-details"><summary>Připojení k OBS</summary><ObsStatus {...obs}/></details>
      <details className="workspace-details"><summary>Metriky a historie</summary><StreamDashboard state={obs.state}/><StreamMetricsHistory/></details>
    </div>
    <div data-section-scope hidden={area !== 'scenes'}>
    {area === 'scenes' && <LinuxAudioOutput />}
    <ObsVstPanel />
    <VisualScenes onDirtyChange={setVisualDirty} />
    </div>
    <div data-section-scope hidden={area !== 'profiles'}>
    <ObsOutputInspect target={draft} initialPort={obs.state.port ?? 4455} />
    <ObsVideoApply target={{ width: draft.width, height: draft.height, fps_numerator: draft.fps_numerator, fps_denominator: draft.fps_denominator }} initialPort={obs.state.port ?? 4455} />
    <section className="panel articles-panel"><div className="panel-heading"><h2>Uložené návrhy</h2><button type="button" className="subtle-button enabled-button" disabled={busy || loading} onClick={() => void load()}>Obnovit seznam</button></div><div className="article-content">
      <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => switchTo(null)}>Nový návrh</button>
      {loading ? <p>Načítání…</p> : !profiles.length ? <p>Zatím nejsou uložené žádné profily.</p> : <><ul className="article-list">{profiles.map(profile => <li key={profile.id}><strong>{profile.draft.name}</strong> · {platformNames[profile.draft.platform]}{profile.draft.account_label ? ` · ${profile.draft.account_label}` : ''} · verze {profile.revision} <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => switchTo(profile)}>Načíst návrh</button></li>)}</ul><p>Zobrazuje se nejvýše 100 naposledy změněných profilů.</p></>}
    </div></section>
    <section className="panel articles-panel"><div className="panel-heading"><h2>{selected ? `Upravit návrh · verze ${selected.revision}` : 'Nový návrh'}</h2></div>
      <form className="feed-form" onSubmit={event => void save(event)}>
        <p>Nezadávejte sem vysílací klíče ani přihlašovací údaje. Účet slouží jen jako vaše vlastní označení cíle. Žádný test rychlosti se automaticky nespouští.</p>
        <h3>Porovnání obrazu s OBS</h3>
        {snapshot ? <div aria-live="polite">
          <p>Poslední kontrola: {new Date(snapshot.checked_at).toLocaleString('cs-CZ')}; {obs.state.phase === 'watching' ? 'sledování probíhá' : 'údaje se automaticky neobnovují'}. Nastavení se od kontroly mohlo změnit.</p>
          <ul><li>Výstupní rozlišení: {comparisonLabel(comparison.resolution)} — návrh {draft.width} × {draft.height}, OBS {snapshot.width} × {snapshot.height}.</li>
            <li>Snímková frekvence: {comparisonLabel(comparison.fps)} — návrh {draft.fps_numerator}/{draft.fps_denominator}, OBS {snapshot.fps_numerator}/{snapshot.fps_denominator} snímků/s.</li></ul>
        </div> : <p>Hodnoty OBS nejsou známé. Pro porovnání nejprve zjistěte stav v části Stav OBS.</p>}
        <p>Porovnává se právě zobrazený návrh včetně neuložených změn. Kodeky, datový tok, zvuk, účet a podpora enkodéru se tímto neověřují; porovnání nic nemění v OBS.</p>
        <label htmlFor="stream-name">Název návrhu</label><input id="stream-name" required maxLength={100} value={draft.name} onChange={event => update('name', event.target.value)} />
        <label htmlFor="stream-platform">Platforma</label><select id="stream-platform" value={draft.platform} onChange={event => update('platform', event.target.value as Draft['platform'])}>{Object.entries(platformNames).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select>
        <label htmlFor="stream-account">Označení účtu či cíle (volitelné)</label><input id="stream-account" maxLength={100} value={draft.account_label} onChange={event => update('account_label', event.target.value)} />
        <label htmlFor="stream-protocol">Protokol</label><select id="stream-protocol" value={draft.protocol} onChange={event => update('protocol', event.target.value as Draft['protocol'])}><option value="rtmps">RTMPS</option><option value="rtmp">RTMP</option></select>
        <p>Orientační příklady pouze vyplní návrh. Skutečná podpora a potřebná rychlost závisejí na cíli, účtu a počítači.</p>
        <div className="feed-actions"><button type="button" className="subtle-button enabled-button" onClick={() => preset(1280, 720, 3500)}>Úsporný příklad</button><button type="button" className="subtle-button enabled-button" onClick={() => preset(1280, 720, 6000)}>Vyvážený příklad</button><button type="button" className="subtle-button enabled-button" onClick={() => preset(1920, 1080, 7000)}>Kvalitní příklad</button></div>
        <h3>Obraz</h3>
        <label htmlFor="stream-width">Šířka v pixelech</label><input id="stream-width" type="number" required min={128} max={7680} step={2} value={draft.width} onChange={event => update('width', Number(event.target.value))} />
        <label htmlFor="stream-height">Výška v pixelech</label><input id="stream-height" type="number" required min={128} max={4320} step={2} value={draft.height} onChange={event => update('height', Number(event.target.value))} />
        <label htmlFor="stream-fps-num">Snímky za sekundu – čitatel</label><input id="stream-fps-num" type="number" required min={1} max={120000} value={draft.fps_numerator} onChange={event => update('fps_numerator', Number(event.target.value))} />
        <label htmlFor="stream-fps-den">Snímky za sekundu – jmenovatel</label><input id="stream-fps-den" type="number" required min={1} max={1001} value={draft.fps_denominator} onChange={event => update('fps_denominator', Number(event.target.value))} />
        <label htmlFor="stream-video-codec">Kodek obrazu</label><select id="stream-video-codec" value={draft.video_codec} onChange={event => update('video_codec', event.target.value as Draft['video_codec'])}><option value="h264">H.264</option><option value="hevc">H.265 / HEVC</option><option value="av1">AV1</option></select>
        <label htmlFor="stream-encoder">Enkodér (dostupnost neověřena)</label><select id="stream-encoder" value={draft.encoder} onChange={event => update('encoder', event.target.value as Draft['encoder'])}><option value="unknown">Zatím nevybrán</option><option value="x264">x264</option><option value="nvenc">NVENC</option><option value="other">Jiný</option></select>
        <label htmlFor="stream-preset">Záměr kvality enkodéru (převod do OBS neověřen)</label><select id="stream-preset" value={draft.encoder_preset} onChange={event => update('encoder_preset', event.target.value as Draft['encoder_preset'])}><option value="automatic">Automatický</option><option value="fast">Rychlost</option><option value="balanced">Vyvážený</option><option value="quality">Kvalita</option></select>
        <p>Barevný prostor návrhu: SDR Rec. 709. Nastavení v OBS se nekontroluje.</p>
        <label htmlFor="stream-rate">Řízení datového toku</label><select id="stream-rate" value={draft.rate_control} onChange={event => update('rate_control', event.target.value as Draft['rate_control'])}><option value="cbr">CBR</option><option value="vbr">VBR</option></select>
        <label htmlFor="stream-video-kbps">Video bitrate v kb/s</label><input id="stream-video-kbps" type="number" required min={100} max={100000} value={draft.video_kbps} onChange={event => update('video_kbps', Number(event.target.value))} />
        <label htmlFor="stream-keyframes">Interval klíčových snímků v sekundách</label><input id="stream-keyframes" type="number" required min={1} max={10} value={draft.keyframe_seconds} onChange={event => update('keyframe_seconds', Number(event.target.value))} />
        <h3>Zvuk</h3>
        <label htmlFor="stream-audio-codec">Kodek zvuku</label><select id="stream-audio-codec" value={draft.audio_codec} onChange={event => update('audio_codec', event.target.value as Draft['audio_codec'])}><option value="aac">AAC</option><option value="mp3">MP3</option><option value="opus">Opus</option></select>
        <label htmlFor="stream-audio-kbps">Audio bitrate v kb/s</label><input id="stream-audio-kbps" type="number" required min={32} max={512} value={draft.audio_kbps} onChange={event => update('audio_kbps', Number(event.target.value))} />
        <label htmlFor="stream-audio-hz">Vzorkovací frekvence</label><select id="stream-audio-hz" value={draft.audio_sample_rate} onChange={event => update('audio_sample_rate', Number(event.target.value) as Draft['audio_sample_rate'])}><option value={44100}>44,1 kHz</option><option value={48000}>48 kHz</option></select>
        <label htmlFor="stream-audio-channels">Zvukové kanály</label><select id="stream-audio-channels" value={draft.audio_channels} onChange={event => update('audio_channels', Number(event.target.value) as Draft['audio_channels'])}><option value={2}>Stereo</option><option value={1}>Mono</option></select>
        <label htmlFor="stream-audio-track">Zvuková stopa OBS</label><input id="stream-audio-track" type="number" required min={1} max={6} value={draft.audio_track} onChange={event => update('audio_track', Number(event.target.value))} />
        <h3>Odhad potřebného uploadu</h3><p>Součet video a audio bitrate s orientační rezervou není zárukou stability spojení. Případné měření zadejte ručně.</p>
        <label htmlFor="stream-reserve">Rezerva v procentech</label><input id="stream-reserve" type="number" required min={0} max={100} value={draft.reserve_percent} onChange={event => update('reserve_percent', Number(event.target.value))} />
        <label htmlFor="stream-upload">Naměřený upload v kb/s (volitelné)</label><input id="stream-upload" type="number" min={1} max={10000000} value={draft.measured_upload_kbps ?? ''} onChange={event => update('measured_upload_kbps', event.target.value ? Number(event.target.value) : null)} />
        <label htmlFor="stream-upload-time">Čas měření (společně s uploadem)</label><input id="stream-upload-time" type="datetime-local" value={datetimeLocal(draft.measured_at)} onChange={event => update('measured_at', event.target.value ? new Date(event.target.value).toISOString() : null)} />
        <div className="feed-actions"><button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void check()}>Zkontrolovat návrh</button><button type="submit" className="primary-button" disabled={busy || saveUncertain}>Uložit návrh</button>{selected && <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void showHistory()}>Historie verzí</button>}</div>
        {saveUncertain && verifiedAfterSave && <button type="button" onClick={() => { setSaveUncertain(false); setError('') }}>Zkontroloval(a) jsem seznam a chci pokračovat</button>}{busy && <p role="status">Pracuji…</p>}{error && <p role="alert" className="error-message">{error}</p>}{message && <p role="status">{message}</p>}
        {validation && <div aria-live="polite"><h3>Výsledek kontroly</h3><p>{validation.verdict === 'unsupported' ? 'Podle datovaných podkladů obsahuje návrh nepodporované hodnoty.' : 'Skutečná podpora není ověřena.'} Poměr stran {validation.aspect_ratio}; snímky {validation.fps.numerator}/{validation.fps.denominator} za sekundu. Odhad potřebného uploadu: {validation.estimate_kbps.toLocaleString('cs-CZ')} kb/s.</p><p>Podklady ověřeny {validation.catalog_checked}{validation.catalog_stale ? ' — zastaralé' : ''}; stav OBS a účtu není znám.</p><ul>{validation.issues.map((issue, index) => <li key={`${issue.code}-${index}`}><strong>{issue.severity === 'unsupported' ? 'Nepodporováno' : issue.severity === 'warning' ? 'Upozornění' : 'Neověřeno'}:</strong> {issue.message} {issue.source && <a href={issue.source} target="_blank" rel="noopener noreferrer">Zdroj</a>}</li>)}</ul></div>}
        {history && <div><h3>Historie verzí</h3><p>Zobrazuje se nejvýše 200 posledních verzí.</p><ul>{history.map(item => <li key={item.revision}>Verze {item.revision} · {new Date(item.created_at).toLocaleString('cs-CZ')} · {item.draft.width} × {item.draft.height} · video {item.draft.video_kbps} kb/s</li>)}</ul></div>}
      </form>
    </section>
    </div>
  </>
}

function BroadcastSound({onOpen}: {onOpen: () => void}) {
  const {data, readFailed} = useStreamAudioStatus<OutputStatus>('/api/v1/linux-audio-output', 2500)
  const output = !readFailed && (data?.state === 'ready' || data?.state === 'missing') ? data : null
  const device = output?.devices.find(item => item.id === output.selected)
  return <section className="panel broadcast-sound"><h2>Zvuk</h2>
    <div className="audio-route"><AudioLines size={37} aria-hidden/><div><small>Hlavní výstup</small><strong>{output ? device?.label || output.selected || 'Výstup prohlížeče' : data?.state === 'unsupported' ? 'Výstup prohlížeče' : readFailed ? 'Stav výstupu nelze ověřit' : !data ? 'Ověřuji výstup…' : 'Výstup není dostupný'}</strong></div></div>
    {output?.state === 'missing' && <p role="status">Vybrané zařízení je odpojené.</p>}
    <button type="button" className="outline-action" onClick={onOpen}>Otevřít nastavení zvuku</button></section>
}
