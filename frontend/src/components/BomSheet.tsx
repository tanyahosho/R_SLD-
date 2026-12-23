import { useRef, useState } from 'react'
import type { BomRow } from '../types'

const UNDO_MAX = 100
const COLS = [
  { key: 'category', label: 'Category', cls: undefined },
  { key: 'item', label: 'Item', cls: 'xl-desc' },
  { key: 'spec', label: 'Specification', cls: 'xl-desc' },
  { key: 'qty', label: 'Qty', cls: 'xl-qty' },
  { key: 'unit', label: 'Unit', cls: 'xl-qty' },
] as const
type Key = (typeof COLS)[number]['key']
type Mark = '' | 'new' | 'changed'
interface Row { cells: Record<Key, string>; mark: Mark }

const toRows = (rows: BomRow[]): Row[] =>
  rows.map((r) => ({ cells: { category: r.category, item: r.item, spec: r.spec, qty: String(r.qty), unit: r.unit }, mark: '' }))

const qtyOf = (v: string) => Number(v.trim().replace(',', '.'))

/** An uploaded BOM sheet shown like a spreadsheet, the same look whether it is read or edited. Edit
 *  (its button sits in the file's name plate): change a cell, add or delete a row, Undo step by step;
 *  Save puts the rows back into the comparison. Rows added or changed stay highlighted. */
export function BomSheet({ name, rows: start, busy, editing, onSave, onCancel }: {
  name: string
  rows: BomRow[]
  busy: boolean
  editing: boolean
  /** resolves true when saved (then the sheet leaves edit mode) */
  onSave: (rows: BomRow[]) => Promise<boolean>
  onCancel: () => void
}) {
  const [rows, setRows] = useState<Row[]>(() => toRows(start))
  const [past, setPast] = useState<Row[][]>([])
  const [problem, setProblem] = useState('')
  // the cell being typed in: keys typed in one cell make one undo step
  const typing = useRef('')
  const dirty = past.length > 0
  // saved, or another upload: show the rows as they are now
  const [seen, setSeen] = useState(start)
  if (seen !== start) {
    setSeen(start)
    setRows(toRows(start))
    setPast([])
    setProblem('')
  }

  const change = (next: Row[]) => {
    setPast((p) => [...p.slice(-(UNDO_MAX - 1)), rows])
    setRows(next)
    setProblem('')
  }
  const undo = () => {
    const prev = past[past.length - 1]
    if (!prev) return
    typing.current = ''
    setRows(prev)
    setPast(past.slice(0, -1))
  }
  const setCell = (ri: number, k: Key, v: string) => {
    const next = rows.map((r, i) => (i === ri ? { cells: { ...r.cells, [k]: v }, mark: r.mark || 'changed' } : r))
    if (past.length && typing.current === `${ri}:${k}`) setRows(next)
    else change(next)
    typing.current = `${ri}:${k}`
  }
  const blank = (): Row => ({ cells: { category: 'Other', item: '', spec: '', qty: '1', unit: 'No' }, mark: 'new' })
  const addAfter = (ri: number) => { typing.current = ''; change([...rows.slice(0, ri + 1), blank(), ...rows.slice(ri + 1)]) }
  const remove = (ri: number) => { typing.current = ''; change(rows.filter((_, i) => i !== ri)) }

  const cancel = () => {
    setRows(toRows(start))
    setPast([])
    setProblem('')
    onCancel()
  }
  const save = async () => {
    if (busy || !dirty) return
    const kept = rows.filter((r) => r.cells.item.trim() || r.cells.spec.trim())   // fully empty rows are dropped
    const bad = kept.findIndex((r) => !r.cells.item.trim() || !(qtyOf(r.cells.qty) > 0))
    if (bad >= 0) {
      const r = kept[bad]
      setProblem(`Row ${rows.indexOf(r) + 1}: ${r.cells.item.trim() ? 'write a quantity above 0' : 'write the item'}.`)
      return
    }
    const sheet = start[0]?.section_name ?? 'BOM'
    await onSave(kept.map((r) => ({
      section_id: 'BOM', section_name: sheet, category: r.cells.category.trim() || 'Other', item: r.cells.item.trim(),
      spec: r.cells.spec.trim(), qty: qtyOf(r.cells.qty), unit: r.cells.unit.trim() || 'No', tags: '',
    })))
  }
  return (
    <div className="xl-side cmp-bom-edit" aria-label={editing ? `Edit BOM ${name}` : `BOM ${name}`}>
      {editing && (
        <div className="xl-bar">
          <button className="btn btn-small" disabled={busy || !dirty} onClick={save} title="Save and compare again">Save</button>
          <button className="btn btn-quiet btn-small" disabled={busy} onClick={() => addAfter(rows.length - 1)}>Add row</button>
          <button className="btn btn-quiet btn-small" disabled={busy || !dirty} onClick={undo} title="Undo the last change (Ctrl+Z)">Undo</button>
          <span className="spacer" />
          <button className="link-btn" disabled={busy} onClick={cancel} title="Leave edit mode and drop the changes">Cancel</button>
        </div>
      )}
      {problem && <p className="cmp-edit-problem" role="alert">{problem}</p>}
      <div className="xl-scroll">
        <table className={`xl-table xl-edit ${editing ? '' : 'xl-view'}`}>
          <thead>
            <tr>
              <th className="xl-rn" aria-label="Row number" />
              {COLS.map((c) => <th key={c.key} scope="col">{c.label}</th>)}
              <th aria-label="Row actions" />
            </tr>
          </thead>
          <tbody>
            {rows.map((r, ri) => (
              <tr key={ri} className={r.mark ? `xl-row-${r.mark}` : undefined}>
                <td className="xl-rn">{ri + 1}</td>
                {COLS.map((c) => (
                  <td key={c.key} className={[c.cls, c.key === 'qty' ? 'num' : ''].join(' ').trim() || undefined}
                    title={!editing && r.cells[c.key].length > 24 ? r.cells[c.key] : undefined}>
                    {!editing ? r.cells[c.key] : <input className="xl-cell" value={r.cells[c.key]} maxLength={160} disabled={busy}
                      inputMode={c.key === 'qty' ? 'decimal' : undefined}
                      aria-label={`Row ${ri + 1}, ${c.label}`}
                      onFocus={() => { typing.current = '' }}
                      onChange={(e) => setCell(ri, c.key, e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') save()
                        if (e.key === 'z' && (e.ctrlKey || e.metaKey) && !e.shiftKey) { e.preventDefault(); undo() }
                      }} />}
                  </td>
                ))}
                <td className="xl-actions">
                  {editing && <>
                    <button className="link-btn" disabled={busy} onClick={() => addAfter(ri)} title="Add a row below" aria-label={`Add a row below row ${ri + 1}`}>+</button>
                    <button className="link-btn" disabled={busy} onClick={() => remove(ri)} title="Delete this row" aria-label={`Delete row ${ri + 1}`}>×</button>
                  </>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
