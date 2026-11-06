/** Diff only known observations; an unavailable sensor is not a recovery. */
export const alertKeys = ['backend', 'disk', 'feeds', 'jobs', 'gpu_temperature', 'obs_direct', 'obs_background', 'live_vst3', 'live_audio'] as const
export type AlertKey = typeof alertKeys[number]
export type AlertLevel = 'unknown' | 'ok' | 'warning' | 'critical'
export type AlertLevels = Record<AlertKey, AlertLevel>
export type AlertChange = { key: AlertKey; kind: 'new' | 'worse' | 'lower' | 'cleared'; level: AlertLevel }

export function compareAlertLevels(previous: AlertLevels, current: AlertLevels): { next: AlertLevels; changes: AlertChange[] } {
  const next = { ...previous }
  const changes: AlertChange[] = []
  for (const key of alertKeys) {
    const before = previous[key], after = current[key]
    if (after === 'unknown') continue
    next[key] = after
    if ((before === 'unknown' || before === 'ok') && (after === 'warning' || after === 'critical')) changes.push({ key, kind: 'new', level: after })
    else if (before === 'warning' && after === 'critical') changes.push({ key, kind: 'worse', level: after })
    else if (before === 'critical' && after === 'warning') changes.push({ key, kind: 'lower', level: after })
    else if ((before === 'warning' || before === 'critical') && after === 'ok') changes.push({ key, kind: 'cleared', level: after })
  }
  return { next, changes }
}

const names: Record<AlertKey, string> = { backend: 'spojení s aplikací', disk: 'úložiště', feeds: 'zdroje', jobs: 'hudební úlohy', gpu_temperature: 'teplota GPU', obs_direct: 'sledování OBS v kartě', obs_background: 'sledování OBS na pozadí', live_vst3: 'průběžný VST3 efekt', live_audio: 'průběžný zvukový tok' }

/** Only fixed category names leave the application, never item data or errors. */
export function notificationText(changes: AlertChange[]): { title: string; body: string } {
  const active = changes.filter(change => change.kind !== 'cleared').map(change => `${names[change.key]}${change.level === 'critical' ? ' (kritické)' : ''}`)
  const cleared = changes.filter(change => change.kind === 'cleared').map(change => names[change.key])
  const parts = []
  if (active.length) parts.push(`Změna upozornění: ${active.join(', ')}.`)
  if (cleared.length) parts.push(`V poslední kontrole již nejsou hlášena: ${cleared.join(', ')}.`)
  return { title: 'NewsRS · sledované stavy', body: `${parts.join(' ')} Podrobnosti najdete v aplikaci.` }
}
