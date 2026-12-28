import { useEffect, useState } from 'react'
import { Check, Play, Sparkles, Upload } from 'lucide-react'
import { api, dateLabel } from './api'
import { Badge, Button, Notice, PageHeading, Panel } from './components'
import { useWorkbench } from './context'
import type { Workspace } from './types'

export function Materials() {
  const {
    workspace: w,
    settings,
    updateWorkspace,
    run,
    busy,
    mode,
    navigate,
    setUnsaved,
    setSessionId,
  } = useWorkbench()
  const [resume, setResume] = useState(w?.resume || '')
  const [job, setJob] = useState(w?.job || '')
  const [fileNotice, setFileNotice] = useState('')
  useEffect(() => {
    setResume(w?.resume || '')
    setJob(w?.job || '')
  }, [w?.id, w?.revision])
  useEffect(() => {
    setUnsaved(!!w && (resume !== w.resume || job !== w.job))
    return () => setUnsaved(false)
  }, [resume, job, w, setUnsaved])
  if (!w) return null
  const dirty = resume !== w.resume || job !== w.job
  const example = !!w.demo_role
  const needsModel = mode === 'live' && !settings?.configured
  async function save(analyze = false) {
    await run(
      async () => {
        const saved = example
          ? analyze
            ? w!
            : await api<Workspace>('/workspaces', 'POST', {
                name: `我的材料 · ${w!.name}`.slice(0, 80),
                role: w!.role,
                materials: { resume, job },
              })
          : await api<Workspace>(`/workspaces/${w!.id}/materials`, 'PUT', { resume, job })
        updateWorkspace(saved)
        if (saved.id !== w!.id) setSessionId('')
        setUnsaved(false)
        if (analyze) {
          updateWorkspace(
            await api<Workspace>(`/workspaces/${saved.id}/analyze`, 'POST', {
              mode,
            }),
          )
          navigate('materials')
        } else
          setFileNotice(
            example
              ? '已保存到独立工作区，示例保持原样。现在可以分析你的材料。'
              : '材料已保存。修改后的材料需要重新分析。',
          )
      },
      analyze ? '保存材料并核对原文证据…' : '正在保存材料…',
    )
  }
  return (
    <>
      <PageHeading
        title="材料与岗位"
        description={
          example
            ? '这里是虚构示例。编辑后请存为个人副本，再分析自己的材料。'
            : mode === 'live'
              ? '核对原文后再分析。分析会把两份材料发送给配置的模型。'
              : '对照你的项目经历和岗位要求，先从能举出实例的部分开始。'
        }
      >
        <Button
          variant={example ? 'primary' : 'secondary'}
          disabled={!!busy || (!example && !dirty)}
          onClick={() => save()}
        >
          {example ? '存为个人副本' : '保存材料'}
          {dirty && <span className="unsaved-dot" />}
        </Button>
        {example && dirty ? null : needsModel ? (
          <Button variant="secondary" onClick={() => navigate('settings')}>
            配置真实模型
          </Button>
        ) : (
          <Button
            variant={example ? 'secondary' : 'primary'}
            disabled={!!busy || resume.trim().length < 30 || job.trim().length < 20}
            onClick={() => save(true)}
          >
            <Sparkles size={16} />
            {example ? '用模型分析示例' : '保存并分析'}
          </Button>
        )}
      </PageHeading>
      <div className="editor-grid">
        <Panel
          title="我的简历"
          description="上传文件或直接粘贴文本，提取后可自行核对。"
          action={
            <label className={`button secondary small-button ${busy ? 'disabled' : ''}`}>
              <Upload size={14} />
              导入文件
              <input
                type="file"
                accept=".pdf,.docx,.md,.txt"
                disabled={!!busy}
                onChange={(e) => {
                  const file = e.target.files?.[0]
                  if (!file) return
                  const body = new FormData()
                  body.append('file', file)
                  run(async () => {
                    const result = await api<{ text: string; notice: string }>(
                      '/extract',
                      'POST',
                      body,
                    )
                    setResume(result.text)
                    setFileNotice(`${file.name} 已提取。${result.notice}请保存材料。`)
                  }, '正在提取简历文字…')
                  e.target.value = ''
                }}
              />
            </label>
          }
        >
          <textarea
            aria-label="简历原文"
            className="document-editor"
            value={resume}
            maxLength={24000}
            onChange={(e) => setResume(e.target.value)}
            placeholder={
              '例如：\n项目名称、背景与目标\n你负责哪些部分，使用了什么技术？\n怎样验证结果，有哪些尚未完成的工作？'
            }
          />
          <div className="editor-footer">
            <span>PDF / DOCX / MD / TXT · 最大 5 MB</span>
            <span>{resume.length.toLocaleString()} / 24,000 字符</span>
          </div>
        </Panel>
        <Panel title="目标岗位 JD" description="保留职责、任职要求与加分项的完整原文。">
          <textarea
            aria-label="岗位JD原文"
            className="document-editor"
            value={job}
            maxLength={16000}
            onChange={(e) => setJob(e.target.value)}
            placeholder={
              '粘贴目标岗位描述…\n\n建议包含：\n• 岗位职责\n• 必备技能与经验\n• 加分项与其他要求'
            }
          />
          <div className="editor-footer">
            <span>仅用于当前工作区的准备与分析</span>
            <span>{job.length.toLocaleString()} / 16,000 字符</span>
          </div>
        </Panel>
      </div>
      {fileNotice && <Notice good>{fileNotice}</Notice>}
      <Notice>
        文字版 PDF 识别更稳定。扫描图片暂不支持
        OCR。保存材料后旧分析会失效，历史面试仍保留当时的问题与回答。
      </Notice>
      {dirty && <div className="save-hint">有未保存的修改，离开此页面前请保存。</div>}
      {!dirty && <PreparationSuggestions />}
    </>
  )
}

