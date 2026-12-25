import { Download, RefreshCw, ShieldCheck, Target } from 'lucide-react'
import { api, dateLabel } from './api'
import { Badge, Button, EmptyState, Notice, PageHeading, Panel } from './components'
import { useWorkbench } from './context'
import type { EvidenceRef, Session, Workspace } from './types'
import { ReportPending, useReportPoll } from './report-status'

const closureLabels: Record<string, string> = {
  sufficient: '证据已足够',
  knowledge_boundary: '已触及能力边界',
  no_progress: '继续追问信息增益有限',
  budget: '达到本场预算',
  user_finish: '用户提前结束',
}

function Evidence({ references, session }: { references: EvidenceRef[]; session: Session }) {
  return (
    <div className="agent-evidence">
      {references.map((ref, i) => {
        const index = session.turns.findIndex((t) => t.id === ref.turn_id)
        return (
          <blockquote key={`${ref.turn_id}-${i}`}>
            <a
              href={`#turn-${ref.turn_id}`}
              onClick={() =>
                document.getElementById(`turn-${ref.turn_id}`)?.setAttribute('open', '')
              }
            >
              第 {index + 1} 题原文
            </a>
            <p>{ref.quote}</p>
          </blockquote>
        )
      })}
    </div>
  )
}

export function Transcript({ session }: { session: Session }) {
  const { workspace: w, busy, run, updateWorkspace } = useWorkbench()
  function vote(qid: string, value: 'keep' | 'dismiss') {
    if (!w) return
    run(
      async () =>
        updateWorkspace(
          await api<Workspace>(
            `/workspaces/${w.id}/sessions/${session.id}/feedback/${qid}`,
            'PUT',
            {
              value: session.feedback?.[qid] === value ? 'clear' : value,
              expected_revision: w.revision,
            },
          ),
        ),
      '正在保存追问反馈…',
    )
  }
  return (
    <div className="turns-list">
      {session.turns.map((turn, i) => (
        <details
          id={`turn-${turn.id || turn.request_id}`}
          key={turn.request_id}
          className="turn-card"
        >
          <summary>
            <span className="muted">{String(i + 1).padStart(2, '0')}</span>
            <strong>{turn.question.topic}</strong>
            <span className="turn-question-preview">{turn.question.text}</span>
          </summary>
          <div className="turn-body">
            <h3>{turn.question.text}</h3>
            {session.demonstration && (
              <Badge>
                {turn.answer_source === 'model_demonstration'
                  ? '模型示范回答'
                  : turn.answer_source === 'edited_demonstration'
                    ? '编辑后的示范回答'
                    : '用户提交的回答'}
              </Badge>
            )}
            <p className="preserve-lines">{turn.answer}</p>
            {session.status === 'completed' &&
              turn.id &&
              session.assessments?.[turn.id]?.status === 'verified' && (
                <div className="turn-evidence">
                  <strong>单轮评审 · {session.assessments[turn.id].score ?? '待核对'} / 4</strong>
                  <p>
                    「{session.assessments[turn.id].quote}」{session.assessments[turn.id].reason}
                  </p>
                  <p>{session.assessments[turn.id].next_practice}</p>
                </div>
              )}
            {session.status === 'completed' &&
              !session.demonstration &&
              turn.question.follow_up_depth > 0 && (
                <div className="practice-actions">
                  <span className="muted small">下次遇到相似回答时</span>
                  <div className="segments">
                    <button
                      disabled={!!busy}
                      aria-pressed={session.feedback?.[turn.question.id] === 'keep'}
                      onClick={() => vote(turn.question.id, 'keep')}
                    >
                      允许复用
                    </button>
                    <button
                      disabled={!!busy}
                      aria-pressed={session.feedback?.[turn.question.id] === 'dismiss'}
                      onClick={() => vote(turn.question.id, 'dismiss')}
                    >
                      不复用此题
                    </button>
                  </div>
                </div>
              )}
            {session.report?.reference_answers
              ?.filter((a) => a.turn_id === turn.id)
              .map((a) => (
                <section className="reference-answer" key={a.turn_id}>
                  <h3>模型参考答案</h3>
                  <p className="muted small">
                    学习示范，技术结论需核对；个人贡献和项目数字请结合真实经历补充。
                  </p>
                  <p className="preserve-lines">{a.answer}</p>
                  <strong>回答要点</strong>
                  <ul>
                    {a.key_points.map((point, index) => (
                      <li key={index}>{point}</li>
                    ))}
                  </ul>
                  {!!a.pitfalls.length && (
                    <>
                      <strong>常见误区</strong>
                      <ul>
                        {a.pitfalls.map((point, index) => (
                          <li key={index}>{point}</li>
                        ))}
                      </ul>
                    </>
                  )}
                </section>
              ))}
            <span className="muted small">{dateLabel(turn.created_at)}</span>
          </div>
        </details>
      ))}
    </div>
  )
}

