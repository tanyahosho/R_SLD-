import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { ExcelPanel, PanelRows, RowMark } from '../types'
import { toApp } from '../uiZoom'

const NUM = /^-?\d+(?:[.,]\d+)?$/
const UNDO_MAX = 100

/** orig: the row's place in the rows as drawn (null: added here), so it still finds its part on the drawing */
interface Row { cells: string[]; mark: RowMark; orig: number | null }

/** A part clicked on the drawing: its Excel row (row: index in source.rows). n changes on every click. */
export interface RowRequest { panel: string; row: number; n: number }

/** What each row was last read as (null: a row added here), so an edit the app cannot read keeps the row's part */
const basisOf = (p: ExcelPanel, rows: Row[]): (string[] | null)[] =>
  rows.map((r) => (r.orig === null ? null : p.source?.basis?.[r.orig] ?? p.source?.rows[r.orig] ?? null))

const fromSource = (p: ExcelPanel | null): Row[] =>
  (p?.source?.rows ?? []).map((r, i) => ({ cells: [...r], mark: p?.source?.marks?.[i] ?? '', orig: i }))

/** A row the app could not draw (a name it does not know): the reason it gave, else null.
 *  Only for the rows as drawn (the reasons are about them), and only rows with no part on the drawing. */
function missingOf(p: ExcelPanel, cells: string[], linked: boolean): string | null {
  if (linked) return null
  const d = descOf(p.source?.header ?? [])
  const text = (d >= 0 ? cells[d] ?? '' : cells.join(' ')).trim().toLowerCase()
  if (!text) return null
  return (p.notes ?? []).find((n) => /^not drawn/i.test(n) && n.toLowerCase().includes(text)) ?? null
}

const descOf = (header: string[]) => header.findIndex((h) => /desc/i.test(h))
const qtyOf = (header: string[]) => header.findIndex((h) => /^\s*(qty|quantity|nos?)\b/i.test(h))

/** The rows of one panel while they are edited: change a cell, add or delete a row, Undo step by step. */
function useRowEditor(panel: ExcelPanel | null) {
  const [rows, setRows] = useState<Row[]>(() => fromSource(panel))
  const [past, setPast] = useState<Row[][]>([])
  // the cell being typed in ("row:col"): keys typed in one cell make one undo step; reset on focus
  const typing = useRef('')
  // the row just added (Add row / +): it is brought into view and its first cell focused
  const added = useRef<string | null>(null)
  // another panel, or this one drawn again: its rows as they are now
  useEffect(() => {
    setRows(fromSource(panel))
    setPast([])
    typing.current = ''
  }, [panel])
  const header = panel?.source?.header ?? []
  const cols = Math.max(header.length, ...rows.map((r) => r.cells.length), 1)
  const change = (next: Row[]) => {
    setPast((p) => [...p.slice(-(UNDO_MAX - 1)), rows])
    setRows(next)
  }
  const undo = () => {
    const prev = past[past.length - 1]
    if (!prev) return
    typing.current = ''
    setRows(prev)
    setPast(past.slice(0, -1))
  }
  const reset = () => {
    setRows(fromSource(panel))
    setPast([])
    typing.current = ''
  }
  const setCell = (ri: number, ci: number, v: string) => {
    const next = rows.map((r, i) => (i === ri
      ? { ...r, cells: Array.from({ length: cols }, (_, j) => (j === ci ? v : r.cells[j] ?? '')), mark: (r.mark || 'changed') as RowMark }
      : r))
    // typing in the same cell is one undo step: keep the state before the first key
    if (past.length && typing.current === `${ri}:${ci}`) setRows(next)
    else change(next)
    typing.current = `${ri}:${ci}`
  }
  const blank = (): Row => ({ cells: Array.from({ length: cols }, () => ''), mark: 'new', orig: null })
  const addAfter = (ri: number) => {
    typing.current = ''
    added.current = String(ri + 1)
    change([...rows.slice(0, ri + 1), blank(), ...rows.slice(ri + 1)])
  }
  const remove = (ri: number) => { typing.current = ''; change(rows.filter((_, i) => i !== ri)) }
  return { rows, cols, dirty: past.length > 0, undo, reset, setCell, addAfter, remove, typing, added }
}

