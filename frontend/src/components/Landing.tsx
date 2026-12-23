import { Fragment, useEffect, useRef, useState, type CSSProperties, type KeyboardEvent, type ReactNode } from 'react'
import './landing.css'
import { LinkedParticles } from './LinkedParticles'
import CrumpleSheet from './CrumpleSheet'
import { LiveDemos } from './LandingDemos'

interface Props {
  /** Open the app (Generate SLD) */
  onStart: () => void
}

/** Symbols the app draws, and words in a BOM it reads them from (config/components.yaml). */
const LEGEND = [
  { sym: 'acb', name: 'Air circuit breaker', words: 'ACB, air circuit breaker' },
  { sym: 'mccb', name: 'Moulded case circuit breaker', words: 'MCCB, moulded case' },
  { sym: 'ct', name: 'Current transformer', words: 'CT, current transformer, 2500/5A' },
  { sym: 'dm', name: 'Digital meter', words: 'DM, digital meter, MFM' },
  { sym: 'elr', name: 'Earth leakage relay', words: 'ELR, EFR, earth leakage' },
  { sym: 'spd', name: 'Surge arrester', words: 'SPD, surge arrester, lightning arrester' },
] as const

function Symbol({ kind }: { kind: (typeof LEGEND)[number]['sym'] }) {
  return (
    <svg className="ld-sym" viewBox="0 0 40 40" aria-hidden>
      {kind === 'acb' && <><path d="M20 2v10M20 28v10" /><path d="M13 13l14 14M27 13 13 27" /></>}
      {kind === 'mccb' && <><path d="M20 2v11M20 27v11" /><path d="M20 13a7 7 0 0 1 0 14" /></>}
      {kind === 'ct' && <><path d="M20 2v36" /><path d="M20 12a4 4 0 0 1 0 8a4 4 0 0 1 0 8" /></>}
      {kind === 'dm' && <><path d="M20 2v36M20 20h-4" /><rect x="3" y="13" width="13" height="14" /><path d="M3 17h13" /></>}
      {kind === 'elr' && <><path d="M20 2v36" /><path d="M16 11l7 4-7 4 7 4-7 4" /><rect x="2" y="27" width="11" height="8" /></>}
      {kind === 'spd' && <><path d="M8 20h7" /><circle cx="16.5" cy="20" r="1.5" /><path d="M18 20l7-5M27 20h3" /><rect x="30" y="16" width="7" height="8" /></>}
    </svg>
  )
}

/** Incoming ratings the ACB row steps through, and the busbar each one needs (next size up). */
const RATINGS = [
  { acb: 1600, bus: 2000 },
  { acb: 2000, bus: 2500 },
  { acb: 2500, bus: 3200 },
  { acb: 3200, bus: 4000 },
] as const
/** When the page-load drawing has finished: --ld-base + 4 rows x --ld-step, plus the title block (landing.css). */
const INTRO_MS = 6000

const still = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches

/** Runs onEnter each time el scrolls into view, and onLeave once it has left the screen completely,
 *  so a scroll animation plays again from the start on every visit, as it does on a fresh page load. */
function whenInView(el: Element, onEnter: () => void, onLeave: () => void, threshold = 0.5) {
  let shown = false
  const io = new IntersectionObserver(([e]) => {
    if (!shown && e.isIntersecting && e.intersectionRatio >= threshold) { shown = true; onEnter() }
    else if (shown && !e.isIntersecting) { shown = false; onLeave() }
  }, { threshold: [0, threshold] })
  io.observe(el)
  return () => io.disconnect()
}

/** A number that goes up each time el comes back on screen after leaving it: key a block with it
 *  to replay its page-load animation on every visit. */
function useVisit<T extends Element>() {
  const ref = useRef<T>(null)
  const [visit, setVisit] = useState(0)
  useEffect(() => {
    const el = ref.current
    if (!el) return
    let left = false
    return whenInView(el, () => { if (left) { left = false; setVisit((v) => v + 1) } }, () => { left = true }, 0.3)
  }, [])
  return [ref, visit] as const
}

/** Counter-tick: a number rolls up to its value when it scrolls in. */
function CountUp({ to, suffix = '' }: { to: number; suffix?: string }) {
  const ref = useRef<HTMLSpanElement>(null)
  const [v, setV] = useState(() => (still() ? to : 0))
  useEffect(() => {
    const el = ref.current
    if (!el || still()) return
    let raf = 0
    const stop = whenInView(el, () => {
      const t0 = performance.now()
      const step = (now: number) => {
        const k = Math.min(1, (now - t0) / 1200)
        setV(Math.round(to * (1 - Math.pow(1 - k, 3))))
        if (k < 1) raf = requestAnimationFrame(step)
      }
      raf = requestAnimationFrame(step)
    }, () => { cancelAnimationFrame(raf); setV(0) })
    return () => { stop(); cancelAnimationFrame(raf) }
  }, [to])
  return (
    <>
      <span className="sr-only">{to}{suffix}</span>
      <span ref={ref} className="ld-count" aria-hidden>{v}{suffix}</span>
    </>
  )
}

const GLYPHS = '0123456789ACDEFX'
/** Scramble-decode: the value resolves out of random glyphs, left to right. Its width is locked while it runs. */
function Scramble({ text }: { text: string }) {
  const ref = useRef<HTMLSpanElement>(null)
  const [shown, setShown] = useState(text)
  useEffect(() => {
    const el = ref.current
    if (!el || still()) return
    let raf = 0
    const stop = whenInView(el, () => {
      el.style.width = `${el.offsetWidth}px`
      const t0 = performance.now()
      let last = 0
      const step = (now: number) => {
        const k = (now - t0) / 800
        if (k >= 1) { setShown(text); el.style.width = ''; return }
        if (now - last > 55) {
          last = now
          setShown([...text].map((c, j) => (c === ':' || k > (j + 1) / (text.length + 1)
            ? c : GLYPHS[Math.floor(Math.random() * GLYPHS.length)])).join(''))
        }
        raf = requestAnimationFrame(step)
      }
      raf = requestAnimationFrame(step)
    }, () => { cancelAnimationFrame(raf); setShown(text); el.style.width = '' }, 0.3)
    return () => { stop(); cancelAnimationFrame(raf) }
  }, [text])
  return (
    <>
      <span className="sr-only">{text}</span>
      <span ref={ref} className="ld-scr" aria-hidden>{shown}</span>
    </>
  )
}

