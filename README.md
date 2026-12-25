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

**Gmail and other MCP servers.** Every server you add to your client works, with no option. What it answers is masked before the AI gets it. The server itself receives placeholders, until you allow it to get the names, companies, emails and phones **you type**, so that it can search for them:

```sh
zytto config                      # lists your servers and every setting
zytto config gmail typed          # "Find the last email from John Smith" now finds it
```

A name from a file or a web page is never passed on, and neither are passwords. Add the original server of the service to your client, [as here for Gmail](https://github.com/webinadvance/zytto/blob/main/GUIDE.md#mcp-servers). Connectors added on claude.ai stay off: they run at Anthropic, which would read your mail before it is masked.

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
| `--zytto-images` | Sends images and PDFs as they are, **unchecked**. Claude only |
| `--zytto-type` | Lets computer use type real values that are not secrets. Hyprland on Linux only |

| Command | What it does |
|---|---|
| `zytto config` | Shows every setting, and what each MCP server may receive |
| `zytto update` | Installs the newest version |
| `zytto scan ./documents` | Only picks what to hide, for every later session |
| `zytto forget` | Removes a saved choice |
| `zytto clear` | Deletes everything Zytto saved on your computer: key, choices, cache and logs |
| `zytto setup --documents` | Adds PDFs and images later |

More in the [guide](https://github.com/webinadvance/zytto/blob/main/GUIDE.md), including [pip and unattended installs](https://github.com/webinadvance/zytto/blob/main/GUIDE.md#install).

## How much it catches

<!-- results -->
Version 0.3.0b16, 2026-12-25, on invented people only. Repeat it yourself: `uv run --group bench python -m bench.report`

**Working sessions**: 336 requests of Claude Code and agy with prompts, CSV, logs, SQL, `.env`, diffs and mails. 2,015 private values:

| Kind | Values | Masked by itself | | Masked or asked | Got through |
|---|---|---|---|---|---|
| User names | 87 | `███████████████████░` | 98.8% | 98.8% | 1 |
| Companies | 145 | `███████████████████░` | 97.2% | 99.3% | 1 |
| Addresses | 163 | `███████████████████░` | 98.7% | 99.3% | 1 |
| Names | 685 | `███████████████████░` | 99.5% | 99.8% | 1 |
| Cards | 46 | `████████████████████` | 100% | 100% | 0 |
| Phones | 200 | `████████████████████` | 100% | 100% | 0 |
| Passwords and keys | 178 | `████████████████████` | 100% | 100% | 0 |
| Emails | 234 | `████████████████████` | 100% | 100% | 0 |
| Birth dates | 83 | `████████████████████` | 100% | 100% | 0 |
| Other ID numbers | 33 | `████████████████████` | 100% | 100% | 0 |
| VAT numbers | 48 | `████████████████████` | 100% | 100% | 0 |
| IBANs | 90 | `████████████████████` | 100% | 100% | 0 |
| Italian tax codes | 16 | `████████████████████` | 100% | 100% | 0 |
| IP addresses | 7 | `████████████████████` | 100% | 100% | 0 |
| **All** | **2,015** | `███████████████████░` | **99.5%** | **99.8%** | **4** |

**Documents written by others**: 300 from public test sets. This is the better guide to what your own documents would give, because the kinds of files above are ours and the detection was improved on them, with other people:

| Documents | Values | Masked by itself | | Masked or asked |
|---|---|---|---|---|
| Italian, finance | 430 | `█████████████████░░░` | 86.9% | 94.6% |
| English, finance | 409 | `██████████████████░░` | 92.6% | 97.5% |
| English, mixed | 382 | `███████████████████░` | 96.0% | 98.4% |
| **All** | 1,221 | `██████████████████░░` | **91.7%** | **96.8%** |

**Speed** (Linux x86_64, 4 threads, no GPU): a turn waits 378 ms more, 95% of them less than 702 ms. A new file of 10,000 characters takes 5.7 s, a request already seen 1.1 ms.

**False alarms**: 45 in 152 KB of ordinary source code. File paths are hidden on purpose and not counted.

| Version | Sessions, by itself | Sessions, got through | Public documents, by itself | False alarms in code |
|---|---|---|---|---|
| 0.3.0b16 | 99.5% | 4 of 2,015 | 91.7% | 45 |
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
