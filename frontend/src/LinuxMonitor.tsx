import { useEffect, useRef } from 'react'
import type { AudioDevice } from './LinuxAudioOutput'
import { useStreamAudioStatus } from './useStreamAudioStatus'

const endpoint = '/api/v1/linux-audio-output/monitor'
const labels = {
  off: 'Odposlech je vypnutý',
  waiting: 'Odposlech čeká na playlist',
  starting: 'Připojuji odposlech…',
  active: 'Odposlech je aktivní',
  error: 'Odposlech se zastavil',
}

type MonitorState = {
  selected: string | null
  enabled: boolean
  volume: number
  state: keyof typeof labels
  message: string
}

export function LinuxMonitor({ devices, main, mainOpen, refreshKey }: {
  devices: AudioDevice[] | null
  main: string | null
  mainOpen: boolean
  refreshKey: number
}) {
  const { data: monitor, readFailed, pending, problem, change } =
    useStreamAudioStatus<MonitorState>(endpoint, 800, refreshKey)
  const knownNames = useRef(new Map<string, string>())

  useEffect(() => {
    for (const device of devices ?? []) knownNames.current.set(device.id, device.label)
  }, [devices])

  const physical = (devices ?? []).filter(device => device.kind === 'physical' && device.id !== main)
  const selected = monitor?.selected
  const present = physical.some(device => device.id === selected)
  const missing = Boolean(devices && selected && !present)
  const stale = readFailed || devices === null
  const isSameDevice = selected && selected === main
  const warning = stale || missing || monitor?.state === 'error'
  const title = readFailed || (devices === null && monitor) ? 'Stav odposlechu je neznámý'
    : isSameDevice ? 'Odposlech sdílí hlavní výstup'
    : missing ? 'Zařízení odposlechu je odpojené'
    : monitor ? labels[monitor.state] : 'Načítám odposlech…'
  const name = selected ? physical.find(device => device.id === selected)?.label ?? knownNames.current.get(selected) ?? selected : ''
  const blocked = pending || (!monitor?.enabled && (stale || !present || !main))
  const volumes = [...new Set([...Array.from({ length: 21 }, (_, i) => i * 5), monitor?.volume ?? 70])].sort((a, b) => a - b)

  return <fieldset className="stream-audio-card">
    <legend>Odposlech</legend>
    <div className="stream-audio-status" data-state={warning ? 'warning' : monitor?.state === 'active' ? 'active' : 'idle'}>
      <div role="status"><strong>{title}</strong>{name && <span>{name}</span>}</div>
      <p id="linux-monitor-help">
        {stale ? 'Dostupnost zařízení ověříte tlačítkem Obnovit stav zvuku.'
          : isSameDevice ? 'Vyberte jinou fyzickou zvukovku.'
          : missing || monitor?.state === 'error' ? `Připojte zařízení nebo vyberte jiné. Potom odposlech zapněte.${mainOpen ? ' Hlavní výstup dál hraje.' : ''}`
          : !main ? 'Nejdřív vyberte hlavní výstup playlistu.'
          : physical.length === 0 ? 'Připojte druhou fyzickou zvukovku.'
          : 'Hlasitost a přepínač ovlivňují jen odposlech.'}
      </p>
      {monitor?.message && monitor.state === 'error' && <p className="stream-audio-detail">{monitor.message}</p>}
    </div>
    {monitor && <>
      <label htmlFor="linux-monitor-device">Zařízení odposlechu</label>
      <select id="linux-monitor-device" value={selected ?? ''} disabled={pending || stale}
        aria-describedby="linux-monitor-help" onChange={event => void change('', 'PUT', { selected: event.target.value || null })}>
        <option value="">Vyberte druhou fyzickou zvukovku</option>
        {selected && !present && <option value={selected} disabled>{name} ({stale ? 'neověřeno' : 'nedostupné'})</option>}
        {physical.map(device => <option key={device.id} value={device.id}>{device.label}</option>)}
      </select>
      <div className="stream-audio-monitor-controls">
        <button type="button" className="subtle-button enabled-button stream-audio-switch"
          role="switch" aria-label="Odposlech" aria-checked={monitor.enabled}
          aria-disabled={blocked} aria-describedby="linux-monitor-help"
          onClick={() => { if (!blocked) void change('', 'PUT', { enabled: !monitor.enabled }) }}>
          <span className="stream-audio-switch-track" aria-hidden="true" />
          {monitor.enabled ? 'Vypnout odposlech' : 'Zapnout odposlech'}
        </button>
        <div>
          <label htmlFor="linux-monitor-volume">Hlasitost odposlechu</label>
          <select id="linux-monitor-volume" value={monitor.volume} disabled={pending || readFailed}
            onChange={event => void change('', 'PUT', { volume: Number(event.target.value) })}>
            {volumes.map(value => <option key={value} value={value}>{value} %</option>)}
          </select>
        </div>
      </div>
    </>}
    {pending && <p role="status">Nastavuji odposlech…</p>}
    {problem && <p role="alert" className="error-message">{problem}</p>}
  </fieldset>
}
