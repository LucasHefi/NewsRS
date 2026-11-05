import { useEffect, useState, type FormEvent } from 'react'
import { ObsMonitor, type ObsState } from './obsMonitor'

export function useObsMonitor() {
  const [state, setState] = useState<ObsState>({ phase: 'idle', snapshot: null, bitrateKbps: null, inactiveAfterActive: false, error: '', repeat: false, retrySeconds: null, port: null, source: null })
  const [monitor] = useState(() => new ObsMonitor(setState))
  useEffect(() => {
    const visible = () => { if (document.visibilityState === 'visible') monitor.resume() }
    document.addEventListener('visibilitychange', visible)
    return () => { document.removeEventListener('visibilitychange', visible); monitor.dispose() }
  }, [monitor])
  return { state, monitor }
}

export function ObsStatus({ state, monitor }: ReturnType<typeof useObsMonitor>) {
  const [port, setPort] = useState(() => String(state.port ?? 4455))
  const [password, setPassword] = useState('')
  const [source, setSource] = useState<'direct' | 'broker'>(() => state.source ?? 'direct')
  const busy = state.phase === 'checking' || state.phase === 'watching' || state.phase === 'retrying'
  const snapshot = state.snapshot
  function start(repeat: boolean) {
    if (busy) return
    if (source === 'broker') { monitor.startBroker(repeat); return }
    if (!password) return
    const secret = password; setPassword('')
    monitor.start(Number(port), secret, repeat)
  }
  function submit(event: FormEvent<HTMLFormElement>) { event.preventDefault(); start(true) }
  return <section className="panel articles-panel"><div className="panel-heading"><h2>Stav OBS</h2></div>
    <form className="feed-form" onSubmit={submit}>
      <p>Spusťte OBS sami a zapněte v něm WebSocket s ověřováním heslem. Čtení stavu je experimentální; ověřilo se ve zvlášť oddělené instanci OBS, běžné spuštění zatím ne.</p>
      <fieldset className="obs-source" disabled={busy}><legend>Způsob připojení</legend>
        <label><input type="radio" name="obs-source" checked={source === 'direct'} onChange={() => { setSource('direct'); setPassword(''); monitor.stop() }} /> Přímé místní připojení</label>
        <label><input type="radio" name="obs-source" checked={source === 'broker'} onChange={() => { setSource('broker'); setPassword(''); monitor.stop() }} /> Oddělená místní čtecí služba</label>
      </fieldset>
      {source === 'direct' ? <>
        <p>Při sledování zůstává heslo pro opakování v paměti této karty a při každé kontrole se přechodně předá místnímu backendu. Ověřte, že port patří vašemu OBS; jiná místní služba se za něj může vydávat.</p>
        <label htmlFor="obs-port">Port WebSocketu OBS</label><input id="obs-port" type="number" required min={1} max={65535} disabled={busy} value={port} onChange={event => { setPort(event.target.value); if (snapshot || state.phase === 'error') monitor.stop() }} />
        <label htmlFor="obs-password">Heslo WebSocketu OBS</label><input id="obs-password" type="password" required maxLength={1024} autoComplete="off" spellCheck={false} disabled={busy} value={password} onChange={event => setPassword(event.target.value)} />
      </> : <p>Čtecí službu je třeba předem spustit a připojit k aplikaci podle dokumentace. Heslo se zadává službě, nikoli do tohoto formuláře. Přístup ke službě mají také jiné procesy stejného uživatele, které znají její adresu.</p>}
      <p>Jednorázová kontrola spojení ukončí. Sledování lze zastavit a uzavřením karty končí; již zahájený dotaz může doběhnout.</p>
      <div className="feed-actions"><button type="submit" className="primary-button" disabled={busy || (source === 'direct' && !password)}>Spustit sledování</button><button type="button" className="subtle-button enabled-button" disabled={busy || (source === 'direct' && !password)} onClick={() => start(false)}>Zjistit stav jednorázově</button>{busy && <button type="button" className="subtle-button enabled-button" onClick={() => monitor.stop()}>Zastavit sledování</button>}</div>
      {state.phase === 'checking' && <p role="status">Zjišťuji stav OBS…</p>}
      {state.phase === 'watching' && <p role="status">Sledování je zapnuté. Po každé kontrole se spojení ukončí; další kontrola začne přibližně za 5 sekund.</p>}
      {state.phase === 'retrying' && <p role="status">{state.error} Stav není známý; další pokus přibližně za {state.retrySeconds} sekund.</p>}
      {state.phase === 'error' && <p role="alert" className="error-message">{state.error} Sledování je zastavené.</p>}
    </form>
    {snapshot && <div className="article-content"><h3>Údaje z poslední kontroly</h3><p>{state.source === 'broker' ? 'Přes místní čtecí službu; ' : ''}port {snapshot.port}; ověřeno {new Date(snapshot.checked_at).toLocaleString('cs-CZ')}; {state.phase === 'watching' ? 'průběžné kontroly jsou zapnuté' : 'stav se sám neaktualizuje'}.</p>
      <p>Vysílání: {snapshot.active ? snapshot.reconnecting ? 'probíhalo s opětovným připojováním' : 'probíhalo' : 'neprobíhalo'} · aktivní scéna: {snapshot.current_scene || 'nezjištěna'}.</p>
      <p>Nastavený výstup OBS: {snapshot.width} × {snapshot.height} · {snapshot.fps_numerator}/{snapshot.fps_denominator} snímků/s · OBS {snapshot.obs_version} · WebSocket {snapshot.websocket_version}.</p>
      {snapshot.render_stats ? <><p>Aktuální rychlost vykreslování OBS: {snapshot.render_stats.active_fps.toLocaleString('cs-CZ', { maximumFractionDigits: 1 })} snímků/s · průměrný čas vykreslení {snapshot.render_stats.average_render_ms.toLocaleString('cs-CZ', { maximumFractionDigits: 2 })} ms.</p><p>Počítadla OBS: vykreslování vynechalo {snapshot.render_stats.render_skipped_frames.toLocaleString('cs-CZ')} z {snapshot.render_stats.render_total_frames.toLocaleString('cs-CZ')} snímků; výstupní vlákno vynechalo {snapshot.render_stats.output_skipped_frames.toLocaleString('cs-CZ')} z {snapshot.render_stats.output_total_frames.toLocaleString('cs-CZ')}. Počítadla se mohou při změně nastavení nebo restartu vynulovat.</p></> : <p>Statistiky vykreslování OBS nejsou dostupné.</p>}
      <p>Rychlost vykreslování se vztahuje k OBS jako celku; sama nepotvrzuje kvalitu streamu ani počet snímků doručených divákům.</p>
      <p>Odesláno při kontrole: {snapshot.output_bytes.toLocaleString('cs-CZ')} B celkem · vynechané snímky {snapshot.skipped_frames.toLocaleString('cs-CZ')} z {snapshot.total_frames.toLocaleString('cs-CZ')}. Hodnota zahrnuje celý výstup; nejde o video bitrate.</p>
      <p>Odhad celkového výstupního datového toku mezi kontrolami: {state.bitrateKbps === null ? 'nedostupný' : `${state.bitrateKbps.toLocaleString('cs-CZ')} kb/s`}. Nejde o samostatný video ani audio bitrate.</p>
      <h3>Scény</h3>{snapshot.scenes.length ? <ul>{snapshot.scenes.map((scene, index) => <li key={`${index}-${scene}`}>{scene}</li>)}</ul> : <p>OBS nevrátilo žádné scény.</p>}{snapshot.scenes_truncated && <p>Zobrazuje se prvních 200 scén.</p>}
    </div>}
  </section>
}
