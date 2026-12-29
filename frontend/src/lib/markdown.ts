import { marked } from 'marked'

const ALLOWED_TAGS = new Set([
  'A', 'P', 'BR', 'HR', 'EM', 'STRONG', 'DEL', 'CODE', 'PRE', 'BLOCKQUOTE',
  'H1', 'H2', 'H3', 'H4', 'H5', 'H6', 'UL', 'OL', 'LI', 'TABLE', 'THEAD', 'TBODY',
  'TR', 'TH', 'TD', 'SPAN', 'DIV', 'IMG',
])

/** Tags whose whole subtree is removed. */
const DROP_WITH_CONTENT = new Set(['SCRIPT', 'STYLE', 'IFRAME', 'OBJECT', 'EMBED', 'TEMPLATE', 'NOSCRIPT', 'SVG', 'MATH', 'FORM', 'INPUT', 'BUTTON', 'TEXTAREA', 'SELECT', 'LINK', 'META', 'BASE'])

function isSafeUrl(value: string, allowMailto: boolean): boolean {
  const v = value.trim().toLowerCase()
  if (!v) return false
  if (v.startsWith('#')) return true
  if (v.startsWith('/') && !v.startsWith('//')) return true
  if (v.startsWith('http://') || v.startsWith('https://')) return true
  if (allowMailto && v.startsWith('mailto:')) return true
  return false
}

/**
 * Sanitize rendered Markdown before it is injected with dangerouslySetInnerHTML.
 * Report markdown can contain model-generated raw HTML, so scripts, event handlers,
 * dangerous tags and unsafe URL schemes are stripped.
 */
export function sanitizeHtml(html: string): string {
  const template = document.createElement('template')
  template.innerHTML = html
  const walk = (node: Element | DocumentFragment) => {
    for (const child of Array.from(node.children)) {
      if (DROP_WITH_CONTENT.has(child.tagName)) {
        child.remove()
        continue
      }
      if (!ALLOWED_TAGS.has(child.tagName)) {
        // Unwrap unknown elements but keep scanning their children first.
        walk(child)
        const parent = child.parentNode
        if (parent) {
          while (child.firstChild) parent.insertBefore(child.firstChild, child)
          parent.removeChild(child)
        }
        continue
      }
      for (const attr of Array.from(child.attributes)) {
        const name = attr.name.toLowerCase()
        const value = attr.value
        if (name.startsWith('on') || name === 'srcdoc' || name === 'style' || name === 'formaction' || name === 'xlink:href') {
          child.removeAttribute(attr.name)
          continue
        }
        if (name === 'href') {
          if (!isSafeUrl(value, true)) child.removeAttribute(attr.name)
          continue
        }
        if (name === 'src') {
          if (child.tagName !== 'IMG' || !isSafeUrl(value, false)) child.removeAttribute(attr.name)
          continue
        }
        if (name === 'target' && value !== '_blank') child.removeAttribute(attr.name)
      }
      if (child.tagName === 'A') {
        const href = child.getAttribute('href') ?? ''
        if (/^https?:\/\//i.test(href)) {
          child.setAttribute('target', '_blank')
          child.setAttribute('rel', 'noopener noreferrer')
        }
      }
      walk(child)
    }
  }
  walk(template.content)
  return template.innerHTML
}

/** Render Markdown to sanitized HTML. */
export function renderMarkdown(md: string, embedded = false): string {
  const raw = marked.parse(md, { async: false, gfm: true }) as string
  const clean = sanitizeHtml(raw)
  if (!embedded) return clean
  // Keep a single page title and never initiate media requests from an exported report.
  const template = document.createElement('template')
  template.innerHTML = clean
  for (const el of template.content.querySelectorAll('h1,h2,h3,h4,h5,h6')) {
    const heading = document.createElement('h' + Math.min(6, Number(el.tagName[1]) + 2))
    heading.append(...el.childNodes)
    el.replaceWith(heading)
  }
  for (const img of template.content.querySelectorAll('img')) img.replaceWith(img.alt)
  // Keep table semantics and horizontal scrolling local to each wide report table.
  template.content.querySelectorAll('table').forEach((table, i) => {
    const region = document.createElement('div')
    region.className = 'table-scroll'
    region.tabIndex = 0
    region.setAttribute('role', 'region')
    region.setAttribute('aria-label', `Report table ${i + 1}`)
    table.replaceWith(region)
    region.append(table)
  })
  return template.innerHTML
}
