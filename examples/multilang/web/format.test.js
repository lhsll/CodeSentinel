import { formatPrice } from './format.js'
import assert from 'node:assert'
import { test } from 'node:test'

test('formatPrice', () => {
  assert.equal(formatPrice(1234), '$12.34')
})
