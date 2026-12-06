import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { ChatGPTPlanSettings } from './ChatGPTPlanSettings'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  window.history.replaceState(null, '', '/')
})

function respond(mode: string, connected: boolean) {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({ mode, connected }) }))
}

describe('ChatGPT plan controls', () => {
  it('starts the OAuth flow via a same-origin form, without exposing credentials to React', async () => {
    respond('chatgpt_plan', false)
    render(<ChatGPTPlanSettings />)
    const button = await screen.findByRole('button', { name: 'Continue with ChatGPT' })
    expect(button.closest('form')?.getAttribute('method')).toBe('post')
    expect(button.closest('form')?.getAttribute('action')).toBe('/api/chatgpt-plan/start')
  })

  it('shows connection and removes the callback outcome from the address bar', async () => {
    window.history.replaceState(null, '', '/?chatgpt=connected')
    respond('chatgpt_plan', true)
    render(<ChatGPTPlanSettings />)
    expect((await screen.findByRole('status')).textContent).toContain('ChatGPT wurde verbunden.')
    expect(screen.getByRole('button', { name: 'ChatGPT trennen' }).closest('form')?.getAttribute('action'))
      .toBe('/api/chatgpt-plan/disconnect')
    expect(window.location.search).toBe('')
  })

  it('does not show a login with the existing API-key mode', async () => {
    respond('api_key', false)
    const { container } = render(<ChatGPTPlanSettings />)
    await waitFor(() => expect(fetch).toHaveBeenCalled())
    expect(container.textContent).toBe('')
  })
})
