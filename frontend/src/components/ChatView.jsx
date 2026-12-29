import { useEffect, useRef, useState } from 'react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import rehypeKatex from 'rehype-katex'
import 'katex/dist/katex.min.css'
import OllamaSetup from './OllamaSetup'
import LlamaCppInstall from './LlamaCppInstall'
import EngineIntro from './EngineIntro'
import { copyText } from '../clip'

function displayizeSingleLine(seg) {
  return seg
    .split('\n')
    .map((line) => {
      const t = line.trim()
      if (t.length > 4 && t.startsWith('$$') && t.endsWith('$$') && (t.match(/\$\$/g) || []).length === 2) {
        return `$$\n${t.slice(2, -2)}\n$$`
      }
      return line
    })
    .join('\n')
}

function convertMathDelims(text) {
  return text
    .split(/```/)
    .map((seg, i) =>
      i % 2 === 1
        ? seg
        : displayizeSingleLine(
            seg
              .replace(/\\\((.+?)\\\)/gs, (_, m) => `$${m}$`)
              .replace(/\\\[(.+?)\\\]/gs, (_, m) => `$$$$${m}$$$$`),
          ),
    )
    .join('```')
}
import { formatStats } from '../statsFormat'

function ThinkBlock({ text }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="think">
      <div className="think-label" onClick={() => setOpen((v) => !v)}>
        {open ? '▾' : '▸'} thinking · {text.trim().length} chars
      </div>
      {open && <div className="think-text">{text.trim()}</div>}
    </div>
  )
}

function ToolBlock({ name, code, onLoadToIde }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="tool">
      <div className="tool-label" onClick={() => setOpen((v) => !v)}>
        {open ? '▾' : '▸'} tool: {name} · {code.split('\n').length} lines
      </div>
      {open && (
        <div className="tool-code">
          <button className="tool-load" onClick={() => onLoadToIde && onLoadToIde(code)}>
            [ load to ide ]
          </button>
          <pre>
            <code>{code}</code>
          </pre>
        </div>
      )}
    </div>
  )
}

function ToolOutputBlock({ content }) {
  const lines = content.split('\n')
  const [open, setOpen] = useState(lines.length <= 12)
  return (
    <div className="tool">
      <div className="tool-label" onClick={() => setOpen((v) => !v)}>
        {open ? '▾' : '▸'} tool output · {lines.length} lines
      </div>
      {open && <pre className="tool-out">{content}</pre>}
    </div>
  )
}

