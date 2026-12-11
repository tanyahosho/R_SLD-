import { useEffect, useRef, useState } from 'react'
import { DEFAULT_NAME, sectionName } from '../describe'
import type { AppConfig, OptionItem, Primitive, WizardSection } from '../types'

interface Props {
  section: WizardSection
  config: AppConfig
  twoBus: boolean
  onSave: (s: WizardSection) => void
  onDelete: () => void
  onClose: () => void
}

type Bag = Record<string, Primitive>

function Select({ label, value, items: base, onChange }: { label: string; value: Primitive | undefined; items: OptionItem[]; onChange: (v: Primitive) => void }) {
  // Keep a value the user typed in the wizard (e.g. ELCB) visible even though it is not a chip
  const items = value !== undefined && value !== '' && !base.some((i) => String(i.value) === String(value))
    ? [...base, { value, label: String(value).replace(/_/g, ' ') }]
    : base
  return (
    <label className="field">
      {label}
      <select
        value={String(value ?? '')}
        onChange={(e) => {
          const hit = items.find((i) => String(i.value) === e.target.value)
          if (hit) onChange(hit.value)
        }}
      >
        {items.map((i) => (
          <option key={String(i.value)} value={String(i.value)}>{i.label}</option>
        ))}
      </select>
    </label>
  )
}

function NumberField({ label, value, step = 1, onChange }: { label: string; value: Primitive | undefined; step?: number; onChange: (v: number) => void }) {
  return (
    <label className="field">
      {label}
      <input className="input" type="number" min={0} step={step} value={String(value ?? '')} onChange={(e) => onChange(Number(e.target.value))} />
    </label>
  )
}

function TextField({ label, value, list, onChange }: { label: string; value: Primitive | undefined; list?: string; onChange: (v: string) => void }) {
  return (
    <label className="field">
      {label}
      <input className="input" value={String(value ?? '')} list={list} maxLength={60} onChange={(e) => onChange(e.target.value)} />
    </label>
  )
}

function Check({ label, value, onChange }: { label: string; value: Primitive | undefined; onChange: (v: boolean) => void }) {
  return (
    <label className="field" style={{ display: 'flex', alignItems: 'center', gap: 8, color: 'var(--ink)' }}>
      <input type="checkbox" checked={value === true} onChange={(e) => onChange(e.target.checked)} />
      {label}
    </label>
  )
}

const nums = (xs: number[]): OptionItem[] => xs.map((x) => ({ value: x, label: String(x) }))

