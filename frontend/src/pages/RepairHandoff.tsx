import { api } from '../api/client'
import type { RepairAttempt, RepairHandoff, RepairTestCounts } from '../api/types'
import { Badge, TableRegion } from '../components/ui'

const SHA256_HEX = /^[0-9a-f]{64}$/

/** A handoff is downloadable only when the server marked it ready and every field needed to fetch exact bytes is valid. */
export function isHandoffDownloadable(
  handoff: RepairHandoff | null | undefined,
): handoff is RepairHandoff & { sha256: string } {
  if (!handoff) return false
  if (handoff.available !== true || handoff.reason !== 'ready') return false
  if (typeof handoff.sha256 !== 'string' || !SHA256_HEX.test(handoff.sha256)) return false
  if (typeof handoff.source_sha256 !== 'string' || !SHA256_HEX.test(handoff.source_sha256)) return false
  if (typeof handoff.bytes !== 'number' || !Number.isSafeInteger(handoff.bytes) || handoff.bytes <= 0) return false
  for (const counts of [handoff.baseline, handoff.regression]) {
    if (!counts || !COUNT_COLUMNS.every(([key]) => Number.isSafeInteger(counts[key]) && counts[key] >= 0)) return false
  }
  const { baseline, regression } = handoff
  return Boolean(baseline && regression && (baseline.passed || baseline.failed || baseline.errors)
    && regression.passed > 0 && !regression.failed && !regression.errors)
}

function countValue(counts: RepairTestCounts | null, key: keyof RepairTestCounts): string {
  if (!counts) return '—'
  const value = counts[key]
  return typeof value === 'number' && Number.isFinite(value) ? String(value) : '—'
}

const COUNT_COLUMNS: Array<[keyof RepairTestCounts, string]> = [
  ['passed', 'Passed'],
  ['failed', 'Failed'],
  ['errors', 'Errors'],
  ['skipped', 'Skipped'],
]

