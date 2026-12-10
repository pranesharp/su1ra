import { useEffect, useRef, useState } from 'react'

// One-click llama.cpp installer — the openai_compat engine's [ install ]
// path. Same streaming contract + troubleshooting bridge as OllamaSetup's
// ollama installer; the backend picks the release build from the user's
// hardware (NVIDIA->cuda(win)/vulkan(linux), Arc/Radeon->vulkan, iGPU with
// >=8GB RAM->vulkan, else cpu) and says the reason in the button line.
export default function LlamaCppInstall({ onInstalled, launchMsg }) {
  const [plan, setPlan] = useState(null)
  const [busy, setBusy] = useState(false)
  const [progress, setProgress] = useState(null)
  const [error, setError] = useState('')
  const [done, setDone] = useState(false)
  const [trouble, setTrouble] = useState(false)
  const ctrl = useRef(null)

  useEffect(() => {
    let live = true
    fetch('/api/provider/launch/options')
      .then((r) => r.json())
      .then((o) => { if (live) setPlan(o.install || null) })
      .catch(() => {})
    return () => { live = false }
  }, [])

  async function install() {
    setBusy(true)
    setError('')
    setProgress(null)
    const watchdog = setTimeout(() => { try { ctrl.current?.abort() } catch { /* handled below */ } }, 45000)
    let failed = ''
    try {
      const res = await fetch('/api/engine/install/llamacpp', { method: 'POST', signal: ctrl.current?.signal })
      if (!res.ok || !res.body) {
        failed = `install request failed: HTTP ${res.status}`
      } else {
        const reader = res.body.getReader()
        const dec = new TextDecoder()
        let buf = ''
        for (;;) {
          const { done: d, value } = await reader.read()
          if (d) break
          buf += dec.decode(value, { stream: true })
          let nl
          while ((nl = buf.indexOf('\n')) >= 0) {
            const evt = JSON.parse(buf.slice(0, nl))
            buf = buf.slice(nl + 1)
            if (evt.error) { failed = evt.error; setProgress(null) }
            else if (evt.ok) { setProgress(null); setDone(true); onInstalled?.() }
            else if (evt.pct !== undefined) setProgress({ pct: evt.pct, got: evt.got, total: evt.total })
            else if (evt.status) setProgress((p) => ({ ...(p || {}), phase: evt.status, pct: /extract|checking|downloading|detect/.test(evt.status) ? (evt.status.startsWith('downloading') ? 0 : null) : p?.pct }))
          }
        }
      }
    } catch (e) {
      if (!e.message?.includes('aborted')) failed = e.message
    } finally {
      clearTimeout(watchdog)
    }
    setBusy(false)
    if (failed) {
      setTrouble(true)
      setError(failed)
    }
  }

  if (done) {
    return <p className="prompt-note" style={{ margin: 0 }}>// llama.cpp installed — [ start llama-server ] is live above</p>
  }

  return (
    <div className="launch-quick">
      <button className="btn-accent" onClick={install} disabled={busy || !plan}>
        {busy ? '[ installing... ]' : `[ install llama.cpp${plan ? ' — ' + plan.build + ' build' : ''} ]`}
      </button>
      {plan && <p className="prompt-note" style={{ margin: 0 }}>// for your hardware: {plan.reason}</p>}
      {progress && (
        <p className="prompt-note" style={{ margin: 0 }}>
          {progress.pct !== undefined ? `// ${progress.pct}% of ${(progress.total / 2**20).toFixed(0)} MB` : `// ${progress.phase || 'working...'}`}
        </p>
      )}
      {error && (
        <p className="prompt-note" style={{ margin: 0 }}>
          {trouble ? '// retrying/checking — ' : ''}{error}
          {!busy && <button className="btn-ghost" onClick={install}>[ try again ]</button>}
        </p>
      )}
      {launchMsg && <p className="prompt-note" style={{ margin: 0 }}>{launchMsg}</p>}
    </div>
  )
}
