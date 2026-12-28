import { useEffect, useRef, useState } from 'react'
import GgufBrowser from './GgufBrowser'

// Engine picker: choose the inference engine su1ra talks to.
//   ollama   - native Ollama (install / start / pull models)
//   llamacpp - one-click llama.cpp install + launch a GGUF
//   lmstudio - LM Studio's own server (via its lms CLI)
//   custom   - any OpenAI-compatible /v1 server the user already runs
// Used in TWO places: the first-run empty state (ChatView) and the
// /settings provider panel. The chosen engine is saved through
// onChooseProvider (App.saveSettings), so the next boot lands on the right
// server without touching /settings.
const ENGINES = [
  {
    id: 'ollama',
    name: 'Ollama',
    tag: 'recommended',
    blurb: 'the easiest start — one install, models pulled from the hub',
    detail: 'runs models natively on this machine; /models pull <name> downloads them',
  },
  {
    id: 'llamacpp',
    name: 'llama.cpp',
    tag: 'fastest',
    blurb: 'one-click install, runs any .gguf file you already have',
    detail: 'su1ra picks the right build (CUDA / Vulkan / CPU) for your hardware',
  },
  {
    id: 'lmstudio',
    name: 'LM Studio',
    tag: 'existing setup',
    blurb: 'use the server you already run in LM Studio',
    detail: 'su1ra starts it with the lms CLI and connects to its /v1 endpoint',
  },
  {
    id: 'custom',
    name: 'Custom server',
    tag: 'bring your own',
    blurb: 'any OpenAI-compatible /v1 server (vLLM, SGLang, Strata...)',
    detail: 'point su1ra at the URL it answers on — /connect probes it',
  },
]

// Diffusion (image / video) engines: the servers generate_image can call.
//   openai_images - works today: any OpenAI-compatible /images/generations server
//   a1111         - AUTOMATIC1111 / Forge native API (adapter lands in Phase 1)
//   comfy         - ComfyUI workflows, images + video (adapter lands in Phase 2)
// Picking a card opens a mini-form that saves a diffusion profile through
// onAddDiffusionProfile (App.saveSettings -> PATCH diffusion_profiles).
const DIFFUSION_ENGINES = [
  {
    id: 'openai_images',
    name: 'OpenAI-compatible images',
    tag: 'lightest',
    blurb: 'the most lightweight option — any /v1 images server (OpenAI, LocalAI, SwarmUI, SD.Next, gateways)',
    detail: 'image-only · works today: POST /images/generations (b64_json) · no extra install if you already run one',
    label: 'Local images',
    url: 'http://127.0.0.1:8080/v1',
    note: '// works today — point it at the server root; /images/generations is appended',
  },
  {
    id: 'a1111',
    name: 'AUTOMATIC1111 / Forge',
    tag: 'classic local SD',
    blurb: 'the classic Stable Diffusion WebUI — lightweight for SD / SDXL checkpoints',
    detail: 'image-only (txt2img / img2img / inpaint) · adapter lands in Phase 1 — save the profile now',
    label: 'Local SD',
    url: 'http://127.0.0.1:7860',
    note: '// adapter coming in Phase 1 — the profile saves now; generate_image will say a1111 is not implemented yet',
  },
  {
    id: 'comfy',
    name: 'ComfyUI',
    tag: 'images + video',
    blurb: 'node-graph workflows — supports both images and video, the most flexible',
    detail: 'heavier setup · adapter lands in Phase 2 — save the profile now',
    label: 'ComfyUI',
    url: 'http://127.0.0.1:8188',
    note: '// adapter coming in Phase 2 — the profile saves now; generate_image will say comfy is not implemented yet',
  },
]

function fmtMB(n) {
  return n ? `${(n / 1048576).toFixed(0)} MB` : ''
}

