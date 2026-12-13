import { useRef, useState } from 'react'
import type { FormEvent } from 'react'
import {
  createRecommendations,
  getGiftHistory,
  getGiftHistoryDetail,
  retryGiftHistoryVerdict,
} from './services/api'
import { getBrowserSessionId } from './services/session'
import type {
  CouncilResult,
  ElfType,
  GiftHistoryDetail,
  GiftHistoryResponse,
  GiftRecommendation,
  RecommendationResponse,
  SantaVerdict,
} from './types'
import './App.css'

type Screen = 'home' | 'results' | 'history' | 'history-detail'

const ELF_META: Record<
  ElfType,
  { name: string; symbol: string; quality: string; theme: string; portrait: string }
> = {
  practical: {
    name: 'Practical Elf',
    symbol: '🧝‍♂️',
    quality: 'Useful, thoughtful, and made to last.',
    theme: 'practical',
    portrait: '/images/practical_elf.png',
  },
  sentimental: {
    name: 'Sentimental Elf',
    symbol: '🧝‍♀️',
    quality: 'A little meaning goes a long way.',
    theme: 'sentimental',
    portrait: '/images/senetimental_elf.png',
  },
  chaotic: {
    name: 'Chaotic Elf',
    symbol: '🧝',
    quality: 'Unexpected, delightful, and still giftable.',
    theme: 'chaotic',
    portrait: '/images/chaotic_elf.png',
  },
}

function formatBudget(value: number, currency: string): string {
  try {
    return new Intl.NumberFormat(undefined, {
      style: 'currency',
      currency,
      maximumFractionDigits: 2,
    }).format(value)
  } catch {
    return `${currency} ${value.toLocaleString()}`
  }
}

function formatDate(value: string): string {
  const timestamp = /(?:Z|[+-]\d{2}:\d{2})$/i.test(value) ? value : `${value}Z`
  const date = new Date(timestamp)
  if (Number.isNaN(date.getTime())) {
    return value
  }
  return new Intl.DateTimeFormat(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    timeZoneName: 'short',
  }).format(date)
}

function ErrorNotice({ message }: { message: string }) {
  return (
    <div className="error-notice" role="alert">
      <span aria-hidden="true">✦</span>
      {message}
    </div>
  )
}

function RecommendationCard({
  recommendation,
  currency,
  winner,
  index,
}: {
  recommendation: GiftRecommendation
  currency: string
  winner: boolean
  index: number
}) {
  const elf = ELF_META[recommendation.elf_type]

  return (
    <article
      className={`recommendation-card elf-card elf-card--${elf.theme}${winner ? ' recommendation-card--winner' : ''}`}
      style={{ animationDelay: `${index * 100}ms` }}
    >
      <div className="recommendation-card-top">
        <span className={`elf-pill elf-pill--${elf.theme}`}>
          <span aria-hidden="true">{elf.symbol}</span>
          {elf.name}
        </span>
        {winner && <span className="winner-tag">Santa&apos;s choice ✦</span>}
      </div>
      <div className={`elf-character elf-character--${elf.theme}`} aria-hidden="true">
        <img src={elf.portrait} alt="" loading="lazy" />
        {recommendation.elf_type === 'sentimental' && (
          <span className="elf-heart-sparkle">♡</span>
        )}
      </div>
      <div className="recommendation-copy">
        <div className="gift-heading-row">
          <h3>{recommendation.gift_name}</h3>
          <span className="gift-price">
            {formatBudget(recommendation.estimated_price, currency)}
          </span>
        </div>
        <p className="gift-description">{recommendation.description}</p>
        <div className="gift-detail">
          <span className="detail-label">The reasoning</span>
          <p>{recommendation.reasoning}</p>
        </div>
        <div className="gift-detail">
          <span className="detail-label">Matched interests</span>
          <p>
            {recommendation.matched_interests === null
              ? 'Not included in the saved response.'
              : recommendation.matched_interests.join(' · ')}
          </p>
        </div>
        <div className="gift-detail">
          <span className="detail-label">Why it is special</span>
          <p>
            {recommendation.why_it_is_special ??
              'This detail was not saved for this recommendation.'}
          </p>
        </div>
      </div>
    </article>
  )
}

