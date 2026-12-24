<div align="center">

# AI CLI Anonymizer

**Mask private data before it reaches Claude Code or agy (Antigravity CLI).**<br>
The AI works with placeholders. You see the real values.

[![PyPI](https://img.shields.io/pypi/v/ai-cli-anonymizer?label=PyPI)](https://pypi.org/project/ai-cli-anonymizer/)
[![Tests](https://github.com/webinadvance/ai-cli-anonymizer/actions/workflows/test.yml/badge.svg)](https://github.com/webinadvance/ai-cli-anonymizer/actions/workflows/test.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/webinadvance/ai-cli-anonymizer/blob/main/LICENSE)

</div>

## Install

With [uv](https://docs.astral.sh/uv/getting-started/installation/) on Linux, macOS or Windows:

```sh
uv tool install ai-cli-anonymizer --python 3.12 --torch-backend cpu
anon setup     # once, downloads about 1.9 GB of models
anon claude
```

That's it. Use Claude Code as always, with the same login and commands.

<div align="center">

<img src="https://raw.githubusercontent.com/webinadvance/ai-cli-anonymizer/main/assets/how-it-works.gif" width="820" alt="Cartoon: a developer uses Claude Code as usual. A robot on their computer replaces a name, phone and password with placeholders. The AI cloud sees only placeholders, and the reply comes back with the real name.">

</div>

For PDFs and images, also install Poppler and Tesseract:

| System | Command |
|---|---|
| Linux (Debian, Ubuntu) | `sudo apt install poppler-utils tesseract-ocr` |
| macOS (Apple silicon only) | `brew install poppler tesseract` |
| Windows (x64, ARM) | `winget install oschwartz10612.Poppler`<br>`winget install tesseract-ocr.tesseract` |

To update, add `--upgrade` to the install command, then run `anon setup`.

## What the AI sees

| Your file | The request |
|---|---|
| `Anna Verdi` | `PERSON_5a276416` |
| `anna.verdi@example.com` | `EMAIL_3d0aba2b` |
| `Blue-Harbor-42` | `SECRET_5afe6711` |

Detection runs on your computer. If a value is doubtful, a window asks you before anything is sent.

## Commands

| Command | What it does |
|---|---|
| `anon claude` | Claude Code with masking |
| `anon agy` | Antigravity CLI (experimental, tried on Linux only) |
| `anon claude --no-review` | Never asks, masks automatically |
| `anon claude --anon-strict` | Also masks dates, places and partial names |
| `anon scan ./documents` | Choose what to hide before you start |

More in the [guide](https://github.com/webinadvance/ai-cli-anonymizer/blob/main/GUIDE.md).

## Limits

> [!WARNING]
> This is a beta. **Detection can miss data or mask too much.** Try invented examples first, and don't rely on it as your only protection.

- Only model requests that pass through the local proxy are checked.
- Shell commands can receive real values that are not secrets. Read them before you approve.
- `--anon-log` saves requests as plain text on your computer.

[Contributing](https://github.com/webinadvance/ai-cli-anonymizer/blob/main/CONTRIBUTING.md) · [MIT license](https://github.com/webinadvance/ai-cli-anonymizer/blob/main/LICENSE)
