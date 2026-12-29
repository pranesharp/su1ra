import { useEffect, useRef, useState } from 'react'
import { ACCENTS, DEFAULT_ACCENT, DEFAULT_BRIGHTNESS, DEFAULT_CONTRAST, applyBackground, lightBlend } from '../theme'
import { getBundledPrompt, getPromptFile, openPromptInEditor } from '../api'
import EngineIntro from './EngineIntro'
import GgufBrowser from './GgufBrowser'

const CTX_STEPS = [0, 512, 1024, 2048, 4096, 8192, 12288, 16384, 24576, 32768, 49152, 50000, 65536, 131072]

// Default startup flags per engine — click to append to the flags box, hover
// for what it does. Only the ones that matter for MoE / KV-cache / offload.
const ENGINE_FLAGS = {
  llamacpp: [
    ['-ngl 99', 'offload all layers to the GPU (llama.cpp spills what does not fit)'],
    ['--cpu-moe', 'keep ALL MoE expert tensors on CPU/RAM — the GPU runs the dense layers only'],
    ['-fa on', 'flash attention — faster, less VRAM'],
    ['--cache-type-k q8_0 --cache-type-v q8_0', 'quantize the KV cache to Q8 — big VRAM saving, near-lossless'],
  ],
  ollama: [
    ['OLLAMA_FLASH_ATTENTION=1', 'flash attention for the Ollama server — faster, less VRAM'],
    ['OLLAMA_KV_CACHE_TYPE=q8_0', 'quantize the KV cache to Q8 — big VRAM saving'],
    ['OLLAMA_KV_CACHE_TYPE=q4_0', 'quantize the KV cache to Q4 — maximum VRAM saving, some quality loss'],
    ['OLLAMA_NUM_PARALLEL=1', 'one request at a time — frees the extra KV-cache slots'],
    ['OLLAMA_MAX_LOADED_MODELS=1', 'keep only one model resident in memory'],
  ],
  lmstudio: [],
}

// canonical values = the backend's (off/low/medium/high/on — on = uncapped),
// shown with the short UI words; App resolves the level at send time. low/high
// carry effort GUIDANCE in the system prompt (ollama's own trick), so they do
// something on every model; only gpt-oss/qwen3.8 templates budget natively.
const THINK_LEVELS = [
  ['off', 'off'],
  ['low', 'low'],
  ['medium', 'med'],
  ['high', 'high'],
  ['on', 'ultra'],
]

function ThinkLadder({ value, onPick }) {
  return (
    <div className="think-toggle">
      {THINK_LEVELS.map(([v, label]) => (
        <button
          key={v}
          className={`btn-ghost${value === v ? ' on' : ''}`}
          onClick={() => onPick(v)}
        >
          [ {label} ]
        </button>
      ))}
    </div>
  )
}

function fmtTokens(n) {
  if (!n) return 'default'
  return n >= 1024 ? `${n / 1024}k` : String(n)
}

function nearestIndex(value, list) {
  let best = 0
  list.forEach((v, i) => {
    if (Math.abs(v - value) < Math.abs(list[best] - value)) best = i
  })
  return best
}

function parseCtxText(text) {
  const t = (text || '').trim()
  if (t === '') return 0
  return Math.max(0, parseInt(t, 10) || 0)
}

function CtxField({ label, ctxText, setCtxText, model, hint }) {
  const [nativeCtx, setNativeCtx] = useState(0)
  const [serverCtx, setServerCtx] = useState(0)

  useEffect(() => {
    let alive = true
    if (model) {
      fetch(`/api/model/ctx?model=${encodeURIComponent(model)}`)
        .then((r) => r.json())
        .then((d) => {
          if (!alive) return
          setNativeCtx(d.context_length || 0)   // trained window (GGUF header)
          setServerCtx(d.server_context || 0)   // launch-time -c (llama.cpp)
        })
        .catch(() => {})
    } else if (alive) {
      setNativeCtx(0)
      setServerCtx(0)
    }
    return () => { alive = false }
  }, [model])

  const steps = nativeCtx > CTX_STEPS[CTX_STEPS.length - 1] ? [...CTX_STEPS, nativeCtx] : CTX_STEPS
  const maxStep = steps[steps.length - 1]
  // single source of truth: the textbox. empty = default (0). slider always derived from it.
  const savedCtx = parseCtxText(ctxText)
  const sliderIndex = nearestIndex(Math.min(savedCtx, maxStep), steps)
  const ctxWarn = nativeCtx > 0 && savedCtx > nativeCtx

  return (
    <label>
      <span>{label}</span>
      <div className="slider-row">
        <input
          type="range"
          min="0"
          max={steps.length - 1}
          step="1"
          className="ctx-slider"
          style={{ background: `linear-gradient(to right, var(--accent) ${(sliderIndex / (steps.length - 1)) * 100}%, #26262c ${(sliderIndex / (steps.length - 1)) * 100}%)` }}
          value={sliderIndex}
          onChange={(e) => {
            const v = steps[Number(e.target.value)] || 0
            setCtxText(v ? String(v) : '')
          }}
        />
        <input
          type="text"
          inputMode="numeric"
          className="ctx-input"
          value={ctxText}
          placeholder={hint || 'default'}
          onChange={(e) => {
            const digits = e.target.value.replace(/[^0-9]/g, '').slice(0, 7)
            setCtxText(digits)
          }}
        />
      </div>
      <div className="slider-scale">
        <span>default</span>
        <span>{nativeCtx > 0 ? `trained ${fmtTokens(nativeCtx)}` : `${fmtTokens(steps[steps.length - 1])}`}</span>
      </div>
      {serverCtx > 0 && (
        <p className="ctx-server">// server context: {fmtTokens(serverCtx)} (llama.cpp -c — the launch window, not the model's trained max)</p>
      )}
      {ctxWarn && (
        <p className="ctx-warn">// above {model}'s trained window ({fmtTokens(nativeCtx)}) — quality will degrade</p>
      )}
    </label>
  )
}

function ModelSelect({ label, value, onChange, models }) {
  return (
    <label>
      <span>{label}</span>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        style={{ width: '100%' }}
      >
        <option value="">— select a model —</option>
        {(models || []).map((m) => (
          <option key={m.name} value={m.name}>{m.name}</option>
        ))}
      </select>
      {(!models || models.length === 0) && (
        <p className="ctx-warn">// no models on device — pull one below</p>
      )}
    </label>
  )
}

