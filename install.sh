#!/bin/sh
# Installs or updates zytto on Linux and macOS:
#   curl -LsSf https://raw.githubusercontent.com/webinadvance/zytto/main/install.sh | sh
# It asks whether to add support for PDFs and images. "| sh -s -- --documents" or "--no-documents" answers in advance.
set -eu

main() {
    case "$(uname -s) $(uname -m)" in
        "Linux x86_64" | "Linux aarch64" | "Darwin arm64") ;;
        *) echo "$(uname -s) on $(uname -m) is not supported." >&2; exit 1 ;;
    esac
    PATH="$PATH:$HOME/.local/bin"
    if ! command -v uv >/dev/null; then
        echo "Installing uv, which manages the program and its Python..."
        curl -LsSf https://astral.sh/uv/install.sh | sh
        if ! command -v uv >/dev/null; then
            echo "uv could not be installed. Check the connection and try again." >&2
            exit 1
        fi
    fi
    if ! uv tool install --help | grep -q torch-backend; then
        echo "This uv is too old. Update it, for example with: uv self update" >&2
        exit 1
    fi
    uv tool install --upgrade --refresh-package zytto "${ZYTTO_PACKAGE:-zytto}" --python 3.12 --torch-backend cpu
    uv tool update-shell || true
    zytto="$(uv tool dir --bin)/zytto"
    # In "curl | sh" the input is this script, so the questions need the terminal.
    if [ ! -t 0 ] && (: </dev/tty) 2>/dev/null; then
        "$zytto" setup "$@" </dev/tty
    else
        "$zytto" setup "$@"
    fi
    if uv tool list 2>/dev/null | grep -q '^ai-cli-anonymizer '; then  # the name of this program up to 0.3.0b2
        uv tool uninstall ai-cli-anonymizer || echo "The old version could not be removed. Run: uv tool uninstall ai-cli-anonymizer" >&2
    fi
    echo "If zytto is not found, open a new terminal."
}

main "$@"
