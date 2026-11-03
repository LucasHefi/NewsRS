import type { ObsState } from './obsMonitor'

/** Describe the monitor's own observation, never assert platform stream health. */
export function obsAlert(state: ObsState): string | null {
  if ((state.phase === 'retrying' || state.phase === 'error') && state.source !== null) {
    return 'Sledování OBS se přerušilo; aktuální stav vysílání není známý. Podrobnosti jsou ve Streamu.'
  }
  if (state.phase === 'watching' || state.phase === 'snapshot') {
    const messages = []
    if (state.snapshot?.reconnecting) messages.push('OBS při poslední kontrole hlásilo opětovné připojování výstupu.')
    if (state.inactiveAfterActive) messages.push('Výstup OBS je při poslední kontrole neaktivní, ačkoli dříve aktivní byl; mohl být zastaven i úmyslně.')
    if (messages.length) return `${messages.join(' ')} Aktuální stav ověřte ve Streamu.`
  }
  return null
}
