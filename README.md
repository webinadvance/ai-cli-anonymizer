<div align="center">

# AI CLI Anonymizer

**Use Claude Code and Antigravity CLI without sending your private data to the AI.**<br>
The AI works with placeholders. You see the real values.

[![PyPI](https://img.shields.io/pypi/v/ai-cli-anonymizer?label=PyPI)](https://pypi.org/project/ai-cli-anonymizer/)
[![Tests](https://github.com/webinadvance/ai-cli-anonymizer/actions/workflows/test.yml/badge.svg)](https://github.com/webinadvance/ai-cli-anonymizer/actions/workflows/test.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/webinadvance/ai-cli-anonymizer/blob/main/LICENSE)

</div>

## Install

You need [Claude Code](https://code.claude.com/docs) or [Antigravity CLI](https://antigravity.google/docs/cli/overview), signed in, and about 3 GB of disk and memory.

**Linux and macOS**

```sh
curl -LsSf https://raw.githubusercontent.com/webinadvance/ai-cli-anonymizer/main/install.sh | sh
```

**Windows**

```powershell
powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/webinadvance/ai-cli-anonymizer/main/install.ps1 | iex"
```

This installs the `anon` command and two AI models that find private data together. Both run **on your computer**:

| Model | Good at | Size |
|---|---|---|
| [Rizzo](https://huggingface.co/SoldaLabs/rizzo-pii-0.3B-onnx) | Italian data, names, phones, emails, documents | 0.6 GB |
| [GLiNER2](https://huggingface.co/fastino/gliner2-privacy-filter-PII-multi) | Names, companies, addresses, bank data, passwords | 1.2 GB |

It asks if you also want PDFs and images. Run it again to update.

## Use

```sh
anon claude   # or: anon agy
```

That's it. If a value is doubtful, a window asks you first. Both work as usual, except for [a few features](https://github.com/webinadvance/ai-cli-anonymizer/blob/main/GUIDE.md#what-changes-in-a-session) that would bypass the masking.

<div align="center">

<img src="https://raw.githubusercontent.com/webinadvance/ai-cli-anonymizer/main/assets/how-it-works.gif" width="820" alt="Cartoon: a developer uses Claude Code as usual. A robot on their computer replaces a name, phone and password with placeholders. The AI cloud sees only placeholders, and the reply comes back with the real name.">

</div>

| Your file | What the AI sees |
|---|---|
| `John Smith` | `PERSON_5a276416` |
| `john.smith@example.com` | `EMAIL_3d0aba2b` |
| `Blue-Harbor-42` | `SECRET_5afe6711` |

## Options

| Command | What it does |
|---|---|
| `anon claude --no-review` | Never asks, masks automatically |
| `anon claude --anon-strict` | Also masks dates, places and partial names |
| `anon scan ./documents` | Choose what to hide before you start |
| `anon setup --documents` | Add PDFs and images later |

More in the [guide](https://github.com/webinadvance/ai-cli-anonymizer/blob/main/GUIDE.md), including [pip and unattended installs](https://github.com/webinadvance/ai-cli-anonymizer/blob/main/GUIDE.md#install).

## How much it catches

Private values in 300 public test documents that were not written for this tool and not used to tune it:

| Documents | Masked by itself | Masked or asked | Got through |
|---|---|---|---|
| Italian, finance | 83% | **90%** | 10% |
| English, mixed | 97% | **98%** | 2% |
| English, finance | 92% | **94%** | 6% |
| **All 1,243 values** | 91% | **94%** | 6% |

"Asked" counts what the review window shows you, one or two questions per document. The rest got through. How this is counted, and how to repeat it, is in the [guide](https://github.com/webinadvance/ai-cli-anonymizer/blob/main/GUIDE.md#how-much-it-catches).

## Limits

> [!WARNING]
> This is a beta. **Detection can miss data or mask too much.** Try invented examples first, and don't rely on it as your only protection.

- Only model requests that pass through the local proxy are checked.
- Shell commands can receive real values that are not secrets. Read them before you approve.
- Intel Macs are not supported.

[Contributing](https://github.com/webinadvance/ai-cli-anonymizer/blob/main/CONTRIBUTING.md) · [MIT license](https://github.com/webinadvance/ai-cli-anonymizer/blob/main/LICENSE)
