import { StopJob } from './stop-job'
import { useEffect, useRef, useState } from 'react'
import { ArrowRight, LoaderCircle, Play, ShieldCheck, Bookmark, X } from 'lucide-react'
import { api, dateLabel, streamDemonstrationAnswer } from './api'
import { Badge, Button, EmptyState, Notice, PageHeading, Panel } from './components'
import { useWorkbench } from './context'
import type { Workspace } from './types'
import { ReportPending, useReportPoll } from './report-status'
import { PreparationActions } from './overview'
import { Transcript } from './agent-review'

type DemonstrationDraft = { question_id: string; answer: string }
interface StreamingDraft {
  promise: Promise<DemonstrationDraft>
  text: string
  listeners: Set<(text: string) => void>
}
const demonstrationRequests = new Map<string, StreamingDraft>()

function demonstrationDraft(
  workspace: string,
  session: string,
  question: string,
  onText: (text: string) => void,
) {
  const path = `/workspaces/${workspace}/sessions/${session}/demonstration-answer/stream`
  const key = `${path}/${question}`
  let pending = demonstrationRequests.get(key)
  if (!pending) {
    const entry: StreamingDraft = {
      text: '',
      listeners: new Set(),
      promise: streamDemonstrationAnswer(path, question, (text) => {
        entry.text = text
        entry.listeners.forEach((listener) => listener(text))
      }).finally(() => demonstrationRequests.delete(key)),
    }
    pending = entry
    demonstrationRequests.set(key, pending)
  }
  pending.listeners.add(onText)
  if (pending.text) onText(pending.text)
  return { promise: pending.promise, unsubscribe: () => pending.listeners.delete(onText) }
}

