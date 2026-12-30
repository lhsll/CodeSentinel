// Black-box installed-wheel test. Never run a downloaded project with the test-only runner.
// This script controls exactly two reviewed, hash-pinned files in a temporary repo.
import { chromium } from '@playwright/test'
import { spawn, execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { mkdirSync, readFileSync, writeFileSync, mkdtempSync, rmSync, readdirSync } from 'node:fs'
import { once } from 'node:events'
import { createServer } from 'node:net'
import { tmpdir } from 'node:os'
import { fileURLToPath } from 'node:url'
import { dirname, join, isAbsolute } from 'node:path'
import { createReceiptDir } from './private-receipt.mjs'
import { setTimeout as delay } from 'node:timers/promises'
import assert from 'node:assert/strict'

const [cli, outdir] = process.argv.slice(2)
assert(cli && isAbsolute(cli) && outdir, 'pass /absolute/path/to/venv/bin/codesentinel and an output directory')
assert(process.getuid() !== 0, 'must be non-root')
const dir = createReceiptDir(outdir)
const sample = fileURLToPath(new URL('../../examples/cart/', import.meta.url))
const fixed = {
  'cart.py': '5a37e63cbce110b19925f794b9ea030bb5786fb6d57f02c559020fdadd832a7d',
  'test_cart.py': 'd7e42ff521410f619a417f74c2d51a1ae3b6371ca8a90c0f8e355c4e8e0f145f',
}
const sha = path => createHash('sha256').update(readFileSync(path)).digest('hex')
const reserve = createServer()
reserve.listen(0,'127.0.0.1')
await once(reserve,'listening')
const port = reserve.address().port
reserve.close()
await once(reserve,'close')
const base = `http://127.0.0.1:${port}`
const tmp = mkdtempSync(join(tmpdir(), 'cs-ui-'))
const root = join(tmp, 'projects/cart')
const env = { HOME: tmp, PATH: `${dirname(cli)}:/usr/local/bin:/usr/bin:/bin`, LANG: 'C.UTF-8',
  GIT_CONFIG_NOSYSTEM:'1', GIT_CONFIG_GLOBAL:'/dev/null', PYTHONDONTWRITEBYTECODE: '1',
  CODESENTINEL_DATA_DIR:join(tmp,'data'), CODESENTINEL_PROJECTS_ROOT:join(tmp,'projects'),
  CODESENTINEL_TRUSTED_FIXTURES:'1' }
const run = (file, args, cwd=tmp) => execFileSync(file, args,{ cwd, env, encoding:'utf8',timeout:45000,stdio:['ignore','pipe','pipe'] })
let server, browser, passed = false
try {
  mkdirSync(root,{recursive:true})
  for (const [name,digest] of Object.entries(fixed)) {
    const bytes = readFileSync(join(sample,name))
    assert.equal(createHash('sha256').update(bytes).digest('hex'),digest)
    writeFileSync(join(root,name),bytes)
  }
  const git = args => run('git',args,root)
  git(['init','-q']); git(['add','cart.py','test_cart.py'])
  git(['-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','test: cart'])
  const head = git(['rev-parse','HEAD'])
  server = spawn(cli,['serve','--host','127.0.0.1','--port',String(port)],{cwd:tmp,env,stdio:'ignore'})
  const get = async path => {
    const res = await fetch(`${base}/api/v1/${path}`, {headers:{Connection:'close'},signal: AbortSignal.timeout(15000)}).catch(e=>{throw new Error(`GET ${path} (process=${server.exitCode})`,{cause:e})})
    assert.equal(res.status,200, path); return res.json()
  }
  for(let i=0;i<80;i++) {
    if (server.exitCode!==null) throw Error(`server exited ${server.exitCode}`)
    if(await get('health').catch(()=>false)) break
    await delay(250)
  }
  const health = await get('health')
  assert.equal(health.database, 'ok'); assert.deepEqual(health.providers_available,[])
  browser = await chromium.launch()
  const page = await browser.newPage({viewport:{width:1440,height:1030},timezoneId:'UTC'})
  page.setDefaultTimeout(18000)
  const errors=[], frames=new Set()
  page.on('pageerror', e => errors.push(e.name))
  page.on('response', r => {if(r.status()>=400) errors.push([new URL(r.url()).pathname,r.status()])})
  page.on('websocket', s => s.on('framereceived',({payload})=>{
    const row=JSON.parse(String(payload)); if(row.kind==='event') frames.add(row.id)
  }))
  await page.goto(base+'/audits')
  await page.locator('#ac-path').fill('cart')
  await page.locator('#ac-mode').selectOption('audit_fix')
  await page.getByRole('button',{name:'Start',exact:true}).click()
  await page.waitForURL(/\/audits\/[^/]+$/)
  const key = new URL(page.url()).pathname.split('/').at(-1)
  await page.getByRole('link',{name:'View report'}).waitFor({timeout:60000})
  const task=await get('audits/'+key)
  assert.equal(task.status,'completed'); assert.equal(task.finding_counts.by_status.verified,1)
  assert.ok(frames.size>0, 'the browser must receive actual WS frames')
  const inspect = JSON.parse(run(cli,['status',key,'--json']))
  assert.equal(inspect.task.id,key); assert.equal(inspect.task.status,'completed')
  const item = (await get('audits/'+key+'/findings')).items.find(f=>f.rule_id==='CS-B001')
  assert.equal(item.status,'verified')
  const repair = (await get('repairs?finding_id='+item.id)).items[0]
  assert.equal(repair.status,'succeeded')
  assert.deepEqual(repair.tests.map(t=>[t.passed,t.failed,t.exit_code]),[[1,1,1],[2,0,0]])
  assert.equal(repair.review.verdict,'approve'); assert.deepEqual(repair.patches[0].files,['cart.py'])
  assert.match(repair.patches[0].content,/\+def add_line\(item, cart=None\)/)
  const shot=async name=>page.screenshot({path:join(dir,name+'.png'),animations:'disabled'})
  await page.getByRole('list',{name:'Workflow stages'}).waitFor()
  await page.getByRole('link',{name:'View report'}).waitFor()
  const rows=page.getByRole('list',{name:'Workflow stages'}).getByRole('listitem')
  assert.equal(task.workflow.stages.length,15)
  assert.equal(await rows.count(),task.workflow.stages.length)
  assert.equal(await page.getByRole('progressbar').getAttribute('aria-valuenow'),'100')
  assert.match(await rows.last().innerText(),/final reporting/i)
  assert.equal(await rows.filter({hasText:/pending/i}).count(),0)
  await page.screenshot({path:join(dir,'workflow.png'),animations:'disabled',fullPage:true})
  assert.equal(await rows.count(),15)
  await page.goto(`${base}/repairs?id=${repair.id}`)
  await page.getByText(/Independent review: approve/i).waitFor()
  assert.equal(await page.getByRole('table',{name:'Test runs'}).locator('tbody tr').count(),2)
  const recent = JSON.parse(run(cli, ['repairs','--task',key,'--json']))
  assert.deepEqual(recent, await get(`repairs?task_id=${key}&brief=1&page_size=20`))
  assert.equal(recent.total, 1)
  assert.equal(recent.items[0].id, repair.id)
  assert.ok(!('patches' in recent.items[0]) && !('tests' in recent.items[0]))
  const { handoff } = await get('repairs/'+repair.id)
  const body = Buffer.from(repair.patches[0].content)
  const pin = createHash('sha256').update(body).digest('hex')
  assert.deepEqual(handoff, {
    available:true, reason:'ready', bytes:body.length, sha256:pin, source_sha256:fixed['cart.py'],
    baseline:{passed:1,failed:1,errors:0,skipped:0}, regression:{passed:2,failed:0,errors:0,skipped:0},
  })
  const output = join(dir, 'cart.patch')
  assert.deepEqual(JSON.parse(run(cli, ['patch','--repair',repair.id,'--sha256',pin,'-o',output,'--json'])), handoff)
  assert.deepEqual(readFileSync(output), body)
  const handoffLink = page.getByRole('link',{name:'Download verified patch'})
  await handoffLink.waitFor()
  assert.equal(await handoffLink.getAttribute('href'),`/api/v1/repairs/${repair.id}/patch?sha256=${pin}`)
  const pendingPatch = page.waitForEvent('download')
  await handoffLink.click()
  const patchFile = await pendingPatch
  assert.equal(patchFile.suggestedFilename(), 'codesentinel.patch')
  assert.deepEqual(readFileSync(await patchFile.path()), readFileSync(output))
  git(['apply','--check',output])
  await shot('repair')
  await page.goto(`${base}/findings?focus=${item.id}`)
  await page.getByText('Root cause',{exact:true}).first().waitFor()
  await shot('finding')
  await page.goto(`${base}/reports?task=${key}`)
  const download=page.waitForEvent('download')
  await page.getByRole('link',{name:'Download report as JSON'}).click()
  const actual=JSON.parse(readFileSync(await (await download).path(),'utf8'))
  assert.equal(actual.summary.verified_fixed,1)
  const report=await get('reports/by-task/'+key)
  assert.ok(report.markdown.includes('```diff'))
  assert.equal(report.id,actual.report_id)
  assert.equal(actual.task.status,'completed'); assert.equal(actual.workflow.status,'completed')
  assert.equal(actual.task.finished_at,task.finished_at)
  assert.equal(actual.workflow.stages.at(-1).status,'succeeded')
  assert.ok(actual.analyzers.some(a=>a.ran))
  assert.ok(!actual.findings.some(f=>f.rule_id==='CS-B022'))
  assert.ok(report.markdown.includes('**Status:** completed'))
  assert.ok(report.markdown.includes('Independent review: approve'))
  await page.goto(base+'/projects')
  await page.getByRole('button',{name:'cart',exact:true}).click()
  await page.locator(`a[href="/audits/${key}"]`).waitFor()
  await page.goto(base+'/agents?task='+key)
  await page.getByRole('table',{name:'Agent executions'}).waitFor()
  await page.goto(base+'/settings')
  await page.getByRole('heading',{name:'Settings',exact:true}).first().waitFor()
  await page.getByText('~/.config/codesentinel/config.yaml').waitFor()
  assert.equal(await page.getByLabel('allow_network',{exact:true}).isDisabled(),true)
  const cap = page.getByLabel('max_files',{exact:true})
  await cap.fill('500')
  await page.getByRole('button',{name:'Save max_files',exact:true}).click()
  await page.getByText('saved',{exact:true}).first().waitFor()
  assert.equal((await get('config')).audit.max_files,500)
  await page.reload()
  await cap.waitFor()
  assert.equal(await cap.inputValue(),'500')
  const doctor = page.waitForResponse(r => r.url().includes('/api/v1/doctor?'))
  await page.getByRole('button',{name:'Run doctor'}).click()
  const response = await doctor
  assert.equal(new URL(response.url()).searchParams.get('check_providers'),'false')
  assert.equal(response.status(),200)
  await page.goto(base+'/')
  await page.getByText(/Findings trend/).waitFor()
  await page.getByText('Mutable default argument',{exact:true}).first().waitFor()
  await shot('dashboard')
  await page.setViewportSize({width:390,height:844})
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth), 'mobile layout overflow')
  await shot('mobile')
  // Audit the unchanged original a second time. Its finding is no longer
  // labelled verified: that label applied to the first audit's disposable copy.
  const next = JSON.parse(run(cli, ['audit', root, '--json'])).task
  assert.notEqual(next.id, key)
  assert.equal(next.status, 'completed')
  const target = await get('reports/by-task/' + next.id)
  const cliDelta = JSON.parse(run(cli, ['compare','--task',next.id,'--baseline',key,'--json']))
  const apiDelta = await get(`reports/${target.id}/compare?baseline=${report.id}`)
  assert.deepEqual(cliDelta, apiDelta)
  assert.ok(cliDelta.items.some(i => i.kind === 'changed' && i.before.id === item.id && i.after.status === 'confirmed'))
  await page.goto(`${base}/reports?task=${next.id}`)
  await page.getByTestId(`report-baseline-${report.id}`).click()
  await page.getByRole('button',{name:'Compare',exact:true}).click()
  const changed = page.getByTestId('compare-count-changed')
  assert.equal(Number(await changed.innerText()), cliDelta.counts.changed)
  await page.getByLabel('Category',{exact:true}).selectOption('changed')
  await page.getByTestId('compare-warnings').waitFor()
  assert.equal(await page.getByRole('list',{name:'Comparison items'}).getByRole('listitem').count(), cliDelta.counts.changed)
  for (const width of [320, 360, 390, 768, 1440]) {
    await page.setViewportSize({width, height:844})
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth), `comparison overflows at ${width}px`)
    assert.ok(await page.locator('.report-md .table-scroll > table').count() > 0)
  }
  const receipt = page.waitForEvent('download')
  await page.getByRole('link',{name:'Download counts only'}).click()
  const file = await receipt
  assert.equal(file.suggestedFilename(),'codesentinel-summary.json')
  const counts = JSON.parse(readFileSync(await file.path(), 'utf8'))
  assert.equal(counts.total_findings,target.summary.total_findings)
  assert.deepEqual(counts,JSON.parse(run(cli,['report','--task',next.id,'-f','summary','--json'])))
  assert.ok(!JSON.stringify(counts).includes('cart'))
  assert.deepEqual(errors,[])
  assert.equal(git(['rev-parse','HEAD']),head)
  assert.equal(git(['status','--porcelain']),'')
  for(const [n,d] of Object.entries(fixed)) assert.equal(sha(join(root,n)),d)
  assert.equal(readdirSync(join(tmp,'data/workspaces')).length,0)
  const result={version:health.version,chrome:browser.version(),backend:'installed wheel',sample:'examples/cart (trusted, synthetic)',
    task:key,static_only:true,stage_records:task.workflow.stages.length,websocket_event_ids:frames.size,
    rule:item.rule_id,status:item.status,tests:repair.tests.map(({kind,passed,failed,exit_code})=>({kind,passed,failed,exit_code})),
    checked:['8 pages', 'REST', 'WS', 'CLI status', 'brief repair history', 'CLI/browser patch bytes + git apply --check', 'JSON download', 'mobile snapshot comparison', 'counts-only download', 'Markdown diff', 'Git HEAD + clean status + file hashes', 'worktree cleanup', 'settings save + reload', 'local doctor', 'protected policy fields']}
  writeFileSync(join(dir,'smoke.json'),JSON.stringify(result,null,2)+'\n')
  writeFileSync(join(dir,'cart-report.md'),report.markdown)
  const { version, backend, sample: fixture, static_only, stage_records, rule, status, tests, checked } = result
  console.log(JSON.stringify({ version, backend, sample: fixture, static_only, stage_records,
    websocket_events_received: frames.size > 0, rule, status, tests, checked }))
  passed=true
} catch (error) {
  // Browser and CLI errors can contain private paths, task IDs, URLs and payloads.
  // Preserve diagnostics for local inspection but do not print them in public runs.
  try {
    const detail = error instanceof Error ? error.stack ?? error.message : String(error)
    writeFileSync(join(dir, 'failure.txt'), `${detail}\n`, { flag: 'wx', mode: 0o600 })
  } catch {
    throw new Error('Installed smoke failed; private diagnostics could not be saved')
  }
  throw new Error('Installed smoke failed; inspect failure.txt in the private receipt directory')
} finally {
  if(browser) await browser.close()
  if(server && server.exitCode===null && server.signalCode===null){
    const stop=once(server,'exit');server.kill('SIGTERM')
    const timer=setTimeout(()=>server.kill('SIGKILL'),5000)
    try{await stop}finally{clearTimeout(timer)}
  }
  if(passed) rmSync(tmp,{recursive:true,force:true})
  else console.error('Failed test data retained privately under the system temporary directory')
}
