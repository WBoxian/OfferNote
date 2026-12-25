import { ArrowRight, Sparkles, Plus, FileText, MessageSquareText, ShieldCheck } from 'lucide-react'
import { Button } from './components'

export function Onboarding({
  onCreate,
  loadDemo,
  busy,
}: {
  onCreate: () => void
  loadDemo: () => void
  busy: string
}) {
  return (
    <div className="onboarding">
      <div className="onboarding-label">
        <Sparkles size={14} />A LITTLE PREPARATION. A BIG NEXT STEP.
      </div>
      <h1>
        把经历讲清楚，
        <br />
        <span>向下一次机会出发。</span>
      </h1>
      <p>
        整理简历与岗位，核对真实证据。
        <br />
        从一次有针对性的追问开始，练好属于你的表达。
      </p>
      <div className="onboarding-actions">
        <Button disabled={!!busy} onClick={onCreate}>
          <Plus size={17} />
          创建我的准备目标
        </Button>
        <Button variant="secondary" disabled={!!busy} onClick={loadDemo}>
          体验演示工作区
          <ArrowRight size={16} />
        </Button>
      </div>
      <div className="onboarding-steps">
        {[
          [FileText, '整理材料', '保留简历与 JD 原文'],
          [ShieldCheck, '核对证据', '找到经历与岗位的联系'],
          [MessageSquareText, '逐题练习', '把反馈变成下一步行动'],
        ].map(([Icon, title, text]) => {
          const I = Icon as typeof FileText
          return (
            <div key={String(title)}>
              <I size={22} />
              <strong>{String(title)}</strong>
              <span>{String(text)}</span>
            </div>
          )
        })}
      </div>
      <div className="onboarding-foot">
        <ShieldCheck size={14} />
        材料在本机保存 · 无需登录 · 真实示范需配置模型
      </div>
    </div>
  )
}
