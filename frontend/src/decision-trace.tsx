import { Download } from 'lucide-react'
import { Badge, Panel } from './components'
import type { Session } from './types'

const actions = {
  ask_followup: '继续深挖',
  switch_topic: '进入新主题',
  finish: '结束面试',
}

const nodes = {
  reason: '决策',
  act: '调用工具并读取结果',
  validate: '校验',
  repair: '请求修正',
}

const tools: Record<string, string> = {
  read_turn: '回查完整回答',
  read_material_evidence: '核对材料',
  read_topic_history: '读取答题历史',
  read_scoring_rubric: '读取评分量表',
}

export function DecisionLog({ session, workspaceId }: { session: Session; workspaceId: string }) {
  const trace = session.trace ?? []
  const calls = trace.flatMap((entry) => entry.tools)
  const titles = new Map(session.topics?.map((topic) => [topic.id, topic.title]))
  const followups = trace.filter((entry) => entry.action === 'ask_followup')
  const timings = trace.flatMap((entry) => (entry.duration_ms == null ? [] : [entry.duration_ms]))
  return (
    <Panel
      className="decision-section"
      title="面试决策记录"
      description="仅统计本场已提交的步骤。导出时用编号代替主题，省略简历、问答和判断理由。"
      action={
        trace.length > 0 && (
          <a
            className="button secondary"
            href={`/api/workspaces/${workspaceId}/sessions/${session.id}/export?kind=trace`}
          >
            <Download size={15} />
            导出决策 JSON
          </a>
        )
      }
    >
      <div className="agent-decision-list">
        <dl className="decision-metrics">
          <div>
            <dt>追问次数</dt>
            <dd>{followups.length}</dd>
          </div>
          <div>
            <dt>采用历史追问</dt>
            <dd>{followups.filter((e) => e.reused).length}</dd>
          </div>
          <div>
            <dt>工具执行成功</dt>
            <dd>
              {calls.length
                ? calls.filter((c) => c.status === 'success').length + ' / ' + calls.length
                : '—'}
            </dd>
          </div>
          <div>
            <dt>平均处理时长</dt>
            <dd>
              {timings.length
                ? Math.round(timings.reduce((a, b) => a + b, 0) / timings.length).toLocaleString() +
                  ' ms'
                : '—'}
            </dd>
          </div>
        </dl>
        {session.plan && (
          <p className="muted small">
            备题检索 · {session.plan.encoder}
            {session.plan.retrieval_ms != null && ' · ' + session.plan.retrieval_ms + ' ms'}
            {!!session.plan.lexical_only?.length &&
              ' · ' + session.plan.lexical_only.length + ' 个主题已回退到关键词匹配'}
          </p>
        )}
        {trace.map((entry, i) => (
          <article key={i}>
            <span className="step-index">{i + 1}</span>
            <div>
              <strong>
                {actions[entry.action]}
                {titles.has(entry.topic_id) && ' · ' + titles.get(entry.topic_id)}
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
              {entry.loop && (
                <p className="muted small">
                  决策请求 {entry.loop.model_ms.length} 次（{entry.loop.model_ms.join(' / ')} ms） ·
                  工具往返 {entry.loop.tool_rounds} 轮
                  {entry.loop.prior_chars > 0 &&
                    ` · 早期回答 ${entry.loop.prior_chars} → ${entry.loop.sent_chars} 字`}
                  {entry.loop.compressed > 0 &&
                    ` · 节选 ${entry.loop.compressed} 轮，保护 ${entry.loop.pinned} 处原文`}
                  {entry.loop.restored > 0 && ` · ${entry.loop.restored} 轮已还原全文`}
                </p>
              )}
              {!!entry.loop?.nodes?.length && (
                <p className="muted small">
                  ReAct · {entry.loop.nodes.map((node) => nodes[node]).join(' → ')}
                </p>
              )}
              {entry.tools.length > 0 && (
                <details className="decision-details">
                  <summary>
                    工具记录 · {entry.tools.length} 次
                    {entry.tools.some((t) => t.status !== 'success') && ' · 含失败调用'}
                  </summary>
                  {entry.tools.map((tool) => (
                    <div key={tool.id}>
                      <b>
                        {session.mode === 'demo'
                          ? '离线规则'
                          : tool.origin === 'runtime'
                            ? '程序'
                            : tool.origin === 'agent'
                              ? 'Agent'
                              : '工具'}{' '}
                        · {tools[tool.name] || tool.name}
                      </b>
                      {tool.topic_id && (
                        <span>主题参数　{titles.get(tool.topic_id) ?? '未匹配本场主题'}</span>
                      )}
                      <span>
                        {tool.name} · {tool.duration_ms} ms ·{' '}
                        {tool.status === 'success' ? '成功' : '失败'}
                      </span>
                    </div>
                  ))}
                </details>
              )}
            </div>
          </article>
        ))}
      </div>
    </Panel>
  )
}
