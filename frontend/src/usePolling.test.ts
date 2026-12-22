import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { startPolling } from './usePolling'

const doc = Object.assign(new EventTarget(), { visibilityState: 'visible' })
const show = (state: string) => { doc.visibilityState = state; doc.dispatchEvent(new Event('visibilitychange')) }

beforeEach(() => { vi.useFakeTimers(); vi.stubGlobal('document', doc); doc.visibilityState = 'visible' })
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals() })

describe('startPolling', () => {
  it('loads now and on every tick, and stops', async () => {
    const load = vi.fn()
    const stop = startPolling(load, 1000)
    expect(load).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(3000)
    expect(load).toHaveBeenCalledTimes(4)
    stop()
    await vi.advanceTimersByTimeAsync(3000)
    expect(load).toHaveBeenCalledTimes(4)
  })

  it('rests in the background and catches up on return only when overdue', async () => {
    const load = vi.fn()
    const stop = startPolling(load, 1000)
    await vi.advanceTimersByTimeAsync(100)
    show('hidden')
    show('visible')
    expect(load).toHaveBeenCalledTimes(1)
    show('hidden')
    await vi.advanceTimersByTimeAsync(10_000)
    expect(load).toHaveBeenCalledTimes(1)
    show('visible')
    expect(load).toHaveBeenCalledTimes(2)
    stop()
  })

  it('does not double up a slow request, and tells a late answer it is stale', async () => {
    let finish = () => {}
    let live = () => true
    const load = vi.fn((l: () => boolean) => { live = l; return new Promise<void>((r) => { finish = r }) })
    const stop = startPolling(load, 1000)
    await vi.advanceTimersByTimeAsync(5000)
    expect(load).toHaveBeenCalledTimes(1)
    finish()
    await vi.advanceTimersByTimeAsync(1000)
    expect(load).toHaveBeenCalledTimes(2)
    expect(live()).toBe(true)
    stop()
    expect(live()).toBe(false)
  })
})
