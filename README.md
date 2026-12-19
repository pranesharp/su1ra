# Su1ra (सूत्र) — v0.3.3

THE BEST harness for your LOCAL AI agentic work - simple UI for simple setup and simple work right away.
A local, cli-style app for **any local inference server** — llama.cpp, Ollama, LM Studio, Strata, anything that speaks OpenAI's `/v1` — with first-class Ollama support. Removing the hassle of setting up agentic tool calls externally.
Everything runs on your machine, your models, your data, no cloud, no accounts.

I'd appreciate feedback on my page : https://vault-pranesh.pages.dev/

<img width="1919" height="1139" alt="Screenshot 2026-10-06 202750" src="https://github.com/user-attachments/assets/bfaad273-f85f-4be6-bdf9-16e24c86584d" />



```
React + Vite frontend  →  FastAPI backend (:8000)  →  engine layer
   (dark console UI)        (also serves the UI)          ├─ any OpenAI-compatible server (/v1)
                                                          │   llama.cpp · LM Studio · vLLM · Strata · …
                                                          ├─ Ollama native (:11434)
                                                          └─ GUI launch profiles — start servers from the app
                                    ↓
                  SQLite at ~/.local/share/su1ra/ (%APPDATA%\su1ra on Windows)
```

## Multi-engine (new in v0.3.3)

Su1ra is no longer Ollama-only. Pick an inference engine in `/settings`:

- **OpenAI-compatible** — point Su1ra at any server exposing `/v1` (llama.cpp's `llama-server`, LM Studio, vLLM, SGLang, Strata/PolyStrata, Ollama's own `/v1`…). Model list, capability probe, streaming, stats and error handling all come from one adapter. What each server doesn't offer, Su1ra says so honestly instead of failing weirdly.
- **Ollama native** — full support as before (native stats, think levels, `keep_alive`, pull/rm, auto-spawn with GPU env switches).
- **Start servers from the GUI** — one-click launch profiles: Su1ra finds `llama-server`, scans `~/models` / `~/Downloads` / `~/.cache/llama.cpp` for GGUFs, picks a free port, waits out the model load, and connects. LM Studio via `lms`, plus **custom profiles** — type any start command once (`./strata serve --port {port}`) and it becomes a button. `/eject` stops what *Su1ra* started, never your own servers.
- **llama.cpp model features, auto-detected** — when you launch a GGUF, Su1ra looks in the model's folder for its companion files and attaches them for you: **mmproj** (vision projector, `--mmproj`), **mtp** (speculative draft head, `--spec-type draft-mtp`), and **Qwen4 Engram** (the per-layer n-gram table, streamed from disk with `--load-mode mmap --lazy-mode on` instead of sitting in RAM/VRAM). Each has a persisted toggle in `/settings` under the llama.cpp launcher; a feature with no matching file shows "(none detected)" and stays off. Context is shown as two numbers: the model's **trained** window (read from the GGUF header) and the **server** context (the `-c` you launched with).
- **Per-chat engine pinning** — a chat remembers which server it was born on; switching engines never breaks old chats.
- **`/term`** — your own shell in the side pane (PTY, xterm): tail server logs, restart llama-server with new flags, anything. User-only by design — the model never drives your terminal; its own shell access goes through the same sandbox as `run_python` (`run_shell`).
- **Casual mode reads and computes** — casual arms the read/compute tier: `read_document` (attached PDFs/docs), sandboxed `run_python` and `run_shell`. Numbers get *run*, not hallucinated. Workspace writes and artifact builders stay build-mode-only — that boundary is the sandbox, not a switch.

## Features

- **Streaming chat** with markdown, LaTeX math (KaTeX), and collapsible `// thinking` blocks
- **True tool-calling** — tool-capable models execute Python and bash through a sandboxed subprocess and read the output; works proactively (the model decides when to run code)
- **Agentic file workspace (build mode)** — give the model a project folder and it reads, writes, and edits files in place instead of pasting rewrites into chat. Scoped to one workspace root no matter what (set it in `/settings`, build section); the model can create but never delete. HTML artifacts preview live from disk as it works.
- **Built-in Python IDE** — real PTY-backed terminal: ANSI colors, progress bars, interactive `input()`, Ctrl-C; auto-opens when the model presents Python code
- **Chat ↔ IDE bridge** — run code from chat with one click, attach IDE runs back into the conversation
- **Modes** — pick the right weight for the job:
  - `casual` (default): quick chat, document reads, sandboxed computation. No system prompt beyond a short tool-guidance note.
  - `/build`: the design system prompt, file + Python + bash tools, workspace projects — decks, docs, sheets, SVGs, apps. For anything you'll revise. Casual asks that look like artifacts get a one-click `[ switch to /build ]` nudge.
  - `/build <message>`: one-shot — full build-mode brains for a single message, then back to casual.
