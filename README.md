<div align="center">

# Zytto

**Masks your private data before Claude Code and Antigravity CLI send it to the AI.**<br>
The AI works with placeholders. You see the real values.<br>
Beta: it finds most private data, [not all of it](https://github.com/webinadvance/zytto#how-much-it-catches).

[![PyPI](https://img.shields.io/pypi/v/zytto?label=PyPI&color=blue)](https://pypi.org/project/zytto/)
[![Tests](https://github.com/webinadvance/zytto/actions/workflows/test.yml/badge.svg)](https://github.com/webinadvance/zytto/actions/workflows/test.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/webinadvance/zytto/blob/main/LICENSE)

</div>

## Install

You need [Claude Code](https://code.claude.com/docs) or [Antigravity CLI](https://antigravity.google/docs/cli/overview), signed in, and about 3 GB of disk and memory. It runs on Linux (x86_64, aarch64), macOS 14 or newer on Apple silicon, and Windows (x64, ARM64).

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

```sh
zytto claude   # or: zytto agy
```

That's it. If a value is doubtful, a window asks you first. Both work as usual, except for [a few features](https://github.com/webinadvance/zytto/blob/main/GUIDE.md#what-changes-in-a-session) that would bypass the masking.

<div align="center">

<img src="https://raw.githubusercontent.com/webinadvance/zytto/main/assets/how-it-works.gif" width="820" alt="Cartoon: a developer uses Claude Code as usual. A robot on their computer replaces a name, phone and password with placeholders. The AI cloud sees placeholders, and the reply comes back with the real name.">

</div>

| Your file | What the AI sees |
|---|---|
| `John Smith` | `PERSON_5a276416` |
| `john.smith@example.com` | `EMAIL_3d0aba2b` |
| `Blue-Harbor-42` | `SECRET_5afe6711` |

## How it works

<div align="center">

<img src="https://raw.githubusercontent.com/webinadvance/zytto/main/assets/infographic.png" width="820" alt="The way of a request, in nine steps. On your computer: 1. Claude Code or Antigravity CLI sends John Smith. 2. Zytto, a local proxy in Python and aiohttp on 127.0.0.1, catches it. 3. Tesseract OCR and Poppler turn images and PDFs into text. 4. Fixed rules, Rizzo 0.3B on ONNX Runtime and GLiNER2 on PyTorch look for private data. 5. In doubt, a window asks you. 6. John Smith becomes PERSON_5a276416, made with HMAC-SHA256 and a local key. 7. If a known private value is still in there, nothing is sent. Then: 8. The AI sees placeholders. 9. Back on your computer, you see John Smith again.">

</div>

## Images and PDFs stay on your computer

By default, the AI never gets the image, screenshot or PDF itself. Zytto reads it **on your computer** and sends only the masked text. If it can't be read, it is held back.

| | Without Zytto | With Zytto |
|---|---|---|
| What the AI gets | The whole file | Only its text, masked |
| Faces, signatures, photos | Visible | Never sent |
| Layout, colors, charts | Visible | Lost |

Does the AI need to see the picture, such as a design or a chart? `zytto claude --zytto-images` sends images and PDFs **as they are, unchecked**, for that session.

## Options

| Command | What it does |
|---|---|
| `zytto claude --no-review` | Masks automatically, without questions about doubtful values |
| `zytto claude --zytto-strict` | Also masks dates, places and partial names |
| `zytto scan ./documents` | Choose what to hide before you start |
| `zytto setup --documents` | Add PDFs and images later |

More in the [guide](https://github.com/webinadvance/zytto/blob/main/GUIDE.md), including [pip and unattended installs](https://github.com/webinadvance/zytto/blob/main/GUIDE.md#install).

## How much it catches

Private values in 300 public test documents that were not written for this tool:

| Documents | Masked by itself | Masked or asked | Got through |
|---|---|---|---|
| Italian, finance | 83% | **90%** | 10% |
| English, mixed | 97% | **98%** | 2% |
| English, finance | 92% | **94%** | 6% |
| **All 1,243 values** | 91% | **94%** | 6% |

"Asked" counts what the review window offers to hide, one or two questions per document, so it needs your yes. The rest got through. How this is counted, and how to repeat it, is in the [guide](https://github.com/webinadvance/zytto/blob/main/GUIDE.md#how-much-it-catches).

## Limits

> [!WARNING]
> This is a beta. **Detection can miss data or mask too much.** Try invented examples first, and don't rely on it as your only protection.

- Only model requests that pass through the local proxy are checked.
- Shell commands can receive real values that are not secrets. Read them before you approve.
- Names of repositories and what a text is about stay visible.
- Intel Macs are not supported.

[Contributing](https://github.com/webinadvance/zytto/blob/main/CONTRIBUTING.md) · [Report a security problem](https://github.com/webinadvance/zytto/blob/main/SECURITY.md) · [MIT license](https://github.com/webinadvance/zytto/blob/main/LICENSE) · Made by [Matteo Maggiolini](https://matteomaggiolini.com)
