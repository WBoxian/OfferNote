import { useEffect, useRef, useState, type ReactNode } from 'react'
import {
  BookMarked,
  ChevronDown,
  CodeXml,
  Crosshair,
  FileText,
  House,
  Layers,
  Menu,
  Monitor,
  NotebookText,
  Plus,
  RefreshCw,
  Settings,
  X,
} from 'lucide-react'
import { useWorkbench } from './context'
import type { Page, WorkspaceSummary } from './types'

const sections = [
  ['overview', '准备概览', House],
  ['materials', '材料与岗位', FileText],
  ['interview', '模拟面试', Monitor],
  ['review', '复盘与复练', RefreshCw],
  ['library', '项目题库', Layers],
  ['coding', '代码判题', CodeXml],
  ['transcripts', '实战复盘', Crosshair],
  ['activity', '运行记录', NotebookText],
  ['settings', '模型与设置', Settings],
] as const
const narrow = window.matchMedia('(max-width: 920px)')

function Wordmark({ home }: { home: () => void }) {
  return (
    <button className="brand" aria-label="OfferNote 首页" onClick={home}>
      OfferNote<span>.</span>
    </button>
  )
}

interface ShellProps {
  page: Page
  workspaces: WorkspaceSummary[]
  connected: boolean | null
  recentTokens: number | null
  onCreate: () => void
  onSwitch: (id: string) => void
  children: ReactNode
}

export function Shell({
  page,
  workspaces,
  connected,
  recentTokens,
  onCreate,
  onSwitch,
  children,
}: ShellProps) {
  const { workspace, busy, navigate, mode, settings } = useWorkbench()
  const [mobile, setMobile] = useState(narrow.matches)
  const drawer = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const update = () => setMobile(narrow.matches)
    narrow.addEventListener('change', update)
    return () => narrow.removeEventListener('change', update)
  }, [])
  useEffect(() => {
    window.scrollTo(0, 0)
  }, [page, workspace?.id])
  function visit(next: Page) {
    drawer.current?.close()
    navigate(next)
  }
  const home = () => visit('overview')
  const links = (from: number, to: number) =>
    sections.slice(from, to).map(([id, name, Icon]) => (
      <button
        key={id}
        className="nav-item"
        aria-current={page === id ? 'page' : undefined}
        onClick={() => visit(id)}
      >
        <Icon />
        <span>{name}</span>
      </button>
    ))
  const local = connected === null ? '正在连接' : connected ? '本地已连接' : '本地已断开'
  const demos = workspaces.filter((w) => w.demo_role)
  const own = workspaces.filter((w) => !w.demo_role)
  const sidebar = (
    <aside className="sidebar">
      <div className="brand-row">
        <Wordmark home={home} />
        {mobile && (
          <button
            className="menu-icon"
            aria-label="关闭导航"
            onClick={() => drawer.current?.close()}
          >
            <X />
          </button>
        )}
      </div>
      <div className="workspace-picker">
        <BookMarked />
        <select
          aria-label="切换工作区"
          title={workspace?.name}
          disabled={!!busy}
          value={workspace?.id || ''}
          onChange={(e) => {
            drawer.current?.close()
            onSwitch(e.currentTarget.value)
          }}
        >
          <option value="" disabled>
            选择准备工作区
          </option>
          {demos.length > 0 && (
            <optgroup label="演示工作区">
              {demos.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name}
                </option>
              ))}
            </optgroup>
          )}
          {own.length > 0 && (
            <optgroup label="我的工作区">
              {own.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name}
                </option>
              ))}
            </optgroup>
          )}
        </select>
        <ChevronDown />
      </div>
      <button
        className="nav-item create-target"
        disabled={!!busy}
        onClick={() => {
          drawer.current?.close()
          onCreate()
        }}
      >
        <Plus />
        <span>新建准备目标</span>
      </button>
      <nav aria-label="面试准备">{links(0, 4)}</nav>
      <div className="nav-section-label">练习工具</div>
      <nav aria-label="练习工具">{links(4, 7)}</nav>
      <nav className="sidebar-bottom" aria-label="系统">
        {links(7, 9)}
      </nav>
    </aside>
  )
  return (
    <div className="app-shell">
      {mobile ? (
        <dialog
          className="nav-drawer"
          aria-label="工作台导航"
          ref={drawer}
          onClick={(e) => {
            if (e.target === e.currentTarget) drawer.current?.close()
          }}
        >
          {sidebar}
        </dialog>
      ) : (
        sidebar
      )}
      <div className="main-shell">
        <header className="topbar">
          {mobile ? (
            <div className="mobile-brand">
              <button
                className="menu-icon"
                aria-label="打开导航"
                aria-haspopup="dialog"
                onClick={() => drawer.current?.showModal()}
              >
                <Menu />
              </button>
              <Wordmark home={home} />
            </div>
          ) : (
            <div className="breadcrumb">
              <button onClick={home}>我的工作台</button>
              <span>/</span>
              <span>{sections.find((s) => s[0] === page)?.[1]}</span>
            </div>
          )}
          <div className="topbar-right">
            {!mobile && recentTokens != null && (
              <button
                className="token-counter"
                title="最近 100 条模型记录返回的用量，点击查看明细"
                onClick={() => visit('activity')}
              >
                {recentTokens.toLocaleString()} Token
              </button>
            )}
            <span className="local-status" role="status" aria-label={local} title={local}>
              <i className={connected ? 'online-dot' : 'offline-dot'} />
              <span>{local}</span>
            </span>
            <button
              className="mode-switch"
              title="新练习使用的模式，点击修改设置"
              onClick={() => visit('settings')}
            >
              <span>
                {mode === 'demo'
                  ? '离线模式'
                  : settings?.configured
                    ? settings.model
                    : '未配置模型'}
              </span>
              <ChevronDown />
            </button>
          </div>
        </header>
        <main key={page}>{children}</main>
      </div>
    </div>
  )
}