/** The rows of one panel as the inputs see them (one panel on its own, or one panel of All panels) */
interface Editor {
  rows: Row[]
  cols: number
  dirty: boolean
  undo: () => void
  setCell: (ri: number, ci: number, v: string) => void
  addAfter: (ri: number) => void
  remove: (ri: number) => void
  typing: React.MutableRefObject<string>
}

type RowMap = Record<string, Row[]>

/** The panels that can be edited in All panels (a panel too long to show whole cannot) */
const sourceMap = (panels: ExcelPanel[]): RowMap =>
  Object.fromEntries(panels.filter((p) => p.source && !p.source.more).map((p) => [p.name, fromSource(p)]))

/** All panels in edit mode: the rows of every panel can be changed, one Undo for all of them.
 *  The panels changed are the ones whose rows are not the rows they started from. */
function useAllEditor() {
  const [base, setBase] = useState<RowMap | null>(null)
  const [rows, setRows] = useState<RowMap>({})
  const [past, setPast] = useState<RowMap[]>([])
  // the cell being typed in ("panel|row:col"): keys typed in one cell make one undo step
  const typing = useRef('')
  // the row just added: its data-row id ("panel index:row"), brought into view and focused
  const added = useRef<string | null>(null)
  const start = (panels: ExcelPanel[]) => {
    const m = sourceMap(panels)
    setBase(m)
    setRows(m)
    setPast([])
    typing.current = ''
  }
  const clear = () => {
    setBase(null)
    setRows({})
    setPast([])
    typing.current = ''
  }
  const change = (next: RowMap) => {
    setPast((p) => [...p.slice(-(UNDO_MAX - 1)), rows])
    setRows(next)
  }
  const undo = () => {
    const prev = past[past.length - 1]
    if (!prev) return
    typing.current = ''
    setRows(prev)
    setPast(past.slice(0, -1))
  }
  const changed = base ? Object.keys(rows).filter((n) => rows[n] !== base[n]) : []
  /** the editor of one panel (index: its place in panels), or null when it is not being edited */
  const of = (p: ExcelPanel, index: number): Editor | null => {
    const list = rows[p.name]
    if (!list) return null
    const cols = Math.max(p.source?.header.length ?? 0, ...list.map((r) => r.cells.length), 1)
    const put = (next: Row[]) => ({ ...rows, [p.name]: next })
    return {
      rows: list, cols, dirty: past.length > 0, undo, typing,
      setCell: (ri, ci, v) => {
        const next = list.map((r, i) => (i === ri
          ? { ...r, cells: Array.from({ length: cols }, (_, j) => (j === ci ? v : r.cells[j] ?? '')), mark: (r.mark || 'changed') as RowMark }
          : r))
        const key = `${p.name}|${ri}:${ci}`
        if (past.length && typing.current === key) setRows(put(next))
        else change(put(next))
        typing.current = key
      },
      addAfter: (ri) => {
        typing.current = ''
        added.current = `${index}:${ri + 1}`
        const blank: Row = { cells: Array.from({ length: cols }, () => ''), mark: 'new', orig: null }
        change(put([...list.slice(0, ri + 1), blank, ...list.slice(ri + 1)]))
      },
      remove: (ri) => { typing.current = ''; change(put(list.filter((_, i) => i !== ri))) },
    }
  }
  return { on: base !== null, rows, dirty: past.length > 0, changed, start, clear, of, added }
}

/** A row was just added: scroll it into the middle of the box and put the cursor in its first cell,
 *  so the user can type straight away without scrolling to it. added: the row's data-row id. */
