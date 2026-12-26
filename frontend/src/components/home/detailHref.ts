import type { NavigateFn, RouteIntent } from '../../App'

/**
 * Navigate through a plain in-app href (the `detailHref` of a pending item, or a
 * pulse link). Mirrors what `buildUrl` / `parseLocation` in `App.tsx` accept for the
 * two spaces the home desk links to: `/runs` and `/settings`.
 */
export function navigateToHref(href: string, onNavigate: NavigateFn): void {
  const [path, query = ''] = href.split('?')
  const params = new URLSearchParams(query)
  if (path === '/runs') {
    const intent: RouteIntent = {}
    const tab = params.get('tab')
    if (tab === 'queue' || tab === 'pipeline') intent.runsTab = tab
    const status = params.get('status')
    if (status) intent.queueStatus = status
    const run = params.get('run')
    if (run) intent.runId = run
    onNavigate('runs', intent)
    return
  }
  if (path === '/settings') {
    const tab = params.get('tab')
    const intent: RouteIntent =
      tab === 'schedule' || tab === 'storage' || tab === 'connect' ? { settingsTab: tab } : {}
    onNavigate('settings', intent)
    return
  }
  onNavigate('home')
}
