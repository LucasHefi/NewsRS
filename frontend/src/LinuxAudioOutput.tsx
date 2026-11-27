import { useEffect, useRef, useState } from 'react'
import { LinuxMonitor } from './LinuxMonitor'
import { useStreamAudioStatus } from './useStreamAudioStatus'
import './streamAudioOutput.css'

const endpoint = '/api/v1/linux-audio-output'
const virtualDevice = 'newsrs_obs'

export type AudioDevice = { id: string; label: string; kind: 'physical' | 'virtual' | 'obs' }
type AudioPlatform = { platform?: 'windows' }
type PlaybackStatus = { locked: boolean; native: { device: string; phase: string } | null }
export type OutputStatus = AudioPlatform & (
  | { state: 'unsupported' }
  | { state: 'unavailable'; selected: string | null; message: string; playback: PlaybackStatus }
  | {
      state: 'ready' | 'missing'
      selected: string | null
      devices: AudioDevice[]
      virtual: 'ready' | 'absent' | 'conflict'
      obs_source: string | null
      obs_output?: string | null
      playback: PlaybackStatus
    }
)

export function LinuxAudioOutput() {
  const [refreshKey, refresh] = useState(0)
  const { data, pending, problem, readFailed, change } = useStreamAudioStatus<OutputStatus>(endpoint, 1200, refreshKey)
  const [notice, setNotice] = useState('')
  const knownNames = useRef(new Map<string, string>())

  useEffect(() => {
    if (data?.state === 'ready' || data?.state === 'missing') {
      for (const device of data.devices) knownNames.current.set(device.id, device.label)
    }
  }, [data])

  if (data?.state === 'unsupported') return null
  const settings = data?.state === 'ready' || data?.state === 'missing' ? data : null
  const windows = data?.platform === 'windows'
  const selected = data?.selected ?? null
  const virtualSelected = Boolean(selected && selected === (windows ? settings?.obs_output : virtualDevice))
  const locked = data?.playback.locked === true
  const track = data?.playback.native
  const native = track?.device === selected ? track : null
  const stale = readFailed || data?.state === 'unavailable'
  const opened = !stale && settings?.state === 'ready' && native?.phase === 'playing'
  const missing = !stale && settings?.state === 'missing'
  const unverified = !data || stale
  const name = settings?.devices.find(device => device.id === selected)?.label ||
    (virtualSelected && !windows ? 'NewsRS → OBS' : selected ? knownNames.current.get(selected) ?? selected : '')
  const title = stale ? 'Stav hlavního výstupu je neznámý'
    : !data ? 'Načítám zvuková zařízení…'
    : missing ? 'Hlavní výstup je odpojený'
    : opened ? 'Hlavní výstup je otevřený'
    : native?.phase === 'device_lost' ? 'Hlavní výstup čeká na pokračování'
    : native?.phase === 'starting' ? 'Otevírám hlavní výstup…'
    : selected ? 'Hlavní výstup je připravený' : 'Výstup prohlížeče'
  const trouble = stale || missing || native?.phase === 'device_lost'

  async function selectDevice(value: string) {
    setNotice('')
    if (await change('', 'PUT', { selected: value || null })) setNotice('Hlavní výstup byl uložen.')
  }
  async function createVirtual() {
    setNotice('')
    if (await change('/virtual', 'POST')) setNotice('Virtuální výstup je dostupný.')
  }
  async function testOutput() {
    setNotice('')
    if (await change('/verify', 'POST', { selected }, false)) setNotice('NewsRS přehrál testovací signál do vybraného výstupu.')
  }

  return <section id="stream-audio-output" className="panel articles-panel stream-audio-output" aria-labelledby="linux-audio-heading">
    <div className="panel-heading">
      <h2 id="linux-audio-heading">Zvukový výstup</h2>
      <button type="button" className="subtle-button enabled-button" onClick={() => refresh(value => value + 1)}>
        Obnovit stav zvuku
      </button>
    </div>
    <div className="article-content stream-audio-grid">
      <fieldset className="stream-audio-card">
        <legend>Hlavní výstup</legend>
        <div className="stream-audio-status" data-state={trouble ? 'warning' : opened ? 'active' : 'idle'}>
          <div role="status"><strong>{title}</strong>{name && <span>{name}</span>}</div>
          <p id="linux-primary-help">
            {stale ? (data?.state === 'unavailable' ? `${data.message} ${windows ? 'Zkontrolujte zvukovou službu Windows a obnovte stav.' : 'Zkontrolujte PipeWire a obnovte stav.'}` : 'Spojení se nepodařilo ověřit. Obnovte stav zvuku.')
              : missing ? `${virtualSelected && !windows ? 'Obnovte virtuální výstup níže a zkontrolujte zdroj v OBS.' : 'Znovu připojte výstup.'} ${native?.phase === 'device_lost' ? 'Potom v přehrávači potvrďte pokračování.' : 'Potom spusťte playlist.'}`
              : native?.phase === 'device_lost' ? 'V přehrávači stiskněte Přehrát.'
              : locked ? 'Pro změnu hlavního výstupu nejdřív zastavte playlist nebo průběžný zvukový tok.'
              : selected ? 'Uložený výstup se použije při spuštění playlistu.'
              : 'Playlist používá běžné zvukové nastavení prohlížeče.'}
          </p>
        </div>
        {data && <>
          <label htmlFor="linux-main-output">Zařízení hlavního výstupu</label>
          <select id="linux-main-output" value={selected ?? ''} disabled={pending || unverified || locked}
            aria-describedby="linux-primary-help" onChange={event => void selectDevice(event.target.value)}>
            <option value="">Výstup prohlížeče</option>
            {selected && !settings?.devices.some(device => device.id === selected) &&
              <option value={selected} disabled>{name} ({stale ? 'neověřeno' : 'nedostupné'})</option>}
            {settings?.devices.map(device => <option key={device.id} value={device.id}>{device.label}</option>)}
          </select>
          <div className="stream-audio-actions">
            {!windows && settings?.virtual === 'absent' && <button type="button" className="subtle-button enabled-button"
              disabled={pending || stale} onClick={() => void createVirtual()}>
              {selected === virtualDevice ? 'Obnovit virtuální výstup' : 'Vytvořit virtuální výstup'}
            </button>}
            <button type="button" className="subtle-button enabled-button"
              disabled={pending || unverified || locked || !selected || missing} onClick={() => void testOutput()}>
              Přehrát testovací signál
            </button>
          </div>
        </>}
        {windows && settings?.virtual === 'absent' && <p role="status">Pro výstup do OBS nainstalujte VB-CABLE ve Windows a povolte zařízení CABLE Input i CABLE Output. Potom obnovte stav zvuku.</p>}
        {settings?.virtual === 'conflict' && <p role="status">Název virtuálního výstupu NewsRS už používá jiné zařízení.</p>}
        {pending && <p role="status">Provádím změnu hlavního výstupu…</p>}
        {notice && !pending && <p role="status">{notice}</p>}
        {problem && <p className="error-message" role="alert">{problem}</p>}
      </fieldset>
      <LinuxMonitor devices={settings && !stale ? settings.devices : null} main={selected} mainOpen={opened} refreshKey={refreshKey} />
      {settings?.obs_source && <div className="stream-audio-obs">
        <h3>Připojení v OBS</h3>
        {windows ? <p>{!virtualSelected && 'V NewsRS vyberte CABLE Input. '}V OBS přidejte Zachytávání vstupu zvuku a vyberte <strong>{settings.obs_source}</strong>.
          Ve Windows ponechte systémový poslech CABLE Output vypnutý a pro výchozí systémový zvuk použijte jiný výstup.</p>
          : <p>Přidejte vstup PulseAudio a vyberte monitor <strong>NewsRS_OBS</strong> (<code>{settings.obs_source}</code>).
          Příjem zvuku ověřte na měřiči zdroje v OBS. Po obnovení virtuálního výstupu podle potřeby vyberte zdroj znovu.</p>}
      </div>}
    </div>
  </section>
}