function useFocusAdded(added: React.MutableRefObject<string | null>, rows: unknown, box: React.RefObject<HTMLDivElement | null>) {
  useLayoutEffect(() => {
    const id = added.current
    if (id === null) return
    added.current = null
    const tr = box.current?.querySelector<HTMLElement>(`tr[data-row="${id}"]`)
    if (!tr) return
    tr.querySelector<HTMLInputElement>('input')?.focus({ preventScroll: true })
    showRow(box.current, id)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows])
}

/** One row's cells as inputs, then its + / × buttons. Focusing a cell picks the row (its part is marked). */
function EditCells({ ed, ri, cols, header, busy, onEnter, onFocusRow }: {
  ed: Editor; ri: number; cols: number; header: string[]; busy: boolean
  onEnter: () => void; onFocusRow: (ri: number) => void
}) {
  const r = ed.rows[ri]
  const descCol = descOf(header)
  const qtyCol = qtyOf(header)
  return (
    <>
      {Array.from({ length: cols }, (_, i) => (
        <td key={i} className={i === descCol ? 'xl-desc' : i === qtyCol ? 'xl-qty' : undefined}>
          {i < ed.cols && (
            <input className="xl-cell" value={r.cells[i] ?? ''} maxLength={120} disabled={busy}
              aria-label={`Row ${ri + 1}, ${header[i] || `column ${i + 1}`}`}
              onFocus={() => { ed.typing.current = ''; onFocusRow(ri) }}
              onChange={(e) => ed.setCell(ri, i, e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') onEnter()
                if (e.key === 'z' && (e.ctrlKey || e.metaKey) && !e.shiftKey) { e.preventDefault(); ed.undo() }
              }} />
          )}
        </td>
      ))}
      <td className="xl-actions">
        <button className="link-btn" disabled={busy} onClick={() => ed.addAfter(ri)} title="Add a row below" aria-label={`Add a row below row ${ri + 1}`}>+</button>
        <button className="link-btn" disabled={busy} onClick={() => ed.remove(ri)} title="Delete this row" aria-label={`Delete row ${ri + 1}`}>×</button>
      </td>
    </>
  )
}

/** Update drawing / Add row / Undo / Cancel, over the rows being edited */
function EditBar({ ed, busy, label, addTo, onUpdate, onCancel }: {
  ed: Editor; busy: boolean; label?: string; addTo?: string; onUpdate: () => void; onCancel: () => void
}) {
  return (
    <div className="xl-bar">
      <button className="btn btn-small" disabled={busy || !ed.dirty} onClick={onUpdate} title="Draw the drawing again from these rows (Enter)">
        Update drawing
      </button>
      <button className="btn btn-quiet btn-small" disabled={busy} onClick={() => ed.addAfter(ed.rows.length - 1)}
        title={addTo ? `Add a row at the end of ${addTo}` : undefined}>Add row</button>
      <button className="btn btn-quiet btn-small" disabled={busy || !ed.dirty} onClick={ed.undo} title="Undo the last change (Ctrl+Z)">
        Undo
      </button>
      {label && <span className="xl-bar-name">{label}</span>}
      <span className="spacer" />
      <button className="link-btn" disabled={busy} onClick={onCancel} title="Leave edit mode and drop the changes">Cancel</button>
    </div>
  )
}

/** The row at the top of the scroll box (the one the user is looking at), or null */
function topRow(box: HTMLElement): HTMLElement | null {
  const top = box.getBoundingClientRect().top
  const head = box.querySelector('thead')?.getBoundingClientRect().height ?? 0
  for (const tr of box.querySelectorAll<HTMLElement>('tr[data-row]')) {
    if (tr.getBoundingClientRect().bottom > top + head + 2) return tr
  }
  return null
}

