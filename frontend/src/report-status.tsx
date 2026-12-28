import { StopJob } from './stop-job'
import { useEffect, useState } from 'react'
import { FileText, LoaderCircle, RefreshCw } from 'lucide-react'
import { api } from './api'
import { Button, Panel } from './components'
import { useWorkbench } from './context'
import type { Session, Workspace } from './types'

export function useReportPoll(session?: Session) {
  const { workspace, updateWorkspace } = useWorkbench()
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const id = workspace?.id
  const sid = session?.id
  const status = session?.status
  const reportError = session?.report_error
  useEffect(() => {
    setError('')
    if (!id || status !== 'awaiting_report' || reportError) return
    let ignore = false,
      fetching = false,
      attempts = 0
    const timer = window.setInterval(async () => {
      if (fetching) return
      if (++attempts > 240) {
        window.clearInterval(timer)
        setError('评审尚未返回。回答已保存，可以稍后刷新或重试评审。')
        return
      }
      fetching = true
      try {
        const next = await api<Workspace>(`/workspaces/${id}`)
        if (!ignore) {
          setError('')
          updateWorkspace(next)
        }
      } catch {
        if (!ignore) setError('暂时无法读取评审结果。回答已保存在本机，请检查后端服务。')
      } finally {
        fetching = false
      }
    }, 1500)
    return () => {
      ignore = true
      window.clearInterval(timer)
    }
    // updateWorkspace only writes the returned workspace; polling follows the stable identifiers.
  }, [id, sid, status, reportError, retry])
  return { error, restart: () => setRetry((value) => value + 1) }
}

export function ReportPending({
  session,
  error,
  onRetry,
}: {
  session: Session
  error: string
  onRetry: () => void
}) {
  const { workspace: w, busy, run, updateWorkspace } = useWorkbench()
  const message = session.report_error || error
  return (
    <Panel title={message ? '评审尚未完成' : '正在生成独立评审与逐题参考答案'}>
      <div className="agent-pending">
        <span className="stat-icon violet">
          {message ? <FileText size={24} /> : <LoaderCircle className="spin" size={24} />}
        </span>
        <h2>{message ? '回答已保存，可以重试评审。' : '依据完整问答，逐项核对评分证据。'}</h2>
        <p>
          {message ||
            '完成后会自动显示评分、优缺点、改进计划和逐题参考答案。按批生成参考答案可能需要几分钟，你可以离开页面，稍后回来查看。'}
        </p>
        {!message && w && <StopJob workspace={w.id} report={session.id} />}
        <Button
          variant="secondary"
          disabled={!!busy}
          onClick={() =>
            run(async () => {
              updateWorkspace(
                await api<Workspace>(`/workspaces/${w!.id}/sessions/${session.id}/finish`, 'POST'),
              )
              onRetry()
            }, '正在重新启动独立评审…')
          }
        >
          <RefreshCw size={16} />
          重试评审
        </Button>
      </div>
    </Panel>
  )
}
