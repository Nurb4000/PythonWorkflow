import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import axios from 'axios'
import api from './api'

/** Minimal adapter: /orders returns 401 unless it carries the new token. */
function makeAdapter() {
  const calls: string[] = []
  let refreshCalls = 0
  const adapter = async (config: any) => {
    const url = String(config.url || '')
    calls.push(url)
    if (url.includes('/auth/refresh')) {
      refreshCalls += 1
      const body = typeof config.data === 'string' ? config.data : JSON.stringify(config.data || {})
      if (body.includes('bad-refresh-token')) {
        const err: any = new Error('refresh failed')
        err.config = config
        err.response = { status: 401, data: { detail: 'bad refresh' } }
        return Promise.reject(err)
      }
      return { data: { access_token: 'new-token', refresh_token: 'new-refresh' }, status: 200, statusText: 'OK', headers: {}, config }
    }
    if (url.includes('/always-401')) {
      const err: any = new Error('unauthorized')
      err.config = config
      err.response = { status: 401, data: { detail: 'nope' } }
      return Promise.reject(err)
    }
    if (url.includes('/orders')) {
      const auth = String(config.headers?.Authorization || '')
      if (auth === 'Bearer new-token') {
        return { data: { ok: true }, status: 200, statusText: 'OK', headers: {}, config }
      }
      const err: any = new Error('expired')
      err.config = config
      err.response = { status: 401, data: { detail: 'expired' } }
      return Promise.reject(err)
    }
    return { data: {}, status: 200, statusText: 'OK', headers: {}, config }
  }
  return { adapter, calls, getRefreshCalls: () => refreshCalls, resetRefresh: () => { refreshCalls = 0 } }
}

describe('api client 401 refresh handling', () => {
  let mock: ReturnType<typeof makeAdapter>
  const originalApiAdapter = api.defaults.adapter
  const originalAxiosAdapter = axios.defaults.adapter

  beforeEach(() => {
    localStorage.clear()
    delete api.defaults.headers.common['Authorization']
    delete axios.defaults.headers.common['Authorization']
    localStorage.setItem('token', 'old-token')
    localStorage.setItem('refreshToken', 'refresh-token')
    mock = makeAdapter()
    api.defaults.adapter = mock.adapter as any
    axios.defaults.adapter = mock.adapter as any
    vi.spyOn(console, 'error').mockImplementation(() => {})
  })

  afterEach(() => {
    api.defaults.adapter = originalApiAdapter
    axios.defaults.adapter = originalAxiosAdapter
    delete api.defaults.headers.common['Authorization']
    delete axios.defaults.headers.common['Authorization']
    localStorage.clear()
    vi.restoreAllMocks()
  })

  it('refreshes the access token and retries the original request once', async () => {
    const res = await api.get('/orders')
    expect(res.status).toBe(200)
    expect(res.data).toEqual({ ok: true })
    expect(localStorage.getItem('token')).toBe('new-token')
    expect(localStorage.getItem('refreshToken')).toBe('new-refresh')
    expect(mock.getRefreshCalls()).toBe(1)
    // First /orders call, refresh call, retried /orders call.
    expect(mock.calls.filter((c) => c.includes('/orders')).length).toBe(2)
  })

  it('deduplicates concurrent refreshes for parallel 401 responses', async () => {
    const [a, b] = await Promise.all([api.get('/orders?n=1'), api.get('/orders?n=2')])
    expect(a.status).toBe(200)
    expect(b.status).toBe(200)
    expect(mock.getRefreshCalls()).toBe(1)
  })

  it('clears credentials when refresh fails', async () => {
    localStorage.setItem('refreshToken', 'bad-refresh-token')
    localStorage.setItem('token', 'old-token')
    await expect(api.get('/always-401')).rejects.toBeTruthy()
    expect(localStorage.getItem('token')).toBeNull()
    expect(localStorage.getItem('refreshToken')).toBeNull()
  })
})

describe('api client request headers', () => {
  const originalApiAdapter = api.defaults.adapter

  afterEach(() => {
    api.defaults.adapter = originalApiAdapter
    localStorage.clear()
    delete api.defaults.headers.common['Authorization']
  })

  const header = (headers: any, name: string) =>
    typeof headers?.get === 'function' ? headers.get(name) : headers?.[name]

  it('adds the stored bearer token and active tenant header', async () => {
    localStorage.setItem('token', 'stored-token')
    localStorage.setItem('activeTenantId', '7')
    let seen: any = null
    api.defaults.adapter = (async (config: any) => {
      seen = config
      return { data: {}, status: 200, statusText: 'OK', headers: {}, config }
    }) as any
    await api.get('/echo')
    expect(header(seen.headers, 'Authorization')).toBe('Bearer stored-token')
    expect(header(seen.headers, 'X-Tenant-Id')).toBe('7')
  })

  it('lets the browser set the multipart boundary for FormData uploads', async () => {
    let seen: any = null
    api.defaults.adapter = (async (config: any) => {
      seen = config
      return { data: {}, status: 200, statusText: 'OK', headers: {}, config }
    }) as any
    const fd = new FormData()
    fd.append('file', new Blob(['x']), 'a.txt')
    await api.post('/forms/upload', fd)
    expect(header(seen.headers, 'Content-Type')).toBe('multipart/form-data')
  })
})