/** Ticker-roll: one word of the hero stamp cycles through what you can start from. */
const TICKER = ['prompt', 'Excel BOM', 'one line'] as const
function Ticker() {
  const ref = useRef<HTMLSpanElement>(null)
  const [i, setI] = useState(0)
  useEffect(() => {
    if (still()) return
    const id = window.setInterval(() => setI((n) => (n + 1) % TICKER.length), 2600)
    return () => window.clearInterval(id)
  }, [])
  // the slot takes the width of the word in it, so the line closes up around it
  useEffect(() => {
    const box = ref.current
    const fit = () => {
      const w = (box?.children[i] as HTMLElement | undefined)?.offsetWidth
      if (box && w) box.style.width = `${w}px`
    }
    fit()
    document.fonts?.ready.then(fit)
  }, [i])
  const prev = (i + TICKER.length - 1) % TICKER.length
  return (
    <span ref={ref} className="ld-tick" aria-hidden>
      {TICKER.map((t, n) => (
        <span key={t} className={n === i ? 'is-on' : n === prev ? 'is-out' : undefined}>{t}</span>
      ))}
    </span>
  )
}

/** The hero sheet tilts a little toward the pointer while it is over the sheet. The drawing itself is never undone. */
function useTilt() {
  const stageRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const stage = stageRef.current
    if (!stage || still() || !window.matchMedia('(hover: hover) and (pointer: fine)').matches) return
    const onMove = (e: PointerEvent) => {
      const s = stage.getBoundingClientRect()
      const inside = e.clientX >= s.left && e.clientX <= s.right && e.clientY >= s.top && e.clientY <= s.bottom
      stage.style.setProperty('--mx', inside ? ((e.clientX - s.left) / s.width - 0.5).toFixed(3) : '0')
      stage.style.setProperty('--my', inside ? ((e.clientY - s.top) / s.height - 0.5).toFixed(3) : '0')
    }
    window.addEventListener('pointermove', onMove, { passive: true })
    return () => window.removeEventListener('pointermove', onMove)
  }, [])
  return stageRef
}

/** Page sections the header links to. */
const NAV = [
  { id: 'ld-real', label: 'Sample sheets' },
  { id: 'ld-live', label: 'Watch it work' },
  { id: 'ld-legend', label: 'Legend' },
  { id: 'ld-how', label: 'How it works' },
  { id: 'ld-features', label: 'Features' },
] as const

/** Fades a block up each time it scrolls into view (it resets once off screen). */
function Reveal({ children, className = '', delay = 0, as: Tag = 'div', plain = false, vars, id, labelledBy }: {
  children: ReactNode; className?: string; delay?: number; as?: 'div' | 'li' | 'section'
  /** only mark is-in (no fade): for blocks whose parts animate on their own */
  plain?: boolean
  vars?: Record<string, number>
  id?: string
  labelledBy?: string
}) {
  const ref = useRef<HTMLDivElement & HTMLLIElement>(null)
  useEffect(() => {
    const el = ref.current
    if (!el) return
    return whenInView(el, () => el.classList.add('is-in'), () => el.classList.remove('is-in'), 0.15)
  }, [])
  const style = { transitionDelay: `${delay}ms`, ...vars } as CSSProperties
  return (
    <Tag ref={ref} id={id} aria-labelledby={labelledBy} className={`${plain ? '' : 'ld-reveal '}${className}`} style={style}>
      {children}
    </Tag>
  )
}

/** Which section is under the header, for the header links. */
function useActiveSection() {
  const [active, setActive] = useState<string | null>(null)
  const [scrolled, setScrolled] = useState(false)
  const barRef = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    const onScroll = () => {
      const max = document.documentElement.scrollHeight - window.innerHeight
      barRef.current?.style.setProperty('--sp', String(max > 0 ? window.scrollY / max : 0))
      const y = window.scrollY + window.innerHeight * 0.35
      let cur: string | null = null
      for (const n of NAV) {
        const el = document.getElementById(n.id)
        if (el && el.offsetTop <= y) cur = n.id
      }
      setActive(cur)
      setScrolled(window.scrollY > window.innerHeight * 0.6)
    }
    onScroll()
    window.addEventListener('scroll', onScroll, { passive: true })
    return () => window.removeEventListener('scroll', onScroll)
  }, [])
  return { active, scrolled, barRef }
}

/** A breaker, as drawn on the sheet: floats on the desk as decoration. */
function Motif({ x, y, size = 46, rot = 0, d = 0, copper = false }: {
  x: string; y: string; size?: number; rot?: number; d?: number; copper?: boolean
}) {
  return (
    <svg className={`ld-motif${copper ? ' is-cu' : ''}`} viewBox="0 0 40 64" aria-hidden
      style={{ left: x, top: y, width: size, '--r': `${rot}deg`, '--d': `${d}s` } as CSSProperties}>
      <path d="M20 2v18M15 15l10 10M25 15l-10 10M20 20l11 20" />
      <circle cx="20" cy="44" r="3.5" />
      <path d="M20 47.5V62" />
    </svg>
  )
}

/** Moves the sample sheets at different speeds as the page scrolls past them. */
function useParallax<T extends HTMLElement>() {
  const ref = useRef<T>(null)
  useEffect(() => {
    const el = ref.current
    if (!el || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
    let raf = 0
    const onScroll = () => {
      cancelAnimationFrame(raf)
      raf = requestAnimationFrame(() => {
        const r = el.getBoundingClientRect()
        const t = (r.top + r.height / 2 - window.innerHeight / 2) / window.innerHeight
        el.style.setProperty('--sy', Math.max(-1, Math.min(1, t)).toFixed(3))
      })
    }
    onScroll()
    window.addEventListener('scroll', onScroll, { passive: true })
    return () => { window.removeEventListener('scroll', onScroll); cancelAnimationFrame(raf) }
  }, [])
  return ref
}

const goTo = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' })

/** The stops of the visit, top to bottom: the journey rail marks each one. */
const JOURNEY = [
  { id: 'ld-top', label: 'Start' },
  { id: 'ld-real', label: 'Sample sheets' },
  { id: 'ld-live', label: 'Watch it work' },
  { id: 'ld-legend', label: 'Legend' },
  { id: 'ld-why', label: 'Why' },
  { id: 'ld-how', label: 'How it works' },
  { id: 'ld-features', label: 'Features' },
  { id: 'ld-final', label: 'Your drawing' },
] as const

/**
 * Journey rail (neon path + traveller, timeline scrubber): a copper feeder down the left edge. It fills as
 * the page is read, a spark rides its end, and every stop lights up once passed. Click a stop to jump to it.
 */
function JourneyRail() {
  const ref = useRef<HTMLElement>(null)
  const [at, setAt] = useState(0)
  useEffect(() => {
    let raf = 0
    const n = JOURNEY.length
    const measure = () => {
      const tops = JOURNEY.map((j) => {
        const el = document.getElementById(j.id)
        return el ? el.getBoundingClientRect().top + window.scrollY : 0
      })
      const y = window.scrollY + window.innerHeight * 0.4
      let k = 0
      tops.forEach((t, i) => { if (t <= y) k = i })
      let p = k < n - 1 ? (k + Math.min(1, Math.max(0, (y - tops[k]) / Math.max(1, tops[k + 1] - tops[k])))) / (n - 1) : 1
      // the last stop may never reach the reading line: at the very bottom, the journey is complete
      if (window.scrollY >= document.documentElement.scrollHeight - window.innerHeight - 2) { p = 1; k = n - 1 }
      ref.current?.style.setProperty('--jp', p.toFixed(4))
      setAt(k)
    }
    const onScroll = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(measure) }
    raf = requestAnimationFrame(measure)
    window.addEventListener('scroll', onScroll, { passive: true })
    window.addEventListener('resize', onScroll)
    return () => {
      window.removeEventListener('scroll', onScroll); window.removeEventListener('resize', onScroll)
      cancelAnimationFrame(raf)
    }
  }, [])
  return (
    <nav ref={ref} className="ld-rail" aria-label="Page journey">
      <span className="ld-rail-line" aria-hidden><span className="ld-rail-fill" /><span className="ld-rail-dot" /></span>
      <ol>
        {JOURNEY.map((j, i) => (
          <li key={j.id} style={{ '--k': i / (JOURNEY.length - 1) } as CSSProperties}>
            <button className={`${i <= at ? 'is-past' : ''}${i === at ? ' is-on' : ''}`} onClick={() => goTo(j.id)}
              aria-current={i === at ? 'step' : undefined}>
              <span className="ld-rail-label">{j.label}</span>
            </button>
          </li>
        ))}
      </ol>
    </nav>
  )
}

