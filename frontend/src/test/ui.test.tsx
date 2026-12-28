import { render, screen, fireEvent } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { BarChart, DiffView, EmptyState, ErrorState, Pagination, SeverityBadge, StatusBadge } from '../components/ui'

describe('ui components', () => {
  it('renders severity and status badges with labels', () => {
    render(
      <div>
        <SeverityBadge severity="P1" />
        <StatusBadge status="rolled_back" />
      </div>,
    )
    expect(screen.getByText('P1')).toBeInTheDocument()
    expect(screen.getByText('rolled back')).toBeInTheDocument()
  })

  it('renders empty state with hint', () => {
    render(<EmptyState title="Nothing here" hint="Try again later" />)
    expect(screen.getByText('Nothing here')).toBeInTheDocument()
    expect(screen.getByText('Try again later')).toBeInTheDocument()
  })

  it('calls onRetry from the error state', () => {
    const onRetry = vi.fn()
    render(<ErrorState message="boom" onRetry={onRetry} />)
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(onRetry).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('alert')).toHaveTextContent('boom')
  })

  it('renders a bar chart with counts and an empty message without data', () => {
    const { rerender } = render(<BarChart data={{ P1: 2, P2: 0 }} order={['P1', 'P2']} />)
    expect(screen.getByText('P1')).toBeInTheDocument()
    expect(screen.getByText('2')).toBeInTheDocument()
    rerender(<BarChart data={{}} />)
    expect(screen.getByText('No data yet.')).toBeInTheDocument()
  })

  it('highlights added and removed diff lines', () => {
    const diff = ['--- a/x.py', '+++ b/x.py', '@@ -1 +1 @@', '-old', '+new', ' context'].join('\n')
    const { container } = render(<DiffView diff={diff} />)
    const spans = Array.from(container.querySelectorAll('span'))
    expect(spans.find((s) => s.textContent === '+new')?.className).toContain('text-emerald-300')
    expect(spans.find((s) => s.textContent === '-old')?.className).toContain('text-rose-300')
    expect(spans.find((s) => s.textContent === '@@ -1 +1 @@')?.className).toContain('text-sky-400')
  })

  it('navigates pages with pagination buttons', () => {
    const onPage = vi.fn()
    render(<Pagination page={1} pages={3} onPage={onPage} />)
    expect(screen.getByRole('button', { name: 'Prev' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(onPage).toHaveBeenCalledWith(2)
  })

  it('hides pagination when there is a single page', () => {
    const { container } = render(<Pagination page={1} pages={1} onPage={() => {}} />)
    expect(container).toBeEmptyDOMElement()
  })
})
