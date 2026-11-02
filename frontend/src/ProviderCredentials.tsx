import { useRef, useState, type FormEvent } from 'react'
import { KeyRound } from 'lucide-react'
import { apiRequest } from './api'

type Provider = 'openai' | 'anthropic'

function CredentialForm({ provider, name }: { provider: Provider; name: string }) {
  const [key, setKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [confirmRemove, setConfirmRemove] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const active = useRef(false)

  async function run(action: 'save' | 'check' | 'delete', secret = '') {
    if (active.current) return
    active.current = true; setBusy(true); setError(''); setMessage('')
    try {
      const url = `/api/v1/provider-credentials/${provider}${action === 'check' ? '/check' : ''}`
      const response = await apiRequest(url, action === 'save'
        ? { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ key: secret }), cache: 'no-store' }
        : { method: action === 'check' ? 'POST' : 'DELETE', cache: 'no-store' })
      const result = await response.json() as { saved?: boolean; present?: boolean; removed?: boolean }
      if (action === 'save') setMessage('Klíč byl předán systémové klíčence.')
      else if (action === 'check') setMessage(result.present ? 'Klíč je uložen. Jeho platnost u služby se tímto neověřuje.' : 'Pro tohoto poskytovatele není v klíčence uložen klíč.')
      else { setConfirmRemove(false); setMessage(result.removed ? 'Klíč byl odstraněn.' : 'Žádný uložený klíč nebyl nalezen.') }
    } catch (err) { setError(err instanceof TypeError ? 'Spojení se přerušilo. Před dalším pokusem ověřte stav klíče.' : err instanceof Error ? err.message : 'Klíčenku nelze použít.') }
    finally { active.current = false; setBusy(false) }
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!key || active.current) return
    const secret = key
    setKey('')
    void run('save', secret)
  }

  return <div className="article-content">
    <h3>{name}</h3>
    <form className="feed-form" onSubmit={save}>
      <label htmlFor={`${provider}-key`}>Přístupový klíč {name}</label>
      <input id={`${provider}-key`} type="password" autoComplete="off" spellCheck={false} maxLength={4096} value={key} onChange={event => setKey(event.target.value)} />
      <button type="submit" className="primary-button" disabled={busy || !key}>Uložit klíč do systémové klíčenky</button>
    </form>
    <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void run('check')}>Ověřit, zda je klíč uložen</button>
    <p><label><input type="checkbox" checked={confirmRemove} disabled={busy} onChange={event => setConfirmRemove(event.target.checked)} /> Chci odstranit uložený klíč {name}.</label></p>
    <button type="button" className="subtle-button enabled-button" disabled={busy || !confirmRemove} onClick={() => void run('delete')}>Odstranit klíč</button>
    {busy && <p role="status">Čekám na systémovou klíčenku…</p>}{message && <p role="status">{message}</p>}{error && <p role="alert" className="error-message">{error}</p>}
  </div>
}

export function ProviderCredentials() {
  return <section className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><KeyRound size={20} aria-hidden /><h2>Poskytovatelé textů a přístupové klíče</h2></div></div>
    <div className="article-content"><p>Pro OpenAI a Anthropic použijte vlastní přístupový klíč dané služby. Ukládá se do systémové klíčenky, nikoli do zálohy aplikace. Systém může požádat o její odemknutí. Přístup ke službě a případné náklady spravujete u poskytovatele.</p><p>Klíč zadávejte pouze zde na vlastním počítači. Ověření úložiště ani uložení samy neposílají zprávy poskytovateli; obsah se odešle až při potvrzeném generování textu.</p></div>
    <CredentialForm provider="openai" name="OpenAI" /><CredentialForm provider="anthropic" name="Anthropic" />
  </section>
}
