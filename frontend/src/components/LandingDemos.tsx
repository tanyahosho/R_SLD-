import { useEffect, useRef, useState, type ReactNode } from 'react'

/* "Watch it work" on the landing page: one stage, three tools, each a 9 s loop of its real flow.
 * Tabs on the left switch the tool; it moves on by itself after one loop while the section is in view.
 * Each time the section comes back on screen it starts again from the first tool, at the top of its loop.
 * Every part of a demo runs on the same clock, so the keyframe percentages line up:
 * step 1 = 0-37 %, step 2 = 39-61 %, step 3 = 63-95 %, then a short reset.
 * Base styles are the finished picture, so with reduced motion the demo rests on the result. */

const LOOP_MS = 9000
const FEEDERS = [50, 90, 130, 170, 210, 250]
const CLOUD = 'M-24-22a9 9 0 0 1 16-4a9 9 0 0 1 16 0a9 9 0 0 1 16 4a9 9 0 0 1 3 14a9 9 0 0 1 0 16a9 9 0 0 1-3 14a9 9 0 0 1-16 4a9 9 0 0 1-16 0a9 9 0 0 1-16-4a9 9 0 0 1-3-14a9 9 0 0 1 0-16a9 9 0 0 1 3-14Z'

/** three numbered steps under a demo, lit in time with the loop */
function Steps({ items }: { items: [string, string, string] }) {
  return (
    <ol className="dm-steps">
      {items.map((s) => <li key={s}>{s}</li>)}
    </ol>
  )
}

/** the prompt box, typed, with a button slot under it */
function Prompt({ text, children }: { text: string; children: ReactNode }) {
  return (
    <>
      <span className="dm-field">
        <span className="dm-type">
          <span className="dm-text">{text}</span>
          <i className="dm-caret" />
        </span>
      </span>
      <span className="dm-slot">{children}</span>
    </>
  )
}

/** Generate SLD: the panel is described, the SLD draws itself, the SLD and BOM are ready to download. */
function GenerateDemo() {
  return (
    <figure className="dm dm-gen">
      <div className="dm-stage">
        <div className="dm-left">
          <Prompt text="1600A 4P ACB incoming; 6 nos 250A TPN MCCB">
            <span className="dm-btn dm-send">Send</span>
            <span className="dm-files">
              <span className="dm-file-chip">SLD.pdf</span>
              <span className="dm-file-chip">BOM.xlsx</span>
            </span>
          </Prompt>
        </div>
        <svg className="dm-sld" viewBox="0 0 300 156" aria-hidden>
          <g className="dm-in">
            <circle cx="150" cy="8" r="5" />
            <path d="M150 13v9M150 36v18" />
            <rect x="142" y="22" width="16" height="14" rx="2" />
            <text x="164" y="33">1600A</text>
          </g>
          <path className="dm-bus" pathLength={1} d="M30 56H270" />
          {FEEDERS.map((x, i) => (
            <path key={x} className="dm-feeder" style={{ animationDelay: `${i * 0.12}s` }}
              d={`M${x} 58v26M${x - 5} 84l10 6M${x} 90v34M${x - 5} 118l5 6 5-6`} />
          ))}
          <text className="dm-late" x="150" y="148" textAnchor="middle">6 × 250A MCCB</text>
        </svg>
      </div>
      <Steps items={['Describe the panel', 'See it drawn', 'Download the SLD and BOM']} />
    </figure>
  )
}

/** Compare SLDs: two files come in, the rows that differ light up, then a question about them. */
function CompareDemo() {
  return (
    <figure className="dm dm-cmp">
      <div className="dm-stage">
        <div className="dm-left">
          <span className="dm-file dm-file-1"><b>SLD 1</b> Panel-A.pdf</span>
          <span className="dm-file dm-file-2"><b>BOM 2</b> Panel-A BOM.xlsx</span>
          <span className="dm-bubble dm-ask">Which file has more MCCBs?</span>
          <span className="dm-bubble dm-answer">SLD 1 has 6 MCCB 250A, BOM 2 has 5.</span>
        </div>
        <div className="dm-right">
          <span className="dm-diffs">2 differences</span>
          <table className="dm-table">
            <thead>
              <tr><th>Item</th><th>SLD 1</th><th>BOM 2</th></tr>
            </thead>
            <tbody>
              <tr className="dm-r1"><td>ACB 1600A 4P</td><td>1</td><td>1</td></tr>
              <tr className="dm-r2 dm-qty"><td>MCCB 250A TPN</td><td>6</td><td>5</td></tr>
              <tr className="dm-r3 dm-only"><td>ELR</td><td>2</td><td>–</td></tr>
            </tbody>
          </table>
        </div>
      </div>
      <Steps items={['Upload 2 or more files', 'See what differs', 'Ask about it']} />
    </figure>
  )
}

