import type { Checks } from '../types'

interface Props {
  checks: Checks
  applyFixes: boolean
  busy: boolean
  onToggleFixes: (on: boolean) => void
  /** Shown after a chat edit fails: fix and regenerate right away (no Generate button there). */
  onApplyNow?: () => void
}

/** Problems + suggested fixes, shown in the workspace so the chat stays readable. */
export function CheckPanel({ checks, applyFixes, busy, onToggleFixes, onApplyNow }: Props) {
  const { errors, warnings, suggestion } = checks
  if (!errors.length && !warnings.length) {
    return (
      <div className="checks checks-ok" role="status">
        <strong>✓ No problems found.</strong> Click Generate when you are ready.
      </div>
    )
  }
  return (
    <div className={`checks ${errors.length ? 'checks-bad' : 'checks-warn'}`} role="status" aria-label="Checks">
      {errors.length > 0 && (
        <>
          <strong>{errors.length === 1 ? '1 problem blocks the drawing' : `${errors.length} problems block the drawing`}</strong>
          <ul>{errors.map((e) => <li key={e}>{e}</li>)}</ul>
        </>
      )}
      {suggestion && suggestion.fixes.length > 0 && (
        <div className="checks-fix">
          <label className="checks-toggle">
            <input type="checkbox" checked={applyFixes} disabled={busy} onChange={(e) => onToggleFixes(e.target.checked)} />
            <span>
              <b>Suggested fixes</b>{onApplyNow ? '' : ' — applied when you click Generate'}
            </span>
          </label>
          <ul>{suggestion.fixes.map((f) => <li key={f}>{f}</li>)}</ul>
          {suggestion.remaining.length > 0 && (
            <p className="note">Still needs a change from you: {suggestion.remaining.join(' ')}</p>
          )}
          {onApplyNow && (
            <button className="btn" disabled={busy || !applyFixes} onClick={onApplyNow}>✨ Apply fixes & generate</button>
          )}
        </div>
      )}
      {errors.length > 0 && !suggestion && (
        <p className="note">No automatic fix for this. Use ✏️ Edit on the section, or type the change in the chat.</p>
      )}
      {warnings.length > 0 && (
        <>
          <strong className="checks-sub">Warnings (the drawing can still be made)</strong>
          <ul>{warnings.map((w) => <li key={w}>{w}</li>)}</ul>
        </>
      )}
    </div>
  )
}