// call_subagent tool output: "[subagent · model · N rounds · M tool calls]"
// header, optional [timed out]/[subagent error] notes, the final answer, and
// a trailing "[trace: ...]" line. Rendered as a collapsible card.
function SubagentBlock({ content }) {
  const lines = content.split('\n')
  const header = lines[0] || ''
  const last = lines[lines.length - 1] || ''
  const hasTrace = last.startsWith('[trace:')
  const end = hasTrace ? lines.length - 1 : lines.length
  const notes = []
  let i = 1
  while (i < end && /^\[(timed out|subagent error)/.test(lines[i])) {
    notes.push(lines[i])
    i += 1
  }
  const answer = lines.slice(i, end).join('\n').trim()
  const trace = hasTrace ? last.slice('[trace:'.length, -1).trim() : ''
  const label = header.replace(/^\[subagent · /, '').replace(/\]$/, '')
  const [open, setOpen] = useState(false)
  return (
    <div className="tool subagent">
      <div className="tool-label" onClick={() => setOpen((v) => !v)}>
        {open ? '▾' : '▸'} subagent · {label}
      </div>
      {open && (
        <div className="subagent-body">
          {notes.map((n, k) => (
            <div key={k} className="subagent-note">
              {n}
            </div>
          ))}
          <pre className="tool-out">{answer}</pre>
          {trace && trace !== 'none' && <div className="subagent-trace">trace: {trace}</div>}
        </div>
      )}
    </div>
  )
}

// generate_image tool output: "[image ok] generated-1.png · 1024x1024 · 18s ·
// seed 1234 · [image 3]" + a markdown line "![generated-1.png](/api/attachments/12)".
// Rendered as a card: thumbnail + header + [ open ] / [ download ].
function ImageBlock({ content, onOpenArtifact }) {
  const lines = content.split('\n')
  const header = lines[0] || ''
  const md = lines.find((l) => /^!\[.*\]\(\/api\/attachments\/\d+\)/.test(l)) || ''
  const m = /^!\[(.*?)\]\((\/api\/attachments\/\d+)\)/.exec(md)
  const src = m ? m[2] : ''
  const name = m ? m[1] : ''
  const label = header.replace(/^\[image ok\]\s*/, '')
  return (
    <div className="tool image-block">
      <div className="tool-label">image · {label}</div>
      {src ? (
        <>
          <img
            className="image-block-thumb"
            src={src}
            alt={name}
            title="click to open in the preview pane"
            onClick={() => onOpenArtifact && onOpenArtifact(imageDoc(src, name))}
          />
          <div className="image-block-actions">
            <button onClick={() => onOpenArtifact && onOpenArtifact(imageDoc(src, name))}>[ open ]</button>
            <button onClick={() => downloadImage(src, name)}>[ download ]</button>
          </div>
        </>
      ) : (
        <pre className="tool-out">{content}</pre>
      )}
    </div>
  )
}

// A generated/attached image shown inline in markdown: click opens it in the
// artifact pane (a tiny html doc wrapping the attachment URL), plus download.
function imageDoc(src, alt) {
  const safeAlt = String(alt || '').replace(/[<>&"]/g, '')
  return (
    '<!doctype html><html><head><meta charset="utf-8"><style>' +
    'html,body{margin:0;height:100%;background:#101018}' +
    'body{display:flex;align-items:center;justify-content:center}' +
    'img{max-width:100%;max-height:100%;object-fit:contain}' +
    '</style></head><body><img src="' + src + '" alt="' + safeAlt + '"></body></html>'
  )
}

function downloadImage(src, name) {
  const a = document.createElement('a')
  a.href = src
  a.download = name || 'image.png'
  document.body.appendChild(a)
  a.click()
  a.remove()
}

function ChatImage({ src, alt, onOpenArtifact }) {
  return (
    <span className="chat-img-wrap">
      <img
        className="chat-img"
        src={src}
        alt={alt || ''}
        title="click to open in the preview pane"
        onClick={() => onOpenArtifact && onOpenArtifact(imageDoc(src, alt))}
      />
      <span className="chat-img-actions">
        <button onClick={() => onOpenArtifact && onOpenArtifact(imageDoc(src, alt))}>[ open ]</button>
        <button onClick={() => downloadImage(src, alt)}>[ download ]</button>
      </span>
    </span>
  )
}

function lastHtmlBlock(text) {
  const blocks = [...text.matchAll(/```html\n([\s\S]*?)(```|$)/gi)]
  return blocks.length ? blocks[blocks.length - 1][1].replace(/\n$/, '') : null
}

function lastCodeBlock(text, lang) {
  const blocks = [...text.matchAll(new RegExp('```' + lang + '\\n([\\s\\S]*?)(```|$)', 'gi'))]
  return blocks.length ? blocks[blocks.length - 1][1].replace(/\n$/, '') : null
}

// A code block is an SVG artifact when fenced as ```svg, or when it is a
// bare/xml block whose root element is <svg>.
function isSvgBlock(text, lang) {
  if (lang === 'svg') return true
  const t = text.trim()
  return /^<svg[\s>]/i.test(t) || (/^<\?xml/i.test(t) && /<svg[\s>]/i.test(t.slice(0, 400)))
}

// Sandboxed preview wrapper: checkerboard shows transparency, CSS scales the
// root <svg> to fit. sandbox="" = no scripts, no same-origin, no forms.
function svgPreviewDoc(svg) {
  return (
    '<!doctype html><html><head><meta charset="utf-8"><style>' +
    'html,body{margin:0;height:100%}' +
    'body{display:flex;align-items:center;justify-content:center;' +
    'background:linear-gradient(45deg,#191922 25%,transparent 25%,transparent 75%,#191922 75%) 0 0/16px 16px,' +
    'linear-gradient(45deg,#191922 25%,transparent 25%,transparent 75%,#191922 75%) 8px 8px/16px 16px,#101018}' +
    'svg{max-width:min(100%,420px);max-height:280px;width:auto;height:auto}' +
    '</style></head><body>' + svg + '</body></html>'
  )
}

// Single-doc preview: sibling css/js blocks are inlined so the sandboxed
// iframe renders styled. Downloads keep them as separate project files.
function previewDoc(html, css, js) {
  let doc = html
  if (css && !/<style[\s>]/i.test(doc)) {
    const tag = `<style>\n${css}\n</style>`
    doc = /<\/head\s*>/i.test(doc) ? doc.replace(/<\/head\s*>/i, `${tag}\n</head>`) : tag + '\n' + doc
  }
  if (js && !/<script[\s>]/i.test(doc)) {
    const tag = `<script>\n${js}\n</script>`
    doc = /<\/body\s*>/i.test(doc) ? doc.replace(/<\/body\s*>/i, `${tag}\n</body>`) : doc + '\n' + tag
  }
  return doc
}

function Linkified({ text }) {
  const [mark, setMark] = useState(null)

  async function copyAll() {
    const ok = await copyText(text)
    setMark(ok ? 'copied' : 'failed')
    setTimeout(() => setMark(null), 1500)
  }
  const parts = text.split(/(https?:\/\/[^\s)]+)/g)

  return (
    <div className="sys-out-wrap">
      <pre className="sys-out">
        {parts.map((p, i) =>
          /^https?:\/\//.test(p) ? (
            <a key={i} className="chat-link" href={p} target="_blank" rel="noreferrer">
              {p}
            </a>
          ) : (
            p
          ),
        )}
      </pre>
      <button className="sys-copy" onClick={copyAll}>
        {mark === 'copied' ? '[ copied ]' : mark === 'failed' ? '[ copy failed ]' : '[ copy ]'}
      </button>
    </div>
  )
}

