/** Where an Excel row's parts are on a drawing (regions from the renderer), for highlighting them. */

/** An Excel row of one panel: the parts of the drawing it made (keys as in GenerateResult.regions) */
export interface PanelKeys { panel: string; keys: string[] }

/** "F3.DM|F3:METERING": the one symbol if the drawing marked it, else its group */
export function pickRegion(regions: Record<string, number[]>, key: string): number[] | undefined {
  for (const k of key.split('|')) if (regions[k]) return regions[k]
  return undefined
}

/** The boxes of these keys, and one box round all of them (to zoom to) */
export function boxesOf(regions: Record<string, number[]> | undefined, keys: string[]) {
  const boxes = regions ? keys.map((k) => pickRegion(regions, k)).filter((b): b is number[] => Array.isArray(b) && b.length === 4) : []
  const union = boxes.length ? boxes.reduce((u, [x, y, w, h]) => {
    const x0 = Math.min(u[0], x), y0 = Math.min(u[1], y)
    return [x0, y0, Math.max(u[0] + u[2], x + w) - x0, Math.max(u[1] + u[3], y + h) - y0]
  }) : null
  return { boxes, union }
}

/** A point on the drawing (fractions of its size): the Excel row whose part is there, the smallest part
 *  first when parts overlap. pad: a little room round small symbols, so they are easy to click. */
export function rowAt(regions: Record<string, number[]> | undefined, links: Record<string, string[]> | undefined,
  fx: number, fy: number, pad = 0.006): { row: number; area: number } | null {
  if (!regions || !links) return null
  let best: { row: number; area: number } | null = null
  for (const [ri, keys] of Object.entries(links)) {
    for (const k of keys) {
      const b = pickRegion(regions, k)
      if (!Array.isArray(b) || b.length !== 4) continue
      const [x, y, w, h] = b
      if (fx < x - pad || fx > x + w + pad || fy < y - pad || fy > y + h + pad) continue
      const area = (w + 2 * pad) * (h + 2 * pad)
      if (!best || area < best.area) best = { row: Number(ri), area }
    }
  }
  return best ?? groupRowAt(regions, links, fx, fy)
}

/** A part with no Excel row of its own (an ammeter's selector switch or 2A fuse the drawing adds by rule):
 *  the row of the set it is drawn in ("S1:AMETER" -> the ammeter row; "F2" -> its breaker row). */
function groupRowAt(regions: Record<string, number[]>, links: Record<string, string[]>,
  fx: number, fy: number): { row: number; area: number } | null {
  let best: { row: number; area: number } | null = null
  for (const [k, b] of Object.entries(regions)) {
    if (k.includes('.') || !Array.isArray(b) || b.length !== 4) continue
    const [x, y, w, h] = b
    if (fx < x || fx > x + w || fy < y || fy > y + h) continue
    const area = w * h
    if (best && area >= best.area) continue
    const of = (part: string) => part === k || (!k.includes(':') && (part.startsWith(`${k}:`) || part.startsWith(`${k}.`)))
    const rows = Object.entries(links).filter(([, keys]) => keys.some((key) => key.split('|').some(of))).map(([ri]) => Number(ri))
    if (rows.length) best = { row: Math.min(...rows), area }
  }
  return best
}
