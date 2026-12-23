# ai-cli-anonimizer

Mask sensitive text locally before sending requests to Claude Code or agy (experimental). Detection can miss data. Try synthetic examples first.

### Install on Linux

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and a signed-in CLI. Setup downloads about 1.9 GB of models and offers to install the `anon` command.

```sh
git clone https://github.com/webinadvance/ai-cli-anonimizer.git
cd ai-cli-anonimizer
./setup
```

### Run

```sh
anon claude --anon     # Review uncertain matches
anon agy --anon        # Or use agy
```

### Watch outgoing requests

```sh
anon watch                      # Terminal 1
anon claude --anon --anon-log   # Terminal 2
```

Watch highlights placeholders in the full model JSON. **Logging saves plaintext locally.** Use `./anon` if you skipped the command link.

[Options, privacy and troubleshooting](GUIDE.md) · [Contributing](CONTRIBUTING.md) · [MIT](LICENSE)
