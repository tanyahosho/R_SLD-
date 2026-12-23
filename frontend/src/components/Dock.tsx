import { useEffect, useRef, useState } from 'react'
import { sectionName, wizardSectionLines } from '../describe'
import type { Checks, Chip, Primitive, Step, WizardSection } from '../types'

interface Props {
  step: Step | null
  busy: boolean
  composer: 'quick' | 'edit' | null
  maxChars: number
  canBack: boolean
  sections: WizardSection[]
  checks: Checks | null
  applyFixes: boolean
  onShowChecks: () => void
  onChip: (value: Primitive, label: string) => void
  onText: (text: string) => void
  onSkip: () => void
  onBack: () => void
  onGenerate: () => void
  onSend: (text: string) => void
  /** Excel / CSV BOM upload (new drawing from the file) */
  onExcel: (file: File) => void
  /** The panel comes from an Excel BOM: it is changed in the Excel and uploaded again, not edited here */
  fromExcel?: boolean
}

const PLACEHOLDER = {
  quick: 'For example: 1600A 4P ACB incoming with DM, EMS and surge arrester; busbar 2000A copper; '
    + '6 nos 250A TPN MCCB for lifts with ELR; 4 x 100A MCCB for lighting DB; 2 pumps 15kW star-delta; A1 page',
  edit: 'Change it, for example: add ammeter, add 2 nos 63A TPN MCCB, remove F3, change F2 to 200A, page A0',
}

const EXCEL_ACCEPT = '.xlsx,.xlsm,.csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,text/csv'

function Composer({ mode, busy, maxChars, fromExcel, onSend, onExcel }: {
  mode: 'quick' | 'edit'; busy: boolean; maxChars: number; fromExcel?: boolean; onSend: (t: string) => void; onExcel: (f: File) => void
}) {
  const [text, setText] = useState('')
  const fileRef = useRef<HTMLInputElement>(null)
  const send = () => {
    const t = text.trim()
    if (!t || busy) return
    onSend(t)
    setText('')
  }
  const near = text.length > maxChars * 0.9
  return (
    <form
      className="composer"
      onSubmit={(e) => {
        e.preventDefault()
        send()
      }}
    >
      <label className="sr-only" htmlFor="composer">Message</label>
      <textarea
        id="composer"
        className="input composer-box"
        rows={mode === 'quick' ? 5 : 2}
        maxLength={maxChars}
        placeholder={PLACEHOLDER[mode]}
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault()
            send()
          }
        }}
      />
      <div className="composer-bar">
        <button type="button" className="btn btn-quiet btn-small" disabled={busy} onClick={() => fileRef.current?.click()}
          title="An Excel or CSV list with a Qty column and a Description (or Inventory Description) column">
          <svg viewBox="0 0 20 20" aria-hidden><path d="M10 13V3M5.5 7.5 10 3l4.5 4.5M4 16h12" /></svg>
          {mode === 'quick' ? 'Upload Excel BOM' : fromExcel ? 'Upload updated Excel' : 'New from Excel'}
        </button>
        <input ref={fileRef} type="file" accept={EXCEL_ACCEPT} hidden onChange={(e) => {
          const f = e.target.files?.[0]
          e.target.value = ''
          if (f) onExcel(f)
        }} />
        <span className="spacer" />
        {text.length > maxChars * 0.5 && (
          <span className={`composer-count ${near ? 'composer-count-near' : ''}`} aria-live="polite">
            {text.length} / {maxChars}
          </span>
        )}
        <button className="btn btn-small" type="submit" disabled={busy || !text.trim()} title="Enter to send, Shift+Enter for a new line">
          Send
        </button>
      </div>
    </form>
  )
}

/** Excel panels: changed in the Excel sheet, then uploaded again (same file = the same drawing is updated). */
function ExcelUpdate({ busy, onExcel }: { busy: boolean; onExcel: (f: File) => void }) {
  const fileRef = useRef<HTMLInputElement>(null)
  return (
    <div className="dock-row" style={{ alignItems: 'center' }}>
      <p className="hint" style={{ flex: 1, margin: 0 }}>From Excel: change the Excel sheet, then upload it again to update this drawing.</p>
      <button type="button" className="btn btn-quiet btn-small" disabled={busy} onClick={() => fileRef.current?.click()}>
        Upload updated Excel
      </button>
      <input ref={fileRef} type="file" accept={EXCEL_ACCEPT} hidden onChange={(e) => {
        const f = e.target.files?.[0]
        e.target.value = ''
        if (f) onExcel(f)
      }} />
    </div>
  )
}

