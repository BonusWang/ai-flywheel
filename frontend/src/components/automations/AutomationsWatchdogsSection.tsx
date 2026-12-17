import React from 'react'
import { ArrowRight, Bell, Loader2, ShieldCheck } from 'lucide-react'
import type { NavigateFn } from '../../App'
import {
  FEISHU_LISTENER_STATE_LABELS,
  formatShanghaiTimestamp,
  labelOf,
} from '../../lib/labels'
import type { AutomationsSnapshot } from '../../types'

interface Props {
  recovery: AutomationsSnapshot['daemons']['recovery'] | undefined
  feishu: AutomationsSnapshot['daemons']['feishu'] | undefined
  recovering: boolean
  onRecoveryNow: () => void
  onNavigate?: NavigateFn
}

export const AutomationsWatchdogsSection: React.FC<Props> = ({
  recovery,
  feishu,
  recovering,
  onRecoveryNow,
  onNavigate,
}) => {
  const feishuStatusLabel = !feishu?.enabled
    ? '未启用'
    : feishu.availability === 'ok'
      ? '交互就绪'
      : feishu.interactive
        ? labelOf(FEISHU_LISTENER_STATE_LABELS, feishu.listener_state)
        : '仅文本通知'

  const feishuTone =
    feishu?.availability === 'ok'
      ? { dot: 'bg-ok', text: 'text-ok-ink' }
      : feishu?.enabled
        ? { dot: 'bg-amber', text: 'text-amber-ink' }
        : { dot: 'bg-ink-4', text: 'text-ink-3' }

  return (
    <section className="space-y-3">
      <div>
        <h2 className="text-[14.5px] font-semibold text-ink">后台常驻守护</h2>
        <p className="mt-0.5 text-[12.5px] text-ink-3">
          仅在 <code className="mono text-[11.5px] text-ink-2">serve</code> 常驻角色下运行，自动看护中断批次与飞书审批通道。
        </p>
      </div>

      <div className="wb-list divide-y divide-line-soft">
        {/* Recovery Watchdog */}
        <div className="px-4 py-3.5 sm:px-5 flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0 flex-1 space-y-1.5">
            <div className="flex flex-wrap items-center gap-2.5">
              <ShieldCheck className="w-4 h-4 text-accent shrink-0" />
              <span className="text-[14px] font-semibold text-ink">异常中断自动恢复</span>
              <span
                className={`inline-flex items-center gap-1.5 text-[12px] font-medium ${
                  recovery?.role_active ? 'text-ok-ink' : 'text-ink-3'
                }`}
              >
                <span
                  className={
                    recovery?.role_active
                      ? 'status-dot-live bg-ok shrink-0'
                      : 'size-1.5 rounded-full bg-ink-4 shrink-0'
                  }
                />
                <span>{recovery?.role_active ? '运行中' : '未激活'}</span>
              </span>
            </div>

            <p className="text-[12.5px] text-ink-3 leading-relaxed">
              每 <span className="num font-medium text-ink-2">{Math.round(recovery?.interval_seconds ?? 30)}</span> 秒巡检一次，自动清理超过{' '}
              <span className="num font-medium text-ink-2">{recovery?.stale_after_seconds ?? 300}</span> 秒无响应的卡住批次，释放独占锁并将未完成对话退回队列。
            </p>

            <div className="wb-meta num">
              <span>上次巡检：{formatShanghaiTimestamp(recovery?.last_pass_at)}</span>
              <span className="wb-dot-sep">
                累计恢复 {recovery?.total_reaped_count ?? 0} 批
              </span>
            </div>

            {recovery?.last_error && (
              <div className="text-[12px] text-hot">最近错误：{recovery.last_error}</div>
            )}
          </div>

          <button
            type="button"
            disabled={recovering}
            onClick={onRecoveryNow}
            className="btn-secondary shrink-0"
          >
            {recovering && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            <span>清理卡住的批次</span>
          </button>
        </div>

        {/* Feishu Outbox & Click Listener */}
        <div className="px-4 py-3.5 sm:px-5 flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0 flex-1 space-y-1.5">
            <div className="flex flex-wrap items-center gap-2.5">
              <Bell className="w-4 h-4 text-accent shrink-0" />
              <span className="text-[14px] font-semibold text-ink">飞书消息与卡片审批</span>
              <span className={`inline-flex items-center gap-1.5 text-[12px] font-medium ${feishuTone.text}`}>
                <span className={`size-1.5 rounded-full shrink-0 ${feishuTone.dot}`} />
                <span>{feishuStatusLabel}</span>
              </span>
            </div>

            <p className="text-[12.5px] text-ink-3 leading-relaxed">
              支持在飞书卡片上直接点击「同意 / 放弃」，结果实时同步回本地；常规自动通过不打扰。
            </p>

            <div className="wb-meta">
              <span>
                链路自检：
                {feishu?.check_valid
                  ? '已通过'
                  : feishu?.interactive
                    ? '待自检'
                    : '未开启交互卡片'}
              </span>
            </div>
          </div>

          {onNavigate && (
            <button
              type="button"
              onClick={() => onNavigate('settings', { settingsTab: 'storage' })}
              className="btn-secondary shrink-0"
            >
              <span>前往配置飞书</span>
              <ArrowRight className="w-3.5 h-3.5" />
            </button>
          )}
        </div>
      </div>
    </section>
  )
}
