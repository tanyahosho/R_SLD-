/**
 * The whole app is drawn at this scale (CSS zoom on #root), so at 100% browser zoom it looks the way it
 * did at 81% browser zoom. Change it here only.
 *
 * Under CSS zoom, pointer positions (clientX) and getBoundingClientRect() are in screen pixels, while
 * scrollLeft, clientWidth, offsetLeft and CSS widths are in the app's own pixels. toApp() turns a screen
 * distance into app pixels wherever the two meet.
 */
export const UI_ZOOM = 0.81

/** The landing page is drawn smaller than the app:
 *  at 100% browser zoom it looks the way it did at 90% browser zoom (90% of UI_ZOOM). Nothing there uses toApp(). */
export const INTRO_ZOOM = UI_ZOOM * 0.9

export const toApp = (screenPx: number) => screenPx / UI_ZOOM

/** Apply the scale to the app root; called once before the first render. */
export function applyUiZoom(root: HTMLElement, zoom = UI_ZOOM) {
  // height stays 100%: under CSS zoom a percentage height still fills the window exactly
  root.style.zoom = String(zoom)
}
