# Usage and privacy guide

Local pseudonymization for Claude Code and agy on Linux, macOS and Windows. A local proxy replaces sensitive text with stable placeholders before forwarding supported model requests. It restores values in replies and selected local tool arguments.

**Beta.** The CLI still uses a remote model. Detection can miss data or mask too much. Only requests routed through the proxy are checked. Start with synthetic data, especially after updating a client.

## Install

Use Linux on x86_64 or aarch64, macOS 14 or newer on Apple silicon, or Windows on x64 or ARM64, with an authenticated Claude Code or agy CLI. The [README](README.md#install) has one install command for each system. It installs [uv](https://docs.astral.sh/uv/) if needed, then the program, then runs `zytto setup`.

Interactive review opens a window, so it needs a graphical session and does not work over SSH. Linux needs one of Kitty, Alacritty, foot or xterm, and less for the preview. macOS opens Terminal. Windows opens a console window. Inside WSL, follow the Linux steps.

To answer the question about PDFs and images in advance, add `--documents` or `--no-documents` (on Windows `-Documents` or `-NoDocuments`). Linux still asks before it installs a missing terminal or `less`:

```sh
curl -LsSf https://raw.githubusercontent.com/webinadvance/zytto/main/install.sh | sh -s -- --documents
```

```powershell
powershell -ExecutionPolicy Bypass -c "& ([scriptblock]::Create((irm https://raw.githubusercontent.com/webinadvance/zytto/main/install.ps1))) -Documents"
```

Or install it yourself, with uv or with pip and Python 3.12, then run `zytto setup`:

```sh
uv tool install zytto --python 3.12 --torch-backend cpu
pip install zytto --extra-index-url https://download.pytorch.org/whl/cpu
```

`zytto setup` asks whether to add PDFs and images, which installs Poppler and Tesseract with the package manager of your system. `--documents` and `--no-documents` answer in advance. It then downloads about 1.9 GB of models, OCR data and a pinned copy of fzf, and verifies their checksums. It can be repeated. Only the Linux package manager needs sudo. Detection runs on CPU, so `--torch-backend cpu` leaves out several GB of NVIDIA libraries on Linux. If `zytto` is not found, run `uv tool update-shell` and open a new terminal.

| Task | Command |
|---|---|
| Update | `zytto update`, or run the install command again. With pip and on Windows, `zytto update` shows the commands |
| Install the latest code instead | `uv tool install git+https://github.com/webinadvance/zytto`, needs Git |
| Uninstall | `uv tool uninstall zytto`, or `pip uninstall zytto` |
| Delete the models | Delete the folder `zytto/models` in the data folder |
| Delete saved choices and logs | Delete the folder `zytto/state` in the data folder |

The data folder is `~/.local/share` on Linux and macOS and `%LOCALAPPDATA%` on Windows. `XDG_DATA_HOME` overrides it.

Close running sessions before you update.

Zytto never updates itself. When you start a session it asks PyPI for the newest version number, at most once a day, and tells you in one line if there is one. The request holds nothing about you or your files, but like every download it shows PyPI your IP address. `ZYTTO_NO_UPDATE_CHECK=1` in the environment turns it off. On Windows a running program cannot be replaced, so `zytto update` shows the commands to run. Do not use `uv tool upgrade`: it can download several GB of NVIDIA libraries.

Up to 0.3.0b2 this program was called `ai-cli-anonymizer` and its command was `anon`. The install command removes the old version and keeps its models. Its saved choices are kept too, unless Zytto already has its own: the two are not merged. If you had registered the [Gmail adapter](#optional-integrations) for agy, register it again. Options that began with `--anon-` now begin with `--zytto-`.

## Try it

```sh
zytto claude
zytto agy
zytto claude --zytto-strict --zytto-preview
zytto scan ./documents
zytto forget
```

- The launcher always applies automatic masking. A window shows doubtful values before they are sent. Add `--no-review` to skip it. Space toggles a value, Alt-Space enters a space, Ctrl-Y adds typed text, Enter saves, and Esc cancels. Unticked values are remembered. Automatic rules still apply.
- `--zytto-strict` adds date, partial name and location masking with review. `--zytto-preview` opens the final JSON for each model request, including token counts. Press q to exit the pager, then type SEND to approve.
- `--zytto-scan=FOLDER` reviews files before starting. Use `zytto scan --all FOLDER` to revisit decisions. It reads `.txt`, `.md`, `.csv`, `.tsv`, `.json`, `.html`, `.xml`, `.yaml`, `.log`, `.eml`, `.docx`, `.odt`, PDFs and common images, up to 100 MB each and 100 pages for a PDF. Office files with pictures or embedded objects and emails with attachments cannot be checked this way, and `--zytto-scan` does not start a session while a file of these kinds cannot be read. Other kinds in the folder, such as `.xlsx`, are listed as not checked and do not stop the session, unless there is nothing else to check. It **skips hidden files and folders such as `.env` without a word**. Source code is not scanned in advance, only when the client reads it. OCR and text extraction can omit content.
- `zytto forget` removes one exact choice. `zytto forget --all` resets decisions. Both reset scan history. Restart active sessions to reload choices.
- Claude's `--zytto-images` sends unchecked originals. It cannot be combined with strict mode or desktop typing.

## What changes in a session

The interface, login, commands and most options stay the same. Features that would send data around the proxy are off:

- Claude: claude.ai connectors, Claude in Chrome, cloud and remote sessions, cloud reviews, remote agents (they run locally instead), background sessions, tools that upload files or start remote work, and `--settings`.
- agy: the shared server, the web hub, remote sessions and agents, and Remote Control. Direct web access, telemetry and updates are blocked through the standard proxy variables, which a program can ignore. Run `agy login` and `agy update` without `zytto`.
- agy works with a Google account or a [Gemini API key](https://antigravity.google/docs/cli/install). Google Cloud credentials (ADC) and custom gateways are refused.
- Both: starting another cloud assistant from inside the session. Claude blocks the common ones. agy is only told not to.

Titles of open windows are hidden when computer use or `hyprctl` lists them, because a title can be a private page. What a window shows is only checked like any other text.

The name of your repository stays visible, also when it holds the name of a client. To hide it, pick it in a review window or with `zytto scan`. Account names are masked in links to a profile, and where they match an email address seen in the session. Elsewhere they can stay visible: pick them in the same way.

Placeholders can still appear in Claude's visible thinking, in commands that would send data over the network, and in place of secrets in shell commands.

## Inspect requests

Run `zytto watch` in one terminal and `zytto claude --zytto-log` or `zytto agy --zytto-log` in another. The watcher shows complete logged model JSON, including repeated history. Green marks known placeholders, red marks secrets, purple marks examples or unknown tags and cyan marks attachment notices. Outgoing means attempted. HTTP status indicates a response. Headers, query strings, account bodies and traffic outside the proxy are excluded. Reply previews are partial.

Each session with `--zytto-log` first deletes the logs of earlier sessions that have ended. Copy a log elsewhere if you want to keep it. The newest session is replayed by default. Use `--history` for all that are still there. **`zytto watch --clear` deletes the logs of all sessions**, including active ones, and the short diagnostic logs, which are otherwise kept. The logs of 0.3.0b5 and older also stay until you do this. Request and reply logs are plaintext. Avoid logging sensitive sessions.

The proxy connects directly to the provider. HTTP proxy variables are ignored and custom gateways are refused.

During agy sessions the proxy variables block direct web access, so most MCP servers and commands that need the network fail. This is not a firewall: a program that ignores these variables can still connect. Servers started with npx or uvx can delay the first request by a minute.

While a review window or a PDF is open, its text is in a private temporary file. Linux keeps it in memory if `/dev/shm` exists. Otherwise, and on macOS and Windows, it is on disk until the window closes or the file is read.

On Windows the PowerShell tool is checked like Bash. If a command is too intricate to insert a value safely, the placeholder stays in it. If npm installed Claude Code, the launcher starts its claude.exe directly.

Shell commands receive real non-secret values unless they look like network use. Those get only user names, which paths need. That check knows common tools only, so read commands before you approve them.

State lives in `zytto/state` in the data folder. Models live beside it in `zytto/models`. The SQLite cache stores keyed hashes and span metadata. Saved choices are encrypted on write. Anyone with both `known.json` and the adjacent `key` can read them. Keep both when moving an installation.

## How much it catches

| Kind | Values | Rizzo | GLiNER2 | Rules | All | Asked |
|---|---|---|---|---|---|---|
| Names | 456 | 85% | 86% | 0% | 93% | 97% |
| Companies | 292 | 37% | 67% | 0% | 78% | 87% |
| Addresses | 202 | 87% | 92% | 1% | 97% | 97% |
| Phones and emails | 136 | 96% | 51% | 60% | 97% | 97% |
| Birth dates | 29 | 0% | 100% | 0% | 100% | 100% |
| Bank data | 68 | 87% | 99% | 22% | 99% | 100% |
| Documents | 29 | 90% | 69% | 3% | 90% | 97% |
| Passwords and keys | 31 | 3% | 71% | 52% | 87% | 87% |
| **Total** | 1243 | 71% | 79% | 9% | 91% | 94% |

Rizzo and GLiNER2 are the two models, each alone. "All" is everything together without questions. "Asked" adds the values that the review window offers to hide, as if you accepted all of them.

A value counts as caught only if every letter and digit of it is hidden. Dates, times, amounts, places on their own and internal customer numbers stay visible on purpose, so they do not count. An address counts up to its first comma, a name without its title. Templates such as `[Recipient Name]` and stand-ins such as John Doe are left out.

The documents are the first 100 with private data, after a fixed shuffle, from the test sets of [Gretel finance](https://huggingface.co/datasets/gretelai/synthetic_pii_finance_multilingual) (Italian and English) and [NVIDIA Nemotron-PII](https://huggingface.co/datasets/nvidia/Nemotron-PII). All of it is synthetic. A document that Zytto refuses to send counts as hidden. Your documents can give other results. `bench/public.py` measures any set of documents in the format described at its top. The exact selection used here is not published, so your numbers will differ a little.

## Optional integrations

- `--zytto-type` enables restoration of non-secret values for supported computer-use typing calls on Hyprland. A matching open window enables typing automatically without a separate confirmation.
- `--zytto-gmail` requires a separately installed, authorized Gmail MCP server. This repository includes no account configuration or Gmail credentials. Claude expects `~/.local/bin/gmail-readonly-mcp`. Read tools are allowed, send and trash request approval, and marking as read is denied. Gmail receives real search terms and message IDs. Tool results pass through masking.
- For agy, the optional adapter expects an installation at `~/.local/share/gmail-readonly-mcp` with its own Python environment and server.py exporting the four read tools listed in gmail_agy.py. Register it once. The server entry persists. It exposes no tools without the opt-in environment flag.

```sh
agy mcp add gmail-local -- "$HOME/.local/share/gmail-readonly-mcp/.venv/bin/python" -I "$(uv tool dir)/zytto/lib/python3.12/site-packages/zytto/gmail_agy.py"
```

## Develop and verify

A request goes through these parts, and all but the first two are the same for every client:

| Part | What it does |
|---|---|
| `zytto/adapters/` | One file for each client: how it starts, which addresses it may call, how it names its tools |
| `zytto/formats/` | One file for each message format: which fields hold text and how replies stream |
| `collect.py` | Gathers the texts of a request and masks them together |
| `engine.py` | Finds values with `rules.py` and the models in `detectors.py`, and swaps them for placeholders. `policy.py` says which findings to believe and what each tool may see |
| `check.py` | Looks at the finished request once more, without trusting any of the above |
| `proxy.py` | The only part that sends anything |
| `restore.py` | Puts the real values back into replies and tool calls |

`tests/test_connectors.py` runs the same cases through all clients and fails if they mask, ask or restore differently. [Contributing](CONTRIBUTING.md#add-a-client) explains how to add a client or a provider.

```sh
git clone https://github.com/webinadvance/zytto.git
cd zytto
uv sync --locked --python 3.12
uv run zytto setup --ocr-only          # enough for the unit tests
uv run python -m unittest discover
uv run zytto setup                     # the two models, for the benchmarks
uv run python -m bench.requests
uv run python -m bench.run --extended
uv run python -m bench.offline
```

The unit tests also need Poppler and Tesseract, which `zytto setup --documents` can install.

`bench.offline` runs the installed Claude Code (`claude`) or Antigravity CLI (`agy`, `agy-key`) against an invented provider on your computer, without an account or cost. Add `--review` to include the review windows. With `ZYTTO_TEST_WINDOW=1` the unit suite also opens the real review window and types into it, which needs sudo on Linux and macOS. CI runs the unit suite on all systems. The Models workflow runs the real models and `bench.offline` for releases and on request.

The request benchmark checks both adapters locally. It covers 27 original cases and 200 template variations. It checks full reconstruction and reports extra masking, including a known Italian nickname false positive. This is a regression suite, not an estimate of real-world accuracy. The unit tests in CI download only OCR data and fzf. The optional `bench.e2e` harness runs live Claude sessions and may incur costs.

## License and assets

The project code uses the [MIT license](LICENSE). Model files are downloaded separately. See [Rizzo ONNX](https://huggingface.co/SoldaLabs/rizzo-pii-0.3B-onnx), [GLiNER2 PII](https://huggingface.co/fastino/gliner2-privacy-filter-PII-multi), [Tesseract language data](https://github.com/tesseract-ocr/tessdata_best) and [orientation data](https://github.com/tesseract-ocr/tessdata) for upstream terms.
