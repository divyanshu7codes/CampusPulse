import { useEffect, useState } from 'react'
import { Camera, FileText, Fingerprint, Handshake, KeyRound, Lock, MailCheck, MapPin, PackageOpen, ScanSearch, Search, ShieldCheck, UserCheck } from 'lucide-react'
import { HeroVisual } from '../components/landing/HeroVisual'
import { LinkButton } from '../components/ui/Button'
import { Skeleton } from '../components/ui/Feedback'
import { CONTEXT_SIGNALS, ITEM_SIGNALS, MATCH_WEIGHTS, SIGNAL_LABEL } from '../lib/items'
import { api, CollegeStats } from '../api'
import { Link } from '../lib/router'
import { useApp } from '../state/AppState'

const STEPS = [
  { icon: FileText, title: 'Report', text: 'Post what you lost or found with a photo, the place on a map, and when it happened.' },
  { icon: ScanSearch, title: 'AI matches', text: 'Each report is compared with reports of the opposite kind, and likely matches are ranked with a reason for every score.' },
  { icon: ShieldCheck, title: 'Verified claim', text: 'The owner answers the finder’s private question. The answer is checked privately and never shown.' },
  { icon: Handshake, title: 'Reunited', text: 'The finder approves the claim, sees the owner’s contact details, and the report is marked as returned.' },
]

function ValueStrip() {
  // Counts are per college and members-only; guests see placeholders, never another college's numbers.
  const { user, sessionLoading } = useApp()
  const [counts, setCounts] = useState<CollegeStats | null>(null)
  const [countsError, setCountsError] = useState(false)
  useEffect(() => {
    setCounts(null)
    setCountsError(false)
    if (!user) return
    let active = true
    api.stats().then(next => { if (active) setCounts(next) }).catch(() => { if (active) setCountsError(true) })
    return () => { active = false }
  }, [user?.id])
  const loading = sessionLoading || (Boolean(user) && !counts && !countsError)
  const hidden = !user || countsError
  const stats = [
    { value: counts?.open_lost ?? 0, label: 'open lost reports' },
    { value: counts?.open_found ?? 0, label: 'found items waiting for their owner' },
    { value: counts?.returned ?? 0, label: 'items returned through a verified claim' },
  ]
  return (
    <section className="value-strip" aria-labelledby="value-title">
      <div className="container value-inner">
        <h2 id="value-title" className="sr-only">CampusPulse right now</h2>
        <dl className="value-list">
          {stats.map(stat => (
            <div key={stat.label} className="value-item">
              <dt>{stat.label}</dt>
              <dd>{loading ? <Skeleton style={{ width: 56, height: 34 }} /> : hidden ? '–' : stat.value}</dd>
            </div>
          ))}
          <div className="value-item">
            <dt>signals compared for every match</dt>
            <dd>8</dd>
          </div>
        </dl>
        <p className="value-note">
          {!user
            ? 'Sign in to see live counts for your college.'
            : countsError
              ? 'Live counts are unavailable right now.'
              : `Counted live from reports at ${user.college.name}.`}
        </p>
      </div>
    </section>
  )
}

