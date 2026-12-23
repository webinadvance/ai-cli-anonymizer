<div align="center">

# AI CLI Anonimizer

**Mask private data before it reaches your cloud coding assistant.**

Keep using Claude Code and agy (Antigravity CLI) as you do now. Just start them with `anon`.<br>
The AI works with placeholders. You see the real values.

[![Tests](https://github.com/webinadvance/ai-cli-anonimizer/actions/workflows/test.yml/badge.svg)](https://github.com/webinadvance/ai-cli-anonimizer/actions/workflows/test.yml)
[![Release](https://img.shields.io/github/v/release/webinadvance/ai-cli-anonimizer?include_prereleases&label=release)](https://github.com/webinadvance/ai-cli-anonimizer/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

[Quick start](#quick-start) · [Usage](#usage) · [How it works](#how-it-works) · [Guide](GUIDE.md)

<img src="assets/how-it-works.gif" width="820" alt="Cartoon: a developer uses Claude Code as usual. A robot on their computer replaces a name, phone and password with placeholders. The AI cloud sees only placeholders, and the reply comes back with the real name.">

</div>

## Nothing new to learn

| Instead of | Type |
|---|---|
| `claude` | `anon claude --anon` |
| `agy` | `anon agy --anon` |

Same interface, same commands, same login. You type real names and get real names back. Masking happens in between, and a window opens only when the tool is unsure about a value.

## See it run

<div align="center">

<img src="assets/demo.gif" width="820" alt="Terminal demo: a file with a name, phone, email, IBAN and password is reviewed locally. Claude answers with the real values, while the logged request holds only placeholders.">

<sub>Real session with invented data. Waiting time shortened.</sub>

</div>

## What the provider sees

| Your file | The request |
|---|---|
| `Anna Verdi` | `PERSON_5a276416` |
| `anna.verdi@example.com` | `EMAIL_3d0aba2b` |
| `IT60X0542811101000000123456` | `IBAN_78809f1b` |
| `Blue-Harbor-42` | `SECRET_5afe6711` |

- **Local detection.** Two models and a set of pattern rules run on your CPU.
- **Transparent.** Real values are put back in replies and file edits.
- **You decide.** A review window asks about uncertain values before anything is sent.
- **Inspectable.** `anon watch` shows the complete model requests.
- **Documents too.** Text is extracted locally from PDFs, scans and images, then masked.

## Quick start

Linux on x86_64 or aarch64, with [uv](https://docs.astral.sh/uv/getting-started/installation/) and a signed-in [Claude Code](https://code.claude.com/docs) or agy. The review window needs a graphical session and kitty, alacritty, foot or xterm. PDFs and images need Poppler and Tesseract. Setup tells you what is missing.

```sh
git clone https://github.com/webinadvance/ai-cli-anonimizer.git
cd ai-cli-anonimizer
./setup
```

Setup downloads about 1.9 GB of models, needs no sudo and offers to install the `anon` command. Without it, use `./anon`.

```sh
anon claude --anon
```

Without `--anon`, masking is automatic and no review window opens.

## Usage

| Command | What it does |
|---|---|
| `anon claude --anon` | Claude Code with masking and review |
| `anon agy --anon` | The same for Antigravity CLI (experimental) |
| `anon claude --anon-strict` | Also masks dates, places and partial names |
| `anon scan ./documents` | Choose what to hide before you start |
| `anon watch` | Show requests from sessions started with `--anon-log` |
| `anon forget` | Remove a saved choice |

Add your usual Claude Code or agy options at the end. A few features that would bypass the proxy are off, such as claude.ai connectors and cloud sessions. See the [guide](GUIDE.md#what-changes-in-a-session).

## How it works

1. Your CLI talks to a small proxy on your computer instead of the provider.
2. The proxy finds private values, asks you when unsure, and swaps them for placeholders.
3. A final check blocks the request if a known value is still in it.
4. The provider gets placeholders. The proxy puts the real values back in the reply.

## Know the limits

> [!WARNING]
> This is a beta. **Detection can miss data or mask too much.** Try invented examples first, and don't rely on it as your only protection.

- Only model requests that pass through the local proxy are checked.
- `--anon-log` saves requests and replies as plain text on your computer.
- Shell commands can receive real values that are not secrets. Read them before you approve.

More in the [privacy guide](GUIDE.md).

## Contributing

Bug reports and pull requests are welcome. Please use invented data only. See [CONTRIBUTING.md](CONTRIBUTING.md).

[MIT license](LICENSE)
