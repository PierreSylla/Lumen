const queued = new Map() // key -> newest payload waiting for its window, or null

/**
 * Per-key throttle for bridge writes: the first call sends at once, then at
 * most one send per `ms` window, carrying only the newest payload, so the
 * final position of a drag always lands. Newest wins outright (no merging):
 * two different controls on one lamp inside the same window is not a thing
 * a hand does.
 */
export function throttled(key, ms, send, payload) {
  if (queued.has(key)) {
    queued.set(key, payload)
    return
  }
  send(payload)
  queued.set(key, null)
  const flush = () => {
    const next = queued.get(key)
    if (next === null) {
      queued.delete(key)
      return
    }
    queued.set(key, null)
    send(next)
    setTimeout(flush, ms)
  }
  setTimeout(flush, ms)
}
