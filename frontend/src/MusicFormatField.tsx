import { apiRequest } from './api'

export type MusicFormat = 'flac' | 'wav'

export async function readMusicFormats(signal: AbortSignal): Promise<boolean> {
  const response = await apiRequest('/api/v1/music/formats', { signal })
  const value = await response.json() as { flac_available?: boolean }
  return value.flac_available === true
}

export function MusicFormatField({ value, flacAvailable, onChange }: {
  value: MusicFormat
  flacAvailable: boolean
  onChange: (value: MusicFormat) => void
}) {
  return <label>Formát zvuku
    <select value={value} onChange={event => onChange(event.target.value === 'flac' ? 'flac' : 'wav')}>
      <option value="flac" disabled={!flacAvailable}>{flacAvailable ? 'FLAC · bezztrátově komprimovaný' : 'FLAC · nedostupný'}</option>
      <option value="wav">WAV · nekomprimovaný</option>
    </select>
  </label>
}