export function AgentReview() {
  const {
    workspace: w,
    sessionId,
    setSessionId,
    startInterview,
    busy,
    navigate,
    run,
    updateWorkspace,
  } = useWorkbench()
  const available =
    w?.sessions
      .filter((s) => s.status !== 'active')
      .slice()
      .reverse() || []
  const s = available.find((s) => s.id === sessionId) || available[0]
  const poll = useReportPoll(s)
  if (!w) return null
  const r = s?.report
  return (
    <>
      <PageHeading
        eyebrow="EVIDENCE. REFLECTION. NEXT STEP."
        title="让每一分，都有回答作依据。"
        description="独立评审依据实际问答评分。未覆盖项保留为未评估，优缺点与建议关联原文。"
      >
        {s?.status === 'completed' && r && (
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
                !!busy || !r.weak_topics.length || !w.analysis || s.analysis_id !== w.analysis.id
              }
              onClick={() => startInterview('weak', 12, s.id)}
            >
              <RefreshCw size={15} />
              {s.mode === 'demo' ? '体验主题复练' : '复练待提升主题'}
            </Button>
          </>
        )}
      </PageHeading>
      {!!available.length && (
        <div className="review-selector">
          <span className="field-label">查看复盘</span>
          <select
            aria-label="选择复盘记录"
            value={s?.id || ''}
            onChange={(e) => setSessionId(e.target.value)}
          >
            {available.map((x) => (
              <option key={x.id} value={x.id}>
                {dateLabel(x.created_at)} · {x.status === 'awaiting_report' ? '评审中' : '已完成'} ·{' '}
                {x.turns.length} 轮
              </option>
            ))}
          </select>
          <Badge>{s?.mode === 'demo' ? '离线演示' : '真实模型'}</Badge>
        </div>
      )}
      {!s ? (
        <Panel title="复盘会留在这里">
          <EmptyState
            title="还没有已结束的面试"
            description="完成一轮逐题面试，再查看有依据的反馈。"
            action="去模拟面试"
            onAction={() => navigate('interview')}
          />
        </Panel>
      ) : s.status === 'awaiting_report' ? (
        <ReportPending session={s} error={poll.error} onRetry={poll.restart} />
      ) : !r ? (
        <Notice>本场尚未形成评审报告。</Notice>
      ) : (
        <>
          <section className="agent-score-hero">
            <div>
              <span className="eyebrow">
                {s.mode === 'demo' ? 'DEMO · NO SCORE' : 'INTERVIEW REVIEW'}
              </span>
              <h2>
                {s.mode === 'demo'
                  ? '演示流程已完成'
                  : r.total_score == null
                    ? '尚未形成有效综合分'
                    : '本场参考综合分'}
              </h2>
              <p>{r.summary}</p>
              <span className="muted small">
                已回答 {r.answered} 轮 · 评分契约 {r.rubric_version}
              </span>
            </div>
            <div className="agent-total">
              <strong>{r.total_score ?? '—'}</strong>
              <span>/ 100</span>
              <p>已评估权重 {r.covered_weight ?? 0}%</p>
            </div>
          </section>
          <Notice>
            {s.demonstration && '模型示范面试：虚构材料与示范作答，不评价使用者本人能力。'}{' '}
            {r.demo_notice} {r.scope} 已评估权重不足 60% 时不显示综合分。
          </Notice>
          {r.warnings?.map((t) => (
            <Notice key={t}>{t}</Notice>
          ))}
          <div className="agent-dimension-grid">
            {r.scores?.map((score) => (
              <article className="panel agent-dimension" key={score.dimension}>
                <div className="row-between">
                  <h3>{score.label}</h3>
                  <span className="muted small">权重 {score.weight}%</span>
                </div>
                <strong>
                  {score.score ?? '—'}
                  <small>{score.score == null ? '未评估' : '/ 4'}</small>
                </strong>
                <div className={`agent-score-bar ${score.score == null ? 'empty' : ''}`}>
                  <span style={{ width: `${((score.score ?? 0) / 4) * 100}%` }} />
                </div>
                <p>{score.reason}</p>
                <Evidence references={score.evidence} session={s} />
              </article>
            ))}
          </div>
          <div className="agent-findings-grid">
            {[
              {
                title: '本场表现出的优点',
                items: r.strengths || [],
                empty: '本场尚无带有效回答证据的优点判断。',
                icon: ShieldCheck,
              },
              {
                title: '需要改进的部分',
                items: r.weaknesses || [],
                empty: '本场尚无带有效回答证据的薄弱点判断。',
                icon: Target,
              },
            ].map((group) => (
              <Panel key={group.title} title={group.title}>
                <div className="agent-findings">
                  {!group.items.length ? (
                    <p className="muted">{group.empty}</p>
                  ) : (
                    group.items.map((finding, i) => (
                      <article key={i}>
                        <h3>
                          <group.icon size={16} />
                          {finding.text}
                        </h3>
                        <Evidence references={finding.evidence} session={s} />
                      </article>
                    ))
                  )}
                </div>
              </Panel>
            ))}
          </div>
          <Panel title="下一步改进计划" description="按优先级练习，再用新一轮面试检查进步。">
            <div className="agent-improvements">
              {!r.improvements?.length ? (
                <p className="muted">本场暂无通过证据校验的具体改进计划。</p>
              ) : (
                r.improvements.map((item, i) => (
                  <article key={i}>
                    <div className="row-between">
                      <h3>
                        {i + 1}. {item.title}
                      </h3>
                      <Badge>
                        {
                          {
                            high: '优先处理',
                            medium: '继续练习',
                            low: '进一步完善',
                          }[item.priority]
                        }
                      </Badge>
                    </div>
                    <p>{item.detail}</p>
                    <div className="agent-exercise">
                      <strong>练习与验证</strong>
                      <p>{item.exercise}</p>
                    </div>
                    <Evidence references={item.evidence} session={s} />
                  </article>
                ))
              )}
            </div>
          </Panel>
          <Panel title="主题覆盖与结束依据" description="未作答的主题不参与评分。">
            <div className="agent-topic-report">
              {s.topics?.map((topic) => {
                const score = r.topics?.find((x) => x.topic_id === topic.id)
                return (
                  <article key={topic.id}>
                    <div className="row-between">
                      <h3>{topic.title}</h3>
                      <Badge>{score?.score == null ? '未评估' : `${score.score} / 4`}</Badge>
                    </div>
                    <p>{score?.reason || '未覆盖到该主题，不作为能力判断。'}</p>
                    <span className="muted small">
                      {topic.closure ? closureLabels[topic.closure] || topic.closure : '本场未覆盖'}
                      {topic.reason && ` · ${topic.reason}`}
                    </span>
                    {score && <Evidence references={score.evidence} session={s} />}
                  </article>
                )
              })}
            </div>
          </Panel>
          <Panel
            title="逐题复盘与参考答案"
            description="展开每道问题，对照原始回答、模型参考答案、回答要点与常见误区。"
          >
            {s.mode === 'live' && (!r.reference_answers?.length || r.reference_answers_error) && (
              <div className="reference-retry">
                <p className="muted">
                  {r.reference_answers_error || '这份历史报告尚未生成参考答案。'}
                </p>
                <Button
                  disabled={!!busy}
                  onClick={() =>
                    run(
                      async () =>
                        updateWorkspace(
                          await api<Workspace>(
                            `/workspaces/${w.id}/sessions/${s.id}/reference-answers`,
                            'POST',
                          ),
                        ),
                      '正在逐题生成参考答案…',
                    )
                  }
                >
                  生成参考答案
                </Button>
              </div>
            )}
            {s.mode === 'demo' && (
              <p className="muted">演示模式保留问答记录；真实模型模式会生成逐题参考答案。</p>
            )}
            <Transcript session={s} />
          </Panel>
          <Panel
            title="面试决策记录"
            description="记录动作、简短理由与工具结果状态，不展示隐含思考过程。"
          >
            <div className="agent-decision-list">
              {s.trace?.map((entry, i) => (
                <article key={i}>
                  <span className="step-index">{i + 1}</span>
                  <div>
                    <strong>
                      {
                        {
                          ask_followup: '继续深挖',
                          switch_topic: '进入新主题',
                          finish: '结束面试',
                        }[entry.action]
                      }
                    </strong>
                    <p>{entry.reason}</p>
                    <div className="practice-actions">
                      {entry.card_id && <Badge>题库 {entry.card_id}</Badge>}
                      {entry.reused && <Badge status="supported">历史追问复用</Badge>}
                      {entry.duration_ms != null && (
                        <span className="muted small">
                          总计 {entry.duration_ms} ms · 决策 {entry.decision_ms} ms · 评审{' '}
                          {entry.review_ms} ms
                        </span>
                      )}
                    </div>
                    <span className="muted small">
                      {entry.tools
                        .map(
                          (t) =>
                            `${t.origin === 'runtime' ? '程序' : 'Agent'} · ${t.name} · ${t.status === 'success' ? '成功' : '失败'}`,
                        )
                        .join(' / ') || '本次未调用工具'}
                    </span>
                  </div>
                </article>
              ))}
            </div>
          </Panel>
        </>
      )}
    </>
  )
}
