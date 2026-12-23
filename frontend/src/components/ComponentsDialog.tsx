import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import type { Placement, SymbolOutline, UserComponent } from '../types'
import { confirmBox } from './ConfirmBox'

interface Props {
  onClose: () => void
  /** A component was added, changed or deleted: the app reloads its chips (feeder types / extras). */
  onChanged: () => void
}

const PLACEMENTS: { value: Placement; label: string; hint: string }[] = [
  { value: 'breaker', label: 'In place of the breaker', hint: 'It is the switching device itself: a new breaker type for the Incoming and for outgoing feeders.' },
  { value: 'on_line', label: 'On the line', hint: 'It sits in the line, just above the breaker (Incoming or outgoing feeder).' },
  { value: 'beside_line', label: 'Beside the line', hint: 'It sits beside the line, joined by a short line (Incoming or outgoing feeder).' },
]
const CATEGORIES = ['accessory', 'meter', 'relay', 'switch']

interface Form {
  name: string
  label: string
  description: string
  rating: string
  placement: Placement
  category: string
  rating_style: 'amp' | 'af_at'
}

const EMPTY: Form = { name: '', label: '', description: '', rating: '', placement: 'on_line', category: 'accessory', rating_style: 'amp' }

const readFile = (f: File) =>
  new Promise<string>((ok, bad) => {
    const r = new FileReader()
    r.onload = () => ok(String(r.result))
    r.onerror = () => bad(new Error('The picture could not be read.'))
    r.readAsDataURL(f)
  })

/** The traced outline as SVG: ink filled, holes cut out (even-odd). */
function Outline({ sym, size = 64 }: { sym: SymbolOutline; size?: number }) {
  const d = sym.paths
    .filter((p) => p.length >= 3)
    .map((p) => 'M' + p.map(([x, y]) => `${(x * 100).toFixed(2)} ${(-y * 100).toFixed(2)}`).join(' L') + ' Z')
    .join(' ')
  return (
    <svg width={size} height={size} viewBox="-55 -55 110 110" aria-hidden>
      <path d={d} fill="currentColor" fillRule="evenodd" />
    </svg>
  )
}

/** How it will sit on an outgoing feeder: the line, the breaker, and the new symbol. */
function OnFeeder({ sym, placement, label }: { sym: SymbolOutline; placement: Placement; label: string }) {
  const d = sym.paths
    .filter((p) => p.length >= 3)
    .map((p) => 'M' + p.map(([x, y]) => `${(x * 40).toFixed(2)} ${(-y * 40).toFixed(2)}`).join(' L') + ' Z')
    .join(' ')
  const symAt = (x: number, y: number) => (
    <g transform={`translate(${x} ${y})`}>
      <path d={d} fill="currentColor" fillRule="evenodd" />
    </g>
  )
  const text = label || 'NEW'
  return (
    <svg className="uc-feeder" viewBox="0 0 200 230" role="img" aria-label={`Preview: ${text} ${placement.replace('_', ' ')}`}>
      <line x1="10" y1="215" x2="190" y2="215" stroke="currentColor" strokeWidth="4" />
      {placement === 'breaker' ? (
        <>
          <line x1="100" y1="215" x2="100" y2="182" stroke="currentColor" strokeWidth="1.5" />
          {symAt(100, 162)}
          <line x1="100" y1="142" x2="100" y2="12" stroke="currentColor" strokeWidth="1.5" />
          <text x="128" y="166" fontSize="11" fill="currentColor">63A TPN {text}</text>
        </>
      ) : (
        <>
          <line x1="100" y1="215" x2="100" y2="12" stroke="currentColor" strokeWidth="1.5" />
          <path d="M100 150 A14 14 0 0 1 100 178" fill="none" stroke="currentColor" strokeWidth="1.5" />
          <rect x="95" y="151" width="5" height="26" fill="var(--plate)" />
          <text x="122" y="168" fontSize="11" fill="currentColor">63A TPN MCCB</text>
          {placement === 'on_line' ? (
            <>
              <rect x="80" y="72" width="40" height="40" fill="var(--plate)" />
              {symAt(100, 92)}
              <text x="128" y="96" fontSize="11" fill="currentColor">{text}</text>
            </>
          ) : (
            <>
              <line x1="100" y1="92" x2="62" y2="92" stroke="currentColor" strokeWidth="1.2" />
              <rect x="22" y="72" width="40" height="40" fill="var(--plate)" />
              {symAt(42, 92)}
              <text x="42" y="64" fontSize="11" fill="currentColor" textAnchor="middle">{text}</text>
            </>
          )}
        </>
      )}
    </svg>
  )
}

