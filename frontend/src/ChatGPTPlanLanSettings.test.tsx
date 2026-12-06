// @vitest-environment-options {"url":"https://poe.example.test:8443/"}
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { ChatGPTPlanSettings } from './ChatGPTPlanSettings'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('shows plan status in the LAN UI without offering loopback-only account actions', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
    ok: true, json: async () => ({ mode: 'chatgpt_plan', connected: true }),
  }))
  render(<ChatGPTPlanSettings />)
  fireEvent.click(await screen.findByText('Einstellungen', { selector: 'summary' }))
  expect(await screen.findByRole('heading', { name: 'ChatGPT-Abo' })).toBeTruthy()
  expect(await screen.findByText(/Verbunden\. Item-Vergleiche/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'ChatGPT trennen' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Verbindung erneuern' })).toBeNull()
  expect(screen.getByText(/Für normale Bewertungen brauchst du hier keinen Tunnel/)).toBeTruthy()
})
