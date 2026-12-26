import type { DeliveryMetrics, DictItem } from '../types'

export function deliverySummary(metrics?: DeliveryMetrics): string {
  if (!metrics?.total) return '暂无版本化交付'
  return `首验通过 ${metrics.first_passed}/${metrics.first_decisions} · 待确认 ${metrics.pending_confirmation}`
}

export const STAGE_PLAIN_NAMES: Record<string, string> = {
  P00_PREPARE: '准备检查',
  P01_BEGIN: '选定对话',
  P02_REVIEW: '回顾对话',
  P03_ROUTE_PLAN: '整理建议',
  P04_WRITE_VERIFY: '写入核验',
  P05_SETTLE: '更新台账',
  P06_REPORT: '生成日报',
  P07_DELIVER: '推送收尾',
}

export const APPROVAL_MODE_LABELS: Record<string, string> = {
  smart: '智能审批',
  always: '每次确认',
  auto: '全部自动',
}

/**
 * The runner mode a run used, spelled out.
 *
 * The recorded mode is `api:<model>` when a model did the work, so the plain
 * mode name alone would show nothing useful: the model is the part worth
 * naming. `api` / `cli` / `dry_run` keep their own labels.
 */
export function formatRunnerMode(mode: string): string {
  const raw = (mode || '').trim()
  if (!raw) return '—'
  if (raw.startsWith('api:')) {
    const model = raw.slice('api:'.length).trim()
    return model ? `API 模型 · ${model}` : 'API 模型整理'
  }
  if (raw === 'api') return 'AI 模型整理'
  if (raw === 'cli') return '本地命令行'
  if (raw === 'dry_run') return '本地快速演练'
  return raw
}

export const RETRO_KIND_LABELS: Record<string, string> = {
  retry_loop: '重复报错提醒',
  missing_evidence: '缺少实测证据',
  blocker: '执行受阻',
  high_risk_tool: '高风险操作',
  rule_recurrence: '问题再次出现',
  custom: '自定义信号',
}

/** Fallback labels for every workflow run status (run pulse and badges). */
export const RUN_STATUS_LABELS: Record<string, string> = {
  PENDING: '未开始',
  RUNNING: '运行中',
  AWAITING_APPROVAL: '待审批',
  PASS: '已通过',
  PARTIAL: '部分完成',
  CANCELLED: '已取消',
  FAILED: '已失败',
}

/** Fallback labels for every distill-queue status, used when no dictionary is loaded. */
export const QUEUE_STATUS_LABELS: Record<string, string> = {
  queued: '排队中',
  processing: '处理中',
  processed: '已回顾结算',
  excluded: '已排除',
  withdrawn: '已撤回',
  dead_letter: '死信',
}

/** Fallback labels for every ingress channel, used when no dictionary is loaded. */
export const INGRESS_CHANNEL_LABELS: Record<string, string> = {
  mcp_explicit: 'AI 主动提交',
  manual_portal: '手动添加',
  codex_archive: 'Codex 归档',
  claude_exit: 'Claude 退出',
  legacy_scan: '历史扫描',
}

/** The three layers a policy's value can come from, lowest first. */
export const POLICY_SOURCE_LABELS: Record<string, string> = {
  default: '内置默认',
  profile_override: '个人配置覆盖',
  ui_override: '本机 YAML 覆盖',
}

export const CLIENT_LABELS: Record<string, string> = {
  codex: 'Codex',
  'claude-code': 'Claude Code',
  claude: 'Claude Desktop',
  antigravity: 'Antigravity',
  'portal-sandbox': '自测模拟',
  generic: '通用',
}

export const TRIGGER_LABELS: Record<string, string> = {
  scheduled: '定时调度',
  supervisor: '主管调度',
  api: '手动触发',
  cli: '命令行触发',
  manual: '手动添加',
  seed: '示例数据',
  test: '演练',
  approval_split: '敏感情项分流',
}

/** The Feishu click listener's own states, in plain Chinese. */
export const FEISHU_LISTENER_STATE_LABELS: Record<string, string> = {
  ready: '就绪',
  starting: '启动中',
  backoff: '重连中',
  stopped: '已停止',
}

export const PHASE_LABELS: Record<string, string> = {
  daily: '每日整理',
  weekly: '周五精简',
  both: '每日 + 周复盘',
  auto: '自动（按日期）',
}

export const SINK_TYPE_LABELS: Record<string, string> = {
  builtin_kb: '内置笔记库',
  local_markdown_wiki: '本地知识库',
}

/** Unified freshness tiers for knowledge notes. */
export const FRESHNESS_TIER_SHORT: Record<string, string> = {
  volatile: '30天',
  evolving: '90天',
  evergreen: '180天',
}

/** Unified rule status labels across cards, filters, and badges. */
export const RULE_STATUS_LABELS: Record<string, string> = {
  verified_active: '已生效',
  unverified_active: '试运行',
  needs_revision: '需修改',
  dormant: '已休眠',
  parked: '停放观察',
  retired: '已停用',
}

/** What the read-only rule audit recommends, in the backend's own words. */
export const RULE_AUDIT_ACTION_LABELS: Record<string, string> = {
  keep: '保留',
  merge: '合并',
  demote_to_card: '降级为项目卡',
  suggest_park: '建议停放',
  graduate_to_code: '建议毕业进代码',
}