function SantaVerdictPanel({
  verdict,
}: {
  verdict: SantaVerdict
}) {
  const elf = ELF_META[verdict.winning_elf]

  return (
    <section className="verdict-panel" aria-labelledby="verdict-heading">
      <div className="verdict-decorations" aria-hidden="true">
        <img className="verdict-decoration verdict-decoration--balls" src="/images/balls.png" alt="" />
        <img className="verdict-decoration verdict-decoration--lamp" src="/images/lamp.png" alt="" />
      </div>
      <div className="verdict-garland" aria-hidden="true">
        ✦　❄　✦　❄　✦
      </div>
      <div className="verdict-layout">
        <div className="verdict-globe" role="img" aria-label="A glowing Christmas snow globe">
          <span className="globe-halo" aria-hidden="true" />
          <span className="globe-ring" aria-hidden="true" />
          <img className="globe-image" src="/images/globe.png" alt="" />
          <span className="globe-sparkle globe-sparkle--left" aria-hidden="true">
            ✧
          </span>
          <span className="globe-sparkle globe-sparkle--right" aria-hidden="true">
            ✦
          </span>
        </div>
        <div className="verdict-copy">
          <p className="eyebrow eyebrow--gold">Santa has made his decision</p>
          <h2 id="verdict-heading">{verdict.verdict_title}</h2>
          <p className="verdict-message">{verdict.santa_message}</p>
          <p className="verdict-reasoning">{verdict.verdict_reasoning}</p>
          <div className="winner-identity">
            <span className="winner-elf-icon" aria-hidden="true">
              {elf.symbol}
            </span>
            <span>
              <span className="winner-elf-label">{elf.name} wins with</span>
              <strong>{verdict.winning_gift_name}</strong>
            </span>
          </div>
          <div className="winner-why">
            <span className="detail-label detail-label--gold">Why this gift won</span>
            <p>{verdict.why_this_gift_won}</p>
          </div>
        </div>
        <div className="verdict-gift">
          <div className="verdict-gift-frame">
            <span className="verdict-gift-kicker">Santa&apos;s selection</span>
            <strong>{verdict.winning_gift_name}</strong>
          </div>
          <div className="winner-stamp">THE WINNER</div>
        </div>
      </div>
      {verdict.why_other_gifts_were_not_selected.length > 0 && (
        <div className="other-gifts">
          <span className="detail-label detail-label--gold">The other lovely ideas</span>
          <div className="other-gifts-list">
            {verdict.why_other_gifts_were_not_selected.map((alternative) => (
              <p key={`${alternative.elf_type}-${alternative.gift_name}`}>
                <strong>{alternative.gift_name}</strong>
                <span>{alternative.reason}</span>
              </p>
            ))}
          </div>
        </div>
      )}
      <div className="verdict-garland verdict-garland--bottom" aria-hidden="true">
        ✧　✦　❄　✦　✧
      </div>
    </section>
  )
}

function DebateSection({
  entries,
}: {
  entries: RecommendationResponse['debate']
}) {
  return (
    <section className="debate-section">
      <div className="section-heading">
        <p className="eyebrow">From the council floor</p>
        <h2>A little friendly elf debate</h2>
        <p>These are the arguments returned by the gift council.</p>
      </div>
      <div className="debate-grid">
        {entries.map((entry, index) => {
          const elf = ELF_META[entry.elf_type]
          return (
            <article
              className={`debate-card debate-card--${elf.theme}`}
              key={`${entry.elf_type}-${entry.defending_gift}`}
              style={{ animationDelay: `${index * 100}ms` }}
            >
              <div className="debate-author">
                <span aria-hidden="true">{elf.symbol}</span>
                <strong>{elf.name}</strong>
              </div>
              <p className="debate-defending">
                Defending <strong>{entry.defending_gift}</strong>
              </p>
              <blockquote>{entry.statement}</blockquote>
              <div className="debate-challenge">
                <span>Challenge to {ELF_META[entry.challenged_elf].name}</span>
                <p>{entry.challenge_reason}</p>
              </div>
            </article>
          )
        })}
      </div>
    </section>
  )
}

