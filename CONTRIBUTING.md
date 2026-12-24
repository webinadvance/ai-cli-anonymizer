# Contributing

Bug reports, missed values, documentation fixes and code are all welcome. For a larger change, open an issue first, so that nobody works for nothing.

## Never share real data

Use **invented examples only**, in issues, commits, tests and pull requests. Never include a real prompt, email, document, account name, key or session log. Zytto's own logs (`--zytto-log`) can hold private data that it failed to mask, so don't attach them.

If you find a way for private data to leave the computer that others could abuse, report it privately as described in the [security policy](SECURITY.md).

## Set up

You need [Git](https://git-scm.com), [uv](https://docs.astral.sh/uv/), and Poppler and Tesseract for the PDF and image tests.

```sh
git clone https://github.com/webinadvance/zytto.git
cd zytto
uv sync --locked --python 3.12
uv run zytto setup --ocr-only
uv run python -m unittest discover
```

This is enough for most changes. It needs no account and doesn't download the two models. Without `--ocr-only`, `zytto setup` also downloads the models (about 1.9 GB), which the benchmarks need.

[Develop and verify](GUIDE.md#develop-and-verify) in the guide explains how the code is organized and lists the benchmarks.

## Add a client

One file is enough: `zytto/adapters/NAME.py` makes `zytto NAME` work.

1. Derive a class from `Adapter` in `zytto/adapters/__init__.py`, which explains every part, and end the file with `ADAPTER = YourClass()`. The smallest working example is `Toy` in `tests/test_adapters.py`.
2. Hand every text of a request to a `Collector`. Raise `Blocked` for anything you don't recognize, so that nothing leaves unchecked.
3. In `check`, refuse arguments and settings that would lead around the proxy, such as another provider or a remote session.
4. Add the client to `THROUGH` in `tests/test_connectors.py`. The tests fail until it is there and masks like the others.

An adapter can't send anything itself. The proxy refuses addresses it doesn't name and checks each request again before sending it. That second check knows patterns and values already found, but **not a new name in a field the adapter forgot**, so step 2 matters most.

## Before you open a pull request

- Run the unit tests.
- **Bug fixes** come with a test that fails without the fix.
- **Changes to masking** need a test for both directions: what is sent out, and what is restored on the computer. Also run `uv run python -m bench.requests`.
- **Changes to streaming** need tests with split and repeated chunks.
- Tests must not need a paid account or a real provider.
- Claude Code and Antigravity CLI must mask, ask and restore in the same way. `tests/test_connectors.py` checks this.
- Update the README or the guide if what the user sees changes.

The PDF and image examples are made by `bench/make_pdfs.py`. Change the script, not the files.

By contributing, you agree that your work is published under the [MIT license](LICENSE).
