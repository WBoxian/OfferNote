import { bindSocket } from './jobs'
import { useEffect, useEffectEvent, type RefObject } from 'react'
import { api } from './api'
import type { Workspace } from './types'

export function useWorkspaceSync(
  workspace: Workspace | null,
  unsaved: RefObject<boolean>,
  busy: RefObject<boolean>,
  update: (next: Workspace) => void,
  warn: (message: string) => void,
) {
  const id = workspace?.id
  const onRevision = useEffectEvent(async (key: string, revision: number | null) => {
    if (!workspace || workspace.id !== key || busy.current) return
    if (revision === null) {
      warn('当前工作区已在其他窗口删除，请切换工作区。')
      return
    }
    if (revision <= workspace.revision) return
    if (unsaved.current) {
      warn('另一窗口更新了工作区。请先复制草稿，再刷新查看最新内容。')
      return
    }
    try {
      const next = await api<Workspace>(`/workspaces/${key}`)
      accept(key, next)
    } catch {
      warn('同步失败，已保留本页内容。')
    }
  })
  const accept = useEffectEvent((key: string, next: Workspace) => {
    if (
      !busy.current &&
      !unsaved.current &&
      workspace?.id === key &&
      next.revision > workspace.revision
    )
      update(next)
  })
  useEffect(() => {
    if (!id) return
    let active = true
    let source: EventSource | undefined
    const prefix = `/api/workspaces/${id}`
    let timer: number | undefined
    function poll() {
      if (!active || timer !== undefined) return
      source?.close()
      async function tick() {
        try {
          const data = await api<{ revision: number | null }>(`/workspaces/${id}/revision`)
          if (active) await onRevision(id!, data.revision)
        } catch {
          /* Local connection health is shown in the header. */
        }
        if (active) timer = window.setTimeout(tick, 5000)
      }
      timer = window.setTimeout(tick, 200)
    }
    function receive(event: MessageEvent) {
      if (!active) return
      try {
        const data = JSON.parse(event.data)
        if (data.revision === null || Number.isInteger(data.revision))
          void onRevision(id!, data.revision)
      } catch {
        /* Ignore unknown events. */
      }
    }
    function fallback() {
      if (!active || source) return
      try {
        source = new EventSource(prefix + '/progress')
        source.onmessage = receive
        source.onerror = poll
      } catch {
        poll()
      }
    }
    let socket: WebSocket | undefined
    let release: (() => void) | undefined
    try {
      socket = new WebSocket(
        `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}${prefix}/sync`,
      )
      release = bindSocket(id, socket)
      socket.onmessage = receive
      socket.onclose = fallback
    } catch {
      fallback()
    }
    return () => {
      active = false
      release?.()
      socket?.close()
      source?.close()
      window.clearTimeout(timer)
    }
  }, [id])
}
