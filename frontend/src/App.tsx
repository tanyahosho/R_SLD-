import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from './api'
import { CompareView } from './components/CompareView'
import { Dock } from './components/Dock'
import { HistoryDialog } from './components/HistoryDialog'
import { SectionEditor } from './components/SectionEditor'
import { Workspace, type TabId } from './components/Workspace'
import { fromSld, fromWizard } from './describe'
import type { AppConfig, Checks, ExcelPanel, GenerateResult, Message, Primitive, Sld, Step, WizardSection, WizardState } from './types'

type Mode = 'guided' | 'quick' | 'compare' | 'pdf'
interface Wiz { state: WizardState; step: Step }

// pdf.js is large: load the PDF editor only when it is opened
const PdfEditView = lazy(() => import('./pdfedit/PdfEditView').then((m) => ({ default: m.PdfEditView })))

const QUICK_INTRO =
  'Describe the panel item by item, with quantity, rating, poles and type, or upload an Excel BOM (a Qty column and a ' +
  'Description or Inventory Description column). It is read by rules on this computer: free, no AI key, no limit. ' +
  'The page size is picked for the number of feeders (A3 up to A0) unless you name one.'

let msgId = 0
const say = (m: Omit<Message, 'id'>): Message => ({ ...m, id: ++msgId })