function CountsTable({
  baseline,
  regression,
}: {
  baseline: RepairTestCounts | null
  regression: RepairTestCounts | null
}) {
  if (!baseline && !regression) {
    return <p className="text-xs text-slate-500">No counted before/after test results were recorded for this handoff.</p>
  }
  const rows: Array<[string, RepairTestCounts | null, string]> = [
    ['Before (baseline)', baseline, 'before'],
    ['After (regression)', regression, 'after'],
  ]
  return (
    <TableRegion label="Counted tests before and after">
      <table className="w-full text-left text-xs" data-testid="handoff-counts">
        <caption className="sr-only">Counted test results before and after the repair, including skipped tests</caption>
        <thead>
          <tr className="border-b border-slate-800">
            <th scope="col" className="whitespace-nowrap px-2 py-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-400">Run</th>
            {COUNT_COLUMNS.map(([key, label]) => (
              <th key={key} scope="col" className="whitespace-nowrap px-2 py-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-400">{label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map(([label, counts, key]) => (
            <tr key={key} className="border-b border-slate-800/60 last:border-b-0">
              <th scope="row" className="whitespace-nowrap px-2 py-1.5 text-left text-xs font-medium text-slate-300">{label}</th>
              {COUNT_COLUMNS.map(([column]) => (
                <td
                  key={column}
                  className="px-2 py-1.5 tabular-nums text-slate-200"
                  data-testid={`handoff-${key}-${column}`}
                >
                  {countValue(counts, column)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </TableRegion>
  )
}

function HashCard({ label, value, testId }: { label: string; value: string | null | undefined; testId: string }) {
  const shown = typeof value === 'string' && value.length > 0 ? value : 'Not recorded'
  return (
    <div className="min-w-0 rounded-lg border border-slate-800/80 bg-ink-950/50 p-2">
      <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">{label}</dt>
      <dd className={`mt-1 break-all font-mono text-xs ${shown === 'Not recorded' ? 'text-slate-500' : 'text-slate-200'}`} data-testid={testId}>
        {shown}
      </dd>
    </div>
  )
}

/**
 * Verified patch handoff evidence. A download link is only rendered for a ready,
 * well-formed handoff whose repair ID matches the currently selected repair.
 */
export function RepairHandoffPanel({ repair, selectedId }: { repair: RepairAttempt; selectedId: string }) {
  const handoff = repair.handoff ?? null
  const idMatches = Boolean(selectedId) && repair.id === selectedId
  const reason = typeof handoff?.reason === 'string' ? handoff.reason.trim() : ''
  const malformed = Boolean(handoff && (typeof handoff.available !== 'boolean' || !reason))
  const ready = Boolean(handoff && handoff.available === true && handoff.reason === 'ready')
  const valid = repair.status === 'succeeded' && isHandoffDownloadable(handoff)
  const downloadable = valid && idMatches

  let tone = 'border-slate-700 bg-slate-800 text-slate-300'
  let statusLabel = 'Not recorded'
  if (handoff) {
    if (!malformed && !ready) {
      tone = 'border-amber-500/30 bg-amber-500/10 text-amber-200'
      statusLabel = 'Verified patch unavailable'
    } else if (!valid || !idMatches) {
      tone = 'border-rose-500/30 bg-rose-500/10 text-rose-200'
      statusLabel = 'Verified patch blocked'
    } else {
      tone = 'border-emerald-500/30 bg-emerald-500/10 text-emerald-200'
      statusLabel = 'Verified patch ready'
    }
  }

  const bytesValid = Boolean(handoff && typeof handoff.bytes === 'number' && Number.isSafeInteger(handoff.bytes) && handoff.bytes >= 0)

  return (
    <section
      aria-labelledby="repair-handoff-heading"
      className={`mt-4 min-w-0 rounded-xl border p-3 ${downloadable ? 'border-emerald-500/30 bg-emerald-500/[0.04]' : 'border-slate-700/80 bg-slate-900/40'}`}
      data-testid="repair-handoff"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id="repair-handoff-heading" className="text-xs font-semibold uppercase tracking-wide text-slate-300">
          Verified patch handoff
        </h3>
        <Badge className={tone}>{statusLabel}</Badge>
      </div>

      {!handoff && (
        <p className="mt-2 text-xs text-slate-400">
          This legacy repair record has no verified patch handoff metadata. Verified patch download is disabled; review the raw patch preview below instead.
        </p>
      )}

      {handoff && !malformed && !ready && (
        <div className="mt-2 space-y-1.5">
          <p className="break-words rounded-lg border border-amber-500/25 bg-amber-500/5 px-2.5 py-2 text-xs text-amber-100" role="status">
            {reason}
          </p>
          <p className="text-xs text-slate-500">
            {handoff.available
              ? 'Verified patch download is disabled because the handoff is not marked ready.'
              : 'Verified patch download is disabled because the server did not certify these bytes for handoff.'}
          </p>
        </div>
      )}

      {handoff && (malformed || (ready && !valid)) && (
        <p className="mt-2 rounded-lg border border-rose-500/30 bg-rose-500/10 px-2.5 py-2 text-xs text-rose-100" role="status">
          The handoff metadata is incomplete or invalid (fingerprints, size or test counts), so verified patch download is disabled.
        </p>
      )}

      {handoff && valid && !idMatches && (
        <p className="mt-2 rounded-lg border border-rose-500/30 bg-rose-500/10 px-2.5 py-2 text-xs text-rose-100" role="status">
          This handoff belongs to repair <span className="break-all font-mono">{repair.id}</span>, which does not match the selected repair <span className="break-all font-mono">{selectedId || '—'}</span>. Download is disabled.
        </p>
      )}

      {handoff && (
        <>
          <dl className="mt-3 grid min-w-0 grid-cols-1 gap-2 sm:grid-cols-2">
            <HashCard label="Diff hash (SHA-256)" value={handoff.sha256} testId="handoff-diff-hash" />
            <HashCard label="Original source fingerprint (SHA-256)" value={handoff.source_sha256} testId="handoff-source-hash" />
            <div className="min-w-0 rounded-lg border border-slate-800/80 bg-ink-950/50 p-2 sm:col-span-2">
              <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">Exact patch size</dt>
              <dd className={`mt-1 text-xs ${bytesValid ? 'text-slate-200' : 'text-slate-500'}`} data-testid="handoff-bytes">
                {bytesValid ? `${handoff.bytes} bytes` : 'Not recorded'}
              </dd>
            </div>
          </dl>

          <div className="mt-3">
            <h4 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-400">Counted tests before and after</h4>
            <CountsTable baseline={handoff.baseline} regression={handoff.regression} />
          </div>
        </>
      )}

      {downloadable && handoff && (
        <>
          <ul className="mt-3 space-y-1 rounded-lg border border-slate-800 bg-ink-900/60 p-2.5 text-xs text-slate-400">
            <li>
              <span className="font-medium text-emerald-200">Private snapshot.</span> Exact patch bytes are stored on the server, not rebuilt from the raw preview.
            </li>
            <li>
              <span className="font-medium text-emerald-200">Not checked against the current file.</span> Compare its SHA-256 with the original source fingerprint and review the diff before use. The patch may contain source code.
            </li>
            <li>
              <span className="font-medium text-emerald-200">Not merged.</span> Downloading does not apply the patch; your repository files stay untouched.
            </li>
          </ul>
          <div className="mt-3 flex min-w-0 flex-col gap-2 sm:flex-row sm:items-center">
            <a
              className="btn-primary w-full shrink-0 sm:w-auto"
              href={api.repairPatchUrl(repair.id, handoff.sha256)}
              download="codesentinel.patch"
            >Download verified patch</a>
            <p className="text-[11px] text-slate-500">
              Exact stored bytes ({handoff.bytes} bytes) are fetched only when you activate this link.
            </p>
          </div>
        </>
      )}
    </section>
  )
}
