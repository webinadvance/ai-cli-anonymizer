# Usage and privacy guide

Local pseudonymization for Claude Code and agy on Linux. A local proxy replaces sensitive text with stable placeholders before forwarding supported model requests. It restores values in replies and selected local tool arguments.

**Beta.** The CLI still uses a remote model. Detection can miss data or mask too much. Only requests routed through the proxy are checked. Start with synthetic data, especially after updating a client. agy support is experimental.

## Install

Use Linux on x86_64 or aarch64, [uv](https://docs.astral.sh/uv/), and an authenticated Claude Code or agy CLI. Install Poppler utilities and Tesseract for documents. Interactive review opens a window, so it needs a graphical session and one of Kitty, Alacritty, foot or xterm. Preview uses less.

```sh
uv tool install git+https://github.com/webinadvance/ai-cli-anonymizer
anon setup
```

`anon setup` lists missing programs, downloads about 1.9 GB of models, OCR data and a pinned copy of fzf, and verifies their checksums. It needs no sudo and can be repeated. Detection runs on CPU. If `anon` is not found, run `uv tool update-shell` and open a new terminal.

| Task | Command |
|---|---|
| Update | `uv tool upgrade ai-cli-anonymizer`, then `anon setup` |
| Uninstall | `uv tool uninstall ai-cli-anonymizer` |
| Delete the models | `rm -r ~/.local/share/ai-cli-anonymizer` |
| Delete saved choices and logs | `rm -r ~/.local/share/cli-anonymizer` |

Close running sessions before you update.

## Try it

```sh
anon claude
anon agy
anon claude --anon-strict --anon-preview
anon scan ./documents
anon forget
```

- The launcher always applies automatic masking. A window shows doubtful values before they are sent. Add `--no-review` to skip it. Space toggles a value, Alt-Space enters a space, Ctrl-Y adds typed text, Enter saves, and Esc cancels. Unticked values are remembered. Automatic rules still apply.
- `--anon-strict` adds date, partial name and location masking with review. `--anon-preview` opens the final JSON for each model request, including token counts. Press q to exit the pager, then type SEND to approve.
- `--anon-scan=FOLDER` reviews files before starting. Use `anon scan --all FOLDER` to revisit decisions. The scanner handles text, simple Office documents, text email, images and PDFs. Check skipped files separately. OCR and text extraction can omit content.
- `anon forget` removes one exact choice. `anon forget --all` resets decisions. Both reset scan history. Restart active sessions to reload choices.
- Claude's `--anon-images` sends unchecked originals. It cannot be combined with strict mode or desktop typing.

## What changes in a session

The interface, login, commands and most options stay the same. Features that would send data around the proxy are off:

- Claude: claude.ai connectors, Claude in Chrome, cloud and remote sessions, tools that upload files or start remote work, and `--settings`.
- agy: the shared server, remote sessions and direct network access.
- Both: starting another cloud assistant from inside the session. Claude blocks the common ones. agy is only told not to.

Placeholders can still appear in Claude's visible thinking, in commands that would send data over the network, and in place of secrets in shell commands.

## Inspect requests

Run `anon watch` in one terminal and `anon claude --anon-log` or `anon agy --anon-log` in another. The watcher shows complete logged model JSON, including repeated history. Green marks known placeholders, red marks secrets, purple marks examples or unknown tags and cyan marks attachment notices. Outgoing means attempted. HTTP status indicates a response. Headers, query strings, account bodies and traffic outside the proxy are excluded. Reply previews are partial.

The newest session is replayed by default. Use `--history` for all sessions. **Watch --clear deletes logs across sessions**, including active ones. Request and reply logs are plaintext. Avoid logging sensitive sessions.

The proxy connects directly to the provider. HTTP proxy variables are ignored and custom gateways are refused.

During agy sessions direct web access is blocked, so MCP servers and commands that need the network fail. Servers started with npx or uvx can delay the first request by a minute.

Shell commands receive real non-secret values unless they look like network use. That check knows common tools only, so read commands before you approve them.

State lives in `$XDG_DATA_HOME/cli-anonymizer` or `~/.local/share/cli-anonymizer`. Models live beside it in `ai-cli-anonymizer/models`. The SQLite cache stores keyed hashes and span metadata. Saved choices are encrypted on write. Anyone with both `known.json` and the adjacent `key` can read them. Keep both when moving an installation.

## Optional integrations

- `--anon-type` enables restoration of non-secret values for supported computer-use typing calls on Hyprland. A matching open window enables typing automatically without a separate confirmation.
- `--anon-gmail` requires a separately installed, authorized Gmail MCP server. This repository includes no account configuration or Gmail credentials. Claude expects `~/.local/bin/gmail-readonly-mcp`. Read tools are allowed, send and trash request approval, and marking as read is denied. Gmail receives real search terms and message IDs. Tool results pass through masking.
- For agy, the optional adapter expects an installation at `~/.local/share/gmail-readonly-mcp` with its own Python environment and server.py exporting the four read tools listed in gmail_agy.py. Register it once. The server entry persists. It exposes no tools without the opt-in environment flag.

```sh
agy mcp add gmail-local -- "$HOME/.local/share/gmail-readonly-mcp/.venv/bin/python" -I "$(uv tool dir)/ai-cli-anonymizer/lib/python3.12/site-packages/anonymizer/gmail_agy.py"
```

## Develop and verify

```sh
git clone https://github.com/webinadvance/ai-cli-anonymizer.git
cd ai-cli-anonymizer
uv sync --locked --python 3.12
.venv/bin/anon setup
.venv/bin/python -m unittest discover
.venv/bin/python -m bench.requests
.venv/bin/python -m bench.run --extended
```

The request benchmark checks both adapters locally. It covers 27 original cases and 200 template variations. It checks full reconstruction and reports extra masking, including a known Italian nickname false positive. This is a regression suite, not an estimate of real-world accuracy. CI downloads OCR data only. The optional `bench.e2e` harness runs live Claude sessions and may incur costs.

## License and assets

The project code uses the [MIT license](LICENSE). Model files are downloaded separately. See [Rizzo ONNX](https://huggingface.co/SoldaLabs/rizzo-pii-0.3B-onnx), [GLiNER2 PII](https://huggingface.co/fastino/gliner2-privacy-filter-PII-multi), [Tesseract language data](https://github.com/tesseract-ocr/tessdata_best) and [orientation data](https://github.com/tesseract-ocr/tessdata) for upstream terms.
