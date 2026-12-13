import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  GitBranch,
  Inbox as InboxIcon,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  RefreshCw,
  Search,
  Settings,
  Shield,
  Sun,
} from 'lucide-react'
import { api } from './api'
import { CommandPalette, type Command as PaletteCommand } from './components/CommandPalette'
import { THEME_CHANGE_EVENT, ThemeSwitch, applyTheme, readSavedTheme } from './components/ThemeSwitch'
import { ToastProvider } from './components/ui/Toast'
import { ConnectPolicyPage } from './pages/ConnectPolicyPage'
import { InboxPage } from './pages/InboxPage'
import { RulesRetroPage } from './pages/RulesRetroPage'
import { RunsPage } from './pages/RunsPage'
import type { OverviewResponse } from './types'

/** The four spaces of the console. */
export type PageKey = 'inbox' | 'runs' | 'rules' | 'settings'

export interface RouteIntent {
  runsTab?: 'queue' | 'pipeline'
  queueStatus?: string
  runId?: string
  /** `guidelines`, `clues` and `outcomes` are the names of the former tabs; they land on the tab that holds their content. */
  rulesTab?: 'rules' | 'clues' | 'assets' | 'outcomes' | 'guidelines' | 'policies'
  cluesSub?: 'action' | 'observations' | 'dissents' | 'retros'
  assetsDocFilter?: 'all' | 'expired' | 'fresh'
  assetsSkillFilter?: 'all' | 'used' | 'untested' | 'failing'
  settingsTab?: 'connect' | 'storage' | 'test'
  /** Increments on each explicit navigation so deep-link effects always fire cleanly. */
  nonce?: number
}

export type NavigateFn = (page: PageKey, intent?: RouteIntent) => void

const PAGE_PATHS: Record<PageKey, string> = {
  inbox: '/',
  runs: '/runs',
  rules: '/rules',
  settings: '/settings',
}

const RUNS_TABS = ['queue', 'pipeline']
const RULES_TABS = ['rules', 'clues', 'assets', 'outcomes', 'guidelines', 'policies']
const CLUES_SUBS = ['action', 'observations', 'dissents', 'retros']
const SETTINGS_TABS = ['connect', 'storage', 'test']

const inList = (value: string, list: ReadonlyArray<string>): boolean => list.includes(value)

function parseLocation(pathname: string, search: string): {
  page: PageKey
  intent: RouteIntent
} {
  const clean = pathname.replace(/\/+$/, '') || '/'
  const params = new URLSearchParams(search)
  const intent: RouteIntent = {}

  const tab = params.get('tab') || ''
  if (clean === '/workflows' || clean === '/runs') {
    if (inList(tab, RUNS_TABS)) intent.runsTab = tab as RouteIntent['runsTab']
    const status = params.get('status')
    if (status) intent.queueStatus = status
    const run = params.get('run')
    if (run) intent.runId = run
    return { page: 'runs', intent }
  }
  // The schedule is part of the Runs space now.
  if (clean === '/automations' || clean === '/scheduler') {
    return { page: 'runs', intent }
  }
  // The policies are the third tab of Governance now.
  if (clean === '/policies') {
    intent.rulesTab = 'policies'
    return { page: 'rules', intent }
  }
  if (clean === '/rules') {
    if (inList(tab, RULES_TABS)) intent.rulesTab = tab as RouteIntent['rulesTab']
    const sub = params.get('sub')
    if (sub && inList(sub, CLUES_SUBS)) intent.cluesSub = sub as RouteIntent['cluesSub']
    const doc = params.get('doc')
    if (doc === 'all' || doc === 'expired' || doc === 'fresh') intent.assetsDocFilter = doc
    const skill = params.get('skill')
    if (skill === 'all' || skill === 'used' || skill === 'untested' || skill === 'failing') {
      intent.assetsSkillFilter = skill
    }
    return { page: 'rules', intent }
  }
  if (clean === '/connect') {
    intent.settingsTab = 'connect'
    return { page: 'settings', intent }
  }
  if (clean === '/adapters') {
    intent.settingsTab = 'storage'
    return { page: 'settings', intent }
  }
  if (clean === '/settings') {
    if (inList(tab, SETTINGS_TABS)) intent.settingsTab = tab as RouteIntent['settingsTab']
    return { page: 'settings', intent }
  }
  // The former About page is the foot of the System page.
  if (clean === '/about') {
    return { page: 'settings', intent }
  }
  return { page: 'inbox', intent }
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
    if (intent.rulesTab && intent.rulesTab !== 'rules') params.set('tab', intent.rulesTab)
    if (intent.cluesSub) params.set('sub', intent.cluesSub)
    if (intent.assetsDocFilter) params.set('doc', intent.assetsDocFilter)
    if (intent.assetsSkillFilter) params.set('skill', intent.assetsSkillFilter)
  } else if (page === 'settings') {
    if (intent.settingsTab) params.set('tab', intent.settingsTab)
  }
  const qs = params.toString()
  return qs ? `${base}?${qs}` : base
}