/** Edit PDF: the change is typed, marked with a revision cloud and delta, then applied. */
function EditDemo() {
  return (
    <figure className="dm dm-edit">
      <div className="dm-stage">
        <div className="dm-left">
          <Prompt text="Replace ammeter with voltmeter">
            <span className="dm-btn dm-preview">Preview changes</span>
            <span className="dm-btn dm-apply">Apply 1 change</span>
            <span className="dm-done">1 change applied</span>
          </Prompt>
        </div>
        <svg className="dm-sld" viewBox="0 0 300 160" aria-hidden>
          <path d="M150 6V34M70 34V150M150 34V84M150 106V150M230 34V150" />
          <path d="M63 64l14 14M77 64L63 78M143 56l14 14M157 56l-14 14M223 64l14 14M237 64l-14 14" />
          <rect className="dm-bus-solid" x="36" y="31" width="228" height="6" rx="1" />
          <circle className="dm-meter" cx="150" cy="95" r="11" />
          <text className="dm-meter-a" x="150" y="99.5" textAnchor="middle">A</text>
          <text className="dm-meter-v" x="150" y="99.5" textAnchor="middle">V</text>
          <path className="dm-cloud" pathLength={1} transform="translate(150 95) scale(.86)" d={CLOUD} />
          <g className="dm-delta">
            <path d="M184 52L195 70H173Z" />
            <text x="184" y="67" textAnchor="middle">1</text>
          </g>
        </svg>
      </div>
      <Steps items={['Write the change', 'Check it on the drawing', 'Apply and download']} />
    </figure>
  )
}

const TOOLS = [
  { id: 'generate', title: 'Generate SLD', line: 'Type the panel or upload the BOM. The SLD draws itself.', Demo: GenerateDemo },
  { id: 'compare', title: 'Compare SLDs', line: 'Two drawings or BOMs, lined up. What differs lights up.', Demo: CompareDemo },
  { id: 'edit', title: 'Edit PDF', line: 'Write the change. Check the revision cloud. Apply.', Demo: EditDemo },
] as const

export function LiveDemos() {
  const [active, setActive] = useState(0)
  const [inView, setInView] = useState(false)
  const [visit, setVisit] = useState(0)
  const ref = useRef<HTMLDivElement>(null)
  const still = typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches

  // plays only while on screen; every new visit starts over from the first tool
  useEffect(() => {
    const el = ref.current
    if (!el) return
    let shown = false
    const io = new IntersectionObserver(([e]) => {
      if (!shown && e.isIntersecting && e.intersectionRatio >= 0.35) {
        shown = true
        setActive(0)
        setVisit((v) => v + 1)
        setInView(true)
      } else if (shown && !e.isIntersecting) {
        shown = false
        setInView(false)
      }
    }, { threshold: [0, 0.35] })
    io.observe(el)
    return () => io.disconnect()
  }, [])

  // after one loop, the next tool
  useEffect(() => {
    if (!inView || still) return
    const t = window.setTimeout(() => setActive((a) => (a + 1) % TOOLS.length), LOOP_MS)
    return () => window.clearTimeout(t)
  }, [active, inView, visit, still])

  const tool = TOOLS[active]
  return (
    <div ref={ref} className={`dm-live${inView ? ' is-playing' : ''}`}>
      <div className="dm-tabs" role="tablist" aria-label="Tools">
        {TOOLS.map((t, i) => (
          <button key={t.id} role="tab" id={`dm-tab-${t.id}`} aria-selected={i === active} aria-controls="dm-panel"
            className="dm-tab" onClick={() => setActive(i)}>
            <span className="dm-tab-title">{t.title}</span>
            <span className="dm-tab-line">{t.line}</span>
            {/* how far the loop has run: fills over one loop, then the next tab takes over */}
            <span className="dm-tab-bar" aria-hidden><i key={i === active ? `${active}-${visit}` : 'off'} /></span>
          </button>
        ))}
      </div>
      <div className="dm-screen" id="dm-panel" role="tabpanel" aria-labelledby={`dm-tab-${tool.id}`}>
        {/* keyed: a new tool starts its loop from the top, behind a copper wipe */}
        <div key={`${tool.id}-${visit}`} className="dm-scene">
          <tool.Demo />
        </div>
        <span key={`wipe-${tool.id}-${visit}`} className="dm-wipe" aria-hidden />
      </div>
    </div>
  )
}
