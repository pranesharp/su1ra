import { useEffect, useRef, useState } from 'react'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'

// /term — the user's own shell in the right pane. USER-ONLY by design:
// this pane is never a model tool; nothing the model writes can reach it.
// A real PTY (backend/ptyrunner) rendered with xterm; dies with the pane.
export default function TermPane({ width, onClose, startCwd }) {
  const boxRef = useRef(null)
  const termRef = useRef(null)
  const fitRef = useRef(null)
  const [dead, setDead] = useState(false)
  const [cwd, setCwd] = useState(startCwd || '')

  useEffect(() => {
    const term = new Terminal({
      fontFamily: 'ui-monospace, monospace',
      fontSize: 12.5,
      cursorBlink: true,
      theme: { background: 'rgba(0,0,0,0.35)' },
    })
    const fit = new FitAddon()
    term.loadAddon(fit)
    term.open(boxRef.current)
    termRef.current = term
    fitRef.current = fit

    const ctrl = new AbortController()
    let inputQueue = Promise.resolve()

    ;(async () => {
      try {
        const res = await fetch('/api/term/open', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ cwd: startCwd || '', cols: fit.proposeDimensions()?.cols || 80, rows: fit.proposeDimensions()?.rows || 24 }),
          signal: ctrl.signal,
        })
        if (!res.ok || !res.body) throw new Error(await res.text())
        const reader = res.body.getReader()
        const dec = new TextDecoder()
        let buf = ''
        for (;;) {
          const { done, value } = await reader.read()
          if (done) break
          buf += dec.decode(value, { stream: true })
          let nl
          while ((nl = buf.indexOf('\n')) >= 0) {
            const line = buf.slice(0, nl)
            buf = buf.slice(nl + 1)
            if (!line.trim()) continue
            let evt
            try { evt = JSON.parse(line) } catch { continue }
            if (evt.o) term.write(new TextDecoder().decode(Uint8Array.from(atob(evt.o), (c) => c.charCodeAt(0))))
            if (evt.cwd !== undefined) setCwd(evt.cwd)
            if (evt.error) { term.write(`\r\n\x1b[31m// ${evt.error}\x1b[0m\r\n`); setDead(true) }
            if (evt.exit !== undefined) { term.write(`\r\n\x1b[2m// shell exited (${evt.exit}) — /term to reopen\x1b[0m\r\n`); setDead(true) }
          }
        }
      } catch (err) {
        if (!ctrl.signal.aborted) {
          term.write(`\r\n\x1b[31m// terminal unavailable: ${err.message || err}\x1b[0m\r\n`)
          setDead(true)
        }
      }
    })()

    // serialize input so keystrokes keep order while fetches are in flight
    term.onData((data) => {
      inputQueue = inputQueue.then(async () => {
        try {
          await fetch('/api/term/input', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ text: data, cols: fit.proposeDimensions()?.cols || 0, rows: fit.proposeDimensions()?.rows || 0 }),
          })
        } catch { /* transient — the PTY is the source of truth */ }
      })
    })

    const fitNow = () => { try { fit.fit() } catch { /* hidden/mid-layout */ } }
    fitNow()
    const ro = new ResizeObserver(fitNow)
    ro.observe(boxRef.current)
    const onVis = () => fitNow()
    window.addEventListener('resize', onVis)

    return () => {
      ctrl.abort()
      ro.disconnect()
      window.removeEventListener('resize', onVis)
      fetch('/api/term/close', { method: 'POST' }).catch(() => {})
      term.dispose()
    }
  }, [startCwd])

  return (
    <section className="ide-pane" style={{ width }}>
      <header className="ide-head">
        <span className="ide-title">term{cwd ? ` — ${cwd}` : ''}</span>
        <button className="btn-ghost" onClick={onClose}>[ close ]</button>
      </header>
      <div className="term-body" ref={boxRef} style={{ flex: 1, minHeight: 0, padding: '4px 8px' }} />
      {dead && (
        <footer className="prompt-note" style={{ padding: '2px 10px 6px' }}>
          // session ended — /term to open a new one
        </footer>
      )}
    </section>
  )
}