/** Pick any number of chips, then OK. Nothing picked = "none". */
function MultiControls({ step, busy, onChip }: Pick<Props, 'busy' | 'onChip'> & { step: Step }) {
  const [picked, setPicked] = useState<string[]>([])
  useEffect(() => setPicked([]), [step.id, step.index])
  const opts = step.options ?? []
  const toggle = (v: string) => setPicked((p) => (p.includes(v) ? p.filter((x) => x !== v) : [...p, v]))
  const labels = opts.filter((o) => picked.includes(String(o.value))).map((o) => o.label)
  return (
    <>
      <div className="chips" role="group" aria-label="Options, pick any">
        {opts.map((c) => {
          const on = picked.includes(String(c.value))
          return (
            <button key={String(c.value)} className={`chip ${on ? 'chip-default' : ''}`} aria-pressed={on}
              disabled={busy} onClick={() => toggle(String(c.value))}>
              {c.label}
            </button>
          )
        })}
      </div>
      <div className="dock-row">
        <button className="btn" disabled={busy} onClick={() => onChip(picked, labels.length ? labels.join(', ') : 'None')}>
          {picked.length ? `OK (${picked.length})` : 'None of these'}
        </button>
      </div>
    </>
  )
}

function StepControls({ step, busy, canBack, onChip, onText, onSkip, onBack }: Pick<Props, 'busy' | 'canBack' | 'onChip' | 'onText' | 'onSkip' | 'onBack'> & { step: Step }) {
  const [typing, setTyping] = useState(false)
  const [text, setText] = useState('')
  const inputRef = useRef<HTMLInputElement>(null)
  const chips: Chip[] = step.options?.length
    ? step.options
    : step.default !== null && step.default !== undefined
      ? [{ value: step.default, label: String(step.default) }]
      : []
  const freeTextOnly = chips.length === 0 && step.custom

  useEffect(() => {
    setTyping(false)
    setText('')
  }, [step.id, step.index])

  useEffect(() => {
    if (typing || freeTextOnly) inputRef.current?.focus()
  }, [typing, freeTextOnly])

  const submit = () => {
    const t = text.trim()
    if (!t || busy) return
    onText(t)
  }

  if (step.input === 'multi') {
    return (
      <>
        <MultiControls step={step} busy={busy} onChip={onChip} />
        <div className="dock-meta">
          <span>{canBack && <button className="link-btn" onClick={onBack} disabled={busy}>Back</button>}</span>
          <span>Step {step.index} of {step.total}</span>
        </div>
      </>
    )
  }

  return (
    <>
      {chips.length > 0 && (
        <div className="chips" role="group" aria-label="Options">
          {chips.map((c) => {
            const isDefault = c.recommended || (step.default !== null && step.default === c.value)
            const isDone = c.value === '__done__' || c.value === '__close__'
            return (
              <button
                key={String(c.value)}
                className={`chip ${isDefault ? 'chip-default' : ''} ${isDone ? 'chip-done' : ''}`}
                disabled={busy}
                onClick={() => onChip(c.value, c.label)}
              >
                {isDefault && !isDone && <span className="lamp" aria-hidden />}
                {c.label}
                {isDefault && !isDone && <span className="sr-only">(suggested)</span>}
              </button>
            )
          })}
          {step.custom && !freeTextOnly && !typing && (
            <button className="chip" disabled={busy} onClick={() => setTyping(true)}>Type your own</button>
          )}
        </div>
      )}
      {(typing || freeTextOnly) && (
        <form
          className="dock-row"
          onSubmit={(e) => {
            e.preventDefault()
            submit()
          }}
        >
          <label className="sr-only" htmlFor="answer">Answer</label>
          <input
            id="answer"
            ref={inputRef}
            className="input"
            value={text}
            maxLength={500}
            inputMode={step.input === 'number' ? 'decimal' : 'text'}
            placeholder={step.input === 'number' ? 'For example: 800' : 'Type here'}
            onChange={(e) => setText(e.target.value)}
          />
          <button className="btn" type="submit" disabled={busy || !text.trim()}>OK</button>
        </form>
      )}
      <div className="dock-meta">
        <span>
          {canBack && <button className="link-btn" onClick={onBack} disabled={busy}>Back</button>}
          {step.skip && (
            <>
              {canBack && ' '}
              <button className="link-btn" onClick={onSkip} disabled={busy} style={{ marginLeft: canBack ? 12 : 0 }}>Skip</button>
            </>
          )}
        </span>
        <span>Step {step.index} of {step.total}</span>
      </div>
    </>
  )
}

