export type LiveEffectObservation =
  | { state: 'stopped' | 'unavailable' }
  | { state: 'disabled' | 'ready' | 'resetting' | 'active' | 'fallback' | 'failed'; latency_frames: number | null; clipped_samples: number }

export function parseLiveEffect(value: unknown): LiveEffectObservation {
  if (!value || typeof value !== 'object' || !('state' in value)) throw new Error('Neplatný stav efektu.')
  if (value.state === 'stopped' || value.state === 'unavailable') return { state: value.state }
  if (!['disabled', 'ready', 'resetting', 'active', 'fallback', 'failed'].includes(String(value.state)) ||
      !('latency_frames' in value) || !(value.latency_frames === null || Number.isSafeInteger(value.latency_frames) && Number(value.latency_frames) >= 0 && Number(value.latency_frames) <= 480000) ||
      !('clipped_samples' in value) || !Number.isSafeInteger(value.clipped_samples) || Number(value.clipped_samples) < 0) throw new Error('Neplatný stav efektu.')
  return value as LiveEffectObservation
}

export function liveEffectMessage(value: LiveEffectObservation | null): string | null {
  if (value?.state === 'failed') return 'Průběžný tok s VST3 hlásí selhání. Zkontrolujte efekt, most a OBS.'
  if (value?.state === 'fallback') return 'VST3 efekt selhal a most přešel na přímý zvuk. Zkontrolujte efekt a OBS.'
  if (value?.state === 'active' && value.clipped_samples > 0) return 'VST3 efekt zaznamenal přebuzené vzorky. Mohly vzniknout i při vyřazeném účinku; zkontrolujte nastavení a zvuk v OBS.'
  return null
}
