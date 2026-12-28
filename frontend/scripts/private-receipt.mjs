// Raw browser output contains paths, run identifiers, logs and unedited screenshots.
// Use a trusted parent directory on the same single-user host as the test runner.
import { mkdirSync, realpathSync } from 'node:fs'
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = realpathSync(fileURLToPath(new URL('../../', import.meta.url)))

export function createReceiptDir(destination) {
  const path = resolve(destination)
  try {
    const parent = realpathSync(dirname(path))
    const dir = join(parent, basename(path))
    const rel = relative(root, dir)
    if (!isAbsolute(rel) && rel.startsWith(`..${sep}`)) {
      // No recursive creation or reuse: EEXIST also rejects a final symlink.
      mkdirSync(dir, { mode: 0o700 })
      return dir
    }
  } catch {
    // Filesystem errors can include the private path. Do not log them to CI.
  }
  throw new Error('Use a new receipt directory outside the checkout, under an existing writable parent')
}