const PAGE_SUMMARY_RE = /^Summarize this web page in under ~300 words\.[^\n]*\n\n--- (.*) ---\n(\S+)\n/

function UserMsg({ m, streaming, onResendFrom }) {
  const pageSummary = PAGE_SUMMARY_RE.exec(m.content || '')
  const [mark, setMark] = useState(null)
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')

  async function doCopy() {
    const ok = await copyText(m.content)
    setMark(ok ? 'copied' : 'failed')
    setTimeout(() => setMark(null), 1500)
  }

  if (editing) {
    return (
      <div className="msg user">
        <span className="prompt-char">❯</span>
        <div className="user-edit">
          <textarea
            className="user-edit-input"
            value={draft}
            rows={Math.min(8, draft.split('\n').length + 1)}
            autoFocus
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault()
                setEditing(false)
                onResendFrom?.(m, draft)
              } else if (e.key === 'Escape') {
                setEditing(false)
              }
            }}
          />
          <div className="user-edit-actions">
            <button onClick={() => { setEditing(false); onResendFrom?.(m, draft) }}>[ save + resend ]</button>
            <button onClick={() => setEditing(false)}>[ cancel ]</button>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="msg user">
      <span className="prompt-char">❯</span>
      {pageSummary ? (
        <div className="user-text" title={pageSummary[2]}>// summarize page: {pageSummary[1]}</div>
      ) : (
        <div className="user-text">{m.content}</div>
      )}
      {m.attachments?.length > 0 && (
        <div className="user-attachments">
          {m.attachments.map((a, i) => (
            <div className="user-attach" key={a.id ?? i}>
              <div className="attach-title">
                {a.kind === 'document' ? `[doc ${a.idx || i + 1}]` : `[image ${a.idx || i + 1}]`}
              </div>
              {a.kind === 'document' ? (
                <div className="attach-doc" title={a.filename}>
                  <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                    <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
                    <path d="M14 3v5h5" />
                    <path d="M9 13h6M9 17h6" />
                  </svg>
                  <span className="attach-doc-name">{a.filename}</span>
                </div>
              ) : (
                <img className="attach-thumb" src={`/api/attachments/${a.id}`} alt={a.filename || `image ${i + 1}`} />
              )}
            </div>
          ))}
        </div>
      )}
      {!streaming && (
        <span className="user-actions">
          <button onClick={doCopy}>
            {mark === 'copied' ? '[ copied ]' : mark === 'failed' ? '[ copy failed ]' : '[ copy ]'}
          </button>
          {!pageSummary && (
            <button onClick={() => { setDraft(m.content); setEditing(true) }}>[ edit ]</button>
          )}
          <button onClick={() => onResendFrom?.(m)}>[ redo ]</button>
        </span>
      )}
    </div>
  )
}

