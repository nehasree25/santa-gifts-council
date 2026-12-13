export type ElfType = 'practical' | 'sentimental' | 'chaotic'

export interface GiftRecommendation {
  gift_id?: number
  elf_type: ElfType
  gift_name: string
  description: string
  estimated_price: number
  reasoning: string
  matched_interests: string[] | null
  why_it_is_special: string | null
}

export interface GiftHistoryRecommendation extends GiftRecommendation {
  gift_id: number
  image_url: string | null
}

export interface RecipientSummary {
  recipient_name: string
  relationship: string
  recipient_interests: string[]
  budget: number
  currency: string
  occasion: string
  additional_preferences: string | null
}

export interface DebateEntry {
  elf_type: ElfType
  statement: string
  defending_gift: string
  challenged_elf: ElfType
  challenge_reason: string
}

export interface AlternativeGiftReason {
  elf_type: ElfType
  gift_name: string
  reason: string
}

export interface SantaVerdict {
  winning_elf: ElfType
  winning_gift_name: string
  winning_gift_id?: number
  verdict_title: string
  verdict_reasoning: string
  why_this_gift_won: string
  why_other_gifts_were_not_selected: AlternativeGiftReason[]
  santa_message: string
}

export interface RecommendationResponse {
  session_id: number
  created_at: string
  recipient_name: string
  recipient: RecipientSummary
  recommendations: GiftRecommendation[]
  debate: DebateEntry[]
  debate_status: 'available' | 'unavailable'
  santa_verdict: SantaVerdict | null
  santa_verdict_status: 'available' | 'unavailable'
}

export interface GiftHistoryItem {
  session_id: number
  recipient_name: string
  relationship: string
  recipient_interests: string[]
  budget: number
  currency: string
  occasion: string
  created_at: string
  number_of_recommendations: number
  selected_gift_id: number | null
  selected_gift_name: string | null
  winning_elf: ElfType | null
  winning_gift_name: string | null
}

export interface GiftHistoryResponse {
  browser_session_id: string
  total: number
  items: GiftHistoryItem[]
}

export interface GiftHistoryDetail {
  session_id: number
  recipient_name: string
  relationship: string
  recipient_interests: string[]
  budget: number
  currency: string
  occasion: string
  additional_preferences: string | null
  created_at: string
  recommendations: GiftHistoryRecommendation[]
  debate: DebateEntry[]
  santa_verdict: (SantaVerdict & { winning_gift_id: number }) | null
  selection: {
    selected_gift_id: number
    selected_gift_name: string
    selected_at: string
  } | null
}

export type CouncilResult = RecommendationResponse | GiftHistoryDetail
