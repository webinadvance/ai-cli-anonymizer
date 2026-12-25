<div align="center">

<h1>
<picture>
<source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/webinadvance/zytto/main/assets/logo-dark.svg">
<img src="https://raw.githubusercontent.com/webinadvance/zytto/main/assets/logo.svg" width="300" alt="Zytto">
</picture>
</h1>

### Your AI doesn't need to know who John Smith is

Zytto masks private data on your computer before Claude Code, Antigravity CLI and Codex CLI send it.<br>
The AI works with placeholders. You see the real values.

[![PyPI](https://img.shields.io/pypi/v/zytto?style=flat-square&labelColor=1b2240&color=22a5c4&label=pypi)](https://pypi.org/project/zytto/)
[![Tests](https://img.shields.io/github/actions/workflow/status/webinadvance/zytto/test.yml?branch=main&style=flat-square&labelColor=1b2240&label=tests)](https://github.com/webinadvance/zytto/actions/workflows/test.yml)
[![Linux, macOS, Windows](https://img.shields.io/badge/runs_on-Linux_%7C_macOS_%7C_Windows-7b3fa8?style=flat-square&labelColor=1b2240)](https://github.com/webinadvance/zytto#install)
[![License: MIT](https://img.shields.io/badge/license-MIT-7b3fa8?style=flat-square&labelColor=1b2240)](https://github.com/webinadvance/zytto/blob/main/LICENSE)

<a href="https://github.com/webinadvance/zytto#install">Install</a> &nbsp;·&nbsp;
<a href="https://github.com/webinadvance/zytto#use">Use</a> &nbsp;·&nbsp;
<a href="https://github.com/webinadvance/zytto#how-it-works">How it works</a> &nbsp;·&nbsp;
<a href="https://github.com/webinadvance/zytto#images-and-pdfs-stay-on-your-computer">Images and PDFs</a> &nbsp;·&nbsp;
<a href="https://github.com/webinadvance/zytto#options">Options</a> &nbsp;·&nbsp;
<a href="https://github.com/webinadvance/zytto#how-much-it-catches">Results</a> &nbsp;·&nbsp;
<a href="https://github.com/webinadvance/zytto#limits">Limits</a> &nbsp;·&nbsp;
<a href="https://github.com/webinadvance/zytto/blob/main/GUIDE.md">Guide</a>

<img src="https://raw.githubusercontent.com/webinadvance/zytto/main/assets/how-it-works.gif" width="820" alt="Cartoon: a developer uses Claude Code as usual. A robot on their computer replaces a name, phone and password with placeholders. The AI cloud sees placeholders, and the reply comes back with the real name.">

<sub>Beta: it finds most private data, <a href="https://github.com/webinadvance/zytto#how-much-it-catches">not all of it</a>.</sub>

</div>

## Install

You need [Claude Code](https://code.claude.com/docs), [Antigravity CLI](https://antigravity.google/docs/cli/overview) or [Codex CLI](https://github.com/openai/codex), signed in, and about 3 GB of disk and memory. It runs on Linux (x86_64, aarch64), macOS 14 or newer on Apple silicon, and Windows (x64, ARM64).

**Linux and macOS**

```sh
curl -LsSf https://raw.githubusercontent.com/webinadvance/zytto/main/install.sh | sh
```

**Windows**

```powershell
powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/webinadvance/zytto/main/install.ps1 | iex"
```

This installs the `zytto` command and two AI models that find private data together. Both run **on your computer**:

| Model | Good at | Size |
|---|---|---|
| [Rizzo](https://huggingface.co/SoldaLabs/rizzo-pii-0.3B-onnx) | Italian data, names, phones, emails, documents | 0.6 GB |
| [GLiNER2](https://huggingface.co/fastino/gliner2-privacy-filter-PII-multi) | Names, companies, addresses, bank data, passwords | 1.2 GB |

It asks if you also want PDFs and images. Later, `zytto update` installs the newest version, or shows the commands for it on Windows and with pip.

## Use

Put `zytto` in front of the command you already use:

```sh
zytto claude                      # Claude Code
zytto agy                         # Antigravity CLI
zytto codex                       # Codex CLI (experimental)
```

That's it. If a value is doubtful, a window asks you first. The options of the client still work:

```sh
zytto claude --continue
zytto claude "Write a reminder to every customer in customers.csv who is 30 days late"
zytto agy -p "Why does the import of customers.csv fail?"
zytto codex exec "Sort customers.csv by city"
```

**Documents.** First pick what to hide in a folder, then start:

```sh
zytto claude --zytto-scan=./contracts "Compare the contracts and list the deadlines"
```

**Very private work.** Dates and places are masked too, and you approve each request before it leaves:

```sh
zytto claude --zytto-strict --zytto-preview "Summarize medical-report.pdf"
```

**Gmail, for advanced users.** Claude's own Gmail connector is off with Zytto, because it reads your mail on Anthropic's servers, before anything is masked. With a connector that runs on your computer, the AI can still search and read your mail, masked like everything else. Zytto doesn't include one, [here is what it needs](https://github.com/webinadvance/zytto/blob/main/GUIDE.md#optional-integrations):

```sh
zytto claude --zytto-gmail "Find the last email from John Smith and write a reply"
```

*Planned: the same for any MCP server, not only Gmail. [What works today](https://github.com/webinadvance/zytto/blob/main/GUIDE.md#optional-integrations).*

**See it with your own eyes.** Watch what really leaves your computer, in two terminals:

```sh
zytto watch
zytto claude --zytto-log
```

**Delete it all.** The key, your saved choices, the cache, the logs and temporary files left by a crash. It shows the list and asks first:

```sh
zytto clear                       # --yes doesn't ask
```

Close your sessions before. The models stay, and so does the history that the clients keep themselves, which can hold real values.

**Codex is new and experimental**: it needs Codex 0.160 or newer, and is tested with a ChatGPT account so far. Start with invented data, and [tell us](https://github.com/webinadvance/zytto/issues) what breaks.

All clients work as usual, except for [a few features](https://github.com/webinadvance/zytto/blob/main/GUIDE.md#what-changes-in-a-session) that would bypass the masking.

## How it works

<div align="center">

<img src="https://raw.githubusercontent.com/webinadvance/zytto/main/assets/infographic.png" width="820" alt="The way of a request, in nine steps. On your computer: 1. Claude Code or Antigravity CLI sends John Smith. 2. Zytto, a local proxy in Python and aiohttp on 127.0.0.1, catches it. 3. Tesseract OCR and Poppler turn images and PDFs into text. 4. Fixed rules, Rizzo 0.3B on ONNX Runtime and GLiNER2 on PyTorch look for private data. 5. In doubt, a window asks you. 6. John Smith becomes PERSON_5a276416, made with HMAC-SHA256 and a local key. 7. If a known private value is still in there, nothing is sent. Then: 8. The AI sees placeholders. 9. Back on your computer, you see John Smith again.">

</div>

### One real request

You ask why John Smith can't log in, and Claude Code reads `users.csv`. This is what it wanted to send (`-`) and what left the computer (`+`), run with invented data:

```diff
 {"model": "claude-opus-5-6", "messages": [
   {"role": "user",
-   "content": "Why can't John Smith log in?"},
+   "content": "Why can't PERSON_7e4ee2b2 log in?"},
   {"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_01", "name": "Read", "input": {"file_path": "users.csv"}}]},
   {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_01",
-   "content": "name,email,phone,password\nJohn Smith,john.smith@example.com,+1 415 555 0132,Blue-Harbor-42"}]}]}
+   "content": "name,email,phone,password\nPERSON_7e4ee2b2,EMAIL_dd7b9fe4,PHONE_5e253848,SECRET_dff878e5"}]}]}
```

The answer takes the same way back:

```diff
- PERSON_7e4ee2b2's account uses EMAIL_dd7b9fe4
+ John Smith's account uses john.smith@example.com
```

- **Placeholder** = kind + the first 8 hex digits of `HMAC-SHA256(key, value)`. The key is random, is made on your computer and stays there. The same value always gets the same placeholder, so the AI can still tell people apart and follow them through files.
- **Before anything leaves**, a second check reads the finished JSON again. The request is not sent if it still holds a value you chose to hide, a password or key of 8 or more characters that was found before, or something with a fixed form, such as an email, a phone number or an IBAN. It cannot catch everything: a name that only the models found, or a shorter password, would pass it.
- **Check it yourself**: `zytto claude --zytto-log` in one terminal, `zytto watch` in another.

## Images and PDFs stay on your computer

By default, the AI never gets the image, screenshot or PDF itself. Zytto reads it **on your computer** and sends only the masked text. If it can't be read, it is held back.

| | Without Zytto | With Zytto |
|---|---|---|
| What the AI gets | The whole file | Only its text, masked |
| Faces, signatures, photos | Visible | Never sent |
| Layout, colors, charts | Visible | Lost |

Does the AI need to see the picture, such as a design or a chart? `zytto claude --zytto-images` sends images and PDFs **as they are, unchecked**, for that session.

## Options

They work with `zytto claude`, `zytto agy` and `zytto codex`, before or after the options of the client.

| Option | What it does |
|---|---|
| `--no-review` | Masks automatically, without questions about doubtful values |
| `--zytto-strict` | Also masks dates, places and partial names |
| `--zytto-scan=FOLDER` | First checks the documents in a folder and lets you pick what to hide |
| `--zytto-preview` | Shows each request in its final form and waits for your approval |
| `--zytto-log` | Keeps a copy of what is sent, in plain text on your computer, for `zytto watch` |
| `--zytto-gmail` | Lets the AI read Gmail through a [connector on your computer](https://github.com/webinadvance/zytto/blob/main/GUIDE.md#optional-integrations), not included |
| `--zytto-images` | Sends images and PDFs as they are, **unchecked**. Claude only |
| `--zytto-type` | Lets computer use type real values that are not secrets. Hyprland on Linux only |

| Command | What it does |
|---|---|
| `zytto update` | Installs the newest version |
| `zytto scan ./documents` | Only picks what to hide, for every later session |
| `zytto forget` | Removes a saved choice |
| `zytto clear` | Deletes everything Zytto saved on your computer: key, choices, cache and logs |
| `zytto setup --documents` | Adds PDFs and images later |

More in the [guide](https://github.com/webinadvance/zytto/blob/main/GUIDE.md), including [pip and unattended installs](https://github.com/webinadvance/zytto/blob/main/GUIDE.md#install).

## How much it catches

<!-- results -->
Version 0.3.0b8, 2026-12-24, on invented people only. Repeat it yourself: `uv run --group bench python -m bench.report`

**Working sessions**: 336 requests of Claude Code and agy with prompts, CSV, logs, SQL, `.env`, diffs and mails. 2,113 private values:

| Kind | Values | Masked by itself | | Masked or asked | Got through |
|---|---|---|---|---|---|
| Companies | 139 | `███████████████████░` | 97.8% | 99.2% | 1 |
| Addresses | 159 | `███████████████████░` | 99.3% | 99.3% | 1 |
| Names | 735 | `███████████████████░` | 99.7% | 99.7% | 2 |
| Other ID numbers | 36 | `████████████████████` | 100% | 100% | 0 |
| Cards | 62 | `████████████████████` | 100% | 100% | 0 |
| Phones | 221 | `████████████████████` | 100% | 100% | 0 |
| Passwords and keys | 147 | `████████████████████` | 100% | 100% | 0 |
| Emails | 249 | `████████████████████` | 100% | 100% | 0 |
| User names | 99 | `████████████████████` | 100% | 100% | 0 |
| VAT numbers | 57 | `████████████████████` | 100% | 100% | 0 |
| IBANs | 102 | `████████████████████` | 100% | 100% | 0 |
| Italian tax codes | 15 | `████████████████████` | 100% | 100% | 0 |
| Birth dates | 89 | `████████████████████` | 100% | 100% | 0 |
| IP addresses | 3 | `████████████████████` | 100% | 100% | 0 |
| **All** | **2,113** | `███████████████████░` | **99.7%** | **99.8%** | **4** |

**Documents written by others**: 300 from public test sets. This is the better guide to what your own documents would give, because the kinds of files above are ours and the detection was improved on them, with other people:

| Documents | Values | Masked by itself | | Masked or asked |
|---|---|---|---|---|
| Italian, finance | 430 | `█████████████████░░░` | 86.7% | 94.6% |
| English, finance | 409 | `██████████████████░░` | 92.1% | 97.5% |
| English, mixed | 382 | `███████████████████░` | 96.0% | 98.6% |
| **All** | 1,221 | `██████████████████░░` | **91.4%** | **96.8%** |

**Speed** (Linux x86_64, 24 threads, no GPU): a turn waits 238 ms more, 95% of them less than 535 ms. A new file of 10,000 characters takes 4.1 s, a request already seen 1.1 ms.

**False alarms**: 43 in 152 KB of ordinary source code. File paths are hidden on purpose and not counted.

| Version | Sessions, by itself | Sessions, got through | Public documents, by itself | False alarms in code |
|---|---|---|---|---|
| 0.3.0b8 | 99.7% | 4 of 2,113 | 91.4% | 43 |
| 0.3.0b7 | 94.1% | 96 of 2,113 | 90.9% | 43 |

"Asked" counts what the review window offers to hide, so it needs your yes. [Every value that got through](https://github.com/webinadvance/zytto/blob/main/bench/published/leaks.md) is listed, and the [guide](https://github.com/webinadvance/zytto/blob/main/GUIDE.md#how-much-it-catches) says how this is counted.
<!-- /results -->

## Limits

> [!WARNING]
> This is a beta. **Detection can miss data or mask too much.** Try invented examples first, and don't rely on it as your only protection.

- Only model requests that pass through the local proxy are checked.
- Shell commands can receive real values that are not secrets. Read them before you approve.
- Names of repositories and what a text is about stay visible.
- Intel Macs are not supported.

[Contributing](https://github.com/webinadvance/zytto/blob/main/CONTRIBUTING.md) · [Report a security problem](https://github.com/webinadvance/zytto/blob/main/SECURITY.md) · [MIT license](https://github.com/webinadvance/zytto/blob/main/LICENSE) · Made by [Matteo Maggiolini](https://matteomaggiolini.com)
