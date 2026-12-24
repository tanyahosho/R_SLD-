import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api } from './api'
import { ChatResizer, useChatPanel } from './components/ChatPanel'
import { CompareView } from './components/CompareView'
import { Landing } from './components/Landing'
import { applyUiZoom, INTRO_ZOOM, UI_ZOOM } from './uiZoom'
import { TEMPLATE_NAME, TEMPLATE_URL } from './template'
import { Dock } from './components/Dock'
import { HistoryDialog } from './components/HistoryDialog'
import { alertBox, confirmBox } from './components/ConfirmBox'
import { ComponentsDialog } from './components/ComponentsDialog'
import { Workspace, type TabId } from './components/Workspace'
import { fromSld, fromWizard, setBuiltinZct, setExtraNames } from './describe'
import type { AppConfig, Checks, EarlierDrawing, ExcelPanel, GenerateResult, Message, PanelRows, Primitive, RowMark, SavedExcel, SetView, Sld, Step, WizardState } from './types'

type Mode = 'guided' | 'quick' | 'compare' | 'pdf'
interface Wiz { state: WizardState; step: Step }

// pdf.js is large: load the PDF editor only when it is opened
/** sessionStorage: the user passed the landing page in this browser session */
const STARTED_KEY = 'rsldStarted'
const PdfEditView = lazy(() => import('./pdfedit/PdfEditView').then((m) => ({ default: m.PdfEditView })))

const QUICK_INTRO =
  'Describe the panel item by item (quantity, rating, poles, type), or upload an Excel BOM. ' +
  'The page size is picked for you unless you name one.'

let msgId = 0
const say = (m: Omit<Message, 'id'>): Message => ({ ...m, id: ++msgId })

