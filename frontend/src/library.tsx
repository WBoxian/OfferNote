import { Knowledge } from './knowledge'
import { useEffect, useState } from 'react'
import { ArrowUpRight, Search, ScanSearch, BookOpenCheck, Layers3 } from 'lucide-react'
import { api } from './api'
import { Badge, Button, EmptyState, PageHeading, Panel, Loading } from './components'
import { useWorkbench } from './context'
import type { Card } from './types'

const methods = { hybrid: '混合检索', bm25: '关键词', dense: '向量' }
type Method = keyof typeof methods
interface Result {
  total: number
  areas: number
  scenarios: number
  encoder: string
  mode: Method
  results: Card[]
  ms: number
}
const examples = [
  '知识库 RAG 召回与评测',
  'Redis 缓存热点',
  '推荐系统冷启动',
  '多轮 Agent 工具调用',
]

const views = ['面试题库', '项目资料', '实时核实']
export function Library() {
  const { workspace: w, navigate, busy } = useWorkbench()
  const [view, setView] = useState(0)
  return (
    <section className="studio">
      <PageHeading
        title="项目题库"
        description={
          [
            '输入项目难点或技术细节，查看适合追问的问题和召回依据。',
            '在本机索引项目文档，查看证据原文，再选择用于回答或面试。',
            '核实包版本与官方技术文档。只提交公开问题，避免填写个人信息。',
          ][view]
        }
      >
        <Button variant="secondary" onClick={() => navigate('interview')}>
          模拟面试 <ArrowUpRight size={16} />
        </Button>
      </PageHeading>
      <nav className="source-nav" aria-label="检索范围">
        {views.map((name, i) => (
          <button key={name} aria-pressed={view === i} disabled={!!busy} onClick={() => setView(i)}>
            {name}
          </button>
        ))}
      </nav>
      {view === 0 ? (
        <Bank />
      ) : (
        w && <Knowledge key={w.id + '-' + view} remote={view === 2} workspace={w} />
      )}
    </section>
  )
}

function Bank() {
  const { workspace: w } = useWorkbench()
  const [query, setQuery] = useState(examples[0])
  const [term, setTerm] = useState(examples[0])
  const [mode, setMode] = useState<Method>('hybrid')
  const [result, setResult] = useState<Result>()
  const [error, setError] = useState('')
  const [selected, setSelected] = useState(0)
  function search(text: string) {
    setTerm(text.trim())
    setQuery(text)
    setSelected(0)
  }
  useEffect(() => {
    let ignore = false
    setResult(undefined)
    setError('')
    api<Result>('/library', 'POST', { q: term, mode, limit: 6 })
      .then((data) => {
        if (!ignore) setResult(data)
      })
      .catch((e) => {
        if (!ignore) setError(e.message)
      })
    return () => {
      ignore = true
    }
  }, [term, mode])
  const card = result?.results[selected]
  const claims = w?.analysis?.claims ?? []
  return (
    <>
      <section className="panel find-panel">
        <form
          className="finder"
          onSubmit={(e) => {
            e.preventDefault()
            if (query.trim()) search(query)
          }}
        >
          <Search size={19} />
          <input
            aria-label="题库搜索"
            placeholder="例如，如何评估知识库的召回质量？"
            value={query}
            maxLength={1800}
            onChange={(e) => setQuery(e.target.value)}
          />
          <Button type="submit" disabled={!query.trim()}>
            检索
          </Button>
        </form>
        <div className="practice-actions topic-pills">
          {examples.map((t) => (
            <button key={t} onClick={() => search(t)} aria-pressed={term === t}>
              {t}
            </button>
          ))}
          {!!claims.length && (
            <select aria-label="按项目经历检索" value="" onChange={(e) => search(e.target.value)}>
              <option value="" disabled>
                从我的项目中选择
              </option>
              {claims.map((c) => (
                <option key={c.id} value={c.quote.slice(0, 1800)}>
                  {c.topic} · {c.text.slice(0, 22)}
                </option>
              ))}
            </select>
          )}
        </div>
      </section>
      <div className="studio-split">
        <Panel
          title="匹配问题"
          description={
            result
              ? `${result.total} 道题 · ${result.areas} 个知识领域 · ${result.scenarios} 个场景`
              : '正在载入索引'
          }
          action={
            <div className="segments">
              {(Object.keys(methods) as Method[]).map((m) => (
                <button
                  key={m}
                  aria-pressed={m === mode}
                  onClick={() => {
                    setMode(m)
                    setSelected(0)
                  }}
                >
                  {methods[m]}
                </button>
              ))}
            </div>
          }
        >
          {error ? (
            <p role="alert">{error}</p>
          ) : !result ? (
            <Loading text="正在检索…" />
          ) : !card ? (
            <EmptyState title="没有匹配题目" description="尝试更具体的关键词，或切换检索方式。" />
          ) : (
            <div className="question-list">
              {result.results.map((c, i) => (
                <button key={c.id} aria-pressed={selected === i} onClick={() => setSelected(i)}>
                  <span className="result-num">{String(i + 1).padStart(2, '0')}</span>
                  <span>
                    <span className="question-meta">
                      {c.area} · {c.scenario}
                    </span>
                    {c.text}
                  </span>
                </button>
              ))}
            </div>
          )}
        </Panel>
        <aside className="studio-rail">
          {card && (
            <div className="panel selected-card">
              <div className="practice-actions">
                <span className="studio-icon">
                  <ScanSearch size={20} />
                </span>
                <h2>召回依据</h2>
              </div>
              <h3>{card.scenario}</h3>
              <p className="muted">{card.anchors}</p>
              <div className="rank-grid">
                <div>
                  关键词排名<strong>{card.ranks.bm25 ? '#' + card.ranks.bm25 : '—'}</strong>
                </div>
                <div>
                  向量排名<strong>{card.ranks.dense ? '#' + card.ranks.dense : '—'}</strong>
                </div>
              </div>
              <div className="practice-actions">
                <Badge>{card.intent}题</Badge>
                <span>{result?.ms} ms</span>
              </div>
              <p className="studio-foot">
                <Layers3 size={15} />
                {result?.mode === 'bm25'
                  ? mode === 'hybrid'
                    ? '向量不可用 · 已改用 BM25'
                    : 'BM25'
                  : result?.encoder}
                {result?.mode === 'hybrid' ? ' · BM25 · RRF' : ''}
              </p>
            </div>
          )}
          <div className="panel studio-tip">
            <BookOpenCheck size={19} />
            <div>
              <h3>试着回答</h3>
              <p>说明你做了哪一步、为什么这样选，再给出能验证效果的数据或失败案例。</p>
            </div>
          </div>
        </aside>
      </div>
    </>
  )
}
