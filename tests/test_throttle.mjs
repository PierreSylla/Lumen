// node --test "tests/*.mjs"   (a bare directory argument finds nothing)
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { throttled } from '../webui/src/lib/throttle.js'

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

test('first call sends at once, a burst collapses to its newest value', async () => {
  const sent = []
  const send = (p) => sent.push(p)
  for (let v = 1; v <= 5; v++) throttled('a', 30, send, v)
  assert.deepEqual(sent, [1]) // leading edge, nothing else yet
  await sleep(45)
  assert.deepEqual(sent, [1, 5]) // trailing edge carries only the last value
  await sleep(45)
  assert.deepEqual(sent, [1, 5]) // window closed, nothing left to send
  throttled('a', 30, send, 6)
  assert.deepEqual(sent, [1, 5, 6]) // idle key sends immediately again
})

test('keys are throttled independently', () => {
  const sent = []
  throttled('x', 30, (p) => sent.push(p), 'x1')
  throttled('y', 30, (p) => sent.push(p), 'y1')
  assert.deepEqual(sent, ['x1', 'y1'])
})
