import { useEffect, useRef, useState } from 'react'
import { PobPreview, previewPobEquipment } from './api'

type Props = {
  buildId: string
  disabled: boolean
  slotLabels: Record<string, string>
  onApply: (code: string, revision: string) => Promise<boolean>
}

const linkKey = (id: string) => `poe2-pob-character:${id}`
function readLink(id: string): string {
  try { return localStorage.getItem(linkKey(id)) ?? '' } catch { return '' }
}

export function characterLink(value: string): string | null {
  try {
    const url = new URL(value.trim())
    const host = ['poe.ninja', 'www.poe.ninja', 'poe2.ninja', 'www.poe2.ninja']
    if (url.protocol !== 'https:' || !host.includes(url.hostname) || url.username || url.password || url.port) return null
    const path = url.pathname.replace(/^\/[a-z]{2}(?:-[a-z]{2})?\//i, '/')
    const isPoe2 = /^(?:www\.)?poe2\.ninja$/.test(url.hostname)
    if (!/^\/poe2\/builds\/[^/]+\/character\/[^/]+\/[^/]+\/?$/.test(path)
      && !(isPoe2 && /^\/builds\/[^/]+\/character\/[^/]+\/[^/]+\/?$/.test(path))) return null
    return url.href
  } catch { return null }
}

export function PobEquipmentImport({buildId, disabled, slotLabels, onApply}: Props) {
  const [url, setUrl] = useState(() => readLink(buildId))
  const [code, setCode] = useState('')
  const [preview, setPreview] = useState<PobPreview | null>(null)
  const [notice, setNotice] = useState('')
  const [loading, setLoading] = useState(false)
  const active = useRef<AbortController | null>(null)
  useEffect(() => () => { active.current?.abort() }, [])
  const validLink = characterLink(url)

  function saveLink() {
    if (url.trim() && !validLink) { setNotice('Bitte einen gültigen poe.ninja-Link zu deinem PoE-2-Charakter einfügen.'); return }
    try {
      if (validLink) localStorage.setItem(linkKey(buildId), validLink)
      else localStorage.removeItem(linkKey(buildId))
      setNotice(validLink ? 'Charakterlink in diesem Browser gespeichert.' : 'Charakterlink entfernt.')
    } catch { setNotice('Der Browser konnte den Charakterlink nicht speichern.') }
  }

  async function check() {
    const controller = new AbortController()
    active.current?.abort()
    active.current = controller
    setLoading(true); setPreview(null); setNotice('')
    try {
      const result = await previewPobEquipment(buildId, code.trim(), controller.signal)
      if (!controller.signal.aborted) setPreview(result)
    } catch (error) {
      if (!controller.signal.aborted) setNotice(error instanceof Error ? error.message : String(error))
    } finally {
      if (active.current === controller) { active.current = null; setLoading(false) }
    }
  }

  async function apply() {
    if (!preview) return
    const confirmed = await onApply(code.trim(), preview.revision)
    setPreview(null)
    if (confirmed) setCode('')
  }

  return <details className="build-import pob-import">
    <summary>Ausrüstung aus poe.ninja / PoB2 übernehmen</summary>
    <p>Öffne deinen Charakter auf poe.ninja, kopiere dort „Importcode für Path of Building“ und füge ihn unten ein. Der Import wird lokal gelesen.</p>
    <label htmlFor="pob-character-link">poe.ninja-Charakterlink (optional)</label>
    <input id="pob-character-link" type="url" maxLength={2000} value={url} onChange={event => setUrl(event.target.value)} />
    <div className="pob-actions">
      <button className="text-button" type="button" onClick={saveLink}>Link speichern</button>
      {validLink && <a href={validLink} target="_blank" rel="noopener noreferrer">Charakter öffnen</a>}
    </div>
    <label htmlFor="pob-code">PoB2-Importcode</label>
    <textarea id="pob-code" rows={3} maxLength={800000} value={code} disabled={disabled || loading}
      onChange={event => { setCode(event.target.value); setPreview(null); setNotice('') }} />
    <button className="text-button" type="button" disabled={disabled || loading || !code.trim()} onClick={() => void check()}>
      {loading ? 'Prüfe Code …' : 'Importvorschau anzeigen'}
    </button>
    {notice && <p role="status">{notice}</p>}
    {preview && <section aria-label="PoB2-Importvorschau">
      <p>Nur angezeigte Slots ändern sich. Nicht importierte Ausrüstung und Profilwerte bleiben erhalten.</p>
      <ul>{preview.changes.map(change => <li key={change.slot}>
        <strong>{slotLabels[change.slot] ?? change.slot}:</strong> {change.current_name ?? 'leer'} → {change.item_name ?? 'wird geleert'}
      </li>)}</ul>
      {preview.warnings.length > 0 && <><p>Nicht automatisch übernommen:</p><ul>{preview.warnings.map((warning, index) => <li key={index}>{warning}</li>)}</ul></>}
      <button className="text-button" type="button" disabled={disabled || !preview.changes.length} onClick={() => void apply()}>
        Ausrüstung übernehmen
      </button>
    </section>}
  </details>
}