const SIDEBAR_KEY = 'flywheel-sidebar'

/** Whether the sidebar is wide: it starts wide and stays the way it was left. */
const readSidebarWide = (): boolean => {
  try {
    return localStorage.getItem(SIDEBAR_KEY) !== 'narrow'
  } catch {
    return true
  }
}

interface NavItem {
  key: PageKey
  label: string
  /** One line on what the space is for; shown when the sidebar is folded. */
  hint: string
  icon: React.FC<{ className?: string }>
}

const NAV: ReadonlyArray<NavItem> = [
  { key: 'inbox', label: 'Inbox', hint: '等你拍板的事：审批、错题、分歧、审计', icon: InboxIcon },
  { key: 'runs', label: 'Runs', hint: '沉淀队列、批次流水线与定时调度', icon: GitBranch },
  { key: 'rules', label: 'Governance', hint: '规则、知识资产与策略 YAML', icon: Shield },
  { key: 'settings', label: 'System', hint: '接入、目录与模型、沙箱', icon: Settings },
]

function AppShell() {
  const initial = parseLocation(window.location.pathname, window.location.search)
  const [page, setPageState] = useState<PageKey>(initial.page)
  const [routeIntent, setRouteIntent] = useState<RouteIntent>({ ...initial.intent, nonce: 1 })
  const [overview, setOverview] = useState<OverviewResponse | null>(null)
  const [sseConnected, setSseConnected] = useState(false)
  /** Bumped by a write the console itself made, and by a finished run: every space re-reads. */
  const [refreshToken, setRefreshToken] = useState(0)
  /** Bumped by every run event: the Runs space follows a batch as it moves. */
  const [runsRefreshToken, setRunsRefreshToken] = useState(0)
  /** Bumped when a run changes state or the queue moves — not on every node, which the Inbox does not show. */
  const [inboxRefreshToken, setInboxRefreshToken] = useState(0)
  const [collapsed, setCollapsed] = useState<boolean>(() => !readSidebarWide())
  const [theme, setTheme] = useState(readSavedTheme)
  const [paletteOpen, setPaletteOpen] = useState(false)
  const mainRef = useRef<HTMLElement | null>(null)

  useEffect(() => {
    const onTheme = (event: Event) => setTheme((event as CustomEvent<'dark' | 'light'>).detail)
    window.addEventListener(THEME_CHANGE_EVENT, onTheme)
    return () => window.removeEventListener(THEME_CHANGE_EVENT, onTheme)
  }, [])

  const navigate: NavigateFn = useCallback((next, intent) => {
    setPageState(next)
    setRouteIntent({ ...(intent ?? {}), nonce: Date.now() })
    const target = buildUrl(next, intent)
    const current = `${window.location.pathname}${window.location.search}`
    if (current !== target) {
      window.history.pushState(null, '', target)
    }
    // The page column is the one that scrolls; a new page starts at its top.
    mainRef.current?.scrollTo({ top: 0 })
  }, [])

  useEffect(() => {
    const onPopState = () => {
      const parsed = parseLocation(window.location.pathname, window.location.search)
      setPageState(parsed.page)
      setRouteIntent({ ...parsed.intent, nonce: Date.now() })
    }
    window.addEventListener('popstate', onPopState)
    return () => window.removeEventListener('popstate', onPopState)
  }, [])

  // An old address is replaced by the page that is really shown, so that a reload, a bookmark
  // or the back button lands there.
  useEffect(() => {
    const clean = window.location.pathname.replace(/\/+$/, '') || '/'
    if (clean === '/about') {
      window.history.replaceState(null, '', '/settings')
      return
    }
    const landed = parseLocation(window.location.pathname, window.location.search)
    if (clean !== PAGE_PATHS[landed.page]) {
      window.history.replaceState(null, '', buildUrl(landed.page, landed.intent))
    }
  }, [])

  const toggleSidebar = useCallback(() => {
    setCollapsed((prev) => {
      const next = !prev
      try {
        localStorage.setItem(SIDEBAR_KEY, next ? 'narrow' : 'wide')
      } catch {
        // Storage is unavailable: the sidebar stays as it is for as long as the page is open.
      }
      return next
    })
  }, [])

  const refreshOverview = useCallback(() => {
    api
      .overview()
      .then((data) => setOverview(data))
      .catch(() => {})
  }, [])

  const refreshAll = useCallback(() => {
    refreshOverview()
    setRefreshToken((n) => n + 1)
    setRunsRefreshToken((n) => n + 1)
    setInboxRefreshToken((n) => n + 1)
  }, [refreshOverview])

  // One event stream for the whole console. Each event re-reads only what it can change:
  // a node moving is followed by Runs alone, a run changing state also by the Inbox, and a
  // finished run by everything.
  // Each space reads for itself when it mounts, so the first read here is the shell's own;
  // a token is bumped only by a write the console made or by a finished run.
  useEffect(() => {
    refreshOverview()
    const es = new EventSource('/api/events')
    es.addEventListener('connected', () => setSseConnected(true))
    const onNode = () => {
      refreshOverview()
      setRunsRefreshToken((n) => n + 1)
    }
    const onRunState = () => {
      refreshOverview()
      setRunsRefreshToken((n) => n + 1)
      setInboxRefreshToken((n) => n + 1)
    }
    es.addEventListener('node_update', onNode)
    for (const name of [
      'run_started',
      'awaiting_approval',
      'run_failed',
      'run_rejected',
      'queue_updated',
      'automation_updated',
    ]) {
      es.addEventListener(name, onRunState)
    }
    es.addEventListener('run_completed', refreshAll)
    es.onerror = () => setSseConnected(false)
    return () => es.close()
  }, [refreshAll, refreshOverview])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setPaletteOpen((open) => !open)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  const brandName = overview?.site?.brand?.name || 'AI Flywheel'
  const hasApprovalWaiting = overview?.latest_run?.status === 'AWAITING_APPROVAL'
  const dots: Partial<Record<PageKey, boolean>> = { inbox: hasApprovalWaiting }

  const commands = useMemo<PaletteCommand[]>(
    () => [
      { id: 'inbox', group: '前往', label: 'Inbox', keywords: '收件箱 审批 错题 分歧 inbox', run: () => navigate('inbox') },
      {
        id: 'runs-queue',
        group: '前往',
        label: 'Runs · 沉淀队列库存',
        keywords: 'runs 队列 待整理 queue',
        run: () => navigate('runs', { runsTab: 'queue' }),
      },
      {
        id: 'runs-pipeline',
        group: '前往',
        label: 'Runs · 执行流水线',
        keywords: 'runs 批次 排程 调度 pipeline schedule',
        run: () => navigate('runs', { runsTab: 'pipeline' }),
      },
      {
        id: 'rules',
        group: '前往',
        label: 'Governance · 规则与错题',
        keywords: 'governance 规则 审计 rules',
        run: () => navigate('rules', { rulesTab: 'rules' }),
      },
      {
        id: 'clues',
        group: '前往',
        label: 'Governance · 错题、分歧与异常线索',
        keywords: 'governance 观察池 分歧 线索 clues',
        run: () => navigate('rules', { rulesTab: 'clues' }),
      },
      {
        id: 'assets',
        group: '前往',
        label: 'Governance · 知识与 Skill 资产',
        keywords: 'governance 资产 保鲜 台账 skills knowledge',
        run: () => navigate('rules', { rulesTab: 'assets' }),
      },
      {
        id: 'policies',
        group: '前往',
        label: 'Governance · 策略 YAML',
        keywords: 'governance 策略 配置 policy yaml',
        run: () => navigate('rules', { rulesTab: 'policies' }),
      },
      {
        id: 'connect',
        group: '前往',
        label: 'System · 连接 AI 工具',
        keywords: 'system 接入 mcp hook connect',
        run: () => navigate('settings', { settingsTab: 'connect' }),
      },
      {
        id: 'storage',
        group: '前往',
        label: 'System · 目录与模型',
        keywords: 'system 设置 存储 模型 渠道 storage',
        run: () => navigate('settings', { settingsTab: 'storage' }),
      },
      {
        id: 'sandbox',
        group: '前往',
        label: 'System · 模拟测试',
        keywords: 'system 沙箱 自测 sandbox test',
        run: () => navigate('settings', { settingsTab: 'test' }),
      },
      {
        id: 'theme',
        group: '操作',
        label: theme === 'dark' ? '切换到高对比浅色主题' : '切换到 OLED 深色主题',
        keywords: 'theme 主题 浅色 深色 light dark',
        run: () => applyTheme(theme === 'dark' ? 'light' : 'dark'),
      },
      {
        id: 'sidebar',
        group: '操作',
        label: collapsed ? '展开导航栏' : '收起导航栏',
        keywords: 'sidebar 导航 侧栏 折叠',
        run: toggleSidebar,
      },
    ],
    [navigate, theme, collapsed, toggleSidebar]
  )

  const toggleTheme = () => applyTheme(theme === 'dark' ? 'light' : 'dark')

  return (
    <div className="flex h-dvh min-w-[1180px] bg-bg text-ink">
      {/* Sidebar: 220px with names, 56px with icons only. */}
      <aside
        className={`flex shrink-0 flex-col border-r border-line bg-sidebar transition-[width] duration-[160ms] ease-[var(--ease-out-quint)] motion-reduce:transition-none ${
          collapsed ? 'w-14' : 'w-[220px]'
        }`}
      >
        <div className={`flex h-12 shrink-0 items-center ${collapsed ? 'justify-center' : 'gap-2.5 px-3'}`}>
          <button
            type="button"
            onClick={() => navigate('inbox')}
            aria-label={`${brandName} · Inbox`}
            title={`${brandName} · Inbox`}
            className="pressable flex size-8 shrink-0 items-center justify-center rounded-[var(--radius-control)] bg-accent text-accent-contrast"
          >
            <RefreshCw className="size-4" />
          </button>
          {!collapsed && (
            <span className="min-w-0 truncate text-[13.5px] font-bold tracking-tight text-ink">{brandName}</span>
          )}
        </div>

        <nav aria-label="主导航" className="flex flex-col gap-0.5 px-2">
          {NAV.map((item) => {
            const active = page === item.key
            const Icon = item.icon
            return (
              <button
                key={item.key}
                type="button"
                onClick={() => navigate(item.key)}
                aria-label={item.label}
                aria-current={active ? 'page' : undefined}
                title={collapsed ? `${item.label} · ${item.hint}` : item.hint}
                className={`pressable relative flex h-9 w-full items-center gap-2.5 rounded-[var(--radius-control)] text-[13px] transition-colors duration-[110ms] ${
                  collapsed ? 'justify-center' : 'px-2.5'
                } ${
                  active
                    ? 'bg-accent/12 font-semibold text-ink'
                    : 'font-medium text-ink-3 hover:bg-bg-sunk hover:text-ink'
                }`}
              >
                {active && (
                  <span
                    aria-hidden="true"
                    className={`absolute top-1.5 bottom-1.5 w-0.5 rounded-full bg-accent ${collapsed ? 'left-0' : '-left-2'}`}
                  />
                )}
                <Icon className={`size-4 shrink-0 ${active ? 'text-accent' : ''}`} />
                {!collapsed && <span className="min-w-0 truncate">{item.label}</span>}
                {dots[item.key] &&
                  (collapsed ? (
                    <span
                      aria-label="有批次等待审批"
                      className="absolute right-1.5 top-1.5 size-1.5 rounded-full bg-amber"
                    />
                  ) : (
                    <span className="status-dot-live ml-auto bg-amber" title="有批次等待审批" />
                  ))}
              </button>
            )
          })}
        </nav>

        <div className="mt-2 px-2">
          <button
            type="button"
            onClick={() => setPaletteOpen(true)}
            aria-label="打开命令面板"
            title="命令面板（Ctrl/Cmd+K）"
            className={`pressable flex h-9 w-full items-center gap-2.5 rounded-[var(--radius-control)] border border-line bg-surface text-[12px] text-ink-3 hover:border-line-strong hover:text-ink ${
              collapsed ? 'justify-center' : 'px-2.5'
            }`}
          >
            <Search className="size-4 shrink-0" />
            {!collapsed && (
              <>
                <span className="min-w-0 flex-1 truncate text-left">搜索与跳转</span>
                <kbd className="rounded-[3px] border border-line bg-bg-muted px-1.5 py-px font-sans text-[11px] text-ink-2">
                  Ctrl K
                </kbd>
              </>
            )}
          </button>
        </div>

        <div className="mt-auto border-t border-line-soft px-2 pb-2 pt-2">
          {collapsed ? (
            <button
              type="button"
              onClick={toggleTheme}
              role="switch"
              aria-checked={theme === 'dark'}
              aria-label="OLED 深色主题"
              title={theme === 'dark' ? '当前：OLED 深色，点击切换到浅色' : '当前：浅色，点击切换到 OLED 深色'}
              className="icon-button mx-auto flex"
            >
              {theme === 'dark' ? <Moon className="size-4 text-accent" /> : <Sun className="size-4 text-amber" />}
            </button>
          ) : (
            <ThemeSwitch />
          )}
          <div
            className={`flex h-7 items-center gap-2 text-[11px] text-ink-4 ${collapsed ? 'justify-center' : 'px-2.5'}`}
            title={sseConnected ? '实时事件流已连接' : '实时事件流断开，正在重连'}
          >
            <span
              className={`size-1.5 shrink-0 rounded-full transition-colors duration-200 ${
                sseConnected ? 'bg-ok' : 'status-dot-live bg-amber'
              }`}
            />
            {!collapsed && <span>{sseConnected ? '实时同步中' : '重连中…'}</span>}
          </div>
          <button
            type="button"
            onClick={toggleSidebar}
            aria-label={collapsed ? '展开导航栏' : '收起导航栏'}
            aria-expanded={!collapsed}
            title={collapsed ? '展开导航栏' : '收起导航栏'}
            className={`pressable flex h-7 w-full items-center gap-2 text-[11px] text-ink-4 hover:text-ink-2 ${
              collapsed ? 'justify-center' : 'px-2.5'
            }`}
          >
            {collapsed ? <PanelLeftOpen className="size-3.5" /> : <PanelLeftClose className="size-3.5" />}
            {!collapsed && <span>收起导航</span>}
          </button>
        </div>
      </aside>

      {/* The page column is the one that scrolls. */}
      <main ref={mainRef} className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 py-3">
        <div key={page} className="animate-page-enter mx-auto max-w-[var(--page-max-wide)]">
          {page === 'inbox' && (
            <InboxPage
              overview={overview}
              refreshToken={inboxRefreshToken}
              onGlobalRefresh={refreshAll}
              onNavigate={navigate}
            />
          )}
          {page === 'runs' && (
            <RunsPage
              refreshToken={runsRefreshToken}
              onGlobalRefresh={refreshAll}
              onNavigate={navigate}
              intent={routeIntent}
            />
          )}
          {page === 'rules' && (
            <RulesRetroPage refreshToken={refreshToken} onGlobalRefresh={refreshAll} intent={routeIntent} />
          )}
          {page === 'settings' && (
            <ConnectPolicyPage
              brand={overview?.site?.brand}
              intent={routeIntent}
              onNavigate={navigate}
              onGlobalRefresh={refreshAll}
            />
          )}
        </div>
      </main>

      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        commands={commands}
      />
    </div>
  )
}

export function App() {
  return (
    <ToastProvider>
      <AppShell />
    </ToastProvider>
  )
}

export default App
