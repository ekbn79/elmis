// Thin API client. The token is kept in memory and sessionStorage (cleared when the tab closes).
let token = null
try { token = sessionStorage.getItem('oh_token') } catch { /* storage unavailable */ }

export function setToken(t) {
  token = t
  try { t ? sessionStorage.setItem('oh_token', t) : sessionStorage.removeItem('oh_token') } catch { /* ignore */ }
}

export async function api(path, { method = 'GET', body, form } = {}) {
  const headers = {}
  if (token) headers.Authorization = `Bearer ${token}`
  let payload
  if (form) {
    payload = new URLSearchParams(form)
  } else if (body !== undefined) {
    headers['Content-Type'] = 'application/json'
    payload = JSON.stringify(body)
  }
  const res = await fetch(path, { method, headers, body: payload })
  const text = await res.text()
  const data = text ? JSON.parse(text) : null
  if (!res.ok) {
    const detail = data?.detail ?? data?.issue?.[0]?.diagnostics ?? res.statusText
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail))
  }
  return data
}
