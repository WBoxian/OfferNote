import { useEffect, useState } from 'react'
import { CheckCircle2, CodeXml, Play, Terminal, TriangleAlert } from 'lucide-react'
import { api } from './api'
import { Badge, Button, PageHeading, Loading } from './components'
import { useWorkbench } from './context'

interface Task {
  title: string
  tag: string
  prompt: string
  example: string
  output: string
}
const languages = { python: 'Python 3', javascript: 'JavaScript', cpp: 'C++17', java: 'Java 17' }
type Language = keyof typeof languages
const seed = {
  python:
    'import sys\n\n# 从标准输入读取数据，向标准输出打印答案\nvalues = list(map(int, sys.stdin.buffer.read().split()))\n',
  cpp: '#include <iostream>\n#include <vector>\nusing namespace std;\n\nint main() {\n    int n; cin >> n;\n    // 在这里完成算法\n    return 0;\n}\n',
  javascript:
    "const data = require('fs').readFileSync(0, 'utf8').trim().split(/\\s+/).map(Number);\n\n// 在这里完成算法\n",
  java: 'import java.util.*;\n\npublic class Main {\n    public static void main(String[] args) {\n        Scanner in = new Scanner(System.in);\n        int n = in.nextInt();\n        // 在这里完成算法\n    }\n}\n',
}
const labels = {
  accepted: '通过全部用例',
  compile_error: '编译失败',
  runtime_error: '运行错误',
  time_limit: '运行超时',
  output_limit: '超出输出限制',
  wrong_answer: '答案有误',
}
interface Grade {
  seed: number
  passed: number
  total: number
  ms: number
  stress_ms?: number
  verdict: keyof typeof labels
  input?: string
  truncated?: boolean
  expected?: string
  actual?: string
  message?: string
}
export function Coding() {
  const { run, busy, setUnsaved } = useWorkbench()
  const [tasks, setTasks] = useState<Record<string, Task>>({})
  const [error, setError] = useState('')
  const [problem, setProblem] = useState('peak')
  const [language, setLanguage] = useState<Language>('python')
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [grade, setGrade] = useState<Grade>()
  const [lastSeed, setLastSeed] = useState<number>()
  const id = problem + '-' + language
  const source = drafts[id] ?? seed[language]
  useEffect(() => {
    api<Record<string, Task>>('/problems')
      .then(setTasks)
      .catch((e) => setError(e.message))
  }, [])
  useEffect(() => {
    setUnsaved(Object.keys(drafts).length > 0)
    return () => setUnsaved(false)
  }, [drafts, setUnsaved])
  function submit(seed?: number) {
    setGrade(undefined)
    run(async () => {
      const result = await api<Grade>('/submissions', 'POST', { language, problem, source, seed })
      setGrade(result)
      setLastSeed(result.seed)
    }, '正在独立容器中判题…')
  }
  const task = tasks[problem]
  return (
    <section className="studio">
      <PageHeading
        eyebrow="CODE PRACTICE"
        title="代码判题"
        description="使用标准输入输出。提交后在本机 Docker 中编译运行，按参考解核对结果。"
      >
        <Badge>本机执行 · 无网络</Badge>
      </PageHeading>
      {error ? (
        <p role="alert">{error}</p>
      ) : !task ? (
        <Loading text="正在载入题目…" />
      ) : (
        <div className="studio-split coding-grid">
          <aside className="studio-rail">
            <section className="panel problem-card">
              <div className="practice-actions">
                <span className="studio-icon">
                  <CodeXml size={19} />
                </span>
                <h2>选择题目</h2>
              </div>
              {Object.entries(tasks).map(([k, v], i) => (
                <button
                  key={k}
                  aria-pressed={k === problem}
                  disabled={!!busy}
                  onClick={() => {
                    setProblem(k)
                    setLastSeed(undefined)
                    setGrade(undefined)
                  }}
                >
                  <span>0{i + 1}</span>
                  {v.title}
                </button>
              ))}
            </section>
            <section className="panel selected-card">
              <Badge>{task.tag}</Badge>
              <h3>{task.title}</h3>
              <p>{task.prompt}</p>
              <p className="muted">
                1 ≤ n ≤ 20,000{problem === 'peak' ? '，1 ≤ k ≤ n' : ''}，元素为整数。
              </p>
              <div className="io-grid">
                {[
                  ['输入', task.example],
                  ['输出', task.output],
                ].map(([k, v]) => (
                  <div key={k}>
                    {k}
                    <pre>{v}</pre>
                  </div>
                ))}
              </div>
            </section>
          </aside>
          <section className="panel editor-card">
            <div className="studio-between">
              <h2>解题区</h2>
              <select
                aria-label="编程语言"
                disabled={!!busy}
                value={language}
                onChange={(e) => {
                  setLanguage(e.target.value as Language)
                  setGrade(undefined)
                }}
              >
                {Object.entries(languages).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </div>
            <textarea
              aria-label="源代码"
              maxLength={16000}
              autoCapitalize="off"
              spellCheck={false}
              disabled={!!busy}
              value={source}
              onChange={(e) => {
                setDrafts({ ...drafts, [id]: e.target.value })
                setGrade(undefined)
              }}
            />
            <div className="studio-between">
              <span>草稿仅保留在当前页面</span>
              <div className="practice-actions">
                {lastSeed != null && (
                  <Button
                    variant="secondary"
                    disabled={!source.trim() || !!busy}
                    onClick={() => submit(lastSeed)}
                  >
                    复跑上组用例
                  </Button>
                )}
                <Button disabled={!source.trim() || !!busy} onClick={() => submit()}>
                  <Play size={15} />
                  提交判题
                </Button>
              </div>
            </div>
            <div className={'judge-note ' + (grade?.verdict ?? '')} role="status">
              {grade ? (
                <>
                  {grade.verdict === 'accepted' ? (
                    <CheckCircle2 size={18} />
                  ) : (
                    <TriangleAlert size={18} />
                  )}
                  <div>
                    <strong>
                      {labels[grade.verdict]} · {grade.passed}/{grade.total}
                    </strong>
                    <p>
                      总耗时 {grade.ms} ms{' '}
                      {grade.stress_ms != null && ' · 大样本 ' + grade.stress_ms + ' ms'}
                      {' · 种子 ' + grade.seed}
                    </p>
                    {grade.message && <pre>{grade.message}</pre>}
                    {grade.input && (
                      <pre>
                        输入{grade.truncated ? '（前 320 个字符）' : ''} {grade.input}
                        {'\n'}期望 {grade.expected}
                        {'\n'}实际 {grade.actual || '无输出'}
                      </pre>
                    )}
                  </div>
                </>
              ) : (
                <>
                  <Terminal size={18} />
                  <div>
                    <strong>等待提交</strong>
                    <p>每题包含样例、边界、随机和压力用例。单个用例限时 2 秒。</p>
                  </div>
                </>
              )}
            </div>
          </section>
        </div>
      )}
    </section>
  )
}
