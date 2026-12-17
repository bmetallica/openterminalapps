# 33 · Developing: Git and AI in the editor

*For users.* What OTA prepares for developers once the administrators have switched it on. Whether
it is on for you, you see from a **Git** tile under "Other applications" and from the AI assistant
in your editor.

## Git (OTA-Git) ✅

OTA brings its own Git server ([Forgejo](https://forgejo.org)).

**In the browser:** the **Git** tile opens it; you are signed in with your OTA account. There you
create repositories. New ones are private.

**In the workspace** Git is ready to use, at every start and every resume:

```bash
git clone https://git.firma.de/your-name/project.git    # no password prompt
git push
```

- Name and e-mail for commits come from OTA. What you set yourself in `~/.gitconfig` takes precedence.
- The access applies **only to this workspace** and ends with it. At the next start there is a new
  one. You do not need to keep any of it.
- Other Git servers (GitHub, a company server) work alongside as usual, with your own credentials
  or SSH keys.

**SSH instead of HTTPS:** you enter your public key in Forgejo in the browser (Settings → SSH
keys). After that `git clone ssh://git@git.firma.de:2222/…` works, but **only from workspaces**.
From your own computer, use HTTPS.

The exact name of the server is on the Git tile and in the address bar when you open it.

## The AI assistant in the editor (IDE-AI) ✅

**VS Code**, **VSCodium** and the **JetBrains IDEs** (IntelliJ IDEA, PyCharm …) contain
[Continue](https://continue.dev), connected to your company's AI server. Your data goes to that
server, not to a service on the internet.

What it can do:
- **Chat** about your code, with a choice of model
- **Edit:** select code and say what should change
- **Agent mode:** the model reads and changes files and suggests commands, each time with your
  confirmation

**In VS Code** Continue sits on the right in the sidebar and opens by itself the first time you open
a folder. If you have closed it, **Ctrl+Alt+B** brings it back. The built-in Copilot is switched off.

**In JetBrains IDEs** you find Continue as a tool window at the edge.

At a workspace's first start it can take a minute or two until the assistant is there: OTA installs
it in the background so the start does not wait. If the editor is already open, restart it once
afterwards.

**Your own settings:** OTA rewrites the configuration `~/.continue/config.yaml` at every start. If
you want to maintain it yourself, delete the first line (`# Verwaltet von OTA …`). After that OTA
no longer touches it. If you delete the whole file, OTA's version comes back at the next start.

### Continue is gone or behaves differently ✅

First check whether only the icon is missing: in JetBrains IDEs **View → Tool Windows → Continue**,
in VS Code **Ctrl+Alt+B**. New plugins like to push an icon into the **⋯** at the edge.

If Continue really is missing, something has usually displaced our version: an update from the
Marketplace, a disabled plugin or a configuration of your own. Then, on the dashboard, in the tile of
the running workspace: **⋯ → Set up AI tools again**. Close PyCharm and VSCodium first. It takes up
to a minute and

- removes a Continue copy from the Marketplace (JetBrains and VS Code/VSCodium),
- switches Continue back on if it was disabled,
- puts your own `~/.continue/config.yaml` aside as `config.yaml.vor-ota-<date>` and writes OTA's,
- installs OTA's packages once more.

Then start the editor. Other plugins and extensions stay as they are. The entry is only there if
IDE-AI is switched on for you.

**Please do not accept an update for Continue from the Marketplace** if the editor offers one. OTA's
version is set up for your AI server and adapted to the IDE.

## opencode and its memory ✅

If the administration has turned on **opencode**, the command `opencode` is available in the
terminal, connected to your company's AI server. Start it in your project's directory:

```bash
cd ~/my-project
opencode                 # new session
opencode -c              # continue the last session
opencode -s <id>         # continue a particular session
```

- **Your own settings** belong in `~/.config/opencode/opencode.json`: your own providers, your own
  MCP servers, your own default model. OTA's defaults are in `/etc/opencode/` and are added.
- **If you had installed opencode yourself,** the same command now starts OTA's version. Your
  installation stays next to it as `opencode.vor-ota`; your sessions and settings remain.

**The memory** (if it is turned on): every opencode session has its own long-term memory. The model
keeps in it the goal and state of the work, decisions with their reasons, your preferences and the
specifics of the project. It survives opencode summarising a long history and you continuing the
session days later with `opencode -c`.

- **Every session sees only its own memory.** A new session starts empty. Subagents and forks
  (`--fork`) share the memory of their session.
- Whether opencode asks before saving is set by the administration.
- **You can see and edit everything** in OTA:
  - **opencode · Memories** in the sidebar shows all sessions.
  - The tile's **⋯** menu shows, under **Memory (opencode sessions)**, only those of this
    workspace.
  - There you can edit entries, pin them (they then always come along), delete them, create your
    own and copy or move them to another session.
  - **Continue working with what another session knows:** open the new session B, choose session A
    under **Access to other sessions** and click **Grant access**. From the next recall B also
    reads A's memory, marked with its origin. A itself stays unchanged: B cannot change anything
    there, and whatever B saves stays with B. **Revoke access** undoes it. B appears in the list as
    soon as opencode has used the memory in it once, that is right at the start of the session.
  - There is also an export as JSON or Markdown.
- The memory does not accept **credentials**.
- **Nobody but you** sees your entries, not even the administration.
- Sessions nobody has used for a long time are deleted after a period. The view shows the period.

**Your own documents for opencode:** in the same view, under **Documents**, you can upload manuals,
guidelines or spreadsheets and group them into **libraries with versions**. For each workspace you
decide whether opencode always uses the newest version, all of them or a fixed one. Then just ask,
for example "Which version of the manual applies to software 7.4?" **Try the search** shows what
opencode would find. Details: [chapter 39](39-erweiterungen.md#documents-and-libraries).

## How busy is my workspace? ✅

`free`, `htop` and `uptime` show **the workspace's** limits inside it: the memory it has, the
number of cores it may use at most, and its own load. The process list only shows your processes
anyway. `htop` is not installed in every workspace; in a root workspace get it with
`sudo apt install htop`.

**One exception:** the CPU bars in `top` and `htop` (at the top, per core) still show the load of
the whole server. The per-process percentages are correct. For your workspace's CPU there is
**`ota-top`** in the terminal:

```
ota-top          continuously, every 2 seconds (q quits)
ota-top -n 1     print once
```

It shows:

- **CPU**: used relative to the upper limit. The template's cores are allotted; beyond that you
  may use up to the limit while the server is idle.
- **Memory**: in use, split into programs and file cache, the peak since start and the limit. If
  it runs full, the kernel ends a program; `ota-top` reports that.
- **Throttled**: the CPU limit kicked in. You notice it as stutter even when the server is
  otherwise idle. The remedy is a template with more cores (administrators).
- **Waiting**: how much time programs waited for CPU, memory or disk (last 10 seconds). A high
  memory value usually means too little RAM.
- The programs using the most CPU.

## Docker

Docker is only available in **root workspaces** ([chapter 32](32-root-arbeitsplatz-nutzen.md#docker-)).
