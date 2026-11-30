# What jzr changes for an AI agent

[← AI agents](ai-agents.md) · [How the benchmark works](../bench/README.md)

We ran the same jobs through Claude Code with and without jzr, on two Linux
machines, and compared what each run cost, how many turns and seconds it
took, and whether its result was right.

**In short:** jzr makes an agent more reliable, and on a machine without
ffmpeg, ImageMagick or Python libraries it also makes the agent cheaper and
faster. On a machine that already has those tools it costs about the same.
Use the skills where the agent has a shell; the MCP server is for apps
without one.

- **Every run with jzr gave a correct result**: 144 of 144. Without jzr, 7 of
  96 runs handed back a wrong file (Excel dates left as serial numbers, a HEIC
  photo that was never converted) and 5 more ran out of time while pip
  downloaded packages.
- **On a bare machine** (no media tools, standard-library Python) a job with
  the skills cost 0.79x to 0.84x as much and, on every job but `rename`, took
  half the time or less, usually in fewer turns (often 4 against 6).
- **On a fully equipped machine** the skills cost 0.97x on Fedora with the
  workbook job counted and 1.05x to 1.10x without it. For jobs the model
  already does with one ffmpeg or ImageMagick command, reading the skill costs
  more than it saves.
- **Having jzr installed and unused** adds $0.0012 to a session with the
  skills and about $0.003 with the MCP server, against $0.0239 for starting a
  session at all.
- The money is small either way: $0.03 to $0.09 a job.

## What was run

| Part | What was used |
|---|---|
| Agent | Claude Code 2.1.332, model Claude Sonnet 5.5, 3 runs of every job in every setup |
| jzr | The code released as 0.4.0 (it still called itself 0.3.0), with the four skills (`jzr-media`, `jzr-pdf`, `jzr-data`, `jzr-system`) |
| Machines | Fedora Linux (2026-11-27) and Ubuntu on WSL 2 (2026-11-28) |
| Setups | `baseline`: no jzr. `skill`: jzr and its skills, as `jzr agent install` sets up. `mcp`: the jzr MCP server only |
| Full machine | ffmpeg, ImageMagick and python3 present. Fedora has ImageMagick 7, Ubuntu ImageMagick 6 |
| Bare machine | The same machine with those tools and the system Python libraries hidden; pip and downloads still work, `sudo` does not. Only `baseline` and `skill` |
| Cost | Claude Code's own `total_cost_usd`: API prices, not a subscription. Median of the runs whose result was correct |

Each run gets its own folder holding the job's input files, and a private
`/tmp`. Afterwards a check reads the result: the files, sizes, tags, pages and
values it should have. The jobs:

| Job | What the agent is asked |
|---|---|
| `gif` | Make a 3-second, 480-pixel GIF from a video, under 2 MB |
| `compress` | Copy a 4000×3000 JPEG to under 500 kB at the same size |
| `videosize` | Copy a video to under 8 MB, whole length and sound |
| `tags` | Set artist, album, title and track on three MP3s and embed a cover |
| `pdfsplit` | Split a 9-page PDF into pages 1–3, 4–6 and the rest |
| `batch` | Convert a folder tree of mixed images, HEIC among them, to JPEG; two share a name |
| `xlsxjson` | Turn a workbook into JSON, one key per sheet, rows keyed by the header; the check also wants dates as dates |
| `rename` | Rename six photos to `trip-001.jpg` and on, oldest first |

These are jobs of the kind jzr was built for, with `gif` and `compress` as
jobs the model already does with one command it knows. They are not a fair
sample of everything an agent does.

## Results

Cost with the skills compared with no jzr, per job (lower is better; `–`
where the baseline never passed, so there is nothing to compare):

| Job | Full, Fedora | Full, WSL | Bare, Fedora | Bare, WSL |
|---|---:|---:|---:|---:|
| `gif` | 1.33x | 1.33x | – (0 of 3 passed) | 0.76x |
| `compress` | 1.21x | 1.23x | 0.76x | 0.81x |
| `videosize` | 1.09x | 1.12x | 0.75x | 0.65x |
| `tags` | 1.19x | 1.08x | 1.01x | 0.89x |
| `pdfsplit` | 0.95x | 0.92x | 0.81x | 0.71x |
| `batch` | 0.99x | 0.81x | 0.94x | 0.88x |
| `xlsxjson` | 0.57x | – (0 of 3 passed) | 0.68x | 0.69x |
| `rename` | 1.03x | 1.06x | 1.08x | 1.04x |
| **All jobs** | **0.97x** | **1.05x** | **0.84x** | **0.79x** |

"All jobs" sums the jobs that every setup passed at least once on that
machine, so it leaves out the jobs marked `–`. Less the cost of starting a
session, which is the same in every setup, the bare-machine jobs cost 0.66x
(Fedora) and 0.58x (WSL).

Correct results, out of 24 runs (8 jobs, 3 runs each):

| Setup | Full, Fedora | Full, WSL | Bare, Fedora | Bare, WSL |
|---|---:|---:|---:|---:|
| baseline | 23 | 19 | 19 | 23 |
| skill | 24 | 24 | 24 | 24 |
| mcp | 24 | 24 | – | – |

What went wrong without jzr:

- `xlsxjson`: the agent read the workbook's XML with the standard library and
  wrote dates as Excel serial numbers (`46083` for 2026-03-02). Once on
  Fedora, all three runs on the full WSL machine, once on the bare one.
- `batch` on Ubuntu: ImageMagick 6 there cannot read HEIC, so one photo of
  seven was left out, in two runs of three.
- Bare Fedora: five runs (`gif` three times, `videosize`, `batch`) ran out of
  their 10 minutes while pip downloaded imageio-ffmpeg or pillow-heif slowly.
  Later runs, WSL among them, share a pip cache that is filled before the
  first run, as on a machine with a fast connection.

The MCP server came out close to the skills: 0.96x on Fedora's full machine,
1.09x on WSL's. The model often skipped its tools for jobs it knew: it used them on
`tags`, `pdfsplit` and `xlsxjson` every time, on `gif`, `compress` and `batch`
in 0 to 3 runs of 3 depending on the machine, and on `videosize` and `rename`
never. Its tool list sits in every session, used or not.

## Limits

- One model, one agent. Codex, Cursor and other models were not measured.
- Three runs per job and setup: small differences, such as 0.95x against
  1.05x, are within the noise.
- The jobs were picked for jzr. On work that needs no media, PDF or data tool,
  jzr adds its session cost and nothing else.
- In `rename` no setup used jzr; the agent used `mv`. Since 0.5.0 the skills
  and the MCP server leave `jzr file rename` and other small jobs agents do
  with standard tools out (see [AI agents](ai-agents.md)), so these runs
  predate that change.
- Costs are at API prices. On a subscription the turns and seconds matter more
  than the dollars.

The harness and how to run it are in [bench/](../bench/README.md). The runs'
transcripts are not in the repository.