function CouncilResults({
  result,
  onNewCouncil,
  historyMode = false,
  onBack,
  onRetryVerdict,
  retryingVerdict = false,
  retryVerdictError = '',
}: {
  result: CouncilResult
  onNewCouncil: () => void
  historyMode?: boolean
  onBack?: () => void
  onRetryVerdict?: (sessionId: number) => void
  retryingVerdict?: boolean
  retryVerdictError?: string
}) {
  const recipient = 'recipient' in result ? result.recipient : result
  const verdict = result.santa_verdict

  return (
    <div className="results-page page-enter">
      <div className="results-toolbar">
        {historyMode && onBack && (
          <button className="text-button" type="button" onClick={onBack}>
            ← Back to history
          </button>
        )}
        <button className="button button--light" type="button" onClick={onNewCouncil}>
          <span aria-hidden="true">＋</span> New council
        </button>
      </div>

      <header className="results-intro">
        <h1>A gift for {result.recipient_name}</h1>
        <p>
          For {recipient.relationship.toLowerCase()} · {recipient.occasion} ·{' '}
          {formatBudget(recipient.budget, recipient.currency)}
        </p>
        <p className="result-timestamp">
          Created{' '}
          <time dateTime={result.created_at}>{formatDate(result.created_at)}</time>
        </p>
        <div className="interest-row">
          {recipient.recipient_interests.map((interest) => (
            <span className="interest-chip" key={interest}>
              {interest}
            </span>
          ))}
        </div>
      </header>

      {verdict ? (
        <SantaVerdictPanel verdict={verdict} />
      ) : (
        <section className="verdict-unavailable" aria-live="polite">
          <span className="unavailable-santa" aria-hidden="true">
            🎅
          </span>
          <div>
            <p className="eyebrow">Santa&apos;s final word</p>
            <h2>The verdict is unavailable</h2>
            <p>
              The saved response does not contain Santa&apos;s verdict. The recommendations
              below are still here for you to review.
            </p>
            {result.debate.length === 3 && onRetryVerdict && (
              <div className="verdict-retry-actions">
                {retryVerdictError && (
                  <p className="verdict-retry-error" role="alert">
                    {retryVerdictError}
                  </p>
                )}
                <button
                  className="button button--light"
                  type="button"
                  disabled={retryingVerdict}
                  onClick={() => onRetryVerdict(result.session_id)}
                >
                  {retryingVerdict ? 'Asking Santa again…' : 'Retry Santa verdict'}
                </button>
              </div>
            )}
          </div>
        </section>
      )}

      <section className="recommendations-section">
        <div className="section-heading section-heading--row">
          <div>
            <p className="eyebrow">Three perspectives, one thoughtful shortlist</p>
            <h2>The elves&apos; recommendations</h2>
          </div>
          <span className="recommendation-count">
            {result.recommendations.length} gifts considered
          </span>
        </div>
        <div className="recommendation-grid">
          {result.recommendations.map((recommendation, index) => (
            <RecommendationCard
              key={`${recommendation.gift_id ?? recommendation.elf_type}-${recommendation.gift_name}`}
              recommendation={recommendation}
              currency={recipient.currency}
              winner={
                verdict?.winning_elf === recommendation.elf_type &&
                verdict.winning_gift_name === recommendation.gift_name
              }
              index={index}
            />
          ))}
        </div>
      </section>

      {result.debate.length > 0 && <DebateSection entries={result.debate} />}
    </div>
  )
}

