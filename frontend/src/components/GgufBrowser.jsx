import { useEffect, useState } from 'react'

// Model file browser — a real folder/drive browser for .gguf files.
// Backend: GET /api/provider/gguf/browse?path= (roots when empty),
//          GET /api/provider/gguf/search?root=&q= (recursive search).
// Used by the llama.cpp launcher in SettingsModal and EngineIntro.
function fmtSize(n) {
  if (!n) return ''
  const g = n / 1073741824
  if (g >= 1) return `${g.toFixed(1)} GiB`
  return `${(n / 1048576).toFixed(0)} MiB`
}

export default function GgufBrowser({ onPick, onClose, initialPath = '' }) {
  const [data, setData] = useState(null)
  const [path, setPath] = useState(initialPath)
  const [searchRoot, setSearchRoot] = useState('')
  const [query, setQuery] = useState('')
  const [results, setResults] = useState(null)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')

  async function load(p) {
    setBusy('browse')
    setError('')
    try {
      const r = await fetch(`/api/provider/gguf/browse?path=${encodeURIComponent(p || '')}`)
      const j = await r.json()
      setData(j)
      setPath(j.path || '')
      if (j.error) setError(j.error)
    } catch (e) {
      setError(e.message)
    }
    setBusy('')
  }

  useEffect(() => { load(initialPath) }, [])

  async function search(root) {
    const r0 = (root || searchRoot || '').trim()
    if (!r0) { setError('pick a drive or folder to search'); return }
    setBusy('search')
    setError('')
    try {
      const r = await fetch(`/api/provider/gguf/search?root=${encodeURIComponent(r0)}&q=${encodeURIComponent(query.trim())}`)
      const j = await r.json()
      setResults(j)
      if (j.error) setError(j.error)
    } catch (e) {
      setError(e.message)
    }
    setBusy('')
  }

  const roots = data?.roots || []
  const dirs = data?.dirs || []
  const files = data?.files || []

  return (
    <div className="gguf-browser">
      <div className="gguf-head">
        <span className="hub-title">pick a model file (.gguf)</span>
        <button className="btn-ghost" onClick={onClose}>[ close ]</button>
      </div>

      <div className="gguf-row">
        <span className="prompt-note" style={{ margin: 0 }}>drives</span>
        {roots.map((r) => (
          <button key={r} className="btn-ghost" onClick={() => { setResults(null); load(r) }}>{r}</button>
        ))}
      </div>

      <div className="gguf-row">
        <button className="btn-ghost" disabled={!data?.parent} onClick={() => { setResults(null); load(data.parent) }}>[ up ]</button>
        <input
          type="text"
          spellCheck={false}
          value={path}
          onChange={(e) => setPath(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') { setResults(null); load(path) } }}
          placeholder="folder path (e.g. E:\\models)"
          style={{ flex: 1 }}
        />
        <button className="btn-ghost" onClick={() => { setResults(null); load(path) }} disabled={busy === 'browse'}>[ go ]</button>
      </div>

      <div className="gguf-row">
        <input
          type="text"
          spellCheck={false}
          value={searchRoot}
          onChange={(e) => setSearchRoot(e.target.value)}
          placeholder="search root (e.g. E:\\)"
          style={{ width: 180 }}
        />
        <input
          type="text"
          spellCheck={false}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') search() }}
          placeholder="filename contains..."
          style={{ flex: 1 }}
        />
        <button className="btn-accent" onClick={() => search()} disabled={busy === 'search'}>
          {busy === 'search' ? '[ ... ]' : '[ search ]'}
        </button>
      </div>

      {error && <p className="setup-err">// {error}</p>}

      {results ? (
        <div className="gguf-list">
          <div className="prompt-note" style={{ margin: 0 }}>
            // {results.results.length} match{results.results.length === 1 ? '' : 'es'} under {results.root}{results.truncated ? ' (truncated)' : ''}
          </div>
          {results.results.map((f) => (
            <button key={f.path} className="gguf-item" title={f.path} onClick={() => onPick?.(f.path)}>
              <span className="gguf-name">{f.name}</span>
              <span className="gguf-meta">{fmtSize(f.size)}{f.kind !== 'model' ? ` · ${f.kind}` : ''}</span>
            </button>
          ))}
          <button className="btn-ghost" onClick={() => setResults(null)}>[ back to folders ]</button>
        </div>
      ) : (
        <div className="gguf-list">
          {dirs.map((d) => (
            <button key={d.path} className="gguf-item" title={d.path} onClick={() => load(d.path)}>
              <span className="gguf-name">▸ {d.name}</span>
            </button>
          ))}
          {files.map((f) => (
            <button key={f.path} className="gguf-item" title={f.path} onClick={() => onPick?.(f.path)}>
              <span className="gguf-name">{f.name}</span>
              <span className="gguf-meta">{fmtSize(f.size)}{f.kind !== 'model' ? ` · ${f.kind}` : ''}</span>
            </button>
          ))}
          {!dirs.length && !files.length && <p className="prompt-note">// no folders or .gguf files here</p>}
        </div>
      )}
    </div>
  )
}