/** The Skill ledger's health states in plain Chinese (`untested` is the probe-only state). */
export const SKILL_HEALTH_LABELS: Record<string, string> = {
  active: '正常',
  failing: '需检修',
  stale: '闲置零调用',
  external: '外部观测',
  retired: '已下架',
  untested: '待实测',
}

/** Where a Skill row came from, across the ledger and the live probe. */
export const SKILL_ORIGIN_LABELS: Record<string, string> = {
  manual: '手动登记',
  local_probed: '本地探测',
  flywheel: '飞轮沉淀',
  flywheel_created: '飞轮创建',
  flywheel_updated: '飞轮更新',
  observed: '外部观测',
}

/** Unified dissent status labels. */
export const DISSENT_STATUS_LABELS: Record<string, string> = {
  open: '待处理',
  merged: '已纳入规则',
  dismissed: '已忽略',
}

/** Unified outcome status labels (used by StatusBadge and backend enum parity). */
export const OUTCOME_STATUS_LABELS: Record<string, string> = {
  success: '已通过',
  partial: '部分完成',
  failed: '未通过',
  unverified: '未验证',
}

/** Evidence verification kinds matching backend `VerificationKind`. */
export const CHECK_KIND_LABELS: Record<string, string> = {
  real: '实测',
  test: '单测',
  static: '静态',
  unknown: '未知',
}

/** Check execution outcomes matching backend `CheckResult`. */
export const CHECK_RESULT_LABELS: Record<string, string> = {
  pass: '通过',
  fail: '失败',
  skipped: '跳过',
  unknown: '未知',
}

export const DOMAIN_LABELS: Record<string, string> = {
  engineering: '工程实践',
  workflow: '协作流程',
  ops: '发布运维',
  data: '数据与存储',
  security: '安全合规',
  general: '通用',
}

export const ANTI_LAZINESS_MODE_LABELS: Record<string, string> = {
  baseline: '基础规范模式',
  execution: '严格执行模式',
  disabled: '未启用',
}

/** Respect OS `prefers-reduced-motion` for programmatic scrolling. */
export function preferredScrollBehavior(): ScrollBehavior {
  if (typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    return 'auto'
  }
  return 'smooth'
}

export function labelOf(
  map: Record<string, string>,
  key: string | null | undefined,
  fallback?: string
): string {
  if (!key) return fallback ?? '—'
  return map[key] ?? fallback ?? key
}

/**
 * Merge the unified dictionary labels over the local fallback table.
 *
 * `sys_dict_items` is the single display source the backend seeds on startup;
 * the local tables in this file only cover the case where the dictionary has
 * not loaded yet, so a badge never falls back to a raw enum code.
 */
export function dictLabels(
  dicts: Record<string, DictItem[]> | null | undefined,
  dictType: string,
  fallback: Record<string, string>
): Record<string, string> {
  const merged: Record<string, string> = { ...fallback }
  for (const item of dicts?.[dictType] ?? []) {
    if (item.code && item.label_zh) {
      merged[item.code] = item.label_zh
    }
  }
  return merged
}

/** Product-facing "today" label strictly in Asia/Shanghai timezone. */
export function formatShanghaiToday(now: Date = new Date()): string {
  const parts = new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    month: 'numeric',
    day: 'numeric',
    weekday: 'short',
  }).formatToParts(now)
  const month = parts.find((p) => p.type === 'month')?.value || ''
  const day = parts.find((p) => p.type === 'day')?.value || ''
  const weekday = parts.find((p) => p.type === 'weekday')?.value || ''
  return `${month}月${day}日 · ${weekday}`
}

export function formatDateYMD(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10)
  const parts = new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(d)
  const y = parts.find((p) => p.type === 'year')?.value || ''
  const m = parts.find((p) => p.type === 'month')?.value || ''
  const day = parts.find((p) => p.type === 'day')?.value || ''
  return `${y}-${m}-${day}`
}

export function formatShanghaiTimestamp(iso: string | null | undefined): string {
  if (!iso) return '暂无'
  const dt = new Date(iso)
  if (Number.isNaN(dt.getTime())) return iso
  const fmt = new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  })
  return fmt.format(dt).replace(/\//g, '-')
}

export function formatRelativeTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '—'
  const diffSec = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000))
  if (diffSec < 60) return '刚刚'
  const diffMin = Math.floor(diffSec / 60)
  if (diffMin < 60) return `${diffMin} 分钟前`
  const diffHour = Math.floor(diffMin / 60)
  if (diffHour < 24) return `${diffHour} 小时前`
  const diffDay = Math.floor(diffHour / 24)
  if (diffDay === 1) return '昨天'
  if (diffDay < 7) return `${diffDay} 天前`
  return formatDateYMD(iso)
}

export function formatDuration(
  startedAt: string | null | undefined,
  finishedAt: string | null | undefined,
  nodes?: Array<{ duration_ms: number | null }>
): string {
  let ms = 0
  if (startedAt && finishedAt) {
    const a = new Date(startedAt).getTime()
    const b = new Date(finishedAt).getTime()
    if (!Number.isNaN(a) && !Number.isNaN(b) && b >= a) {
      ms = b - a
    }
  }
  if (ms === 0 && nodes) {
    ms = nodes.reduce((sum, n) => sum + (n.duration_ms || 0), 0)
  }
  const totalSec = Math.max(1, Math.round(ms / 1000))
  const h = Math.floor(totalSec / 3600)
  const m = Math.floor((totalSec % 3600) / 60)
  const s = totalSec % 60
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
}
