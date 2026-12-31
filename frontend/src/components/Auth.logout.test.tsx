import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import React from 'react'
import api from '../services/api'
import { AuthProvider, useAuth } from './Auth'

const LogoutButton = () => {
  const { logout } = useAuth()
  return <button onClick={() => { void logout() }}>Logout</button>
}

describe('Auth logout token revocation', () => {
  const originalAdapter = api.defaults.adapter
  let calls: Array<{ url: string; headers: any }> = []

  beforeEach(() => {
    localStorage.setItem('token', 'logout-access-token')
    localStorage.setItem('refreshToken', 'logout-refresh-token')
    calls = []
    api.defaults.adapter = (async (config: any) => {
      const url = String(config.url || '')
      calls.push({ url, headers: config.headers })
      if (url.includes('/auth/me')) {
        return {
          data: {
            id: 1,
            username: 'admin',
            email: 'admin@example.com',
            role: 'admin',
            full_name: 'Administrator',
            groups: [],
            tenants: [{ id: 1, name: 'Default Tenant' }],
            tenant_id: 1,
          },
          status: 200,
          statusText: 'OK',
          headers: {},
          config,
        }
      }
      return { data: { success: true }, status: 200, statusText: 'OK', headers: {}, config }
    }) as any
  })

  afterEach(() => {
    api.defaults.adapter = originalAdapter
    localStorage.clear()
    delete api.defaults.headers.common['Authorization']
  })

  it('sends the access token on /auth/logout even though local storage is cleared immediately', async () => {
    render(<AuthProvider><LogoutButton /></AuthProvider>)
    fireEvent.click(screen.getByText('Logout'))
    await waitFor(() => {
      const logoutCall = calls.find((c) => c.url.includes('/auth/logout') && !c.url.includes('logout-refresh'))
      expect(logoutCall).toBeTruthy()
      const headers: any = logoutCall!.headers
      const auth = typeof headers?.get === 'function' ? headers.get('Authorization') : headers?.Authorization
      expect(auth).toBe('Bearer logout-access-token')
    })
    expect(localStorage.getItem('token')).toBeNull()
    expect(localStorage.getItem('refreshToken')).toBeNull()
  })
})