export function splitThinking(content, strictClose = false) {
  // Markers are the backend's own wrappers: ollama.py stream_chat emits
  // "<think>\n" on the first thinking-field delta, "\n</think>\n\n" when
  // content resumes and "\n</think>" at done. GGUF imports whose template
  // lacks the .Think toggle (e.g. the MiniCPM5-2b-abliterated casual loadout)
  // emit the same "<think>" inline as ordinary CONTENT regardless of
  // think:off and never close it, and a mid-stream tool call can strand an
  // opener in the message that finally gets committed.
  // strictClose: final messages only. While a message streams, an unclosed
  // "<think>" tail collapses entirely (field-driven thinking greys out
  // instead of flashing raw text). On the final render the tail still
  // collapses but splits at its last blank line, so a real answer following
  // the reasoning stays visible as content; with no blank line the whole tail
  // is reasoning and collapses. (strictClose used to render unclosed tails as
  // content — that leaked raw reasoning into chat.)
  const parts = []
  let rest = content
  let inThink = false
  while (rest) {
    const openIdx = rest.indexOf('<think>')
    const closeIdx = rest.indexOf('</think>')
    if (!inThink) {
      if (openIdx === -1 || (closeIdx !== -1 && closeIdx < openIdx)) {
        if (rest.trim()) parts.push({ think: false, text: rest })
        break
      }
    } else if (closeIdx === -1) {
      if (rest.trim()) {
        const splitAt = strictClose ? rest.lastIndexOf('\n\n') : -1
        if (splitAt === -1) {
          parts.push({ think: true, text: rest })
        } else {
          const thinkPart = rest.slice(0, splitAt)
          const answer = rest.slice(splitAt)
          if (thinkPart.trim()) parts.push({ think: true, text: thinkPart })
          if (answer.trim()) parts.push({ think: false, text: answer })
        }
      }
      break
    }
    const idx = inThink ? closeIdx : openIdx
    if (idx > 0) parts.push({ think: inThink, text: rest.slice(0, idx) })
    rest = rest.slice(idx + (inThink ? 8 : 7))
    inThink = !inThink
  }
  return parts
}

function CodeBlock({ text, lang, className, children, props, onRunCode, onDownloadArtifact, streaming }) {
  const [mark, setMark] = useState(null)
  const isSvg = !streaming && isSvgBlock(text, lang)

  async function doCopy() {
    const ok = await copyText(text)
    setMark(ok ? 'copied' : 'failed')
    setTimeout(() => setMark(null), 1500)
  }

  return (
    <div className="code-block">
      <div className="code-head">
        <span className="code-lang">{lang || 'text'}</span>
        <span style={{ flex: 1 }} />
        <button className="code-copy" onClick={doCopy}>
          {mark === 'copied' ? '[ copied ]' : mark === 'failed' ? '[ copy failed ]' : '[ copy ]'}
        </button>
        {isSvg && onDownloadArtifact && (
          <button className="code-run" onClick={() => onDownloadArtifact(text, undefined, undefined, 'svg')}>
            [ download ]
          </button>
        )}
        {lang === 'python' && (
          <button className="code-run" onClick={() => onRunCode && onRunCode(text)}>
            [ run code ]
          </button>
        )}
      </div>
      {isSvg && (
        <div className="svg-preview">
          <iframe className="svg-frame" sandbox="" title="svg preview" srcDoc={svgPreviewDoc(text)} />
        </div>
      )}
      <pre>
        <code className={className} {...props}>{children}</code>
      </pre>
    </div>
  )
}

function AssistantContent({ content, toolCalls, streaming, onLoadToIde, onRunCode, onDownloadArtifact, onOpenArtifact }) {
  if (!content && !(toolCalls || []).length) return streaming ? <span className="cursor" /> : null
  const parts = splitThinking(content, !streaming)
  return (
    <>
      {parts.map((p, i) =>
        p.think ? (
          <ThinkBlock key={i} text={p.text} />
        ) : (
          <div key={i} className="md">
            <Markdown
              remarkPlugins={[remarkGfm, remarkMath]}
              rehypePlugins={[[rehypeKatex, { throwOnError: false, strict: false }]]}
              components={{
                img({ src, alt, node: _node, ...props }) {
                  if (typeof src === 'string' && src.startsWith('/api/attachments/')) {
                    return <ChatImage src={src} alt={alt} onOpenArtifact={onOpenArtifact} />
                  }
                  return <img src={src} alt={alt || ''} {...props} />
                },
                code({ className, children, ...props }) {
                  const text = String(children).replace(/\n$/, '')
                  const lang = /language-(\w+)/.exec(className || '')?.[1]
                  const isBlock = className?.includes('language-') || text.includes('\n')
                  if (!isBlock) return <code className={className} {...props}>{children}</code>
                  return (
                    <CodeBlock text={text} lang={lang} className={className} props={props} onRunCode={onRunCode} onDownloadArtifact={onDownloadArtifact} streaming={streaming}>
                      {children}
                    </CodeBlock>
                  )
                },
              }}
            >
              {convertMathDelims(p.text)}
            </Markdown>
          </div>
        ),
      )}
      {(toolCalls || []).map((tc, i) => (
        <ToolBlock
          key={`tool-${i}`}
          name={tc?.function?.name || 'tool'}
          code={tc?.function?.arguments?.code || ''}
          onLoadToIde={onLoadToIde}
        />
      ))}
      {streaming && <span className="cursor" />}
    </>
  )
}

