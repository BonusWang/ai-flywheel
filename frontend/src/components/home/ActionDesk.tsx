import React, { useMemo } from 'react'
import type { NavigateFn } from '../../App'
import type { HomeData, PendingItem } from './deskTypes'
import { PendingList } from './PendingList'
import { projectPendingItems } from './projectPending'
import { deriveDeskPulse } from './pulseModel'
import { RunPulse } from './RunPulse'

/**
 * The two-column action desk: left = everything that waits for the maintainer,
 * right = the run pulse. Inside the shared page content width; data comes from the
 * one ready-state bundle, so nothing here fetches.
 */
export const ActionDesk: React.FC<{
  data: HomeData
  loadedAt: string
  onOpenItem: (item: PendingItem) => void
  onNavigate: NavigateFn
  onReload: () => void
}> = ({ data, loadedAt, onOpenItem, onNavigate, onReload }) => {
  const items = useMemo(() => projectPendingItems(data, new Date()), [data])
  const pulse = useMemo(() => deriveDeskPulse(data, new Date()), [data])
  const runScopedItems = items.filter((item) => item.kind !== 'retryable').length
  const totalPending = runScopedItems + data.deadLetterTotal

  return (
    <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1.18fr)_minmax(0,0.82fr)]">
      <PendingList
        items={items}
        totalPending={totalPending}
        pulse={pulse}
        onOpenItem={onOpenItem}
        onNavigate={onNavigate}
      />
      <RunPulse pulse={pulse} loadedAt={loadedAt} onNavigate={onNavigate} onReload={onReload} />
    </div>
  )
}
