import {
  ArrowRight,
  ArrowUpRight,
  Check,
  ChevronRight,
  FileText,
  MessageSquareText,
  Play,
  ShieldCheck,
  Sparkles,
  Target,
} from 'lucide-react'
import { api, dateLabel } from './api'
import { Badge, Button, PageHeading, Panel } from './components'
import { useWorkbench } from './context'
import type { Session, Workspace } from './types'

export function DemonstrationIntro() {
  const {
    workspace: w,
    settings,
    busy,
    navigate,
    startInterview,
    setSessionId,
    run,
    updateWorkspace,
    setMode,
  } = useWorkbench()
  if (w?.demo_role !== 'development') return null
  const active = [...w.sessions].reverse().find((s) => s.demonstration && s.status !== 'completed')
  return (
    <Panel
      title="用一份虚构项目，试跑面试流程"
      description="选择离线练习自己作答，或连接模型观看多轮问答与独立评审。"
    >
      <div className="practice-actions">
        <Button
          disabled={!!busy}
          onClick={() =>
            run(async () => {
              const item = await api<Workspace>('/practice', 'POST')
              setMode('demo')
              updateWorkspace(item)
              setSessionId('')
              navigate('interview')
            }, '正在准备离线练习…')
          }
        >
          <Play size={15} />
          离线练习
        </Button>
        <Button
          variant="secondary"
          disabled={!!busy}
          onClick={() => {
            if (!settings?.configured) {
              navigate('settings')
              return
            }
            if (active) {
              setSessionId(active.id)
              navigate(active.status === 'active' ? 'interview' : 'review')
            } else startInterview('all', 4, undefined, 3, true)
          }}
        >
          <Sparkles size={16} />
          {!settings?.configured
            ? '先配置真实模型'
            : active
              ? '继续真实示范'
              : '开始真实示范（4轮）'}
        </Button>
        <span className="muted small">离线练习使用固定规则，模型示范会产生 API 用量。</span>
      </div>
    </Panel>
  )
}