/**
 * The three steps as a guided tour: each time they come into view, the steps take turns (current runs along the busbar
 * to the active one). Point at a step to take over; the tour then stays where you are.
 */
function StepsTour({ children }: { children: ReactNode }) {
  const olRef = useRef<HTMLOListElement>(null)
  const [act, setAct] = useState(0)
  const held = useRef(false)
  useEffect(() => {
    const ol = olRef.current
    if (!ol || still()) return
    let id = 0
    let wait = 0
    const stop = whenInView(ol, () => {
      wait = window.setTimeout(() => {
        id = window.setInterval(() => { if (!held.current) setAct((a) => (a + 1) % 3) }, 3200)
      }, 2600)
    }, () => {
      window.clearTimeout(wait); window.clearInterval(id)
      held.current = false; setAct(0)
    }, 0.4)
    return () => { stop(); window.clearTimeout(wait); window.clearInterval(id) }
  }, [])
  const pick = (e: { target: EventTarget }) => {
    const li = (e.target as HTMLElement).closest('li')
    const i = li && olRef.current ? Array.from(olRef.current.children).indexOf(li) : -1
    if (i >= 0) { held.current = true; setAct(i) }
  }
  return (
    <div className="ld-tour" style={{ '--a': act } as CSSProperties}>
      <div className="ld-bar" aria-hidden />
      <span className="ld-bar-dot" aria-hidden />
      <ol ref={olRef} data-act={act} onMouseOver={pick} onClick={pick}>{children}</ol>
    </div>
  )
}

/** Card float: a feature card tilts toward the pointer, a soft light following it. */
function useCardTilt<T extends HTMLElement>() {
  const ref = useRef<T>(null)
  useEffect(() => {
    const grid = ref.current
    if (!grid || still() || !window.matchMedia('(hover: hover) and (pointer: fine)').matches) return
    const move = (e: PointerEvent) => {
      const card = (e.target as HTMLElement).closest<HTMLElement>('.ld-feat')
      if (!card) return
      const r = card.getBoundingClientRect()
      const x = (e.clientX - r.left) / r.width
      const y = (e.clientY - r.top) / r.height
      card.style.setProperty('--tx', (x - 0.5).toFixed(3))
      card.style.setProperty('--ty', (y - 0.5).toFixed(3))
      card.style.setProperty('--gx', `${(x * 100).toFixed(1)}%`)
      card.style.setProperty('--gy', `${(y * 100).toFixed(1)}%`)
    }
    const leave = (e: PointerEvent) => {
      const card = (e.target as HTMLElement).closest<HTMLElement>('.ld-feat')
      if (card && !card.contains(e.relatedTarget as Node)) { card.style.setProperty('--tx', '0'); card.style.setProperty('--ty', '0') }
    }
    grid.addEventListener('pointermove', move)
    grid.addEventListener('pointerout', leave)
    return () => { grid.removeEventListener('pointermove', move); grid.removeEventListener('pointerout', leave) }
  }, [])
  return ref
}

const OLD_WAY = [
  'Hours in AutoCAD for every SLD',
  'BOM counted by hand, so one missed CT reaches the quote',
  'Two consultant drawings checked line by line with a pen',
  'A CAD operator needed just to change 630A to 800A',
] as const
const NEW_WAY = [
  'Describe the panel, get the SLD in minutes',
  'The BOM comes with it, section-wise and in total, in Excel',
  'Upload both drawings, see every difference in one table',
  'Type “change 630A to 800A”, download the corrected PDF',
] as const

/** Three numbers, each in a title block cell. */
const STATS = [
  { n: '1', label: 'Input', body: 'One sentence or one Excel BOM is enough. Incoming, metering, feeders and busbar all come from it.' },
  { n: 'A0', label: 'Auto sheet', body: 'The right sheet size, A3 to A0, is chosen for you. Big boards wrap neatly, ready to print.' },
  { n: '1:1', label: 'Drawing = BOM', body: 'Drawing and BOM come from the same data. What is on the sheet is exactly what is in the BOM.' },
] as const

/** The before and after, side by side: a desk note and a clean sheet. */
function WhySection() {
  return (
    <section className="ld-why" id="ld-why" aria-labelledby="ld-why-h">
      <span className="ld-ghost ld-ghost-r" aria-hidden>415V</span>
      <Motif x="74%" y="2%" size={40} rot={14} d={0.6} copper />
      <Motif x="92%" y="22%" size={54} rot={-20} d={2} />
      <Reveal className="ld-why-head">
        <span className="ld-stamp">The problem</span>
        <h2 id="ld-why-h">Hours in CAD for a panel you can describe in one <span className="ld-circle">line</span>.</h2>
        <p>Every enquiry needs an SLD and a BOM, fast. Today that means drawing each breaker in AutoCAD, then counting
          every CT, meter and lug again by hand, and one slip reaches the quote. SLD does the drawing and the
          counting for you.</p>
      </Reveal>
      <div className="ld-stats">
        {STATS.map((st, i) => (
          <Reveal key={st.label} className="ld-stat" delay={i * 110}>
            <span className="ld-stat-label">{st.label}</span>
            <strong><Scramble text={st.n} /></strong>
            <p>{st.body}</p>
          </Reveal>
        ))}
      </div>
      <div className="ld-why-grid">
        <Reveal className="ld-why-card ld-why-old">
          <h3>Without the app</h3>
          <ul>
            {OLD_WAY.map((t, i) => (
              <li key={t} style={{ '--i': i } as CSSProperties}><span className="ld-strike">{t}</span></li>
            ))}
          </ul>
        </Reveal>
        <Reveal className="ld-why-card ld-why-new" delay={120}>
          <h3>With SLD</h3>
          <ul>
            {NEW_WAY.map((t, i) => (
              <li key={t} style={{ '--i': i } as CSSProperties}>
                <svg viewBox="0 0 20 20" aria-hidden><path pathLength={1} d="M4 10.5l4 4 8-9" /></svg>
                {t}
              </li>
            ))}
          </ul>
        </Reveal>
      </div>
    </section>
  )
}

