import { useEffect, useState } from 'react'
import { ArrowUpRight, BookOpen, FilePlus2, Search, Trash2 } from 'lucide-react'
import { api, ApiError } from './api'
import { Badge, Button, EmptyState, Notice, Panel } from './components'
import { useWorkbench, type SourceSelection } from './context'
import type { Workspace } from './types'
import './knowledge.css'

type Mode = SourceSelection['mode'] | 'pypi' | 'tavily'
type FileRow = { name: string; id: string; parents: number; children: number; encoder: string }
type Hit = {
  name: string
  chapter?: string
  first?: number
  last?: number
  kind: string
  text: string
  url?: string
  ranks?: { bm25?: number; dense?: number }
}
type Bundle = {
  mode: Mode
  encoder?: string
  ms?: number
  checked_at?: string
  results: Hit[]
  stamp: string
}
type Claim = { source: number; text: string; quote: string }
const labels = {
  hybrid: '混合检索',
  bm25: '关键词',
  dense: '向量',
  pypi: 'PyPI 版本',
  tavily: '官方文档',
}
const references = [
  ['FastAPI', 'https://fastapi.tiangolo.com/'],
  ['Python', 'https://docs.python.org/3/'],
  ['Pydantic', 'https://docs.pydantic.dev/'],
  ['Redis', 'https://redis.io/'],
  ['PostgreSQL', 'https://www.postgresql.org/docs/'],
  ['Docker', 'https://docs.docker.com/'],
  ['React', 'https://react.dev/'],
]
const kinds: Record<string, string> = {
  table: '表格',
  caption: '图注',
  body: '正文',
  release: '版本',
  documentation: '文档',
}
const page = (h: Hit) =>
  h.first === h.last ? '第 ' + h.first + ' 页' : '第 ' + h.first + '–' + h.last + ' 页'