export default function Landing() {
  const { user } = useApp()
  return (
    <div className="landing">
      <section className="hero">
        <div className="container hero-grid">
          <div className="hero-copy">
            <h1 className="hero-title">
              <span>Lost something on campus?</span>
              <span>CampusPulse helps you find it faster.</span>
            </h1>
            <p className="hero-lede">
              Report what you lost or found. CampusPulse compares photos, descriptions, places and times to surface likely matches, then returns the item through a private, verified claim.
            </p>
            <div className="hero-ctas">
              <LinkButton to="/report/lost" size="lg" icon={<Search size={18} aria-hidden="true" />}>Report lost item</LinkButton>
              <LinkButton to="/report/found" size="lg" variant="secondary" icon={<PackageOpen size={18} aria-hidden="true" />}>Report found item</LinkButton>
            </div>
            <p className="hero-sub">
              {user
                ? <>Or <Link to="/browse">browse recent reports</Link> at {user.college.name}.</>
                : <>Already a member? <Link to="/login">Sign in</Link> to browse your college’s reports.</>}
            </p>
          </div>
          <HeroVisual />
        </div>
      </section>

      <ValueStrip />

      <section id="how-it-works" className="section">
        <div className="container">
          <div className="section-intro">
            <h2>From “I lost it” to “got it back” in four steps</h2>
            <p>Owners and finders use the same simple flow. Nobody has to post their phone number on a notice board.</p>
          </div>
          <ol className="steps">
            {STEPS.map((step, index) => (
              <li key={step.title} className="step">
                <span className="step-num" aria-hidden="true">{index + 1}</span>
                <step.icon size={22} strokeWidth={1.7} className="step-icon" aria-hidden="true" />
                <h3>{step.title}</h3>
                <p>{step.text}</p>
              </li>
            ))}
          </ol>
        </div>
      </section>

      <section id="matching" className="section section-tinted">
        <div className="container matching-grid">
          <div className="matching-copy">
            <h2>Matches that explain themselves</h2>
            <p>
              Every possible match comes with a score and the reasons behind it. The score is two parts: how alike the items themselves are (photo, description, brand text, colour) and the context (category, place and time). Context alone can never make a strong match.
            </p>
            <p className="matching-small">
              If a signal can’t be measured, for example when one report has no photo, it is left out and the other signals in its group share its weight. Nothing is guessed, and serial numbers or text read from photos are never shown.
            </p>
          </div>
          <div className="weight-panel" aria-labelledby="weights-title">
            <h3 id="weights-title">Initial matching weights</h3>
            {([['item', 'Item similarity', ITEM_SIGNALS], ['context', 'Context', CONTEXT_SIGNALS]] as const).map(([group, label, keys]) => (
              <div key={group} className="weight-group">
                <p className="weight-group-head"><span>{label}</span><span>{Math.round(MATCH_WEIGHTS.groups[group] * 100)}% of the score</span></p>
                <ul className="weight-list">
                  {keys.map(key => (
                    <li key={key}>
                      <span className="weight-name">{SIGNAL_LABEL[key]}</span>
                      <span className="weight-track" aria-hidden="true"><span style={{ width: `${MATCH_WEIGHTS[group][key] * 100}%` }} /></span>
                      <span className="weight-value">{Math.round(MATCH_WEIGHTS[group][key] * 100)}%</span>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
            <p className="weight-foot">Shares within each group. These are starting weights chosen by reasoning about each signal, not trained or calibrated on real matches. An exact serial-number match lifts item similarity to at least 90%.</p>
          </div>
        </div>
        <div className="container features">
          <article className="feature">
            <Camera size={22} strokeWidth={1.7} aria-hidden="true" />
            <h3>Visual similarity</h3>
            <p>Add a photo and it is compared with photos on other reports by colour, shape and layout, plus brand text read from it. The photo carries the most weight of any signal.</p>
          </article>
          <article className="feature">
            <MapPin size={22} strokeWidth={1.7} aria-hidden="true" />
            <h3>Location and time</h3>
            <p>Reports pinned close together on the campus map, and close together in time, score higher. You see the distance and the time gap on every match.</p>
          </article>
          <article className="feature">
            <FileText size={22} strokeWidth={1.7} aria-hidden="true" />
            <h3>Description and category</h3>
            <p>Titles and descriptions are compared with common item synonyms, so “backpack” and “bag” still find each other.</p>
          </article>
        </div>
      </section>

      <section id="privacy" className="section section-dark">
        <div className="container privacy-grid">
          <div className="privacy-copy">
            <h2>Only the real owner can claim it</h2>
            <p>Finders add a private question that only the owner can answer, like “What sticker is on the lid?”. Claims go through that check before the finder ever reviews them.</p>
            <LinkButton to="/report/found" variant="inverse" icon={<PackageOpen size={17} aria-hidden="true" />}>Report a found item</LinkButton>
          </div>
          <ul className="privacy-list">
            <li><Fingerprint size={20} aria-hidden="true" /><div><h3>Answers are hashed</h3><p>The expected answer is stored as a one-way hash, never as readable text.</p></div></li>
            <li><Lock size={20} aria-hidden="true" /><div><h3>Your answer isn’t kept</h3><p>What a claimant types is checked and then discarded. Only pass or fail is recorded.</p></div></li>
            <li><KeyRound size={20} aria-hidden="true" /><div><h3>Limited attempts</h3><p>Each person gets five tries per item, so answers can’t be guessed by brute force.</p></div></li>
            <li><UserCheck size={20} aria-hidden="true" /><div><h3>The finder decides</h3><p>Only the finder or a campus admin can approve a claim. Approving marks the item as returned.</p></div></li>
            <li><MailCheck size={20} aria-hidden="true" /><div><h3>Contact details stay private</h3><p>A claimant’s name and email are shown only to the finder of that item.</p></div></li>
          </ul>
        </div>
      </section>

      <section className="final-cta">
        <div className="container final-cta-inner">
          <h2>Lost or found something today?</h2>
          <p>Start a report now. The sooner it’s posted, the sooner a match can turn up.</p>
          <div className="hero-ctas">
            <LinkButton to="/report/lost" size="lg" icon={<Search size={18} aria-hidden="true" />}>Report lost item</LinkButton>
            <LinkButton to="/report/found" size="lg" variant="secondary" icon={<PackageOpen size={18} aria-hidden="true" />}>Report found item</LinkButton>
          </div>
        </div>
      </section>
    </div>
  )
}
