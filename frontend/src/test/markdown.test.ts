import { describe, expect, it } from 'vitest'
import { renderMarkdown, sanitizeHtml } from '../lib/markdown'

describe('markdown sanitizer', () => {
  it('renders markdown headings, tables and links', () => {
    const html = renderMarkdown('# Title\n\nSome **bold** text.\n\n| A | B |\n| - | - |\n| 1 | 2 |\n\n[safe](https://example.invalid/x)')
    expect(html).toContain('<h1>Title</h1>')
    expect(html).toContain('<strong>bold</strong>')
    expect(html).toContain('<table>')
    expect(html).toContain('href="https://example.invalid/x"')
  })

  it('strips scripts, event handlers and javascript URLs', () => {
    const html = sanitizeHtml('<p onclick="alert(1)">ok</p><script>alert(1)</script><img src="x" onerror="alert(1)"><a href="javascript:alert(1)">bad</a><iframe src="https://evil.invalid"></iframe>')
    expect(html).not.toContain('<script')
    expect(html).not.toContain('onclick')
    expect(html).not.toContain('onerror')
    expect(html).not.toContain('javascript:')
    expect(html).not.toContain('<iframe')
    expect(html).toContain('ok')
  })

  it('keeps safe images and adds rel to external links', () => {
    const html = sanitizeHtml('<img src="https://example.invalid/pic.png" alt="pic"><a href="https://example.invalid/x">x</a><a href="/reports">local</a>')
    expect(html).toContain('src="https://example.invalid/pic.png"')
    expect(html).toContain('rel="noopener noreferrer"')
    expect(html).toContain('href="/reports"')
    expect(sanitizeHtml('<img src="data:image/svg+xml,<svg onload=alert(1)>">')).not.toContain('data:')
  })
})

it('nests report headings under the report card and shows only image labels', () => {
  const html = renderMarkdown('# Report\n\n## Changes\n\n![chart](https://example.invalid/image.png)', true)
  expect(html).toContain('<h3>Report</h3>')
  expect(html).toContain('<h4>Changes</h4>')
  expect(html).not.toContain('<h1>')
  expect(html).not.toContain('<img')
  expect(html).toContain('chart')
})

it('keeps each embedded table in its own keyboard-accessible scrolling region', () => {
  const sample = '| A | B |\n| - | - |\n| 1 | 2 |'
  const root = document.createElement('div')
  root.innerHTML = renderMarkdown(sample + '\n\n' + sample, true)
  const tables = root.querySelectorAll('.table-scroll[role="region"][tabindex="0"] > table')
  expect(tables).toHaveLength(2)
  expect(tables[1].parentElement?.getAttribute('aria-label')).toBe('Report table 2')
  expect(tables[0].querySelector('td')?.textContent).toBe('1')
  expect(renderMarkdown(sample)).not.toContain('table-scroll')
})
