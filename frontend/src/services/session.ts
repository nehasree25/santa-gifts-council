const STORAGE_KEY = 'santa-gift-council-browser-session'
const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i

export function getBrowserSessionId(): string {
  const existing = window.localStorage.getItem(STORAGE_KEY)
  if (existing && UUID_PATTERN.test(existing)) {
    return existing
  }

  const browserSessionId = window.crypto.randomUUID()
  window.localStorage.setItem(STORAGE_KEY, browserSessionId)
  return browserSessionId
}
