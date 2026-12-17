import { STAGE_PLAIN_NAMES } from '../../lib/labels'
import type { WorkflowRunRecord } from '../../types'

export interface FailureDigestInfo {
  nodeId: string | null
  nodeLabel: string
  conciseReason: string
  rawError: string
  digestMarkdown: string
  artifacts: string[]
  hasDiagnostics: boolean
}

const MAX_CONCISE_LENGTH = 148

/**
 * Extract a concise single-line headline from a raw failure reason by stripping
 * local evidence paths and verbose diagnostic tails, while keeping the raw payload
 * intact for the collapsible diagnostic disclosure.
 */
function cleanHeadlineReason(line: string): string {
  let out = line.trim()
  out = out.replace(/^[-*]\s*\*\*原因\*\*[：:]\s*/, '').replace(/^原因[：:]\s*/, '')
  out = out.replace(
    /[（(][^）)]*(?:证据|诊断|日志|路径|receipt|log|path|saved)[^）)]*[）)]\s*$/i,
    ''
  )
  out = out.replace(
    /[；;]\s*(?:详情见|证据见|诊断|日志见|原始输出|raw|trace|path).*$/i,
    ''
  )
  out = out.replace(/[A-Za-z]:\\[^\s）)。；;]+/g, '[本地路径]')
  out = out.replace(/(?:^|\s)\/(?:[\w.-]+\/){2,}[\w.-]+/g, ' [本地路径]')
  out = out.replace(/\s+/g, ' ').trim()
  if (out.length > MAX_CONCISE_LENGTH) {
    out = `${out.slice(0, MAX_CONCISE_LENGTH - 1).trimEnd()}…`
  }
  return out
}

export function extractFailureDigest(run: WorkflowRunRecord): FailureDigestInfo {
  const failedNode = run.nodes.find((n) => n.status === 'FAILED') ?? null
  const digest = (run.digest_markdown || '').trim()

  let nodeId: string | null = failedNode?.node_id ?? null
  if (!nodeId && digest) {
    const nodeMatch = /失败节点\*\*[：:]\s*`?([A-Za-z0-9_]+)`?/.exec(digest)
    if (nodeMatch?.[1]) nodeId = nodeMatch[1]
  }

  const plainStage = nodeId ? STAGE_PLAIN_NAMES[nodeId] : undefined
  const nodeLabel = nodeId
    ? plainStage
      ? `${nodeId} · ${plainStage}`
      : failedNode?.name
        ? `${nodeId} · ${failedNode.name}`
        : nodeId
    : '批次执行'

  let rawError = (failedNode?.error || run.error || '').trim()
  if (!rawError && digest) {
    const reasonMatch = /原因\*\*[：:]\s*(.+)/.exec(digest)
    if (reasonMatch?.[1]) rawError = reasonMatch[1].trim()
  }

  const nonEmptyLines = rawError
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
  const firstLine = nonEmptyLines[0] || ''
  const conciseReason =
    cleanHeadlineReason(firstLine) || '执行阶段异常中断，请展开诊断日志或查看节点详情。'

  const hasMultiLineError = nonEmptyLines.length > 1
  const headlineWasTrimmed = Boolean(rawError) && conciseReason !== rawError
  const artifacts = failedNode?.artifacts ?? []
  const hasDiagnostics = Boolean(
    digest || hasMultiLineError || headlineWasTrimmed || artifacts.length > 0
  )

  return {
    nodeId,
    nodeLabel,
    conciseReason,
    rawError,
    digestMarkdown: digest,
    artifacts,
    hasDiagnostics,
  }
}
