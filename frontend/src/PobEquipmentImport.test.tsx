import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { characterLink, PobEquipmentImport } from './PobEquipmentImport'
import { previewPobEquipment } from './api'

vi.mock('./api', () => ({ previewPobEquipment: vi.fn() }))
afterEach(() => { cleanup(); vi.clearAllMocks(); localStorage.clear() })

describe('PoB2-Equipmentimport', () => {
  it('accepts only HTTPS PoE2 character links', () => {
    const path = '/de/poe2/builds/standard/character/User-123/Name'
    expect(characterLink('https://poe.ninja' + path)).toBe('https://poe.ninja' + path)
    expect(characterLink('https://poe.ninja.example.com' + path)).toBeNull()
    expect(characterLink('http://poe.ninja' + path)).toBeNull()
    expect(characterLink('https://poe.ninja/poe2/pob/xyz')).toBeNull()
  })

  it('waits for explicit confirmation and clears the code after apply', async () => {
    vi.mocked(previewPobEquipment).mockResolvedValue({
      revision: 'revision', changes: [{slot: 'ring_1', current_name: 'Alt', item_name: 'Neu'}],
      warnings: ['Waffe nicht unterstützt'],
    })
    const apply = vi.fn().mockResolvedValue(true)
    render(<PobEquipmentImport buildId="build" disabled={false}
      slotLabels={{ring_1: 'Ring 1'}} onApply={apply} />)
    fireEvent.click(screen.getByText('Ausrüstung aus poe.ninja / PoB2 übernehmen'))
    const code = screen.getByLabelText('PoB2-Importcode') as HTMLTextAreaElement
    fireEvent.change(code, {target: {value: 'code'}})
    fireEvent.click(screen.getByRole('button', {name: 'Importvorschau anzeigen'}))
    expect(await screen.findByText('Waffe nicht unterstützt')).toBeTruthy()
    expect(apply).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', {name: 'Ausrüstung übernehmen'}))
    await waitFor(() => expect(code.value).toBe(''))
    expect(apply).toHaveBeenCalledWith('code', 'revision')
  })
})
