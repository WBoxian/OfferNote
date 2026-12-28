// Job identifiers are random capabilities scoped to a workspace. Never send an answer over WS.
export type Job = { workspace: string; id: string; stream?: boolean }
const running = new Set<Job>()
const listeners = new Set<() => void>()
const sockets = new Map<string, WebSocket>()
const changed = () => listeners.forEach((fn) => fn())

export function subscribe(fn: () => void) {
  listeners.add(fn)
  return () => {
    listeners.delete(fn)
  }
}

export function currentJob(workspace: string, stream: boolean) {
  return [...running].find((j) => j.workspace === workspace && !!j.stream === stream)
}

export async function tracked<T>(
  path: string,
  method: string,
  send: (headers: Record<string, string>) => Promise<T>,
) {
  const match = /^\/workspaces\/([^/]+)\/(analyze|reviews|sessions|knowledge)(?:\/|$)/.exec(path)
  if (method !== 'POST' || !match) return send({})
  const job = { workspace: match[1], id: crypto.randomUUID(), stream: path.endsWith('/stream') }
  running.add(job)
  changed()
  try {
    return await send({ 'X-OfferNote-Job': job.id })
  } finally {
    running.delete(job)
    changed()
  }
}

export function bindSocket(workspace: string, socket: WebSocket) {
  sockets.set(workspace, socket)
  return () => {
    if (sockets.get(workspace) === socket) sockets.delete(workspace)
  }
}

function acknowledge(socket: WebSocket, id: string) {
  return new Promise<boolean | undefined>((resolve) => {
    const clear = (result?: boolean) => {
      window.clearTimeout(timer)
      socket.removeEventListener('message', reply)
      resolve(result)
    }
    function reply(event: MessageEvent) {
      try {
        const data = JSON.parse(event.data)
        if (data.type === 'cancelled' && data.id === id) clear(data.stopped)
      } catch {
        /* A missing acknowledgement falls back to HTTP. */
      }
    }
    const timer = window.setTimeout(() => clear(), 1000)
    socket.addEventListener('message', reply)
    try {
      socket.send(JSON.stringify({ type: 'cancel', id }))
    } catch {
      clear()
    }
  })
}

export async function stopJob({ workspace, id }: Job) {
  const socket = sockets.get(workspace)
  if (socket?.readyState === WebSocket.OPEN && (await acknowledge(socket, id))) return true
  const response = await fetch(`/api/workspaces/${workspace}/jobs/${id}/cancel`, {
    method: 'POST',
    signal: AbortSignal.timeout(5000),
  })
  return response.ok && (await response.json()).stopped === true
}
