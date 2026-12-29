# Dynamic Island for Windows

**Claude Code stops and asks you something. You are watching a film. You answer from the top of your screen, and the film never stops.**

![Claude asks a question while a film plays, the answer is typed on the island, a command is allowed with one click](docs/demo.gif)

You give Claude Code a job, switch to something else, and find out 20 minutes later that it has been waiting for a "yes". This small black pill sits at the top of your screen and tells you the moment Claude needs you. Click it and you are in **the same chat**: read the answer, reply, watch it work. No window switching.

## Install

You need Windows 11 and [Python 3.11 or newer](https://www.python.org/downloads/). Windows 10 may work too, but nobody has tested it yet. In PowerShell:

```powershell
irm https://raw.githubusercontent.com/sarhaanblip/dynamic-island-windows/main/install.ps1 | iex
```

It installs into its own folder (`%LOCALAPPDATA%\Programs\DynamicIsland`), starts with Windows, and asks before it connects to Claude Code. Run the same line again to update.

Already downloaded the code? `powershell -ExecutionPolicy Bypass -File install.ps1` sets it up right where it is.

## What it does with Claude Code

- **Pings you when Claude stops.** Red means it asked you something, green means it is done.
- **Opens the same chat.** Click the ping and reply. You see what Claude is doing with your reply, then its next answer. Write while it is still busy, and it gets your message when it stops.
- **Allow or Deny from the island.** You see the whole command or the whole change. If it is long, Allow only works after you have scrolled to the end.
- **Answers Claude's button questions**, or takes your own words instead.
- **Shows what every Claude is doing**, live. Several chats at once are fine.
- **Stays out of the way.** Hidden in games and presentations. Over a full-screen film only things that need an answer appear.

Tested with Claude Code in the terminal and in the desktop app.

## And the rest of your day

![The panel with every AI and the microphone, the music player, two things at once, and the file shelf](docs/features.png)

- **Notifications** from all your apps.
- **Music**: cover, progress and controls for whatever is playing. Synced lyrics if you turn them on.
- **Timer**: scroll on the pill to set it, click to pause.
- **File shelf**: drop files on the island, drag them out again somewhere else.
- **Battery, microphone and camera**: a short flash when you plug in, run low, or an app starts listening or watching.
- Drag it to the left or right side of the screen and it turns upright.

ChatGPT and Antigravity show a light too, but only as a guess from their CPU use and notifications.

## Good to know

- **Replies work with Claude Code only.** It is the one tool here with an official way (hooks) to hand a message to a chat that is already open.
- A reply from the island reaches Claude marked as an automatic message. For normal answers that makes no difference. For risky steps Claude may still ask you to confirm in its own window. The Allow / Deny card and the button questions are official approvals and always count.
- The island listens on `127.0.0.1:47823`, for this PC only, and refuses requests from web pages. Any other program you run could talk to it, as it could to any local tool.
- Nothing is collected or uploaded. The only thing it ever contacts is [lrclib.net](https://lrclib.net), and only if you turn on lyrics: it sends the title and the artist.
- It uses about 140 MB of memory and 4 to 5% of one core (measured on a 2015 laptop) while a light pulses, less when idle.

## Connect your own tool

One request sets a light:

```powershell
curl.exe http://127.0.0.1:47823/set/mytool/working
```

Use `working`, `attention`, `done`, `idle` or `end`.

## Uninstall

Right-click the icon near the clock, untick **Connect Claude Code** and **Start with Windows**, choose **Quit**, then delete the folder. Your Claude settings were backed up next to the original before every change.

## How it is built

Python and PySide6, drawn by hand, no browser inside. No build step.

| File | What is in it |
|---|---|
| `island.py` | the pill, its cards and the local server |
| `chatbox.py` | the chat window |
| `claude_link.py` | everything about Claude Code's hooks |
| `extras.py` | microphone, camera and lyrics |
| `docs/demo.py` | draws the pictures above from the real code |

Before you open a pull request, run the tests. They drive the real window over real HTTP:

```powershell
.venv\Scripts\python test_island.py
.venv\Scripts\python island.py --selftest
```

## License

[MIT](LICENSE). Not affiliated with Apple or Anthropic. Dynamic Island is a trademark of Apple Inc., Claude is a trademark of Anthropic.