export function Overview() {
  const {
    workspace: w,
    navigate,
    busy,
    startInterview,
    run,
    updateWorkspace,
    mode,
  } = useWorkbench()
  if (!w) return null
  const a = w.analysis
  const finished = w.sessions.filter((s) => s.status === 'completed')
  const turns = w.sessions.flatMap((s) => s.turns)
  const evidence = a?.requirements.filter((r) => r.evidence_verified).length || 0
  const weak = [...new Set(finished.flatMap((s) => s.report?.weak_topics || []))]
  const analyze = () =>
    run(async () => {
      updateWorkspace(await api<Workspace>(`/workspaces/${w.id}/analyze`, 'POST', { mode }))
      navigate('materials')
    }, '正在核对经历与岗位证据…')
  return (
    <>
      <PageHeading
        eyebrow="PREPARATION"
        title="面试准备概览"
        description="从岗位要求定位证据，围绕你的项目练习追问。"
      >
        <Button variant="secondary" onClick={() => navigate('materials')}>
          <FileText size={16} />
          管理材料
        </Button>
        <Button disabled={!!busy || !a} onClick={() => startInterview()}>
          <Play size={15} />
          开始模拟面试
        </Button>
      </PageHeading>
      <DemonstrationIntro />
      <section className="welcome-banner">
        <div>
          <span className="banner-label">
            <span className="live-dot" />
            当前准备目标
          </span>
          <h2>{w.role}</h2>
          <p>从经历出发，找到证据，练好下一次表达。</p>
          <button className="text-button" onClick={() => navigate('materials')}>
            查看岗位与简历 <ArrowUpRight size={16} />
          </button>
        </div>
        <div className="banner-art" aria-hidden="true">
          <div className="orbit orbit-one" />
          <div className="orbit orbit-two" />
          <div className="art-card">
            <ShieldCheck size={27} />
            <span>真实经历</span>
            <strong>清晰表达</strong>
            <span className="art-line" />
            <span className="art-line short" />
          </div>
          <span className="art-spark">✦</span>
          <span className="art-dot" />
        </div>
      </section>
      <div className="stats-grid">
        {[
          {
            icon: FileText,
            number: `${Number(!!w.resume) + Number(!!w.job)}`,
            label: '准备材料',
            detail: '简历与目标岗位',
            color: 'blue',
          },
          {
            icon: ShieldCheck,
            number: `${evidence}`,
            label: '相关原文证据',
            detail: a ? `已整理 ${a.requirements.length} 条岗位要求` : '先完成一次证据分析',
            color: 'violet',
          },
          {
            icon: MessageSquareText,
            number: `${finished.length}`,
            label: '已完成面试',
            detail: `累计回答 ${turns.length} 道问题`,
            color: 'green',
          },
          {
            icon: Target,
            number: `${weak.length}`,
            label: '待复练主题',
            detail: '来自已完成面试的反馈',
            color: 'orange',
          },
        ].map((s) => (
          <div className="stat-card" key={s.label}>
            <div className={`stat-icon ${s.color}`}>
              <s.icon size={19} />
            </div>
            <span className="stat-label">{s.label}</span>
            <strong>
              {s.number}
              <small>{s.label.includes('面试') ? '场' : '项'}</small>
            </strong>
            <p>{s.detail}</p>
          </div>
        ))}
      </div>
      <div className="dashboard-grid">
        <Panel
          title="你的准备路径"
          description="从材料到复练，循序渐进。"
          action={
            <span className="muted small">
              {Number(!!w.resume && !!w.job) + Number(!!a) + Number(finished.length > 0)} / 3 已完成
            </span>
          }
        >
          {[
            {
              title: '整理你的真实经历',
              text: '保存简历和目标 JD，检查数字、日期与职责。',
              done: !!w.resume && !!w.job,
              action: () => navigate('materials'),
              cta: '整理材料',
            },
            {
              title: '找出准备重点',
              text: '看岗位缺口、补充证据，再确定优先练习主题。',
              done: !!a,
              action: a ? () => navigate('materials') : analyze,
              cta: a ? '查看准备重点' : '分析材料',
            },
            {
              title: '把经历讲清楚',
              text: '一次一问，基于回答追问，再针对弱项复练。',
              done: finished.length > 0,
              action: () => startInterview(),
              cta: '开始练习',
            },
          ].map((step, i) => (
            <div className="path-step" key={step.title}>
              <span className={`step-index ${step.done ? 'done' : ''}`}>
                {step.done ? <Check size={15} /> : `0${i + 1}`}
              </span>
              <div>
                <h3>{step.title}</h3>
                <p>{step.text}</p>
              </div>
              <button
                disabled={!!busy || (i > 0 && (!w.resume || !w.job)) || (i === 2 && !a)}
                className="text-button"
                onClick={step.action}
              >
                {step.cta}
                <ChevronRight size={14} />
              </button>
            </div>
          ))}
        </Panel>
        <Panel
          title="下一步，练得更具体"
          description="让项目经历经得起进一步追问。"
          className="coach-panel"
        >
          <div className="coach-icon">
            <Sparkles size={22} />
          </div>
          <h3>从“我用过”，到“我为什么这样做”。</h3>
          <p>
            准备一个具体案例，讲清个人动作、技术取舍和验证结果。真实的细节，比堆叠术语更有说服力。
          </p>
          <div className="mini-tags">
            <span>个人边界</span>
            <span>实现细节</span>
            <span>结果证据</span>
          </div>
          <button className="text-button" onClick={() => navigate('materials')}>
            查看我的准备重点
            <ArrowRight size={15} />
          </button>
        </Panel>
      </div>
      <Panel
        title="最近的练习"
        description="每次回答与反馈都会留在这里。"
        action={
          <button className="text-button" onClick={() => navigate('review')}>
            全部复盘
            <ArrowRight size={14} />
          </button>
        }
      >
        {!w.sessions.length ? (
          <div className="inline-empty">
            <MessageSquareText size={21} />
            <div>
              <strong>还没有面试记录</strong>
              <p>先核对材料，再开启第一场模拟面试。</p>
            </div>
            <span className="muted small">不急，从一次回答开始。</span>
          </div>
        ) : (
          w.sessions
            .slice()
            .reverse()
            .slice(0, 3)
            .map((s) => <SessionRow session={s} key={s.id} />)
        )}
      </Panel>
    </>
  )
}

function SessionRow({ session: s }: { session: Session }) {
  const { setSessionId, navigate } = useWorkbench()
  return (
    <button
      className="session-row"
      onClick={() => {
        setSessionId(s.id)
        navigate(s.status === 'active' ? 'interview' : 'review')
      }}
    >
      <div className="session-icon">
        <MessageSquareText size={18} />
      </div>
      <div>
        <strong>
          {s.demonstration
            ? '真实模型示范面试'
            : s.focus === 'weak'
              ? '弱项专项复练'
              : '项目经历模拟面试'}
        </strong>
        <p>
          {dateLabel(s.created_at)} · {s.mode === 'demo' ? '演示模式' : '真实模型'}
        </p>
      </div>
      <span className="muted small">
        {s.turns.length} / {s.budget?.total_turns || s.questions.length} 轮
      </span>
      <Badge status={s.status === 'completed' ? 'supported' : 'partial'}>
        {s.status === 'completed' ? '已复盘' : s.status === 'awaiting_report' ? '评审中' : '进行中'}
      </Badge>
      <ChevronRight size={16} />
    </button>
  )
}