function PreparationSuggestions() {
  const { workspace: w, busy, run, updateWorkspace, startInterview } = useWorkbench()
  if (!w?.analysis) return null
  const a = w.analysis
  const priorities = a.requirements
    .filter((r) => r.status !== 'supported')
    .sort((left, right) => {
      const rank = { high: 0, medium: 1, low: 2 }
      return rank[left.priority || 'medium'] - rank[right.priority || 'medium']
    })
  return (
    <section className="preparation-results" aria-label="分析结果与准备重点">
      <Panel
        title="分析结果与准备重点"
        description="先核对岗位要求，再补充经历中缺少的证据。"
        action={
          <Button disabled={!!busy} onClick={() => startInterview()}>
            <Play size={15} />
            开始针对性面试
          </Button>
        }
      >
        <p>{a.summary}</p>
        <p className="muted small">
          {a.mode === 'live' ? '真实模型分析' : '离线调试分析'} · {dateLabel(a.created_at)}
        </p>
        {a.warnings.map((text) => (
          <Notice key={text}>{text}</Notice>
        ))}
        {priorities.some((r) => !r.preparation_action) && (
          <p className="muted small">
            旧分析未包含逐项准备任务；重新点击“保存并分析”可生成具体建议。
          </p>
        )}
        {!priorities.length ? (
          <Notice good>
            材料已覆盖本次提取的岗位要求。下一步通过面试验证实现细节、个人贡献和结果依据。
          </Notice>
        ) : (
          <div className="preparation-priorities">
            {priorities.map((r, i) => (
              <article className="preparation-priority" key={r.id}>
                <div className="row-between">
                  <span className="topic-label">
                    {String(i + 1).padStart(2, '0')} · {r.topic}
                    {r.priority === 'high'
                      ? ' · 优先准备'
                      : r.priority === 'low'
                        ? ' · 后续补充'
                        : ''}
                  </span>
                  <Badge status={r.status} />
                </div>
                <h3>{r.title}</h3>
                <p>{r.reason}</p>
                {r.preparation_action && (
                  <p className="preparation-action">
                    <strong>下一步：</strong>
                    {r.preparation_action}
                  </p>
                )}
                <details>
                  <summary>查看判断依据</summary>
                  <p className="muted small">
                    岗位原文{!r.requirement_verified && '（未通过原文校验）'}
                  </p>
                  <blockquote>{r.requirement_quote}</blockquote>
                  {r.evidence_quote && (
                    <>
                      <p className="muted small">简历原文{!r.evidence_verified && '（需核对）'}</p>
                      <blockquote>{r.evidence_quote}</blockquote>
                    </>
                  )}
                </details>
              </article>
            ))}
          </div>
        )}
        <details className="preparation-details">
          <summary>
            查看已覆盖的岗位要求（
            {a.requirements.filter((r) => r.status === 'supported').length}）
          </summary>
          {a.requirements
            .filter((r) => r.status === 'supported')
            .map((r) => (
              <article className="preparation-priority" key={r.id}>
                <h3>{r.title}</h3>
                <p>{r.reason}</p>
                <blockquote>{r.evidence_quote}</blockquote>
              </article>
            ))}
        </details>
        <details className="preparation-details">
          <summary>面试将核验的经历主张（{a.claims.length}）</summary>
          {a.claims.map((claim) => (
            <article className="preparation-priority" key={claim.id}>
              <span className="topic-label">{claim.topic}</span>
              <h3>{claim.text}</h3>
              <blockquote>{claim.quote}</blockquote>
              <p className="muted small">
                准备说明自己完成了什么、为何这样做，以及如何验证。原文存在不代表实际能力已核实。
              </p>
              {!w.demo_role && (
                <button
                  disabled={!!busy}
                  className={`confirm-claim ${claim.confirmed ? 'confirmed' : ''}`}
                  onClick={() =>
                    run(
                      async () =>
                        updateWorkspace(
                          await api<Workspace>(`/workspaces/${w.id}/claims/${claim.id}`, 'PUT', {
                            confirmed: !claim.confirmed,
                          }),
                        ),
                      '保存事实确认…',
                    )
                  }
                >
                  <span className="checkbox">{claim.confirmed && <Check size={12} />}</span>
                  {claim.confirmed ? '已确认符合真实经历' : '我确认这段表达符合事实'}
                </button>
              )}
            </article>
          ))}
        </details>
      </Panel>
    </section>
  )
}
