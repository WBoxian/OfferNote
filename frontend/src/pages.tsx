import { ModelConfigPanel } from './model-config'
import { AgentReview } from './agent-review'
import { useEffect, useState } from 'react'
import {
  Activity,
  CheckCircle2,
  Download,
  FileText,
  Play,
  RefreshCw,
  ShieldCheck,
  Sparkles,
} from 'lucide-react'
import { api, dateLabel } from './api'
import { Badge, Button, EmptyState, Notice, PageHeading, Panel, verdictLabels } from './components'
import { useWorkbench } from './context'
import type { RunEvent } from './types'

export function Review() {
  const { workspace, sessionId } = useWorkbench()
  const completed =
    workspace?.sessions
      .filter((s) => s.status !== 'active')
      .slice()
      .reverse() || []
  const selected = completed.find((s) => s.id === sessionId) || completed[0]
  return selected && selected.workflow_version !== 2 ? <LegacyReview /> : <AgentReview />
}

function LegacyReview() {
  const { workspace: w, sessionId, setSessionId, startInterview, busy, navigate } = useWorkbench()
  if (!w) return null
  const completed = w.sessions.filter((s) => s.status === 'completed').reverse()
  const s = completed.find((s) => s.id === sessionId) || completed[0]
  const r = s?.report
  return (
    <>
      <PageHeading title="面试复盘" description="只复盘已经回答的内容，不把未覆盖主题判定为薄弱。">
        {s && (
          <>
            <a
              className="button secondary"
              href={`/api/workspaces/${w.id}/sessions/${s.id}/export`}
            >
              <Download size={15} />
              导出复盘
            </a>
            <Button
              disabled={
                !!busy || !r?.weak_topics.length || !w.analysis || s.analysis_id !== w.analysis.id
              }
              onClick={() => startInterview('weak', 12, s.id)}
            >
              <RefreshCw size={15} />
              复练薄弱主题
            </Button>
          </>
        )}
      </PageHeading>
      {!r || !s ? (
        <Panel title="练习后的收获会留在这里">
          <EmptyState
            title="还没有已完成的面试"
            description="完成一轮面试，或在回答后提前结束，就能生成复盘。"
            action="去模拟面试"
            onAction={() => navigate('interview')}
          />
        </Panel>
      ) : (
        <>
          <div className="review-selector">
            <span className="field-label">查看复盘</span>
            <select
              aria-label="选择复盘记录"
              value={s.id}
              onChange={(e) => setSessionId(e.target.value)}
            >
              {completed.map((item) => (
                <option key={item.id} value={item.id}>
                  {dateLabel(item.created_at)} ·{' '}
                  {item.focus === 'weak' ? '专项复练' : '项目经历面试'} · {item.turns.length} 题
                </option>
              ))}
            </select>
            <Badge>{s.mode === 'demo' ? '演示模式' : '真实模型'}</Badge>
          </div>
          <div className="review-summary">
            {(['supported', 'partial', 'unverified'] as const).map((status) => (
              <div className={`review-stat ${status}`} key={status}>
                <span>{verdictLabels[status]}</span>
                <strong>
                  {r.groups[status].length}
                  <small>次回答</small>
                </strong>
                <p>{[...new Set(r.groups[status])].join('、') || '本轮暂无'}</p>
              </div>
            ))}
          </div>
          <Notice>
            {r.demo_notice} {r.scope}
          </Notice>
          <Panel title="下一步行动" description="将反馈落实到事实补充、知识学习和表达练习。">
            {r.actions.length ? (
              <div className="actions-list">
                {r.actions.map((action, i) => (
                  <div key={action}>
                    <span className="step-index">{i + 1}</span>
                    <p>{action}</p>
                  </div>
                ))}
              </div>
            ) : (
              <div className="inline-empty">
                <CheckCircle2 size={20} />
                <p>本轮已答问题暂无明确待补项，可换一个项目或场景继续练习。</p>
              </div>
            )}
          </Panel>
          <Panel
            title="逐题证据复盘"
            description={`已回答 ${r.answered} / 计划 ${r.planned} 题；次数包含追问，不是独立能力数量。`}
          >
            <div className="turns-list">
              {s.turns.map((turn, i) => (
                <details key={turn.request_id} className="turn-card" open={i === 0}>
                  <summary>
                    <span className="muted">{String(i + 1).padStart(2, '0')}</span>
                    <strong>{turn.question.topic}</strong>
                    <span className="turn-question-preview">{turn.question.text}</span>
                    <Badge status={turn.feedback!.verdict} />
                  </summary>
                  <div className="turn-body">
                    <h3>{turn.question.text}</h3>
                    <div className="row-between">
                      <span className="field-label">我的回答</span>
                      <span className="muted small">{dateLabel(turn.created_at)}</span>
                    </div>
                    <p className="preserve-lines">{turn.answer}</p>
                    <div className="turn-feedback-grid">
                      <div>
                        <h4>本题观察点</h4>
                        <ul>
                          {turn.question.criteria.map((t) => (
                            <li key={t}>{t}</li>
                          ))}
                        </ul>
                        <h4>回答证据</h4>
                        {turn.feedback!.answer_quotes.map((q) => (
                          <blockquote key={q}>{q}</blockquote>
                        ))}
                      </div>
                      <div>
                        <h4>需要补充</h4>
                        <ul>
                          {turn.feedback!.gaps.map((t) => (
                            <li key={t}>{t}</li>
                          ))}
                        </ul>
                        <h4>下一步</h4>
                        <p>{turn.feedback!.next_step}</p>
                      </div>
                    </div>
                  </div>
                </details>
              ))}
            </div>
          </Panel>
        </>
      )}
    </>
  )
}

