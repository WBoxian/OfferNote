import { useEffect, useImperativeHandle, useRef, useState, type Ref } from 'react'
import { readLocal, saveLocal } from './browser-storage'
import { Pencil } from 'lucide-react'
import { useWorkbench } from './context'

const prefix = (workspace: string) => 'offernote:notes:' + workspace + ':'

export function clearNotes(workspace: string) {
  try {
    for (const key of Object.keys(localStorage)) {
      if (key.startsWith(prefix(workspace))) localStorage.removeItem(key)
    }
    return true
  } catch {
    return false
  }
}

export type NoteEditor = { append: (entry: string) => void }

interface NoteProps {
  workspace: string
  session?: string
  ref?: Ref<NoteEditor>
}

export function Notebook({ workspace, session, ref }: NoteProps) {
  const storageKey = prefix(workspace) + (session || 'prep')
  return <Sheet key={storageKey} storageKey={storageKey} review={!!session} ref={ref} />
}

function Sheet({
  storageKey,
  review,
  ref,
}: {
  storageKey: string
  review: boolean
  ref?: Ref<NoteEditor>
}) {
  const title = review ? '复盘笔记' : '准备笔记'
  const editor = useRef<HTMLTextAreaElement>(null)
  const [initial] = useState(() => readLocal(storageKey))
  const [note, setNote] = useState(initial || '')
  const [error, setError] = useState('')
  const { setUnsaved } = useWorkbench()
  useEffect(() => {
    setUnsaved(Boolean(error))
    return () => setUnsaved(false)
  }, [error, setUnsaved])
  useEffect(() => {
    if (initial === undefined) return
    function sync(event: StorageEvent) {
      if (event.storageArea === localStorage && (event.key === storageKey || event.key === null)) {
        if (!error) setNote(event.newValue || '')
      }
    }
    window.addEventListener('storage', sync)
    return () => window.removeEventListener('storage', sync)
  }, [storageKey, error, initial])
  function write(value: string) {
    setNote(value)
    const saved = initial !== undefined && saveLocal(storageKey, value || null)
    setError(saved ? '' : '未能保存，请在离开前复制笔记。')
  }
  useImperativeHandle(ref, () => ({
    append(entry) {
      if (!note.includes(entry)) write([note.trimEnd(), entry].filter(Boolean).join('\n\n'))
      requestAnimationFrame(() => {
        const el = editor.current
        if (!el) return
        el.focus()
        const at = el.value.indexOf(entry)
        if (at >= 0) el.setSelectionRange(at + entry.length, at + entry.length)
        el.scrollTop = el.scrollHeight
      })
    },
  }))
  return (
    <section className="notebook">
      <div className="chapter-title">
        <h2>{title}</h2>
        <span title="仅保存在当前浏览器，不发送给模型">
          <Pencil />
          {error || initial === undefined ? '仅本页暂存' : '本地保存'}
        </span>
      </div>
      <textarea
        aria-label={title}
        ref={editor}
        value={note}
        onChange={(e) => write(e.currentTarget.value)}
        placeholder={review ? '下次回答时，我会…' : '记下要补充的项目细节…'}
      />
      {error && <p role="alert">{error}</p>}
    </section>
  )
}
