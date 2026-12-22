import { useEffect } from 'react'

export type Load = (live: () => boolean) => unknown

/** Runs `load` now and every `everyMs`, only while the tab is on screen. Coming back to the tab after
 * longer than that loads right away. A slow request is never doubled up. Returns a function that stops it. */
export function startPolling(load: Load, everyMs: number): () => void {
  let on = true
  let busy = false
  let last = -Infinity
  async function tick() {
    if (busy || document.visibilityState !== 'visible') return
    busy = true
    last = Date.now()
    try {
      await load(() => on)
    } finally {
      busy = false
    }
  }
  const onVisible = () => { if (Date.now() - last >= everyMs) void tick() }
  void tick()
  const timer = setInterval(() => void tick(), everyMs)
  document.addEventListener('visibilitychange', onVisible)
  return () => {
    on = false
    clearInterval(timer)
    document.removeEventListener('visibilitychange', onVisible)
  }
}

/** Keeps a page fresh (see startPolling). `load` must be stable (useCallback). When it changes, or the page
 * closes, `live()` turns false for the old one, so a late answer for the previous symbol can be ignored.
 * A new `again` value (such as a reconnect count) loads right away. */
export function usePolling(load: Load, everyMs: number, again?: unknown) {
  useEffect(() => startPolling(load, everyMs), [load, everyMs, again])
}