export default function SettingsModal({ status, conversation, accent, sandboxTools, sandboxBackend, model, models, loadout, view, onViewChange, bgBrightness, bgContrast, engine, engineVulkan, engineIgpu, provider, compatBaseUrl, compatApiKeySet, compatMaxTokens, launchProfiles, llamacppAux, launchFlags, subagentModel, subagentThink, subagentBaseUrl, subagentProfiles, diffusionProfiles, evictOrchestrator, vramBudgetMb, onLaunched, workspace, defaultSystemPrompt, defaultSystemPromptCasual, mode, onSave, onClose, onOpenModels, onOpenExtensions, onServerChanged, onLaunchServer, websearchApi, websearchSearxngUrl, websearchBraveKeySet }) {
  const [ollamaUrl, setOllamaUrl] = useState(status?.url || 'http://localhost:11434')
  // which SERVER su1ra talks to (ollama native | any OpenAI-compatible /v1).
  // NOT the `engine` prop below — that stays the ollama DEVICE selector.
  const [providerSel, setProviderSel] = useState(provider === 'openai_compat' ? 'openai_compat' : 'ollama')
  const [compatUrl, setCompatUrl] = useState(compatBaseUrl || 'http://127.0.0.1:8080/v1')
  const [compatKey, setCompatKey] = useState('')
  const [compatMax, setCompatMax] = useState(compatMaxTokens ? String(compatMaxTokens) : '')
  const [compatMsg, setCompatMsg] = useState('')
  // Show the EFFECTIVE prompt: per-chat override when set, else the mode's
  // default (build = sysp.txt; casual = its own default, empty out of the
  // box). Each mode's default is stored and edited separately — the bundled
  // build prompt never shows up in the casual box.
  const perChatPrompt = (conversation?.system_prompt || '').trim()
  const modeDefaultPrompt = mode === 'build' ? (defaultSystemPrompt || '') : (defaultSystemPromptCasual || '')
  const showingDefault = !perChatPrompt
  const [systemPrompt, setSystemPrompt] = useState(perChatPrompt || modeDefaultPrompt || '')
  const [temperature, setTemperature] = useState(conversation?.temperature ?? 0.7)
  const [ctxText, setCtxText] = useState(conversation?.context_length ? String(conversation.context_length) : '')
  const [selectedAccent, setSelectedAccent] = useState(accent || DEFAULT_ACCENT)
  const [sandboxOn, setSandboxOn] = useState(sandboxTools !== false)
  const [backendSel, setBackendSel] = useState(['auto', 'wsl', 'off'].includes(sandboxBackend) ? sandboxBackend : 'auto')
  const [casualModel, setCasualModel] = useState(loadout?.casualModel || '')
  const [codeModel, setCodeModel] = useState(loadout?.codeModel || '')
  const [casualCtxText, setCasualCtxText] = useState(loadout?.casualCtx ? String(loadout.casualCtx) : '')
  const [codeCtxText, setCodeCtxText] = useState(loadout?.codeCtx ? String(loadout.codeCtx) : '')
  const [casualThink, setCasualThink] = useState(loadout?.casualThink || 'off')
  const [codeThink, setCodeThink] = useState(loadout?.codeThink || 'medium')
  const [subModel, setSubModel] = useState(subagentModel || '')
  const [subThink, setSubThink] = useState(subagentThink || 'off')
  const [subBaseUrl, setSubBaseUrl] = useState(subagentBaseUrl || '')
  const [subProfiles, setSubProfiles] = useState(Array.isArray(subagentProfiles) ? subagentProfiles : [])
  const [diffProfiles, setDiffProfiles] = useState(Array.isArray(diffusionProfiles) ? diffusionProfiles : [])
  const [evictMode, setEvictMode] = useState(evictOrchestrator || 'auto')
  const [vramBudget, setVramBudget] = useState(String(vramBudgetMb ?? 0))

  // the backend requires a label on every profile — a freshly added row is an
  // incomplete draft until the user types one, so never PATCH it (422).
  function validSubProfiles(list) {
    return (list || []).filter((p) => (p.label || '').trim())
  }
  function updateSubProfile(idx, patch, immediate = false) {
    const next = subProfiles.map((p, i) => (i === idx ? { ...p, ...patch } : p))
    setSubProfiles(next)
    if (immediate) commitNow({ subagentProfiles: validSubProfiles(next) })
  }
  function addSubProfile() {
    const next = [...subProfiles, { label: '', model: '', base_url: '', think: '', description: '' }]
    setSubProfiles(next)
    commitNow({ subagentProfiles: validSubProfiles(next) })
  }
  function removeSubProfile(idx) {
    const next = subProfiles.filter((_, i) => i !== idx)
    setSubProfiles(next)
    commitNow({ subagentProfiles: validSubProfiles(next) })
  }
  // diffusion profiles: same draft rule — a row without a label is an
  // incomplete draft and is never PATCHed (the backend 422s on it).
  function validDiffProfiles(list) {
    return (list || []).filter((p) => (p.label || '').trim())
  }
  function updateDiffProfile(idx, patch, immediate = false) {
    const next = diffProfiles.map((p, i) => (i === idx ? { ...p, ...patch } : p))
    setDiffProfiles(next)
    if (immediate) commitNow({ diffusionProfiles: validDiffProfiles(next) })
  }
  function addDiffProfile() {
    const next = [...diffProfiles, { label: '', kind: 'openai_images', base_url: '', model: '', workflow: '', api_key: '', vram_mb: 0, timeout_s: 0, steps: 0, sampler: '', scheduler: '', description: '' }]
    setDiffProfiles(next)
    commitNow({ diffusionProfiles: validDiffProfiles(next) })
  }
  function removeDiffProfile(idx) {
    const next = diffProfiles.filter((_, i) => i !== idx)
    setDiffProfiles(next)
    commitNow({ diffusionProfiles: validDiffProfiles(next) })
  }
  function profileServerValue(p) {
    const u = (p.base_url || '').trim()
    if (!u) return 'parent'
    if (u === (ollamaUrl || '').trim()) return 'ollama'
    const lp = (profiles || []).find((x) => (x.url || '').trim() === u)
    if (lp) return `launch:${lp.name}`
    return 'custom'
  }
  function setProfileServer(idx, val) {
    if (val === 'parent') updateSubProfile(idx, { base_url: '' }, true)
    else if (val === 'ollama') updateSubProfile(idx, { base_url: (ollamaUrl || 'http://127.0.0.1:11434').trim() }, true)
    else if (val.startsWith('launch:')) {
      const lp = (profiles || []).find((x) => x.name === val.slice(7))
      updateSubProfile(idx, { base_url: (lp?.url || '').trim() }, true)
    } else {
      const cur = (subProfiles[idx]?.base_url || '').trim()
      updateSubProfile(idx, { base_url: cur && cur !== (ollamaUrl || '').trim() ? cur : 'http://127.0.0.1:8080/v1' }, true)
    }
  }
  const [bgB, setBgB] = useState(bgBrightness ?? DEFAULT_BRIGHTNESS)
  const [bgC, setBgC] = useState(bgContrast ?? DEFAULT_CONTRAST)
  const [engineSel, setEngineSel] = useState(['auto', 'cpu', 'gpu'].includes(engine) ? engine : 'auto')
  const [vulkanOn, setVulkanOn] = useState(engineVulkan === true)
  const [igpuOn, setIgpuOn] = useState(engineIgpu === true)
  // Workspace root commits on blur/Enter only — never debounced, so a
  // half-typed absolute path can never become the live root mid-typing.
  const [wsRootText, setWsRootText] = useState(workspace?.root || '')
  const [wsMsg, setWsMsg] = useState('')
  // Web search: backend dropdown commits at once; instance URL + Brave key
  // commit on blur (half-typed keys must not fire queries).
  const [wsApiSel, setWsApiSel] = useState(websearchApi || 'searxng')
  const [wsSearxText, setWsSearxText] = useState(websearchSearxngUrl || '')
  const [wsBraveText, setWsBraveText] = useState('')
  const [wsSearchMsg, setWsSearchMsg] = useState('')
  function commitWsSearch() {
    const url = (wsSearxText || '').trim()
    const key = (wsBraveText || '').trim()
    if (!url && !key) return
    setSaveState('saving')
    const patch = {}
    if (url && url !== (websearchSearxngUrl || '')) patch.websearchSearxngUrl = url
    if (key) patch.websearchBraveKey = key
    if (!Object.keys(patch).length) return
    onSaveRef.current(patch)
      .then(() => { setSaveState('saved'); setWsSearchMsg('// web search settings saved') })
      .catch((err) => { setSaveState('error'); setWsSearchMsg(`// ${err.message || 'invalid'}`) })
  }
  function commitWsRoot() {
    const v = (wsRootText || '').trim()
    if (!v || v === (workspace?.root || '')) return
    setSaveState('saving')
    onSaveRef.current({ workspaceRoot: v })
      .then(() => { setSaveState('saved'); setWsMsg('// workspace root saved') })
      .catch((err) => { setSaveState('error'); setWsMsg(`// ${err.message || 'invalid path'}`) })
  }
  const [gpuInfo, setGpuInfo] = useState(null)
  const [restartMsg, setRestartMsg] = useState('')
  const [restartBusy, setRestartBusy] = useState(false)

  async function fetchGpu() {
    try {
      const r = await fetch('/api/gpu')
      setGpuInfo(await r.json())
    } catch { /* detection is best-effort; section stays hidden-ish */ }
  }

  useEffect(() => {
    fetchGpu()
  }, [])
  // refresh the env preview shortly after engine choices land server-side
  useEffect(() => {
    const t = setTimeout(fetchGpu, 700)
    return () => clearTimeout(t)
  }, [engineSel, vulkanOn, igpuOn])

  async function restartServer() {
    setRestartBusy(true)
    setRestartMsg('// restarting server... (loaded models drop)')
    try {
      const r = await fetch('/api/ollama/restart', { method: 'POST' })
      const res = await r.json()
      if (res.ok) {
        setRestartMsg('// server restarted — engine choice is live')
        onServerChanged?.()
      } else {
        setRestartMsg(`// ${res.error || 'restart failed'}`)
      }
    } catch (err) {
      setRestartMsg(`// restart failed: ${err.message}`)
    }
    setRestartBusy(false)
    fetchGpu()
  }

  // [ test connection ] — probe whatever is configured (saved settings, or
  // the unsaved base_url/key typed right here via the request body)
  async function testConnection() {
    setTestBusy(true)
    setTestMsg('// probing...')
    try {
      const body = { base_url: providerSel === 'openai_compat' ? compatUrl.trim() : '', ...(compatKey.trim() ? { api_key: compatKey.trim() } : {}) }
      const r = await fetch('/api/provider/test', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      const res = await r.json()
      if (res.ok) {
        setTestMsg(`// ok — ${res.models?.length || 0} model(s): ${res.models?.slice(0, 5).join(', ') || '(none loaded)'}${res.models?.length > 5 ? ' ...' : ''} (${res.latency_ms ?? '—'} ms)`)
      } else {
        setTestMsg(`// failed: ${res.error || 'unreachable'}`)
      }
    } catch (err) {
      setTestMsg(`// probe failed: ${err.message}`)
    }
    setTestBusy(false)
  }
  const [extMsg, setExtMsg] = useState(null)
  const [watching, setWatching] = useState(false)
  const [testBusy, setTestBusy] = useState(false)
  const [testMsg, setTestMsg] = useState('')
  const [launchOpts, setLaunchOpts] = useState(null)
  const [launchBusy, setLaunchBusy] = useState('')
  const [launchMsg, setLaunchMsg] = useState('')
  const [profiles, setProfiles] = useState(launchProfiles || [])
  const [newProf, setNewProf] = useState({ name: '', command: '', cwd: '', url: '' })
  const [launchGguf, setLaunchGguf] = useState('')
  const [launchCtx, setLaunchCtx] = useState('8192')
  const [browserOpen, setBrowserOpen] = useState(false)
  const [pickedInfo, setPickedInfo] = useState(null)
  const [flagsText, setFlagsText] = useState({ ollama: '', llamacpp: '', lmstudio: '' })
  const flagsInitRef = useRef(false)

  // startup flags: seed once from the persisted settings (mount-time DB truth)
  useEffect(() => {
    if (flagsInitRef.current || !launchFlags) return
    flagsInitRef.current = true
    setFlagsText({ ollama: launchFlags.ollama || '', llamacpp: launchFlags.llamacpp || '', lmstudio: launchFlags.lmstudio || '' })
  }, [launchFlags])

  // debounced save of the flags box (500ms, same as the other text inputs)
  const flagsTimerRef = useRef(null)
  function changeFlags(engine, value) {
    setFlagsText((f) => ({ ...f, [engine]: value }))
    clearTimeout(flagsTimerRef.current)
    flagsTimerRef.current = setTimeout(() => {
      commitNow({ launchFlags: { ...flagsTextRef.current, [engine]: value } })
    }, 500)
  }
  const flagsTextRef = useRef(flagsText)
  flagsTextRef.current = flagsText
  useEffect(() => () => clearTimeout(flagsTimerRef.current), [])

  function appendFlag(engine, flag) {
    const cur = (flagsText[engine] || '').trim()
    if (cur.split(/\s+/).includes(flag)) return
    changeFlags(engine, cur ? `${cur} ${flag}` : flag)
  }

  function FlagsBox({ engine, hint }) {
    const chips = ENGINE_FLAGS[engine] || []
    return (
      <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 4 }}>
        <span>Startup flags — saved per engine, added on every launch</span>
        <input
          type="text"
          spellCheck={false}
          placeholder={engine === 'ollama' ? 'e.g. OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0' : 'e.g. -ngl 99 --cpu-moe -fa on'}
          value={flagsText[engine] || ''}
          onChange={(e) => changeFlags(engine, e.target.value)}
          title={hint}
        />
        {chips.length > 0 && (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
            {chips.map(([flag, desc]) => (
              <button
                key={flag}
                className="btn-ghost"
                title={desc}
                onClick={() => appendFlag(engine, flag)}
                style={{ fontSize: 11 }}
              >
                {flag}
              </button>
            ))}
          </div>
        )}
      </div>
    )
  }

  // launch options (binaries, ggufs) — fetched when the compat panel shows
  useEffect(() => {
    if (providerSel !== 'openai_compat' || launchOpts) return
    fetch('/api/provider/launch/options').then((r) => r.json()).then(setLaunchOpts).catch(() => {})
  }, [providerSel, launchOpts])

  // a model picked through the file browser (not in the scanned list):
  // fetch its aux/engram/context info so the toggles show the real state
  useEffect(() => {
    if (!launchGguf) { setPickedInfo(null); return }
    let alive = true
    fetch(`/api/provider/gguf/info?path=${encodeURIComponent(launchGguf)}`)
      .then((r) => r.json())
      .then((j) => { if (alive) setPickedInfo(j) })
      .catch(() => {})
    return () => { alive = false }
  }, [launchGguf])

  async function doLaunch(profile, extra = {}) {
    setLaunchBusy(profile)
    setLaunchMsg('// starting...')
    try {
      const r = await fetch('/api/provider/launch', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ profile, ...extra }) })
      const res = await r.json()
      if (res.ok && res.health?.ok) {
        setLaunchMsg(`// ${res.profile} up at ${res.url} — models: ${res.health.models?.join(', ') || '(none loaded)'}\n// log: ${res.log}`)
        onLaunched?.(res)  // App saves the url + refreshes status/models
      } else if (res.ok) {
        setLaunchMsg(`// ${res.note || 'started but not answering yet'} at ${res.url}\n// log: ${res.log}`)
        onLaunched?.(res)  // url is known + already saved server-side
      } else {
        setLaunchMsg(`// ${res.error || 'launch failed'}`)
      }
      setLaunchOpts(null) // refetch (running state changed)
    } catch (err) {
      setLaunchMsg(`// launch failed: ${err.message}`)
    }
    setLaunchBusy('')
  }

  async function stopLaunched() {
    setLaunchBusy('__stop')
    try {
      const r = await fetch('/api/provider/launch/stop', { method: 'POST' })
      const res = await r.json()
      setLaunchMsg(res.stopped?.length ? `// stopped: ${res.stopped.join(', ')}` : '// nothing running that su1ra started')
      setLaunchOpts(null)
      onServerChanged?.()
    } catch (err) {
      setLaunchMsg(`// stop failed: ${err.message}`)
    }
    setLaunchBusy('')
  }

  function addProfile() {
    if (!newProf.name.trim() || !newProf.command.trim()) return
    const next = [...profiles.filter((p) => p.name !== newProf.name.trim()), {
      name: newProf.name.trim(), command: newProf.command.trim(),
      cwd: newProf.cwd.trim(), url: newProf.url.trim(),
    }]
    setProfiles(next)
    commitNow({ launchProfiles: next })
    setNewProf({ name: '', command: '', cwd: '', url: '' })
  }

  function removeProfile(name) {
    const next = profiles.filter((p) => p.name !== name)
    setProfiles(next)
    commitNow({ launchProfiles: next })
  }
  const watchMtimeRef = useRef(null)
  const pollRef = useRef(null)

  // No resync-from-props here by design: the modal only mounts after boot
  // (App gates /settings), so mount-time state is DB truth. Re-applying
  // props on every loadout change would clobber in-flight edits and let a
  // stale fetch wipe just-saved values back to empties via autosave.
  function stopWatching() {
    if (pollRef.current) clearInterval(pollRef.current)
    pollRef.current = null
    watchMtimeRef.current = null
    setWatching(false)
  }

  useEffect(() => stopWatching, [])


  // live preview while dragging (autosaved, so nothing to revert)
  useEffect(() => {
    applyBackground(bgB, bgC)
  }, [bgB, bgC])

  // autosave: every change persists ~0.5s after the user stops editing.
  // No Save/Cancel buttons — closing flushes any pending save first, so a
  // quick pick-then-close (or jumping to [pull models]) can never lose data.
  const onSaveRef = useRef(onSave)
  useEffect(() => {
    onSaveRef.current = onSave
  })
  function buildPayload() {
    return {
      ollamaUrl: ollamaUrl.trim(),
      systemPrompt,
      // where this edit lands: the mode's default, or the open chat's
      // per-chat override (never both)
      systemPromptScope: showingDefault ? 'default' : 'chat',
      temperature,
      contextLength: parseCtxText(ctxText),
      accent: selectedAccent,
      sandboxTools: sandboxOn,
      sandboxBackend: backendSel,
      loadoutCasualThink: casualThink,
      loadoutCodeThink: codeThink,
      loadoutCasualModel: casualModel,
      loadoutCodeModel: codeModel,
      loadoutCasualCtx: parseCtxText(casualCtxText),
      loadoutCodeCtx: parseCtxText(codeCtxText),
          bgBrightness: bgB,
          bgContrast: bgC,
          engine: engineSel,
          engineVulkan: vulkanOn,
          engineIgpu: igpuOn,
          provider: providerSel,
          compatBaseUrl: compatUrl.trim(),
          ...(compatKey.trim() ? { compatApiKey: compatKey.trim() } : {}),
          compatMaxTokens: parseInt(compatMax, 10) || 0,
          subagentModel: subModel,
          subagentThink: subThink,
          subagentBaseUrl: subBaseUrl.trim(),
          subagentProfiles: validSubProfiles(subProfiles),
          diffusionProfiles: validDiffProfiles(diffProfiles),
          evictOrchestrator: evictMode,
          vramBudgetMb: parseInt(vramBudget, 10) || 0,
        }
  }
  const buildRef = useRef(buildPayload)
  buildRef.current = buildPayload
  // Immediate save for discrete controls (dropdowns, swatches, toggles,
  // checkboxes): fires the PATCH in ms instead of waiting out the debounce,
  // so closing the app window right after a pick can't lose it — the server
  // thread dies with the window, and an unsent debounce dies with it.
  function commitNow(overrides) {
    setSaveState('saving')
    try {
      const p = onSaveRef.current({ ...buildRef.current(), ...overrides })
      if (p && p.then) p.then(() => setSaveState('saved')).catch(() => setSaveState('error'))
      else setSaveState('saved')
    } catch {
      setSaveState('error')
    }
  }
  const [saveState, setSaveState] = useState('saved')
  const firstRunRef = useRef(true)
  const pendingRef = useRef(false)
  useEffect(() => {
    if (firstRunRef.current) {
      firstRunRef.current = false
      return
    }
    if (!Number.isFinite(temperature)) return
    pendingRef.current = true
    const t = setTimeout(() => {
      pendingRef.current = false
      setSaveState('saving')
      onSaveRef
        .current(buildRef.current())
        .then(() => setSaveState('saved'))
        .catch(() => setSaveState('error'))
    }, 500)
    return () => clearTimeout(t)
  }, [ollamaUrl, systemPrompt, temperature, ctxText, selectedAccent, sandboxOn, backendSel, casualModel, codeModel, casualCtxText, codeCtxText, casualThink, codeThink, bgB, bgC, engineSel, vulkanOn, igpuOn, providerSel, compatUrl, compatKey, compatMax, subModel, subThink, subBaseUrl, subProfiles, diffProfiles])
  // flush-on-unmount: fire-and-forget, no setState (we're unmounting)
  useEffect(
    () => () => {
      if (pendingRef.current) {
        pendingRef.current = false
        try {
          onSaveRef.current(buildRef.current())?.catch(() => {})
        } catch { /* backend down: next open retries from DB truth */ }
      }
    },
    [],
  )

  async function openExternal() {
    try {
      const res = await openPromptInEditor(systemPrompt)
      watchMtimeRef.current = res.mtime
      setWatching(true)
      setExtMsg(`opened in your editor — save the file to update this box (${res.path})`)
      if (pollRef.current) clearInterval(pollRef.current)
      const deadline = Date.now() + 10 * 60 * 1000
      pollRef.current = setInterval(async () => {
        if (Date.now() > deadline) {
          stopWatching()
          return
        }
        try {
          const f = await getPromptFile()
          if (f.mtime && f.mtime !== watchMtimeRef.current) {
            watchMtimeRef.current = f.mtime
            setSystemPrompt(f.content ?? '')
            setExtMsg('// reloaded from external editor')
          }
        } catch { /* keep watching */ }
      }, 1500)
    } catch (err) {
      setExtMsg(`// could not open editor: ${err.message}`)
    }
  }

  async function resetDefault() {
    // Reset restores the MODE's default: build -> the bundled sysp.txt;
    // casual -> empty (casual ships without a prompt by design).
    if (mode === 'casual') {
      setSystemPrompt('')
      setExtMsg('// casual default cleared — casual chats will run with no system prompt')
      return
    }
    try {
      const b = await getBundledPrompt()
      if (b.content) {
        setSystemPrompt(b.content)
        setExtMsg('// restored bundled default')
      } else {
        setExtMsg('// no bundled default found')
      }
    } catch (err) {
      setExtMsg(`// reset failed: ${err.message}`)
    }
  }

  useEffect(() => {
    function onKey(e) {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])


  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className={`modal ${view === 'split' ? 'modal-split' : 'modal-list'}`} onClick={(e) => e.stopPropagation()}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
          <h2 style={{ margin: 0 }}>Settings</h2>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', justifyContent: 'flex-end' }}>
            <span className="prompt-note" style={{ margin: 0, whiteSpace: 'nowrap' }}>
              {saveState === 'saving' ? '// saving...' : saveState === 'error' ? '// save failed — retrying' : '// autosaved'}
            </span>
            {onOpenExtensions && (
              <button className="btn-ghost" onClick={onOpenExtensions}>[ extensions ]</button>
            )}
            <button className="btn-ghost" onClick={onClose}>[ close ]</button>
          </div>
        </div>
        <div className="view-toggle">
          <button className={view === 'list' ? 'on' : ''} onClick={() => onViewChange('list')}>[ list ]</button>
          <button className={view === 'split' ? 'on' : ''} onClick={() => onViewChange('split')}>[ split ]</button>
        </div>
        <label>
          <span>Ollama server URL</span>
          <input
            type="text"
            value={ollamaUrl}
            onChange={(e) => setOllamaUrl(e.target.value)}
            placeholder="http://localhost:11434"
          />
        </label>
        <label>
          <span>Accent color</span>
          <div className="swatch-grid">
            {ACCENTS.map((a) => (
              <button
                key={a.hex}
                title={a.name}
                className={`swatch${selectedAccent === a.hex ? ' selected' : ''}`}
                style={{ background: a.hex }}
                onClick={() => { setSelectedAccent(a.hex); commitNow({ accent: a.hex }) }}
              />
            ))}
          </div>
        </label>
        <label>
          <span>Background brightness (0 = vanta black · high = light mode)</span>
          <div className="slider-row">
            <input
              type="range"
              min="0"
              max="150"
              step="1"
              className="ctx-slider"
              style={{ background: `linear-gradient(to right, var(--accent) ${(bgB / 150) * 100}%, #26262c ${(bgB / 150) * 100}%)` }}
              value={bgB}
              onChange={(e) => setBgB(Number(e.target.value))}
            />
            <span className="slider-value">{bgB}{lightBlend(bgB) >= 0.5 ? ' · light' : ''}</span>
          </div>
        </label>
        <label>
          <span>Background contrast</span>
          <div className="slider-row">
            <input
              type="range"
              min="0"
              max="150"
              step="1"
              className="ctx-slider"
              style={{ background: `linear-gradient(to right, var(--accent) ${(bgC / 150) * 100}%, #26262c ${(bgC / 150) * 100}%)` }}
              value={bgC}
              onChange={(e) => setBgC(Number(e.target.value))}
            />
            <span className="slider-value">{bgC}</span>
          </div>
          <div className="slider-scale">
            <span>flat</span>
            <span>punchy</span>
          </div>
        </label>
        <div className="hub-launch">
          <div className="hub-title">Loadout — /build switches between these</div>
          <div className="hub-sub">casual is everyday chat · build is the /build model (ctx bumps to at least 50000)</div>
        </div>
        {view === 'split' ? (
          <div className="loadout-grid">
            <div className="loadout-col">
              <div className="loadout-title"># casual</div>
              <ModelSelect label="Casual model" value={casualModel} onChange={(v) => { setCasualModel(v); commitNow({ loadoutCasualModel: v }) }} models={models} />
              <CtxField label="Casual context" ctxText={casualCtxText} setCtxText={setCasualCtxText} model={casualModel} />
              <label>
                <span>Thinking</span>
                <ThinkLadder value={casualThink} onPick={(v) => { setCasualThink(v); commitNow({ loadoutCasualThink: v }) }} />
              </label>
              <p className="prompt-note">// no need for casual — leave off unless reasoning · low/high add effort guidance</p>
            </div>
            <div className="loadout-col">
              <div className="loadout-title"># build</div>
              <ModelSelect label="Build model" value={codeModel} onChange={(v) => { setCodeModel(v); commitNow({ loadoutCodeModel: v }) }} models={models} />
              <CtxField label="Build context" ctxText={codeCtxText} setCtxText={setCodeCtxText} model={codeModel} hint="50000" />
              <label>
                <span>Thinking</span>
                <ThinkLadder value={codeThink} onPick={(v) => { setCodeThink(v); commitNow({ loadoutCodeThink: v }) }} />
              </label>
              <p className="prompt-note">// default med — low/high add effort guidance; level-aware models (gpt-oss, qwen3.8) budget natively · /think off to disable</p>
            </div>
          </div>
        ) : (
          <>
            <ModelSelect label="Casual model" value={casualModel} onChange={(v) => { setCasualModel(v); commitNow({ loadoutCasualModel: v }) }} models={models} />
            <CtxField label="Casual context" ctxText={casualCtxText} setCtxText={setCasualCtxText} model={casualModel} />
            <label>
              <span>Thinking (casual)</span>
              <ThinkLadder value={casualThink} onPick={(v) => { setCasualThink(v); commitNow({ loadoutCasualThink: v }) }} />
            </label>
            <p className="prompt-note">// no need for casual — leave off unless reasoning · low/high add effort guidance</p>
            <ModelSelect label="Build model" value={codeModel} onChange={(v) => { setCodeModel(v); commitNow({ loadoutCodeModel: v }) }} models={models} />
            <CtxField label="Build context" ctxText={codeCtxText} setCtxText={setCodeCtxText} model={codeModel} hint="50000" />
            <label>
              <span>Thinking (build)</span>
              <ThinkLadder value={codeThink} onPick={(v) => { setCodeThink(v); commitNow({ loadoutCodeThink: v }) }} />
            </label>
            <p className="prompt-note">// default med — low/high add effort guidance; level-aware models (gpt-oss, qwen3.8) budget natively · /think off to disable</p>
          </>
        )}
        <div className="hub-launch">
          <div className="hub-title">Sub-agents — call_subagent</div>
          <div className="hub-sub">model the delegated sub-agent runs on · empty = same as the parent · a base URL sends it to a second OpenAI-compatible server</div>
        </div>
        <label>
          <span>Sub-agent model (empty = same as the parent model)</span>
          <input
            type="text"
            spellCheck={false}
            value={subModel}
            placeholder="e.g. qwen3.5:4b — empty = parent model"
            onChange={(e) => setSubModel(e.target.value)}
          />
          {(models || []).length > 0 && (
            <select
              value={(models || []).some((m) => m.name === subModel) ? subModel : ''}
              onChange={(e) => { const v = e.target.value; setSubModel(v); commitNow({ subagentModel: v }) }}
              style={{ width: '100%' }}
            >
              <option value="">— same as parent (pick to override) —</option>
              {(models || []).map((m) => (
                <option key={m.name} value={m.name}>{m.name}</option>
              ))}
            </select>
          )}
        </label>
        <label>
          <span>Sub-agent thinking</span>
          <ThinkLadder value={subThink} onPick={(v) => { setSubThink(v); commitNow({ subagentThink: v }) }} />
        </label>
        <label>
          <span>Sub-agent base URL (empty = parent's engine · set = OpenAI-compatible /v1 server; reuses the compat API key)</span>
          <input
            type="text"
            spellCheck={false}
            value={subBaseUrl}
            placeholder="http://127.0.0.1:8080/v1"
            onChange={(e) => setSubBaseUrl(e.target.value)}
          />
        </label>
        <p className="prompt-note">// resolution: per-call profile &gt; per-call model arg &gt; profile model &gt; sub-agent model setting &gt; parent model · think: per-call arg &gt; profile &gt; setting &gt; off</p>
        <div className="hub-launch" style={{ marginTop: 10 }}>
          <div className="hub-title">Sub-agent profiles — named alternatives the orchestrator can pick</div>
          <div className="hub-sub">label each one (e.g. Cyber, 3D) — the orchestrator reads the label + description and passes profile=&lt;label&gt; to call_subagent · each profile can run on its own server + model</div>
        </div>
        {subProfiles.map((p, idx) => {
          const srv = profileServerValue(p)
          return (
            <div key={idx} style={{ padding: 10, marginBottom: 8, display: 'flex', flexDirection: 'column', gap: 6, border: '1px solid var(--line, #333)', borderRadius: 4 }}>
              <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                <input
                  type="text"
                  spellCheck={false}
                  value={p.label || ''}
                  placeholder="label — e.g. Cyber"
                  maxLength={40}
                  onChange={(e) => updateSubProfile(idx, { label: e.target.value })}
                  style={{ flex: 1 }}
                />
                <button className="btn-ghost" onClick={() => removeSubProfile(idx)} title="remove this profile">[ remove ]</button>
              </div>
              <input
                type="text"
                spellCheck={false}
                value={p.description || ''}
                placeholder="description — when should the orchestrator use this profile? (e.g. security / CTF / pentest tasks)"
                maxLength={200}
                onChange={(e) => updateSubProfile(idx, { description: e.target.value })}
              />
              <label>
                <span>Server</span>
                <select value={srv} onChange={(e) => setProfileServer(idx, e.target.value)} style={{ width: '100%' }}>
                  <option value="parent">parent engine (same server as the parent)</option>
                  <option value="ollama">Ollama (current server: {(ollamaUrl || 'http://127.0.0.1:11434').trim()})</option>
                  {(profiles || []).filter((lp) => (lp.url || '').trim()).map((lp) => (
                    <option key={lp.name} value={`launch:${lp.name}`}>launch profile: {lp.name} ({lp.url})</option>
                  ))}
                  <option value="custom">custom OpenAI-compatible server (URL below)</option>
                </select>
              </label>
              {srv === 'custom' && (
                <input
                  type="text"
                  spellCheck={false}
                  value={p.base_url || ''}
                  placeholder="http://127.0.0.1:8080/v1"
                  onChange={(e) => updateSubProfile(idx, { base_url: e.target.value })}
                />
              )}
              <label>
                <span>Model (empty = the sub-agent model setting / parent)</span>
                <input
                  type="text"
                  spellCheck={false}
                  value={p.model || ''}
                  placeholder="e.g. qwen3.5:4b — empty = sub-agent default"
                  onChange={(e) => updateSubProfile(idx, { model: e.target.value })}
                />
                {(models || []).length > 0 && srv !== 'custom' && (
                  <select
                    value={(models || []).some((m) => m.name === p.model) ? p.model : ''}
                    onChange={(e) => updateSubProfile(idx, { model: e.target.value }, true)}
                    style={{ width: '100%' }}
                  >
                    <option value="">— pick an installed model —</option>
                    {(models || []).map((m) => (
                      <option key={m.name} value={m.name}>{m.name}</option>
                    ))}
                  </select>
                )}
              </label>
              <label>
                <span>Thinking (profile override — off = no thinking for this profile)</span>
                <ThinkLadder value={p.think || 'off'} onPick={(v) => updateSubProfile(idx, { think: v }, true)} />
              </label>
            </div>
          )
        })}
        <button
          className="btn-solid"
          onClick={addSubProfile}
          disabled={subProfiles.length >= 20}
          title="add another named sub-agent profile"
          style={{ width: '100%', marginBottom: 8 }}
        >
          [ + add sub-agent profile ]
        </button>
        <div className="hub-launch" style={{ marginTop: 10 }}>
          <div className="hub-title">Diffusion profiles — generate_image</div>
          <div className="hub-sub">image-generation servers the model can call · label each one (e.g. LocalSD, Flux) — the orchestrator reads the label + description and passes profile=&lt;label&gt; to generate_image · openai_images = any OpenAI-compatible /images/generations server (LocalAI, SwarmUI, SD.Next); a1111 / comfy adapters arrive in a later phase</div>
        </div>
        {diffProfiles.map((p, idx) => (
          <div key={idx} style={{ padding: 10, marginBottom: 8, display: 'flex', flexDirection: 'column', gap: 6, border: '1px solid var(--line, #333)', borderRadius: 4 }}>
            <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
              <input
                type="text"
                spellCheck={false}
                value={p.label || ''}
                placeholder="label — e.g. LocalSD"
                maxLength={40}
                onChange={(e) => updateDiffProfile(idx, { label: e.target.value })}
                style={{ flex: 1 }}
              />
              <button className="btn-ghost" onClick={() => removeDiffProfile(idx)} title="remove this profile">[ remove ]</button>
            </div>
            <input
              type="text"
              spellCheck={false}
              value={p.description || ''}
              placeholder="description — when should the model use this server? (e.g. fast SDXL box for photos)"
              maxLength={200}
              onChange={(e) => updateDiffProfile(idx, { description: e.target.value })}
            />
            <label>
              <span>Kind</span>
              <select value={p.kind || 'openai_images'} onChange={(e) => updateDiffProfile(idx, { kind: e.target.value }, true)} style={{ width: '100%' }}>
                <option value="openai_images">openai_images — OpenAI-compatible /images/generations (LocalAI, SwarmUI, SD.Next)</option>
                <option value="a1111">a1111 — Automatic1111 / Forge / SD.Next native API (not implemented yet)</option>
                <option value="comfy">comfy — ComfyUI workflow (not implemented yet)</option>
              </select>
            </label>
            <label>
              <span>Base URL (the server root — /images/generations is appended)</span>
              <input
                type="text"
                spellCheck={false}
                value={p.base_url || ''}
                placeholder="http://127.0.0.1:8080/v1"
                onChange={(e) => updateDiffProfile(idx, { base_url: e.target.value })}
              />
            </label>
            <label>
              <span>Model (empty = the server's default)</span>
              <input
                type="text"
                spellCheck={false}
                value={p.model || ''}
                placeholder="e.g. sdxl / flux — empty = server default"
                onChange={(e) => updateDiffProfile(idx, { model: e.target.value })}
              />
            </label>
            <label>
              <span>API key (optional — sent as Authorization: Bearer)</span>
              <input
                type="password"
                spellCheck={false}
                value={p.api_key || ''}
                placeholder="optional"
                onChange={(e) => updateDiffProfile(idx, { api_key: e.target.value })}
              />
            </label>
            <label>
              <span>VRAM footprint in MB (0 = unknown — used by the eviction budget)</span>
              <input
                type="text"
                inputMode="numeric"
                spellCheck={false}
                value={p.vram_mb ?? 0}
                placeholder="0"
                onChange={(e) => updateDiffProfile(idx, { vram_mb: parseInt(e.target.value, 10) || 0 })}
              />
            </label>
            <label>
              <span>Generation timeout in seconds (0 = default 180s — raise it for a slow GPU; max 3600)</span>
              <input
                type="text"
                inputMode="numeric"
                spellCheck={false}
                value={p.timeout_s ?? 0}
                placeholder="0"
                onChange={(e) => updateDiffProfile(idx, { timeout_s: parseInt(e.target.value, 10) || 0 })}
              />
            </label>
            <label>
              <span>Steps (0 = server default — e.g. 8 for a turbo model, 20-30 for a normal one)</span>
              <input
                type="text"
                inputMode="numeric"
                spellCheck={false}
                value={p.steps ?? 0}
                placeholder="0"
                onChange={(e) => updateDiffProfile(idx, { steps: parseInt(e.target.value, 10) || 0 })}
              />
            </label>
            <label>
              <span>Sampler (empty = server default — e.g. euler, euler_a, dpmpp_2m, ddim)</span>
              <input
                type="text"
                spellCheck={false}
                value={p.sampler || ''}
                placeholder="e.g. euler"
                onChange={(e) => updateDiffProfile(idx, { sampler: e.target.value })}
              />
            </label>
            <label>
              <span>Scheduler (empty = server default — e.g. karras, uni_pc, normal, simple)</span>
              <input
                type="text"
                spellCheck={false}
                value={p.scheduler || ''}
                placeholder="e.g. karras"
                onChange={(e) => updateDiffProfile(idx, { scheduler: e.target.value })}
              />
            </label>
          </div>
        ))}
        <button
          className="btn-solid"
          onClick={addDiffProfile}
          disabled={diffProfiles.length >= 20}
          title="add another diffusion server profile"
          style={{ width: '100%', marginBottom: 8 }}
        >
          [ + add diffusion profile ]
        </button>
        <label>
          <span>Orchestrator eviction around image / sub-agent calls</span>
          <select value={evictMode} onChange={(e) => { setEvictMode(e.target.value); commitNow({ evictOrchestrator: e.target.value }) }} style={{ width: '100%' }}>
            <option value="auto">auto — evict only when the models exceed the VRAM budget</option>
            <option value="always">always — evict before every local image / sub-agent call</option>
            <option value="never">never — keep the orchestrator resident</option>
          </select>
        </label>
        <label>
          <span>VRAM budget in MB (0 = auto-detect total VRAM minus ~1 GB headroom)</span>
          <input
            type="text"
            inputMode="numeric"
            spellCheck={false}
            value={vramBudget}
            placeholder="0"
            onChange={(e) => setVramBudget(e.target.value)}
          />
        </label>
        <label>
          <span>System prompt ({mode} mode{showingDefault ? ' default' : ' — this chat only'})</span>
          <textarea
            rows={4}
            value={systemPrompt}
            onChange={(e) => setSystemPrompt(e.target.value)}
            placeholder={mode === 'casual' ? 'Empty = no system prompt in casual chats.' : 'You are a helpful assistant.'}
          />
          {showingDefault && mode === 'build' && (
            <p className="prompt-note">// build default (sysp.txt, {(modeDefaultPrompt || '').length} chars) — sent in every build chat without its own override</p>
          )}
          {showingDefault && mode === 'casual' && (
            <p className="prompt-note">// casual default ({(modeDefaultPrompt || '').length} chars) — sent in every casual chat; empty = none. The build prompt (sysp.txt) is separate and only applies in build mode.</p>
          )}
          {!showingDefault && (
            <p className="prompt-note">// per-chat override — saving writes THIS chat only; other chats keep their mode default</p>
          )}
          <div className="prompt-actions">
            <button className="btn-ghost" onClick={openExternal}>[ edit in external editor ]</button>
            <button className="btn-ghost" onClick={resetDefault}>[ reset to default ]</button>
            {watching && <button className="btn-ghost" onClick={stopWatching}>[ stop watching ]</button>}
          </div>
          {extMsg && <p className="prompt-note">{extMsg}</p>}
        </label>
        <label>
          <span>Temperature</span>
          <input
            type="number"
            min="0"
            max="2"
            step="0.1"
            value={temperature}
            onChange={(e) => setTemperature(Number(e.target.value))}
          />
        </label>
        <CtxField label="Context token length (this chat)" ctxText={ctxText} setCtxText={setCtxText} model={model} />
        <label className="sandbox-row">
          <input
            type="checkbox"
            checked={sandboxOn}
            onChange={(e) => { setSandboxOn(e.target.checked); commitNow({ sandboxTools: e.target.checked }) }}
          />
          <span>Sandbox model-run code (no network, isolated filesystem — Linux: bubblewrap — Windows: WSL)</span>
        </label>
        <label className="sandbox-row">
          <span>Sandbox backend (Windows):</span>
          <select
            className="modal-select"
            value={backendSel}
            disabled={!sandboxOn}
            onChange={(e) => { setBackendSel(e.target.value); commitNow({ sandboxBackend: e.target.value }) }}
          >
            <option value="auto">auto — WSL when available, else unsandboxed</option>
            <option value="wsl">WSL — require the WSL sandbox</option>
            <option value="off">off — always unsandboxed</option>
          </select>
        </label>
        <label>
          <span>Workspace root (build mode files live here — model cannot leave it)</span>
          <input
            type="text"
            spellCheck={false}
            value={wsRootText}
            placeholder="C:\Users\you\Documents\su1ra_projects"
            onChange={(e) => { setWsRootText(e.target.value); setWsMsg('') }}
            onBlur={commitWsRoot}
            onKeyDown={(e) => { if (e.key === 'Enter') e.target.blur() }}
          />
          <p className="prompt-note">// active project: {workspace?.project || '(none — /cd <name>)'} · /mkdir creates · /cd switches · saved on blur/Enter{wsMsg ? ` ${wsMsg}` : ''}</p>
        </label>
        <div className="hub-launch">
          <div className="hub-title">Web search (model tool — casual + build)</div>
          <div className="hub-sub">what the model queries for live info. searxng is keyless and free; brave needs a free key (2,000 queries/mo)</div>
        </div>
        <label>
          <span>Search backend</span>
          <select
            className="modal-select"
            value={wsApiSel}
            onChange={(e) => { setWsApiSel(e.target.value); commitNow({ websearchApi: e.target.value }) }}
          >
            <option value="searxng">searxng — free, no key (default)</option>
            <option value="brave">brave — free key, 2k/month</option>
            <option value="duckduckgo">duckduckgo — free scrape, may hit bot-walls</option>
          </select>
        </label>
        {wsApiSel === 'searxng' && (
          <label>
            <span>SearXNG instance URL (any public instance, or self-host for unlimited)</span>
            <input
              type="text"
              spellCheck={false}
              value={wsSearxText}
              placeholder="https://searxng.site/api/search"
              onChange={(e) => { setWsSearxText(e.target.value); setWsSearchMsg('') }}
              onBlur={commitWsSearch}
              onKeyDown={(e) => { if (e.key === 'Enter') e.target.blur() }}
            />
          </label>
        )}
        {wsApiSel === 'brave' && (
          <label>
            <span>Brave API key {websearchBraveKeySet ? '(saved — type to replace)' : '(free at brave.com/search/api)'}</span>
            <input
              type="password"
              value={wsBraveText}
              placeholder={websearchBraveKeySet ? '••••••••' : 'paste your key'}
              onChange={(e) => { setWsBraveText(e.target.value); setWsSearchMsg('') }}
              onBlur={commitWsSearch}
              onKeyDown={(e) => { if (e.key === 'Enter') e.target.blur() }}
            />
          </label>
        )}
        {wsApiSel === 'duckduckgo' && (
          <p className="prompt-note">// best-effort: DDG's bot-wall can block queries — searxng avoids that entirely</p>
        )}
        {wsSearchMsg && <p className="prompt-note">{wsSearchMsg}</p>}
        <div className="hub-launch">
          <div className="hub-title">Inference provider</div>
          <div className="hub-sub">which server su1ra talks to — ollama, or any OpenAI-compatible /v1 server (llama.cpp, LM Studio, vLLM, Strata...)</div>
        </div>
        <EngineIntro
          compact
          status={status}
          initialEngine={providerSel === 'openai_compat' ? 'custom' : 'ollama'}
          initialUrl={compatUrl}
          initialKeySet={compatApiKeySet}
          onChooseProvider={(name, opts = {}) => {
            setProviderSel(name)
            if (opts.baseUrl) setCompatUrl(opts.baseUrl)
            commitNow({
              provider: name,
              ...(opts.baseUrl ? { compatBaseUrl: opts.baseUrl } : {}),
              ...(opts.apiKey ? { compatApiKey: opts.apiKey } : {}),
            })
            onServerChanged?.()
          }}
          onLaunchServer={onLaunchServer}
          onResolved={onServerChanged}
          launchMsg={launchMsg}
        />
        {providerSel === 'openai_compat' && (
          <div>
            <label>
              <span>Server base URL</span>
              <input
                type="text"
                spellCheck={false}
                value={compatUrl}
                placeholder="http://127.0.0.1:8080/v1"
                onChange={(e) => setCompatUrl(e.target.value)}
                onBlur={() => commitNow({ compatBaseUrl: compatUrl.trim() })}
                onKeyDown={(e) => { if (e.key === 'Enter') e.target.blur() }}
              />
            </label>
            <p className="prompt-note">// presets:
              {['llama.cpp http://127.0.0.1:8080/v1', 'LM Studio http://localhost:1234/v1', 'Strata http://127.0.0.1:8080/v1'].map((p) => (
                <button key={p} className="btn-ghost" style={{ marginLeft: 6 }} onClick={() => { const u = p.split(' ')[1]; setCompatUrl(u); commitNow({ compatBaseUrl: u }) }}>{p.split(' ')[0]}</button>
              ))}
            </p>
            <label>
              <span>API key {compatApiKeySet ? '(saved — type to replace)' : '(optional)'}</span>
              <input
                type="password"
                value={compatKey}
                placeholder={compatApiKeySet ? '••••••••' : 'not required by most local servers'}
                onChange={(e) => setCompatKey(e.target.value)}
                onBlur={() => { if (compatKey.trim()) { commitNow({ compatApiKey: compatKey.trim() }); setCompatKey('') } }}
                onKeyDown={(e) => { if (e.key === 'Enter') e.target.blur() }}
              />
            </label>
            <label>
              <span>max_tokens cap (0 = none — stops runaway reasoning; the stop button always works)</span>
              <input
                type="text"
                value={compatMax}
                placeholder="0"
                onChange={(e) => setCompatMax(e.target.value.replace(/[^0-9]/g, ''))}
                onBlur={() => commitNow({ compatMaxTokens: parseInt(compatMax, 10) || 0 })}
                onKeyDown={(e) => { if (e.key === 'Enter') e.target.blur() }}
              />
            </label>
            <div className="prompt-actions">
              <button className="btn-ghost" onClick={testConnection} disabled={testBusy}>[ test connection ]</button>
              {testMsg && <span className="prompt-note" style={{ margin: 0 }}>{testMsg}</span>}
            </div>
            <div className="hub-launch">
              <div className="hub-title">Start a server from here</div>
              <div className="hub-sub">su1ra launches it, saves the url, and lists its models — /eject stops what su1ra started</div>
            </div>
            {launchOpts?.llamacpp?.binary && (
              <label>
                <span>llama.cpp — model file (.gguf){launchOpts.llamacpp.ggufs.length > 1 ? '' : launchOpts.llamacpp.ggufs.length === 1 ? '' : ' — none found in the usual folders; use [ browse ] to pick one from any drive'}</span>
                <div className="slider-row" style={{ gap: 8 }}>
                  <select
                    value={launchGguf}
                    onChange={(e) => setLaunchGguf(e.target.value)}
                    style={{ flex: 1 }}
                  >
                    <option value="">(first found)</option>
                    {launchOpts.llamacpp.ggufs.map((g) => <option key={g} value={g}>{g.split('/').pop()}</option>)}
                    {launchGguf && !launchOpts.llamacpp.ggufs.includes(launchGguf) && (
                      <option value={launchGguf}>{launchGguf.split(/[\\/]/).pop()}</option>
                    )}
                  </select>
                  <button className="btn-ghost" onClick={() => setBrowserOpen(true)} title="browse drives and folders for a .gguf">[ browse ]</button>
                  <input
                    type="text"
                    value={launchCtx}
                    onChange={(e) => setLaunchCtx(e.target.value.replace(/[^0-9]/g, ''))}
                    style={{ width: 90 }}
                    title="context size — fixed at launch for llama.cpp"
                  />
                  <button className="btn-accent" disabled={!!launchBusy} onClick={() => doLaunch('llamacpp', { gguf: launchGguf || undefined, ctx: parseInt(launchCtx, 10) || 8192 })}>
                    {launchBusy === 'llamacpp' ? '[ ... ]' : '[ start ]'}
                  </button>
                </div>
                {launchGguf && <span className="prompt-note" style={{ margin: 0, wordBreak: 'break-all' }}>// {launchGguf}</span>}
              </label>
            )}
            {browserOpen && (
              <GgufBrowser
                initialPath={launchGguf ? launchGguf.replace(/[\\/][^\\/]*$/, '') : ''}
                onPick={(p) => { setLaunchGguf(p); setBrowserOpen(false) }}
                onClose={() => setBrowserOpen(false)}
              />
            )}
            {launchOpts?.llamacpp?.binary && (() => {
              const sel = launchGguf || launchOpts.llamacpp.ggufs[0] || ''
              const fromBrowser = pickedInfo && pickedInfo.path === sel
              const aux = fromBrowser ? (pickedInfo.aux || {}) : (sel ? (launchOpts.llamacpp.aux || {})[sel] || {} : {})
              const eng = fromBrowser ? (pickedInfo.engram || {}) : (sel ? (launchOpts.llamacpp.engram || {})[sel] || {} : {})
              const mm = aux.mmproj ? aux.mmproj.split('/').pop() : ''
              const mt = aux.mtp ? aux.mtp.split('/').pop() : ''
              const mmOn = llamacppAux?.mmproj !== false
              const mtOn = llamacppAux?.mtp !== false
              const engOn = llamacppAux?.engram !== false
              const engDetected = eng.detected === true
              return (
                <div style={{ marginTop: 6, display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <label className="sandbox-row" title="multimodal projector — enables vision on this model">
                    <input type="checkbox" checked={mmOn} disabled={!mm} onChange={(e) => commitNow({ launchLlamacppMmproj: e.target.checked })} />
                    <span>mmproj {mm ? `— ${mm}` : '(none detected)'}</span>
                  </label>
                  <label className="sandbox-row" title="multi-token-prediction draft head — speculative decoding">
                    <input type="checkbox" checked={mtOn} disabled={!mt} onChange={(e) => commitNow({ launchLlamacppMtp: e.target.checked })} />
                    <span>mtp {mt ? `— ${mt}` : '(none detected)'}</span>
                  </label>
                  <label className="sandbox-row" title="Qwen4 per-layer n-gram embedding table — stream its rows from disk (mmap + lazy-mode) instead of keeping it resident in RAM/VRAM">
                    <input type="checkbox" checked={engOn} disabled={!engDetected} onChange={(e) => commitNow({ launchLlamacppEngram: e.target.checked })} />
                    <span>engram {engDetected ? `— ${eng.arch || 'qwen4'}${eng.table_gib ? ` · ~${eng.table_gib} GiB` : ''} (stream from disk)` : '(none detected)'}</span>
                  </label>
                  {engDetected && (
                    <span className="prompt-note" style={{ margin: 0 }}>// --load-mode mmap --lazy-mode on — reads only the rows each token needs; NVMe strongly recommended</span>
                  )}
                  <FlagsBox engine="llamacpp" hint="extra llama-server flags appended to every launch (e.g. -ngl 99 --cpu-moe -fa on)" />
                </div>
              )
            })()}
            {launchOpts?.lmstudio && (
              <div className="prompt-actions">
                <button className="btn-accent" disabled={!!launchBusy} onClick={() => doLaunch('lmstudio')}>
                  {launchBusy === 'lmstudio' ? '[ ... ]' : '[ start LM Studio server ]'}
                </button>
                <span className="prompt-note" style={{ margin: 0 }}>// via lms — load a model in LM Studio's own UI</span>
              </div>
            )}
            {launchOpts?.lmstudio && <FlagsBox engine="lmstudio" hint="extra arguments appended to `lms server start`" />}
            {profiles.map((p) => (
              <div className="prompt-actions" key={p.name}>
                <button className="btn-accent" disabled={!!launchBusy} onClick={() => doLaunch(p.name)}>
                  {launchBusy === p.name ? '[ ... ]' : `[ start ${p.name} ]`}
                </button>
                <button className="btn-ghost" onClick={() => removeProfile(p.name)}>[ remove ]</button>
                <span className="prompt-note" style={{ margin: 0 }}>// {p.command}</span>
              </div>
            ))}
            <label>
              <span>Custom server — name + start command ({'{port}'} gets a free port; url tells su1ra where it answers)</span>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 2fr', gap: 6 }}>
                <input type="text" placeholder="name (strata)" value={newProf.name} onChange={(e) => setNewProf((p) => ({ ...p, name: e.target.value }))} />
                <input type="text" spellCheck={false} placeholder="start command, e.g. ./strata serve --port {port}" value={newProf.command} onChange={(e) => setNewProf((p) => ({ ...p, command: e.target.value }))} />
                <input type="text" spellCheck={false} placeholder="url it answers on (http://127.0.0.1:{port}/v1)" value={newProf.url} onChange={(e) => setNewProf((p) => ({ ...p, url: e.target.value }))} />
                <input type="text" spellCheck={false} placeholder="working dir (optional)" value={newProf.cwd} onChange={(e) => setNewProf((p) => ({ ...p, cwd: e.target.value }))} />
              </div>
              <div className="prompt-actions">
                <button className="btn-ghost" onClick={addProfile} disabled={!newProf.name.trim() || !newProf.command.trim()}>[ save profile ]</button>
                {launchOpts?.running?.length > 0 && (
                  <button className="btn-ghost" onClick={stopLaunched} disabled={launchBusy === '__stop'}>
                    {launchBusy === '__stop' ? '[ ... ]' : `[ stop ${launchOpts.running.join(', ')} ]`}
                  </button>
                )}
                {launchMsg && <span className="prompt-note" style={{ margin: 0, whiteSpace: 'pre-wrap' }}>{launchMsg}</span>}
              </div>
            </label>
            <p className="prompt-note">// model management (pull/rm) is ollama-only — load models in this server's own UI, then /models to list them. /connect probes it.</p>
          </div>
        )}
        <div className="hub-launch" style={{ display: providerSel === 'ollama' ? '' : 'none' }}>
          <div className="hub-title">Need another model?</div>
          <div className="hub-sub">Pull from the Ollama library — e.g. qwen3, gemma3, deepseek-r1</div>
          <button className="btn-accent hub-cta" onClick={onOpenModels}>[ pull models ]</button>
        </div>
        {providerSel === 'ollama' && (
        <>
        <div className="hub-launch">
          <div className="hub-title">Engine — CPU or GPU for the Ollama server</div>
          <FlagsBox engine="ollama" hint="KEY=VALUE pairs become env vars for the Ollama server su1ra starts (e.g. OLLAMA_FLASH_ATTENTION=1)" />
          <div className="hub-sub">applies when Su1ra starts the server — restart below to take effect</div>
        </div>
        <label>
          <span>Engine</span>
          <div className="think-toggle">
            {[['auto', '[ auto ]'], ['cpu', '[ cpu only ]'], ['gpu', '[ gpu ]']].map(([v, label]) => (
              <button
                key={v}
                className={`btn-ghost${engineSel === v ? ' on' : ''}`}
                onClick={() => { setEngineSel(v); commitNow({ engine: v }) }}
              >
                {label}
              </button>
            ))}
          </div>
        </label>
        {engineSel === 'gpu' && (
          <div>
            {gpuInfo ? (
              <>
                <p className="prompt-note">
                  // NVIDIA CUDA: {gpuInfo.nvidia ? (gpuInfo.nvidia_names.join('; ') || 'detected') : 'not detected'}
                </p>
                <p className="prompt-note">
                  // Vulkan loader: {gpuInfo.vulkan ? 'present' : 'missing — install GPU drivers'}
                  {gpuInfo.intel ? ` · Intel: ${gpuInfo.intel}` : ''}
                  {gpuInfo.amd ? ` · AMD: ${gpuInfo.amd}` : ''}
                </p>
                {gpuInfo.nvidia ? (
                  <p className="prompt-note">// CUDA card found — Ollama uses it automatically, nothing to force</p>
                ) : gpuInfo.vulkan ? (
                  <>
                    <label className="sandbox-row">
                      <input
                        type="checkbox"
                        checked={vulkanOn}
                        onChange={(e) => { setVulkanOn(e.target.checked); commitNow({ engineVulkan: e.target.checked }) }}
                      />
                      <span>Use GPUs via Vulkan — for AMD cards ROCm can't see (RX 500/Vega era and older); works for most cards</span>
                    </label>
                    <label className="sandbox-row">
                      <input
                        type="checkbox"
                        checked={igpuOn}
                        onChange={(e) => { setIgpuOn(e.target.checked); commitNow({ engineIgpu: e.target.checked }) }}
                      />
                      <span>Allow integrated GPUs — tick if the iGPU is your ONLY gpu; untick so a discrete card (RX 580 etc.) wins over the iGPU</span>
                    </label>
                  </>
                ) : (
                  <p className="prompt-note">// no GPU backend visible — CPU it is (install GPU drivers, then re-open settings)</p>
                )}
              </>
            ) : (
              <p className="prompt-note">// detecting GPUs…</p>
            )}
          </div>
        )}
        {engineSel === 'cpu' && (
          <p className="prompt-note">// hides every GPU backend — pure CPU inference after restart</p>
        )}
        {gpuInfo && gpuInfo.env && Object.keys(gpuInfo.env).length > 0 && (
          <p className="prompt-note">
            // server env on restart: {Object.entries(gpuInfo.env).map(([k, v]) => `${k}=${v}`).join(' ')}
          </p>
        )}
        <div className="prompt-actions">
          <button className="btn-ghost" onClick={restartServer} disabled={restartBusy}>[ restart server ]</button>
          {restartMsg && <span className="prompt-note" style={{ margin: 0 }}>{restartMsg}</span>}
        </div>
        </>
        )}
      </div>
    </div>
  )
}
