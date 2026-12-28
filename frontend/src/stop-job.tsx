import { useState, useSyncExternalStore } from 'react'
import { Square } from 'lucide-react'
import { currentJob, stopJob, subscribe, type Job } from './jobs'

function Stop({ job, label }: { job: Job; label: string }) {
  const [message, setMessage] = useState('')
  const [waiting, setWaiting] = useState(false)

  async function cancel() {
    setWaiting(true)
    setMessage('正在停止…')
    try {
      if (await stopJob(job)) {
        setMessage('已通知后端停止')
        return
      }
      setMessage('任务可能已完成，请核对记录。')
    } catch {
      setMessage('未确认停止，请重试。')
    }
    setWaiting(false)
  }

  return (
    <div className="stop-actions">
      <button type="button" disabled={waiting} onClick={cancel}>
        <Square size={12} fill="currentColor" />
        {label}
      </button>
      {message && <span role="status">{message}</span>}
    </div>
  )
}

export function StopJob({
  workspace,
  stream = false,
  report,
}: {
  workspace: string
  stream?: boolean
  report?: string
}) {
  const active = useSyncExternalStore(subscribe, () => currentJob(workspace, stream))
  const job = report ? { workspace, id: 'report-' + report } : active
  return job ? (
    <Stop key={job.id} job={job} label={report ? '停止评审' : stream ? '停止生成' : '停止'} />
  ) : null
}
