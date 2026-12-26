import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import {
  Activity,
  GitBranch,
  RefreshCw,
  Settings,
  Shield,
} from 'lucide-react'
import { useHomeData } from './components/home/useHomeData'
import { ThemeCycleButton, ThemeSwitch } from './components/ThemeSwitch'
import { BackToTop } from './components/ui/BackToTop'
import { ToastProvider } from './components/ui/Toast'
import { DictsProvider } from './lib/DictsContext'
import { formatShanghaiToday } from './lib/labels'

const HomePage = React.lazy(() =>
  import('./pages/HomePage').then((module) => ({ default: module.HomePage })),
)
const RunsPage = React.lazy(() =>
  import('./pages/RunsPage').then((module) => ({ default: module.RunsPage })),
)
const GovernancePage = React.lazy(() =>
  import('./pages/GovernancePage').then((module) => ({ default: module.GovernancePage })),
)
const SettingsPage = React.lazy(() =>
  import('./pages/SettingsPage').then((module) => ({ default: module.SettingsPage })),
)

const ROUTE_FALLBACK = (
  <div
    role="status"
    className="flex min-h-[40vh] items-center justify-center text-[13px] text-ink-4"
  >
    正在加载…
  </div>
)

export type PageKey = 'home' | 'runs' | 'rules' | 'settings'

export interface RouteIntent {
  runsTab?: 'queue' | 'pipeline'
  queueStatus?: string
  runId?: string
  rulesTab?: 'rules' | 'guidelines' | 'action' | 'assets'
  cluesSub?: 'action' | 'observations' | 'dissents' | 'retros'
  assetsDocFilter?: 'all' | 'expired' | 'fresh'
  assetsSkillFilter?: 'all' | 'used' | 'untested' | 'attention' | 'failing' | 'stale' | 'external'
  settingsTab?: 'schedule' | 'storage' | 'connect'
  /** Increments on each explicit navigation so deep-link effects always fire cleanly. */
  nonce?: number
}

export type NavigateFn = (page: PageKey, intent?: RouteIntent) => void

const PAGE_PATHS: Record<PageKey, string> = {
  home: '/',
  runs: '/runs',
  rules: '/rules',
  settings: '/settings',
}

function parseLocation(pathname: string, search: string): {
  page: PageKey
  intent: RouteIntent
  redirected: boolean
} {
  const clean = pathname.replace(/\/+$/, '') || '/'
  const params = new URLSearchParams(search)
  const intent: RouteIntent = {}

  const tab = params.get('tab') || ''
  if (clean === '/workflows' || clean === '/runs') {
    if (tab === 'queue' || tab === 'pipeline') intent.runsTab = tab
    const status = params.get('status')
    if (status) intent.queueStatus = status
    const run = params.get('run')
    if (run) intent.runId = run
    return { page: 'runs', intent, redirected: clean === '/workflows' }
  }
  if (clean === '/automations' || clean === '/scheduler') {
    intent.settingsTab = 'schedule'
    return { page: 'settings', intent, redirected: true }
  }
  if (clean === '/policies') {
    intent.rulesTab = 'guidelines'
    return { page: 'rules', intent, redirected: true }
  }
  if (clean === '/rules') {
    let redirected = false
    if (tab === 'rules' || tab === 'guidelines' || tab === 'action' || tab === 'assets') {
      intent.rulesTab = tab
    } else if (tab === 'clues') {
      intent.rulesTab = 'action'
      redirected = true
    } else if (tab === 'outcomes') {
      intent.rulesTab = 'rules'
      redirected = true
    }
    const sub = params.get('sub')
    if (sub === 'action' || sub === 'observations' || sub === 'dissents' || sub === 'retros') {
      intent.cluesSub = sub
    }
    const doc = params.get('doc')
    if (doc === 'all' || doc === 'expired' || doc === 'fresh') intent.assetsDocFilter = doc
    const skill = params.get('skill')
    if (
      skill === 'all' ||
      skill === 'used' ||
      skill === 'untested' ||
      skill === 'attention' ||
      skill === 'failing' ||
      skill === 'stale' ||
      skill === 'external'
    ) {
      intent.assetsSkillFilter = skill
    }
    return { page: 'rules', intent, redirected }
  }
  if (clean === '/connect') {
    intent.settingsTab = 'connect'
    return { page: 'settings', intent, redirected: true }
  }
  if (clean === '/adapters') {
    intent.settingsTab = 'storage'
    return { page: 'settings', intent, redirected: true }
  }
  if (clean === '/settings') {
    let redirected = false
    if (tab === 'schedule' || tab === 'storage' || tab === 'connect') {
      intent.settingsTab = tab
    } else if (tab === 'test') {
      intent.settingsTab = 'schedule'
      redirected = true
    }
    return { page: 'settings', intent, redirected }
  }
  if (clean === '/about') {
    return { page: 'home', intent, redirected: true }
  }
  return { page: 'home', intent, redirected: clean !== '/' }
}

