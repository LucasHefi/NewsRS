import { useId, useState } from 'react'

export const MAX_FIXED_DURATION = 240
export const FULL_TEXT_DURATION = MAX_FIXED_DURATION + 1
const aceMaximum = 120
const choices = [15, 30, 60, 120, 180, 240]

export function musicDurationLabel(duration: number) {
  return duration === FULL_TEXT_DURATION ? 'Celý text' : `${duration} s`
}

export function compatibleMusicDuration(value: number, model: string) {
  return Number.isInteger(value) && value >= 5 &&
    value <= (model === 'acestep-v15-turbo' ? aceMaximum : FULL_TEXT_DURATION)
}

export function MusicDurationField({ value, model, onChange }: { value: number; model: string; onChange: (value: number) => void }) {
  const id = useId()
  const [custom, setCustom] = useState(false)
  const maximum = model === 'acestep-v15-turbo' ? aceMaximum : MAX_FIXED_DURATION
  const mode = custom || (!choices.includes(value) && value !== FULL_TEXT_DURATION) ? 'custom' : String(value)
  return <div className="duration-field">
    <label htmlFor={id}>Délka hudby</label>
    <select id={id} value={mode} onChange={event => {
      const option = event.target.value
      setCustom(option === 'custom')
      if (option !== 'custom') onChange(Number(option))
      else if (value === FULL_TEXT_DURATION) onChange(maximum)
    }}>
      {choices.map(seconds => <option key={seconds} value={seconds} disabled={seconds > maximum}>{seconds} s</option>)}
      <option value={FULL_TEXT_DURATION} disabled={maximum < MAX_FIXED_DURATION}>Full – celý text</option>
      <option value="custom">Custom – vlastní délka</option>
    </select>
    {mode === 'custom' && <>
      <label htmlFor={id + '-seconds'}>Vlastní délka (s)</label>
      <input id={id + '-seconds'} type="number" min={5} max={maximum} step={1} required value={value || ''}
        onChange={event => onChange(Number(event.target.value))}
        onInvalid={event => event.currentTarget.closest('details')?.setAttribute('open', '')} />
    </>}
    {value === FULL_TEXT_DURATION && <small className="song-muted">YuE2 sám určí konec skladby, nejvýše {MAX_FIXED_DURATION} s.</small>}
    {value > maximum && maximum < MAX_FIXED_DURATION && <small role="status">ACE-Step podporuje délku nejvýše {maximum} s.</small>}
  </div>
}
