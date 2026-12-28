import { useState } from 'react'
import { ArrowRight, ArrowUpRight, Play } from 'lucide-react'
import { api, dateLabel } from './api'
import { Button } from './components'
import { useWorkbench } from './context'
import { Notebook } from './notes'
import type { Session, Workspace } from './types'

export function PreparationActions({ item: w }: { item: Workspace }) {
  const { settings, busy, navigate, startInterview, setSessionId, run, updateWorkspace, setMode } =
    useWorkbench()
  const current = [...w.sessions].reverse().find((s) => s.status === 'active')
  function open(session: Session) {
    setSessionId(session.id)
    navigate('interview')
  }
  if (!w.demo_role) {
    const ready = !!w.analysis
    return (
      <>
        <Button
          disabled={!!busy}
          onClick={() => {
            if (current) open(current)
            else if (ready) {
              setSessionId('')
              navigate('interview')
            } else navigate('materials')
          }}
        >
          {ready || current ? <Play /> : <ArrowRight />}
          {current ? '继续面试' : ready ? '开始模拟面试' : '准备材料'}
        </Button>
        <Button variant="secondary" onClick={() => navigate(ready ? 'library' : 'settings')}>
          {ready ? '浏览题库' : '模型与设置'}
          <ArrowRight />
        </Button>
      </>
    )
  }
  const guided = [...w.sessions].reverse().find((s) => s.demonstration && s.status !== 'completed')
  return (
    <>
      <Button
        disabled={!!busy}
        onClick={() =>
          run(async () => {
            const item = await api<Workspace>('/practice', 'POST')
            setMode('demo')
            updateWorkspace(item)
            setSessionId('')
            navigate('interview')
          }, '正在准备离线练习…')
        }
      >
        <Play />
        离线练习
      </Button>
      <Button
        variant="secondary"
        disabled={!!busy}
        onClick={() => {
          if (!settings?.configured) navigate('settings')
          else if (guided) open(guided)
          else startInterview('all', 4, undefined, 3, true)
        }}
      >
        {!settings?.configured ? '配置真实模型' : guided ? '继续真实示范' : '开始真实示范（4轮）'}
        <ArrowRight />
      </Button>
    </>
  )
}

function Documents({ item: w }: { item: Workspace }) {
  const [field, setField] = useState<'resume' | 'job'>('resume')
  const { navigate } = useWorkbench()
  const isResume = field === 'resume'
  const lines = w[field]
    .trim()
    .split(/\r?\n/)
    .filter((line) => line.trim())
  const example =
    w.demo_role && isResume && lines[0]?.startsWith('演示候选人') && lines[2]?.startsWith('项目：')
  const heading = example ? lines[2].slice(3) : lines[0]
  const excerpt = example ? lines.slice(3, 6) : lines.slice(1)
  return (
    <section className="reader">
      <div className="chapter-title">
        <h2>准备材料</h2>
        <button className="text-button" onClick={() => navigate('materials')}>
          编辑材料 <ArrowUpRight />
        </button>
      </div>
      <div className="document-tabs" role="group" aria-label="材料预览">
        <button aria-pressed={isResume} onClick={() => setField('resume')}>
          项目简历
        </button>
        <button aria-pressed={!isResume} onClick={() => setField('job')}>
          岗位要求
        </button>
      </div>
      {heading ? (
        <article className="manuscript" key={field}>
          <h3>{heading}</h3>
          {excerpt.map((line, i) => (
            <p key={i}>{line}</p>
          ))}
          {example && (
            <details>
              <summary>阅读完整示例</summary>
              <p className="preserve-lines">{w.resume}</p>
            </details>
          )}
        </article>
      ) : (
        <button className="empty-document" onClick={() => navigate('materials')}>
          {isResume ? '导入简历或粘贴项目经历' : '粘贴目标岗位的任职要求'}
          <ArrowRight />
        </button>
      )}
    </section>
  )
}

function RecentReviews({ sessions }: { sessions: Session[] }) {
  const { navigate, setSessionId } = useWorkbench()
  const reviews = sessions
    .filter((s) => s.status !== 'active')
    .slice(-3)
    .reverse()
  function view(id = '') {
    setSessionId(id)
    navigate('review')
  }
  return (
    <section className="recent-reviews">
      <div className="chapter-title">
        <h2>最近复盘</h2>
        <button className="text-button" onClick={() => view()}>
          查看全部 <ArrowUpRight />
        </button>
      </div>
      {reviews.length === 0 ? (
        <p>完成面试后，在这里回看回答与反馈。</p>
      ) : (
        reviews.map((s) => (
          <button key={s.id} className="review-link" onClick={() => view(s.id)}>
            <span>
              <strong>
                {s.focus === 'weak' ? '弱项复练' : s.turns[0]?.question.topic || '项目面试'}
              </strong>
              <small>
                {dateLabel(s.created_at)} · {s.turns.length} 轮 ·{' '}
                {s.status === 'awaiting_report'
                  ? '评审中'
                  : s.mode === 'demo'
                    ? '离线练习'
                    : '已复盘'}
              </small>
            </span>
            <ArrowUpRight />
          </button>
        ))
      )}
    </section>
  )
}

export function Overview() {
  const { workspace: w, settings } = useWorkbench()
  if (!w) return null
  const help = w.demo_role
    ? settings?.configured
      ? '用虚构材料体验面试。真实示范会调用已配置的模型并产生费用。'
      : '用示例简历体验项目追问，或新建目标，换成自己的材料。'
    : !w.analysis
      ? '整理简历和岗位要求，分析哪些项目细节值得追问。'
      : `${w.analysis.requirements.length} 条岗位要求，${w.analysis.requirements.filter((r) => r.evidence_verified).length} 条可在材料中核对。已完成 ${w.sessions.filter((s) => s.status === 'completed').length} 场面试。`
  return (
    <>
      <section className="folio-header">
        <h1>{w.role}</h1>
        <p>{help}</p>
        <img alt="" src="/notebook.webp" width="1920" height="813" />
        <div className="folio-actions">
          <PreparationActions item={w} />
        </div>
      </section>
      <div className="folio-columns">
        <Documents item={w} />
        <div className="margin-notes">
          <Notebook workspace={w.id} />
          <RecentReviews sessions={w.sessions} />
        </div>
      </div>
    </>
  )
}