export default function ChatView({ messages, status, streaming, showStats, onLoadToIde, onRunCode, onDownloadArtifact, onOpenArtifact, onOllamaReady, onResendFrom, onLaunchServer, onChooseProvider, diffusionProfiles, onAddDiffusionProfile, launchMsg, onOpenSettings }) {
  const scrollRef = useRef(null)
  const stickRef = useRef(true)

  function handleScroll() {
    const el = scrollRef.current
    if (!el) return
    stickRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80
  }

  useEffect(() => {
    const el = scrollRef.current
    if (el && stickRef.current) el.scrollTop = el.scrollHeight
  }, [messages])

  return (
    <div className="chat" ref={scrollRef} onScroll={handleScroll}>
      <div className="chat-inner">
        {messages.length === 0 ? (
          <div className="empty">
            <h1>chat with your local models<span className="cursor" /></h1>
            <p>// everything runs on your machine</p>
            <p>// type /help for commands, or just start typing</p>
            <p>// before you begin: check /settings — pull models, pick an accent, tune your chat</p>
            <p>// new here? /connect to start ollama → pull a model in /settings → /models &lt;name&gt; to start chatting</p>
            <p>// use /build for decks, docs, sheets & code — best results</p>
            {status && !status.ok && (
              <>
                <p className="warn">// cannot reach the {status.provider === 'openai_compat' ? 'model server' : 'ollama server'} — pick an engine below or fix the url in /settings</p>
                <EngineIntro
                  status={status}
                  onChooseProvider={onChooseProvider}
                  onLaunchServer={onLaunchServer}
                  onResolved={onOllamaReady}
                  onOpenSettings={onOpenSettings}
                  diffusionProfiles={diffusionProfiles}
                  onAddDiffusionProfile={onAddDiffusionProfile}
                  launchMsg={launchMsg}
                />
              </>
            )}
          </div>
        ) : (
          messages.map((m) =>
            m.role === 'user' ? (
              <UserMsg key={m.id} m={m} streaming={streaming} onResendFrom={onResendFrom} />
            ) : m.role === 'system' ? (
              <div key={m.id} className="msg system">
                {m.spinner ? <span className="image-spinner" aria-hidden="true" /> : null}
                <Linkified text={m.content} />
              </div>
            ) : m.role === 'tool' ? (
              <div key={m.id} className="msg tool-msg">
                {(m.content || '').startsWith('[subagent · ') ? (
                  <SubagentBlock content={m.content} />
                ) : (m.content || '').startsWith('[image ok]') ? (
                  <ImageBlock content={m.content} onOpenArtifact={onOpenArtifact} />
                ) : (
                  <ToolOutputBlock content={m.content} />
                )}
              </div>
            ) : (
              <div key={m.id} className="msg assistant">
                <div className="who">── assistant ─────────────────────────────</div>
                <AssistantContent content={m.content} toolCalls={m.tool_calls} streaming={streaming} onLoadToIde={onLoadToIde} onRunCode={onRunCode} onDownloadArtifact={onDownloadArtifact} onOpenArtifact={onOpenArtifact} />
                {(() => {
                  if (!onDownloadArtifact || streaming) return null
                  const html = lastHtmlBlock(m.content || '')
                  if (!html) return null
                  const css = lastCodeBlock(m.content || '', 'css')
                  const js = lastCodeBlock(m.content || '', 'js') || lastCodeBlock(m.content || '', 'javascript')
                  const multi = Boolean(css || js)
                  return (
                    <span className="artifact-actions">
                      <button className="code-run artifact-dl" onClick={() => onOpenArtifact(previewDoc(html, css, js))}>
                        [ open artifact ]
                      </button>
                      <button className="code-run artifact-dl" onClick={() => onDownloadArtifact(html, css, js)}>
                        {multi ? '[ download project ]' : '[ download artifact ]'}
                      </button>
                    </span>
                  )
                })()}
                {m.stats && showStats && (
                  <pre className="stats-out">{formatStats(m.stats)}</pre>
                )}
              </div>
            ),
          )
        )}
      </div>
    </div>
  )
}