function GiftHistoryPage({
  browserSessionId,
  history,
  loading,
  error,
  loadingMore,
  onOpenSession,
  onLoadMore,
  onNewCouncil,
}: {
  browserSessionId: string
  history: GiftHistoryResponse | null
  loading: boolean
  error: string
  loadingMore: boolean
  onOpenSession: (sessionId: number) => void
  onLoadMore: () => void
  onNewCouncil: () => void
}) {
  return (
    <section className="history-page page-enter">
      <div className="history-heading">
        <div>
          <p className="eyebrow">Your private little archive</p>
          <h1>Gift history</h1>
          <p>Saved councils from this browser, gathered under its anonymous session.</p>
        </div>
        <button className="button button--light" type="button" onClick={onNewCouncil}>
          <span aria-hidden="true">＋</span> Start a new council
        </button>
      </div>

      {loading && (
        <div className="loading-state" role="status">
          <span className="loading-star" aria-hidden="true">✦</span>
          <p>Opening the keepsake box…</p>
        </div>
      )}
      {error && <ErrorNotice message={error} />}

      {!loading && !error && history?.items.length === 0 && (
        <div className="empty-history">
          <span className="empty-history-icon" aria-hidden="true">
            <img src="/images/single_red_gift.png" alt="" />
          </span>
          <h2>No saved councils yet</h2>
          <p>Your gift-finding sessions will appear here after the backend saves them.</p>
          <button className="button button--primary" type="button" onClick={onNewCouncil}>
            Find a thoughtful gift
          </button>
        </div>
      )}

      {!loading && history && history.items.length > 0 && (
        <>
          <div className="history-summary">
            <span>{history.total} saved {history.total === 1 ? 'session' : 'sessions'}</span>
            <span className="history-session-id">
              Browser ID · {browserSessionId.slice(0, 8)}…
            </span>
          </div>
          <div className="history-list">
            {history.items.map((item, index) => (
              <button
                className="history-card"
                key={item.session_id}
                type="button"
                onClick={() => onOpenSession(item.session_id)}
                style={{ animationDelay: `${index * 60}ms` }}
              >
                <span className="history-card-art" aria-hidden="true">
                  <img src="/images/single_red_gift.png" alt="" />
                </span>
                <span className="history-card-main">
                  <span className="history-card-topline">
                    <strong>{item.recipient_name}</strong>
                    <time dateTime={item.created_at}>{formatDate(item.created_at)}</time>
                  </span>
                  <span className="history-card-meta">
                    {item.relationship} · {item.occasion} ·{' '}
                    {formatBudget(item.budget, item.currency)}
                  </span>
                  <span className="history-card-winner">
                    {item.winning_gift_name ? (
                      <>
                        <span aria-hidden="true">✦</span> Santa chose{' '}
                        <strong>{item.winning_gift_name}</strong>
                        {item.winning_elf && (
                          <span> · {ELF_META[item.winning_elf].name}</span>
                        )}
                      </>
                    ) : (
                      'Santa’s verdict was not saved for this session.'
                    )}
                  </span>
                </span>
                <span className="history-card-count">
                  {item.number_of_recommendations} gifts
                  <span aria-hidden="true"> →</span>
                </span>
              </button>
            ))}
          </div>
          {history.items.length < history.total && (
            <div className="load-more-wrap">
              <button
                className="button button--light"
                type="button"
                onClick={onLoadMore}
                disabled={loadingMore}
              >
                {loadingMore ? 'Gathering more…' : 'Load more memories'}
              </button>
            </div>
          )}
        </>
      )}
    </section>
  )
}

