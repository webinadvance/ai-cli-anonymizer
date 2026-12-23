<div align="center">

# AI CLI Anonimizer

**Use cloud coding assistants without showing them your private data.**

Names, contacts, bank details and passwords are masked on your computer.<br>
Claude works with placeholders. You see the real values.

[![Tests](https://github.com/webinadvance/ai-cli-anonimizer/actions/workflows/test.yml/badge.svg)](https://github.com/webinadvance/ai-cli-anonimizer/actions/workflows/test.yml)
[![Release](https://img.shields.io/github/v/release/webinadvance/ai-cli-anonimizer?include_prereleases&label=release)](https://github.com/webinadvance/ai-cli-anonimizer/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

[Quick start](#quick-start) · [Usage](#usage) · [How it works](#how-it-works) · [Guide](GUIDE.md)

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

- **Local detection.** Two small models and checksum rules run on your CPU.
- **Two-way.** Placeholders become real values again in replies and local file edits.
- **You decide.** A review window asks about uncertain values before anything is sent.
- **Inspectable.** `anon watch` shows the complete model requests.
- **Documents too.** Text is extracted locally from PDFs, scans and images, then masked.

## Quick start

Linux on x86_64 or aarch64, with [uv](https://docs.astral.sh/uv/getting-started/installation/) and a signed-in [Claude Code](https://code.claude.com/docs) or agy.

```sh
git clone https://github.com/webinadvance/ai-cli-anonimizer.git
cd ai-cli-anonimizer
./setup
```

Setup downloads about 1.9 GB of models, needs no sudo and offers to install the `anon` command. Without it, use `./anon`.

```sh
anon claude --anon
```

## Usage

| Command | What it does |
|---|---|
| `anon claude --anon` | Claude Code with masking and review |
| `anon agy --anon` | The same for Antigravity CLI (experimental) |
| `anon claude --anon-strict` | Also masks dates, places and partial names |
| `anon scan ./documents` | Choose what to hide before you start |
| `anon watch` | Show requests from sessions started with `--anon-log` |
| `anon forget` | Remove a saved choice |

Your usual Claude Code or agy options still work. See the [guide](GUIDE.md) for all options.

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
- Approved shell commands can receive real values that are not secrets.

More in the [privacy guide](GUIDE.md).

## Contributing

Bug reports and pull requests are welcome. Please use invented data only. See [CONTRIBUTING.md](CONTRIBUTING.md).

[MIT license](LICENSE)
