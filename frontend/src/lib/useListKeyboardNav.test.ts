import { describe, expect, it } from 'vitest'
import { isTextEditableTarget } from './useListKeyboardNav'

describe('isTextEditableTarget', () => {
  it('recognises text inputs and ignores checkboxes', () => {
    const text = document.createElement('input')
    expect(isTextEditableTarget(text)).toBe(true)
    const checkbox = document.createElement('input')
    checkbox.type = 'checkbox'
    expect(isTextEditableTarget(checkbox)).toBe(false)
    const button = document.createElement('button')
    expect(isTextEditableTarget(button)).toBe(false)
  })
})