function App() {
  const [browserSessionId] = useState(getBrowserSessionId)
  const [screen, setScreen] = useState<Screen>('home')
  const [result, setResult] = useState<CouncilResult | null>(null)
  const [history, setHistory] = useState<GiftHistoryResponse | null>(null)
  const [detail, setDetail] = useState<GiftHistoryDetail | null>(null)
  const [historyError, setHistoryError] = useState('')
  const [formError, setFormError] = useState('')
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [isLoadingHistory, setIsLoadingHistory] = useState(false)
  const [isLoadingMore, setIsLoadingMore] = useState(false)
  const [isLoadingDetail, setIsLoadingDetail] = useState(false)
  const [isRetryingVerdict, setIsRetryingVerdict] = useState(false)
  const [retryVerdictError, setRetryVerdictError] = useState('')
  const [recipientName, setRecipientName] = useState('')
  const [relationship, setRelationship] = useState('')
  const [interestInput, setInterestInput] = useState('')
  const [budgetInput, setBudgetInput] = useState('75')
  const [currency, setCurrency] = useState('USD')
  const [occasion, setOccasion] = useState('Christmas')
  const [preferences, setPreferences] = useState('')
  const submitLock = useRef(false)
  const historyLock = useRef(false)
  const detailLock = useRef(false)
  const verdictRetryLock = useRef(false)
  const paginationLock = useRef(false)

  const startNewCouncil = () => {
    setScreen('home')
    setResult(null)
    setDetail(null)
    setFormError('')
    setRetryVerdictError('')
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }

  const openHistory = async () => {
    if (historyLock.current) return
    historyLock.current = true
    setScreen('history')
    setHistoryError('')
    setIsLoadingHistory(true)
    setHistory(null)
    try {
      const savedHistory = await getGiftHistory(browserSessionId)
      setHistory(savedHistory)
    } catch (error) {
      setHistoryError(
        error instanceof Error ? error.message : 'Gift history could not be loaded.',
      )
    } finally {
      setIsLoadingHistory(false)
      historyLock.current = false
    }
  }

  const loadMoreHistory = async () => {
    if (
      !history ||
      paginationLock.current ||
      history.items.length >= history.total
    ) {
      return
    }
    paginationLock.current = true
    setIsLoadingMore(true)
    setHistoryError('')
    try {
      const nextPage = await getGiftHistory(
        browserSessionId,
        20,
        history.items.length,
      )
      setHistory((previous) =>
        previous
          ? { ...nextPage, items: [...previous.items, ...nextPage.items] }
          : nextPage,
      )
    } catch (error) {
      setHistoryError(
        error instanceof Error ? error.message : 'More history could not be loaded.',
      )
    } finally {
      setIsLoadingMore(false)
      paginationLock.current = false
    }
  }

  const openHistoryDetail = async (sessionId: number) => {
    if (detailLock.current) return
    detailLock.current = true
    setScreen('history-detail')
    setDetail(null)
    setHistoryError('')
    setRetryVerdictError('')
    setIsLoadingDetail(true)
    try {
      const savedDetail = await getGiftHistoryDetail(browserSessionId, sessionId)
      setDetail(savedDetail)
    } catch (error) {
      setHistoryError(
        error instanceof Error ? error.message : 'This saved session could not be opened.',
      )
    } finally {
      setIsLoadingDetail(false)
      detailLock.current = false
    }
  }

  const retryVerdict = async (sessionId: number) => {
    if (verdictRetryLock.current) return
    verdictRetryLock.current = true
    setIsRetryingVerdict(true)
    setRetryVerdictError('')
    try {
      const updatedDetail = await retryGiftHistoryVerdict(
        browserSessionId,
        sessionId,
      )
      setDetail(updatedDetail)
      setResult((current) =>
        current?.session_id === sessionId ? updatedDetail : current,
      )
      setHistory((current) =>
        current
          ? {
              ...current,
              items: current.items.map((item) =>
                item.session_id === sessionId && updatedDetail.santa_verdict
                  ? {
                      ...item,
                      winning_elf: updatedDetail.santa_verdict.winning_elf,
                      winning_gift_name:
                        updatedDetail.santa_verdict.winning_gift_name,
                    }
                  : item,
              ),
            }
          : current,
      )
    } catch (error) {
      setRetryVerdictError(
        error instanceof Error
          ? error.message
          : 'Santa could not generate a verdict. Please try again.',
      )
    } finally {
      setIsRetryingVerdict(false)
      verdictRetryLock.current = false
    }
  }

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (submitLock.current) return

    const interests = interestInput
      .split(',')
      .map((interest) => interest.trim())
      .filter(Boolean)
    const budget = Number(budgetInput)
    if (interests.length === 0) {
      setFormError('Add at least one interest so the elves know where to begin.')
      return
    }
    if (!Number.isFinite(budget) || budget <= 0) {
      setFormError('Enter a budget greater than zero.')
      return
    }

    submitLock.current = true
    setIsSubmitting(true)
    setFormError('')
    setRetryVerdictError('')
    try {
      const response = await createRecommendations({
        browser_session_id: browserSessionId,
        recipient_name: recipientName.trim(),
        relationship: relationship.trim(),
        recipient_interests: interests,
        budget,
        currency: currency.trim().toUpperCase(),
        occasion: occasion.trim(),
        additional_preferences: preferences.trim() || null,
      })
      setResult(response)
      setScreen('results')
      window.scrollTo({ top: 0, behavior: 'smooth' })
    } catch (error) {
      setFormError(
        error instanceof Error
          ? error.message
          : 'The gift council could not complete its recommendations.',
      )
    } finally {
      setIsSubmitting(false)
      submitLock.current = false
    }
  }

  const visibleResult = screen === 'history-detail' ? detail : result

  return (
    <div className="app-shell">
      <div className="snowfall" aria-hidden="true">
        <span>✦</span><span>·</span><span>✧</span><span>·</span><span>❄</span>
        <span>·</span><span>✦</span><span>·</span><span>✧</span><span>·</span>
        <span>❄</span><span>·</span><span>✦</span><span>·</span>
      </div>
      <header className="site-header">
        <button className="brand" type="button" onClick={startNewCouncil}>
          <span className="brand-mark" aria-hidden="true">
            <img src="/images/single_red_gift.png" alt="" />
          </span>
          <span>Santa&apos;s <strong>Gift Council</strong></span>
        </button>
        <nav className="main-nav" aria-label="Main navigation">
          <button
            className={screen === 'home' ? 'nav-link nav-link--active' : 'nav-link'}
            type="button"
            onClick={startNewCouncil}
          >
            New council
          </button>
          <button
            className={screen === 'history' || screen === 'history-detail' ? 'nav-link nav-link--active' : 'nav-link'}
            type="button"
            onClick={openHistory}
          >
            Gift history
          </button>
        </nav>
        <span className="header-holly" aria-hidden="true">❋</span>
      </header>

      <main>
        {screen === 'home' && (
          <section className="home-page page-enter">
            <div className="home-hero">
              <div className="hero-copy">
                <p className="eyebrow"><span aria-hidden="true">✧</span> A little wonder goes a long way</p>
                <h1>
                  Find the gift
                  <span>that feels like magic.</span>
                </h1>
                <p className="hero-lede">
                  Three elves, three very different perspectives, and one final
                  decision from Santa himself.
                </p>
                <div className="elf-roster" aria-label="Meet the three elves">
                  {(Object.keys(ELF_META) as ElfType[]).map((elfType) => (
                    <div className={`roster-item roster-item--${elfType}`} key={elfType}>
                      <span className="roster-portrait">
                        <img
                          src={ELF_META[elfType].portrait}
                          alt={`${ELF_META[elfType].name} character`}
                        />
                      </span>
                      <span>
                        <small>{ELF_META[elfType].quality}</small>
                      </span>
                    </div>
                  ))}
                </div>
              </div>

              <section className="form-section" aria-labelledby="form-heading">
                <div className="form-decorations" aria-hidden="true">
                  <img className="form-decoration form-decoration--bells" src="/images/balls.png" alt="" />
                  <img className="form-decoration form-decoration--sticks" src="/images/sticks.png" alt="" />
                </div>
                <img className="form-decoration form-decoration--ship" src="/images/gifts_ship.png" alt="" />
                <img className="form-decoration form-decoration--tree" src="/images/tree.png" alt="" />
                <div className="form-intro">
                  <h2 id="form-heading">
                    <span className="form-heading-gift" aria-hidden="true">
                      <img src="/images/single_red_gift.png" alt="" />
                    </span>
                    Tell us who you&apos;re gifting for
                  </h2>
                  <p>The more you share, the more personal the council can be.</p>
                </div>
                <form className="recipient-form" onSubmit={handleSubmit}>
                  <div className="form-grid">
                    <label className="field field--name">
                      <span><i aria-hidden="true">♙</i>Their name</span>
                      <input
                        autoComplete="off"
                        maxLength={255}
                        placeholder="e.g. Alex"
                        required
                        value={recipientName}
                        onChange={(event) => setRecipientName(event.target.value)}
                      />
                    </label>
                    <label className="field field--relationship">
                      <span><i aria-hidden="true">♧</i>Your relationship</span>
                      <input
                        maxLength={100}
                        placeholder="e.g. Sister, best friend"
                        required
                        value={relationship}
                        onChange={(event) => setRelationship(event.target.value)}
                      />
                    </label>
                    <label className="field field--wide field--interests">
                      <span><i aria-hidden="true">♥</i>What are they into?</span>
                      <input
                        placeholder="Gardening, jazz, slow Sunday mornings…"
                        required
                        value={interestInput}
                        onChange={(event) => setInterestInput(event.target.value)}
                      />
                      <small>Separate a few interests with commas.</small>
                    </label>
                    <label className="field field--budget">
                      <span><i aria-hidden="true">▣</i>Your budget</span>
                      <div className="input-with-prefix">
                        <input
                          min="0.01"
                          required
                          step="0.01"
                          type="number"
                          value={budgetInput}
                          onChange={(event) => setBudgetInput(event.target.value)}
                        />
                        <span>{currency || 'USD'}</span>
                      </div>
                    </label>
                    <label className="field field--currency">
                      <span><i aria-hidden="true">◉</i>Currency code</span>
                      <input
                        maxLength={10}
                        required
                        value={currency}
                        onChange={(event) => setCurrency(event.target.value)}
                      />
                    </label>
                    <label className="field field--occasion">
                      <span><i aria-hidden="true">▦</i>Occasion</span>
                      <input
                        maxLength={100}
                        required
                        value={occasion}
                        onChange={(event) => setOccasion(event.target.value)}
                      />
                    </label>
                    <label className="field field--wide field--preferences">
                      <span><i aria-hidden="true">☏</i>Any extra wishes?</span>
                      <textarea
                        maxLength={1000}
                        placeholder="A color they love, something to avoid, or a tiny clue…"
                        rows={3}
                        value={preferences}
                        onChange={(event) => setPreferences(event.target.value)}
                      />
                    </label>
                  </div>

                  {formError && <ErrorNotice message={formError} />}
                  <div className="form-submit-row">
                    <span className="privacy-note">
                      <span aria-hidden="true">❄</span> Your history stays with this browser.
                    </span>
                    <button className="button button--primary button--large" disabled={isSubmitting}>
                      {isSubmitting ? (
                        <>
                          <span className="button-spinner" aria-hidden="true" />
                          The elves are thinking…
                        </>
                      ) : (
                        <>Convene the elves <span aria-hidden="true">↗</span></>
                      )}
                    </button>
                  </div>
                </form>
              </section>

              <div className="hero-decorations" aria-hidden="true">
                <img className="hero-decoration hero-decoration--board" src="/images/gift_council_board.png" alt="" />
                <span className="hero-twinkle hero-twinkle--one">✦</span>
                <span className="hero-twinkle hero-twinkle--two">✧</span>
                <span className="hero-twinkle hero-twinkle--three">✦</span>
              </div>

              <div className="holiday-endcap">
                <img className="endcap-decoration endcap-decoration--lamp" src="/images/lamp.png" alt="" />
                <blockquote className="endcap-quote">
                  “The best gifts are wrapped in thoughtfulness.”
                </blockquote>
                <span className="endcap-sparkle endcap-sparkle--one" aria-hidden="true">✧</span>
                <span className="endcap-sparkle endcap-sparkle--two" aria-hidden="true">✦</span>
              </div>
            </div>
          </section>
        )}

        {screen === 'results' && result && (
          <CouncilResults
            result={result}
            onNewCouncil={startNewCouncil}
            onRetryVerdict={retryVerdict}
            retryingVerdict={isRetryingVerdict}
            retryVerdictError={retryVerdictError}
          />
        )}

        {screen === 'history' && (
          <GiftHistoryPage
            browserSessionId={browserSessionId}
            history={history}
            loading={isLoadingHistory}
            error={historyError}
            loadingMore={isLoadingMore}
            onOpenSession={openHistoryDetail}
            onLoadMore={loadMoreHistory}
            onNewCouncil={startNewCouncil}
          />
        )}

        {screen === 'history-detail' && (
          <>
            {isLoadingDetail && (
              <div className="loading-state page-enter" role="status">
                <span className="loading-star" aria-hidden="true">✦</span>
                <p>Unwrapping the saved council…</p>
              </div>
            )}
            {historyError && <ErrorNotice message={historyError} />}
            {visibleResult && (
              <CouncilResults
                result={visibleResult}
                onNewCouncil={startNewCouncil}
                historyMode
                onBack={() => setScreen('history')}
                onRetryVerdict={retryVerdict}
                retryingVerdict={isRetryingVerdict}
                retryVerdictError={retryVerdictError}
              />
            )}
          </>
        )}
      </main>

      {screen !== 'home' && (
        <footer className="site-footer">
          <span>✦</span> Made for the joy of giving <span>✦</span>
        </footer>
      )}
    </div>
  )
}

export default App