const newChatId = () =>
  typeof crypto.randomUUID === 'function' ? crypto.randomUUID() : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`

const SAVE_DELAY_MS = 800
/** A new drawing takes at least this long to appear, so making it reads as work done, not a flash (ms). */
const MIN_DRAW_MS = 2500
/** Wait out what is left of MIN_DRAW_MS since `since` (performance.now()). */
const drawPause = (since: number) =>
  new Promise<void>((done) => setTimeout(done, Math.max(0, MIN_DRAW_MS - (performance.now() - since))))

export default function App() {
  const [config, setConfig] = useState<AppConfig | null>(null)
  const applyConfig = useCallback((c: AppConfig) => {
    // the ELR option says "ZCT + ELR" only while the built-in ZCT is on (components.yaml)
    setBuiltinZct(c.options.feeder_extras.find((x) => x.value === 'ELR')?.label.includes('ZCT') !== false)
    setExtraNames(c.options.incoming_extras ?? [])
    setConfig(c)
  }, [])
  const [mode, setMode] = useState<Mode>('quick')
  const [excelPanels, setExcelPanels] = useState<ExcelPanel[]>([])
  const [excelName, setExcelName] = useState('')
  // the Excel panel on screen: its uploaded rows are shown beside the drawing (null: drawing not from an Excel)
  const [excelOpen, setExcelOpen] = useState<ExcelPanel | null>(null)
  /** Excel edits that can be undone (chat or table): the panel and drawing as they were before each one */
  // others: more panels changed in the same edit (All panels); open: the panel open before it, when it was another one
  const [excelUndo, setExcelUndo] = useState<{ panel: ExcelPanel; result: GenerateResult | null; page: string; others?: ExcelPanel[]; open?: ExcelPanel | null }[]>([])
  const [excelFile, setExcelFile] = useState('')
  // every panel of the Excel drawn together, shown in the Drawing section (not in the chat)
  const [setView, setSetView] = useState<SetView | null>(null)
  const [drawView, setDrawView] = useState<'all' | 'one'>('one')
  // switching to another panel of a set already drawn: busy, but nothing "working" in the chat
  const [silent, setSilent] = useState(false)
  // drawings made earlier in this chat (a new Excel or a new prompt replaced them on screen), and the number of
  // the one on screen: they stay in the chat and open again from "Drawings in this chat"
  const [earlier, setEarlier] = useState<EarlierDrawing[]>([])
  const [drawingN, setDrawingN] = useState(1)
  const [wiz, setWiz] = useState<Wiz | null>(null)
  const [history, setHistory] = useState<{ wiz: Wiz; msgCount: number }[]>([])
  const [messages, setMessages] = useState<Message[]>([])
  const [busy, setBusy] = useState(false)
  // the chat column: open / closed and its width (dragged at its edge)
  const chatPanel = useChatPanel()
  // the landing page shows first in each browser session, and again from the brand in the top bar
  // (after which a refresh keeps it)
  // (a link to …/#app opens the app straight away)
  const [landing, setLanding] = useState(() => sessionStorage.getItem(STARTED_KEY) !== '1' && window.location.hash !== '#app')
  const [result, setResult] = useState<GenerateResult | null>(null)
  const [pageOverride, setPageOverride] = useState('')
  const [tab, setTab] = useState<TabId>('panel')
  const [checks, setChecks] = useState<Checks | null>(null)
  const [applyFixes, setApplyFixes] = useState(true)
  const [chatId, setChatId] = useState(newChatId)
  const [showHistory, setShowHistory] = useState(false)
  // a short note that a button did its work (Update drawing, Undo change): it goes by itself
  const [toast, setToast] = useState<{ title: string; text: string; n: number } | null>(null)
  const notify = (title: string, text: string) => setToast((t) => ({ title, text, n: (t?.n ?? 0) + 1 }))
  useEffect(() => {
    if (!toast) return
    const id = window.setTimeout(() => setToast(null), 4000)
    return () => window.clearTimeout(id)
  }, [toast])
  // the landing page is drawn at INTRO_ZOOM, the app at UI_ZOOM (set before paint)
  useLayoutEffect(() => {
    const root = document.getElementById('root')
    if (root) applyUiZoom(root, landing ? INTRO_ZOOM : UI_ZOOM)
  }, [landing])
  const [showComponents, setShowComponents] = useState(false)
  // Compare mode lives beside the drawing chat: opening it keeps the current drawing for when you come back
  const [compareOpened, setCompareOpened] = useState(false)
  const [compareBusy, setCompareBusy] = useState(false)
  const [pdfOpened, setPdfOpened] = useState(false)
  // New drawing in Compare SLDs / Edit PDF: the view is opened again, empty
  const [compareKey, setCompareKey] = useState(0)
  const [pdfKey, setPdfKey] = useState(0)
  const drawMode = useRef<'guided' | 'quick'>('guided')
  const skipSave = useRef(false)
  /** Excel panels already announced in the chat: opening one again shows it without new chat messages. */
  const shownPanels = useRef(new Set<string>())
  const listRef = useRef<HTMLDivElement>(null)

  const push = useCallback((...m: Omit<Message, 'id'>[]) => setMessages((prev) => [...prev, ...m.map(say)]), [])
  const fail = useCallback((e: unknown) => push({ role: 'assistant', text: (e as Error).message, tone: 'error' }), [push])

  const stepMessage = (step: Step): Omit<Message, 'id'> => ({ role: 'assistant', text: step.question, step })

  /** A new drawing starts from a prompt or an Excel BOM (the step-by-step wizard is no longer offered). */
  const start = useCallback(() => {
    shownPanels.current = new Set()
    setChatId(newChatId())
    setExcelPanels([])
    setExcelUndo([])
    setExcelFile('')
    setEarlier([])
    setDrawingN(1)
    setWiz(null)
    setHistory([])
    setMessages([say({ role: 'assistant', text: QUICK_INTRO })])
  }, [])

  useEffect(() => {
    api.config().then(applyConfig).catch(() => undefined)
    start()
  }, [start, applyConfig])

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
        .save(chatId, chatTitle(), mode, { messages, wiz, result, pageOverride, excel: savedExcel(), earlier, drawingN })
        .catch((e: Error) => console.warn('Could not save the chat:', e.message))
    }, SAVE_DELAY_MS)
    return () => clearTimeout(id)
    // chatTitle reads the same state listed here
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chatId, messages, wiz, result, pageOverride, mode, excelPanels, excelOpen, setView, drawView, earlier, drawingN])

  const savedExcel = (): SavedExcel | null =>
    excelPanels.length
      ? { file: excelFile, name: excelName, panels: excelPanels, open: excelOpen?.name ?? null, setView, drawView }
      : null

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

  /* ---------------------------------------------------------- drawings in this chat */

  /** Put a drawing on screen with its Excel (a saved chat, or an earlier drawing of this chat). */
  const showDrawing = (d: Pick<EarlierDrawing, 'result' | 'pageOverride' | 'excel'>) => {
    const xl = d.excel
    shownPanels.current = new Set(xl?.open ? [xl.open] : [])
    setExcelPanels(xl?.panels ?? [])
    setExcelUndo([])
    setExcelName(xl?.name ?? '')
    setExcelFile(xl?.file ?? '')
    setExcelOpen(xl?.panels.find((p) => p.name === xl.open) ?? null)
    setSetView(xl?.setView ?? null)
    setDrawView(xl?.setView ? xl.drawView : 'one')
    setResult(d.result)
    setPageOverride(d.pageOverride)
    setChecks(null)
    setTab(d.result?.ok || xl?.setView ? 'drawing' : 'panel')
  }

  const hasDrawing = Boolean(result?.ok) || excelPanels.length > 0
  const drawingLabel = () =>
    excelFile || (result?.ok && result.sld.project.name !== 'Untitled Panel' ? result.sld.project.name : `Drawing ${drawingN}`)
  const current = (): EarlierDrawing => ({ n: drawingN, label: drawingLabel(), result, pageOverride, excel: savedExcel() })

  /** A new drawing is about to replace the one on screen: keep that one, with its Excel, in this chat. */
  const keepCurrent = () => {
    if (!hasDrawing) return
    setEarlier((e) => [...e, current()])
    setDrawingN(Math.max(drawingN, ...earlier.map((d) => d.n)) + 1)
    shownPanels.current = new Set()
    setExcelPanels([])
    setExcelUndo([])
    setExcelName('')
    setExcelFile('')
    setExcelOpen(null)
    setSetView(null)
    setDrawView('one')
    setResult(null)
    setChecks(null)
  }

  /** Open an earlier drawing of this chat; the one on screen takes its place in the list. */
  const openDrawing = (n: number) => {
    const target = earlier.find((d) => d.n === n)
    if (busy || !target) return
    setEarlier((e) => [...e.filter((d) => d.n !== n), ...(hasDrawing ? [current()] : [])].sort((a, b) => a.n - b.n))
    setDrawingN(n)
    showDrawing(target)
    push({ role: 'assistant', text: `Drawing ${n} is open again: ${target.label}.` })
  }

  const drawings = [...earlier.map((d) => ({ n: d.n, label: d.label, current: false })),
    ...(hasDrawing ? [{ n: drawingN, label: drawingLabel(), current: true }] : [])].sort((a, b) => a.n - b.n)

  const openChat = async (id: string) => {
    if (busy) return
    setShowHistory(false)
    setBusy(true)
    try {
      const saved = await api.history.get(id)
      skipSave.current = true
      showDrawing({ result: saved.result, pageOverride: saved.pageOverride ?? '', excel: saved.excel ?? null })
      setEarlier(saved.earlier ?? [])
      setDrawingN(saved.drawingN ?? 1)
      msgId = Math.max(msgId, ...saved.messages.map((m) => m.id))
      setChatId(saved.id)
      setMode(saved.mode === 'quick' ? 'quick' : 'guided')
      setMessages(saved.messages)
      setWiz(saved.wiz)
      setHistory([])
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

  /* ---------------------------------------------------------- generate + chat */

  const applyResult = (res: GenerateResult, okText: string, source: Checks['source'] = 'edit', quiet = false) => {
    if (res.ok) {
      setResult(res)
      setChecks(null)
      setTab('drawing')
      if (quiet) return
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
    const t0 = performance.now()
    push({ role: 'user', text: 'Apply suggested fixes' })
    try {
      const res = await api.generate(withPage(fix.sld))
      await drawPause(t0)
      applyResult(res, 'Fixed and generated.')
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
    const t0 = performance.now()
    const fix = checks?.source === 'review' && applyFixes ? checks.suggestion : null
    push({ role: 'user', text: fix ? `Apply ${fix.fixes.length} fix(es) and generate` : 'Generate SLD' })
    try {
      const base = checks?.source === 'review' ? checks.base : undefined
      const sld = fix ? fix.sld : base ?? (await api.build(wiz.state)).sld
      const res = await api.generate(withPage(sld))
      await drawPause(t0)
      applyResult(res, fix ? 'Fixes applied, SLD is ready.' : 'SLD is ready.', 'review')
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  // the request a question was asked about ("What rating is the MCCB?"): a short answer ("63A") completes it
  const asked = useRef<string | null>(null)
  const withAnswer = (text: string) => {
    const before = asked.current
    asked.current = null
    const fresh = /^\s*(?:please\s+)?(?:add|insert|remove|delete|drop|change|make|set|replace|rename|page|busbar|undo|draw)\b/i.test(text)
    return before && !fresh ? `${before} ${text}` : text
  }
  const askedAbout = (request: string, reply: string) => {
    if (/^(?:What|I don't know)\b/.test(reply.trim())) asked.current = request
  }

  const send = async (typed: string) => {
    const text = withAnswer(typed)
    // a drawing made from an Excel: the change is made in its rows, so the Excel stays the source
    const xl = result?.ok && excelOpen?.source && drawView === 'one' ? excelOpen : null
    if (xl) return sendExcelEdit(text, xl, typed)
    setBusy(true)
    const t0 = performance.now()
    push({ role: 'user', text: typed })
    try {
      const out = await api.chat(text, result?.ok ? result.sld : null)
      if (out.result?.ok && out.intent !== 'edit') await drawPause(t0)
      if (out.read) push({ role: 'assistant', text: out.read.text, list: out.read.list })
      if (out.reply) {
        const tone = out.intent === 'error' || (out.intent === 'clarify' && !out.result) ? 'warning' : undefined
        push({ role: 'assistant', text: out.reply, tone })
        if (tone) askedAbout(text, out.reply)
      }
      if (out.result && out.intent !== 'edit') {   // a new drawing from a prompt: the one on screen stays in the chat
        keepCurrent()
        setExcelOpen(null)
        setSetView(null)
        setDrawView('one')
      }
      if (out.result) applyResult(out.result, out.intent === 'edit' ? 'Drawing updated.' : 'SLD is ready.')
    } catch (e) {
      askedAbout(text, (e as Error).message)
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  /** Chat edit on an Excel drawing: the rows change (added / changed rows are highlighted), then it is drawn again. */
  const sendExcelEdit = async (text: string, p: ExcelPanel, typed = text) => {
    const src = p.source
    if (!src) return
    setBusy(true)
    push({ role: 'user', text: typed })
    try {
      const out = await api.excelEdit({
        panel: p.name, sheet: src.sheet, header: src.header, rows: src.rows, marks: src.marks ?? [],
        links: p.links ?? {}, message: text, page: pageOverride,
      })
      if (!out.panel || !out.result) {
        push({ role: 'assistant', tone: out.panel ? 'error' : 'warning', text: out.reply })
        askedAbout(text, out.reply)
        return
      }
      if (out.page) setPageOverride(out.page)
      push({ role: 'assistant', text: out.reply })
      if (!out.result.ok) {   // the rows are not kept: fix the request, or edit the rows
        applyResult(out.result, '')
        return
      }
      const next = out.panel
      setExcelUndo((u) => [...u.slice(-29), { panel: p, result, page: pageOverride }])
      setExcelPanels((all) => all.map((x) => (x.name === p.name ? next : x)))
      setExcelOpen(next)
      applyResult(out.result, 'Drawing updated.')
    } catch (e) {
      askedAbout(text, (e as Error).message)
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  const readPanel = (p: ExcelPanel) =>
    push({ role: 'assistant', text: `Read from the Excel, panel ${p.name}:`, list: [...p.read_as, ...p.notes.map((n) => `Note: ${n}`)] })

  const sendExcel = async (file: File) => {
    if (busy) return
    // The same Excel again (changed by the user, maybe saved as "name (1).xlsx"): update this drawing, no question
    const base = (n: string) => n.replace(/\.[^.]+$/, '').replace(/\s*\(\d+\)$/, '').trim().toLowerCase()
    const update = excelPanels.length > 0 && !!excelFile && base(file.name) === base(excelFile)
    // a different Excel makes a new drawing; the one on screen stays in this chat, under "Drawings in this chat"
    setBusy(true)
    const t0 = performance.now()
    push({ role: 'user', text: update ? `Uploaded the updated ${file.name}` : `Uploaded ${file.name}` })
    try {
      const data = await new Promise<string>((resolve, reject) => {
        const r = new FileReader()
        r.onload = () => resolve(String(r.result).split(',', 2)[1] ?? '')
        r.onerror = () => reject(new Error(`${file.name} could not be opened.`))
        r.readAsDataURL(file)
      })
      const out = await api.excel(file.name, data, pageOverride)
      const name = file.name.replace(/\.[^.]+$/, '')
      // several panels: draw them all together first, so the screen changes once, when the whole drawing is ready
      // (not the first panel, then all of them)
      const ready = out.panels.filter((p) => p.sld)
      const set = ready.length > 1
        ? await api.drawSet(ready.map((p) => p.sld as Sld), pageOverride, name).catch((e: Error) => e)
        : null
      await drawPause(t0)
      if (!update) keepCurrent()
      setExcelPanels(out.panels)
      setExcelUndo([])
      setExcelName(name)
      shownPanels.current = new Set()
      const drawn = out.panels.find((p) => p.name === out.drawn && p.sld)
      if (drawn && out.panels.length === 1 && out.result?.ok) shownPanels.current.add(drawn.name)
      setExcelOpen(drawn ?? null)
      setExcelFile(file.name)
      const many = out.panels.length > 1
      if (drawn && !many) readPanel(drawn)   // several panels: their details are in the Drawing section
      const bad = out.panels.filter((p) => p.error)
      setSetView(null)
      setDrawView('one')
      if (many) {
        push({
          role: 'assistant',
          text: `This file has ${out.panels.length} panels. All of them are drawn in the Drawing section; ` +
            'open any one there to see it. To change a panel, change the Excel and upload it again.',
          list: bad.map((p) => `Note: ${p.name} could not be read: ${p.error}`),
        })
      } else if (bad.length) {
        push({ role: 'assistant', tone: 'error', text: `${bad[0].name}: ${bad[0].error}`, list: bad[0].notes.map((n) => `Skipped: ${n}`) })
      }
      if (out.result && many && out.result.ok) {   // kept open for editing; no message, the panels are shown together
        setResult(out.result)
        setChecks(null)
      } else if (out.result) applyResult(out.result, update ? 'Drawing updated from the Excel.' : 'SLD is ready.')
      // several panels: all of them together, like the consultant's board schedule (same render as the first panel)
      if (set instanceof Error) fail(set)   // the first panel stays on screen
      else if (set) showSet(set)
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  /** Draw these panels into one PDF, shown in the Drawing section (pages with several panels each).
   *  "Auto" page: one big sheet; a chosen page size: as many pages of that size as needed. The caller handles `busy`.
   *  `since`: when the drawing was asked for, to take at least MIN_DRAW_MS from then. */
  const drawSetOf = async (ready: ExcelPanel[], name: string, page: string, since?: number) => {
    const out = await api.drawSet(ready.map((p) => p.sld as Sld), page, name)
    if (since !== undefined) await drawPause(since)
    showSet(out)
  }

  /** Show the panels drawn together (or say why they could not be). */
  const showSet = (out: Awaited<ReturnType<typeof api.drawSet>>) => {
    const skipped = out.skipped.map((s) => `Skipped: ${s.name}: ${s.errors[0] ?? 'it has errors'}`)
    if (!out.ok || !out.sheets || !out.pdf_url || !out.excel_url) {
      push({ role: 'assistant', tone: 'error', text: out.errors[0] ?? 'The panels could not be drawn.', list: skipped })
      return
    }
    const drawnCount = out.sheets.reduce((n, s) => n + s.panels.length, 0)
    const pages = out.sheets.length
    setSetView({ pdf_url: out.pdf_url, excel_url: out.excel_url, page: out.page ?? '', drawing_no: out.drawing_no ?? '',
      sheets: out.sheets, skipped })
    setDrawView('all')
    setTab('drawing')
    push({
      role: 'assistant',
      tone: 'ok',
      text: `${drawnCount} panels drawn on ${pages} ${out.page} ${pages === 1 ? 'page' : 'pages'} (drawing ${out.drawing_no}). ` +
        'See them in the Drawing section.',
    })
  }

  // A set drawn before the pages kept where each part is (no regions): draw it again once, quietly, with the
  // same drawing number and page, so pointing at an Excel row marks its part on the page.
  const regionsAsked = useRef('')
  useEffect(() => {
    const sv = setView
    if (!sv || busy || sv.sheets.some((s) => s.regions) || regionsAsked.current === sv.pdf_url) return
    const ready = excelPanels.filter((p) => p.sld)
    if (ready.length < 2) return
    regionsAsked.current = sv.pdf_url
    api.drawSet(ready.map((p) => p.sld as Sld), sv.page, excelName, sv.drawing_no)
      .then((out) => {
        if (!out.ok || !out.sheets || !out.pdf_url || !out.excel_url) return
        setSetView((cur) => (cur && cur.pdf_url === sv.pdf_url
          ? { ...cur, pdf_url: out.pdf_url!, excel_url: out.excel_url!, sheets: out.sheets! } : cur))
      })
      .catch(() => { /* the pages stay as they are, only without the highlight */ })
  }, [setView, busy, excelPanels, excelName])

  /** "Draw all" button: again, e.g. after choosing another page size in the top bar. */
  const drawAll = async (page: string = pageOverride) => {
    if (busy) return
    const ready = excelPanels.filter((p) => p.sld)
    if (!ready.length) {
      push({ role: 'assistant', tone: 'error', text: 'Upload the Excel file again to draw its panels.' })
      return
    }
    setBusy(true)
    const t0 = performance.now()
    try {
      await drawSetOf(ready, excelName, page, t0)
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
    }
  }

  /** The rows of the open Excel panel were edited beside the drawing: read them again and draw that panel.
   *  Nothing goes into the chat when it works (the chat shows only what was typed or uploaded there); a row
   *  that cannot be drawn still says so. */
  const updateExcelRows = async (header: string[], rows: string[][], marks: RowMark[], basis: (string[] | null)[]) => {
    const p = excelOpen
    if (busy || !p?.source) return
    setBusy(true)
    setSilent(true)
    try {
      const out = await api.excelRows(p.name, p.source.sheet, header, rows, pageOverride, basis)
      if (out.panel.error || !out.result) {
        push({ role: 'assistant', tone: 'error', text: `${p.name}: ${out.panel.error ?? 'it could not be drawn.'}` })
        return
      }
      if (!out.result.ok) {   // keep the edited rows on screen to fix them; the problems are listed in Checks
        applyResult(out.result, '')
        return
      }
      const next: ExcelPanel = out.panel.source ? { ...out.panel, source: { ...out.panel.source, marks } } : out.panel
      const all = excelPanels.map((x) => (x.name === p.name ? next : x))
      // edited on All panels: the panels are drawn together again, and stay on screen
      const together = drawView === 'all' && setView && all.filter((x) => x.sld).length > 1
      const set = together ? await api.drawSet(all.filter((x) => x.sld).map((x) => x.sld as Sld), pageOverride, excelName) : null
      setExcelUndo((u) => [...u.slice(-29), { panel: p, result, page: pageOverride }])
      setExcelPanels(all)
      setExcelOpen(next)
      applyResult(out.result, `${p.name} updated.`, 'edit', true)
      if (set) showSet(set)
      else setDrawView('one')
      notify('Drawing updated', `${p.name} is redrawn with your changes.`)
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
      setSilent(false)
    }
  }

  /** All panels: the rows of one or more panels were edited beside the pages. Each panel changed is read again;
   *  only when all of them can be drawn are they kept, and the panels are drawn together again. A panel that
   *  cannot be drawn says so, and the edited rows stay on screen to fix them. */
  const updateExcelAll = async (changes: PanelRows[]) => {
    if (busy || !changes.length) return
    setBusy(true)
    setSilent(true)
    try {
      let all = excelPanels
      const before: ExcelPanel[] = []
      let last: { panel: ExcelPanel; result: GenerateResult } | null = null
      for (const c of changes) {
        const p = all.find((x) => x.name === c.name)
        if (!p?.source) continue
        const out = await api.excelRows(p.name, p.source.sheet, c.header, c.rows, pageOverride, c.basis)
        if (out.panel.error || !out.result) {
          push({ role: 'assistant', tone: 'error', text: `${p.name}: ${out.panel.error ?? 'it could not be drawn.'}` })
          return
        }
        if (!out.result.ok) {   // nothing is kept: the edited rows stay on screen, the problems are listed in Checks
          applyResult(out.result, '')
          return
        }
        const next: ExcelPanel = out.panel.source ? { ...out.panel, source: { ...out.panel.source, marks: c.marks } } : out.panel
        before.push(p)
        all = all.map((x) => (x.name === p.name ? next : x))
        last = { panel: next, result: out.result }
      }
      if (!last) return
      const together = drawView === 'all' && setView && all.filter((x) => x.sld).length > 1
      const set = together ? await api.drawSet(all.filter((x) => x.sld).map((x) => x.sld as Sld), pageOverride, excelName) : null
      const names = before.map((p) => p.name).join(', ')
      setExcelUndo((u) => [...u.slice(-29), { panel: before[0], others: before.slice(1), open: excelOpen, result, page: pageOverride }])
      setExcelPanels(all)
      setExcelOpen(last.panel)
      applyResult(last.result, `${names} updated.`, 'edit', true)
      if (set) showSet(set)
      else setDrawView('one')
      notify('Drawing updated', `${names} ${before.length === 1 ? 'is' : 'are'} redrawn with your changes.`)
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
      setSilent(false)
    }
  }

  /** Undo the last Excel edit (made in the chat or in the table): its rows and drawing come back as they were. */
  const undoExcel = async () => {
    const last = excelUndo[excelUndo.length - 1]
    if (busy || !last) return
    setExcelUndo((u) => u.slice(0, -1))
    const back = [last.panel, ...(last.others ?? [])]
    const all = excelPanels.map((x) => back.find((b) => b.name === x.name) ?? x)
    const names = back.map((p) => p.name).join(', ')
    setExcelPanels(all)
    setExcelOpen(last.open !== undefined ? last.open : last.panel)
    setPageOverride(last.page)
    // a button beside the Excel rows: nothing in the chat, the rows and drawing just come back
    if (last.result?.ok) applyResult(last.result, `${names}: last change undone.`, 'edit', true)
    notify('Change undone', `${names} ${back.length === 1 ? 'is' : 'are'} back to how ${back.length === 1 ? 'it was' : 'they were'} before your last change.`)
    // on All panels: the panels are drawn together again, as they were before the change
    if (drawView === 'all' && setView && all.filter((x) => x.sld).length > 1) {
      setBusy(true)
      setSilent(true)
      try {
        showSet(await api.drawSet(all.filter((x) => x.sld).map((x) => x.sld as Sld), last.page, excelName))
      } catch (e) {
        fail(e)
      } finally {
        setBusy(false)
        setSilent(false)
      }
    }
  }

  /** keepView: All panels stays on screen (its rows are opened to edit beside it) */
  const drawPanel = async (index: number, keepView = false) => {
    const p = excelPanels[index]
    if (busy) return
    if (!p?.sld) {
      push({ role: 'assistant', tone: 'error', text: p ? `${p.name}: ${p.error}` : 'Upload the Excel file again to draw this panel.' })
      return
    }
    // A panel of a multi-panel Excel was already drawn at upload, and so was a panel opened before:
    // opening it just switches the drawing, with nothing in the chat. Otherwise show the request,
    // the panel details and "ready" in the chat.
    const quiet = excelPanels.length > 1 || shownPanels.current.has(p.name)
    setBusy(true)
    setSilent(quiet)
    if (!quiet) push({ role: 'user', text: `Draw ${p.name}` })
    try {
      if (!quiet) readPanel(p)
      const t0 = performance.now()
      const res = await api.generate(withPage(p.sld))
      if (!quiet) await drawPause(t0)
      applyResult(res, `${p.name} is ready.`, 'edit', quiet)
      if (res.ok) shownPanels.current.add(p.name)
      setExcelOpen(p)
      if (!keepView) setDrawView('one')
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
      setSilent(false)
    }
  }

  const changePage = async (size: string) => {
    setPageOverride(size)
    if (setView && drawView === 'all') {   // all panels on screen: draw them again on this page size
      await drawAll(size)
      return
    }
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
    if (fresh && result?.ok && !(await confirmBox({ title: 'Start a new drawing?', text: 'Editing this SLD clears the current drawing and chat. They stay in History.', ok: 'Start editing' }))) {
      return
    }
    setBusy(true)
    try {
      const out = await api.fromSld(sld)
      const intro = say({ role: 'user', text: `Edit ${label}` })
      const help = say({
        role: 'assistant',
        text: `${label} is open. Press Generate SLD to make the drawing; it is saved in History.`,
      })
      if (fresh) {
        setChatId(newChatId())
        setExcelPanels([])
        setExcelUndo([])
        setExcelOpen(null)
        setSetView(null)
        setPageOverride('')
        setMessages([intro, help])
      } else {
        setMessages((prev) => [...prev, intro, help])
      }
      setWiz(out)
      setHistory([])
      setResult(null)
      setChecks(null)
      setTab('panel')
      drawMode.current = 'guided'
      setMode('guided')
    } catch (e) {
      if (fresh) void alertBox('This SLD could not be opened', (e as Error).message)
      else fail(e)
    } finally {
      setBusy(false)
    }
  }

  const newDrawing = async () => {
    if (mode === 'compare' || mode === 'pdf') {
      const what = mode === 'compare' ? 'The uploaded SLDs and the comparison are cleared.' : 'The open PDF is closed. Download it first if you need the edited file.'
      if (!(await confirmBox({ title: 'Start a new drawing?', text: what, ok: 'New drawing' }))) return
      if (mode === 'compare') setCompareKey((k) => k + 1)
      else setPdfKey((k) => k + 1)
      return
    }
    setResult(null)
    setExcelOpen(null)
    setSetView(null)
    setDrawView('one')
    setChecks(null)
    setTab('panel')
    setMode('quick')
    setExcelPanels([])
    setExcelUndo([])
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
    if (result?.ok && !(await confirmBox({ title: 'Switch mode?', text: 'Switching mode starts a new drawing. The current drawing and chat stay in History.', ok: 'Switch mode' }))) {
      return
    }
    setMode(m)
    setChatId(newChatId())
    setExcelPanels([])
    setExcelUndo([])
    setExcelFile('')
    setResult(null)
    setExcelOpen(null)
    setSetView(null)
    setDrawView('one')
    setChecks(null)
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
        ? 'Not drawn yet'
        : 'Review'
  const aside = mode === 'compare' || mode === 'pdf'
  // A drawing made from an Excel BOM is changed in the Excel and uploaded again, not edited section by section
  const fromExcel = excelPanels.length > 0

  const enterApp = () => {
    sessionStorage.setItem(STARTED_KEY, '1')
    setLanding(false)
  }
  /** Back to the landing page from the brand. A refresh then shows the landing page again, not the app:
   *  forget that this session passed it, and drop an #app link that would skip it. */
  const showLanding = () => {
    sessionStorage.removeItem(STARTED_KEY)
    if (window.location.hash === '#app') window.history.replaceState(null, '', window.location.pathname + window.location.search)
    setLanding(true)
    window.scrollTo(0, 0)
  }
  if (landing) return <Landing onStart={enterApp} />

  return (
    <div className="app">
      <header className="topbar">
        <button className="brand brand-btn" onClick={showLanding} title="About SLD">
          <span className="brand-mark" aria-hidden><span /><span /><span /></span>
          SLD
        </button>
        <div className="segmented" role="group" aria-label="Mode">
          <button aria-pressed={mode === 'quick' || mode === 'guided'} onClick={() => switchMode('quick')}>Generate SLD</button>
          <button aria-pressed={mode === 'compare'} onClick={() => switchMode('compare')}>Compare SLDs</button>
          <button aria-pressed={mode === 'pdf'} onClick={() => switchMode('pdf')}>Edit PDF</button>
        </div>
        <div className="topbar-actions">
          {!aside && (
            <>
              <button className="btn-ghost-light" onClick={() => setShowComponents(true)} disabled={busy}
                title="Add your own components and symbols">Components</button>
              <button className="btn-ghost-light" onClick={() => setShowHistory(true)} disabled={busy}>History</button>
              <a className="btn-ghost-light btn-tpl" href={TEMPLATE_URL} download={TEMPLATE_NAME}
                title="A blank Excel sheet with the column headings: fill one row per item, then upload it">
                <svg viewBox="0 0 20 20" aria-hidden><path d="M10 3v10M5.5 8.5 10 13l4.5-4.5M4 16.5h12" /></svg>
                Download template
              </a>
            </>
          )}
          <button className="btn-ghost-light btn-new" onClick={() => void newDrawing()} disabled={busy || compareBusy}>
            <svg viewBox="0 0 20 20" aria-hidden><path d="M10 4v12M4 10h12" /></svg>
            New drawing
          </button>
        </div>
      </header>

      <main className={`main main-resizable ${chatPanel.open ? '' : 'main-chat-closed'}`} style={chatPanel.style} hidden={aside}>
        {!chatPanel.open && (
          <button className="chat-rail" onClick={() => chatPanel.setOpen(true)} aria-label="Show chat" title="Show chat">
            <svg viewBox="0 0 20 20" aria-hidden><path d="M7.5 4.5 13 10l-5.5 5.5" /></svg>
            <span>Chat</span>
          </button>
        )}
        <section className="chat chat-with-head" aria-label="Chat" hidden={!chatPanel.open}>
          <div className={`chat-head ${result?.ok ? 'phases-done' : ''} ${busy ? 'phases-busy' : ''}`}>
            <div className="phases" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(progress * 100)} aria-label="Progress">
              <span className="phase-lamp" aria-hidden />
              <span className="phases-label">{progressLabel}</span>
            </div>
            <label className="page-pick">
              <span>Page</span>
              <select value={pageOverride} onChange={(e) => changePage(e.target.value)} aria-label="Page size">
                <option value="">Auto</option>
                {(config?.options.page_sizes ?? []).map((p) => (
                  <option key={String(p.value)} value={String(p.value)}>{p.label}</option>
                ))}
              </select>
            </label>
            <button className="chat-close" onClick={() => chatPanel.setOpen(false)} aria-label="Hide chat" title="Hide chat">
              <svg viewBox="0 0 20 20" aria-hidden><path d="M12.5 4.5 7 10l5.5 5.5" /></svg>
            </button>
            <div className="phase-line" aria-hidden><i style={{ width: `${progress * 100}%` }} /></div>
          </div>
          <div className="messages" ref={listRef} aria-live="polite">
            {messages.map((m) => (
              <div key={m.id} className={`msg msg-${m.role} ${m.tone ? `msg-${m.tone}` : ''}`}>
                {m.step?.section && <span className="msg-section">{m.step.section}</span>}
                {m.text}
                {m.list && <ul>{m.list.map((l, i) => <li key={i} className={l.startsWith('Note:') || l.startsWith('Skipped:') ? 'msg-note' : undefined}>{l}</li>)}</ul>}
              </div>
            ))}
            {busy && !silent && (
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
            onGenerate={generate}
            onSend={send}
            onExcel={sendExcel}
            fromExcel={fromExcel}
          />
          <ChatResizer width={chatPanel.width} onWidth={chatPanel.setWidth} onClose={() => chatPanel.setOpen(false)} />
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
          excel={result?.ok ? excelOpen : null}
          excelFile={excelFile}
          onExcelUpdate={updateExcelRows}
          onExcelUndo={excelUndo.length ? undoExcel : undefined}
          set={setView}
          panels={excelPanels.map((p, index) => ({ index, name: p.name, error: p.error }))}
          excelAll={excelPanels}
          drawView={drawView}
          onDrawView={setDrawView}
          onOpenPanel={drawPanel}
          onExcelUpdateAll={updateExcelAll}
          onRedrawSet={() => drawAll()}
          drawings={drawings}
          onOpenDrawing={openDrawing}
        />
      </main>

      {compareOpened && (
        <CompareView
          key={compareKey}
          hidden={mode !== 'compare'}
          maxChars={config?.options.limits.max_input_chars ?? 7000}
          onBusy={setCompareBusy}
          onEdit={(it) => { if (it.sld) openForEdit(it.sld, it.name, true) }}
        />
      )}

      {pdfOpened && (
        <Suspense fallback={<main className="main pe-loading" hidden={mode !== 'pdf'}>Loading the PDF editor…</main>}>
          <PdfEditView key={pdfKey} hidden={mode !== 'pdf'} fresh={pdfKey > 0} />
        </Suspense>
      )}

      {/* on <body>, outside #root: the app's CSS zoom must not move or shrink it */}
      {toast && createPortal(
        <div key={toast.n} className="toast" role="status">
          <svg viewBox="0 0 20 20" aria-hidden><circle cx="10" cy="10" r="8.5" /><path d="M6 10.4 8.7 13 14 7.4" /></svg>
          <span>
            <b>{toast.title}</b>
            {toast.text}
          </span>
        </div>,
        document.body,
      )}
      {showHistory && <HistoryDialog currentId={chatId} onOpen={openChat} onClose={() => setShowHistory(false)} />}
      {showComponents && (
        <ComponentsDialog
          onClose={() => setShowComponents(false)}
          onChanged={() => { api.config().then(applyConfig).catch(() => undefined) }}
        />
      )}

    </div>
  )
}
