import { useEffect, useId, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { recognizeItemImage } from './api'
import './upgradePlanner.css'

const slotLabels = {
  wand: 'Zauberstab / Stab', focus: 'Fokus', helmet: 'Helm', body_armour: 'Körperrüstung',
  gloves: 'Handschuhe', boots: 'Stiefel', belt: 'Gürtel', ring_1: 'Ring 1', ring_2: 'Ring 2',
  amulet: 'Amulett', charm_1: 'Charm 1', charm_2: 'Charm 2', charm_3: 'Charm 3',
}
type Slot = keyof typeof slotLabels
type Currency = 'exalted' | 'divine'
const currencies: Record<Currency, string> = { exalted: 'Exalted Orbs', divine: 'Divine Orbs' }
const outcomes = { buy: 'Kaufen', maybe: 'Prüfen', skip: 'Nicht kaufen' }
type Offer = { id: number; text: string; price: string }
type Priority = { slot: string; reason: string; must_keep: string[]; search_filters: string[]; nice_to_have: string[] }
type Assessment = { index: number; verdict: keyof typeof outcomes; reason: string }
type Result = {
  priorities: Priority[]
  missing_data: string[]
  offer_result: { best_index: number | null; reason: string; assessments: Assessment[] } | null
}
type ResultSnapshot = {
  buildId: string; revision: string; inputKey: string
  plan: Result; priceLabels: string[]; budgetLabel: string
}

const MAX_OFFERS = 3
const MAX_NOTES = 2000
const MAX_ITEM_TEXT = 8000

function labelForSlot(slot: string): string {
  return Object.hasOwn(slotLabels, slot) ? slotLabels[slot as Slot] : 'Unbekannter Slot'
}

function positiveAmount(input: string): number | null {
  const clean = input.trim()
  if (!/^\d{1,9}(?:[.,]\d{1,6})?$/.test(clean)) return null
  const amount = Number(clean.replace(',', '.'))
  return amount > 0 && Number.isFinite(amount) ? amount : null
}

function priceWithCurrency(amount: number, currency: Currency): string {
  return `${amount.toLocaleString('de-DE', { maximumFractionDigits: 6 })} ${currencies[currency]}`
}

function isRecord(data: unknown): data is Record<string, unknown> {
  return typeof data === 'object' && data !== null && !Array.isArray(data)
}

function isStringArray(data: unknown): data is string[] {
  return Array.isArray(data) && data.every(item => typeof item === 'string')
}

function isResult(data: unknown, offerCount: number): data is Result {
  if (!isRecord(data) || !Array.isArray(data.priorities) || !isStringArray(data.missing_data)) return false
  if (!data.priorities.every((entry: unknown) =>
    isRecord(entry) && typeof entry.slot === 'string' && typeof entry.reason === 'string' &&
    isStringArray(entry.must_keep) && isStringArray(entry.search_filters) && isStringArray(entry.nice_to_have),
  )) return false
  if (data.offer_result === null) return true
  const offers = data.offer_result
  const isOfferIndex = (index: unknown) =>
    typeof index === 'number' && Number.isInteger(index) && index >= 0 && index < offerCount
  if (!isRecord(offers) || offerCount === 0 || !Array.isArray(offers.assessments) ||
      typeof offers.reason !== 'string' || (offers.best_index !== null && !isOfferIndex(offers.best_index))) return false
  return offers.assessments.every((entry: unknown) =>
    isRecord(entry) && isOfferIndex(entry.index) && typeof entry.reason === 'string' &&
    typeof entry.verdict === 'string' && Object.hasOwn(outcomes, entry.verdict),
  )
}

async function plannerResponse(response: Response, offerCount: number): Promise<Result> {
  const body: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    const detail = isRecord(body) ? body.detail : null
    if (isRecord(detail) && typeof detail.message === 'string') throw new Error(detail.message)
    if (typeof detail === 'string') throw new Error(detail)
    throw new Error(response.status === 422
      ? 'Die Eingabe wurde nicht akzeptiert. Bitte prüfe Budget, Slot und Angebote.'
      : `Der Upgrade-Plan konnte nicht erstellt werden (${response.status}).`)
  }
  if (!isResult(body, offerCount)) throw new Error('Die Analyse lieferte keinen lesbaren Upgrade-Plan.')
  return body
}

function PlanList({ title, entries }: { title: string; entries: string[] }) {
  if (!entries.length) return null
  return <div className="upgrade-plan-list">
    <strong>{title}</strong>
    <ul>{entries.map((text, i) => <li key={i}>{text}</li>)}</ul>
  </div>
}

