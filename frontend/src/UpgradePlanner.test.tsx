import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { UpgradePlanner } from './UpgradePlanner'
import { recognizeItemImage } from './api'

vi.mock('./api', () => ({ recognizeItemImage: vi.fn() }))

const fetchMock = vi.fn<typeof fetch>()
const sample = {
  priorities: [{ slot: 'helmet', reason: 'Widerstände fehlen', must_keep: ['+80 Leben'],
    search_filters: ['Mindestens +35 % Kältewiderstand'], nice_to_have: ['Rüstung'] }],
  missing_data: ['Feuerwiderstand fehlt'], offer_result: null,
}
const candidate = 'Item Class: Helmets\nRarity: Rare\nA'
const defaults = { buildId: 'build / 1', equipmentRevision: 'one' }

function response(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function type(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } })
}

const submit = () => fireEvent.click(screen.getByRole('button', { name: 'Upgrade-Plan erstellen' }))
const add = () => fireEvent.click(screen.getByRole('button', { name: 'Angebot hinzufügen' }))

beforeEach(() => {
  vi.stubGlobal('fetch', fetchMock)
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.resetAllMocks()
})

describe('Upgrade-Planer', () => {
  it('only sends a standalone plan on explicit submit and renders readable filters', async () => {
    fetchMock.mockResolvedValue(response(sample))
    render(<UpgradePlanner {...defaults} />)
    expect(screen.queryByLabelText('Gemeinsamer Zielslot')).toBeNull()
    expect(screen.queryByText('Upgrade-Prioritäten')).toBeNull()
    type('Budget', '12,5')
    type('Charakterwerte oder Ziele (optional)', '  Feuer 68 %, Stärke 90  ')
    expect(fetchMock).not.toHaveBeenCalled()
    submit()

    expect(await screen.findByText('Widerstände fehlen')).toBeTruthy()
    expect(screen.getByText('Mindestens +35 % Kältewiderstand')).toBeTruthy()
    expect(screen.getByText('Feuerwiderstand fehlt')).toBeTruthy()
    expect(screen.getByRole('link', { name: 'offizielle PoE-2-Trade-Suche' }).getAttribute('href'))
      .toBe('https://www.pathofexile.com/trade2')
    const [url, request] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/builds/build%20%2F%201/upgrade-plan')
    expect(request?.method).toBe('POST')
    expect(JSON.parse(String(request?.body))).toEqual({
      budget: 12.5, currency: 'exalted', notes: 'Feuer 68 %, Stärke 90',
    })
  })

  it('validates the target slot and prices, then maps the zero-based offer winner', async () => {
    fetchMock.mockResolvedValue(response({
      ...sample, offer_result: { best_index: 1, reason: 'Günstiger als Angebot 1',
        assessments: [{ index: 0, verdict: 'skip', reason: 'Preis zu hoch' },
          { index: 1, verdict: 'buy', reason: 'Passt ins Budget' }] },
    }))
    render(<UpgradePlanner {...defaults} />)
    type('Budget', '2')
    type('Währung', 'divine')
    add()
    add()
    submit()
    expect(screen.getByRole('alert').textContent).toContain('Zielslot')
    type('Gemeinsamer Zielslot', 'helmet')
    type('Itemtext für Angebot 1', candidate)
    type('Preis für Angebot 1', '-2')
    type('Itemtext für Angebot 2', candidate.replace('A', 'B'))
    type('Preis für Angebot 2', '1')
    submit()
    expect(screen.getByRole('alert').textContent).toContain('Angebot 1')
    expect(fetchMock).not.toHaveBeenCalled()
    type('Preis für Angebot 1', '1,5')
    submit()

    expect(await screen.findByText('Beste Wahl: Angebot 2')).toBeTruthy()
    expect(screen.getByText('Nicht kaufen')).toBeTruthy()
    expect(screen.getByText('Kaufen')).toBeTruthy()
    expect(screen.getByText('Kaufen').parentElement?.textContent).toContain('1 Divine Orbs')
    expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toMatchObject({
      budget: 2, currency: 'divine', slot: 'helmet',
      offers: [{ raw_text: candidate, price: 1.5 }, { raw_text: candidate.replace('A', 'B'), price: 1 }],
    })
  })

  it('keeps screenshots editable and does not send a plan after OCR', async () => {
    vi.mocked(recognizeItemImage).mockResolvedValue({ text: candidate })
    render(<UpgradePlanner {...defaults} />)
    add()
    fireEvent.change(screen.getByLabelText('Screenshot für Angebot 1'), {
      target: { files: [new File(['test'], 'item.png', { type: 'image/png' })] },
    })
    await waitFor(() => expect((screen.getByLabelText('Itemtext für Angebot 1') as HTMLTextAreaElement).value).toBe(candidate))
    expect(await screen.findByText(/Text lokal erkannt/)).toBeTruthy()
    type('Itemtext für Angebot 1', 'corrected')
    expect((screen.getByLabelText('Itemtext für Angebot 1') as HTMLTextAreaElement).value).toBe('corrected')
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('marks previous equipment results stale; switching build removes the result', async () => {
    fetchMock.mockResolvedValue(response(sample))
    const { rerender } = render(<UpgradePlanner {...defaults} />)
    type('Budget', '10')
    submit()
    await screen.findByText('Upgrade-Prioritäten')
    rerender(<UpgradePlanner {...defaults} equipmentRevision="two" />)
    expect(screen.getByText(/Ausrüstung geändert/)).toBeTruthy()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    rerender(<UpgradePlanner buildId="other" equipmentRevision="two" />)
    expect(screen.queryByText('Upgrade-Prioritäten')).toBeNull()
  })

  it('aborts on manual cancel and ignores a late result', async () => {
    let finish!: (value: Response) => void
    fetchMock.mockImplementation(() => new Promise(resolve => { finish = resolve }))
    render(<UpgradePlanner {...defaults} />)
    type('Budget', '10')
    submit()
    const signal = fetchMock.mock.calls[0][1]?.signal
    fireEvent.click(screen.getByRole('button', { name: 'Analyse abbrechen' }))
    expect(signal?.aborted).toBe(true)
    expect(screen.getByText('Analyse abgebrochen.')).toBeTruthy()
    await act(async () => { finish(response(sample)) })
    expect(screen.queryByText('Upgrade-Prioritäten')).toBeNull()
  })

  it('aborts a pending request when equipment changes and does not auto-run', () => {
    fetchMock.mockImplementation(() => new Promise(() => {}))
    const { rerender } = render(<UpgradePlanner {...defaults} />)
    type('Budget', '10')
    submit()
    const signal = fetchMock.mock.calls[0][1]?.signal
    rerender(<UpgradePlanner {...defaults} equipmentRevision="two" />)
    expect(signal?.aborted).toBe(true)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(screen.getByText(/Bitte starte die Analyse erneut/)).toBeTruthy()
  })

  it('rejects invalid provider output instead of inventing a recommendation', async () => {
    fetchMock.mockResolvedValue(response({ ...sample, offer_result: { best_index: 0 } }))
    render(<UpgradePlanner {...defaults} />)
    type('Budget', '10')
    submit()
    expect((await screen.findByRole('alert')).textContent).toContain('keinen lesbaren Upgrade-Plan')
    expect(screen.queryByText('Upgrade-Prioritäten')).toBeNull()
  })
})
