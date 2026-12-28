import assert from 'node:assert/strict'
import { existsSync, mkdirSync, mkdtempSync, realpathSync, rmSync, statSync, symlinkSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { createReceiptDir } from './private-receipt.mjs'

const root = realpathSync(fileURLToPath(new URL('../../', import.meta.url)))
function temporary(t) {
  const dir = mkdtempSync(join(realpathSync(tmpdir()), 'synthetic-output-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))
  return dir
}

function rejects(path) {
  assert.throws(() => createReceiptDir(path), error =>
    error.message.startsWith('Use a new receipt directory') && !error.message.includes(path))
}

test('receipts are owner-only and never reused', t => {
  const dir = join(temporary(t), 'private')
  assert.equal(createReceiptDir(dir), dir)
  assert.equal(statSync(dir).mode & 0o777, 0o700)
  rejects(dir)
  rejects(join(dir, 'missing', 'nested'))
  assert.equal(existsSync(join(dir, 'missing')), false)
})

test('an alias to the checkout cannot direct output into it', t => {
  const tmp = temporary(t)
  symlinkSync(root, join(tmp, 'alias'), 'dir')
  const target = mkdtempSync(join(root, '.test-output-'))
  t.after(() => rmSync(target, { recursive: true, force: true }))
  const name = target.slice(root.length + 1)
  rejects(join(target, 'new'))
  rejects(join(tmp, 'alias', name, 'new'))
  assert.equal(existsSync(join(target, 'new')), false)
})

test('a symlink at the requested destination cannot be reused', t => {
  const tmp = temporary(t)
  mkdirSync(join(tmp, 'other'))
  symlinkSync(join(tmp, 'other'), join(tmp, 'out'), 'dir')
  rejects(join(tmp, 'out'))
})