export function ActivityPage() {
  const { workspace: w, run, busy } = useWorkbench()
  const [events, setEvents] = useState<RunEvent[]>([])
  const [error, setError] = useState('')
  useEffect(() => {
    let ignore = false
    if (w)
      api<RunEvent[]>(`/workspaces/${w.id}/events?model_only=true`)
        .then((data) => {
          if (!ignore) setEvents(data)
        })
        .catch((e) => {
          if (!ignore) setError(e.message)
        })
    return () => {
      ignore = true
    }
  }, [w?.id, w?.revision])
  if (!w) return null
  const priced = events.filter((e) => e.estimated_usd != null)
  const stage: Record<string, string> = {
    analysis: '经历与岗位证据分析',
    questions: '面试问题规划',
    feedback: '回答证据评估',
    interview: 'Agent 面试决策',
    turn_review: '单轮回答评审',
    transcript: '实战逐字稿复盘',
    judge: '独立模型评审',
    reference_answers: '复盘参考答案',
    demonstration_answer: '模型示范作答',
  }
  return (
    <>
      <PageHeading title="运行记录" description="按业务步骤汇总模型请求，保留未返回用量的记录。">
        <Button
          disabled={!!busy}
          variant="secondary"
          onClick={() =>
            run(
              async () =>
                setEvents(await api<RunEvent[]>(`/workspaces/${w.id}/events?model_only=true`)),
              '刷新运行记录…',
            )
          }
        >
          <RefreshCw size={15} />
          刷新记录
        </Button>
      </PageHeading>
      {error && <Notice>{error}</Notice>}
      <div className="usage-summary" aria-label="最近运行 Token 用量">
        <strong>
          {events.some((e) => e.tokens != null)
            ? `${events.reduce((sum, e) => sum + (e.tokens || 0), 0).toLocaleString()} Token`
            : events.length
              ? '用量未知'
              : '暂无已返回用量'}
        </strong>
        <span>
          统计最近 100 条记录，包含工具往返、格式修正与推理用量。缺失用量不估算。
          {priced.length > 0 && (
            <>
              <br />
              其中 {priced.length} 条可估价，按各自模型标准价合计约
              {' $' + priced.reduce((sum, e) => sum + (e.estimated_usd ?? 0), 0).toFixed(4)}
              ，以服务商账单为准。
            </>
          )}
        </span>
      </div>
      <Panel
        title="最近 100 条模型消耗记录"
        description="不展示只读工具、离线规则及未发出模型请求的检查。"
      >
        {!events.length ? (
          <EmptyState
            title="暂无模型消耗记录"
            description="使用真实模型分析、面试或复盘后，这里会显示消耗记录。"
          />
        ) : (
          <div className="events-table">
            <div className="events-head">
              <span>操作与模型</span>
              <span>总 Token</span>
              <span>耗时</span>
              <span>状态</span>
              <span>时间</span>
            </div>
            {events.map((e) => (
              <div className="event-row" key={e.id}>
                <div>
                  <strong>
                    {stage[e.stage] || e.stage}
                    {e.name ? ` · ${e.name}` : ''}
                  </strong>
                  <p>{e.model}</p>
                  <p className="token-usage">
                    {e.tokens == null
                      ? '用量未返回'
                      : `输入 ${e.input_tokens?.toLocaleString() ?? '—'} / 输出 ${e.output_tokens?.toLocaleString() ?? '—'}${e.usage_complete === false ? '（用量不完整）' : ''}`}
                  </p>
                  {!!e.repairs && <p className="muted small">请求修正 {e.repairs} 次</p>}
                  {!!e.validation_errors?.length && (
                    <p className="token-usage">
                      最近一次校验未通过 ·{' '}
                      {e.validation_errors
                        .map((issue) => (issue.path || 'JSON') + ' (' + issue.type + ')')
                        .join('、')}
                    </p>
                  )}
                  {e.model_requests != null && (
                    <p className="muted small">
                      请求 {e.model_requests} 次
                      {e.cached_input_tokens != null &&
                        ' · 缓存读取 ' + e.cached_input_tokens.toLocaleString()}
                      {!!e.cache_write_tokens &&
                        ' · 缓存写入 ' + e.cache_write_tokens.toLocaleString()}
                      {e.estimated_usd != null && ' · 约 $' + e.estimated_usd.toFixed(4)}
                    </p>
                  )}
                  {e.finish_reason === 'length' && (
                    <p className="token-error">输出达到 Token 上限</p>
                  )}
                </div>
                <span>{e.tokens == null ? '未知' : e.tokens.toLocaleString()}</span>
                <span>
                  {e.duration_ms < 1000
                    ? `${e.duration_ms} ms`
                    : `${(e.duration_ms / 1000).toFixed(1)} s`}
                </span>
                <Badge status={e.status === 'success' ? 'supported' : 'unverified'}>
                  {e.status === 'success' ? '已返回' : '失败'}
                </Badge>
                <span className="muted small">{dateLabel(e.created_at)}</span>
              </div>
            ))}
          </div>
        )}
      </Panel>
    </>
  )
}