const FEATURES = [
  {
    key: 'generate', title: 'Generate SLD', tag: 'Text or Excel in',
    body: 'Type the panel as you would explain it to a colleague, or upload the BOM. You get the SLD as PDF and JPG, the BOM in Excel and a front view. A wrong rating is caught before drawing, with a one-click fix.',
  },
  {
    key: 'compare', title: 'Compare SLDs', tag: 'PDF, scan or image',
    body: 'Got drawings from two consultants, or two revisions? Upload them. Their BOMs line up in one table, and every added, removed or changed item is marked.',
  },
  {
    key: 'edit', title: 'Edit PDF', tag: 'Plain-English edits',
    body: 'Fix an existing SLD PDF by typing what should change, like “change 630A to 800A”. You see each change as a revision cloud first: red removed, blue changed, green added. Undo any time.',
  },
] as const

function FeatureIcon({ kind }: { kind: (typeof FEATURES)[number]['key'] }) {
  return (
    <svg className="ld-feat-ico" viewBox="0 0 48 48" aria-hidden>
      {kind === 'generate' && <>
        <path d="M6 10h18M6 16h14M6 22h16" className="ld-feat-soft" />
        <path d="M24 32h18" className="ld-feat-cu" />
        <path d="M33 6v14M28 15l10 10M38 15L28 25" /><path d="M33 25v7M28 32v10M38 32v10" />
      </>}
      {kind === 'compare' && <>
        <rect x="4" y="8" width="17" height="32" rx="2" /><rect x="27" y="8" width="17" height="32" rx="2" />
        <path d="M8 16h9M8 22h9M8 28h6M31 16h9M31 28h9" className="ld-feat-soft" />
        <path d="M31 22h9" className="ld-feat-cu" />
      </>}
      {kind === 'edit' && <>
        <rect x="5" y="6" width="30" height="36" rx="2" />
        <path d="M11 30a5 5 0 0 1 5-5a5 5 0 0 1 8-1a5 5 0 0 1 6 5a4 4 0 0 1-3 7H14a4 4 0 0 1-3-6z" className="ld-feat-cu" />
        <path d="M40 10l4 4-14 14h-4v-4z" />
      </>}
    </svg>
  )
}

/** The four buttons in the app's top bar, as cards on the desk. */
function FeatureSection() {
  const gridRef = useCardTilt<HTMLDivElement>()
  return (
    <section className="ld-features" id="ld-features" aria-labelledby="ld-feat-h">
      <Motif x="80%" y="0%" size={44} rot={-12} d={1.1} />
      <Motif x="64%" y="8%" size={30} rot={30} d={2.8} copper />
      <Reveal className="ld-why-head">
        <span className="ld-stamp">More than drawing</span>
        <h2 id="ld-feat-h">Three jobs. One <span className="ld-circle">tool</span>.</h2>
        <p>Make a new SLD, compare drawings, or fix a PDF. Each is one button in the top bar, and all three share the
          same panel data, so the drawing and the BOM always agree.</p>
      </Reveal>
      <div ref={gridRef} className="ld-feat-grid">
        {FEATURES.map((f, i) => (
          <Reveal key={f.key} className="ld-feat" delay={(i % 2) * 120}>
            <FeatureIcon kind={f.key} />
            <span className="ld-feat-tag">{f.tag}</span>
            <h3>{f.title}</h3>
            <p>{f.body}</p>
          </Reveal>
        ))}
      </div>
    </section>
  )
}

/** Watch it work: each tool's real flow as a short loop, one stage, tabs to switch. */
function LiveSection() {
  return (
    <section className="ld-live" id="ld-live" aria-labelledby="ld-live-h">
      <Reveal className="ld-why-head">
        <span className="ld-stamp">Watch it work</span>
        <h2 id="ld-live-h">See it work, start to <span className="ld-circle">finish</span>.</h2>
        <p>Nine seconds each: what you type, what the app draws, and the files you get.</p>
      </Reveal>
      <Reveal delay={120}>
        <LiveDemos />
      </Reveal>
    </section>
  )
}

/** Generated sheets taped to the desk: what the app really outputs. */
function RealDrawings() {
  const deskRef = useParallax<HTMLDivElement>()
  // click a sheet to bring it to the top of the stack
  const [top, setTop] = useState<'front' | 'back' | null>(null)
  const pin = (which: 'front' | 'back', label: string) => ({
    role: 'button', tabIndex: 0, 'aria-label': label, 'aria-pressed': top === which,
    onClick: () => setTop(which),
    onKeyDown: (e: KeyboardEvent<HTMLElement>) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setTop(which) } },
  })
  return (
    <section className="ld-real" id="ld-real" aria-labelledby="ld-real-h">
      <Reveal className="ld-real-copy">
        <span className="ld-stamp">Sample output</span>
        <h2 id="ld-real-h">Every consultant draws differently. <span className="ld-circle">So does the app</span>.</h2>
        <p>One consultant draws an ACB as a cross, another as a box. The app follows the symbols of your consultant,
          and if a symbol is missing, add it once in Components and it is drawn that way from then on. Feeder tags, busbar notes and the title block are filled in for you.</p>
        <dl className="ld-facts">
          <div><dt>Sheet sizes</dt><dd>A3–A0</dd></div>
          <div><dt>Components</dt><dd><CountUp to={50} suffix="+" /></dd></div>
          <div><dt>Outputs</dt><dd>PDF · XLSX</dd></div>
        </dl>
        <blockquote className="ld-quote">
          <p>If the app is not sure, it tells you. An unknown item is marked “Not recognized”, never drawn as a guess.</p>
          <cite>No silent mistakes</cite>
        </blockquote>
      </Reveal>
      <div ref={deskRef} className="ld-desk-wrap">
      <Reveal className="ld-desk" delay={120}>
        <figure className={`ld-pin ld-pin-back${top === 'back' ? ' is-top' : ''}`} {...pin('back', 'Bring the EMSB 4-1 sheet to the top')}>
          <span className="ld-tape" aria-hidden />
          <CrumpleSheet src="/landing/sheet-emsb.jpg" seed={11} alt="Generated SLD for EMSB 4-1: 2500A ACB incoming with metering and protection, four MCCB feeders" />
          <figcaption>EMSB 4-1 · read from the Excel BOM</figcaption>
        </figure>
        <figure className={`ld-pin ld-pin-front${top === 'front' ? ' is-top' : ''}`} {...pin('front', 'Bring the main panel sheet to the top')}>
          <span className="ld-tape" aria-hidden />
          <CrumpleSheet src="/landing/sheet-lifts.jpg" alt="Generated SLD: 1600A ACB incoming, 2000A copper busbar, six lift feeders with ELR and four lighting DB feeders" />
          <figcaption>Main panel · 10 feeders, typed in one line</figcaption>
        </figure>
      </Reveal>
      <p className="ld-desk-hint" aria-hidden>Click a sheet to bring it to the top · press and hold to crumple it</p>
      </div>
    </section>
  )
}

