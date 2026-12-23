import { useRef } from 'react'

/** Click a part on a drawing (not a drag): find(fx, fy) gives the row there (fractions of the drawing).
 *  The pointer turns into a hand over a part that can be clicked. */
export function usePartClick<T>(find: (fx: number, fy: number) => T | null, onHit?: (hit: T) => void) {
  const down = useRef<{ x: number; y: number } | null>(null)
  const at = (e: React.MouseEvent<HTMLElement>) => {
    const r = e.currentTarget.getBoundingClientRect()
    return r.width && r.height ? find((e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height) : null
  }
  if (!onHit) return {}
  return {
    onPointerDown: (e: React.PointerEvent<HTMLElement>) => { down.current = { x: e.clientX, y: e.clientY } },
    onClick: (e: React.MouseEvent<HTMLElement>) => {
      const d = down.current
      if (d && Math.hypot(e.clientX - d.x, e.clientY - d.y) > 5) return   // a drag, not a click
      const hit = at(e)
      if (hit !== null) onHit(hit)
    },
    onMouseMove: (e: React.MouseEvent<HTMLElement>) => { e.currentTarget.style.cursor = at(e) !== null ? 'pointer' : '' },
  }
}