/** Components the user adds without code: name, words, where it is drawn, BOM lines, and a picture of its symbol. */
export function ComponentsDialog({ onClose, onChanged }: Props) {
  const ref = useRef<HTMLDialogElement>(null)
  const [items, setItems] = useState<UserComponent[] | null>(null)
  const [error, setError] = useState('')
  const [editing, setEditing] = useState<string | null>(null)   // id, or '' for a new one
  const [form, setForm] = useState<Form>(EMPTY)
  const [image, setImage] = useState<string | null>(null)
  const [outline, setOutline] = useState<SymbolOutline | null>(null)
  const [busy, setBusy] = useState(false)
  const [saved, setSaved] = useState('')

  useEffect(() => {
    ref.current?.showModal()
    api.userComponents.list().then(setItems).catch((e: Error) => setError(e.message))
  }, [])

  const set = <K extends keyof Form>(k: K, v: Form[K]) => setForm((f) => ({ ...f, [k]: v }))

  const startNew = () => {
    setEditing('')
    setForm(EMPTY)
    setImage(null)
    setOutline(null)
    setError('')
    setSaved('')
  }

  const startEdit = (c: UserComponent) => {
    setEditing(c.id)
    setForm({
      name: c.name,
      label: c.label,
      description: c.description ?? '',
      rating: c.rating ?? '',
      placement: c.placement,
      category: c.category === 'breaker' ? 'accessory' : c.category,
      rating_style: c.rating_style === 'af_at' ? 'af_at' : 'amp',
    })
    setImage(null)
    setOutline(c.symbol)
    setError('')
    setSaved('')
  }

  const pick = async (f: File | undefined) => {
    if (!f) return
    setError('')
    setBusy(true)
    try {
      const data = await readFile(f)
      const out = await api.userComponents.trace(data)
      setImage(data)
      setOutline(out)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const save = async () => {
    setError('')
    setBusy(true)
    try {
      const body = {
        name: form.name,
        label: form.label,
        words: '',
        description: form.description,
        rating: form.placement === 'breaker' ? '' : form.rating,
        placement: form.placement,
        category: form.category,
        rating_style: form.rating_style,
        bom_items: [],
        image,
      }
      const out = editing ? await api.userComponents.update(editing, body) : await api.userComponents.add(body)
      setItems(await api.userComponents.list())
      setEditing(null)
      setSaved(`${out.name} is saved. Write "${out.label}" in a prompt, an Excel BOM or Edit PDF to use it.`)
      onChanged()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const remove = async (c: UserComponent) => {
    if (!(await confirmBox({ title: `Delete "${c.name}"?`, text: 'Drawings made earlier keep it, but it will not be read or drawn any more.', ok: 'Delete', danger: true }))) return
    setError('')
    try {
      await api.userComponents.remove(c.id)
      setItems((list) => list?.filter((x) => x.id !== c.id) ?? null)
      onChanged()
    } catch (e) {
      setError((e as Error).message)
    }
  }

  const canSave = !busy && form.name.trim() && form.label.trim() && (outline || image)

  return (
    <dialog ref={ref} className="editor history uc" onClose={onClose} aria-labelledby="uc-title">
      <header>
        <h3 id="uc-title">{editing === null ? 'My components' : editing ? 'Change component' : 'Add component'}</h3>
      </header>
      <div className="body">
        {error && <p className="history-note history-error" role="alert">{error}</p>}
        {saved && editing === null && <p className="history-note uc-saved">{saved}</p>}

        {editing === null && (
          <>
            <p className="history-note">
              Add a component once and it is read and drawn everywhere, on the Incoming and on outgoing feeders: prompts, Excel BOMs, Compare and Edit PDF.
            </p>
            {items === null && !error && <p className="history-note">Loading…</p>}
            {items?.length === 0 && <p className="history-note">You have not added any components yet.</p>}
            {items && items.length > 0 && (
              <ul className="history-list">
                {items.map((c) => (
                  <li key={c.id}>
                    <button className="history-open uc-row" onClick={() => startEdit(c)}>
                      <span className="uc-thumb">{c.symbol && <Outline sym={c.symbol} size={36} />}</span>
                      <span>
                        <span className="history-title">{c.name} ({c.label})</span>
                        <span className="history-meta">
                          {PLACEMENTS.find((p) => p.value === c.placement)?.label}
                          {c.rating ? ` · ${c.rating}` : ''}{c.description ? ` · ${c.description}` : ''}
                        </span>
                      </span>
                    </button>
                    <button className="btn btn-danger history-delete" onClick={() => remove(c)} aria-label={`Delete ${c.name}`}>
                      Delete
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </>
        )}

        {editing !== null && (
          <div className="uc-form">
            <div className="grid-2">
              <label className="field">
                Name
                <input className="input" value={form.name} onChange={(e) => set('name', e.target.value)} placeholder="Switch disconnector unit" />
              </label>
              <label className="field">
                Label on the drawing
                <input className="input" value={form.label} onChange={(e) => set('label', e.target.value.toUpperCase())} placeholder="SDU" />
              </label>
            </div>
            <div className="grid-2">
              <label className="field">
                Description (optional, goes into the BOM)
                <input className="input" value={form.description} maxLength={120}
                  onChange={(e) => set('description', e.target.value)} placeholder="4 pole, with handle" />
              </label>
              {form.placement === 'breaker' ? (
                <p className="history-note uc-note">Rating: taken from each feeder or the Incoming (like 63A).</p>
              ) : (
                <label className="field">
                  Rating (optional)
                  <input className="input" value={form.rating} maxLength={30}
                    onChange={(e) => set('rating', e.target.value.toUpperCase())} placeholder="63A" />
                </label>
              )}
            </div>
            {form.placement !== 'breaker' && (
              <p className="history-note">
                Drawn as "{`${form.rating} ${form.label || 'SDU'}`.trim()}". BOM line: {form.name || 'name'},{' '}
                {[form.rating || 'to suit the line rating', form.description].filter(Boolean).join(', ')}.
              </p>
            )}

            <fieldset className="uc-where">
              <legend>Where is it drawn? (Incoming and outgoing feeders)</legend>
              {PLACEMENTS.map((p) => (
                <label key={p.value} className="uc-radio">
                  <input type="radio" name="placement" checked={form.placement === p.value} onChange={() => set('placement', p.value)} />
                  <span><b>{p.label}</b><small>{p.hint}</small></span>
                </label>
              ))}
            </fieldset>

            <div className="grid-2">
              {form.placement === 'breaker' ? (
                <label className="field">
                  Rating written as
                  <select value={form.rating_style} onChange={(e) => set('rating_style', e.target.value as Form['rating_style'])}>
                    <option value="amp">63A</option>
                    <option value="af_at">250AF/ 200AT</option>
                  </select>
                </label>
              ) : (
                <label className="field">
                  Category
                  <select value={form.category} onChange={(e) => set('category', e.target.value)}>
                    {CATEGORIES.map((c) => <option key={c} value={c}>{c}</option>)}
                  </select>
                </label>
              )}
              <label className="field">
                Picture of the symbol (PNG / JPG)
                <input className="input" type="file" accept="image/png,image/jpeg,image/webp" disabled={busy}
                  onChange={(e) => pick(e.target.files?.[0])} />
              </label>
            </div>
            <p className="history-note">Crop the picture to the symbol only: dark lines on a white background. Leave its label out of the picture.</p>

            {outline && (
              <div className="uc-preview">
                <figure>
                  <Outline sym={outline} size={96} />
                  <figcaption>Symbol as read</figcaption>
                </figure>
                <figure>
                  <OnFeeder sym={outline} placement={form.placement}
                    label={form.placement === 'breaker' ? form.label : `${form.rating} ${form.label}`.trim()} />
                  <figcaption>On a line</figcaption>
                </figure>
              </div>
            )}

          </div>
        )}
      </div>
      <footer>
        {editing === null ? (
          <>
            <button className="btn btn-go" onClick={startNew}>Add component</button>
            <button className="btn btn-quiet" onClick={() => ref.current?.close()}>Close</button>
          </>
        ) : (
          <>
            <button className="btn btn-quiet" onClick={() => { setEditing(null); setError('') }} disabled={busy}>Back</button>
            <button className="btn btn-go" onClick={save} disabled={!canSave}>{busy ? 'Saving…' : 'Save component'}</button>
          </>
        )}
      </footer>
    </dialog>
  )
}
