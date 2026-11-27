import { useEffect, useState } from 'react'
import { Activity, Radio } from 'lucide-react'
import { isObsSnapshotFresh } from './obsAlert'
import type { ObsState } from './obsMonitor'
import { updateLiveSamples, type LiveSample } from './streamChartData'

export function StreamDashboard({ state }: { state: ObsState }) {
  const [now, setNow] = useState(Date.now())
  const [samples, setSamples] = useState<LiveSample[]>([])
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 5000)
    const refresh = () => setNow(Date.now())
    window.addEventListener('focus', refresh)
    return () => { window.clearInterval(timer); window.removeEventListener('focus', refresh) }
  }, [])
  useEffect(() => {
    setSamples(previous => updateLiveSamples(previous, state, now, !!state.snapshot && isObsSnapshotFresh(state.snapshot.checked_at, now)))
  }, [state.snapshot, state.phase, state.bitrateKbps, now])
  const snapshot = state.snapshot
  const fresh = snapshot && isObsSnapshotFresh(snapshot.checked_at, now) ? snapshot : null
  const values = samples.filter(sample => sample.bitrate !== null)
  const max = Math.max(1, ...values.map(sample => sample.bitrate ?? 0))
  return <><section className="panel articles-panel stream-status-card" aria-labelledby="stream-status-title"><div className="panel-heading"><div className="heading-icon"><Radio size={20} aria-hidden /><h2 id="stream-status-title">Aktuální stav OBS</h2></div></div><div className="article-content"><div className="stream-current-status"><Radio size={28} aria-hidden /><p><strong>{fresh ? fresh.active ? fresh.reconnecting ? 'OBS obnovuje připojení' : 'OBS hlásí vysílání' : 'OBS nehlásí vysílání' : 'Stav OBS není známý'}</strong>{snapshot && <> · poslední kontrola {new Date(snapshot.checked_at).toLocaleString('cs-CZ')}{!fresh && ' · údaj zastaral'}</>}</p></div></div></section>
  <section className="panel articles-panel" aria-labelledby="live-dashboard"><div className="panel-heading"><div className="heading-icon"><Activity size={20} aria-hidden /><h2 id="live-dashboard">Živá režie</h2></div></div><div className="article-content">
    <dl className="studio-metrics">
      <div><dt>Scéna</dt><dd>{fresh?.current_scene || 'Nedostupná'}</dd></div>
      <div><dt>Výstup OBS</dt><dd>{fresh ? `${fresh.width} × ${fresh.height} · ${fresh.fps_numerator}/${fresh.fps_denominator} fps` : 'Nedostupný'}</dd></div>
      <div><dt>Datový tok · odhad</dt><dd>{fresh && state.bitrateKbps !== null ? `${state.bitrateKbps.toLocaleString('cs-CZ')} kb/s` : 'Nedostupný'}</dd></div>
      <div><dt>Vykreslování OBS</dt><dd>{fresh?.render_stats ? `${fresh.render_stats.active_fps.toLocaleString('cs-CZ', { maximumFractionDigits: 1 })} fps` : 'Nedostupné'}</dd></div>
      <div><dt>Vynechané snímky výstupu</dt><dd>{fresh ? `${fresh.skipped_frames.toLocaleString('cs-CZ')} / ${fresh.total_frames.toLocaleString('cs-CZ')}` : 'Nedostupné'}</dd></div>
    </dl>
    {values.length >= 2 && <div><h3>Výstupní tok během sledování</h3><p>Odhad celkového toku v kb/s; mezery znamenají nedostupné měření. Historie zůstává pouze v této obrazovce.</p><div className="stream-chart" role="img" aria-label={`Poslední dostupný odhad ${values.at(-1)?.bitrate?.toLocaleString('cs-CZ')} kilobitů za sekundu v ${new Date(values.at(-1)!.time).toLocaleTimeString('cs-CZ')}, maximum ${max.toLocaleString('cs-CZ')} kilobitů za sekundu. ${samples.at(-1)?.bitrate === null ? 'Nejnovější měření není dostupné.' : ''}`}>
      {samples.map((sample, index) => <span key={`${sample.time}-${index}`} className={sample.bitrate === null ? 'stream-chart-gap' : 'stream-chart-bar'} style={{ height: sample.bitrate === null ? '100%' : `${Math.max(2, sample.bitrate / max * 100)}%` }} title={`${new Date(sample.time).toLocaleTimeString('cs-CZ')}: ${sample.bitrate === null ? 'nedostupné' : `${sample.bitrate} kb/s`}`} />)}
    </div></div>}
    <p>Stav a tok pocházejí z OBS; nepotvrzují doručení platformou ani poslech. Sledování lze zapnout v části Stav OBS.</p>
  </div></section></>
}
