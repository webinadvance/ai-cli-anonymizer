# Usage and privacy guide

Local pseudonymization for Claude Code, agy and Codex on Linux, macOS and Windows. A local proxy replaces sensitive text with stable placeholders before forwarding supported model requests. It restores values in replies and selected local tool arguments.

**Beta.** The CLI still uses a remote model. Detection can miss data or mask too much. Only requests routed through the proxy are checked. Start with synthetic data, especially after updating a client.

## Install

Use Linux on x86_64 or aarch64, macOS 14 or newer on Apple silicon, or Windows on x64 or ARM64, with an authenticated Claude Code, agy or Codex CLI. The [README](README.md#install) has one install command for each system. It installs [uv](https://docs.astral.sh/uv/) if needed, then the program, then runs `zytto setup`.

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
| Delete the key, saved choices, cache and logs | `zytto clear` |

The data folder is `~/.local/share` on Linux and macOS and `%LOCALAPPDATA%` on Windows. `XDG_DATA_HOME` overrides it.

Close running sessions before you update.

Zytto never updates itself. When you start a session it asks PyPI for the newest version number, at most once a day, and tells you in one line if there is one. The request holds nothing about you or your files, but like every download it shows PyPI your IP address. `ZYTTO_NO_UPDATE_CHECK=1` in the environment turns it off. On Windows a running program cannot be replaced, so `zytto update` shows the commands to run. Do not use `uv tool upgrade`: it can download several GB of NVIDIA libraries.

Up to 0.3.0b2 this program was called `ai-cli-anonymizer` and its command was `anon`. The install command removes the old version and keeps its models. Its saved choices are kept too, unless Zytto already has its own: the two are not merged. If you had registered the [Gmail adapter](#optional-integrations) for agy, register it again. Options that began with `--anon-` now begin with `--zytto-`.

## Try it

```sh
zytto claude
zytto agy
zytto codex
zytto claude --zytto-strict --zytto-preview
zytto scan ./documents
zytto forget
```

- The launcher always applies automatic masking. A window shows doubtful values before they are sent. Add `--no-review` to skip it. Space toggles a value, Alt-Space enters a space, Ctrl-Y adds typed text, Enter saves, and Esc cancels. Unticked values are remembered. Automatic rules still apply.
- `--zytto-strict` adds date, partial name and location masking with review. `--zytto-preview` opens the final JSON for each model request, including token counts. Press q to exit the pager, then type SEND to approve.
- `--zytto-scan=FOLDER` reviews files before starting. Use `zytto scan --all FOLDER` to revisit decisions. It reads `.txt`, `.md`, `.csv`, `.tsv`, `.json`, `.html`, `.xml`, `.yaml`, `.log`, `.eml`, `.docx`, `.odt`, PDFs and common images, up to 100 MB each and 100 pages for a PDF. Office files with pictures or embedded objects and emails with attachments cannot be checked this way, and `--zytto-scan` does not start a session while a file of these kinds cannot be read. Other kinds in the folder, such as `.xlsx`, are listed as not checked and do not stop the session, unless there is nothing else to check. It **skips hidden files and folders such as `.env` without a word**. Source code is not scanned in advance, only when the client reads it. OCR and text extraction can omit content.
- `zytto forget` removes one exact choice. `zytto forget --all` resets decisions. Both reset scan history. Restart active sessions to reload choices.
- `zytto clear` deletes everything Zytto has saved: the key of the placeholders, saved choices, scan history, the detection cache, all logs and temporary files left by a crash. It lists them and asks first, `--yes` skips the question. It refuses while a session or scan of this version is running, so close sessions of older versions yourself. If a session with another data folder is running, the temporary files stay. The models stay. The next session makes a new key, so the same value gets another placeholder, and a placeholder left in a file can no longer be matched to its value. It cannot be undone. It does not touch the history that the clients keep themselves, which can hold real values, or backups.
- Claude's `--zytto-images` sends unchecked originals. It cannot be combined with strict mode or desktop typing.

## What changes in a session

The interface, login, commands and most options stay the same. Features that would send data around the proxy are off:

- Claude: claude.ai connectors, Claude in Chrome, cloud and remote sessions, cloud reviews, remote agents (they run locally instead), background sessions, tools that upload files or start remote work, and `--settings`.
- agy: the shared server, the web hub, remote sessions and agents, and Remote Control. Direct web access, telemetry and updates are blocked through the standard proxy variables, which a program can ignore. Run `agy login` and `agy update` without `zytto`.
- agy works with a Google account or a [Gemini API key](https://antigravity.google/docs/cli/install). Google Cloud credentials (ADC) and custom gateways are refused.
- Codex (experimental): apps, plugins, web search, image generation, Codex Cloud, remote sessions, the shared background server, telemetry, feedback, `--oss` and `--profile`. `notify` and hooks are off too, because these programs would get the real text and the key of the local proxy. MCP servers on your computer work. Settings that choose the provider, and `shell_environment_policy`, cannot be changed with `-c`. Run `codex login`, `codex mcp` and `codex update` without `zytto`.
- Codex 0.160 or newer works with a ChatGPT account or an OpenAI API key. Custom gateways are refused. Its newest models normally write one program for all their tools. Zytto asks for ordinary tools instead, because in such a program it could not tell which value goes where. If a model sends one anyway, it gets no real values.
- All: starting another cloud assistant from inside the session. Claude blocks the common ones. agy and Codex are only told not to.

Titles of open windows are hidden when computer use or `hyprctl` lists them, because a title can be a private page. What a window shows is only checked like any other text.

The name of your repository stays visible, also when it holds the name of a client. To hide it, pick it in a review window or with `zytto scan`. Account names are masked in links to a profile, and where they match an email address seen in the session. Elsewhere they can stay visible: pick them in the same way.

Placeholders can still appear in Claude's visible thinking, in commands that would send data over the network, and in place of secrets in shell commands.

## Inspect requests

Run `zytto watch` in one terminal and `zytto claude --zytto-log` or `zytto agy --zytto-log` (or `codex`) in another. The watcher shows complete logged model JSON, including repeated history. Green marks known placeholders, red marks secrets, purple marks examples or unknown tags and cyan marks attachment notices. Outgoing means attempted. HTTP status indicates a response. Headers, query strings, account bodies and traffic outside the proxy are excluded. Reply previews are partial.

Each session with `--zytto-log` first deletes the logs of earlier sessions that have ended. Copy a log elsewhere if you want to keep it. The newest session is replayed by default. Use `--history` for all that are still there. **`zytto watch --clear` deletes the logs of all sessions**, including active ones, and the short diagnostic logs, which are otherwise kept. The logs of 0.3.0b5 and older also stay until you do this. Request and reply logs are plaintext. Avoid logging sensitive sessions.

The proxy connects directly to the provider. HTTP proxy variables are ignored and custom gateways are refused.

During agy sessions the proxy variables block direct web access, so most MCP servers and commands that need the network fail. This is not a firewall: a program that ignores these variables can still connect. Servers started with npx or uvx can delay the first request by a minute. In Codex sessions only Codex itself is cut off like this, with the MCP servers it reaches over the network. Its commands keep your network, but one that uses the network gets no real values.

Codex starts with long instructions. Checking them can take up to half a minute in the first session. After that they come from the cache.

While a review window or a PDF is open, its text is in a private temporary file. Linux keeps it in memory if `/dev/shm` exists. Otherwise, and on macOS and Windows, it is on disk until the window closes or the file is read.

On Windows the PowerShell tool is checked like Bash. If a command is too intricate to insert a value safely, the placeholder stays in it. If npm installed Claude Code or Codex, the launcher starts its claude.exe or codex.exe directly.

Shell commands receive real non-secret values unless they look like network use. Those get only user names, which paths need. That check knows common tools only, so read commands before you approve them.

State lives in `zytto/state` in the data folder. Models live beside it in `zytto/models`. The SQLite cache stores keyed hashes and span metadata. Saved choices are encrypted on write. Anyone with both `known.json` and the adjacent `key` can read them. Keep both when moving an installation.

## How much it catches

The results are on the [front page](README.md#how-much-it-catches), and `bench/published` holds them for every version, with a list of what got through. These are the details.

<!-- results -->
Public documents, by kind and by part:

| Kind | Values | Rizzo | GLiNER2 | Rules | All | Asked |
|---|---|---|---|---|---|---|
| Names | 438 | 83.3% | 84.9% | 8.9% | 92.9% | 95.8% |
| Companies | 311 | 38.9% | 71.3% | 12.5% | 82.6% | 96.1% |
| Addresses | 186 | 87.6% | 90.8% | 1.0% | 96.2% | 98.3% |
| Phones and emails | 141 | 99.2% | 39.0% | 78.0% | 100% | 100% |
| Birth dates | 35 | 0.0% | 100% | 0.0% | 100% | 100% |
| Bank data | 40 | 75.0% | 95.0% | 22.5% | 97.5% | 100% |
| User names | 18 | 50.0% | 61.1% | 27.7% | 72.2% | 94.4% |
| Documents | 24 | 75.0% | 66.6% | 37.5% | 83.3% | 87.5% |
| Passwords and keys | 28 | 3.5% | 71.4% | 50.0% | 92.8% | 96.4% |
| **Total** | 1221 | 69.3% | 76.8% | 18.5% | 91.4% | 96.8% |

Working sessions, by what was sent, the worst first:

| Sent | Values | By itself | Asked | Got through |
|---|---|---|---|---|
| `file_list` | 80 | 97.5% | 97.5% | 2 |
| `invoice` | 63 | 96.8% | 98.4% | 1 |
| `chat_it` | 218 | 99.5% | 99.5% | 1 |
| `ticket` | 66 | 98.4% | 100% | 0 |
| `yaml_config` | 48 | 100% | 100% | 0 |
| `chat_en` | 200 | 100% | 100% | 0 |
| `html_page` | 45 | 100% | 100% | 0 |
| `meeting_notes` | 80 | 100% | 100% | 0 |
| `json_api` | 63 | 100% | 100% | 0 |
| `escaped_json` | 72 | 100% | 100% | 0 |
| `git_diff` | 72 | 100% | 100% | 0 |
| `csv_file` | 392 | 100% | 100% | 0 |
| `medical` | 60 | 100% | 100% | 0 |
| `psql_table` | 56 | 100% | 100% | 0 |
| `code_fixture` | 64 | 100% | 100% | 0 |
| `mail_thread` | 112 | 100% | 100% | 0 |
| `whatsapp` | 40 | 100% | 100% | 0 |
| `traceback` | 45 | 100% | 100% | 0 |
| `env_file` | 70 | 100% | 100% | 0 |
| `sql_dump` | 180 | 100% | 100% | 0 |
| `grep_output` | 66 | 100% | 100% | 0 |
| `app_log` | 21 | 100% | 100% | 0 |
<!-- /results -->

Rizzo and GLiNER2 are the two models, each alone. "All" is everything together without questions. "Asked" adds the values that the review window offers to hide, as if you accepted all of them.

A value counts as caught only if every letter and digit of it is hidden. Dates, times, amounts, places on their own and internal customer numbers stay visible on purpose, so they do not count. An address counts up to its first comma, a name without its title. Templates such as `[Recipient Name]` and stand-ins such as John Doe are left out.

**Sessions** are whole conversations that `bench/sessions.py` invents: 20 kinds of files and command output, and prompts typed in a hurry, about people from six countries. They are closer to daily work, but the same people wrote them and the tool, so the numbers are higher.

**Public documents** were not written for this tool: 100 with private data, picked by a fixed shuffle, from each test set of [Gretel finance](https://huggingface.co/datasets/gretelai/synthetic_pii_finance_multilingual) (Italian and English) and [NVIDIA Nemotron-PII](https://huggingface.co/datasets/nvidia/Nemotron-PII). All of it is synthetic. Some of what counts as missed there is a role such as "Il Licenziante".

A request that Zytto refuses to send is left out of the sessions and counts as hidden in the public documents. Your documents can give other results.

To repeat everything (about 10 minutes, 160 MB to download the first time):

```sh
uv sync --locked --python 3.12 --group bench
uv run zytto setup
uv run --group bench python -m bench.report --print
```

Without `--print` it writes the results into the README, this guide and `bench/published`. Do that before a push that changes what is masked. The same version gives the same numbers, except for speed. When you improve the detection, look at other people and documents than the published ones: `uv run --group bench python -m bench.sessions --seed 1 --json leaks.json`.

## Optional integrations

- `--zytto-type` enables restoration of non-secret values for supported computer-use typing calls on Hyprland. A matching open window enables typing automatically without a separate confirmation.
- `--zytto-gmail` lets the AI use Gmail through a connector on your computer: a small program (an MCP server) that signs in to your Gmail with your permission. Zytto doesn't include one, and there is no ready-made package to install yet. A connector works with Claude if it
  - starts as `~/.local/bin/gmail-readonly-mcp` (`gmail-readonly-mcp.exe` on Windows), without arguments, and speaks MCP over standard input and output
  - names its tools `gmail_list_labels`, `gmail_search_messages`, `gmail_get_message` and `gmail_get_thread`. These run without asking. If it also has `gmail_send_message` and `gmail_trash_messages`, Claude asks you each time. `gmail_mark_read` is always refused

  Other programs called `gmail-readonly-mcp` exist and may name their tools differently. What the connector returns is masked before the AI gets it. Gmail itself receives the real search terms and message IDs.
- **Other MCP servers** that you set up in Claude Code already work without an option, and what they return is masked. But a server gets back only the real values that it returned itself. If you ask for John Smith, its search receives the placeholder and finds nothing. Planned: let you choose what each server may receive, so that any connector works like Gmail does here.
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

`bench.offline` runs the installed Claude Code (`claude`), Antigravity CLI (`agy`, `agy-key`) or Codex CLI (`codex`, `codex-key`) against an invented provider on your computer, without an account or cost. Add `--review` to include the review windows. With `ZYTTO_TEST_WINDOW=1` the unit suite also opens the real review window and types into it, which needs sudo on Linux and macOS. CI runs the unit suite on all systems. The Models workflow runs the real models, `bench.offline` and `bench.report` for releases and on request.

Every push to `main` that passes the tests on Linux becomes a release on GitHub and PyPI, so `zytto update` finds it. Pull requests are tested on macOS and Windows too. For a push, start that yourself with `gh workflow run test.yml`. `.github/next_version.py` counts the number up from the last tag. To begin another series, such as 0.4, write its first version in `pyproject.toml`.

The request benchmark checks both adapters locally. It covers 27 original cases and 200 template variations. It checks full reconstruction and reports extra masking, including a known Italian nickname false positive. This is a regression suite, not an estimate of real-world accuracy. The unit tests in CI download only OCR data and fzf. The optional `bench.e2e` harness runs live Claude sessions and may incur costs.

## License and assets

The project code uses the [MIT license](LICENSE). Model files are downloaded separately. See [Rizzo ONNX](https://huggingface.co/SoldaLabs/rizzo-pii-0.3B-onnx), [GLiNER2 PII](https://huggingface.co/fastino/gliner2-privacy-filter-PII-multi), [Tesseract language data](https://github.com/tesseract-ocr/tessdata_best) and [orientation data](https://github.com/tesseract-ocr/tessdata) for upstream terms.