function buildUrl(page: PageKey, intent?: RouteIntent): string {
  const base = PAGE_PATHS[page]
  if (!intent) return base
  const params = new URLSearchParams()
  if (page === 'runs') {
    if (intent.runsTab) params.set('tab', intent.runsTab)
    if (intent.queueStatus) params.set('status', intent.queueStatus)
    if (intent.runId) params.set('run', intent.runId)
  } else if (page === 'rules') {
    if (intent.rulesTab) params.set('tab', intent.rulesTab)
    if (intent.cluesSub) params.set('sub', intent.cluesSub)
    if (intent.assetsDocFilter) params.set('doc', intent.assetsDocFilter)
    if (intent.assetsSkillFilter) params.set('skill', intent.assetsSkillFilter)
  } else if (page === 'settings') {
    if (intent.settingsTab) params.set('tab', intent.settingsTab)
  }
  const qs = params.toString()
  return qs ? `${base}?${qs}` : base
}

function TodayLabel() {
  return <span className="num text-[12px] text-ink-4">{formatShanghaiToday()}</span>
}

function AppShell() {
  const initial = parseLocation(window.location.pathname, window.location.search)
  const [page, setPageState] = useState<PageKey>(initial.page)
  const [routeIntent, setRouteIntent] = useState<RouteIntent>({ ...initial.intent, nonce: 1 })
  // Home data store: one load state for the home page; the shell reads the brand and
  // nav badges from the loaded bundle, and the bundle is cleared on a failed load.
  const home = useHomeData(page === 'home')
  const overview = home.data?.overview ?? null
  const [sseConnected, setSseConnected] = useState(false)
  const [refreshToken, setRefreshToken] = useState(0)
  const [runsRefreshToken, setRunsRefreshToken] = useState(0)

  // Normalize legacy retired URLs (/automations, /about, /workflows, /policies, etc.) in place
  useEffect(() => {
    if (!initial.redirected) return
    const canonical = buildUrl(initial.page, initial.intent)
    const current = `${window.location.pathname}${window.location.search}`
    if (current !== canonical) {
      window.history.replaceState(null, '', canonical)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Measured sliding indicator for desktop sidebar nav
  const navRef = useRef<HTMLElement>(null)
  const navItemRefs = useRef<Map<PageKey, HTMLButtonElement>>(new Map())
  const [navPill, setNavPill] = useState<{ y: number; h: number; visible: boolean }>({
    y: 0,
    h: 36,
    visible: false,
  })
  const [navAnimated, setNavAnimated] = useState(false)

  const navigate: NavigateFn = useCallback((next: PageKey, intent?: RouteIntent) => {
    setPageState(next)
    setRouteIntent({ ...(intent || {}), nonce: Date.now() })
    const targetUrl = buildUrl(next, intent)
    const currentUrl = `${window.location.pathname}${window.location.search}`
    if (currentUrl !== targetUrl) {
      window.history.pushState(null, '', targetUrl)
    }
    window.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior })
  }, [])

  useEffect(() => {
    const onPopState = () => {
      const parsed = parseLocation(window.location.pathname, window.location.search)
      setPageState(parsed.page)
      setRouteIntent({ ...parsed.intent, nonce: Date.now() })
      if (parsed.redirected) {
        const canonical = buildUrl(parsed.page, parsed.intent)
        window.history.replaceState(null, '', canonical)
      }
    }
    window.addEventListener('popstate', onPopState)
    return () => window.removeEventListener('popstate', onPopState)
  }, [])

  // The overview request is the home desk's own load (timeout, failure state and all):
  // a failed load is shown on the home page, never swallowed here.
  const { reload: refreshOverview } = home

  const refreshAll = useCallback(() => {
    refreshOverview()
    setRefreshToken((n) => n + 1)
    setRunsRefreshToken((n) => n + 1)
  }, [refreshOverview])

  useEffect(() => {
    refreshAll()
    const es = new EventSource('/api/events')
    es.addEventListener('connected', () => setSseConnected(true))

    const onRunLive = () => {
      refreshOverview()
      setRunsRefreshToken((n) => n + 1)
    }
    const onGlobalLive = () => refreshAll()

    es.addEventListener('run_started', onRunLive)
    es.addEventListener('node_update', onRunLive)
    es.addEventListener('awaiting_approval', onRunLive)
    es.addEventListener('queue_updated', onRunLive)
    es.addEventListener('run_completed', onGlobalLive)
    es.addEventListener('run_failed', onRunLive)
    es.addEventListener('run_rejected', onRunLive)
    es.addEventListener('automation_updated', onRunLive)
    es.onerror = () => setSseConnected(false)
    return () => es.close()
  }, [refreshAll, refreshOverview])

  const brandName = overview?.site?.brand?.name || 'AI Flywheel'
  const brandVersion = overview?.site?.brand?.version || ''
  const hasApprovalWaiting = overview?.latest_run?.status === 'AWAITING_APPROVAL'
  const queuedCount =
    overview?.queue_summary?.by_status?.queued ?? overview?.metrics?.sessions_pending ?? 0
  const openRetroCount = overview?.metrics?.open_retro_count ?? 0

  const mainNav: Array<{
    key: PageKey
    label: string
    shortLabel: string
    icon: React.FC<{ className?: string }>
    dot?: boolean
    badgeText?: string
    badgeTone?: 'amber' | 'neutral'
  }> = [
    { key: 'home', label: '今日', shortLabel: '今日', icon: Activity },
    {
      key: 'runs',
      label: '沉淀',
      shortLabel: '沉淀',
      icon: GitBranch,
      dot: hasApprovalWaiting,
      badgeText: hasApprovalWaiting ? '待审' : queuedCount > 0 ? String(queuedCount) : undefined,
      badgeTone: hasApprovalWaiting ? 'amber' : 'neutral',
    },
    {
      key: 'rules',
      label: '规则与规矩',
      shortLabel: '规则',
      icon: Shield,
      badgeText: openRetroCount > 0 ? String(openRetroCount) : undefined,
      badgeTone: 'neutral',
    },
    { key: 'settings', label: '设置', shortLabel: '设置', icon: Settings },
  ]

  useLayoutEffect(() => {
    const btn = navItemRefs.current.get(page)
    if (!btn) {
      setNavPill((prev) => ({ ...prev, visible: false }))
      return
    }
    setNavPill({ y: btn.offsetTop, h: btn.offsetHeight, visible: true })
    const raf = requestAnimationFrame(() => setNavAnimated(true))
    return () => cancelAnimationFrame(raf)
  }, [page])

  const activeMobileIdx = mainNav.findIndex((m) => m.key === page)

  return (
    <div className="min-h-dvh flex bg-bg text-ink">
      {/* Focused 4-Space Desktop Left Sidebar */}
      <aside className="sticky top-0 hidden h-dvh w-[212px] shrink-0 flex-col border-r border-line bg-sidebar px-3 pb-3.5 pt-5 lg:flex">
        <button
          type="button"
          onClick={() => navigate('home')}
          className="pressable mb-4 flex h-[40px] items-center gap-2.5 px-2 text-left text-ink rounded-[var(--radius-control)] hover:bg-bg-sunk/60"
        >
          <span className="flex size-7 shrink-0 items-center justify-center rounded-[var(--radius-control)] bg-accent text-accent-contrast shadow-[var(--shadow-card)]">
            <RefreshCw className="w-3.5 h-3.5" />
          </span>
          <span className="min-w-0 truncate text-[14px] font-bold tracking-[-0.015em]">
            {brandName}
          </span>
        </button>

        <nav
          ref={navRef}
          className="relative -mx-1 flex-1 overflow-y-auto px-1 flex flex-col gap-0.5"
          aria-label="主导航"
        >
          {navPill.visible && (
            <span
              aria-hidden="true"
              className={`pointer-events-none absolute inset-x-1 top-0 rounded-[var(--radius-control)] bg-surface shadow-[var(--shadow-card)] ring-1 ring-line/85 dark:bg-surface-2 ${
                navAnimated
                  ? 'transition-[transform,height,opacity] duration-[200ms] ease-[var(--ease-out-quint)]'
                  : ''
              }`}
              style={{
                transform: `translate3d(0, ${navPill.y}px, 0)`,
                height: `${navPill.h}px`,
              }}
            />
          )}
          {mainNav.map((item) => {
            const isActive = page === item.key
            const Icon = item.icon
            return (
              <button
                key={item.key}
                ref={(node) => {
                  if (node) navItemRefs.current.set(item.key, node)
                  else navItemRefs.current.delete(item.key)
                }}
                type="button"
                onClick={() => navigate(item.key)}
                aria-current={isActive ? 'page' : undefined}
                className={`pressable relative z-10 flex h-9 w-full items-center gap-2.5 rounded-[var(--radius-control)] px-2.5 text-[13.5px] ${
                  isActive
                    ? 'font-semibold text-ink'
                    : 'font-medium text-ink-3 hover:bg-bg-sunk/70 hover:text-ink'
                }`}
              >
                <span
                  className={`flex w-[18px] shrink-0 justify-center transition-colors duration-150 ${
                    isActive ? 'text-accent' : 'text-ink-4'
                  }`}
                >
                  <Icon className="w-[16px] h-[16px]" />
                </span>
                <span className="min-w-0 truncate">{item.label}</span>
                {item.badgeText && (
                  <span
                    title={item.dot ? '有批次等待审批' : undefined}
                    className={`ml-auto inline-flex shrink-0 items-center gap-1 rounded-full px-1.5 py-0.5 text-[10.5px] font-medium num ${
                      item.badgeTone === 'amber'
                        ? 'bg-amber-soft text-amber-ink'
                        : isActive
                          ? 'bg-accent-soft text-accent-ink'
                          : 'text-ink-4'
                    }`}
                  >
                    {item.dot && <span className="status-dot-live bg-amber" />}
                    {item.badgeText}
                  </span>
                )}
              </button>
            )
          })}
        </nav>

        {/* Bottom quiet area: Theme + Status + Version + llms.txt */}
        <div className="mt-2 space-y-2.5 px-1 pt-2.5 border-t border-line-soft">
          <ThemeSwitch className="mx-0.5" />

          <div className="flex items-center justify-between gap-2 px-1.5 text-[11px] text-ink-4">
            <span className="inline-flex items-center gap-1.5 truncate">
              <span
                className={`size-1.5 shrink-0 rounded-full transition-colors duration-200 ${
                  sseConnected ? 'bg-ok' : 'status-dot-live bg-amber'
                }`}
              />
              <span>{sseConnected ? '实时同步' : '重连中…'}</span>
            </span>
            <span className="inline-flex items-center gap-2 shrink-0 num">
              {brandVersion && <span className="text-ink-4/85">v{brandVersion}</span>}
              <a
                href="/llms.txt"
                target="_blank"
                rel="noreferrer"
                className="hover:text-ink-2 transition-colors"
              >
                llms.txt
              </a>
            </span>
          </div>
        </div>
      </aside>

      {/* Main Content Column */}
      <div className="min-w-0 flex-1 flex flex-col">
        {/* Mobile Header */}
        <header className="sticky top-0 z-30 flex h-14 items-center justify-between border-b border-line bg-sidebar/95 backdrop-blur-md px-4 lg:hidden">
          <button
            type="button"
            onClick={() => navigate('home')}
            className="pressable flex items-center gap-2 text-ink"
          >
            <span className="flex size-6 items-center justify-center rounded-[var(--radius-mark)] bg-accent text-accent-contrast">
              <RefreshCw className="w-3.5 h-3.5" />
            </span>
            <span className="text-[15px] font-bold">{brandName}</span>
          </button>
          <div className="flex items-center gap-2.5">
            <TodayLabel />
            <ThemeCycleButton />
          </div>
        </header>

        <main className="flex-1 px-4 pb-24 pt-5 lg:px-8 lg:pb-10 lg:pt-6">
          <div key={page} className="animate-page-enter">
            <React.Suspense fallback={ROUTE_FALLBACK}>
              {page === 'home' && (
                <HomePage
                  home={home}
                  onNavigate={navigate}
                  onGlobalRefresh={refreshAll}
                />
              )}
              {page === 'runs' && (
                <RunsPage
                  refreshToken={runsRefreshToken}
                  onGlobalRefresh={refreshAll}
                  intent={routeIntent}
                />
              )}
              {page === 'rules' && (
                <GovernancePage
                  overview={overview}
                  refreshToken={refreshToken}
                  onGlobalRefresh={refreshAll}
                  intent={routeIntent}
                />
              )}
              {page === 'settings' && (
                <SettingsPage
                  intent={routeIntent}
                  refreshToken={runsRefreshToken}
                  queuedCount={queuedCount}
                  onNavigate={navigate}
                  onGlobalRefresh={refreshAll}
                />
              )}
            </React.Suspense>
          </div>
        </main>
      </div>

      {/* Mobile Bottom Tab Bar (4 clean spaces) */}
      <nav
        aria-label="移动端导航"
        className="fixed inset-x-0 bottom-0 z-40 border-t border-line bg-sidebar/95 backdrop-blur-md lg:hidden"
      >
        <div className="relative grid grid-cols-4 py-1.5">
          {activeMobileIdx >= 0 && (
            <span
              aria-hidden="true"
              className="pointer-events-none absolute top-0 left-0 h-[2px] w-[25%] px-5 transition-transform duration-[220ms] ease-[var(--ease-out-quint)]"
              style={{ transform: `translate3d(${activeMobileIdx * 100}%, 0, 0)` }}
            >
              <span className="block h-full w-full rounded-full bg-accent" />
            </span>
          )}
          {mainNav.map((t) => {
            const active = page === t.key
            const Icon = t.icon
            return (
              <button
                key={t.key}
                type="button"
                onClick={() => navigate(t.key)}
                aria-current={active ? 'page' : undefined}
                className={`pressable-sm relative flex flex-col items-center gap-0.5 py-1 text-[11px] ${
                  active ? 'font-semibold text-accent' : 'text-ink-4'
                }`}
              >
                <span className="relative">
                  <Icon className="w-[18px] h-[18px]" />
                  {t.dot && (
                    <span
                      aria-label="有批次等待审批"
                      className="status-dot-live absolute -top-0.5 -right-1.5 bg-amber ring-2 ring-sidebar"
                    />
                  )}
                </span>
                <span className="truncate">{t.shortLabel}</span>
              </button>
            )
          })}
        </div>
      </nav>

      <BackToTop />
    </div>
  )
}

export function App() {
  return (
    <ToastProvider>
      <DictsProvider>
        <AppShell />
      </DictsProvider>
    </ToastProvider>
  )
}

export default App