/** Grid zones around the sheet border. */
const ZONE_COLS = ['1', '2', '3', '4', '5', '6'] as const
const ZONE_ROWS = ['A', 'B', 'C', 'D'] as const

/** x of feeder i of n on the busbar (M120..M420), evenly spaced. */
const feederX = (i: number, n: number) => 120 + (300 * (i + 0.5)) / n

/**
 * The hero: an Excel BOM read row by row, each row drawing its part of the single line diagram.
 * Once drawn, it is live, as in the app: point at a row and its part lights up (and the other way round),
 * change the incoming rating and the drawing follows.
 */
function HeroSheet() {
  const [rating, setRating] = useState(0)
  const lifts = 3
  const [growFrom, setGrowFrom] = useState(Infinity) // feeders from this index were just added: draw them in
  const [hot, setHot] = useState<number | null>(null)
  const [live, setLive] = useState(false)
  const [pulse, setPulse] = useState(0) // bumps on every change: current runs along the busbar
  const [rated, setRated] = useState(false) // the rating has been changed: its labels ink in as they change
  const [toast, setToast] = useState(false)
  const toastTimer = useRef(0)
  const btnRef = useRef<HTMLButtonElement>(null)
  const [demo, setDemo] = useState<{ x: number; y: number; click: boolean; out: boolean } | null>(null)
  const stageRef = useTilt()

  // cursor demo: if nobody has touched the hero once it is drawn, a cursor shows that the rating is a live cell
  useEffect(() => {
    const stage = stageRef.current
    if (!stage || still()) return
    let touched = false
    const touch = () => { touched = true }
    window.addEventListener('pointerdown', touch)
    window.addEventListener('keydown', touch)
    const timers: number[] = []
    const at = (ms: number, f: () => void) => { timers.push(window.setTimeout(f, ms)) }
    at(INTRO_MS + 1400, () => {
      const r = stage.getBoundingClientRect()
      const b = btnRef.current?.getBoundingClientRect()
      if (touched || !b || r.bottom < 0 || r.top > window.innerHeight) return
      setDemo({ x: b.left - r.left + b.width * 0.55, y: b.top - r.top + b.height * 0.55, click: false, out: false })
      at(1200, () => { if (touched) return; setDemo((d) => d && { ...d, click: true }); btnRef.current?.click() })
      at(2300, () => setDemo((d) => d && { ...d, out: true }))
      at(2800, () => setDemo(null))
    })
    return () => {
      timers.forEach((t) => window.clearTimeout(t))
      window.removeEventListener('pointerdown', touch)
      window.removeEventListener('keydown', touch)
    }
  }, [stageRef])
  useEffect(() => () => window.clearTimeout(toastTimer.current), [])

  useEffect(() => {
    const id = window.setTimeout(() => setLive(true), INTRO_MS)
    return () => window.clearTimeout(id)
  }, [])

  const { acb, bus } = RATINGS[rating]
  const changed = () => { setLive(true); setPulse((p) => p + 1) }
  const nextRating = () => {
    setRating((r) => (r + 1) % RATINGS.length); setRated(true); setGrowFrom(Infinity); changed()
    // notification pop: the BOM confirms the change
    setToast(true)
    window.clearTimeout(toastTimer.current)
    toastTimer.current = window.setTimeout(() => setToast(false), 2600)
  }
  const point = (i: number | null) => () => setHot(i)

  const part = (i: number) => `ld-part${hot === i ? ' is-hot' : ''}`
  const row = (i: number) => (hot === i ? 'is-hot' : undefined)
  const pv = (i: number) => ({ '--t': i }) as CSSProperties

  return (
    <div ref={stageRef} className={`ld-stage${live ? ' is-live' : ''}`}>
      <div className="ld-toast" role="status">
        {toast && (
          <span key={pulse} className="ld-toast-in">
            <svg viewBox="0 0 20 20" aria-hidden><path d="M4 10.5l4 4 8-9" /></svg>
            BOM updated · {bus}A busbar
          </span>
        )}
      </div>
      {demo && (
        <span className={`ld-demo${demo.click ? ' is-click' : ''}${demo.out ? ' is-out' : ''}`} aria-hidden
          style={{ '--x': `${demo.x}px`, '--y': `${demo.y}px` } as CSSProperties}>
          <svg viewBox="0 0 20 20"><path d="M5 3l10 6-4.5 1.2L13 16l-2 1-2.5-5.6L5 14z" /></svg>
        </span>
      )}
      <svg className="ld-sheet" viewBox="0 0 560 400" role="img"
        aria-label={`Single line diagram: ${acb}A 4P ACB incoming, ${bus}A busbar, ${lifts} MCCB feeders for lifts`}>
        <defs>
          <pattern id="ld-grid" width="20" height="20" patternUnits="userSpaceOnUse">
            <path d="M20 0H0V20" fill="none" stroke="#e3e8ec" strokeWidth="1" />
          </pattern>
        </defs>
        <rect x="0" y="0" width="560" height="400" fill="#fff" />
        <rect x="24" y="24" width="512" height="352" fill="url(#ld-grid)" />
        {/* the sheet border with its grid zones, as on every reference drawing: 1-6 across, A-D down */}
        <rect className="ld-ink" x="10" y="10" width="540" height="380" strokeWidth="0.8" fill="none" />
        <rect className="ld-ink" x="24" y="24" width="512" height="352" strokeWidth="1.6" fill="none" />
        <g className="ld-zone">
          {ZONE_COLS.map((n, i) => {
            const x = 24 + (512 / 6) * i
            return (
              <g key={n}>
                {i > 0 && <path d={`M${x} 10V24M${x} 376V390`} />}
                <text x={x + 512 / 12} y="20">{n}</text>
                <text x={x + 512 / 12} y="386">{n}</text>
              </g>
            )
          })}
          {ZONE_ROWS.map((r, i) => {
            const y = 24 + (352 / 4) * i
            return (
              <g key={r}>
                {i > 0 && <path d={`M10 ${y}H24M536 ${y}H550`} />}
                <text x="17" y={y + 352 / 8 + 3}>{r}</text>
                <text x="543" y={y + 352 / 8 + 3}>{r}</text>
              </g>
            )
          })}
        </g>

        {/* the drawing sits right of the Excel card that overlaps the sheet's lower left */}
        <g transform="translate(70 0)">
        {/* panel boundary: dash-dot, as on the reference drawings */}
        <rect className="ld-panel" x="92" y="78" width="356" height="212" fill="none" />
        <text className="ld-t ld-t-b" x="350" y="282">MAIN LT PANEL</text>

        {/* row 1: the incoming ACB, from the transformer up to the busbar */}
        <g className={part(0)} style={pv(0)} onMouseEnter={point(0)} onMouseLeave={point(null)}>
          <rect className="ld-hot" x="252" y="220" width="104" height="36" rx="3" />
          <path className="ld-draw" pathLength={1} d="M270 168V226M270 254V300" />
          <path className="ld-draw" pathLength={1} d="M260 230l20 20M280 230l-20 20" />
          <path className="ld-tri ld-fade" d="M265 286h10l-5 8z" />
          <circle className="ld-draw" pathLength={1} cx="270" cy="312" r="12" />
          <circle className="ld-draw" pathLength={1} cx="270" cy="328" r="12" />
          <text key={`a${acb}`} className={`ld-t ld-fade${rated ? ' ld-flash' : ''}`} x="292" y="236">{acb}AF/{acb}AT</text>
          <text className="ld-t ld-fade" x="292" y="249">4P ACB</text>
          <text className="ld-t ld-fade" x="288" y="301">FROM TRANSFORMER</text>
          <text className="ld-t ld-fade" x="288" y="312">415V 3PH</text>
        </g>

        {/* row 2: metering CT + DM */}
        <g className={part(1)} style={pv(1)} onMouseEnter={point(1)} onMouseLeave={point(null)}>
          <rect className="ld-hot" x="194" y="180" width="152" height="32" rx="3" />
          <path className="ld-draw" pathLength={1} d="M270 186a5 5 0 0 1 0 10a5 5 0 0 1 0 10" />
          <path className="ld-draw" pathLength={1} d="M270 196H238" />
          <rect className="ld-draw" pathLength={1} x="200" y="186" width="38" height="20" />
          <path className="ld-draw" pathLength={1} d="M200 191h38" />
          <text className="ld-t ld-fade" x="219" y="202" textAnchor="middle">DM</text>
          <text key={`c${acb}`} className={`ld-t ld-fade${rated ? ' ld-flash' : ''}`} x="282" y="194">{acb}/5A CT</text>
          <text className="ld-t ld-fade" x="282" y="206">CL 0.5</text>
        </g>

        {/* row 3: the busbar */}
        <g className={part(2)} style={pv(2)} onMouseEnter={point(2)} onMouseLeave={point(null)}>
          <rect className="ld-hot" x="114" y="152" width="312" height="14" rx="3" />
          <path className="ld-draw ld-bus" pathLength={1} d="M120 160H420" />
          {pulse > 0 && <path key={pulse} className="ld-current" pathLength={1} d="M120 160H420" />}
          <text key={`b${bus}`} className={`ld-t ld-fade${rated ? ' ld-flash' : ''}`} x="342" y="176">BS1: {bus}A TPN</text>
          <text className="ld-t ld-fade" x="342" y="188">HD COPPER BUSBAR</text>
        </g>

        {/* row 4: the outgoing MCCB feeders for the lifts; they slide along the busbar as the count changes */}
        <g className={part(3)} style={pv(3)} onMouseEnter={point(3)} onMouseLeave={point(null)}>
          <rect className="ld-hot" x="122" y="30" width="298" height="134" rx="3" />
          {Array.from({ length: lifts }, (_, i) => (
            <g key={i} className={`ld-feeder${live && i >= growFrom ? ' ld-grow' : ''}`}
              style={{ transform: `translateX(${feederX(i, lifts)}px)` }}>
              <path className="ld-draw" pathLength={1} d="M0 160V134M0 120V40" />
              <path className="ld-draw" pathLength={1} d="M0 120a7 7 0 0 1 0 14" />
              <path className="ld-tri ld-fade" d="M-5 82h10l-5 -8z" />
              <path className="ld-tri ld-fade" d="M-4 44h8l-4 -9z" />
              <text className="ld-t ld-fade" x="12" y="126">250AF/250AT</text>
              <text className="ld-t ld-fade" x="12" y="138">TPN MCCB</text>
              <text className="ld-t ld-fade ld-rot" transform="translate(-6 74) rotate(-90)">F{i + 1} LIFT {i + 1}</text>
            </g>
          ))}
        </g>
        </g>

        {/* title block, filled in when the drawing is done */}
        <g className="ld-title">
          <rect x="372" y="318" width="164" height="58" fill="#fff" />
          <path className="ld-ink" d="M372 376V318H536M372 340H536M372 358H536M454 340V376M500 318V340" strokeWidth="1" fill="none" />
          <text className="ld-t ld-t-s" x="378" y="327">SINGLE LINE DIAGRAM</text>
          <text className="ld-t ld-t-b ld-done" x="378" y="336">Main LT Panel</text>
          <text className="ld-t ld-t-s" x="506" y="327">REV</text>
          <text className="ld-t ld-t-b ld-done" x="506" y="336">R0</text>
          <text className="ld-t ld-t-s" x="378" y="351">DWG NO</text>
          <text className="ld-t ld-done" x="410" y="352">OL-0001</text>
          <text className="ld-t ld-t-s" x="460" y="351">SIZE</text>
          <text className="ld-t ld-done" x="480" y="352">A3</text>
          <text className="ld-t ld-t-s" x="378" y="370">DRAWN</text>
          <text className="ld-t ld-done" x="408" y="370">SLD</text>
          <text className="ld-t ld-t-s" x="460" y="370">SCALE</text>
          <text className="ld-t ld-done" x="488" y="370">NTS</text>
        </g>
        {/* sparkle burst when the sheet is done */}
        <g className="ld-spark" aria-hidden>
          <path d="M534 316l2 6 6 2-6 2-2 6-2-6-6-2 6-2z" />
          <path className="ld-spark-2" d="M518 304l1.2 3.6 3.6 1.2-3.6 1.2-1.2 3.6-1.2-3.6-3.6-1.2 3.6-1.2z" />
        </g>
      </svg>

      {/* the Excel the drawing is made from, as it sits beside the drawing in the app */}
      <div className="ld-excel">
        <div className="ld-excel-head">
          <svg viewBox="0 0 20 20" aria-hidden><rect x="2" y="3" width="16" height="14" rx="2" /><path d="M2 8h16M2 12.5h16M8 3v14" /></svg>
          Your Excel
        </div>
        <table>
          <thead><tr><th /><th>Qty</th><th>Description</th></tr></thead>
          <tbody>
            <tr className={row(0)} style={pv(0)} onMouseEnter={point(0)} onMouseLeave={point(null)}>
              <td>1</td><td>1 No</td>
              <td>
                <button ref={btnRef} className="ld-cell-btn" onClick={nextRating} onFocus={point(0)} onBlur={point(null)}
                  title="Change the incoming rating" aria-label={`Incoming rating ${acb}A. Change it`}>
                  {acb}AF / {acb}AT
                </button>{' '}4P ACB
              </td>
            </tr>
            <tr className={row(1)} style={pv(1)} onMouseEnter={point(1)} onMouseLeave={point(null)}>
              <td>2</td><td>1 No</td><td>Digital multifunction meter (DM)</td>
            </tr>
            <tr className={row(2)} style={pv(2)} onMouseEnter={point(2)} onMouseLeave={point(null)}>
              <td>3</td><td>1 Set</td><td>{bus}A HD copper busbar</td>
            </tr>
            <tr className={row(3)} style={pv(3)} onMouseEnter={point(3)} onMouseLeave={point(null)}>
              <td>4</td>
              <td>
                {lifts} Nos
              </td>
              <td>250AF / 250AT TPN MCCB for lifts</td>
            </tr>
          </tbody>
        </table>
        <p className="ld-excel-hint">Click the rating to change it. The drawing follows.</p>
      </div>
    </div>
  )
}

