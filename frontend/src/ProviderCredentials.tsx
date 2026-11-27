import { useRef, useState, type FormEvent } from 'react'
import { KeyRound } from 'lucide-react'
import { apiRequest } from './api'

type Provider = 'openai' | 'anthropic'

function uncertainKey(provider: Provider) { return `newsrs-credential-uncertain-${provider}` }
function readUncertain(provider: Provider) {
  try { return sessionStorage.getItem(uncertainKey(provider)) === '1' } catch { return false }
}
function storeUncertain(provider: Provider, value: boolean) {
  try { if (value) sessionStorage.setItem(uncertainKey(provider), '1'); else sessionStorage.removeItem(uncertainKey(provider)) } catch { /* State remains in this component if storage is unavailable. */ }
}

function CredentialForm({ provider, name }: { provider: Provider; name: string }) {
  const [key, setKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [confirmRemove, setConfirmRemove] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [needsCheck, setNeedsCheck] = useState(() => readUncertain(provider))
  const active = useRef(false)

  async function run(action: 'save' | 'check' | 'delete', secret = '') {
    if (active.current || (needsCheck && action !== 'check')) return
    active.current = true; setBusy(true); setError(''); setMessage('')
    try {
      const url = `/api/v1/provider-credentials/${provider}${action === 'check' ? '/check' : ''}`
      const response = await apiRequest(url, action === 'save'
        ? { method: 'PUT', signal: AbortSignal.timeout(60000), headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ key: secret }), cache: 'no-store' }
        : { method: action === 'check' ? 'POST' : 'DELETE', signal: AbortSignal.timeout(60000), cache: 'no-store' })
      const result: unknown = await response.json()
      if (!result || typeof result !== 'object' ||
          (action === 'save' ? !('saved' in result) || result.saved !== true :
            action === 'check' ? !('present' in result) || typeof result.present !== 'boolean' :
              !('removed' in result) || typeof result.removed !== 'boolean')) throw new Error('Odpověď klíčenky není platná.')
      if (action === 'save') setMessage('Klíč byl předán systémové klíčence.')
      else if (action === 'check') { setNeedsCheck(false); storeUncertain(provider, false); setMessage(('present' in result && result.present ? 'Klíč je uložen. Jeho platnost u služby se tímto neověřuje.' : 'Pro tohoto poskytovatele není v klíčence uložen klíč.') + (needsCheck ? ' Předchozí operace může ještě doběhnout; stav proto nemusí být konečný.' : '')) }
      else { setConfirmRemove(false); setMessage('removed' in result && result.removed ? 'Klíč byl odstraněn.' : 'Žádný uložený klíč nebyl nalezen.') }
    } catch (err) {
      if (action !== 'check') { setNeedsCheck(true); storeUncertain(provider, true); setConfirmRemove(false) }
      const reason = err instanceof DOMException && err.name === 'TimeoutError' ? 'Čekání na klíčenku vypršelo.' : err instanceof TypeError ? 'Spojení se přerušilo.' : err instanceof Error ? err.message : 'Klíčenku nelze použít.'
      setError(action === 'check' ? reason : `${reason} Výsledek změny není potvrzen; před další změnou ověřte stav klíče.`)
    }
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
      <input id={`${provider}-key`} type="password" autoComplete="off" spellCheck={false} maxLength={4096} value={key} disabled={busy || needsCheck} onChange={event => setKey(event.target.value)} />
      <button type="submit" className="primary-button" disabled={busy || needsCheck || !key}>Uložit klíč do systémové klíčenky</button>
    </form>
    <button type="button" className="subtle-button enabled-button" disabled={busy} onClick={() => void run('check')}>Ověřit, zda je klíč uložen</button>
    {needsCheck && !error && <p role="status">Před další změnou ověřte stav klíče. Předchozí operace může ještě doběhnout.</p>}
    <p><label><input type="checkbox" checked={confirmRemove} disabled={busy || needsCheck} onChange={event => setConfirmRemove(event.target.checked)} /> Chci odstranit uložený klíč {name}.</label></p>
    <button type="button" className="subtle-button enabled-button" disabled={busy || needsCheck || !confirmRemove} onClick={() => void run('delete')}>Odstranit klíč</button>
    {busy && <p role="status">Čekám na systémovou klíčenku…</p>}{message && <p role="status">{message}</p>}{error && <p role="alert" className="error-message">{error}</p>}
  </div>
}

export function ProviderCredentials() {
  return <section className="panel articles-panel"><div className="panel-heading"><div className="heading-icon"><KeyRound size={20} aria-hidden /><h2>Poskytovatelé textů a přístupové klíče</h2></div></div>
    <div className="article-content"><p>Pro OpenAI a Anthropic použijte vlastní přístupový klíč dané služby. Ukládá se do systémové klíčenky, nikoli do zálohy aplikace. Systém může požádat o její odemknutí. Přístup ke službě a případné náklady spravujete u poskytovatele.</p><p>Klíč zadávejte pouze zde na vlastním počítači. Ověření úložiště ani uložení samy neposílají zprávy poskytovateli; obsah se odešle až při potvrzeném generování textu.</p><details><summary>Agentní kontrola klíče</summary><p>Agent se zvláštním oprávněním může ověřit, zda je klíč uložen, což může vyvolat systémovou výzvu k odemknutí. Kontrola agentovi klíč ani jeho platnost u poskytovatele nesděluje.</p></details></div>
    <CredentialForm provider="openai" name="OpenAI" /><CredentialForm provider="anthropic" name="Anthropic" />
  </section>
}