export function AgentInterview() {
  const {
    workspace: w,
    busy,
    run,
    updateWorkspace,
    startInterview,
    sessionId,
    setSessionId,
    navigate,
    setUnsaved,
  } = useWorkbench()
  const [answer, setAnswer] = useState('')
  const [selection, setSelection] = useState('')
  const [marked, setMarked] = useState('')
  const [count, setCount] = useState(w?.demo_role === 'development' ? 4 : 12)
  const [generating, setGenerating] = useState(false)
  const [generationError, setGenerationError] = useState('')
  const [generationRetry, setGenerationRetry] = useState(0)
  const attemptedQuestion = useRef('')
  const readyQuestion = useRef('')
  const editor = useRef<HTMLTextAreaElement>(null)
  const followOutput = useRef(true)
  const [maxTopic, setMaxTopic] = useState(6)
  const request = useRef({ question: '', answer: '', marked: '', id: '' })
  const s =
    w?.sessions.find((x) => x.id === sessionId) ||
    w?.sessions
      .slice()
      .reverse()
      .find((x) => x.status === 'active' && x.workflow_version === 2)
  const question = s?.questions[s.turns.length]
  const isDemonstration =
    !!s &&
    (s.demonstration ||
      (w?.demo_role === 'development' &&
        s.mode === 'live' &&
        s.workflow_version === 2 &&
        s.status === 'active'))
  const poll = useReportPoll(s)
  useEffect(() => {
    setAnswer('')
    setMarked('')
    setSelection('')
    readyQuestion.current = ''
    followOutput.current = true
    setGenerationError('')
    setGenerating(false)
  }, [s?.id, question?.id])
  useEffect(() => {
    if (!isDemonstration || !w || !s || !question || busy) return
    const key = `${w.id}/${s.id}/${question.id}/${generationRetry}`
    if (attemptedQuestion.current === key) return
    attemptedQuestion.current = key
    let ignore = false
    setGenerating(true)
    setGenerationError('')
    setAnswer('')
    readyQuestion.current = ''
    const stream = demonstrationDraft(w.id, s.id, question.id, (text) => {
      if (!ignore) setAnswer(text)
    })
    stream.promise
      .then((draft) => {
        if (!ignore && draft.question_id === question.id) {
          readyQuestion.current = question.id
          setAnswer(draft.answer)
        }
      })
      .catch((error) => {
        if (!ignore)
          setGenerationError(error instanceof Error ? error.message : '示范回答生成失败，请重试。')
      })
      .finally(() => {
        if (!ignore) setGenerating(false)
      })
    return () => {
      ignore = true
      stream.unsubscribe()
      if (attemptedQuestion.current === key) attemptedQuestion.current = ''
    }
  }, [w?.id, s?.id, question?.id, isDemonstration, busy, generationRetry])
  useEffect(() => {
    setUnsaved(!!answer.trim() && !isDemonstration)
    return () => setUnsaved(false)
  }, [answer, isDemonstration, setUnsaved])
  useEffect(() => {
    if (generating && followOutput.current && editor.current)
      editor.current.scrollTop = editor.current.scrollHeight
  }, [answer, generating])
  if (!w) return null
  const leaveDraft = () =>
    isDemonstration || !answer.trim() || window.confirm('回答尚未提交，确定放弃这段草稿？')
  async function submit() {
    if (
      !s ||
      !question ||
      generating ||
      generationError ||
      (isDemonstration && readyQuestion.current !== question.id)
    )
      return
    if (
      request.current.question !== question.id ||
      request.current.answer !== answer ||
      request.current.marked !== marked
    )
      request.current = {
        question: question.id,
        answer,
        marked,
        id: crypto.randomUUID(),
      }
    await run(async () => {
      updateWorkspace(
        await api<Workspace>(`/workspaces/${w!.id}/sessions/${s.id}/answers`, 'POST', {
          answer,
          retained_quote: marked,
          question_id: question.id,
          request_id: request.current.id,
          expected_revision: w!.revision,
        }),
      )
      setAnswer('')
      setUnsaved(false)
    }, '面试官正在核对证据并决定下一问…')
  }
  return (
    <>
      <PageHeading
        title="模拟面试"
        description={s?.status === 'active' ? w.role : '选择整场轮数和单个主题的追问上限。'}
      >
        {w.sessions.length > 0 && (
          <>
            <select
              className="compact-select"
              aria-label="选择面试记录"
              value={s?.id || ''}
              onChange={(e) => {
                if (leaveDraft()) {
                  setAnswer('')
                  setUnsaved(false)
                  setSessionId(e.target.value)
                } else e.target.value = s?.id || ''
              }}
            >
              <option value="">选择面试记录</option>
              {w.sessions
                .slice()
                .reverse()
                .map((x) => (
                  <option key={x.id} value={x.id}>
                    {dateLabel(x.created_at)} ·{' '}
                    {x.status === 'active'
                      ? '进行中'
                      : x.status === 'awaiting_report'
                        ? '评审中'
                        : '已完成'}
                    {x.workflow_version !== 2 ? ' · 旧版' : ''}
                  </option>
                ))}
            </select>
            <Button
              variant="secondary"
              disabled={!!busy || !w.analysis}
              onClick={() => {
                if (leaveDraft()) startInterview('all', count, undefined, maxTopic)
              }}
            >
              <Play size={15} />
              新一轮面试
            </Button>
          </>
        )}
      </PageHeading>
      {isDemonstration && (
        <Notice>
          这是一场模型示范面试，不评价你的能力。进入每题后自动生成示范回答，阅读后点击提交；问题、回答和复盘均来自真实模型调用，不保证固定分数。
        </Notice>
      )}
      {!s && w.demo_role ? (
        <section className="interview-start">
          <h2>{w.role}</h2>
          <p>离线练习使用固定规则。真实示范由模型生成问题、示范回答和评审，会产生 API 费用。</p>
          <div className="folio-actions">
            <PreparationActions item={w} />
          </div>
        </section>
      ) : !s ? (
        <section className="interview-start">
          <h2>{w.role}</h2>
          <p>每轮围绕一个问题作答，面试结束后可以逐题复盘。</p>
          <div className="interview-options">
            <label>
              整场题目预算
              <select
                aria-label="面试题目数量"
                value={count}
                onChange={(e) => setCount(Number(e.target.value))}
              >
                {[4, 8, 12, 18, 24].map((n) => (
                  <option key={n} value={n}>
                    {n} 轮（含追问）
                  </option>
                ))}
              </select>
            </label>
            <label>
              单主题上限
              <select
                aria-label="单主题追问上限"
                value={maxTopic}
                onChange={(e) => setMaxTopic(Number(e.target.value))}
              >
                {[3, 4, 6, 8].map((n) => (
                  <option key={n} value={n}>
                    {n} 轮
                  </option>
                ))}
              </select>
            </label>
          </div>
          <Button
            disabled={!!busy || !w.analysis}
            onClick={() => startInterview('all', count, undefined, maxTopic)}
          >
            <Play size={16} />
            开始本轮面试
          </Button>
          {!w.analysis && (
            <button className="text-button" onClick={() => navigate('materials')}>
              先保存并分析材料 <ArrowRight />
            </button>
          )}
        </section>
      ) : s.status === 'awaiting_report' ? (
        <ReportPending session={s} error={poll.error} onRetry={poll.restart} />
      ) : s.status === 'completed' ? (
        <Panel title="这一轮面试已结束">
          <EmptyState
            title="把问答变成有依据的复盘"
            description="查看维度评分、优缺点和改进计划，或选择需要复练的主题。"
            action="查看本轮复盘"
            onAction={() => {
              setSessionId(s.id)
              navigate('review')
            }}
          />
        </Panel>
      ) : s.workflow_version !== 2 ? (
        <Panel title="旧版面试记录已保留">
          <Notice>旧版面试沿用原始数据，不转换或覆盖历史问题。请结束后新建 Agent 面试。</Notice>
          <Button
            disabled={!!busy || !s.turns.length}
            onClick={() =>
              run(
                async () =>
                  updateWorkspace(
                    await api<Workspace>(`/workspaces/${w.id}/sessions/${s.id}/finish`, 'POST'),
                  ),
                '正在保存旧版复盘…',
              )
            }
          >
            结束旧版面试
          </Button>
        </Panel>
      ) : (
        <>
          <div className="interview-progress">
            <span>
              第 {s.turns.length + 1} 轮 · 整场上限 {s.budget?.total_turns} 轮
            </span>
            <div>
              <span
                style={{
                  width: `${(s.turns.length / (s.budget?.total_turns || 12)) * 100}%`,
                }}
              />
            </div>
            <Badge>{s.mode === 'demo' ? '离线演示' : '真实 Agent'}</Badge>
          </div>
          <div className="interview-grid">
            <Panel
              title={
                question?.follow_up_depth
                  ? `当前主题 · 深挖第 ${question.follow_up_depth + 1} 轮`
                  : '进入一个新的主题'
              }
              action={<span className="topic-label">{question?.topic}</span>}
            >
              <h2 className="question-text">{question?.text}</h2>
              <div className="answer-label">
                <label className="field-label" htmlFor="answer">
                  {isDemonstration ? '示范候选人的回答' : '你的回答'}
                </label>
                {!isDemonstration && (
                  <button
                    className="text-button"
                    disabled={!!busy || !selection || selection.length > 320}
                    title="压缩本主题的历史回答时保留这段原话"
                    onClick={() => {
                      setMarked(selection)
                      setSelection('')
                    }}
                  >
                    <Bookmark aria-hidden="true" size={15} />
                    {selection.length > 320
                      ? '请选择 320 字以内'
                      : !selection
                        ? '选中文字可保留原话'
                        : marked
                          ? '替换保留的原话'
                          : '保留选中原话'}
                  </button>
                )}
              </div>
              <textarea
                id="answer"
                ref={editor}
                onScroll={(event) => {
                  const element = event.currentTarget
                  followOutput.current =
                    element.scrollHeight - element.scrollTop - element.clientHeight < 48
                }}
                className="answer-editor"
                maxLength={6000}
                value={answer}
                readOnly={isDemonstration}
                onSelect={({ currentTarget: field }) =>
                  setSelection(field.value.slice(field.selectionStart, field.selectionEnd).trim())
                }
                onChange={({ target }) => {
                  setAnswer(target.value)
                  setSelection('')
                  if (marked && !target.value.includes(marked)) setMarked('')
                }}
                disabled={!!busy}
                placeholder={
                  isDemonstration
                    ? '模型正在自动生成示范回答…'
                    : '请基于真实经历作答。不清楚的部分可以直接说明。'
                }
              />
              {marked && (
                <div className="answer-mark" role="status">
                  <p>
                    <b>本主题保留原话</b> {marked}
                  </p>
                  <button
                    className="text-button"
                    disabled={!!busy}
                    aria-label="取消保留原话"
                    onClick={() => setMarked('')}
                  >
                    <X aria-hidden="true" size={16} />
                  </button>
                </div>
              )}
              {generationError && (
                <div role="alert">
                  <Notice>{generationError}</Notice>
                </div>
              )}
              <div className="answer-toolbar">
                <span className="muted small">{answer.length} / 6,000 字符</span>
                {generating && <StopJob workspace={w.id} stream />}
                {generating && (
                  <span role="status">
                    <LoaderCircle className="spin" size={16} />
                    {answer ? '正在流式输出…' : '等待模型首段输出…'}
                  </span>
                )}
                {generationError && (
                  <Button
                    variant="secondary"
                    disabled={!!busy || generating}
                    onClick={() => setGenerationRetry((value) => value + 1)}
                  >
                    重试生成示范回答
                  </Button>
                )}
                <Button
                  disabled={
                    !!busy ||
                    generating ||
                    !!generationError ||
                    !answer.trim() ||
                    (isDemonstration && readyQuestion.current !== question?.id)
                  }
                  onClick={submit}
                >
                  {isDemonstration ? '提交并查看追问' : '提交回答'}
                  <ArrowRight size={16} />
                </Button>
              </div>
              <button
                className="finish-button"
                disabled={!!busy || !s.turns.length}
                onClick={() => {
                  if (!leaveDraft()) return
                  run(async () => {
                    updateWorkspace(
                      await api<Workspace>(`/workspaces/${w.id}/sessions/${s.id}/finish`, 'POST'),
                    )
                    setAnswer('')
                    setUnsaved(false)
                    navigate('review')
                  }, '正在保存面试并启动独立评审…')
                }}
              >
                提前结束并复盘
              </button>
            </Panel>
            <Panel title="本场主题" description="达到证据目标、能力边界或轮次上限后切换。">
              <div className="agent-topic-list">
                {s.topics?.map((t) => (
                  <div key={t.id} className={`agent-topic ${t.status}`}>
                    <span>{t.status === 'closed' ? '✓' : t.status === 'active' ? '•' : '○'}</span>
                    <div>
                      <strong>{t.title}</strong>
                      <small>
                        {t.status === 'closed'
                          ? '已结束'
                          : t.status === 'active'
                            ? '正在深入'
                            : '待覆盖'}
                      </small>
                    </div>
                  </div>
                ))}
              </div>
              <div className="agent-side-note">
                <ShieldCheck size={18} />
                <p>面试过程中保留原始问答，评分和具体改进建议在结束后展示。</p>
              </div>
              {s.mode === 'demo' && (
                <Notice>
                  演示使用固定追问规则，用于体验流程，不代表真实 Agent 决策或能力评估。
                </Notice>
              )}
            </Panel>
          </div>
          {!!s.turns.length && (
            <Panel title="本场已提交的回答">
              <Transcript session={s} />
            </Panel>
          )}
        </>
      )}
    </>
  )
}