/** A step's drop from the busbar: a tee joint, then an MCCB, down to its tag. */
function Drop() {
  return (
    <svg className="ld-drop" viewBox="0 0 36 76" aria-hidden>
      <circle cx="18" cy="2" r="3" className="ld-drop-joint" />
      <path pathLength={1} d="M18 2V24M18 40V76" />
      <path pathLength={1} d="M18 24a8 8 0 0 1 0 16" />
    </svg>
  )
}

/** A small drawing for each step, in the same pen as the sheet. */
function StepArt({ kind }: { kind: 'describe' | 'check' | 'download' }) {
  return (
    <svg className="ld-art" viewBox="0 0 240 96" aria-hidden>
      {kind === 'describe' && <>
        {/* a line of text with its caret */}
        <rect x="1" y="8" width="148" height="26" rx="4" className="ld-art-card" />
        <text x="10" y="25" className="ld-art-t ld-type">1600A 4P ACB incoming</text>
        <path d="M139 14v14" className="ld-art-accent ld-caret" />
        <text x="74" y="54" textAnchor="middle" className="ld-art-s">or</text>
        {/* or the Excel BOM */}
        <rect x="1" y="62" width="148" height="32" rx="4" className="ld-art-card" />
        <path d="M1 72h148M1 83h148M22 62v32M64 62v32" className="ld-art-xl" />
        <path d="M1 66a4 4 0 0 1 4-4h140a4 4 0 0 1 4 4v6H1z" className="ld-art-xl-head" />
        {/* both feed one drawing */}
        <path d="M150 21h20v26M150 78h20V49" className="ld-art-line" />
        <path d="M170 48h14" className="ld-art-line" />
        <path d="M184 36v24M184 36h40M184 60h40M224 36v24" className="ld-art-line" />
        <path d="M196 42l12 12M208 42l-12 12" className="ld-art-line" />
      </>}
      {kind === 'check' && <>
        {/* an Excel row, pointed at, and its symbol lit on the sheet */}
        <rect x="1" y="14" width="110" height="68" rx="4" className="ld-art-card" />
        <path d="M1 31h110M1 48h110M1 65h110M20 14v68" className="ld-art-xl" />
        <rect x="21" y="32" width="89" height="15" className="ld-art-wash" />
        <path d="M28 40h54" className="ld-art-ink" />
        <path d="M28 23h40M28 57h48M28 74h34" className="ld-art-faint" />
        <path d="M112 40C140 40 142 30 168 30" className="ld-art-link" />
        <rect x="168" y="14" width="56" height="34" rx="4" className="ld-art-hot" />
        <path d="M196 4v18M196 40v52" className="ld-art-line" />
        <path d="M188 23l16 16M204 23l-16 16" className="ld-art-accent" />
        <path d="M176 66h40" className="ld-art-bus" />
      </>}
      {kind === 'download' && <>
        {/* one drawing, every sheet size from A3 to A0 */}
        {[
          { w: 150, h: 92, s: 'A0' },
          { w: 106, h: 66, s: 'A1' },
          { w: 76, h: 48, s: 'A2' },
          { w: 54, h: 34, s: 'A3' },
        ].map((p) => (
          <g key={p.s}>
            <rect x="1" y={95 - p.h} width={p.w} height={p.h} className="ld-art-sheet" />
            <text x={p.w - 5} y={95 - p.h + 12} textAnchor="end" className="ld-art-s">{p.s}</text>
          </g>
        ))}
        {/* the PDF, JPG and BOM Excel that come out */}
        <rect x="170" y="10" width="54" height="22" rx="3" className="ld-art-card" />
        <text x="197" y="25" textAnchor="middle" className="ld-art-t">PDF</text>
        <rect x="170" y="38" width="54" height="22" rx="3" className="ld-art-card" />
        <text x="197" y="53" textAnchor="middle" className="ld-art-t">JPG</text>
        <rect x="170" y="66" width="54" height="22" rx="3" className="ld-art-card ld-art-xlcard" />
        <text x="197" y="81" textAnchor="middle" className="ld-art-t ld-art-xlt">BOM</text>
      </>}
    </svg>
  )
}