- **Command console** — the only navigation surface; tab-complete everything:

  | Command | What it does |
  |---|---|
  | `/help` | list all commands (annotated by engine — what the active engine can't do, it says so) |
  | `/models` | list models; `/models <name\|n>` to select, `/models pull <name>` / `rm` (Ollama; other engines: their own UI) |
  | `/newchat` | start a new conversation |
  | `/chats` | list chats; `/chats <n\|id>` to open |
  | `/purge` | delete ALL chats — with a click-to-confirm |
  | `/delchat` | delete a chat (`/delchat all` = same as purge) |
  | `/clear` | clear the current chat (messages only, keeps the chat + settings) |
  | `/rename` | rename this chat (also: click the title top-left) |
  | `/build` | toggle build mode; `/build <msg>` arms one message |
  | `/casual` | switch to casual mode (read/compute tools, sandboxed) |
  | `/modes` | show mode, model, ctx, think, tools, engine, workspace |
  | `/mkdir` | new project folder in the workspace — `/mkdir <name>` |
  | `/cd` | switch active project — `/cd <name>`, bare `/cd` shows root + project |
  | `/settings` | open the settings modal |
  | `/stats` | toggle per-reply performance stats |
  | `/think` | thinking — `/think` (ladder menu), `/think off\|low\|med\|high\|ultra\|auto` (this chat, persisted) |
  | `/term` | your own shell in the side pane (user-only, never the model's) |
  | `/eject` | stop servers Su1ra started (Ollama it spawned, GUI-launched llama-servers) |
  | `/connect` | start/reconnect Ollama; on other engines: probe + list what's reachable |
  | `/ide` | toggle the Python IDE pane |
  | `/web` | toggle the Browser Pane |
  

  Workspace happy path: `/mkdir deck` → `/cd deck` → `/build` → *"build it as index.html in the workspace"* → revise in place, preview reloads, chat stays clean.

- **In-app update check** — on boot Su1ra asks GitHub Releases whether a newer version exists and shows a dismissible `[ download update ]` banner. Same-version rebuilds are caught too: the installer writes a build stamp, so a re-uploaded v0.3.3 still notifies you ("newer build of this version").
- 10 accent themes, persistent history in SQLite, per-chat system prompt / temperature / context length


<img width="1898" height="1129" alt="Screenshot 2026-10-06 202543" src="https://github.com/user-attachments/assets/0cc33661-ba2a-4cdf-bce5-e001c1b52538" />



## Requirements

- **An inference server** — any one of:
  - **llama.cpp** (`llama-server`) — Su1ra can start it for you from the GUI; bring a GGUF
  - **Ollama** — the app detects or starts it for you (or the in-app `[ install ollama ]` button); pull models from its registry
  - **LM Studio, vLLM, SGLang, Strata…** — anything OpenAI-compatible; set the URL in `/settings`, or save a custom launch profile and start it from the GUI
- At least one tool-capable model for agentic work. Rule of thumb: GGUF via llama.cpp, registry pulls via Ollama, or whatever your server exposes.
*MoE(s) USUALLY work well locally.*
*The least taxing for the best output for MY device (running on an arrow lake no dgpu) was on gemma4 : e4b and e2b And qwen3.5 4b*
*If you can afford it, I'm pretty sure Qwen 3.8 would work the best*  

*For a lower spec device I'd suggest you use a separate general tool call and chat model like gemma4 : e4b / e2b, and for coding specifically you could use qwen 3.5 4b (gemma4 can do weaker levels of codes as well, if its a simple code or so, and maybe you could build ON to the same code with qwen.) For lower end hardware, I suggest you turn off thinking for gemma and KEEP THINKING ON FOR QWEN.*

### Sandboxed execution (Linux + Windows)

Model-written code (`run_python`, `run_shell`) runs inside a real sandbox: **bubblewrap** on Linux, and on Windows **WSL + bubblewrap** (a locked-down Linux distro — no network, no access to the rest of your drives, file access only inside the scratch dir). This is what keeps model-written code from touching your machine — in casual mode too, since casual arms compute.

You need WSL **only if**: you're on Windows. Casual chat and build mode both use the sandbox for tools.

You'll know it's missing: the first sandboxed tool run prints an `unavailable` note with the exact install command right in the chat, and `/settings` has a **Sandbox backend** picker (auto / WSL / off).

One-time setup (~5 min):

```powershell
# 1. Install WSL + a default distro (admin prompt; Windows restart required)
wsl --install

# 2. Install the two packages Su1ra needs inside the distro (no password needed)
#    Ubuntu / Debian (default after wsl --install):
wsl -d Ubuntu -u root -e sh -c "apt-get update && apt-get install -y python3 bubblewrap"
#    Arch (ArchWSL from the Store):
wsl -d archlinux -u root -e sh -c "pacman -Syu --needed --noconfirm python bubblewrap"
#    (any other distro: just install "python3" + "bubblewrap" with its package manager)
```

That's it — Su1ra detects the distro automatically. Without WSL, tool code still runs but **unsandboxed** (the tool result tells you, loudly). Keep the default `auto` backend: it uses WSL when available and only falls back when it isn't.

## Install

### Windows [ NEW RELEASE ]

Download `Su1ra-setup-x64.exe` from releases and run it. Pick an engine in `/settings` — llama.cpp + a GGUF, or Ollama (fetched by the installer), or point at a running server.

### Linux (Working well on arch for me)

Just Git clone and the requirements will do Then run the sh from dir :

```bash
git clone https://github.com/pranesharp/su1ra.git && cd su1ra
python -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
cd frontend && yarn && yarn build && cd ..
./launcher-linux.sh        # or: .venv/bin/python desktop.py
```

Requires GTK + WebKitGTK (present on most desktop distros).

### From source

```bash
python -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
cd frontend && yarn && yarn build && cd ..
.venv/bin/python desktop.py
```

## Building the packages

Linux users run from source or the sh script(above). Packaged installers:

```bash
packaging/build-linux.sh          # PyInstaller bundle + tar.gz
```

Windows (run on a Windows machine in the activated venv as well as wsl, with [Inno Setup 6](https://jrsoftware.org/isinfo.php) installed) or directly via bat script in dir:

```bat
packaging\build-windows.bat
```
## Acknowledgements
*This project was developed with the assistance of agents for drafting , testing, and debugging code.*


## Data

Everything lives in `~/.local/share/su1ra/` (SQLite history, settings, IDE scratch, server launch logs). Delete it for a factory reset. GUI-launched servers write logs to `~/.local/share/su1ra/logs/`.

## License

Su1ra is MIT-licensed. Bundled third-party components and their licenses are listed in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
