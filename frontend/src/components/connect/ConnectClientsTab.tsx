import React, { useState } from 'react'
import { CodeBlock, CopyButton } from '../CodeBlock'
import { SegmentedControl, tabId, tabPanelId } from '../PageLayout'
import type { ConnectPayload } from '../../types'

interface Props {
  connectData: ConnectPayload | null
}

const CONNECT_CLIENT_TABS_ID = 'connect-client-tabs'

/** Tab 3 of SettingsPage: AI client connection snippets and MCP capability list. */
export const ConnectClientsTab: React.FC<Props> = ({ connectData }) => {
  const [selectedClient, setSelectedClient] = useState('codex')
  const clientObj =
    connectData?.guides.clients.find((c) => c.id === selectedClient) ||
    connectData?.guides.clients[0]
  const mcpTools = connectData?.mcp_tools || []

  return (
    <div key="tab-connect" className="animate-tab-enter space-y-5">
      {!connectData ? (
        <div className="space-y-4" aria-busy="true">
          <div className="wb-list p-4">
            <div className="skeleton-block h-10 w-full" />
          </div>
          <div className="card p-5 space-y-3">
            <div className="skeleton-block h-5 w-40" />
            <div className="skeleton-block h-28 w-full" />
          </div>
        </div>
      ) : (
        <>
          {/* Local MCP Endpoints */}
          <section className="space-y-2">
            <h2 className="text-[13px] font-semibold text-ink-2">本地接入端点（MCP）</h2>
            <div className="wb-list divide-y divide-line-soft">
              <div className="px-4 py-3 flex flex-wrap items-center justify-between gap-3">
                <div className="min-w-0">
                  <div className="text-[11.5px] text-ink-4">Streamable HTTP</div>
                  <code className="mono block truncate text-[13px] font-medium text-ink mt-0.5">
                    {connectData.guides.endpoints.mcp_http_url}
                  </code>
                </div>
                <CopyButton text={connectData.guides.endpoints.mcp_http_url} label="复制地址" />
              </div>
              {connectData.guides.endpoints.mcp_stdio_cmd && (
                <div className="px-4 py-3 flex flex-wrap items-center justify-between gap-3">
                  <div className="min-w-0">
                    <div className="text-[11.5px] text-ink-4">Stdio CLI</div>
                    <code className="mono block truncate text-[13px] font-medium text-ink mt-0.5">
                      {connectData.guides.endpoints.mcp_stdio_cmd}
                    </code>
                  </div>
                  <CopyButton text={connectData.guides.endpoints.mcp_stdio_cmd} label="复制命令" />
                </div>
              )}
            </div>
          </section>

          {/* Client Selector & Config Snippets */}
          <section className="space-y-3.5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="text-[14.5px] font-semibold text-ink">按客户端接入</h2>
              <SegmentedControl
                ariaLabel="选择 AI 客户端"
                idBase={CONNECT_CLIENT_TABS_ID}
                items={connectData.guides.clients.map((c) => ({ key: c.id, label: c.name }))}
                active={clientObj?.id || selectedClient}
                onChange={setSelectedClient}
              />
            </div>

            {clientObj && (
              <div
                key={clientObj.id}
                role="tabpanel"
                id={tabPanelId(CONNECT_CLIENT_TABS_ID, clientObj.id)}
                aria-labelledby={tabId(CONNECT_CLIENT_TABS_ID, clientObj.id)}
                className="animate-tab-enter space-y-3"
              >
                <div className="flex flex-wrap items-baseline justify-between gap-2 pt-1">
                  <h3 className="text-[14px] font-semibold text-ink">{clientObj.name} 配置方法</h3>
                  <span className="wb-meta text-accent-ink font-medium">
                    {clientObj.loop_guarantee}
                  </span>
                </div>
                <p className="text-[13px] text-ink-3 leading-relaxed">{clientObj.notes}</p>
                <div className="grid grid-cols-1 xl:grid-cols-2 gap-4 items-start">
                  <div className="min-w-0">
                    <CodeBlock
                      title={`第 1 步 · ${clientObj.mcp_label}`}
                      code={clientObj.mcp_config}
                    />
                  </div>
                  <div className="min-w-0">
                    <CodeBlock
                      title={`第 2 步 · ${clientObj.hook_label}`}
                      code={clientObj.hook_config}
                    />
                  </div>
                </div>
              </div>
            )}
          </section>

          {/* MCP Capabilities List */}
          {mcpTools.length > 0 && (
            <section className="space-y-2.5">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h3 className="text-[14.5px] font-semibold text-ink">
                  连上后，AI 工具会获得这 {mcpTools.length} 个能力
                </h3>
                <span className="wb-meta">标准 MCP Tools</span>
              </div>
              <div className="wb-list divide-y divide-line-soft">
                {mcpTools.map((tool, idx) => (
                  <div key={tool.name} className="px-4 py-3 space-y-1">
                    <div className="flex flex-wrap items-baseline justify-between gap-2">
                      <div className="flex flex-wrap items-baseline gap-2 min-w-0">
                        <span className="num text-[11px] font-semibold text-ink-4">
                          {String(idx + 1).padStart(2, '0')}
                        </span>
                        <span className="text-[13.5px] font-semibold text-ink">
                          {tool.title_zh}
                        </span>
                        <code className="mono text-[12px] text-accent">{tool.name}</code>
                      </div>
                      {tool.phase && (
                        <span className="text-[11.5px] text-ink-4 shrink-0">{tool.phase}</span>
                      )}
                    </div>
                    <p className="pl-6 text-[12.5px] leading-relaxed text-ink-3">
                      {tool.description_zh || tool.description}
                    </p>
                  </div>
                ))}
              </div>
            </section>
          )}
        </>
      )}
    </div>
  )
}
