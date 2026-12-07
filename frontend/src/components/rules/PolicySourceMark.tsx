import React from 'react'
import type { PolicyDocBase } from '../../types'
import { WEB_OVERRIDE_LABEL, fieldOverride, fieldOverrideHint, type FieldOverride } from './policyStudioModel'

/**
 * The quiet mark beside a section title whose content the web layer holds: plain text, no
 * box, no border. A section the web layer does not hold shows nothing, so within one
 * policy the reader can tell which part comes from the web and which keeps following the
 * configuration files below it.
 */
export const PolicySourceMark: React.FC<{
  doc: PolicyDocBase | undefined
  /** The policy's top-level fields this section reads; one mark for a block that gathers several. */
  fields: readonly string[]
  /** What the mark talks about, for its hint. */
  subject?: string
  /** The mark stands for a whole block whose parts are marked one by one when it is opened. */
  block?: boolean
}> = ({ doc, fields, subject, block = false }) => {
  const state: FieldOverride = fields.some((field) => fieldOverride(doc, field) === 'effective')
    ? 'effective'
    : fields.some((field) => fieldOverride(doc, field) === 'stored')
      ? 'stored'
      : 'none'
  if (state === 'none') return null
  return (
    <span
      className="shrink-0 text-[11px] font-normal leading-none text-accent-ink"
      title={fieldOverrideHint(state, subject, block)}
    >
      {WEB_OVERRIDE_LABEL}
    </span>
  )
}