export function Knowledge({ workspace, remote }: { workspace: Workspace; remote: boolean }) {
  const { settings, mode: appMode, busy, run, startInterview, navigate } = useWorkbench()
  const base = '/workspaces/' + workspace.id + '/knowledge'
  const [files, setFiles] = useState<FileRow[]>([])
  const [mode, setMode] = useState<Mode>(remote ? 'pypi' : 'hybrid')
  const [q, setQ] = useState('')
  const [scope, setScope] = useState('')
  const source_id = !remote && scope ? scope : undefined
  const [limited, setLimited] = useState(false)
  const [error, setError] = useState('')
  const [response, setResponse] = useState<Bundle>()
  const [claims, setClaims] = useState<Claim[]>()
  const [notice, setNotice] = useState('')
  const sending = !!busy
  const source = mode === 'pypi' ? 'PyPI' : 'Tavily'
  const modes: Mode[] = remote ? ['pypi', 'tavily'] : ['hybrid', 'bm25', 'dense']
  useEffect(() => {
    if (remote) return
    let valid = true
    api<FileRow[]>(base)
      .then((rows) => {
        if (valid) setFiles(rows)
      })
      .catch((e) => {
        if (valid) setError(e.message)
      })
    return () => {
      valid = false
    }
  }, [base, remote])

  function reset() {
    setLimited(false)
    setClaims(undefined)
    setResponse(undefined)
    setError('')
    setNotice('')
  }
  function edit(fn: () => Promise<void>, label: string) {
    setError('')
    void run(async () => {
      try {
        await fn()
      } catch (err) {
        setError(err instanceof Error ? err.message : '操作未完成，请重试。')
      }
    }, label)
  }
  function upload(file: File) {
    const body = new FormData()
    body.append('file', file)
    reset()
    edit(async () => {
      const rows = await api<FileRow[]>(base, 'POST', body)
      setFiles(rows)
      setNotice(
        rows.length === files.length
          ? '已存在相同内容，沿用原索引。'
          : '索引已保存到本机，可以检索。',
      )
    }, '正在解析章节、表格和分页…')
  }
  function remove(row: FileRow) {
    if (!window.confirm('移除“' + row.name + '”的本地索引？已开始的面试仍保留当时选用的片段。'))
      return
    reset()
    edit(async () => {
      const next = await api<FileRow[]>(base + '/' + row.id, 'DELETE')
      setFiles(next)
      if (scope === row.id || next.length < 2) setScope('')
    }, '正在移除索引…')
  }
  function search(useAccount = false) {
    if (!q.trim() || sending) return
    reset()
    edit(
      async () => {
        try {
          const result = await api<Bundle>(base + (remote ? '/verify' : '/search'), 'POST', {
            q: q.trim(),
            mode,
            source_id,
            consent: remote ? true : undefined,
            use_account: useAccount || undefined,
          })
          setResponse(result)
        } catch (err) {
          setLimited(
            !useAccount && mode === 'tavily' && err instanceof ApiError && err.status === 429,
          )
          throw err
        }
      },
      remote ? '正在核实公开资料…' : '正在检索本地项目资料…',
    )
  }
  function generate() {
    if (!response) return
    setClaims(undefined)
    edit(async () => {
      const result = await api<{ claims: Claim[] }>(base + '/answer', 'POST', {
        q: q.trim(),
        mode,
        stamp: response.stamp,
        source_id,
        consent: true,
      })
      setClaims(result.claims)
    }, '正在生成回答并核对每条引文…')
  }

  return (
    <>
      <section className="panel find-panel">
        <div className="practice-actions library-modes">
          <div className="segments">
            {modes.map((m) => (
              <button
                key={m}
                disabled={sending}
                aria-pressed={m === mode}
                onClick={() => {
                  if (m !== mode) {
                    setMode(m)
                    reset()
                    if (remote) setQ('')
                  }
                }}
              >
                {labels[m]}
              </button>
            ))}
          </div>
          {remote ? (
            <span className="small">
              只向 {source} 发送下方手填内容。{mode === 'tavily' ? '免费模式有限流。' : ''}
            </span>
          ) : files.length > 1 ? (
            <label className="source-scope">
              在本机查找
              <select
                aria-label="限定资料"
                value={scope}
                disabled={sending}
                onChange={(e) => {
                  setScope(e.target.value)
                  reset()
                }}
              >
                <option value="">全部资料</option>
                {files.map((row) => (
                  <option key={row.id} value={row.id}>
                    {row.name}
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <span className="small">仅在本机搜索 · 最多返回 3 个原文片段</span>
          )}
        </div>
        <form
          className="finder"
          onSubmit={(e) => {
            e.preventDefault()
            search()
          }}
        >
          <Search size={19} />
          <input
            value={q}
            disabled={sending}
            maxLength={remote ? 150 : 400}
            aria-label={remote ? '公开问题' : '资料问题'}
            placeholder={
              mode === 'pypi'
                ? '输入公开 Python 包名，如 fastapi'
                : remote
                  ? '例如，FastAPI 如何设置 lifespan？'
                  : '例如，检索链路的超时如何处理？'
            }
            onChange={(e) => {
              setQ(e.target.value)
              reset()
            }}
          />
          <Button type="submit" disabled={!q.trim() || sending || (!remote && !files.length)}>
            {remote ? '联网核实' : '查原文'}
          </Button>
        </form>
      </section>
      {error && (
        <div role="alert">
          <Notice>{error}</Notice>
        </div>
      )}
      <div className="studio-split project-lookup">
        <Panel
          title={remote ? '核实结果' : '项目原文'}
          description={
            response?.checked_at
              ? '查询于 ' + new Date(response.checked_at).toLocaleString('zh-CN')
              : response
                ? labels[response.mode] +
                  ' · ' +
                  response.ms +
                  ' ms · ' +
                  response.results.length +
                  ' 段'
                : undefined
          }
        >
          {mode === 'tavily' && !response?.results.length && (error || response) ? (
            <div className="library-help">
              <h3>直接查阅官方文档</h3>
              <p>尚未取得可核对的原文。以下链接只打开官网，不会携带你的问题。</p>
              <div className="practice-actions">
                {references.map(([name, href]) => (
                  <a key={name} href={href} target="_blank" rel="noopener noreferrer">
                    {name} ↗
                  </a>
                ))}
              </div>
              {limited &&
                (settings?.tavily_configured ? (
                  <Button onClick={() => search(true)} disabled={sending}>
                    用 Tavily 账号重查（可能计费）
                  </Button>
                ) : (
                  <p>
                    需要使用自己的额度时，在 .env 配置 OFFERNOTE_TAVILY_API_KEY
                    并重启。账号重查需手动确认。
                  </p>
                ))}
            </div>
          ) : !response ? (
            <EmptyState
              title={
                remote ? '按需查证' : !files.length ? '导入第一份项目资料' : '从一个项目问题开始'
              }
              description={
                remote
                  ? '每条结果都保留来源链接，时效性以官方发布记录为准。'
                  : !files.length
                    ? '可上传设计说明、测试记录或复盘文档，提问后回到原文检查。'
                    : '关键词适合型号和错误码，混合检索也能匹配不同表述。'
              }
            />
          ) : !response.results.length ? (
            <EmptyState
              title="没有可核对的结果"
              description="输入资料中的术语或章节名，或指定一份资料后重试。"
            />
          ) : (
            <>
              {!remote && response.mode === 'bm25' && mode === 'hybrid' && (
                <Notice>本机向量索引不完整，本次使用 BM25 关键词检索。</Notice>
              )}
              {claims && (
                <section className="source-answer" aria-live="polite">
                  <h3>依据原文回答</h3>
                  {claims.length ? (
                    claims.map((c, i) => (
                      <div key={i}>
                        <p>
                          {c.text} <a href={'#source-' + c.source}>[{c.source}]</a>
                        </p>
                        <blockquote>{c.quote}</blockquote>
                      </div>
                    ))
                  ) : (
                    <p>现有资料不足以回答。请进一步核实下列原文。</p>
                  )}
                  <small>程序核对了引文出处，结论仍需结合原文判断。</small>
                </section>
              )}
              {response.results.map((h, i) => (
                <article className="source-result" key={i} id={'source-' + (i + 1)}>
                  <div className="practice-actions">
                    <span className="result-num">{String(i + 1).padStart(2, '0')}</span>
                    <Badge>{kinds[h.kind] ?? '资料'}</Badge>
                    {h.first && <span>{page(h)}</span>}
                    {h.ranks?.bm25 && <span>关键词 #{h.ranks.bm25}</span>}
                    {h.ranks?.dense && <span>向量 #{h.ranks.dense}</span>}
                  </div>
                  <h3>
                    {h.url ? (
                      <a href={h.url} rel="noreferrer" target="_blank">
                        {h.name} <ArrowUpRight size={15} />
                      </a>
                    ) : (
                      [h.name, h.chapter].filter(Boolean).join(' · ')
                    )}
                  </h3>
                  <p>{h.text}</p>
                </article>
              ))}
              <div className="source-consent">
                {settings?.configured ? (
                  <>
                    <p>
                      生成回答将向 {settings.model}{' '}
                      发送问题和上方原文。用于出题时，片段会与本场材料一起发送并保留在面试快照中。
                    </p>
                    <div className="practice-actions">
                      <Button onClick={generate} disabled={sending}>
                        <BookOpen size={15} />
                        发送并核对回答
                      </Button>
                      {!remote &&
                        !workspace.demo_role &&
                        appMode === 'live' &&
                        workspace.analysis && (
                          <Button
                            variant="secondary"
                            disabled={sending}
                            onClick={() =>
                              startInterview('all', 8, undefined, 6, false, {
                                q: q.trim(),
                                mode: mode as SourceSelection['mode'],
                                stamp: response.stamp,
                                source_id,
                              })
                            }
                          >
                            用这组原文开始面试
                          </Button>
                        )}
                    </div>
                  </>
                ) : (
                  <Button variant="secondary" onClick={() => navigate('settings')}>
                    配置模型后核对回答
                  </Button>
                )}
              </div>
            </>
          )}
        </Panel>
        <aside className="studio-rail">
          {remote ? (
            <Panel title="先选核实方式">
              <div className="library-help">
                <h3>包版本</h3>
                <p>PyPI 提供包版本和文件上传时间。只填写公开包名。</p>
                <h3>技术变更</h3>
                <p>
                  Tavily 搜索指定的官方文档。打开来源检查适用版本和发布时间，五分钟后需重新查询。
                </p>
                <p>不要提交简历、客户名称、密钥或内网信息。</p>
              </div>
            </Panel>
          ) : (
            <Panel title="本机索引" description={files.length + ' / 8 份资料'}>
              <div className="source-files">
                {files.map((row) => (
                  <div className="source-file" key={row.id}>
                    <div>
                      <strong>{row.name}</strong>
                      <small>
                        {row.parents} 个父块 · {row.children} 个子块
                      </small>
                      <small>{row.encoder}</small>
                    </div>
                    <button
                      aria-label={'移除 ' + row.name}
                      disabled={sending}
                      onClick={() => remove(row)}
                    >
                      <Trash2 size={16} />
                    </button>
                  </div>
                ))}
                <label className="button secondary upload-source">
                  <FilePlus2 size={16} />
                  导入项目资料
                  <input
                    type="file"
                    aria-label="上传项目资料"
                    accept=".txt,.md,.docx,.pdf"
                    disabled={sending || files.length >= 8}
                    onChange={(e) => {
                      const file = e.target.files?.[0]
                      if (file) upload(file)
                      e.target.value = ''
                    }}
                  />
                </label>
                {notice && <p role="status">{notice}</p>}
                <p>
                  支持文字版 PDF、DOCX、TXT、Markdown，每份最多 5 MB、2.4
                  万字。扫描图片请补充图注或可复制文字。
                </p>
                <p>PDF 使用文件页码，Word 按显式分页符分隔。表格请保留表头。</p>
              </div>
            </Panel>
          )}
        </aside>
      </div>
    </>
  )
}
