# Using jzr from AI agents

[← jzr-tools](../README.md) · [Install](install.md) · [Images](images.md) · [Video and audio](video-audio.md) · [PDF](pdf.md) · [Text and data](text-and-data.md) · [Files](files.md) · [Ports and host](system.md) · [Settings](settings.md) · [Shortcuts](shortcuts.md) · [Completion](completion.md) · [AI agents](ai-agents.md)

<img src="assets/agents.svg" alt="How AI agents reach jzr: four skills for agents with a shell, an MCP server for apps without one" width="100%">


Agents that can run commands need only the skills. The MCP server is for programs
without a shell, such as Claude Desktop.

| Client | Skills | MCP server |
|---|---|---|
| Claude Code | `jzr agent install`, or the plugin (from 0.3.0) | `jzr agent install --mcp`, or the plugin |
| Codex | `jzr agent install` | `jzr agent install --mcp` |
| Cursor | `jzr agent install` | the entry or link that `--mcp` prints |
| VS Code / Copilot | – | `jzr agent install --mcp` (when `code` is on PATH) |
| Claude Desktop | – | the entry that `--mcp` prints |
| Gemini CLI, Antigravity, Devin, Goose | read `~/.agents/skills`: `jzr agent install --agent codex` | their own MCP settings |
| Zed, Cline and others | – | the usual `mcpServers` JSON, with `jzr agent mcp` as the command |

For one Claude Code, use either the plugin or `jzr agent install`, not both:
it would see two copies of the skills and two servers.

The plugin comes from this repository's marketplace:

```
claude plugin marketplace add jzr-supove/jzr-tools
claude plugin install jzr@jzr-tools
```

It starts the server with `uvx`, so it needs [uv](https://docs.astral.sh/uv/)
but no installed jzr.

## Skills

```
jzr agent install
```

installs four skills: short guides that tell an AI agent which jzr command does
a job, so it runs `jzr` instead of writing its own script. Agents keep only
each skill's name and description in mind, and load one when a task needs it.

| Skill | Commands |
|---|---|
| `jzr-media` | `image`, `video`, `audio`, `ffmpeg`, `download`, `transcript`, `ytdlp` |
| `jzr-pdf` | `pdf`, `doc` |
| `jzr-data` | `data convert`, `jwt`, `env` |
| `jzr-system` | `port`, `host`, `bind`, `completion` |

They are four small skills instead of one large one because an agent pays for
every word of a skill it loads: a PDF job then loads the PDF commands only.

Small jobs that agents already do well with standard tools are left out of
the skills and the MCP server on purpose: renaming files, hashes, timestamps,
UUIDs, passwords, random picks, Base64, URL encoding, slugs, text diffs and
JSON formatting. In the [benchmark](agent-benchmark.md) every rename run used
`ls` and `mv` even with jzr installed, so listing them only cost tokens. The
commands are still there for you: `jzr file rename`, `jzr hash` and the rest.

| Agent | Where the skills go |
|---|---|
| Claude Code | `~/.claude/skills/jzr-media` and the other three |
| Codex | `~/.agents/skills/jzr-media` and the other three |
| Cursor | Reads either; alone, it gets `~/.agents/skills/` |

- It is installed for every agent whose folder (`~/.claude`, `~/.codex` or
  `~/.cursor`) exists. `--agent claude` or `--agent codex` picks one, found or
  not.
- `--project` uses the current folder instead: `.claude/skills/`, or
  `.agents/skills/` with `--agent codex`.
- A copy that you changed, that a newer jzr installed, or that jzr did not
  install is left alone unless you add `--overwrite`. `--dry-run` only shows
  what would happen.
- After upgrading jzr, run `jzr agent install` again. Up to 0.3.0 jzr installed
  one skill named `jzr`; the install removes that copy, unless you changed it
  (then it asks for `--overwrite`) or jzr did not install it (then it is left).
- `jzr agent remove` takes the skills out again. `jzr agent skill` lists them
  and `jzr agent skill jzr-pdf` prints one (`--path`: its folder in the
  package).

The guides tell agents to leave `jzr host clean`, `jzr host procs --kill` and
`jzr ffmpeg install` or `jzr ytdlp install` to you, and to ask before they change your setup.

## MCP server

The server needs an extra that is not installed by default:

```
uv tool install "jzr-tools[mcp]"      # or: pipx install "jzr-tools[mcp]"
jzr agent install --mcp
```

`--mcp` installs the skills as above and then sets up the server for your user:

- Claude Code, Codex and VS Code are told through their own command lines
  (`claude mcp add`, `codex mcp add`, `code --add-mcp`). One that is not on
  PATH is skipped; Claude Code gets the command to run later.
- For Cursor and Claude Desktop it prints the entry to add, and for Cursor also
  a link that adds it. jzr does not edit their settings files itself. In Claude
  Desktop: Settings > Developer > Edit Config, paste it and restart the app.
- `--client claude`, `codex`, `vscode`, `cursor` or `desktop` handles only that
  one. `--dry-run` shows the commands instead of running them.

`jzr agent remove --mcp` takes the server out of Claude Code and Codex again and
says where to remove it by hand elsewhere. Any other MCP client can start the
server with `jzr agent mcp`, which talks over stdin and stdout.

| Tools | What they can do |
|---|---|
| Read only | `image_info`, `pdf_info`, `pdf_text` (prints only), `video_info`, `audio_info`, `audio_tags`, `env_compare`, `jwt`, `port_show`, `host_status` and others: look and answer, change nothing |
| New files only | `image_compress`, `image_convert`, `image_resize`, `image_strip` (without `--in-place`), `pdf_merge`, `pdf_split`, `pdf_organize`, `pdf_compress`, `pdf_images`, `pdf_from_images`, `doc_convert`, `data_convert`, `video_compress`, `video_convert`, `video_trim`, `video_gif`, `audio_convert`, `audio_trim`, `download`, `transcript`: have no `--overwrite`, so a file that exists is never replaced |
| Destructive | `audio_tags_edit`, `port_kill`: marked as such, so a client can ask you first |

- The options of a command are the arguments of its tool: `--max-side` is
  `max_side`. Relative paths count from the folder the client started the server
  in, so agents are told to use absolute paths.
- One tool runs at a time. A long encode keeps the others waiting, and a client
  may stop waiting for it; run big jobs in a shell.
- A result longer than 20,000 characters is cut at a line and says so.
- Tools answer with the plain lines jzr prints when its output is not a
  terminal, as an agent's shell gets them too: full paths, no marks or
  colour (see [Colours and plain output](install.md#colours-and-plain-output)).
- `jzr host clean`, `jzr ffmpeg install` and `remove`, `jzr ytdlp install`
  and `remove`, `jzr bind`, `jzr config` and `jzr completion` are not offered,
  `download` and `transcript` cannot read browser cookies, and `host_procs`
  cannot end anything.

## Does it pay off?

Measured with Claude Code on two Linux machines: every run with jzr gave a
correct result, and on a machine without ffmpeg, ImageMagick or Python
libraries the jobs cost 0.79x to 0.84x as much and took half the time or less.
On a fully equipped machine they cost about the same. The MCP server came out
close to the skills but adds more to every session. Details and limits:
[What jzr changes for an agent](agent-benchmark.md).