const newChatId = () =>
  typeof crypto.randomUUID === 'function' ? crypto.randomUUID() : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`

const SAVE_DELAY_MS = 800

export default function App() {
  const [config, setConfig] = useState<AppConfig | null>(null)
  const [mode, setMode] = useState<Mode>('quick')
  const [excelPanels, setExcelPanels] = useState<ExcelPanel[]>([])
  const [excelName, setExcelName] = useState('')
  const [wiz, setWiz] = useState<Wiz | null>(null)
  const [history, setHistory] = useState<{ wiz: Wiz; msgCount: number }[]>([])
  const [messages, setMessages] = useState<Message[]>([])
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<GenerateResult | null>(null)
  const [pageOverride, setPageOverride] = useState('')
  const [tab, setTab] = useState<TabId>('panel')
  const [editing, setEditing] = useState<number | null>(null)
  const [checks, setChecks] = useState<Checks | null>(null)
  const [applyFixes, setApplyFixes] = useState(true)
  const [chatId, setChatId] = useState(newChatId)
  const [showHistory, setShowHistory] = useState(false)
  // Compare mode lives beside the drawing chat: opening it keeps the current drawing for when you come back
  const [compareOpened, setCompareOpened] = useState(false)
  const [compareBusy, setCompareBusy] = useState(false)
  const [pdfOpened, setPdfOpened] = useState(false)
  const drawMode = useRef<'guided' | 'quick'>('guided')
  const skipSave = useRef(false)
  const listRef = useRef<HTMLDivElement>(null)

  const push = useCallback((...m: Omit<Message, 'id'>[]) => setMessages((prev) => [...prev, ...m.map(say)]), [])
  const fail = useCallback((e: unknown) => push({ role: 'assistant', text: (e as Error).message, tone: 'error' }), [push])

  const stepMessage = (step: Step): Omit<Message, 'id'> => ({ role: 'assistant', text: step.question, step })

  /** A new drawing starts from a prompt or an Excel BOM (the step-by-step wizard is no longer offered). */
  const start = useCallback(() => {
    setChatId(newChatId())
    setWiz(null)
    setHistory([])
    setMessages([say({ role: 'assistant', text: QUICK_INTRO })])
  }, [])

  useEffect(() => {
    api.config().then(setConfig).catch(() => undefined)
    start()
  }, [start])

  useEffect(() => {
    // Wait a frame so the dock (chips / review tree) has its final height
    const id = requestAnimationFrame(() =>
      listRef.current?.scrollTo({ top: listRef.current.scrollHeight, behavior: 'smooth' }),
    )
    return () => cancelAnimationFrame(id)
  }, [messages, busy, wiz])

  /* ---------------------------------------------------------- saved chats */

  // Save the chat a moment after it changes, once the user has said something in it
  useEffect(() => {
    if (skipSave.current) {
      skipSave.current = false // just reopened from history: nothing new to save
      return
    }
    if (mode === 'compare' || mode === 'pdf' || !messages.some((m) => m.role === 'user')) return
    const id = setTimeout(() => {
      api.history
        .save(chatId, chatTitle(), mode, { messages, wiz, result, pageOverride })
        .catch((e: Error) => console.warn('Could not save the chat:', e.message))
    }, SAVE_DELAY_MS)
    return () => clearTimeout(id)
    // chatTitle reads the same state listed here
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chatId, messages, wiz, result, pageOverride, mode])

  const chatTitle = () => {
    const name = result?.ok ? result.sld.project.name : ''
    if (name && name !== 'Untitled Panel') return name
    const answered = wiz?.state.answers.project_name
    if (mode === 'guided' && typeof answered === 'string' && answered.trim()) return answered.trim()
    if (mode === 'quick') {
      const first = messages.find((m) => m.role === 'user')?.text ?? ''
      if (first) return first.length > 60 ? `${first.slice(0, 57)}…` : first
    }
    return mode === 'quick' ? 'Quick panel' : 'Guided panel'
  }

  const openChat = async (id: string) => {
    if (busy) return
    setShowHistory(false)
    setBusy(true)
    try {
      const saved = await api.history.get(id)
      skipSave.current = true
      msgId = Math.max(msgId, ...saved.messages.map((m) => m.id))
      setChatId(saved.id)
      setMode(saved.mode === 'quick' ? 'quick' : 'guided')
      setMessages(saved.messages)
      setWiz(saved.wiz)
      setResult(saved.result)
      setPageOverride(saved.pageOverride ?? '')
      setHistory([])
      setChecks(null)
      setEditing(null)
      setTab(saved.result?.ok ? 'drawing' : 'panel')
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  const atReview = wiz?.step.id === 'review' && !result?.ok
  useEffect(() => {
    if (!atReview || !wiz) return
    let live = true
    setChecks(null)
    api
      .check(wiz.state)
      .then((c) => {
        if (!live) return
        setChecks({ ...c, source: 'review' })
        setApplyFixes(true)
        if (c.errors.length) setTab('panel')
      })
      // If the check itself fails, still allow Generate; it reports any problem
      .catch(() => live && setChecks({ errors: [], warnings: [], suggestion: null, source: 'review' }))
    return () => {
      live = false
    }
  }, [atReview, wiz])

  /* ---------------------------------------------------------- wizard */

  const advance = (prev: Wiz, next: Wiz, userText: string) => {
    setHistory((h) => [...h, { wiz: prev, msgCount: messages.length }])
    setWiz(next)
    if (next.step.id === 'quick') {
      setMode('quick')
      push({ role: 'user', text: userText }, { role: 'assistant', text: QUICK_INTRO })
    } else {
      push({ role: 'user', text: userText }, stepMessage(next.step))
    }
  }

  const answer = async (value: Primitive | null, label: string) => {
    if (!wiz || busy) return
    setBusy(true)
    try {
      advance(wiz, await api.answer(wiz.state, wiz.step.id, value), label)
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  const answerText = async (text: string) => {
    if (!wiz || busy) return
    setBusy(true)
    try {
      const out = await api.text(wiz.state, wiz.step.id, text)
      const shown = String(out.value) === text ? text : `${text} (${String(out.value)})`
      advance(wiz, { state: out.state, step: out.step }, shown)
    } catch (e) {
      push({ role: 'user', text })
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  const back = () => {
    const last = history[history.length - 1]
    if (!last || busy) return
    setHistory((h) => h.slice(0, -1))
    setWiz(last.wiz)
    setMessages((m) => m.slice(0, last.msgCount))
    setMode('guided')
  }

  const updateSections = async (sections: WizardSection[], done: boolean) => {
    if (!wiz) return
    setBusy(true)
    try {
      const state = { ...wiz.state, sections: sections.map((s, i) => ({ ...s, id: `S${i + 1}` })), done }
      const out = await api.step(state)
      setHistory((h) => [...h, { wiz, msgCount: messages.length }])
      setWiz(out)
      if (!done) push(stepMessage(out.step))
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  /* ---------------------------------------------------------- generate + chat */

  const applyResult = (res: GenerateResult, okText: string, source: Checks['source'] = 'edit') => {
    if (res.ok) {
      setResult(res)
      setChecks(null)
      setTab('drawing')
      const warn = res.warnings.length ? ` ${res.warnings.length} warning(s) are shown above the drawing.` : ''
      push({
        role: 'assistant',
        tone: res.warnings.length ? 'warning' : 'ok',
        text: `${okText} Drawing no ${res.sld.project.drawing_no}.${warn}`,
      })
    } else {
      // Keep the SLD that was tried (with any fixes already applied) so the next
      // Generate continues from it instead of rebuilding from the wizard answers.
      setChecks({ errors: res.errors, warnings: res.warnings, suggestion: res.suggestion ?? null, source, base: res.sld })
      setApplyFixes(true)
      setTab(source === 'edit' && result?.ok ? 'drawing' : 'panel')
      const n = res.errors.length
      push({
        role: 'assistant',
        tone: 'error',
        text: `Not generated: ${n} problem${n === 1 ? '' : 's'}. See Checks on the right${res.suggestion ? ' for a one-click fix' : ''}.`,
      })
    }
  }

  const applyFixNow = async () => {
    const fix = checks?.suggestion
    if (busy || !fix) return
    setBusy(true)
    push({ role: 'user', text: '✨ Apply suggested fixes' })
    try {
      applyResult(await api.generate(withPage(fix.sld)), 'Fixed and generated.')
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  const withPage = (sld: Sld): Sld => (pageOverride ? { ...sld, page: { ...sld.page, size: pageOverride } } : sld)

  const generate = async () => {
    if (!wiz || busy) return
    setBusy(true)
    const fix = checks?.source === 'review' && applyFixes ? checks.suggestion : null
    push({ role: 'user', text: fix ? `🚀 Apply ${fix.fixes.length} fix(es) & generate` : '🚀 Generate SLD' })
    try {
      const base = checks?.source === 'review' ? checks.base : undefined
      const sld = fix ? fix.sld : base ?? (await api.build(wiz.state)).sld
      applyResult(await api.generate(withPage(sld)), fix ? 'Fixes applied, SLD is ready.' : 'SLD is ready.', 'review')
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  const send = async (text: string) => {
    setBusy(true)
    push({ role: 'user', text })
    try {
      const out = await api.chat(text, result?.ok ? result.sld : null)
      if (out.read) push({ role: 'assistant', text: out.read.text, list: out.read.list })
      if (out.reply) {
        const tone = out.intent === 'error' || (out.intent === 'clarify' && !out.result) ? 'warning' : undefined
        push({ role: 'assistant', text: out.reply, tone })
      }
      if (out.result) applyResult(out.result, out.intent === 'edit' ? 'Drawing updated.' : 'SLD is ready.')
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  const readPanel = (p: ExcelPanel) =>
    push({ role: 'assistant', text: `Read from the Excel, panel ${p.name} (no AI):`, list: [...p.read_as, ...p.notes.map((n) => `Note: ${n}`)] })

  const sendExcel = async (file: File) => {
    if (busy) return
    if (result?.ok && !window.confirm('This makes a new drawing from the Excel file. The current drawing stays in History. Continue?')) return
    setBusy(true)
    push({ role: 'user', text: `📎 ${file.name}` })
    try {
      const data = await new Promise<string>((resolve, reject) => {
        const r = new FileReader()
        r.onload = () => resolve(String(r.result).split(',', 2)[1] ?? '')
        r.onerror = () => reject(new Error(`${file.name} could not be opened.`))
        r.readAsDataURL(file)
      })
      const out = await api.excel(file.name, data, pageOverride)
      const name = file.name.replace(/\.[^.]+$/, '')
      setExcelPanels(out.panels)
      setExcelName(name)
      const drawn = out.panels.find((p) => p.name === out.drawn && p.sld)
      if (drawn) readPanel(drawn)
      const bad = out.panels.filter((p) => p.error)
      if (out.panels.length > 1) {
        push({
          role: 'assistant',
          text: `This file has ${out.panels.length} panels. ${drawn ? `${drawn.name} is open for editing.` : ''} ` +
            'All of them are drawn together below; pick one to open it on its own:',
          panels: out.panels.map((p, index) => ({ index, name: p.name, error: p.error })),
        })
      } else if (bad.length) {
        push({ role: 'assistant', tone: 'error', text: `${bad[0].name}: ${bad[0].error}`, list: bad[0].notes.map((n) => `Skipped: ${n}`) })
      }
      if (out.result) applyResult(out.result, 'SLD is ready.')
      // several panels: draw them all together right away, like the consultant's board schedule
      const ready = out.panels.filter((p) => p.sld)
      if (ready.length > 1) await drawSetOf(ready, name)
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  /** Draw these panels into one PDF and show it in the chat. "Auto" page: one big sheet; a chosen page
   *  size: as many sheets of that size as needed. The caller handles `busy`. */
  const drawSetOf = async (ready: ExcelPanel[], name: string) => {
    const out = await api.drawSet(ready.map((p) => p.sld as Sld), pageOverride, name)
    const skipped = out.skipped.map((s) => `Skipped: ${s.name}: ${s.errors[0] ?? 'it has errors'}`)
    if (!out.ok || !out.sheets || !out.pdf_url || !out.excel_url) {
      push({ role: 'assistant', tone: 'error', text: out.errors[0] ?? 'The panels could not be drawn.', list: skipped })
      return
    }
    const drawnCount = out.sheets.reduce((n, s) => n + s.panels.length, 0)
    const pages = out.sheets.length
    push({
      role: 'assistant',
      tone: 'ok',
      text: `${drawnCount} panels drawn on ${pages} ${out.page} ${pages === 1 ? 'sheet' : 'sheets'} (drawing ${out.drawing_no}). ` +
        'Click a sheet to open it at full size.',
      list: skipped,
      set: { pdf_url: out.pdf_url, excel_url: out.excel_url, page: out.page ?? '', sheets: out.sheets },
    })
  }

  /** "Draw all" button: again, e.g. after choosing another page size in the top bar. */
  const drawAll = async () => {
    if (busy) return
    const ready = excelPanels.filter((p) => p.sld)
    if (!ready.length) {
      push({ role: 'assistant', tone: 'error', text: 'Upload the Excel file again to draw its panels.' })
      return
    }
    setBusy(true)
    push({ role: 'user', text: `Draw all ${ready.length} panels together` })
    try {
      await drawSetOf(ready, excelName)
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  const drawPanel = async (index: number) => {
    const p = excelPanels[index]
    if (busy) return
    if (!p?.sld) {
      push({ role: 'assistant', tone: 'error', text: p ? `${p.name}: ${p.error}` : 'Upload the Excel file again to draw this panel.' })
      return
    }
    setBusy(true)
    push({ role: 'user', text: `Draw ${p.name}` })
    try {
      readPanel(p)
      applyResult(await api.generate(withPage(p.sld)), `${p.name} is ready.`)
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  const changePage = async (size: string) => {
    setPageOverride(size)
    if (!result?.ok || !size || busy) return
    setBusy(true)
    push({ role: 'assistant', text: `Regenerating on ${size}.` })
    try {
      applyResult(await api.generate({ ...result.sld, page: { ...result.sld.page, size } }), 'Page size changed.')
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  /**
   * Open an SLD as editable sections (no AI): an uploaded drawing from Compare (fresh = new chat),
   * or the drawing just generated here. Edit / delete / add sections, then Generate saves a new drawing.
   */
  const openForEdit = async (sld: Sld, label: string, fresh: boolean) => {
    if (busy) return
    if (fresh && result?.ok && !window.confirm('Editing this SLD starts a new drawing. The current drawing and chat will be cleared. Continue?')) {
      return
    }
    setBusy(true)
    try {
      const out = await api.fromSld(sld)
      const intro = say({ role: 'user', text: `✏️ Edit ${label}` })
      const help = say({
        role: 'assistant',
        text: `${label} is open for editing. Click ✏️ Edit on a section to change its ratings, devices or text, or to delete it. ` +
          '➕ Add section adds a new one. Press Generate to make the updated drawing; it is saved in History.',
      })
      if (fresh) {
        setChatId(newChatId())
        setPageOverride('')
        setMessages([intro, help])
      } else {
        setMessages((prev) => [...prev, intro, help])
      }
      setWiz(out)
      setHistory([])
      setResult(null)
      setChecks(null)
      setEditing(null)
      setTab('panel')
      drawMode.current = 'guided'
      setMode('guided')
    } catch (e) {
      if (fresh) window.alert((e as Error).message)
      else fail(e)
    } finally {
      setBusy(false)
    }
  }

  const newDrawing = () => {
    setResult(null)
    setChecks(null)
    setTab('panel')
    setMode('quick')
    setExcelPanels([])
    setPageOverride('')
    start()
  }

  /** Switching mode starts that mode fresh: the other mode's messages, checks and drawing are cleared. */
  const switchMode = async (m: Mode) => {
    if (m === mode || (m === 'quick' && mode === 'guided') || busy || compareBusy) return
    const aside = mode === 'compare' || mode === 'pdf'
    if (m === 'compare' || m === 'pdf') {
      if (!aside) drawMode.current = mode === 'quick' ? 'quick' : 'guided'
      if (m === 'compare') setCompareOpened(true)
      else setPdfOpened(true)
      setMode(m)
      return
    }
    if (aside && (m === drawMode.current || (m === 'quick' && drawMode.current === 'guided'))) {
      setMode(drawMode.current) // back to the drawing as it was
      return
    }
    if (result?.ok && !window.confirm('Switching mode starts a new drawing. The current drawing and chat will be cleared. Continue?')) {
      return
    }
    setMode(m)
    setChatId(newChatId())
    setResult(null)
    setChecks(null)
    setEditing(null)
    setHistory([])
    setTab('panel')
    if (m === 'quick') {
      setMessages([say({ role: 'assistant', text: QUICK_INTRO })])
      return
    }
    setMessages([])
    setBusy(true)
    try {
      const fresh = await api.start()
      const out = await api.answer(fresh.state, 'mode', 'guided')
      setWiz(out)
      setMessages([say({ role: 'assistant', text: "OK, let's go step by step." }), say(stepMessage(out.step))])
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  /* ---------------------------------------------------------- view */

  const model = useMemo(() => {
    if (result?.ok) return fromSld(result.sld)
    // Guided answers belong to guided mode only; quick mode shows its own result
    if (mode === 'guided' && wiz && wiz.state.answers.mode === 'guided') return fromWizard(wiz.state)
    return null
  }, [result, wiz, mode])

  const composer: 'quick' | 'edit' | null = result?.ok ? 'edit' : mode === 'quick' ? 'quick' : null
  const progress = result?.ok ? 1 : mode === 'quick' || !wiz ? 0 : wiz.step.id === 'review' ? 0.96 : (wiz.step.index - 1) / wiz.step.total
  const progressLabel = result?.ok
    ? 'SLD ready'
    : mode === 'guided' && wiz && wiz.step.id !== 'review'
      ? `Step ${wiz.step.index} of ${wiz.step.total}`
      : mode === 'quick'
        ? 'Describe the panel or upload an Excel BOM'
        : 'Review'
  const twoBus = wiz?.state.answers.busbar_count === 2
  const aside = mode === 'compare' || mode === 'pdf'
  const editSection = editing !== null ? wiz?.state.sections[editing] : undefined

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark" aria-hidden><span /><span /><span /></span>
          Reverse SLD
        </div>
        <div className="segmented" role="group" aria-label="Mode">
          <button aria-pressed={mode === 'quick' || mode === 'guided'} onClick={() => switchMode('quick')}>Generate SLD</button>
          <button aria-pressed={mode === 'compare'} onClick={() => switchMode('compare')}>Compare SLDs</button>
          <button aria-pressed={mode === 'pdf'} onClick={() => switchMode('pdf')}>Edit PDF</button>
        </div>
        <label hidden={aside}>
          Page
          <select value={pageOverride} onChange={(e) => changePage(e.target.value)} aria-label="Page size override">
            <option value="">As chosen</option>
            {(config?.options.page_sizes ?? []).map((p) => (
              <option key={String(p.value)} value={String(p.value)}>{p.label}</option>
            ))}
          </select>
        </label>
        <button className="btn-ghost-light" onClick={() => setShowHistory(true)} disabled={busy || aside}>History</button>
        <button className="btn-ghost-light" onClick={newDrawing} disabled={busy || aside}>New drawing</button>
      </header>

      <div className="phases" hidden={aside} role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(progress * 100)} aria-label="Progress">
        {[0, 1, 2].map((i) => (
          <div className="phase-line" key={i}><i style={{ width: `${Math.max(2, progress * 100)}%` }} /></div>
        ))}
        <span className="phases-label">{progressLabel}</span>
      </div>

      <main className="main" hidden={aside}>
        <section className="chat" aria-label="Chat">
          <div className="messages" ref={listRef} aria-live="polite">
            {messages.map((m) => (
              <div key={m.id} className={`msg msg-${m.role} ${m.tone ? `msg-${m.tone}` : ''}`}>
                {m.step?.section && <span className="msg-section">{m.step.section}</span>}
                {m.text}
                {m.list && <ul>{m.list.map((l, i) => <li key={i} className={l.startsWith('Note:') || l.startsWith('Skipped:') ? 'msg-note' : undefined}>{l}</li>)}</ul>}
                {m.panels && (
                  <div className="msg-panels">
                    {m.panels.filter((p) => !p.error).length > 1 && (
                      <button className="chip chip-default msg-draw-all" disabled={busy} onClick={drawAll}
                        title="Every readable panel in one PDF; small panels share a sheet">
                        Draw all {m.panels.filter((p) => !p.error).length} panels together again
                      </button>
                    )}
                    {m.panels.map((p) => (
                      <button key={p.index} className="chip" disabled={busy || !!p.error} title={p.error ?? `Draw ${p.name}`}
                        onClick={() => drawPanel(p.index)}>
                        {p.name}{p.error ? ' (not readable)' : ''}
                      </button>
                    ))}
                  </div>
                )}
                {m.set && (
                  <div className="msg-set">
                    <div className="msg-set-links">
                      <a className="dl" href={m.set.pdf_url} download>
                        Download PDF ({m.set.sheets.length} {m.set.sheets.length === 1 ? 'page' : 'pages'})
                      </a>
                      <a className="dl" href={m.set.excel_url} download>Download Excel BOM</a>
                    </div>
                    <div className="msg-set-sheets">
                      {m.set.sheets.map((sh, i) => (
                        <a key={sh.image_url} href={sh.image_url} target="_blank" rel="noreferrer"
                          title={`Sheet ${i + 1}: ${sh.panels.join(', ')}`}>
                          <img src={sh.thumb_url} alt={`Sheet ${i + 1} of ${m.set!.sheets.length}`} loading="lazy" />
                          <span>Sheet {i + 1} · {sh.panels.length} {sh.panels.length === 1 ? 'panel' : 'panels'}</span>
                        </a>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            ))}
            {busy && (
              <div className="msg msg-assistant" aria-label="Working">
                <span className="typing"><span /><span /><span /></span>
              </div>
            )}
          </div>
          <Dock
            step={wiz?.step ?? null}
            busy={busy}
            composer={composer}
            maxChars={config?.options.limits.max_input_chars ?? 7000}
            canBack={history.length > 0 && !result?.ok}
            sections={wiz?.state.sections ?? []}
            checks={atReview ? checks : null}
            applyFixes={applyFixes}
            onShowChecks={() => setTab('panel')}
            onChip={(v, label) => answer(v, label)}
            onText={answerText}
            onSkip={() => answer('', 'Skip')}
            onBack={back}
            onEdit={setEditing}
            onAddMore={() => wiz && updateSections(wiz.state.sections, false)}
            onGenerate={generate}
            onSend={send}
            onExcel={sendExcel}
            onEditSections={result?.ok ? () => openForEdit(result.sld, result.sld.project.name || 'the drawing', false) : undefined}
          />
        </section>

        <Workspace
          tab={tab}
          onTab={setTab}
          model={model}
          result={result}
          warnings={result?.ok && !checks ? result.warnings : []}
          checks={checks}
          applyFixes={applyFixes}
          busy={busy}
          onToggleFixes={setApplyFixes}
          onApplyNow={checks?.source === 'edit' ? applyFixNow : undefined}
        />
      </main>

      {compareOpened && (
        <CompareView
          hidden={mode !== 'compare'}
          maxChars={config?.options.limits.max_input_chars ?? 7000}
          onBusy={setCompareBusy}
          onEdit={(it) => openForEdit(it.sld, it.name, true)}
        />
      )}

      {pdfOpened && (
        <Suspense fallback={<main className="main pe-loading" hidden={mode !== 'pdf'}>Loading the PDF editor…</main>}>
          <PdfEditView hidden={mode !== 'pdf'} />
        </Suspense>
      )}

      {showHistory && <HistoryDialog currentId={chatId} onOpen={openChat} onClose={() => setShowHistory(false)} />}

      {editSection && config && editing !== null && wiz && (
        <SectionEditor
          key={editSection.id}
          section={editSection}
          config={config}
          twoBus={twoBus}
          onClose={() => setEditing(null)}
          onDelete={() => {
            setEditing(null)
            updateSections(wiz.state.sections.filter((_, i) => i !== editing), true)
          }}
          onSave={(s) => {
            setEditing(null)
            updateSections(wiz.state.sections.map((x, i) => (i === editing ? s : x)), true)
          }}
        />
      )}
    </div>
  )
}
