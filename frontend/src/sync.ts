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
    function receive(event: MessageEvent) {
      if (active) void onRevision(id!, JSON.parse(event.data).revision)
    }
    const socket = new WebSocket(
      `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}${prefix}/sync`,
    )
    socket.onmessage = receive
    socket.onclose = () => {
      if (!active) return
      source = new EventSource(prefix + '/progress')
      source.onmessage = receive
    }
    return () => {
      active = false
      socket.close()
      source?.close()
    }
  }, [id])
}