/** Edit one wizard section on the review screen. */
export function SectionEditor({ section, config, twoBus, onSave, onDelete, onClose }: Props) {
  const ref = useRef<HTMLDialogElement>(null)
  const [draft, setDraft] = useState<WizardSection>(() => structuredClone(section))
  const o = config.options

  useEffect(() => {
    ref.current?.showModal()
  }, [])

  const setParam = (k: string, v: Primitive) => setDraft((d) => ({ ...d, params: { ...d.params, [k]: v } }))
  const setGroup = (i: number, k: string, v: Primitive) =>
    setDraft((d) => ({ ...d, groups: d.groups.map((g, j) => (j === i ? { ...g, [k]: v } : g)) }))
  const removeGroup = (i: number) => setDraft((d) => ({ ...d, groups: d.groups.filter((_, j) => j !== i) }))
  const addGroup = () =>
    setDraft((d) => ({
      ...d,
      groups: [
        ...d.groups,
        d.type === 'OUTGOING'
          ? { type: 'MCCB', rating_a: 63, poles: 4, quantity: 1, load_name: 'Spare', load_type: 'LOAD', extras: [] }
          : { kw: 5.5, starter: 'AUTO', quantity: 1, load_name: 'Motor', extras: [] },
      ],
    }))

  const p: Bag = draft.params
  const loop = draft.type === 'OUTGOING' || draft.type === 'MOTOR_FEEDER'
  const invalid = loop && draft.groups.length === 0

  return (
    <dialog ref={ref} className="editor" onClose={onClose} aria-labelledby="editor-title">
      <header>
        <h3 id="editor-title">Edit {section.id}</h3>
      </header>
      <div className="body">
        <TextField label="Section name" value={draft.name ?? sectionName(section)} onChange={(v) => setDraft((d) => ({ ...d, name: v }))} />

        {(draft.type === 'INCOMER' || draft.type === 'BUS_COUPLER') && (
          <div className="grid-2">
            <Select
              label="Breaker"
              value={p.breaker}
              items={draft.type === 'INCOMER' ? o.incomer_breakers : o.bus_coupler_breakers}
              onChange={(v) => setParam('breaker', v)}
            />
            <NumberField label="Frame AF (A)" value={p.rating_a} onChange={(v) => setParam('rating_a', v)} />
            {(p.breaker === 'ACB' || p.breaker === 'MCCB') && (
              <NumberField label="Trip AT (A)" value={p.trip_a ?? p.rating_a} onChange={(v) => setParam('trip_a', v)} />
            )}
            <Select label="Poles" value={p.poles} items={nums(o.poles)} onChange={(v) => setParam('poles', v)} />
            {draft.type === 'INCOMER' && <TextField label="CT ratio" value={p.ct_ratio} onChange={(v) => setParam('ct_ratio', v)} />}
          </div>
        )}
        {draft.type === 'INCOMER' && (
          <div className="grid-2">
            <Check label={`DM + ${p.dm_link === 'BMS' ? 'BMS' : 'EMS'}`} value={p.mfm} onChange={(v) => setParam('mfm', v)} />
            <Check label="Ammeter + voltmeter (AS / VS)" value={p.av_meters} onChange={(v) => setParam('av_meters', v)} />
            <Check label="Lamps L1 L2 L3" value={p.lamps} onChange={(v) => setParam('lamps', v)} />
            <Check label="Lightning surge arrestor" value={p.spd} onChange={(v) => setParam('spd', v)} />
            <Check label="IDMTL relays + S/T + T/L" value={p.protection} onChange={(v) => setParam('protection', v)} />
            <Check label="ZCT + ELR + S/T (earth leakage)" value={p.elr} onChange={(v) => setParam('elr', v)} />
          </div>
        )}
        {draft.type === 'OTHER' && (
          <div className="grid-2">
            <Select label="Enclosure" value={p.wp_normal ?? 'NORMAL'} items={o.enclosure_wp} onChange={(v) => setParam('wp_normal', v)} />
            <Select label="Enclosure type" value={p.enclosure_type ?? 'AUTO'} items={o.enclosure_types} onChange={(v) => setParam('enclosure_type', v)} />
            <Check label="Busduct header" value={p.header} onChange={(v) => setParam('header', v)} />
            {p.header === true && (
              <>
                <NumberField label="Header cross-section (mm²)" value={p.header_csa} onChange={(v) => setParam('header_csa', v)} />
                <NumberField label="Header qty" value={p.header_qty ?? 1} onChange={(v) => setParam('header_qty', v)} />
                <TextField label="Header description" value={p.header_desc} onChange={(v) => setParam('header_desc', v)} />
              </>
            )}
          </div>
        )}
        {draft.type === 'METERING' && (
          <div className="grid-2">
            <Check label="MFM" value={p.mfm} onChange={(v) => setParam('mfm', v)} />
            <Check label="Ammeter + selector" value={p.ammeter} onChange={(v) => setParam('ammeter', v)} />
            <Check label="Voltmeter + selector" value={p.voltmeter} onChange={(v) => setParam('voltmeter', v)} />
            <TextField label="CT ratio" value={p.ct_ratio} onChange={(v) => setParam('ct_ratio', v)} />
          </div>
        )}

        {draft.type === 'OUTGOING' &&
          draft.groups.map((g, i) => (
            <div className="group-row" key={i}>
              <Select label="Type" value={g.type} items={o.feeder_types} onChange={(v) => setGroup(i, 'type', v)} />
              <NumberField label={g.type === 'MCCB' ? 'Frame AF (A)' : 'Rating (A)'} value={g.rating_a} onChange={(v) => setGroup(i, 'rating_a', v)} />
              {g.type === 'MCCB' && (
                <NumberField label="Trip AT (A)" value={g.trip_a ?? g.rating_a} onChange={(v) => setGroup(i, 'trip_a', v)} />
              )}
              <Select label="Poles" value={g.poles} items={nums(o.poles)} onChange={(v) => setGroup(i, 'poles', v)} />
              <NumberField label="Qty" value={g.quantity} onChange={(v) => setGroup(i, 'quantity', v)} />
              <TextField label="Load" value={g.load_name} list="load-names" onChange={(v) => setGroup(i, 'load_name', v)} />
              <Select label="Feeder end" value={g.load_type ?? 'LOAD'} items={o.feeder_ends} onChange={(v) => setGroup(i, 'load_type', v)} />
              <button className="btn btn-quiet" onClick={() => removeGroup(i)} aria-label={`Remove group ${i + 1}`}>Remove</button>
              <div className="grid-2" style={{ gridColumn: '1 / -1' }}>
                {o.feeder_extras.map((x) => {
                  const cur = Array.isArray(g.extras) ? g.extras : []
                  const key = String(x.value)
                  return (
                    <Check key={key} label={x.label} value={cur.includes(key)}
                      onChange={(on) => setGroup(i, 'extras', on ? [...cur, key] : cur.filter((y) => y !== key))} />
                  )
                })}
              </div>
            </div>
          ))}
        {draft.type === 'MOTOR_FEEDER' &&
          draft.groups.map((g, i) => (
            <div className="group-row motor" key={i}>
              <NumberField label="kW" value={g.kw} step={0.1} onChange={(v) => setGroup(i, 'kw', v)} />
              <Select label="Starter" value={g.starter} items={o.starters} onChange={(v) => setGroup(i, 'starter', v)} />
              <NumberField label="Qty" value={g.quantity} onChange={(v) => setGroup(i, 'quantity', v)} />
              <TextField label="Load" value={g.load_name} list="load-names" onChange={(v) => setGroup(i, 'load_name', v)} />
              <button className="btn btn-quiet" onClick={() => removeGroup(i)} aria-label={`Remove group ${i + 1}`}>Remove</button>
              <div className="grid-2" style={{ gridColumn: '1 / -1' }}>
                {o.feeder_extras.map((x) => {
                  const cur = Array.isArray(g.extras) ? g.extras : []
                  const key = String(x.value)
                  return (
                    <Check key={key} label={x.label} value={cur.includes(key)}
                      onChange={(on) => setGroup(i, 'extras', on ? [...cur, key] : cur.filter((y) => y !== key))} />
                  )
                })}
              </div>
            </div>
          ))}
        {loop && (
          <div>
            <button className="btn btn-quiet" onClick={addGroup}>
              {draft.type === 'OUTGOING' ? 'Add feeder' : 'Add motor'}
            </button>
          </div>
        )}
        <datalist id="load-names">
          {o.load_names.map((n) => <option key={n} value={n} />)}
        </datalist>

        {twoBus && draft.type !== 'BUS_COUPLER' && (
          <Select
            label="Busbar section"
            value={draft.busbar_section ?? 'BS1'}
            items={[{ value: 'BS1', label: 'BS1' }, { value: 'BS2', label: 'BS2' }]}
            onChange={(v) => setDraft((d) => ({ ...d, busbar_section: String(v) }))}
          />
        )}
        {invalid && <p className="hint">Add at least one {draft.type === 'OUTGOING' ? 'feeder' : 'motor'}, or remove the section.</p>}
      </div>
      <footer>
        <button className="btn btn-danger" onClick={onDelete}>Remove section</button>
        <div>
          <button className="btn btn-quiet" onClick={() => ref.current?.close()}>Cancel</button>
          <button
            className="btn"
            disabled={invalid}
            onClick={() => onSave({ ...draft, name: draft.name?.trim() || DEFAULT_NAME[draft.type] })}
          >
            Save
          </button>
        </div>
      </footer>
    </dialog>
  )
}
