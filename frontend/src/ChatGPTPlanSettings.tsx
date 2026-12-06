import { useEffect, useState } from 'react'

type PlanStatus = {
  mode: 'api_key' | 'chatgpt_plan' | 'configuration_error'
  connected: boolean
}

const failureReasons = new Set([
  'callback', 'state', 'token-unreachable', 'token-response', 'token-code-rejected',
  'token-client-rejected', 'token-rejected', 'token-fields', 'identity', 'identity-time',
  'identity-nonce', 'key-service', 'signing-key', 'chatgpt_plan_not_granted',
  'chatgpt_storage_error', 'chatgpt_busy', 'chatgpt_auth_rate_limited',
])

const tunnelCommand = 'ssh -N -L 127.0.0.1:8080:127.0.0.1:8080 BENUTZER@DOCKER-HOST'

const notices: Record<string, string> = {
  connected: 'ChatGPT wurde verbunden.',
  disconnected: 'ChatGPT wurde getrennt.',
  'local-disconnect': 'Die Anmeldung wurde lokal entfernt. Den Zugriff kannst du zusätzlich in ChatGPT entziehen.',
  cancelled: 'Die Anmeldung wurde abgebrochen oder nicht freigegeben.',
  failed: 'Die Verbindung konnte nicht hergestellt oder geändert werden. Bitte versuche es erneut.',
}

export function ChatGPTPlanSettings() {
  const [status, setStatus] = useState<PlanStatus | null>(null)
  const [notice, setNotice] = useState('')
  const [expanded, setExpanded] = useState(false)
  const [copyStatus, setCopyStatus] = useState('')
  async function copyCommand() {
    try {
      await navigator.clipboard.writeText(tunnelCommand)
      setCopyStatus('Befehl kopiert.')
    } catch {
      setCopyStatus('Bitte den Befehl markieren und manuell kopieren.')
    }
  }
  useEffect(() => {
    const url = new URL(window.location.href)
    const result = url.searchParams.get('chatgpt')
    if (result !== null) {
      const message = Object.prototype.hasOwnProperty.call(notices, result) ? notices[result] : ''
      const reason = url.searchParams.get('chatgpt_reason')
      if (message) setExpanded(true)
      setNotice(result === 'failed' && reason && failureReasons.has(reason)
        ? `${message} Fehlercode: ${reason}.` : message)
      url.searchParams.delete('chatgpt')
      url.searchParams.delete('chatgpt_reason')
      window.history.replaceState(window.history.state, '', url.pathname + url.search + url.hash)
    }
    const controller = new AbortController()
    async function refresh() {
      try {
        const response = await fetch('/api/chatgpt-plan/status', { signal: controller.signal, cache: 'no-store' })
        if (!response.ok) return
        const data = await response.json() as Partial<PlanStatus>
        if (!controller.signal.aborted && typeof data.connected === 'boolean' &&
            (data.mode === 'api_key' || data.mode === 'chatgpt_plan' || data.mode === 'configuration_error')) {
          setStatus({ mode: data.mode, connected: data.connected })
        }
      } catch {
        // A server without the optional login endpoint still supports existing API-key use.
      }
    }
    void refresh()
    return () => controller.abort()
  }, [])

  const localSignIn = window.location.origin === 'http://127.0.0.1:8080'
  if (!status || status.mode === 'api_key') return null
  return <details className="ai-settings" open={expanded}
    onToggle={event => setExpanded(event.currentTarget.open)}>
    <summary>Einstellungen</summary>
    <section className="panel compact-panel ai-settings-panel" hidden={!expanded} aria-labelledby="chatgpt-plan-title">
      <h2 id="chatgpt-plan-title">ChatGPT-Abo</h2>
    {notice && <p className="notice" role="status">{notice}</p>}
    {status.mode === 'configuration_error' ? (
      <p className="alert" role="alert">Setze in Portainer POE2_BIND_ADDRESS auf 127.0.0.1 und starte den Stack neu.</p>
    ) : <>
      <p className="section-intro">
        {status.connected ? 'Verbunden. Item-Vergleiche und der Upgrade-Planer nutzen dein ChatGPT-Kontingent.' :
          'Verbinde dein ChatGPT-Konto für Item-Vergleiche und den Upgrade-Planer, ohne API-Key.'}
      </p>
      <p className="section-intro">Kein automatischer Wechsel zum API-Key. Nur die separate Webanalyse neuer Build-Links bleibt API-Key-basiert.</p>
      {!localSignIn && <p className="section-intro">
        Anmelden, erneuern oder trennen geht nur über den SSH-Tunnel unter <code>http://127.0.0.1:8080</code>.
        Für normale Bewertungen brauchst du hier keinen Tunnel.
      </p>}
      {localSignIn && <form method="post" action={status.connected ? '/api/chatgpt-plan/disconnect' : '/api/chatgpt-plan/start'}>
        {status.connected ? <button type="submit">ChatGPT trennen</button> :
          <button type="submit" className="primary-action" data-oai-siwc-button="">Continue with ChatGPT</button>}
      </form>}
      {localSignIn && status.connected && <form method="post" action="/api/chatgpt-plan/start">
        <button type="submit">Verbindung erneuern</button>
      </form>}
      <p><a href="https://chatgpt.com/settings/usage" target="_blank" rel="noreferrer">ChatGPT-Nutzung ansehen</a></p>
      <details className="tunnel-help">
        <summary>SSH-Tunnel für einen separaten Docker-Host</summary>
        <p>Ersetze BENUTZER und DOCKER-HOST. Führe den Befehl auf dem Rechner mit dem Browser aus und öffne danach <code>http://127.0.0.1:8080</code>.</p>
        <pre><code>{tunnelCommand}</code></pre>
        <button type="button" onClick={() => void copyCommand()}>Befehl kopieren</button>
        {copyStatus && <p role="status">{copyStatus}</p>}
      </details>
    </>}
    </section>
  </details>
}
