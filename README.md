# Dynamic Island for Windows

[Website](https://dynamic-island-for-windows.pages.dev/) · [Download for Windows](https://dynamic-island-for-windows.pages.dev/DynamicIslandSetup.exe)

https://github.com/user-attachments/assets/eab1a068-f287-42c2-9d32-fddcf6698534

**Your AI agent stops and asks you something. You are watching a film. You answer from the top of your screen, and the film never stops.**

![An AI agent asks a question while a film plays, the answer is typed on the island, a command is allowed with one click](docs/demo.gif)

You give your AI agent a job, switch to something else, and find out 20 minutes later that it has been waiting for a "yes". This small black pill sits at the top of your screen and tells you the moment it needs you. Click it and you are in **the same chat**: read the answer, reply, watch it work. No window switching.

It finds the agents on your PC and connects to them by itself: **Claude Code, Codex, Antigravity, Gemini, Cursor, Copilot, Qwen, Droid and Hermes**. Anything else needs [one line](#connect-anything-else).

## Install

**Download it.** [DynamicIslandSetup.exe](https://dynamic-island-for-windows.pages.dev/DynamicIslandSetup.exe) (22 MB) brings everything it needs, also Python. Open it and click Install. It is not signed, so Windows may warn you the first time: click **More info**, then **Run anyway**.

**Or let your AI do it.** Paste this into any AI agent that can run commands on your PC:

```text
Install this on my PC: https://github.com/sarhaanblip/dynamic-island-windows
```

**Or use one line.** For this one you need [Python 3.11 or newer](https://www.python.org/downloads/). In PowerShell:

```powershell
irm https://raw.githubusercontent.com/sarhaanblip/dynamic-island-windows/main/install.ps1 | iex
```

It needs 64-bit Windows 11, or Windows 10 version 1809 or newer. It is built for Windows 10 too, but nobody has run it on a real Windows 10 PC yet.

That is all. It is at the top of your screen now, starts with Windows every time, and has an icon on your desktop. Run the same line or a newer installer again to update.

It lives in its own folder (`DynamicIsland` in your user folder). To connect, it adds its hooks to the settings of each agent it finds, next to your own hooks, and keeps a backup of every file it changes. You can switch that off with a right-click on its icon near the clock.

Already downloaded the code? `powershell -ExecutionPolicy Bypass -File install.ps1` sets it up right where it is.

<details>
<summary>Notes for the AI agent that installs it</summary>

1. Tell the user what will happen: it gets its own folder, starts with Windows, puts an icon on the desktop, and adds hooks to the settings of the AI agents it finds (with backups). Go on when they agree.
2. Run this. It asks nothing and needs no administrator rights:
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://raw.githubusercontent.com/sarhaanblip/dynamic-island-windows/main/install.ps1 | iex"
   ```
3. If it says that Python is missing, ask the user, run `winget install Python.Python.3.12` (no winget on an older Windows 10: get it from python.org), open a new shell and repeat step 2.
4. Check it: `curl.exe http://127.0.0.1:47823/status` answers when the island is running.

</details>

## What it does with your AI agents

- **Pings you when one stops.** Red means it asked you something, green means it is done.
- **Opens the same chat.** Click the ping and reply. You see what the agent is doing with your reply, then its next answer. Write while it is still busy, and it gets your message when it stops.
- **Allow or Deny from the island.** You see the whole command or the whole change. If it is long, Allow only works after you have scrolled to the end.
- **Answers Claude's button questions**, or takes your own words instead.
- **Shows what every agent is doing**, live. Several at once are fine.
- **Stays out of the way.** Hidden in games and presentations. Over a full-screen film only things that need an answer appear.

| | Light and ping | Reply in the same chat | Allow / Deny | |
|---|:-:|:-:|:-:|---|
| Claude Code | ✓ | ✓ | ✓ | |
| Codex | ✓ | ✓ | ✓ | open `/hooks` in Codex once and trust the island |
| Qwen Code | ✓ | ✓ | ✓ | |
| Antigravity | ✓ | ✓ | in its window | doesn't tell hooks that it waits for an approval |
| Gemini CLI | ✓ | ✓ | red light | |
| Droid | ✓ | ✓ | red light | |
| Copilot CLI | ✓ | ✓ | red light | |
| Cursor | ✓ | ✓ | in its window | doesn't tell hooks that it waits for an approval |
| Hermes | ✓ | opens its window | red light | run `hermes` in a terminal once and answer `y` |

**Tested so far:** Claude Code (terminal and desktop app) and the Antigravity CLI, in real chats. The others are built from their official hook documentation and tested with the events described there, not yet with the real program. If yours does something odd, please open an issue.

## And the rest of your day

![The panel with every AI and the microphone, the music player, two things at once, and the file shelf](docs/features.png)

- **Notifications** from all your apps.
- **Music**: cover, progress and controls for whatever is playing. Synced lyrics if you turn them on.
- **Timer**: scroll on the pill to set it, click to pause.
- **File shelf**: drop files on the island, drag them out again somewhere else.
- **Battery, microphone and camera**: a short flash when you plug in, run low, or an app starts listening or watching.
- Drag it to the left or right side of the screen and it turns upright.

## Good to know

- Claude Code can take a reply hours later. The other agents only take one while they are ending their turn, so the island keeps them there: up to 10 minutes after a question, 2 minutes when they are just done. It lets go the moment you open their window, and it never holds an agent that a script runs.
- A reply from the island reaches the agent marked as an automatic message. For normal answers that makes no difference. For risky steps it may still ask you to confirm in its own window. The Allow / Deny card and the button questions are official approvals and always count.
- The island listens on `127.0.0.1:47823`, for this PC only, and refuses requests from web pages. Any other program you run could talk to it, as it could to any local tool.
- Nothing is collected or uploaded. The only thing it ever contacts is [lrclib.net](https://lrclib.net), and only if you turn on lyrics: it sends the title and the artist.
- It uses less than 100 MB of memory (Task Manager shows about 40) and 5% of one core while a light pulses (measured on an older laptop), less when idle.

## Connect anything else

One request sets a light:

```powershell
curl.exe http://127.0.0.1:47823/set/mytool/working
```

Use `working`, `attention`, `done`, `idle` or `end`. If your tool has hooks like the agents above, adding it properly takes a few lines in [`agents.py`](agents.py).

## Uninstall

Settings > Apps > **Dynamic Island for Windows** > Uninstall. If you installed it without the exe, run `powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\DynamicIsland\uninstall.ps1"` instead. Both take its hooks out of your agents' settings first. Every settings file was backed up next to the original before it was changed.

## How it is built

Python and PySide6, drawn by hand, no browser inside. No build step, except for the exe: `.venv\Scripts\python setup\build.py` packs it with a small Python of its own.

| File | What is in it |
|---|---|
| `island.py` | the pill, its cards and the local server |
| `chatbox.py` | the chat window |
| `claude_link.py` | everything about Claude Code's hooks |
| `agents.py` | the other agents: their settings, their events, their way to take a reply |
| `extras.py` | microphone, camera, lyrics, finding an agent's window |
| `setup/` | the installer window, and the script that packs the exe |
| `docs/demo.py` | draws the pictures above from the real code |

Before you open a pull request, run the tests. They drive the real window over real HTTP:

```powershell
.venv\Scripts\python test_island.py
.venv\Scripts\python agents.py
.venv\Scripts\python claude_link.py
.venv\Scripts\python island.py --selftest
```

## License

[MIT](LICENSE). Not affiliated with Apple or with any of the AI companies named here. Dynamic Island is a trademark of Apple Inc.; the names of the agents belong to their makers.