const HERO_WORDS = ['Get', 'your', 'custom', 'SLD'] as const

/** The hero copy: one line to say it, one to show what that means, one way in. */
function HeroCopy({ onStart }: Props) {
  return (
    <div className="ld-copy">
      <span className="ld-stamp"><span className="sr-only">From prompt or Excel BOM to panel</span><span aria-hidden>From</span> <Ticker /> <span aria-hidden>to panel</span></span>
      <h1 aria-label="Get your custom SLD in minutes.">
        {HERO_WORDS.map((w, i) => (
          <Fragment key={i}><span className="ld-w" style={{ '--i': i } as CSSProperties} aria-hidden>{w}</span>{' '}</Fragment>
        ))}
        <span className="ld-w ld-word" style={{ '--i': HERO_WORDS.length } as CSSProperties} aria-hidden>in minutes.</span>
      </h1>
      <p className="ld-lede">
        Describe your panel in one line, or upload the Excel BOM. You get a single line diagram in your
        consultant’s style and a matching BOM, ready to send. No AutoCAD, no manual counting.
      </p>
      <div className="ld-cta">
        <button className="ld-btn" onClick={onStart}><span className="ld-dot" aria-hidden />Start a drawing</button>
        <button className="ld-link" onClick={() => goTo('ld-how')}>See how it works →</button>
      </div>
      <ul className="ld-proof">
        <li>Looks like your consultant’s drawing</li>
        <li>Print-ready PDF, A3 to A0</li>
        <li>BOM that matches the drawing</li>
      </ul>
    </div>
  )
}