export default function EngineIntro({
  status,
  onChooseProvider,
  onLaunchServer,
  onResolved,
  onOpenSettings,
  launchMsg,
  compact = false,
  initialEngine = null,
  initialUrl = '',
  initialKeySet = false,
  diffusionProfiles = [],
  onAddDiffusionProfile,
}) {
  const [picked, setPicked] = useState(initialEngine)
  const [opts, setOpts] = useState(null)
  const [ollama, setOllama] = useState(null)
  const [busy, setBusy] = useState('')
  const [progress, setProgress] = useState(null)
  const [error, setError] = useState('')
  const [done, setDone] = useState('')
  const [customUrl, setCustomUrl] = useState(initialUrl || 'http://127.0.0.1:8080/v1')
  const [customKey, setCustomKey] = useState('')
  const [testMsg, setTestMsg] = useState('')
  const [ggufPick, setGgufPick] = useState('')
  const [browserOpen, setBrowserOpen] = useState(false)
  const [diffPicked, setDiffPicked] = useState(null)
  const [diffLabel, setDiffLabel] = useState('')
  const [diffUrl, setDiffUrl] = useState('')
  const [diffModel, setDiffModel] = useState('')
  const [diffBusy, setDiffBusy] = useState('')
  const [diffMsg, setDiffMsg] = useState('')
  const [diffErr, setDiffErr] = useState('')
  const [diffTestMsg, setDiffTestMsg] = useState('')
  const ctrl = useRef(null)

  // Capability data for the picker: what is installed / installable right now.
  useEffect(() => {
    let alive = true
    fetch('/api/provider/launch/options')
      .then((r) => r.json())
      .then((o) => { if (alive) setOpts(o) })
      .catch(() => {})
    fetch('/api/ollama/state')
      .then((r) => r.json())
      .then((s) => { if (alive) setOllama(s) })
      .catch(() => {})
    return () => { alive = false }
  }, [])

  // Re-check ollama state when the user picks it (and after an install).
  async function refreshOllama() {
    try {
      const r = await fetch('/api/ollama/state')
      setOllama(await r.json())
    } catch { /* keep last known */ }
  }

  async function streamInstall(url, onEvent) {
    ctrl.current = new AbortController()
    const signal = ctrl.current.signal
    const res = await fetch(url, { method: 'POST', signal })
    if (!res.ok || !res.body) {
      let detail = `HTTP ${res.status}`
      try {
        const body = await res.json()
        detail = body.detail || JSON.stringify(body).slice(0, 200)
      } catch { /* keep status */ }
      throw new Error(detail)
    }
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
        onEvent(evt)
      }
    }
  }

  async function installOllama() {
    setBusy('ollama-install')
    setError('')
    setProgress({ pct: 0 })
    try {
      await streamInstall('/api/ollama/install', (evt) => {
        if (evt.error) { setError(evt.error); setProgress(null) }
        else if (evt.ok) { setProgress(null); setDone('ollama'); refreshOllama(); onResolved?.() }
        else if (evt.pct !== undefined) setProgress({ pct: evt.pct, got: evt.got, total: evt.total })
        else if (evt.status) setProgress((p) => ({ ...(p || {}), phase: evt.status }))
      })
    } catch (e) {
      if (!e.message?.includes('aborted')) setError(e.message)
    }
    setBusy('')
  }

  async function startOllama() {
    setBusy('ollama-start')
    setError('')
    try {
      const r = await fetch('/api/ollama/start', { method: 'POST' })
      const res = await r.json()
      if (res.ok) { setDone('ollama'); refreshOllama(); onResolved?.() }
      else setError(res.error || 'could not start ollama')
    } catch (e) {
      setError(e.message)
    }
    setBusy('')
  }

  async function installLlamacpp() {
    setBusy('llamacpp-install')
    setError('')
    setProgress({ pct: 0 })
    try {
      await streamInstall('/api/engine/install/llamacpp', (evt) => {
        if (evt.error) { setError(evt.error); setProgress(null) }
        else if (evt.ok) {
          setProgress(null)
          setDone('llamacpp')
          onResolved?.()
          fetch('/api/provider/launch/options').then((r) => r.json()).then(setOpts).catch(() => {})
        } else if (evt.pct !== undefined) setProgress({ pct: evt.pct, got: evt.got, total: evt.total })
        else if (evt.status) setProgress((p) => ({ ...(p || {}), phase: evt.status }))
      })
    } catch (e) {
      if (!e.message?.includes('aborted')) setError(e.message)
    }
    setBusy('')
  }

  async function launchLlamacpp() {
    setBusy('llamacpp-launch')
    setError('')
    const res = await onLaunchServer?.('llamacpp', ggufPick ? { gguf: ggufPick } : {})
    if (res?.ok) setDone('llamacpp')
    else if (res?.error) setError(res.error)
    setBusy('')
  }

  async function launchLmstudio() {
    setBusy('lmstudio')
    setError('')
    const res = await onLaunchServer?.('lmstudio')
    if (res?.ok) setDone('lmstudio')
    else if (res?.error) setError(res.error)
    setBusy('')
  }

  async function testCustom() {
    setBusy('custom-test')
    setError('')
    setTestMsg('')
    try {
      const r = await fetch('/api/provider/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ base_url: customUrl.trim(), ...(customKey.trim() ? { api_key: customKey.trim() } : {}) }),
      })
      const res = await r.json()
      if (res.ok) {
        setTestMsg(`// connected — ${res.models?.length || 0} model${res.models?.length === 1 ? '' : 's'} found`)
        setDone('custom')
        await onChooseProvider?.('openai_compat', { baseUrl: customUrl.trim(), apiKey: customKey.trim() })
      } else {
        setError(res.error || 'no answer at that url')
      }
    } catch (e) {
      setError(e.message)
    }
    setBusy('')
  }

  async function choose(engine) {
    setPicked(engine)
    setError('')
    setDone('')
    setProgress(null)
    if (engine === 'ollama') {
      await onChooseProvider?.('ollama')
      await refreshOllama()
    }
  }

  function pickDiffusion(d) {
    setDiffPicked(d.id)
    setDiffLabel(d.label)
    setDiffUrl(d.url)
    setDiffModel('')
    setDiffMsg('')
    setDiffErr('')
    setDiffTestMsg('')
  }

  async function testDiffusion() {
    const d = DIFFUSION_ENGINES.find((x) => x.id === diffPicked)
    if (!d) return
    const url = diffUrl.trim()
    if (!url) { setDiffErr('enter the server URL first'); return }
    if (!/^https?:\/\//i.test(url)) { setDiffErr('base_url must start with http:// or https://'); return }
    setDiffBusy('test')
    setDiffErr('')
    setDiffMsg('')
    setDiffTestMsg('// testing...')
    try {
      const r = await fetch('/api/diffusion/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ kind: d.id, base_url: url, model: diffModel.trim() }),
      })
      let res = {}
      try { res = await r.json() } catch { /* non-JSON error body */ }
      if (!r.ok) {
        setDiffTestMsg('')
        setDiffErr(typeof res.detail === 'string' ? res.detail : `probe failed (HTTP ${r.status})`)
      } else if (res.ok) {
        setDiffTestMsg(`// reachable: ${res.detail || 'server answered'}`)
      } else {
        setDiffTestMsg(`// unreachable: ${res.detail || 'no answer'}`)
      }
    } catch (e) {
      setDiffTestMsg('')
      setDiffErr(e.message || 'probe failed')
    }
    setDiffBusy('')
  }

  async function addDiffusion() {
    const d = DIFFUSION_ENGINES.find((x) => x.id === diffPicked)
    if (!d) return
    const label = diffLabel.trim()
    const url = diffUrl.trim()
    if (!label) { setDiffErr('a profile needs a label'); return }
    if (url && !/^https?:\/\//i.test(url)) { setDiffErr('base_url must start with http:// or https://'); return }
    const existing = Array.isArray(diffusionProfiles) ? diffusionProfiles : []
    if (existing.some((p) => (p.label || '').trim().toLowerCase() === label.toLowerCase())) {
      setDiffErr(`a profile named ${label} already exists — pick another label`)
      return
    }
    setDiffBusy('add')
    setDiffErr('')
    setDiffMsg('')
    try {
      await onAddDiffusionProfile?.({
        label,
        kind: d.id,
        base_url: url,
        model: diffModel.trim(),
        workflow: '',
        api_key: '',
        description: '',
      })
      setDiffMsg(d.id === 'openai_images'
        ? `// added profile ${label} — generate_image can use it now`
        : `// added profile ${label} — saved; the ${d.id} adapter lands in ${d.id === 'a1111' ? 'Phase 1' : 'Phase 2'} (generate_image will say it is not implemented yet)`)
    } catch (e) {
      setDiffErr(e.message || 'could not save the profile')
    }
    setDiffBusy('')
  }

  const llamaBinary = opts?.llamacpp?.binary
  const llamaPlan = opts?.install
  const lmAvailable = opts?.lmstudio === true
  const ollamaReady = ollama?.server === true

  return (
    <div className={`engine-intro${compact ? ' compact' : ''}`}>
      {!compact && (
        <div className="engine-intro-head">
          <h2>choose your inference engine</h2>
          <p className="prompt-note">// su1ra talks to a local model server — pick the one you want to use</p>
        </div>
      )}

      <div className="engine-grid">
        {ENGINES.map((e) => (
          <button
            key={e.id}
            className={`engine-card${picked === e.id ? ' on' : ''}`}
            onClick={() => choose(e.id)}
          >
            <span className="engine-card-top">
              <span className="engine-name">{e.name}</span>
              <span className="engine-tag">{e.tag}</span>
            </span>
            <span className="engine-blurb">{e.blurb}</span>
            <span className="engine-detail">{e.detail}</span>
          </button>
        ))}
      </div>

      {picked === 'ollama' && (
        <div className="engine-panel">
          {ollamaReady ? (
            <>
              <p className="prompt-note">// ollama is running — next: pull a model in /settings, then /models &lt;name&gt;</p>
              {!compact && <button className="btn-accent" onClick={() => onOpenSettings?.()}>[ open settings ]</button>}
            </>
          ) : ollama?.binary ? (
            <>
              <p className="prompt-note">// ollama is installed but not running</p>
              <button className="btn-accent" onClick={startOllama} disabled={busy === 'ollama-start'}>
                {busy === 'ollama-start' ? '[ starting... ]' : '[ start ollama ]'}
              </button>
            </>
          ) : ollama?.install_supported ? (
            <>
              <p className="prompt-note">// no ollama detected — the engine that runs models locally, right on this machine</p>
              {progress ? (
                <p className="prompt-note">
                  {progress.phase ? `// ${progress.phase}...` : `// downloading ollama... ${progress.pct}%${progress.total ? ` of ${fmtMB(progress.total)}` : ''}`}
                </p>
              ) : (
                <button className="btn-accent" onClick={installOllama} disabled={busy === 'ollama-install'}>
                  {busy === 'ollama-install' ? '[ installing... ]' : '[ install ollama ]'}
                </button>
              )}
            </>
          ) : (
            <p className="prompt-note">// no ollama detected — install it from ollama.com/download, then restart Su1ra</p>
          )}
          {error && <p className="setup-err">// {error}</p>}
        </div>
      )}

      {picked === 'llamacpp' && (
        <div className="engine-panel">
          {llamaBinary ? (
            <>
              <p className="prompt-note">// llama-server found — start it with a .gguf model</p>
              <div className="engine-custom-row">
                <input
                  type="text"
                  spellCheck={false}
                  value={ggufPick}
                  onChange={(e) => setGgufPick(e.target.value)}
                  placeholder="model file path (or leave empty for the first found)"
                  title="the .gguf to launch — pick it from any drive with [ browse ]"
                />
                <button className="btn-ghost" onClick={() => setBrowserOpen(true)}>[ browse ]</button>
              </div>
              {browserOpen && (
                <GgufBrowser
                  initialPath={ggufPick ? ggufPick.replace(/[\\/][^\\/]*$/, '') : ''}
                  onPick={(p) => { setGgufPick(p); setBrowserOpen(false) }}
                  onClose={() => setBrowserOpen(false)}
                />
              )}
              <button className="btn-accent" onClick={launchLlamacpp} disabled={busy === 'llamacpp-launch'}>
                {busy === 'llamacpp-launch' ? '[ starting... ]' : '[ start llama-server ]'}
              </button>
              {launchMsg && <p className="prompt-note">{launchMsg}</p>}
            </>
          ) : (
            <>
              <p className="prompt-note">// no llama-server detected — one-click install picks the right build for your hardware</p>
              {progress ? (
                <p className="prompt-note">
                  {progress.phase ? `// ${progress.phase}...` : `// downloading llama.cpp... ${progress.pct}%${progress.total ? ` of ${fmtMB(progress.total)}` : ''}`}
                </p>
              ) : (
                <button className="btn-accent" onClick={installLlamacpp} disabled={busy === 'llamacpp-install' || !llamaPlan}>
                  {busy === 'llamacpp-install'
                    ? '[ installing... ]'
                    : `[ install llama.cpp${llamaPlan ? ' — ' + llamaPlan.build + ' build' : ''} ]`}
                </button>
              )}
              {llamaPlan && <p className="prompt-note">// for your hardware: {llamaPlan.reason}</p>}
              {done === 'llamacpp' && (
                <button className="btn-accent" onClick={launchLlamacpp} disabled={busy === 'llamacpp-launch'}>
                  {busy === 'llamacpp-launch' ? '[ starting... ]' : '[ start llama-server ]'}
                </button>
              )}
            </>
          )}
          {error && <p className="setup-err">// {error}</p>}
        </div>
      )}

      {picked === 'lmstudio' && (
        <div className="engine-panel">
          {lmAvailable ? (
            <>
              <p className="prompt-note">// LM Studio found — su1ra starts its server and connects to it</p>
              <button className="btn-accent" onClick={launchLmstudio} disabled={busy === 'lmstudio'}>
                {busy === 'lmstudio' ? '[ starting... ]' : '[ start LM Studio server ]'}
              </button>
            </>
          ) : (
            <p className="prompt-note">// LM Studio not detected — install it from lmstudio.ai, load a model in its UI, then come back</p>
          )}
          {error && <p className="setup-err">// {error}</p>}
        </div>
      )}

      {picked === 'custom' && (
        <div className="engine-panel">
          <p className="prompt-note">// the url your server answers on (most local servers: http://127.0.0.1:8080/v1)</p>
          <div className="engine-custom-row">
            <input
              type="text"
              spellCheck={false}
              value={customUrl}
              onChange={(e) => setCustomUrl(e.target.value)}
              placeholder="http://127.0.0.1:8080/v1"
            />
            <input
              type="password"
              value={customKey}
              onChange={(e) => setCustomKey(e.target.value)}
              placeholder={initialKeySet ? 'api key (saved — type to replace)' : 'api key (optional)'}
            />
            <button className="btn-accent" onClick={testCustom} disabled={busy === 'custom-test' || !customUrl.trim()}>
              {busy === 'custom-test' ? '[ testing... ]' : '[ connect ]'}
            </button>
          </div>
          {testMsg && <p className="prompt-note">{testMsg}</p>}
          {error && <p className="setup-err">// {error}</p>}
        </div>
      )}

      {done && (
        <p className="prompt-note engine-done">// {done} is ready — close this and start chatting</p>
      )}

      {!compact && (
        <div className="engine-diffusion">
          <div className="engine-intro-head">
            <h2>image &amp; video engines</h2>
            <p className="prompt-note">// optional — diffusion servers the model can call with generate_image; add a profile now, it is ready in chat</p>
          </div>
          <div className="engine-grid">
            {DIFFUSION_ENGINES.map((d) => (
              <button
                key={d.id}
                className={`engine-card${diffPicked === d.id ? ' on' : ''}`}
                onClick={() => pickDiffusion(d)}
              >
                <span className="engine-card-top">
                  <span className="engine-name">{d.name}</span>
                  <span className="engine-tag">{d.tag}</span>
                </span>
                <span className="engine-blurb">{d.blurb}</span>
                <span className="engine-detail">{d.detail}</span>
              </button>
            ))}
          </div>
          {diffPicked && (() => {
            const d = DIFFUSION_ENGINES.find((x) => x.id === diffPicked)
            return (
              <div className="engine-panel">
                <p className="prompt-note">{d.note}</p>
                <div className="engine-custom-row">
                  <input
                    type="text"
                    spellCheck={false}
                    value={diffLabel}
                    maxLength={40}
                    onChange={(e) => setDiffLabel(e.target.value)}
                    placeholder="profile label — e.g. LocalSD"
                    title="the orchestrator reads this label — generate_image picks the profile by it"
                  />
                  <input
                    type="text"
                    spellCheck={false}
                    value={diffUrl}
                    onChange={(e) => setDiffUrl(e.target.value)}
                    placeholder={d.url}
                    title="the server root URL"
                  />
                  <input
                    type="text"
                    spellCheck={false}
                    value={diffModel}
                    onChange={(e) => setDiffModel(e.target.value)}
                    placeholder="model (optional — empty = server default)"
                  />
                </div>
                <div className="engine-custom-row">
                  <button className="btn-accent" onClick={addDiffusion} disabled={diffBusy === 'add' || !diffLabel.trim()}>
                    {diffBusy === 'add' ? '[ adding... ]' : '[ add profile ]'}
                  </button>
                  <button className="btn-ghost" onClick={testDiffusion} disabled={diffBusy === 'test' || !diffUrl.trim()}>
                    {diffBusy === 'test' ? '[ testing... ]' : '[ test ]'}
                  </button>
                </div>
                {diffTestMsg && <p className="prompt-note">{diffTestMsg}</p>}
                {diffMsg && <p className="prompt-note">{diffMsg}</p>}
                {diffErr && <p className="setup-err">// {diffErr}</p>}
              </div>
            )
          })()}
          {Array.isArray(diffusionProfiles) && diffusionProfiles.length > 0 && (
            <p className="prompt-note">
              // configured: {diffusionProfiles.map((p) => `${p.label} (${p.kind})`).join(' · ')}
            </p>
          )}
        </div>
      )}
    </div>
  )
}
