import type {
  GiftHistoryDetail,
  GiftHistoryResponse,
  RecommendationResponse,
} from '../types'

const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL ?? 'http://127.0.0.1:8000'
).replace(/\/+$/, '')

export interface RecommendationRequest {
  browser_session_id: string
  recipient_name: string
  relationship: string
  recipient_interests: string[]
  budget: number
  currency: string
  occasion: string
  additional_preferences: string | null
}

function getErrorMessage(payload: unknown, status: number): string {
  if (typeof payload === 'object' && payload !== null && 'detail' in payload) {
    const detail = payload.detail
    if (typeof detail === 'string') {
      return detail
    }
    if (Array.isArray(detail)) {
      return detail
        .map((item) =>
          typeof item === 'object' &&
          item !== null &&
          'msg' in item &&
          typeof item.msg === 'string'
            ? item.msg
            : 'The request could not be validated.',
        )
        .join(' ')
    }
  }
  return `The backend returned an unexpected response (${status}).`
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers)
  if (init?.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  let response: Response
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      headers,
    })
  } catch {
    throw new Error(
      'Could not reach the gift council. Check that the backend is running and VITE_API_BASE_URL is correct.',
    )
  }

  let payload: unknown
  try {
    payload = await response.json()
  } catch {
    payload = null
  }

  if (!response.ok) {
    throw new Error(getErrorMessage(payload, response.status))
  }
  if (payload === null) {
    throw new Error('The backend returned an empty response.')
  }
  return payload as T
}

export function createRecommendations(
  payload: RecommendationRequest,
): Promise<RecommendationResponse> {
  return request('/api/gifts/recommend/', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function getGiftHistory(
  browserSessionId: string,
  limit = 20,
  offset = 0,
): Promise<GiftHistoryResponse> {
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  })
  return request(
    `/api/gifts/history/${encodeURIComponent(browserSessionId)}?${params.toString()}`,
  )
}

export function getGiftHistoryDetail(
  browserSessionId: string,
  sessionId: number,
): Promise<GiftHistoryDetail> {
  return request(
    `/api/gifts/history/${encodeURIComponent(browserSessionId)}/${sessionId}`,
  )
}

export function retryGiftHistoryVerdict(
  browserSessionId: string,
  sessionId: number,
): Promise<GiftHistoryDetail> {
  return request(
    `/api/gifts/history/${encodeURIComponent(browserSessionId)}/${sessionId}/verdict/retry`,
    { method: 'POST' },
  )
}