export function UpgradePlanner({ buildId, equipmentRevision }: { buildId: string; equipmentRevision: string }) {
  const titleId = useId()
  const [budget, setBudget] = useState('')
  const [currency, setCurrency] = useState<Currency>('exalted')
  const [notes, setNotes] = useState('')
  const [slot, setSlot] = useState<Slot | ''>('')
  const [offers, setOffers] = useState<Offer[]>([])
  const [snapshot, setSnapshot] = useState<ResultSnapshot | null>(null)
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  const [readingId, setReadingId] = useState<number | null>(null)
  const offerId = useRef(0)
  const request = useRef<{ controller: AbortController; buildId: string; revision: string } | null>(null)
  const recognition = useRef<{ id: number; controller: AbortController } | null>(null)
  const currentBuild = useRef(buildId)

  const inputKey = JSON.stringify([budget, currency, notes, slot, offers.map(({ text, price }) => [text, price])])
  const displayed = snapshot?.buildId === buildId ? snapshot : null
  const staleEquipment = displayed !== null && displayed.revision !== equipmentRevision
  const staleInputs = displayed !== null && displayed.inputKey !== inputKey

  useEffect(() => () => {
    request.current?.controller.abort()
    request.current = null
    recognition.current?.controller.abort()
    recognition.current = null
  }, [])

  useEffect(() => {
    const active = request.current
    if (active && (active.revision !== equipmentRevision || active.buildId !== buildId)) {
      request.current = null
      active.controller.abort()
      setBusy(false)
      setStatus('Der Build oder die Ausrüstung hat sich geändert. Bitte starte die Analyse erneut.')
    }
    if (currentBuild.current !== buildId) {
      currentBuild.current = buildId
      recognition.current?.controller.abort()
      recognition.current = null
      setReadingId(null)
      setOffers([])
      setNotes('')
      setSlot('')
      setError('')
      setSnapshot(null)
    }
  }, [buildId, equipmentRevision])

  function abortPlan() {
    const active = request.current
    if (!active) return
    request.current = null
    active.controller.abort()
    setBusy(false)
    setStatus('Analyse abgebrochen.')
  }

  function cancelRecognition(id: number) {
    if (recognition.current?.id !== id) return
    recognition.current.controller.abort()
    recognition.current = null
    setReadingId(null)
  }

  function updateOffer(id: number, patch: Partial<Pick<Offer, 'text' | 'price'>>) {
    if ('text' in patch) cancelRecognition(id)
    setOffers(current => current.map(offer => offer.id === id ? { ...offer, ...patch } : offer))
  }

  async function readScreenshot(id: number, file?: File) {
    if (!file || request.current) return
    recognition.current?.controller.abort()
    const active = { id, controller: new AbortController() }
    recognition.current = active
    setReadingId(id)
    setError('')
    setStatus('')
    try {
      const result = await recognizeItemImage(file, active.controller.signal)
      if (recognition.current !== active || active.controller.signal.aborted) return
      if (!result.text.trim()) throw new Error('Auf dem Screenshot wurde kein Itemtext erkannt.')
      if (result.text.length > MAX_ITEM_TEXT) throw new Error('Der erkannte Itemtext ist zu lang.')
      setOffers(current => current.map(offer => offer.id === id ? { ...offer, text: result.text } : offer))
      setStatus('Text lokal erkannt. Prüfe ihn vor der Analyse.')
    } catch (failure) {
      if (recognition.current === active && !active.controller.signal.aborted) {
        setError(failure instanceof Error ? failure.message : 'Screenshot konnte nicht gelesen werden.')
      }
    } finally {
      if (recognition.current === active) {
        recognition.current = null
        setReadingId(null)
      }
    }
  }

  async function analyze(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (request.current || recognition.current) return
    setError('')
    setStatus('')
    const amount = positiveAmount(budget)
    if (amount === null) {
      setError('Bitte gib ein Budget größer als null ein.')
      return
    }
    if (offers.length > 0 && !slot) {
      setError('Bitte wähle den gemeinsamen Zielslot für die Angebote.')
      return
    }
    const selected: { raw_text: string; price: number }[] = []
    for (const [index, offer] of offers.entries()) {
      const price = positiveAmount(offer.price)
      const text = offer.text.trim()
      if (!text || price === null) {
        setError(`Angebot ${index + 1}: Bitte Itemtext und einen Preis größer als null eingeben.`)
        return
      }
      if (text.length > MAX_ITEM_TEXT) {
        setError(`Angebot ${index + 1}: Der Itemtext ist zu lang.`)
        return
      }
      selected.push({ raw_text: text, price })
    }

    const active = { buildId, revision: equipmentRevision, controller: new AbortController() }
    request.current = active
    setBusy(true)
    try {
      const result = await fetch(`/api/builds/${encodeURIComponent(buildId)}/upgrade-plan`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          budget: amount, currency, ...(notes.trim() ? { notes: notes.trim() } : {}),
          ...(selected.length ? { slot, offers: selected } : {}),
        }),
        signal: active.controller.signal,
      })
      const plan = await plannerResponse(result, selected.length)
      if (request.current === active && !active.controller.signal.aborted) {
        setSnapshot({
          buildId, revision: equipmentRevision, inputKey, plan,
          budgetLabel: priceWithCurrency(amount, currency),
          priceLabels: selected.map(offer => priceWithCurrency(offer.price, currency)),
        })
      }
    } catch (failure) {
      if (request.current === active && !active.controller.signal.aborted) {
        setError(failure instanceof Error ? failure.message : 'Der Upgrade-Plan konnte nicht erstellt werden.')
      }
    } finally {
      if (request.current === active) {
        request.current = null
        setBusy(false)
      }
    }
  }

  return <section className="panel upgrade-planner" aria-labelledby={titleId}>
    <div className="panel-heading">
      <div><p className="step-label">Kaufplanung</p><h2 id={titleId}>Upgrade-Planer</h2></div>
    </div>
    <p className="section-intro">Finde heraus, welchen Slot du als Nächstes verbessern solltest und nach welchen Werten du suchen kannst. Der Plan nutzt deinen aktiven Build und die gespeicherte Ausrüstung.</p>
    <form onSubmit={analyze} noValidate>
      <fieldset className="upgrade-planner-controls" disabled={busy}>
        <legend className="upgrade-sr-only">Eingaben für den Upgrade-Plan</legend>
        <div className="upgrade-budget">
          <label>Budget<input required inputMode="decimal" maxLength={16} placeholder="z. B. 20" value={budget} onChange={event => setBudget(event.currentTarget.value)} /></label>
          <label>Währung<select value={currency} onChange={event => setCurrency(event.currentTarget.value as Currency)}>
            <option value="exalted">Exalted Orbs</option><option value="divine">Divine Orbs</option>
          </select></label>
        </div>
        <label>Charakterwerte oder Ziele (optional)
          <textarea rows={3} maxLength={MAX_NOTES} placeholder="z. B. Feuerwiderstand 68 %, Stärke 90; ich möchte robuster werden." value={notes} onChange={event => setNotes(event.currentTarget.value)} />
        </label>
        <div className="upgrade-offers-title">
          <div><h3>Trade-Angebote (optional)</h3><span>Bis zu drei Items für denselben Slot. Alle Preise in derselben Währung; Währungswechsel rechnen sie nicht um.</span></div>
          <button type="button" disabled={offers.length >= MAX_OFFERS} onClick={() => {
            const id = ++offerId.current
            setOffers(current => current.length >= MAX_OFFERS ? current : [...current, { id, text: '', price: '' }])
          }}>Angebot hinzufügen</button>
        </div>
        {offers.length > 0 && <label>Gemeinsamer Zielslot
          <select required value={slot} onChange={event => setSlot(event.currentTarget.value as Slot | '')}>
            <option value="">Slot wählen</option>
            {Object.entries(slotLabels).map(([key, text]) => <option value={key} key={key}>{text}</option>)}
          </select>
        </label>}
        {offers.map((offer, index) => {
          const label = `Angebot ${index + 1}`
          return <fieldset className="upgrade-offer" key={offer.id}>
            <legend>{label}</legend>
            <label>Itemtext
              <textarea aria-label={`Itemtext für ${label}`} rows={5} maxLength={MAX_ITEM_TEXT} value={offer.text}
                onChange={event => updateOffer(offer.id, { text: event.currentTarget.value })}
                onPaste={event => {
                  const file = Array.from(event.clipboardData.items).find(item => item.type.startsWith('image/'))?.getAsFile()
                  if (file) { event.preventDefault(); void readScreenshot(offer.id, file) }
                }} />
            </label>
            <label className="upgrade-price">Preis ({currencies[currency]})
              <input aria-label={`Preis für ${label}`} inputMode="decimal" maxLength={16} value={offer.price}
                onChange={event => updateOffer(offer.id, { price: event.currentTarget.value })} />
            </label>
            <div className="upgrade-offer-actions">
              <label className="file-button">
                {readingId === offer.id ? 'Text wird erkannt …' : 'Screenshot auswählen'}
                <input aria-label={`Screenshot für ${label}`} type="file" accept="image/png,image/jpeg,image/webp"
                  onChange={event => {
                    void readScreenshot(offer.id, event.currentTarget.files?.[0])
                    event.currentTarget.value = ''
                  }} />
              </label>
              <button type="button" onClick={() => {
                cancelRecognition(offer.id)
                setOffers(current => current.filter(item => item.id !== offer.id))
              }} aria-label={`${label} entfernen`}>Entfernen</button>
            </div>
          </fieldset>
        })}
      </fieldset>
      {offers.length > 0 && <p className="upgrade-disclaimer">Du kannst einen Screenshot auch direkt ins Itemtextfeld einfügen. Die Texterkennung läuft lokal und der Text bleibt editierbar.</p>}
      <p className="upgrade-disclaimer">Keine Live-Preise und keine Käufe. Der Plan bewertet nur die Preise, die du eingibst.</p>
      <div className="upgrade-actions">
        <button className="primary-action" type="submit" disabled={busy || readingId !== null}>
          {busy ? <><span className="spinner" aria-hidden="true" />Plan wird erstellt …</> : 'Upgrade-Plan erstellen'}
        </button>
        {busy && <button type="button" onClick={abortPlan}>Analyse abbrechen</button>}
      </div>
      {busy && <p className="upgrade-sr-only" role="status">Die Upgrade-Analyse läuft.</p>}
      {status && <p className="notice" role="status">{status}</p>}
      {error && <p className="alert" role="alert">{error}</p>}
    </form>

    {displayed && <section className="upgrade-result" aria-label="Ergebnis des Upgrade-Plans">
      {staleEquipment && <p className="notice" role="status">Ausrüstung geändert: Dieser Plan bezieht sich auf den vorherigen Stand. Bitte neu erstellen.</p>}
      {!staleEquipment && staleInputs && <p className="notice" role="status">Eingaben geändert: Dieses Ergebnis gehört zur vorherigen Analyse.</p>}
      <h3>Upgrade-Prioritäten</h3>
      {displayed.plan.priorities.some(priority => priority.search_filters.length > 0) &&
        <p className="upgrade-budget-note">Übertrage die Suchfilter selbst in die <a href="https://www.pathofexile.com/trade2" target="_blank" rel="noreferrer">offizielle PoE-2-Trade-Suche</a>.</p>}
      <p className="upgrade-budget-note">Budget dieser Analyse: {displayed.budgetLabel}</p>
      {displayed.plan.priorities.length > 0 ? <ol className="upgrade-priorities">
        {displayed.plan.priorities.map((priority, i) => <li className="upgrade-priority" key={`${priority.slot}-${i}`}>
          <h4>{i + 1}. {labelForSlot(priority.slot)}</h4><p>{priority.reason}</p>
          <div className="upgrade-priority-details">
            <PlanList title="Muss bleiben" entries={priority.must_keep} />
            <PlanList title="Trade-Suchfilter" entries={priority.search_filters} />
            <PlanList title="Nice to have" entries={priority.nice_to_have} />
          </div>
        </li>)}
      </ol> : <p>Für diesen Stand wurden keine Slot-Prioritäten ermittelt.</p>}
      <PlanList title="Fehlende Angaben" entries={displayed.plan.missing_data} />
      {displayed.plan.offer_result && <div className="upgrade-offer-result">
        <h3>Bewertung der Angebote</h3>
        <p><strong>{displayed.plan.offer_result.best_index == null
          ? 'Kein Angebot klar empfohlen'
          : `Beste Wahl: Angebot ${displayed.plan.offer_result.best_index + 1}`}</strong></p>
        <p>{displayed.plan.offer_result.reason}</p>
        <ul>{displayed.plan.offer_result.assessments.map((entry, i) => <li key={`${entry.index}-${i}`}>
          <div><strong>Angebot {entry.index + 1}</strong> · {displayed.priceLabels[entry.index]} {' '}
            <span className={`upgrade-verdict upgrade-verdict-${entry.verdict}`}>{outcomes[entry.verdict]}</span>
          </div>
          <p>{entry.reason}</p>
        </li>)}</ul>
      </div>}
    </section>}
  </section>
}