export function SettingsPage({ onDelete }: { onDelete: () => void }) {
  const { workspace, settings, mode, setMode, refreshSettings, run, busy } = useWorkbench()
  return (
    <>
      <PageHeading
        title="模型与设置"
        description="离线练习使用本地规则。真实面试、模型示范和连接检测会产生 API 费用。"
      >
        <Button
          variant="secondary"
          disabled={!!busy}
          onClick={() => run(refreshSettings, '检查模型配置…')}
        >
          <RefreshCw size={15} />
          检查配置
        </Button>
      </PageHeading>
      <div className="settings-grid">
        <Panel
          title="运行模式"
          description="切换仅影响新分析、新面试；进行中的面试沿用创建时的模式。"
        >
          {!workspace?.demo_role && (
            <button
              className={`mode-card ${mode === 'demo' ? 'active' : ''}`}
              onClick={() => setMode('demo')}
            >
              <span className="mode-icon">
                <Play size={20} />
              </span>
              <div>
                <strong>演示模式</strong>
                <p>固定规则和演示反馈，无需 Key 或外部服务。</p>
              </div>
              {mode === 'demo' && <CheckCircle2 size={19} />}
            </button>
          )}
          <button
            disabled={!settings?.configured}
            className={`mode-card ${mode === 'live' ? 'active' : ''}`}
            onClick={() => setMode('live')}
          >
            <span className="mode-icon">
              <Sparkles size={20} />
            </span>
            <div>
              <strong>真实模型</strong>
              <p>
                {settings?.configured ? `当前模型：${settings.model}` : '请填写并保存模型配置。'}
              </p>
            </div>
            {mode === 'live' && <CheckCircle2 size={19} />}
          </button>
          <Notice>真实模型请求失败会明确报错，本次结果不会保存，也不会自动切回演示模式。</Notice>
        </Panel>
        <ModelConfigPanel />
      </div>
      <Panel title="数据与事实边界">
        <div className="privacy-grid">
          <div>
            <ShieldCheck size={20} />
            <h3>存储与恢复</h3>
            <p>
              材料与问答保存在 SQLite 和本地快照。启用 Redis 后还会同步至所配置的实例，快照最多保留
              24 小时。笔记仅保存在当前浏览器，不发送给模型。
            </p>
          </div>
          <div>
            <FileText size={20} />
            <h3>明确原文依据</h3>
            <p>程序逐字核对引文；实际能力和技术正确性仍需人工确认。</p>
          </div>
          <div>
            <Activity size={20} />
            <h3>真实模式的数据流</h3>
            <p>
              分析时发送简历与
              JD，面试时按工具读取冻结材料和历史，评审时发送完整问答与评分标准到所配模型服务。
            </p>
          </div>
        </div>
      </Panel>
      {workspace && (
        <div className="manage-workspace">
          <span>当前工作区 · {workspace.name}</span>
          <Button variant="danger" disabled={!!busy} onClick={onDelete}>
            删除当前工作区
          </Button>
        </div>
      )}
    </>
  )
}
