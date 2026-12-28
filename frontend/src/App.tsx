import type { SourceSelection } from './context'
import { StopJob } from './stop-job'
import { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowRight, BriefcaseBusiness, X } from 'lucide-react'
import { Shell } from './shell'
import { readLocal, saveLocal } from './browser-storage'
import { clearNotes } from './notes'
import { api, connectionEvent } from './api'
import { Button, Loading } from './components'
import { Workbench } from './context'
import { ActivityPage, Review, SettingsPage } from './pages'
import { Overview } from './overview'
import { Onboarding } from './onboarding'
import { Library } from './library'
import { Coding } from './coding'
import { Transcripts } from './transcripts'
import { useWorkspaceSync } from './sync'
import { Materials } from './materials'
import { AgentInterview as Interview } from './agent-interview'
import type { Mode, Page, Settings, Workspace, WorkspaceSummary, RunEvent } from './types'

export default function App() {
  const [initializing, setInitializing] = useState(true)
  const [workspace, setWorkspace] = useState<Workspace | null>(null)
  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>([])
  const [settings, setSettings] = useState<Settings | null>(null)
  const [connected, setConnected] = useState<boolean | null>(null)
  const [recentTokens, setRecentTokens] = useState<number | null>(null)
  const [mode, chooseMode] = useState<Mode>('live')
  function setMode(next: Mode) {
    chooseMode(next)
    if (!saveLocal('offernote-offline', next === 'demo' ? '1' : null)) {
      setError('当前浏览器未能保存练习模式。下次启动请再次确认模式。')
    }
  }
  const [page, setPage] = useState<Page>('overview')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [sessionId, setSessionId] = useState('')
  const [newWorkspace, setNewWorkspace] = useState(false)
  const [name, setName] = useState('')
  const [role, setRole] = useState('Agent 应用开发工程师')
  const dialog = useRef<HTMLDialogElement>(null)
  const inFlight = useRef(false)
  const unsaved = useRef(false)
  useWorkspaceSync(workspace, unsaved, inFlight, updateWorkspace, setError)
  useEffect(() => {
    let active = true
    let checking = false
    const onConnection = (event: Event) => {
      if (active) setConnected((event as CustomEvent<boolean>).detail)
    }
    const check = async () => {
      if (checking) return
      checking = true
      try {
        const health = await api<{ status: string }>(
          '/health',
          'GET',
          undefined,
          AbortSignal.timeout(5000),
        )
        if (active) setConnected(health.status === 'ok')
      } catch {
        if (active) setConnected(false)
      } finally {
        checking = false
      }
    }
    window.addEventListener(connectionEvent, onConnection)
    window.addEventListener('focus', check)
    void check()
    const timer = window.setInterval(check, 15000)
    return () => {
      active = false
      window.clearInterval(timer)
      window.removeEventListener(connectionEvent, onConnection)
      window.removeEventListener('focus', check)
    }
  }, [])
  const setUnsaved = useCallback((value: boolean) => {
    unsaved.current = value
  }, [])
  function mayLeave() {
    return !unsaved.current || window.confirm('当前内容有未保存的修改，确定放弃这些修改？')
  }
  function navigate(next: Page) {
    if (next === page || mayLeave()) setPage(next)
  }
  useEffect(() => {
    const guard = (event: BeforeUnloadEvent) => {
      if (unsaved.current) {
        event.preventDefault()
        event.returnValue = ''
      }
    }
    window.addEventListener('beforeunload', guard)
    return () => window.removeEventListener('beforeunload', guard)
  }, [])

  useEffect(() => {
    let ignore = false
    setRecentTokens(null)
    if (workspace)
      api<RunEvent[]>(`/workspaces/${workspace.id}/events?model_only=true`)
        .then((events) => {
          if (!ignore)
            setRecentTokens(
              events.some((e) => e.tokens != null)
                ? events.reduce((n, e) => n + (e.tokens || 0), 0)
                : null,
            )
        })
        .catch(() => {
          /* 用量读取失败不影响面试流程。 */
        })
    return () => {
      ignore = true
    }
  }, [workspace?.id, workspace?.revision])

  async function refreshSettings() {
    setSettings(await api<Settings>('/settings'))
  }
  async function refreshList() {
    setWorkspaces(await api<WorkspaceSummary[]>('/workspaces'))
  }
  function updateWorkspace(item: Workspace) {
    setWorkspace(item)
    saveLocal('offernote-workspace', item.id)
    refreshList().catch(() => {
      /* The next load retries workspace discovery. */
    })
  }
  async function run(task: () => Promise<void>, label: string) {
    if (inFlight.current) return
    inFlight.current = true
    setBusy(label)
    setError('')
    try {
      await task()
    } catch (e) {
      setError(e instanceof Error ? e.message : '操作未完成，请重试。')
    } finally {
      inFlight.current = false
      setBusy('')
    }
  }
  useEffect(() => {
    let ignore = false
    const signal = AbortSignal.timeout(15000)
    Promise.all([
      api<WorkspaceSummary[]>('/workspaces', 'GET', undefined, signal),
      api<Settings>('/settings', 'GET', undefined, signal),
    ])
      .then(async ([list, config]) => {
        if (ignore) return
        setWorkspaces(list)
        setSettings(config)
        if (!config.configured || readLocal('offernote-offline') !== null) chooseMode('demo')
        const saved = readLocal('offernote-workspace')
        if (saved && !list.some((item) => item.id === saved) && /^[a-f0-9]{32}$/.test(saved)) {
          const restored = await api<{ workspace: Workspace }>(
            `/workspaces/${saved}/resume`,
            'POST',
            undefined,
            signal,
          ).catch(() => null)
          if (ignore) return
          if (restored) {
            updateWorkspace(restored.workspace)
            return
          }
        }
        const id = list.find((item) => item.id === saved)?.id || list[0]?.id
        if (id) {
          const item = await api<Workspace>(`/workspaces/${id}`, 'GET', undefined, signal)
          if (!ignore) {
            setWorkspace(item)
            saveLocal('offernote-workspace', id)
          }
        }
      })
      .catch((e) => {
        if (!ignore) setError(`无法连接本地服务：${e.message}。请确认后端已启动。`)
      })
      .finally(() => {
        if (!ignore) setInitializing(false)
      })
    return () => {
      ignore = true
    }
  }, [])
  useEffect(() => {
    if (newWorkspace) dialog.current?.showModal()
    else dialog.current?.close()
  }, [newWorkspace])

  if (initializing)
    return (
      <main className="onboarding" role="status">
        <Loading text="正在加载工作区…" />
      </main>
    )

  const effectiveMode = workspace?.demo_role ? 'live' : mode

  function startInterview(
    focus: 'all' | 'weak' = 'all',
    count = workspace?.demo_role === 'development' ? 4 : 12,
    sourceSessionId?: string,
    maxTopicTurns = 6,
    demonstration = false,
    selectedSources?: SourceSelection,
  ) {
    if (!workspace) return
    const guided = workspace.demo_role === 'development' || demonstration
    run(
      async () => {
        if (guided && (!workspace.analysis || workspace.analysis.mode !== 'live')) {
          updateWorkspace(
            await api<Workspace>(`/workspaces/${workspace.id}/analyze`, 'POST', { mode: 'live' }),
          )
        }
        const item = await api<Workspace>(`/workspaces/${workspace.id}/sessions`, 'POST', {
          mode: effectiveMode,
          demonstration: guided,
          selected_sources: selectedSources,
          focus,
          count,
          source_session_id: sourceSessionId,
          max_topic_turns: maxTopicTurns,
        })
        updateWorkspace(item)
        setSessionId(item.sessions.at(-1)!.id)
        setPage('interview')
      },
      focus === 'weak' ? '正在规划弱项复练问题…' : '正在围绕经历规划面试问题…',
    )
  }
  function loadDemo() {
    run(async () => {
      const item = await api<Workspace>('/workspaces/demo', 'POST')
      updateWorkspace(item)
      setSessionId('')
      setPage('overview')
    }, '正在创建演示工作区…')
  }

  function createWorkspace() {
    if (!mayLeave()) return
    setName('')
    setNewWorkspace(true)
  }
  function switchWorkspace(id: string) {
    if (!id || !mayLeave()) return
    run(async () => {
      updateWorkspace(await api<Workspace>(`/workspaces/${id}`))
      setSessionId('')
      setPage('overview')
    }, '正在加载工作区…')
  }
  function deleteWorkspace() {
    if (
      !workspace ||
      !mayLeave() ||
      !window.confirm(
        `删除“${workspace.name}”及材料、面试记录、日志和本浏览器中的笔记？此操作无法恢复。`,
      )
    )
      return
    run(async () => {
      await api(`/workspaces/${workspace.id}`, 'DELETE')
      const cleared = clearNotes(workspace.id)
      saveLocal('offernote-workspace', null)
      if (!cleared) setError('已删除工作区，无法清除浏览器中的笔记。请检查本站存储权限。')
      setWorkspace(null)
      setSessionId('')
      setPage('overview')
      await refreshList()
    }, '正在删除工作区…')
  }

  const pages = {
    overview: <Overview key={workspace?.id} />,
    materials: <Materials />,
    interview: <Interview />,
    review: <Review />,
    library: <Library />,
    coding: <Coding />,
    transcripts: <Transcripts key={workspace?.id} />,
    activity: <ActivityPage />,
    settings: <SettingsPage onDelete={deleteWorkspace} />,
  }
  return (
    <Workbench.Provider
      value={{
        workspace,
        settings,
        mode: effectiveMode,
        setMode,
        busy,
        navigate,
        setUnsaved,
        updateWorkspace,
        run,
        startInterview,
        sessionId,
        setSessionId,
        refreshSettings,
      }}
    >
      <Shell
        page={page}
        workspaces={workspaces}
        connected={connected}
        recentTokens={recentTokens}
        onCreate={createWorkspace}
        onSwitch={switchWorkspace}
      >
        {error && (
          <div className="error-banner" role="alert">
            <span>{error}</span>
            <button aria-label="关闭错误提示" onClick={() => setError('')}>
              <X size={17} />
            </button>
          </div>
        )}
        {!workspace && page !== 'settings' ? (
          <Onboarding busy={busy} loadDemo={loadDemo} onCreate={createWorkspace} />
        ) : (
          pages[page]
        )}
      </Shell>
      {busy && (
        <div className="operation-toast" role="status">
          <Loading text={busy} />
          {workspace && <StopJob workspace={workspace.id} />}
        </div>
      )}
      <dialog ref={dialog} className="create-dialog" onCancel={() => setNewWorkspace(false)}>
        <form
          onSubmit={(e) => {
            e.preventDefault()
            run(async () => {
              const item = await api<Workspace>('/workspaces', 'POST', {
                name,
                role,
              })
              updateWorkspace(item)
              setSessionId('')
              setPage('materials')
              setNewWorkspace(false)
            }, '正在创建工作区…')
          }}
        >
          <div className="dialog-heading">
            <div className="dialog-icon">
              <BriefcaseBusiness size={21} />
            </div>
            <button type="button" aria-label="关闭新建窗口" onClick={() => setNewWorkspace(false)}>
              <X size={19} />
            </button>
          </div>
          <h2>新建准备目标</h2>
          <p>每个目标独立保存材料、面试记录与复盘。</p>
          <label>
            工作区名称
            <input
              autoFocus
              required
              maxLength={80}
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="例如：秋招 · Agent 开发"
            />
          </label>
          <label>
            目标岗位
            <input
              required
              maxLength={120}
              value={role}
              onChange={(e) => setRole(e.target.value)}
              placeholder="例如：Agent 应用开发工程师"
            />
          </label>
          <div className="dialog-actions">
            <Button variant="secondary" onClick={() => setNewWorkspace(false)}>
              取消
            </Button>
            <Button type="submit" disabled={!!busy || !name.trim() || !role.trim()}>
              创建工作区
              <ArrowRight size={15} />
            </Button>
          </div>
        </form>
      </dialog>
    </Workbench.Provider>
  )
}
