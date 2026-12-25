import { useEffect, useRef, useState } from 'react'
import { ArrowRight, BookOpenText, FileUp, Link2, MessagesSquare, Trash2 } from 'lucide-react'
import { api, dateLabel } from './api'
import { Badge, Button, PageHeading, Panel } from './components'
import { useWorkbench } from './context'
import type { MeetingReview, Workspace } from './types'

const sample = `面试官：为什么在向量检索之外增加 BM25？
候选人：向量检索对错误码和专有名词不够敏感，所以我加入了关键词召回。
面试官：怎样验证两路召回能改善长尾查询？
候选人：我会按查询类型分组，在相同题库上对比 Recall@3。
面试官：如果部署后延迟上升，你打算怎样排查？`

export function Transcripts() {
  const { workspace: w, busy, run, updateWorkspace, setUnsaved, settings } = useWorkbench()
  const file = useRef<HTMLInputElement>(null)
  const [text, setText] = useState('')
  const [source, setSource] = useState<MeetingReview['source']>('paste')
  const [meeting, setMeeting] = useState('')
  const [live, setLive] = useState(false)
  const [selected, setSelected] = useState(w?.reviews?.at(-1)?.id)
  useEffect(() => {
    setUnsaved(!!text.trim())
    return () => setUnsaved(false)
  }, [text, setUnsaved])
  if (!w) return null
  const endpoint = '/workspaces/' + w.id + '/reviews'
  const current = w.reviews?.find((r) => r.id === selected)
  function fill(value: string, from: MeetingReview['source']) {
    if (text.trim() && !window.confirm('用新内容替换当前逐字稿？')) return
    setText(value)
    setSource(from)
  }
  function loadFile(value?: File) {
    if (!value) return
    run(async () => {
      if (value.size > 100000) throw new Error('文件过大，请先截取需要复盘的部分。')
      const data = await value.text()
      if (data.length > 20000) throw new Error('逐字稿超过 20,000 字符，请分段导入。')
      fill(data, 'file')
    }, '正在读取逐字稿…')
  }
  function preview() {
    run(async () => {
      const reply = await api<{ text: string }>('/transcripts/preview', 'POST', {
        meeting_id: meeting.trim(),
      })
      fill(reply.text, 'mcp')
    }, '正在读取会议记录…')
  }
  function submit() {
    run(async () => {
      const item = await api<Workspace>(endpoint, 'POST', {
        text,
        source,
        mode: live ? 'live' : 'demo',
      })
      updateWorkspace(item)
      setText('')
      setSelected(item.reviews?.at(-1)?.id)
      setLive(false)
      setMeeting('')
      setUnsaved(false)
    }, '正在整理问答与复练题…')
  }
  function remove() {
    if (!current || !window.confirm('删除这份复盘与逐字稿？')) return
    run(async () => {
      const next = await api<Workspace>(endpoint + '/' + current!.id, 'DELETE')
      updateWorkspace(next)
      setSelected(next.reviews?.at(-1)?.id)
    }, '正在删除复盘…')
  }
  return (
    <section className="studio">
      <PageHeading
        eyebrow="INTERVIEW NOTES"
        title="实战复盘"
        description="从面试逐字稿中梳理已答和漏答的问题，按原回答匹配下一道练习。"
      >
        {current && (
          <Button onClick={() => setSelected(undefined)}>
            <FileUp size={16} />
            导入逐字稿
          </Button>
        )}
      </PageHeading>
      <div className="studio-split">
        {!current ? (
          <Panel
            title="导入问答"
            description="每行以「面试官」或「候选人」和冒号开始，也支持 Q 与 A。"
            action={
              <Button disabled={!!busy} variant="ghost" onClick={() => fill(sample, 'paste')}>
                填入示例
              </Button>
            }
          >
            <textarea
              className="transcript-area"
              disabled={!!busy}
              maxLength={20000}
              aria-label="面试逐字稿"
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={sample}
            />
            <div className="studio-between">
              <input
                type="file"
                ref={file}
                accept=".txt,.md"
                onChange={(e) => {
                  loadFile(e.target.files?.[0])
                  e.target.value = ''
                }}
              />
              <Button variant="secondary" disabled={!!busy} onClick={() => file.current?.click()}>
                <FileUp size={16} />
                导入 TXT / MD
              </Button>
              <span>{text.length.toLocaleString()} / 20,000</span>
            </div>
            <label className="check-line">
              <input
                type="checkbox"
                checked={live}
                disabled={!!busy || !settings?.configured}
                onChange={(e) => setLive(e.target.checked)}
              />
              <span>
                将本次问答发给已配置的模型，生成带原文引用的改进建议。
                {!settings?.configured ? '请先配置模型。' : '会产生 API 用量。'}
              </span>
            </label>
            <div className="studio-between">
              <span>{live ? '请先脱敏并确认有权使用该记录' : '仅在本机整理问答与匹配练习'}</span>
              <Button disabled={!!busy || !text.trim()} onClick={submit}>
                生成复盘 <ArrowRight size={15} />
              </Button>
            </div>
          </Panel>
        ) : (
          <Panel
            title="逐题复盘"
            description={
              dateLabel(current.created_at) +
              ' · 已回答 ' +
              current.answered +
              ' / ' +
              current.turns.length +
              ' · ' +
              (current.mode === 'live' ? '模型建议' : '本地匹配')
            }
            action={
              <Button variant="ghost" onClick={remove} disabled={!!busy}>
                <Trash2 size={15} />
                删除
              </Button>
            }
          >
            {current.turns.map((t) => (
              <article className="transcript-pair" key={t.number}>
                <div className="practice-actions">
                  <Badge status={t.answer ? 'supported' : 'partial'}>
                    {t.answer ? '已答' : '待补答'}
                  </Badge>
                  <h3>
                    {t.number}. {t.question}
                  </h3>
                </div>
                <p>{t.answer || '逐字稿中没有对应回答。'}</p>
                {t.tip && (
                  <blockquote>
                    「{t.tip.quote}」<p>{t.tip.advice}</p>
                  </blockquote>
                )}
                {t.practice && (
                  <div className="suggestion">
                    <BookOpenText size={17} />
                    <div>
                      <strong>复练 · {t.practice.scenario}</strong>
                      <p>{t.practice.text}</p>
                    </div>
                  </div>
                )}
              </article>
            ))}
          </Panel>
        )}
        <aside className="studio-rail">
          {!current && (
            <section className="panel selected-card">
              <div className="practice-actions">
                <span className="studio-icon">
                  <Link2 size={19} />
                </span>
                <h2>读取会议记录</h2>
              </div>
              <p>通过服务端配置的 MCP 工具读取逐字稿。确认内容后再保存。</p>
              <input
                className="meeting-input"
                aria-label="会议编号"
                placeholder="会议编号"
                maxLength={128}
                value={meeting}
                onChange={(e) => setMeeting(e.target.value)}
              />
              <Button variant="secondary" disabled={!!busy || !meeting.trim()} onClick={preview}>
                读取并预览
              </Button>
            </section>
          )}
          <section className="panel problem-card">
            <div className="practice-actions">
              <span className="studio-icon">
                <MessagesSquare size={19} />
              </span>
              <h2>历史复盘</h2>
            </div>
            {!w.reviews?.length ? (
              <p className="muted">生成后可从这里继续练习。</p>
            ) : (
              w.reviews
                .slice()
                .reverse()
                .map((r) => (
                  <button
                    key={r.id}
                    aria-pressed={r.id === selected}
                    disabled={!!busy}
                    onClick={() => setSelected(r.id)}
                  >
                    <span>{dateLabel(r.created_at)}</span>
                    {r.turns.length} 题 · {r.turns.length - r.answered} 待补答
                  </button>
                ))
            )}
          </section>
        </aside>
      </div>
    </section>
  )
}
