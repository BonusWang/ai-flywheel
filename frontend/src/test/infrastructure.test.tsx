import { useState } from 'react'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

function Counter() {
  const [count, setCount] = useState(0)
  return (
    <button type="button" onClick={() => setCount((n) => n + 1)}>
      点击 {count}
    </button>
  )
}

describe('test infrastructure', () => {
  it('renders a component in jsdom and handles a click', async () => {
    const user = userEvent.setup()
    render(<Counter />)
    const button = screen.getByRole('button', { name: '点击 0' })
    expect(button).toBeInTheDocument()
    await user.click(button)
    expect(screen.getByRole('button', { name: '点击 1' })).toBeInTheDocument()
  })
})