/** Keeps a row where it is on screen while edit mode starts (an edit bar shows up, rows grow to inputs) */
function useKeepPlace(box: React.RefObject<HTMLDivElement | null>) {
  const anchor = useRef<{ id: string; y: number; focus: boolean } | null>(null)
  /** call before the change: id of the row to keep in place, or the row at the top */
  const mark = (id: string | null, focus: boolean) => {
    const el = box.current
    if (!el) return
    const tr = id !== null ? el.querySelector<HTMLElement>(`tr[data-row="${id}"]`) : topRow(el)
    if (tr) anchor.current = { id: tr.dataset.row ?? '', y: tr.getBoundingClientRect().top, focus }
  }
  /** call after the change was drawn */
  const restore = useCallback(() => {
    const el = box.current
    const a = anchor.current
    if (!el || !a) return
    anchor.current = null
    const tr = el.querySelector<HTMLElement>(`tr[data-row="${a.id}"]`)
    if (!tr) return
    el.scrollTop += toApp(tr.getBoundingClientRect().top - a.y)
    if (a.focus) (tr.querySelector<HTMLInputElement>('td.xl-desc input') ?? tr.querySelector<HTMLInputElement>('input'))?.focus({ preventScroll: true })
  }, [box])
  return { mark, restore }
}

/** Bring a row into the middle of the scroll box (a part was clicked on the drawing) */
function showRow(box: HTMLElement | null, id: string) {
  requestAnimationFrame(() => {
    const tr = box?.querySelector<HTMLElement>(`tr[data-row="${id}"]`)
    if (!box || !tr) return
    const b = box.getBoundingClientRect()
    const r = tr.getBoundingClientRect()
    const head = box.querySelector('thead')?.getBoundingClientRect().height ?? 0
    if (r.top >= b.top + head && r.bottom <= b.bottom) return
    box.scrollTo({ top: box.scrollTop + toApp(r.top - b.top - b.height / 2 + r.height / 2), behavior: 'smooth' })
  })
}

interface Props {
  panel: ExcelPanel
  file: string
  busy: boolean
  /** Draw this panel again from the edited rows (marks: which rows were added / changed) */
  onUpdate?: (header: string[], rows: string[][], marks: RowMark[], basis: (string[] | null)[]) => void
  /** undo the last Excel edit made in the chat or here; absent when there is nothing to undo */
  onUndoEdit?: () => void
  /** The pointer is on a row: the parts of the drawing it made ([] when it leaves) */
  onHover?: (keys: string[]) => void
  /** A row was clicked: keep its parts of the drawing highlighted ([] to clear) */
  onPick?: (keys: string[]) => void
  /** a part clicked on the drawing: pick its row and bring it into view */
  select?: RowRequest | null
}

/** The uploaded Excel rows of the panel on screen, beside its drawing / BOM. Read-only until Edit: then
 *  the same rows turn into inputs where they are; Update drawing reads them again like an uploaded file.
 *  Clicking a row marks its part on the drawing, and clicking a part on the drawing picks its row. */
