const canonicalId = (value: unknown): value is string => typeof value === 'string' && /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(value)

type LivePhase = 'idle' | 'starting' | 'resetting' | 'sending' | 'waiting' | 'waiting_invalid' | 'busy' | 'failed'
export type LiveAudioObservation = { state: 'stopped' | 'changed' | 'unavailable' } |
  { state: 'ready'; phase: LivePhase; entry_id: string | null; skipped: number; last_skipped_entry_id: string | null }

export function parseLiveAudio(value: unknown): LiveAudioObservation {
  if (!value || typeof value !== 'object' || !('state' in value)) throw new Error('Neplatný stav zvuku.')
  if (value.state === 'stopped' || value.state === 'changed' || value.state === 'unavailable') return {state:value.state}
  if (value.state !== 'ready' || !('phase' in value) || !['idle','starting','resetting','sending','waiting','waiting_invalid','busy','failed'].includes(String(value.phase)) ||
      !('skipped' in value) || !Number.isSafeInteger(value.skipped) || Number(value.skipped) < 0 || Number(value.skipped) > 1000 ||
      !('entry_id' in value) || (value.phase === 'sending' ? !canonicalId(value.entry_id) : value.entry_id !== null) ||
      !('last_skipped_entry_id' in value) || (value.skipped ? !canonicalId(value.last_skipped_entry_id) : value.last_skipped_entry_id !== null)) throw new Error('Neplatný stav zvuku.')
  return value as LiveAudioObservation
}

export function liveAudioMessage(value: LiveAudioObservation | null): string | null {
  if (!value || value.state !== 'ready') return null
  if (value.phase === 'failed') return 'Průběžný zvukový tok hlásí selhání. Zkontrolujte most, playlist a OBS.'
  if (value.phase === 'busy') return 'Průběžný zvukový tok nemohl použít playlist, protože jej používá jiný přehrávač NewsRS.'
  if (value.phase === 'waiting_invalid') return 'Průběžný zvukový tok čeká: žádnou položku playlistu nyní nelze přehrát.'
  if (value.phase === 'waiting') return 'Průběžný zvukový tok čeká na další skladbu a připravuje ticho.'
  if (value.skipped > 0 && value.phase === 'sending') return 'Během tohoto připojení most přeskočil nedostupné položky. Jejich aktuální stav zkontrolujte v playlistu.'
  return null
}
