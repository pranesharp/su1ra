import { useCallback, useEffect, useState } from 'react'

const TABS = [
  ['builtins', 'built-ins'],
  ['tools', 'tools'],
  ['mcp', 'mcp'],
  ['skills', 'skills'],
]

const TIER_LABEL = {
  everywhere: 'casual + build',
  build: 'build only',
  rail: 'locked',
}

function BuiltinRow({ row, onToggle }) {
  return (
    <label className={`ext-row${row.disabled ? ' off' : ''}`} title={row.description}>
      <input
        type="checkbox"
        checked={!row.disabled}
        onChange={() => onToggle(row)}
      />
      <div className="ext-body">
        <div className="ext-name">
          {row.id}
          <b className="ext-tier">{TIER_LABEL[row.tier] || row.tier}</b>
        </div>
        <div className="ext-desc">{row.description}</div>
      </div>
    </label>
  )
}

export default function ExtensionsModal({ onClose, onSave }) {
  const [tab, setTab] = useState('builtins')
  const [rows, setRows] = useState([])
  const [disabled, setDisabled] = useState([])
  const [loading, setLoading] = useState(true)
  const [loadErr, setLoadErr] = useState('')
  const [saveState, setSaveState] = useState('saved')
  const [msg, setMsg] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setLoadErr('')
    try {
      const r = await fetch('/api/extensions/builtins')
      if (!r.ok) throw new Error(`HTTP ${r.status}`)
      const d = await r.json()
      setRows(Array.isArray(d.builtins) ? d.builtins : [])
      setDisabled(Array.isArray(d.disabled) ? d.disabled : [])
    } catch (err) {
      setLoadErr(err.message || 'could not load built-ins')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { load() }, [load])

  useEffect(() => {
    function onKey(e) {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  async function toggle(row) {
    if (!row.can_disable) return
    const next = row.disabled
      ? disabled.filter((id) => id !== row.id)
      : [...disabled, row.id].sort()
    const prev = disabled
    setDisabled(next)
    setRows((rs) => rs.map((r) => (r.id === row.id ? { ...r, disabled: !row.disabled } : r)))
    setSaveState('saving')
    setMsg('')
    try {
      await onSave({ disabledTools: next })
      setSaveState('saved')
      setMsg(`// ${row.id} ${row.disabled ? 're-enabled' : 'disabled'} — applies from the next message`)
    } catch (err) {
      setDisabled(prev)
      setRows((rs) => rs.map((r) => (r.id === row.id ? { ...r, disabled: row.disabled } : r)))
      setSaveState('error')
      setMsg(`// save failed: ${err.message || 'invalid'}`)
    }
  }

  const tools = rows.filter((r) => r.kind === 'tool')
  const rails = rows.filter((r) => r.kind === 'rail')
  const everywhere = tools.filter((r) => r.tier === 'everywhere')
  const buildOnly = tools.filter((r) => r.tier === 'build')

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal modal-ext" onClick={(e) => e.stopPropagation()}>
        <div className="ext-sticky">
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <h2 style={{ margin: 0 }}>Extensions</h2>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <span className="prompt-note" style={{ margin: 0 }}>
                {saveState === 'saving' ? '// saving...' : saveState === 'error' ? '// save failed' : '// autosaved'}
              </span>
              <button className="btn-ghost" onClick={onClose}>[ close ]</button>
            </div>
          </div>
          <div className="ext-tabs">
            {TABS.map(([id, label]) => (
              <button
                key={id}
                className={`ext-tab${tab === id ? ' on' : ''}`}
                onClick={() => setTab(id)}
              >
                [ {label} ]
              </button>
            ))}
          </div>
        </div>

        <div className="ext-content">
          {tab === 'builtins' && (
            <>
              <p className="prompt-note">
                // built-in tools the model can call. toggle one off to remove it from the offered
                toolset and the prompt guidance — a model that calls it anyway is refused.
              </p>
              {msg && <p className="prompt-note ext-msg">{msg}</p>}
              {loading && <p className="prompt-note">// loading built-ins...</p>}
              {loadErr && (
                <p className="ctx-warn">
                  // {loadErr}{' '}
                  <button className="btn-ghost" onClick={load}>[ retry ]</button>
                </p>
              )}
              {!loading && !loadErr && (
                <>
                  <div className="ext-section">casual + build — read/compute (sandboxed)</div>
                  {everywhere.map((r) => <BuiltinRow key={r.id} row={r} onToggle={toggle} />)}
                  <div className="ext-section">build only — workspace + artifact builders</div>
                  {buildOnly.map((r) => <BuiltinRow key={r.id} row={r} onToggle={toggle} />)}
                  <div className="ext-section">always on — safety rails (cannot be disabled)</div>
                  {rails.map((r) => (
                    <div key={r.id} className="ext-row locked" title={r.description}>
                      <div className="ext-lock">▣</div>
                      <div className="ext-body">
                        <div className="ext-name">
                          {r.id}
                          <b className="ext-tier">{TIER_LABEL.rail}</b>
                        </div>
                        <div className="ext-desc">{r.description}</div>
                      </div>
                    </div>
                  ))}
                </>
              )}
            </>
          )}

          {tab === 'tools' && (
            <p className="prompt-note">
              // custom tools (your own functions) — not built yet (Phase 1).
              DATA_DIR/extensions/tools/&lt;name&gt;/manifest.json + a script.
            </p>
          )}
          {tab === 'mcp' && (
            <p className="prompt-note">
              // MCP servers — not built yet (Phase 2). DATA_DIR/extensions/mcp.json.
            </p>
          )}
          {tab === 'skills' && (
            <p className="prompt-note">
              // skills packs — not built yet (Phase 3).
              DATA_DIR/extensions/skills/&lt;name&gt;/SKILL.md.
            </p>
          )}
        </div>
      </div>
    </div>
  )
}