/** Landing page shown before the app: what SLD does, and Get started. */
export function Landing({ onStart }: Props) {
  const { active, scrolled, barRef } = useActiveSection()
  const [heroRef, heroVisit] = useVisit<HTMLElement>()
  return (
    <div className="ld">
      <LinkedParticles />
      <JourneyRail />
      <header className="ld-top-wrap">
        <div className="ld-top">
          <button className="ld-brand" onClick={() => window.scrollTo({ top: 0, behavior: 'smooth' })}>
            <span className="brand-mark" aria-hidden><span /><span /><span /></span>
            SLD
          </button>
          <nav className="ld-nav" aria-label="Sections">
            {NAV.map((n) => (
              <button key={n.id} className={active === n.id ? 'is-on' : undefined} onClick={() => goTo(n.id)}>
                {n.label}
              </button>
            ))}
          </nav>
          <button className="ld-link" onClick={onStart}>Open the app</button>
        </div>
        <span ref={barRef} className="ld-scrollbar" aria-hidden />
      </header>

      <main>
        {/* keyed by visit: coming back up to the top replays the page-load drawing */}
        <section ref={heroRef} className="ld-hero" id="ld-top">
          <HeroCopy key={`copy-${heroVisit}`} onStart={onStart} />
          <HeroSheet key={`sheet-${heroVisit}`} />
        </section>

        <RealDrawings />

        <LiveSection />

        <section className="ld-legend" id="ld-legend" aria-labelledby="ld-legend-h">
          <Reveal className="ld-legend-copy">
            <h2 id="ld-legend-h">It reads your BOM the way you write it</h2>
            <p>Write ACB, MCCB, CT or MFM as you always do, and the right symbol is drawn. Fifty components are ready,
              and you can add your own symbol from a photo in Components.</p>
          </Reveal>
          <Reveal plain className="ld-legend-wrap">
          <table className="ld-legend-table">
            <thead>
              <tr><th scope="col">Symbol</th><th scope="col">Component</th><th scope="col">Read from</th></tr>
            </thead>
            <tbody>
              {LEGEND.map((l) => (
                <tr key={l.sym} style={{ '--i': LEGEND.indexOf(l) } as CSSProperties}>
                  <td><Symbol kind={l.sym} /></td>
                  <td>{l.name}</td>
                  <td>{l.words}</td>
                </tr>
              ))}
            </tbody>
          </table>
          </Reveal>
        </section>

        <WhySection />

        <Reveal as="section" plain className="ld-steps" id="ld-how" labelledBy="ld-steps-h">
          <h2 id="ld-steps-h">Three steps to a finished SLD</h2>
          {/* the steps hang off a busbar, like feeders */}
          <StepsTour>
            <Reveal as="li" vars={{ '--i': 0 }}>
              <Drop />
              <span className="ld-tag" aria-hidden>1</span>
              <StepArt kind="describe" />
              <h3>Describe the panel, or upload the BOM</h3>
              <p>Write it the way you would say it: “1600A 4P ACB incoming, 6 nos 250A TPN MCCB for lifts”. Or upload
                the Excel BOM, and every panel in the file is read.</p>
            </Reveal>
            <Reveal as="li" delay={120} vars={{ '--i': 1 }}>
              <Drop />
              <span className="ld-tag" aria-hidden>2</span>
              <StepArt kind="check" />
              <h3>Check every row</h3>
              <p>Your rows sit beside the drawing. Point at a row and its symbol lights up on the sheet. Change a value
                and the drawing redraws itself.</p>
            </Reveal>
            <Reveal as="li" delay={240} vars={{ '--i': 2 }}>
              <Drop />
              <span className="ld-tag" aria-hidden>3</span>
              <StepArt kind="download" />
              <h3>Download and send</h3>
              <p>Get a print-ready PDF on the right sheet size, a JPG preview and the BOM in Excel, with drawing number
                and date already in the title block.</p>
            </Reveal>
          </StepsTour>
        </Reveal>

        <FeatureSection />

        <section className="ld-final" id="ld-final" aria-labelledby="ld-final-h">
          <span className="ld-ghost" aria-hidden>A0</span>
          <Motif x="4%" y="8%" rot={-16} d={0} />
          <Motif x="88%" y="2%" size={38} rot={22} d={1.4} copper />
          <Motif x="93%" y="62%" size={52} rot={-8} d={2.6} />
          <Reveal className="ld-final-copy">
            <span className="ld-stamp">Your next SLD</span>
            <h2 id="ld-final-h">Your next SLD, <span className="ld-word">in minutes.</span></h2>
            <p>Type your panel or upload the Excel BOM. Download the SLD as PDF and the BOM in Excel. Free, on your own computer.</p>
          </Reveal>
          <Reveal className="ld-end" delay={120}>
            <div className="ld-end-block">
              <div><span>Project</span><strong>Your next panel</strong></div>
              <div><span>Output</span><strong>PDF · JPG · Excel</strong></div>
              <div><span>Sheet</span><strong>A3 to A0</strong></div>
              <span className="ld-radar">
                <i aria-hidden /><i aria-hidden /><i aria-hidden />
                <button className="ld-btn" onClick={onStart}><span className="ld-dot" aria-hidden />Start a drawing</button>
              </span>
            </div>
          </Reveal>
        </section>
      </main>

      <button className={`ld-totop${scrolled ? ' is-on' : ''}`} aria-label="Back to top" tabIndex={scrolled ? 0 : -1}
        onClick={() => window.scrollTo({ top: 0, behavior: 'smooth' })}>
        <svg viewBox="0 0 20 20" aria-hidden><path d="M10 15V5M5 10l5-5 5 5" /></svg>
        Top
      </button>
    </div>
  )
}
