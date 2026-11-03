import { useEffect, useRef, useState, type FormEvent } from 'react'
import { AudioLines } from 'lucide-react'
import { apiRequest } from './api'

type VstClass = { class_id: string; name: string; vendor: string; version: string }

type ScanResult = { classes: VstClass[]; compatibility_verified: boolean }

export function Vst3Scan() {
  const [host, setHost] = useState('')
  const [plugin, setPlugin] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const [classes, setClasses] = useState<VstClass[] | null>(null)
  const [selected, setSelected] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [availability, setAvailability] = useState<'checking' | 'available' | 'unavailable' | 'unknown'>('checking')
  const controller = useRef<AbortController | null>(null)
  useEffect(() => {
    const status = new AbortController()
    void apiRequest('/api/v1/vst3/status', { signal: status.signal, cache: 'no-store' })
      .then(response => response.json())
      .then((data: unknown) => {
        if (typeof data !== 'object' || data === null || typeof (data as { available?: unknown }).available !== 'boolean')
          throw new Error('invalid status')
        setAvailability((data as { available: boolean }).available ? 'available' : 'unavailable')
      })
      .catch(() => { if (!status.signal.aborted) setAvailability('unknown') })
    return () => { status.abort(); controller.current?.abort() }
  }, [])

  function clear() { setClasses(null); setSelected(''); setError(''); setConfirmed(false) }
  async function scan(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !confirmed) return
    const request = new AbortController()
    controller.current = request
    setBusy(true); setError(''); setClasses(null); setSelected('')
    try {
      const response = await apiRequest('/api/v1/vst3/scan', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: request.signal,
        body: JSON.stringify({ host_path: host, plugin_path: plugin, confirmed: true }),
      })
      const result = await response.json() as ScanResult
      if (!Array.isArray(result.classes)) throw new Error('Seznam efektů nelze načíst.')
      setClasses(result.classes)
    } catch (reason) {
      if (!request.signal.aborted) setError(reason instanceof Error ? reason.message : 'Efekty se nepodařilo načíst.')
    } finally {
      if (!request.signal.aborted) setBusy(false)
      if (controller.current === request) controller.current = null
    }
  }
  const current = classes?.find(item => item.class_id === selected)
  return <section className="panel articles-panel">
    <div className="panel-heading"><div className="heading-icon"><AudioLines size={20} aria-hidden /><h2>VST3 efekty · experiment</h2></div></div>
    {availability === 'checking' && <p className="article-content" role="status">Ověřuji dostupnost…</p>}
    {availability === 'unknown' && <p className="article-content" role="status">Dostupnost se nepodařilo ověřit.</p>}
    {availability === 'unavailable' && <p className="article-content" role="status">Na tomto systému není načítání VST3 zatím dostupné. Flatpak a Windows se ještě připravují.</p>}
    {availability === 'available' && <form className="feed-form" onSubmit={scan}>
      <p>Na Linuxu můžete načíst seznam tříd ze zvoleného VST3 balíku. Načtení spustí nativní kód efektu v odděleném procesu; použijte důvěryhodný balík a předem sestavený hostitel.</p>
      <label htmlFor="vst3-host">Úplná cesta k hostiteli</label>
      <input id="vst3-host" value={host} disabled={busy} required onChange={event => { setHost(event.target.value); clear() }} />
      <label htmlFor="vst3-plugin">Úplná cesta k VST3 balíku</label>
      <input id="vst3-plugin" value={plugin} disabled={busy} required onChange={event => { setPlugin(event.target.value); clear() }} />
      <label className="form-checkbox"><input type="checkbox" checked={confirmed} disabled={busy} onChange={event => setConfirmed(event.target.checked)} /> Souhlasím s načtením vybraného nativního efektu.</label>
      <button className="subtle-button enabled-button" type="submit" disabled={busy || !confirmed || !host || !plugin}>Načíst efekty</button>
      {busy && <p role="status">Načítám seznam v odděleném procesu…</p>}
      {error && <p role="alert" className="error-message">{error}</p>}
      {classes && classes.length === 0 && <p role="status">Balík neobsahuje žádnou rozpoznanou zvukovou třídu.</p>}
      {classes && classes.length > 0 && <>
        <label htmlFor="vst3-class">Nalezená třída</label>
        <select id="vst3-class" value={selected} onChange={event => setSelected(event.target.value)}>
          <option value="">Vyberte efekt</option>
          {classes.map(item => <option key={item.class_id} value={item.class_id}>{item.name}{item.vendor ? ` · ${item.vendor}` : ''}</option>)}
        </select>
        {current && <p>Identifikátor: <code>{current.class_id}</code>{current.version && <> · verze {current.version}</>}</p>}
        <p>Seznam sám neověřuje kompatibilitu. Použití efektu na skladbu v aplikaci se připravuje; výběr jej zatím nespustí ani nemění playlist.</p>
      </>}
    </form>}
  </section>
}
