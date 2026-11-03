import { useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'

type Parameter = { id: number; steps: number; current: number; editable: boolean }
type Override = { id: number; value: number }
type Setting = { id: string; name: string; snapshot_signature: string; class_id: string; parameters: Override[]; tail_seconds: number; created_at: string }
const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/

function validSetting(value: unknown, signature: string, classId: string): value is Setting {
  if (!value || typeof value !== 'object') return false
  const row = value as Record<string, unknown>
  if (typeof row.id !== 'string' || !uuid.test(row.id) || typeof row.name !== 'string' || !row.name.trim() || row.name.length > 120 ||
      row.snapshot_signature !== signature || row.class_id !== classId || !Array.isArray(row.parameters) || row.parameters.length > 128 ||
      !Number.isInteger(row.tail_seconds) || Number(row.tail_seconds) < 0 || Number(row.tail_seconds) > 10 ||
      typeof row.created_at !== 'string' || Number.isNaN(Date.parse(row.created_at))) return false
  const seen = new Set<number>()
  return row.parameters.every((value: unknown) => {
    if (!value || typeof value !== 'object') return false
    const item = value as Record<string, unknown>
    if (!Number.isSafeInteger(item.id) || Number(item.id) < 0 || Number(item.id) > 0xffffffff || seen.has(Number(item.id)) ||
        typeof item.value !== 'number' || !Number.isFinite(item.value) || item.value < 0 || item.value > 1) return false
    seen.add(Number(item.id)); return true
  })
}

export function Vst3ParameterSettings({ signature, classId, parameters, overrides, tailSeconds, disabled, onApply }: {
  signature: string; classId: string; parameters: Parameter[]; overrides: Override[]; tailSeconds: number; disabled: boolean
  onApply: (values: Record<number, number>, tail: number) => void
}) {
  const [items, setItems] = useState<Setting[] | null>(null)
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const controller = useRef<AbortController | null>(null)
  useEffect(() => () => { controller.current?.abort() }, [])

  async function fetchSettings(signal: AbortSignal) {
    const query = new URLSearchParams({ snapshot_signature: signature, class_id: classId })
    const response = await apiRequest(`/api/v1/vst3/settings?${query}`, { cache: 'no-store', signal })
    const value: unknown = await response.json()
    if (!value || typeof value !== 'object' || !('items' in value) || !Array.isArray(value.items) || value.items.length > 100 ||
        !value.items.every((item: unknown) => validSetting(item, signature, classId))) throw new Error('Uložená nastavení nelze ověřit.')
    return value.items as Setting[]
  }
  async function load() {
    if (busy || disabled) return
    const request = new AbortController(); controller.current = request
    setBusy(true); setError(''); setMessage('')
    try { const rows = await fetchSettings(request.signal); if (!request.signal.aborted) setItems(rows) }
    catch (reason) { if (!request.signal.aborted) { setItems(null); setError(reason instanceof Error ? reason.message : 'Nastavení nelze načíst.') } }
    finally { if (!request.signal.aborted) setBusy(false); if (controller.current === request) controller.current = null }
  }
  async function save() {
    if (busy || disabled || !name.trim() || overrides.length > 128) return
    const request = new AbortController(); controller.current = request
    setBusy(true); setError(''); setMessage('')
    try {
      const response = await apiRequest('/api/v1/vst3/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: request.signal,
        body: JSON.stringify({ name: name.trim(), snapshot_signature: signature, class_id: classId, parameters: overrides, tail_seconds: tailSeconds }) })
      const result: unknown = await response.json()
      if (!validSetting(result, signature, classId)) throw new Error('Uložení nelze ověřit.')
      setName(''); setMessage('Nastavení bylo uloženo.')
      try { const rows = await fetchSettings(request.signal); if (!request.signal.aborted) setItems(rows) }
      catch { if (!request.signal.aborted) { setItems(null); setError('Přehled se nepodařilo obnovit; zkontrolujte jej znovu.') } }
    } catch (reason) { if (!request.signal.aborted) { setItems(null); setError(reason instanceof Error ? `${reason.message} Zkontrolujte seznam nastavení.` : 'Uložení nelze ověřit.') } }
    finally { if (!request.signal.aborted) setBusy(false); if (controller.current === request) controller.current = null }
  }
  async function remove(item: Setting) {
    if (busy || disabled || !window.confirm(`Odstranit uložené nastavení „${item.name}“?`)) return
    const request = new AbortController(); controller.current = request
    setBusy(true); setError(''); setMessage('')
    try {
      const response = await apiRequest(`/api/v1/vst3/settings/${encodeURIComponent(item.id)}/delete`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: request.signal,
        body: JSON.stringify({ snapshot_signature: signature, class_id: classId, confirmed: true }) })
      const value: unknown = await response.json()
      if (!value || typeof value !== 'object' || !('removed' in value) || value.removed !== item.id) throw new Error('Odstranění nelze ověřit.')
      setItems(previous => previous ? previous.filter(row => row.id !== item.id) : null); setMessage('Nastavení bylo odstraněno.')
    } catch (reason) { if (!request.signal.aborted) { setItems(null); setError(reason instanceof Error ? `${reason.message} Zkontrolujte seznam nastavení.` : 'Odstranění nelze ověřit.') } }
    finally { if (!request.signal.aborted) setBusy(false); if (controller.current === request) controller.current = null }
  }
  function apply(item: Setting) {
    const editable = new Map(parameters.filter(value => value.editable).map(value => [value.id, value]))
    if (item.parameters.some(value => {
      const target = editable.get(value.id)
      return !target || (target.steps > 0 && Math.abs(value.value * target.steps - Math.round(value.value * target.steps)) > 1e-7)
    })) { setError('Uložené hodnoty neodpovídají aktuálně dostupným parametrům. Nastavení nebylo použito.'); return }
    const values = Object.fromEntries(parameters.map(value => [value.id, value.current]))
    for (const value of item.parameters) values[value.id] = value.value
    onApply(values, item.tail_seconds); setError(''); setMessage('Nastavení bylo použito. Před uložením skladby vytvořte nový náhled.')
  }
  return <div className="article-content"><h4>Uložená nastavení parametrů</h4>
    <p>Ukládají se změněné hodnoty a délka dozvuku pro přesně tento efekt a hostitele, nikoli interní stav či soubor presetů pluginu. Při použití se ostatní parametry vrátí k naposledy načteným hodnotám.</p>
    <label htmlFor="vst3-setting-name">Název nastavení</label>
    <input id="vst3-setting-name" maxLength={120} value={name} disabled={busy || disabled} onKeyDown={event => { if (event.key === 'Enter') event.preventDefault() }} onChange={event => setName(event.target.value)} />
    <div className="feed-actions"><button type="button" disabled={busy || disabled || !name.trim() || overrides.length > 128} onClick={() => void save()}>Uložit nastavení</button>
      <button type="button" disabled={busy || disabled} onClick={() => void load()}>Načíst uložená nastavení</button></div>
    {busy && <p role="status">Pracuji s nastavením…</p>}{error && <p role="alert" className="error-message">{error}</p>}{message && <p role="status">{message}</p>}
    {items && (items.length ? <ul className="article-list">{items.map(item => <li key={item.id}><strong>{item.name}</strong> · {item.parameters.length} změn · dozvuk {item.tail_seconds} s
      <div className="feed-actions"><button type="button" disabled={busy || disabled} onClick={() => apply(item)}>Použít nastavení</button>
        <button type="button" disabled={busy || disabled} onClick={() => void remove(item)}>Odstranit nastavení</button></div></li>)}</ul> : <p>Pro tento efekt nejsou uložená nastavení.</p>)}
  </div>
}