function CheckLine({ checks, applyFixes, onShowChecks }: Pick<Props, 'checks' | 'applyFixes' | 'onShowChecks'>) {
  if (!checks) return <p className="check-line">Checking the panel…</p>
  const n = checks.errors.length
  const fixes = checks.suggestion?.fixes.length ?? 0
  if (!n) {
    if (fixes && applyFixes) {
      return (
        <button className="check-line check-line-warn" onClick={onShowChecks}>
          {checks.warnings.length} warning(s), {fixes} fix{fixes === 1 ? '' : 'es'} will be applied on Generate. See Checks
        </button>
      )
    }
    return (
      <p className="check-line check-line-ok">
        No problems found{checks.warnings.length ? `, ${checks.warnings.length} warning(s)` : ''}.
      </p>
    )
  }
  return (
    <button className="check-line check-line-bad" onClick={onShowChecks}>
      {n} problem{n === 1 ? '' : 's'}
      {fixes > 0 && applyFixes ? `, ${fixes} fix${fixes === 1 ? '' : 'es'} will be applied on Generate` : ''}. See Checks
    </button>
  )
}

function Review({ sections, busy, canBack, onGenerate, onBack, checks, applyFixes, onShowChecks, fromExcel, onExcel }: Pick<Props, 'sections' | 'busy' | 'canBack' | 'onGenerate' | 'onBack' | 'checks' | 'applyFixes' | 'onShowChecks' | 'fromExcel' | 'onExcel'>) {
  const fixCount = checks && applyFixes ? checks.suggestion?.fixes.length ?? 0 : 0
  // Errors that no ticked fix will clear: Generate would only fail again
  const blocked = Boolean(checks?.errors.length) && !fixCount
  return (
    <>
      <CheckLine checks={checks} applyFixes={applyFixes} onShowChecks={onShowChecks} />
      <ul className="tree" aria-label="Panel sections">
        {sections.map((s) => (
          <li key={s.id} className="tree-sec">
            <div className="tree-head">
              <strong>{s.id}</strong>
              <span>{sectionName(s)}</span>
              <span className="tag">{s.busbar_section}</span>
            </div>
            <ul className="tree-items">
              {wizardSectionLines(s).map((l, j) => (
                <li key={j}>{l.qty && l.qty > 1 ? `${l.qty} × ` : ''}{l.text}</li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
      {fromExcel && <ExcelUpdate busy={busy} onExcel={onExcel} />}
      <div className="dock-row">
        <button className="btn btn-go" onClick={onGenerate} disabled={busy || sections.length === 0 || !checks || blocked} style={{ flex: 1 }}
          title={blocked ? (fromExcel ? 'Fix the problems in the Excel sheet and upload it again, or tick the suggested fixes' : 'Tick the suggested fixes, or start again with a corrected prompt') : undefined}>
          {blocked ? 'Fix problems first' : fixCount ? `Apply ${fixCount} fix${fixCount === 1 ? '' : 'es'} and generate` : 'Generate SLD'}
        </button>
      </div>
      {canBack && (
        <div className="dock-meta">
          <button className="link-btn" onClick={onBack} disabled={busy}>Back</button>
        </div>
      )}
    </>
  )
}

/** Bottom of the chat: chips for the current step, the review tree, or a text composer. */
export function Dock(props: Props) {
  const { step, composer } = props
  return (
    <div className="dock">
      {composer ? (
        <>
          <Composer mode={composer} busy={props.busy} maxChars={props.maxChars} fromExcel={props.fromExcel} onSend={props.onSend} onExcel={props.onExcel} />
        </>
      ) : step?.id === 'review' ? (
        <Review {...props} />
      ) : step ? (
        <StepControls {...props} step={step} />
      ) : (
        <p className="hint">Loading…</p>
      )}
    </div>
  )
}