export function ExcelSide({ panel, file, busy, onUpdate, onUndoEdit, onHover, onPick, select }: Props) {
  const src = panel.source
  const ed = useRowEditor(panel)
  const [editing, setEditing] = useState(false)
  const [picked, setPicked] = useState<number | null>(null)
  const pickedRef = useRef<number | null>(null)
  useEffect(() => { pickedRef.current = picked }, [picked])
  const box = useRef<HTMLDivElement>(null)
  const place = useKeepPlace(box)
  useFocusAdded(ed.added, ed.rows, box)
  const shownName = useRef(panel.name)
  // another panel: out of edit mode, nothing picked. This panel drawn again (Update drawing): the row
  // picked stays picked, with its parts marked on the new drawing.
  useEffect(() => {
    setEditing(false)
    const same = shownName.current === panel.name
    shownName.current = panel.name
    const ri = same ? pickedRef.current : null
    const keep = ri !== null && ri < (panel.source?.rows.length ?? 0) ? ri : null
    setPicked(keep)
    onPick?.(keep === null ? [] : panel.links?.[String(keep)] ?? [])
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [panel])
  useEffect(() => () => onHover?.([]), [onHover])
  useEffect(() => () => onPick?.([]), [onPick])
  const { restore } = place
  useLayoutEffect(() => { if (editing) restore() }, [editing, restore])
  const keysOf = (ri: number) => {
    const o = ed.rows[ri]?.orig
    return o === null || o === undefined ? [] : panel.links?.[String(o)] ?? []
  }
  // a part clicked on the drawing: its row is picked and scrolled into view
  useEffect(() => {
    if (!select || select.panel !== panel.name) return
    const ri = ed.rows.findIndex((r) => r.orig === select.row)
    if (ri < 0) return
    setPicked(ri)
    onPick?.(keysOf(ri))
    showRow(box.current, String(ri))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [select?.n])
  if (!src) return null
  const descCol = descOf(src.header)
  const cols = Math.max(src.header.length, ed.cols, 1)

  const startEdit = () => {
    place.mark(picked !== null ? String(picked) : null, picked !== null)
    setEditing(true)
  }
  const cancel = () => {
    ed.reset()
    setEditing(false)
  }
  const update = () => {
    if (!onUpdate || busy || !ed.dirty) return
    onUpdate(src.header, ed.rows.map((r) => r.cells), ed.rows.map((r) => r.mark), basisOf(panel, ed.rows))
  }
  // a row with a description that drew nothing (rows as drawn only: while nothing is edited)
  const undrawn = (ri: number) =>
    !editing && !ed.dirty && descCol >= 0 && Boolean(ed.rows[ri]?.cells[descCol]?.trim()) && !keysOf(ri).length
  // click a row: its parts of the drawing stay highlighted; click it again to clear (while editing,
  // a row is picked when one of its cells is clicked, and stays picked)
  const pick = (ri: number, toggle = true) => {
    const again = toggle && picked === ri
    if (!toggle && picked === ri) return
    setPicked(again ? null : ri)
    onPick?.(again ? [] : keysOf(ri))
  }
  const nNew = ed.rows.filter((r) => r.mark === 'new').length
  const nChanged = ed.rows.filter((r) => r.mark === 'changed').length
  const missing = (ri: number) => (ed.dirty ? null : missingOf(panel, ed.rows[ri]?.cells ?? [], keysOf(ri).length > 0))

  return (
    <aside className="xl-side" aria-label={`Your Excel: ${panel.name}`}>
      <header className="xl-head">
        <div>
          <h4><svg className="xl-icon" viewBox="0 0 20 20" aria-hidden><rect x="2" y="3" width="16" height="14" rx="2" /><path d="M2 8h16M2 12.5h16M8 3v14" /></svg>Your Excel</h4>
          <p>
            {file ? `${file} · ` : ''}sheet {src.sheet} · panel {panel.name} · {ed.rows.length} rows
            {src.more ? ` (and ${src.more} more, not shown)` : ''}
          </p>
          {nNew + nChanged > 0 && (
            <p className="xl-legend">
              {nNew + nChanged > 0 && <span><i className="xl-key xl-key-edited" aria-hidden />{nNew + nChanged} edited
                {nNew > 0 && nChanged > 0 ? ` (${nNew} added, ${nChanged} changed)` : nNew > 0 ? ' (added)' : ' (changed)'}</span>}
            </p>
          )}
        </div>
        <div className="xl-head-actions">
          {onUndoEdit && !editing && (
            <button className="btn btn-quiet btn-small" disabled={busy} onClick={onUndoEdit}
              title="Undo the last change to these rows (made in the chat or here) and draw them as before">
              Undo change
            </button>
          )}
          {onUpdate && !editing && (
            <button className="btn btn-quiet btn-small" disabled={busy || src.more > 0} onClick={startEdit}
              title={src.more ? 'This panel is too long to edit here: change the Excel file and upload it again' : 'Edit these rows where they are'}>
              Edit
            </button>
          )}
        </div>
      </header>
      {onUpdate && editing && <EditBar ed={ed} busy={busy} onUpdate={update} onCancel={cancel} />}
      <div className="xl-scroll" ref={box} onMouseLeave={() => onHover?.([])}>
        <table className={`xl-table ${editing ? 'xl-edit' : ''}`}>
          {src.header.length > 0 && (
            <thead>
              <tr>
                <th className="xl-rn" aria-label="Row number" />
                {Array.from({ length: cols }, (_, i) => <th key={i} scope="col">{src.header[i] ?? ''}</th>)}
                {editing && <th aria-label="Row actions" />}
              </tr>
            </thead>
          )}
          <tbody>
            {ed.rows.map((r, ri) => (
              <tr key={ri} data-row={ri} className={[r.mark ? `xl-row-${r.mark}` : '', picked === ri ? 'xl-row-picked' : '',
                  missing(ri) || undrawn(ri) ? 'xl-row-undrawn' : ''].join(' ').trim() || undefined}
                title={missing(ri) ? `${missing(ri)}. Write it the way the Components list names it, then Update drawing.`
                  : undrawn(ri) ? 'Not on the drawing: this part is not drawn, so nothing is marked' : undefined}
                onMouseEnter={() => onHover?.(keysOf(ri))} onClick={() => { if (!editing) pick(ri) }}>
                <td className="xl-rn" onClick={() => { if (editing) pick(ri) }}>{ri + 1}</td>
                {editing
                  ? <EditCells ed={ed} ri={ri} cols={cols} header={src.header} busy={busy} onEnter={update} onFocusRow={(i) => pick(i, false)} />
                  : Array.from({ length: cols }, (_, i) => {
                    const v = r.cells[i] ?? ''
                    return <td key={i} className={NUM.test(v) ? 'num' : undefined}>{v}</td>
                  })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </aside>
  )
}

/** All panels view: the whole uploaded Excel, one block of rows per panel under its name. Edit in the header
 *  turns the rows of every panel into inputs right where they are, so any panel can be changed; Update drawing
 *  draws again every panel that was changed. */
export function ExcelAll({ panels, file, busy, onOpen, onUpdate, onUndo, onHover, onPick, select }: {
  panels: ExcelPanel[]
  /** undo the last change to the rows (Update drawing, or made in the chat): rows and drawing as before */
  onUndo?: () => void
  file: string
  busy: boolean
  /** open this panel (its index in panels) on its own */
  onOpen?: (index: number) => void
  /** the rows edited here: every panel changed, drawn again (staying on all panels) */
  onUpdate?: (changes: PanelRows[]) => void
  /** The pointer is on a row of a panel: the parts of the drawing it made ([] when it leaves) */
  onHover?: (panel: string, keys: string[]) => void
  /** A row was clicked: keep its parts highlighted and zoom to them ([] to clear) */
  onPick?: (panel: string, keys: string[]) => void
  /** a part clicked on the drawing: pick its row and bring it into view */
  select?: RowRequest | null
}) {
  const [picked, setPicked] = useState<string | null>(null)   // "panel index:row"
  const box = useRef<HTMLDivElement>(null)
  const place = useKeepPlace(box)
  const ed = useAllEditor()
  const editing = ed.on
  useFocusAdded(ed.added, ed.rows, box)
  useEffect(() => () => onHover?.('', []), [onHover])
  useEffect(() => () => onPick?.('', []), [onPick])
  // the panels drawn again (rows updated, or a change undone): out of edit mode, the rows as they are now
  useEffect(() => {
    if (ed.on) ed.clear()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [panels])
  const { restore } = place
  useLayoutEffect(() => { if (editing) restore() }, [editing, restore])
  const keysOf = (index: number, ri: number) => {
    const p = panels[index]
    if (!p) return []
    const list = ed.rows[p.name]
    const o = list ? list[ri]?.orig : ri
    return o === null || o === undefined ? [] : p.links?.[String(o)] ?? []
  }
  // the panels drawn again (rows updated): the row picked keeps its parts marked on the new drawing
  useEffect(() => {
    if (!picked) return
    const [i, ri] = picked.split(':').map(Number)
    const p = panels[i]
    if (p) onPick?.(p.name, p.links?.[String(ri)] ?? [])
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [panels])
  // a part clicked on the drawing: its row is picked and scrolled into view
  useEffect(() => {
    if (!select) return
    const index = panels.findIndex((p) => p.name === select.panel)
    if (index < 0) return
    const list = ed.rows[select.panel]
    const ri = list ? list.findIndex((r) => r.orig === select.row) : select.row
    if (ri < 0) return
    const id = `${index}:${ri}`
    setPicked(id)
    onPick?.(select.panel, keysOf(index, ri))
    showRow(box.current, id)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [select?.n])
  const shown = panels.map((p, index) => ({ p, index })).filter(({ p }) => p.source)
  // the panel in view: the one whose name row was last scrolled past (Add row adds to it when no row is picked)
  const [inView, setInView] = useState<number | null>(null)
  const trackView = useCallback(() => {
    const el = box.current
    if (!el) return
    let cur: number | null = null
    for (const tr of el.querySelectorAll<HTMLElement>('tr.xl-all-name')) {
      if (tr.offsetTop <= el.scrollTop + 48) cur = Number(tr.dataset.row?.slice(5))
      else break
    }
    setInView(cur)
  }, [])
  useLayoutEffect(() => { trackView() }, [trackView, panels])
  if (!shown.length) return null
  const first = shown[0].p.source!
  const cols = Math.max(1, ...shown.map(({ p }) => Math.max(p.source!.header.length, ...p.source!.rows.map((r) => r.length))),
    ...Object.values(ed.rows).flatMap((list) => list.map((r) => r.cells.length)))
  const sameHead = (h: string[]) => h.length === first.header.length && h.every((c, i) => c === first.header[i])
  const total = shown.reduce((n, { p }) => n + p.source!.rows.length, 0)
  const sheets = [...new Set(shown.map(({ p }) => p.source!.sheet))]
  // a panel too long to show whole cannot be edited here; every other panel can
  const editable = shown.filter(({ p }) => !p.source!.more)
  // Add row: at the end of the panel of the row picked, else of the panel in view
  const pickedIndex = picked ? Number(picked.split(':')[0]) : null
  const target = [pickedIndex, inView].map((i) => editable.find((x) => x.index === i)).find(Boolean) ?? editable[0]
  const targetEd = editing && target ? ed.of(target.p, target.index) : null
  const headRow = (h: string[]) => (
    <tr className="xl-all-head">
      <th className="xl-rn" aria-label="Row number" />
      {Array.from({ length: cols }, (_, i) => <th key={i} scope="col">{h[i] ?? ''}</th>)}
    </tr>
  )
  const pick = (index: number, ri: number, toggle = true) => {
    const id = `${index}:${ri}`
    if (!toggle && picked === id) return
    const again = toggle && picked === id
    setPicked(again ? null : id)
    onPick?.(panels[index].name, again ? [] : keysOf(index, ri))
  }
  const startEdit = () => {
    if (busy || !editable.length) return
    // the row picked (else the row at the top) stays where it is on screen while the rows turn into inputs
    place.mark(picked, picked !== null)
    ed.start(panels)
  }
  const update = () => {
    if (!onUpdate || busy || !ed.dirty) return
    const changes: PanelRows[] = panels.filter((p) => ed.changed.includes(p.name)).map((p) => {
      const list = ed.rows[p.name]
      return { name: p.name, header: p.source?.header ?? [], rows: list.map((r) => r.cells), marks: list.map((r) => r.mark), basis: basisOf(p, list) }
    })
    if (changes.length) onUpdate(changes)
  }
  const nChanged = ed.changed.length
  return (
    <aside className="xl-side" aria-label="Your Excel: all panels">
      <header className="xl-head">
        <div>
          <h4><svg className="xl-icon" viewBox="0 0 20 20" aria-hidden><rect x="2" y="3" width="16" height="14" rx="2" /><path d="M2 8h16M2 12.5h16M8 3v14" /></svg>Your Excel</h4>
          <p>
            {file ? `${file} · ` : ''}{sheets.length === 1 ? `sheet ${sheets[0]}` : `${sheets.length} sheets`} · {shown.length} panels · {total} rows
          </p>
        </div>
        {!editing && (onUpdate || onUndo) && (
          <div className="xl-head-actions">
            {onUndo && (
              <button className="btn btn-quiet btn-small" disabled={busy} onClick={onUndo}
                title="Undo the last change to the rows (made here or in the chat) and draw them as before">
                Undo change
              </button>
            )}
            {onUpdate && (
              <button className="btn btn-quiet btn-small" disabled={busy || !editable.length} onClick={startEdit}
                title={editable.length ? 'Edit the rows of any panel here'
                  : 'These panels are too long to edit here: change the Excel file and upload it again'}>
                Edit
              </button>
            )}
          </div>
        )}
      </header>
      {targetEd && (
        <EditBar ed={targetEd} busy={busy} addTo={target!.p.name} onUpdate={update} onCancel={ed.clear}
          label={nChanged ? `Editing all panels · ${nChanged} changed` : 'Editing all panels'} />
      )}
      <div className="xl-scroll" ref={box} onMouseLeave={() => onHover?.('', [])} onScroll={trackView}>
        <table className={`xl-table ${editing ? 'xl-all-editing' : ''}`}>
          {first.header.length > 0 && <thead>{headRow(first.header)}</thead>}
          {shown.map(({ p, index }) => {
            const src = p.source!
            const pe = ed.of(p, index)
            const rows = pe ? pe.rows.map((r) => r.cells) : src.rows
            return (
              <tbody key={index} className={`xl-all-panel ${pe ? 'xl-edit' : ''}`}>
                <tr className="xl-all-name" data-row={`name-${index}`}>
                  <th colSpan={cols + 1} scope="rowgroup">
                    {onOpen && !p.error ? (
                      <button className="link-btn" disabled={busy} onClick={() => onOpen(index)} title={`Open ${p.name} on its own`}>
                        {p.name}
                      </button>
                    ) : p.name}
                    <span>{rows.length} rows{src.more ? `, ${src.more} more not shown` : ''}{p.error ? ', not drawn' : ''}
                      {editing && !pe ? ', too long to edit here' : ''}</span>
                    {ed.changed.includes(p.name) && <span className="xl-all-editing-tag">Edited</span>}
                  </th>
                </tr>
                {src.header.length > 0 && !sameHead(src.header) && headRow(src.header)}
                {rows.map((r, ri) => {
                  const keys = keysOf(index, ri)
                  const id = `${index}:${ri}`
                  const mark = pe ? pe.rows[ri].mark : src.marks?.[ri]
                  const undrawn = !pe && Boolean(r.some((c) => c.trim())) && !keys.length
                  const why = pe && ed.dirty ? null : missingOf(p, r, keys.length > 0)
                  return (
                    <tr key={ri} data-row={id} className={[mark ? `xl-row-${mark}` : '', picked === id ? 'xl-row-picked' : '',
                        why || undrawn ? 'xl-row-undrawn' : ''].join(' ').trim() || undefined}
                      title={why ? `${why}. Write it the way the Components list names it, then Update drawing.`
                        : undrawn ? 'Not on the drawing: this part is not drawn, so nothing is marked' : undefined}
                      onMouseEnter={() => onHover?.(p.name, keys)}
                      onClick={() => { if (!pe) pick(index, ri) }}>
                      <td className="xl-rn" onClick={() => { if (pe) pick(index, ri) }}>{ri + 1}</td>
                      {pe
                        ? <EditCells ed={pe} ri={ri} cols={cols} header={src.header} busy={busy} onEnter={update}
                            onFocusRow={(i) => pick(index, i, false)} />
                        : Array.from({ length: cols }, (_, i) => {
                          const v = r[i] ?? ''
                          return <td key={i} className={NUM.test(v) ? 'num' : undefined}>{v}</td>
                        })}
                    </tr>
                  )
                })}
              </tbody>
            )
          })}
        </table>
      </div>
    </aside>
  )
}
