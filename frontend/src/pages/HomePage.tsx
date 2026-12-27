import React, { useState } from 'react'
import { Archive, Loader2, Play } from 'lucide-react'
import type { NavigateFn } from '../App'
import { api } from '../api'
import { ActionDesk } from '../components/home/ActionDesk'
import { PendingDrawer } from '../components/home/PendingDrawer'
import { HomeDeskSkeleton, HomeEmptyState, HomeErrorState } from '../components/home/HomeStateViews'
import type { HomeDeskStore, PendingItem } from '../components/home/deskTypes'
import { PageHeader, PageShell } from '../components/PageLayout'
import { useToast } from '../components/ui/Toast'
import { errorMessage } from '../lib/errors'
import { formatShanghaiToday } from '../lib/labels'

interface Props {
  home: HomeDeskStore
  onNavigate: NavigateFn
  onGlobalRefresh?: () => void
}

export const HomePage: React.FC<Props> = ({ home, onNavigate, onGlobalRefresh }) => {
  const toast = useToast()
  const { loadState, reload } = home
  const [syncing, setSyncing] = useState(false)
  const [startingRun, setStartingRun] = useState(false)
  const [activeItem, setActiveItem] = useState<PendingItem | null>(null)

  const handleSyncArchives = async () => {
    if (syncing) return
    setSyncing(true)
    try {
      const res = await api.syncQueue()
      const report = res.sync ?? {}
      const scanned = Number(report.scanned ?? 0)
      const enqueued = Number(report.enqueued ?? 0)
      const excluded = Number(report.excluded ?? 0)
      toast.push(
        enqueued > 0
          ? `已同步归档：扫描 ${scanned} 个文件，新加入 ${enqueued} 段待整理对话${
              excluded > 0 ? `（跳过 ${excluded} 段闲聊）` : ''
            }`
          : `已同步归档：扫描 ${scanned} 个文件，没有新的待整理对话`
      )
      onGlobalRefresh?.()
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '同步归档失败') })
    } finally {
      setSyncing(false)
    }
  }

  const handleStartRun = async (): Promise<string | null> => {
    if (startingRun) return null
    setStartingRun(true)
    try {
      const res = await api.startRun({ phase: 'auto', auto_approve: null }, { background: true })
      toast.push({ tone: 'info', message: '已启动新一轮整理，进度将实时同步' })
      onGlobalRefresh?.()
      return res.run?.run_id ?? res.run_id ?? null
    } catch (e: unknown) {
      toast.push({ tone: 'error', message: errorMessage(e, '启动整理失败') })
      return null
    } finally {
      setStartingRun(false)
    }
  }

  const handleStartRunAndFollow = async () => {
    const runId = await handleStartRun()
    if (runId) {
      onNavigate('runs', { runsTab: 'pipeline', runId })
    }
  }

  const handleOpenItem = (item: PendingItem) => {
    setActiveItem(item)
  }

  const handleActionCompleted = () => {
    setActiveItem(null)
    if (onGlobalRefresh) onGlobalRefresh()
    else reload()
  }

  return (
    <PageShell>
      <PageHeader
        title="今日"
        meta={<span className="num text-[12px] text-ink-4">{formatShanghaiToday()}</span>}
        subtitle="聚焦待你处理的事项与运行脉搏，常规整理按计划自动完成。"
        actions={
          <>
            <button
              type="button"
              onClick={handleSyncArchives}
              disabled={syncing || startingRun}
              className="btn-secondary"
            >
              {syncing ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Archive className="h-3.5 w-3.5 text-ink-3" />
              )}
              <span>{syncing ? '同步中…' : '同步归档'}</span>
            </button>
            <button
              type="button"
              onClick={handleStartRunAndFollow}
              disabled={startingRun}
              className="btn-primary-action h-8 px-3.5 rounded-[var(--radius-control)] text-[12.5px]"
            >
              {startingRun ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Play className="h-3.5 w-3.5" />
              )}
              <span>{startingRun ? '启动中…' : '立即整理一轮'}</span>
            </button>
          </>
        }
      />

      {loadState.status === 'loading' && <HomeDeskSkeleton />}

      {loadState.status === 'failed' && (
        <HomeErrorState
          reason={loadState.reason}
          message={loadState.message}
          failedAt={loadState.failedAt}
          lastSuccessfulLoadAt={home.lastSuccessfulLoadAt}
          onRetry={reload}
          onViewRecentRuns={() => onNavigate('runs', { runsTab: 'pipeline' })}
        />
      )}

      {loadState.status === 'empty' && (
        <HomeEmptyState
          startingRun={startingRun}
          onStartRun={handleStartRunAndFollow}
          onOpenQueue={() => onNavigate('runs', { runsTab: 'queue' })}
        />
      )}

      {loadState.status === 'ready' && (
        <ActionDesk
          data={loadState.data}
          loadedAt={loadState.loadedAt}
          onOpenItem={handleOpenItem}
          onNavigate={onNavigate}
          onReload={reload}
        />
      )}

      <PendingDrawer
        item={activeItem}
        onClose={() => setActiveItem(null)}
        onNavigate={onNavigate}
        onCompleted={handleActionCompleted}
      />
    </PageShell>
  )
}
