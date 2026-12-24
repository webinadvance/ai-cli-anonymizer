<div align="center">

# AI CLI Anonymizer

**Use Claude Code without sending your private data to the AI.**<br>
The AI works with placeholders. You see the real values.

[![PyPI](https://img.shields.io/pypi/v/ai-cli-anonymizer?label=PyPI)](https://pypi.org/project/ai-cli-anonymizer/)
[![Tests](https://github.com/webinadvance/ai-cli-anonymizer/actions/workflows/test.yml/badge.svg)](https://github.com/webinadvance/ai-cli-anonymizer/actions/workflows/test.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/webinadvance/ai-cli-anonymizer/blob/main/LICENSE)

</div>

## Install

You need [Claude Code](https://code.claude.com/docs), signed in, and about 3 GB of disk and memory.

**Linux and macOS**

```sh
curl -LsSf https://raw.githubusercontent.com/webinadvance/ai-cli-anonymizer/main/install.sh | sh
```

**Windows**

```powershell
powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/webinadvance/ai-cli-anonymizer/main/install.ps1 | iex"
```

It asks if you also want PDFs and images. Run it again to update.

## Use

```sh
anon claude
```

That's it. If a value is doubtful, a window asks you first. Claude Code works as usual, except for [a few features](https://github.com/webinadvance/ai-cli-anonymizer/blob/main/GUIDE.md#what-changes-in-a-session) that would bypass the masking.

<div align="center">

<img src="https://raw.githubusercontent.com/webinadvance/ai-cli-anonymizer/main/assets/how-it-works.gif" width="820" alt="Cartoon: a developer uses Claude Code as usual. A robot on their computer replaces a name, phone and password with placeholders. The AI cloud sees only placeholders, and the reply comes back with the real name.">

</div>

| Your file | What the AI sees |
|---|---|
| `Anna Verdi` | `PERSON_5a276416` |
| `anna.verdi@example.com` | `EMAIL_3d0aba2b` |
| `Blue-Harbor-42` | `SECRET_5afe6711` |

## Options

| Command | What it does |
|---|---|
| `anon claude --no-review` | Never asks, masks automatically |
| `anon claude --anon-strict` | Also masks dates, places and partial names |
| `anon scan ./documents` | Choose what to hide before you start |
| `anon setup --documents` | Add PDFs and images later |
| `anon agy` | Antigravity CLI (experimental, tried on Linux only) |

More in the [guide](https://github.com/webinadvance/ai-cli-anonymizer/blob/main/GUIDE.md), including [pip and unattended installs](https://github.com/webinadvance/ai-cli-anonymizer/blob/main/GUIDE.md#install).

## Limits

> [!WARNING]
> This is a beta. **Detection can miss data or mask too much.** Try invented examples first, and don't rely on it as your only protection.

- Only model requests that pass through the local proxy are checked.
- Shell commands can receive real values that are not secrets. Read them before you approve.
- Intel Macs are not supported.

[Contributing](https://github.com/webinadvance/ai-cli-anonymizer/blob/main/CONTRIBUTING.md) · [MIT license](https://github.com/webinadvance/ai-cli-anonymizer/blob/main/LICENSE)
