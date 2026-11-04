import { useRef, useState, type FormEvent } from 'react'
import { apiRequest } from './api'
import { ObsHlsBridge } from './ObsHlsBridge'
import { ObsVisualBridge } from './ObsVisualBridge'
import type { ObsSceneTarget } from './ObsSceneControl'

type Result = { outcome: string; scene_name: string; input_name: string; audio_name?: string; playlist_revision?: number; playlist_entries?: number; width?: number; height?: number }

/** An explicit, one-shot request; no automatic retries after uncertain writes. */
export function ObsSceneCreate({ sceneId, showCurrent, onCreatedAudio, onCreatedScene }: { sceneId: string; showCurrent: boolean; onCreatedAudio: (name: string | null, port: number | null) => void; onCreatedScene: (target: ObsSceneTarget | null) => void }) {
  const [port, setPort] = useState('4455')
  const [password, setPassword] = useState('')
  const [includeAudio, setIncludeAudio] = useState(false)
  const [audioKind, setAudioKind] = useState<'vlc' | 'hls' | 'live'>('vlc')
  const [audioPort, setAudioPort] = useState('')
  const [visualPort, setVisualPort] = useState('')
  const [visualPortBinding, setVisualPortBinding] = useState<{ sceneId: string; showCurrent: boolean } | null>(null)
  const [attempt, setAttempt] = useState(() => crypto.randomUUID())
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<Result | null>(null)
  const [error, setError] = useState('')
  const active = useRef(false)
  const effectiveVisualPort = visualPortBinding && (visualPortBinding.sceneId !== sceneId || visualPortBinding.showCurrent !== showCurrent) ? '' : visualPort
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (active.current || !password) return
    const location = new URL(window.location.href)
    if (location.protocol !== 'http:' || !['127.0.0.1', 'localhost'].includes(location.hostname) || !location.port) {
      setError('Obrazový výstup musí běžet na místní HTTP adrese s uvedeným portem.'); return
    }
    active.current = true; setBusy(true); setError(''); setResult(null); onCreatedScene(null)
    const secret = password; setPassword('')
    const controller = new AbortController()
    const timeout = window.setTimeout(() => controller.abort(), 18000)
    try {
      const response = await apiRequest('/api/v1/obs/create-visual-scene', {
        method: 'POST', signal: controller.signal, headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ port: Number(port), password: secret, visual_scene_id: sceneId,
          operation_id: attempt, page_port: effectiveVisualPort ? Number(effectiveVisualPort) : Number(location.port), show_current: showCurrent, include_playlist_audio: includeAudio,
          audio_port: includeAudio && audioPort ? Number(audioPort) : null, audio_kind: includeAudio ? audioKind : 'vlc' }),
      })
      const value: unknown = await response.json()
      if (!value || typeof value !== 'object' || !('outcome' in value) || !('scene_name' in value) || !('input_name' in value) ||
          typeof value.outcome !== 'string' || typeof value.scene_name !== 'string' || typeof value.input_name !== 'string') throw new Error('Odpověď nebyla platná.')
      setResult(value as Result)
      if (value.outcome === 'created') {
        const soundName=includeAudio && 'audio_name' in value && typeof value.audio_name==='string' ? value.audio_name : null
        onCreatedScene({sceneName:value.scene_name,audioName:soundName,audioPort:soundName ? Number(audioPort || effectiveVisualPort || location.port) : null,audioKind:soundName ? audioKind : null,obsPort:Number(port)})
        if (includeAudio && audioKind === 'vlc' && 'audio_name' in value && typeof value.audio_name === 'string') onCreatedAudio(value.audio_name, Number(audioPort || effectiveVisualPort || location.port))
        else onCreatedAudio(null, null)
      }
    } catch (err) {
      setError(`${err instanceof Error ? err.message : 'Operaci se nepodařilo potvrdit.'} Zkontrolujte v OBS, zda scéna nebo zdroj nevznikly; spojení se mohlo přerušit po jejich vytvoření.`)
    } finally { window.clearTimeout(timeout); active.current = false; setBusy(false) }
  }
  const messages: Record<string, string> = {
    created: 'OBS potvrdilo vytvoření scény a obrazového zdroje. Přístupnost obrazu a jeho vzhled je nutné ověřit v OBS.',
    unsupported: 'OBS nenabízí zdroj prohlížeče; nic se nepokoušelo vytvořit.',
    audio_unsupported: 'OBS nenabízí vybraný druh zvukového zdroje; nic se nepokoušelo vytvořit.',
    already_exists: 'Název pro tento pokus už v OBS existuje. Zkontrolujte scénu a zdroj; nic se nepřepisovalo.',
    scene_rejected: 'OBS odmítlo vytvoření scény. Ověřte v OBS, zda název již neexistuje.',
    input_rejected: 'OBS potvrdilo vytvoření scény, ale odmítlo obrazový zdroj. Zkontrolujte scénu v OBS.',
    audio_rejected: 'OBS potvrdilo scénu a obrazový zdroj, ale odmítlo zvukový zdroj. Zkontrolujte scénu v OBS.',
    unknown: 'Spojení se přerušilo při vytváření. Zkontrolujte v OBS, zda scéna nebo zdroj vznikly.',
  }
  return <form className="feed-form" onSubmit={event => void submit(event)}>
    <h3>Vytvořit obrazovou scénu v OBS</h3>
    <p>Experimentální přímé místní připojení. Po stisknutí vznikne nová scéna a nový zdroj prohlížeče v aktuální kolekci OBS. Vytvoření samo nepřepne scénu ani nespustí stream; ovládání scény je níže. Běžné spuštění OBS Flatpaku zatím nebylo ověřeno.</p>
    <p>OBS musí mít zapnutý WebSocket s heslem a dostupný zdroj prohlížeče. Ověřte správný port: jiná místní služba se může za OBS vydávat. Obraz zůstane závislý na běžící místní aplikaci.</p>
    <ObsVisualBridge sceneId={sceneId} showCurrent={showCurrent} onPort={value => { setVisualPort(value === null ? '' : String(value)); setVisualPortBinding(value === null ? null : { sceneId, showCurrent }) }} />
    <label htmlFor="obs-visual-port">Port místního obrazového mostu (volitelné)</label><input id="obs-visual-port" type="number" min={1} max={65535} value={effectiveVisualPort} disabled={busy} onChange={event => { setVisualPortBinding(null); setVisualPort(event.target.value) }} /><p>Po spuštění místního obrazového mostu se jeho port vyplní. Pro jiný most jej lze zadat ručně; oba musí běžet ve stejném síťovém prostoru jako OBS. Prázdné pole použije port této aplikace.</p>
    <label className="visual-output-option"><input type="checkbox" checked={includeAudio} disabled={busy} onChange={event => setIncludeAudio(event.target.checked)} /> Připravit také vypnutý zvukový zdroj playlistu</label>
    {includeAudio && <><label htmlFor="obs-audio-kind">Druh zvukového zdroje</label><select id="obs-audio-kind" value={audioKind} disabled={busy} onChange={event => setAudioKind(event.target.value as 'vlc' | 'hls' | 'live')}><option value="vlc">VLC</option><option value="hls">FFmpeg s HLS mostem (experimentální)</option><option value="live">Průběžný zvukový tok (experimentální)</option></select>
      {audioKind === 'vlc' ? <p>OBS musí podporovat zdroj VLC. Pořadí je snímek v okamžiku vytvoření; pozdější změny lze ručně aktualizovat níže.</p> : <>{audioKind === 'hls' ? <p>Most kontroluje playlist při dalším načtení. Nově přidané skladby se do již načteného seznamu OBS nezařadí automaticky: po změně ověřte stav v OBS a zdroj znovu zapněte. Přehrávání přitom může začít od začátku. OBS také může skladby načíst předem, takže již načtený zvuk může pokračovat i po změně nebo odvolání schválení. Tento způsob je experimentální.</p> : <p>Tok začne od první skladby, po dohrání čeká tichem a přehraje nově přidané schválené skladby. Řídí se volbami opakování a přeskakování neplatných položek v playlistu. Při zapnutém přeskakování se po zjištění neplatné skladby pokusí pokračovat další; bez něj se zastaví. Již přijatý zvuk může OBS ještě přehrát. Povoluje jednoho posluchače. Po změně pořadí vybírá další dosud nepřehranou skladbu podle aktuálního playlistu. Odebrání právě zpracovávané skladby se projeví při další kontrole. Po opětovném připojení zkusí přerušenou skladbu od začátku; po restartu mostu se začne od první. Kvůli vyrovnávací paměti nemusí navázání odpovídat poslednímu slyšenému zvuku. Funkce je experimentální a vyžaduje poslechovou kontrolu.</p>}<ObsHlsBridge live={audioKind === 'live'} onPort={port => setAudioPort(port === null ? '' : String(port))} /></>}
      <p>Před použitím zapněte zdroj níže nebo v OBS a ověřte zvuk. {audioKind === 'live' ? 'Spravovaný průběžný tok sdílí oprávnění s přehrávačem NewsRS a může hlásit zpracovávanou skladbu pro titulek. Titulek nemusí časově odpovídat zvuku v OBS.' : 'Nepřehrávejte současně playlist v NewsRS. Tento zdroj nehlásí skladbu pro titulek ve scéně.'}</p>
      <label htmlFor="obs-audio-port">Port {audioKind !== 'vlc' ? 'zvukového mostu' : 'místního audio mostu (volitelné)'}</label><input id="obs-audio-port" type="number" min={1} max={65535} required={audioKind !== 'vlc'} value={audioPort} disabled={busy} onChange={event => setAudioPort(event.target.value)} /><p>Most musí běžet ve stejném síťovém prostoru jako OBS. U VLC může prázdné pole použít port obrazového výstupu.</p></>}
    <label htmlFor="obs-scene-port">Port WebSocketu OBS</label><input id="obs-scene-port" type="number" required min={1} max={65535} value={port} disabled={busy} onChange={event => setPort(event.target.value)} />
    <label htmlFor="obs-scene-password">Heslo WebSocketu OBS</label><input id="obs-scene-password" type="password" required maxLength={1024} autoComplete="off" spellCheck={false} value={password} disabled={busy} onChange={event => setPassword(event.target.value)} />
    <button type="submit" className="subtle-button enabled-button" disabled={busy || !password}>Vytvořit novou scénu v OBS</button>
    {busy && <p role="status">Vytvářím scénu…</p>}
    {error && <p role="alert" className="error-message">{error} Název pokusu: NewsRS scéna {attempt.replaceAll('-', '')}.</p>}
    {result && <div role="status"><p>{messages[result.outcome] ?? 'Výsledek není známý. Zkontrolujte OBS.'}</p><p>Scéna: {result.scene_name}<br />Obraz: {result.input_name}{result.audio_name && <><br />Zvuk: {result.audio_name}{result.playlist_revision !== undefined && ` · playlist verze ${result.playlist_revision} · skladeb ${result.playlist_entries}`}</>}</p>{result.audio_name && result.outcome === 'created' && <p>OBS potvrdilo vytvoření zvukového zdroje s vypnutou položkou. Před použitím ji zapněte a ověřte správné skladby.</p>}</div>}
    {(result || error) && <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => { setAttempt(crypto.randomUUID()); setResult(null); setError(''); setPassword(''); onCreatedScene(null) }}>Připravit nový pokus</button>}
  </form>
}
