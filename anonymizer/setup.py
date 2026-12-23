"""anon setup: check the needed programs, then download what is missing and verify every model file."""
import hashlib
import os
import platform
import shutil
import tarfile
import zipfile
from pathlib import Path
from urllib.request import urlopen

from . import MACOS, WINDOWS
from . import MODELS as ROOT
from .system import TERMINALS, tool

HUB = {
    "rizzo": ("SoldaLabs/rizzo-pii-0.3B-onnx", "b81b088429b053ee0ff6a025980684eb56549aed", {
        "config.json": "6b9d5bdd4a194d40fb40c53fdc302e225514cd7940d97f657c4082454ee7e91b",
        "model.onnx": "2b69b35c2e9284262fa26b9bfef5e9725ce67c88e3a1b856660f9307e7a165da",
        "tokenizer.json": "a0ab5772a8c5450f45a66c95985d6df2205bf09449ba7ff7bb46de034eaa118a",
    }),
    "gliner": ("fastino/gliner2-privacy-filter-PII-multi", "bb79244e189b0b5ae62b0abe00922b5931800864", {
        "config.json": "164f17362bcf9d114067d3465e7374bfdd79ce6b605acb745de5a49dabb9595c",
        "model.safetensors": "0280f6f39f6012da50b6640bad438d9b7e763a1b0102094115d1b710c4dd79b6",
        "tokenizer.json": "f6df10ec83bea993035b2dd7c39345a3d4fcf23421c2adb6cb4ffc1e6d1bc4b5",
        "tokenizer_config.json": "233beed1f1095cccfc7907cde31a8d90a0c6aa4fdfaf6493f8e55fd162e81ae6",
        "encoder_config/config.json": "f27dd63cc43a248d2566f0b6ad7a115db353676ce0561dcbca45bac766464c1a",
    }),
}
OCR = {
    "eng": "8280aed0782fe27257a68ea10fe7ef324ca0f8d85bd2fd145d1c2b560bcb66ba",
    "ita": "8df9c89176fb93f56bf4b2d4ede04c01c1f31d4b7697fbd76cc336df700f3f38",
    "osd": "e19f2ae860792fdf372cf48d8ce70ae5da3c4052962fe22e9de1f680c374bb0e",
}

FZF = {  # system and machine: (name of the release, checksum of the program)
    ("Linux", "x86_64"): ("linux_amd64.tar.gz", "b71cac8f7f4a3473ac3ede7fb69f4aceedef6e82743474b2698cc902fabac40b"),
    ("Linux", "aarch64"): ("linux_arm64.tar.gz", "e518b2db27efcd3df8f6f893edb48ab8216be25d6ff228edc2b17793133f483e"),
    ("Darwin", "arm64"): ("darwin_arm64.tar.gz", "602526a4477b41aadedb8673612ff128e0e4e698a949d3ac814a9bce3b62b9e0"),
    ("Windows", "AMD64"): ("windows_amd64.zip", "8016ea8289e0aecfb46f77a6d6d5918ece1ced33626a271ad6e5f6b1c652956a"),
    ("Windows", "ARM64"): ("windows_arm64.zip", "e25fbfc6e62988dae86c45b1c6c84b29264a20c98a5043e235a16c77414d4567"),
}

HINTS = """  macOS: brew install poppler tesseract""" if MACOS else """  winget install oschwartz10612.Poppler
  winget install tesseract-ocr.tesseract
  Then open a new terminal.""" if WINDOWS else """  Debian, Ubuntu: sudo apt install poppler-utils tesseract-ocr less
  Fedora:         sudo dnf install poppler-utils tesseract less
  Arch:           sudo pacman -S poppler tesseract less"""


def valid(path, digest):
    if not path.is_file():
        return False
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == digest


def install(target, digest, download):
    if valid(target, digest):
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    # One fixed folder: an interrupted setup leaves nothing beside the models and can continue.
    tmp = ROOT / ".partial"
    tmp.mkdir(exist_ok=True)
    part = tmp / target.name
    try:
        download(part)
    except OSError as e:  # every network error of urllib and huggingface-hub
        raise SystemExit(f"Cannot download {target.name} ({type(e).__name__}). Check the connection and free disk space, "
                         "then run anon setup again. Finished files are kept.") from None
    if not valid(part, digest):
        shutil.rmtree(tmp)
        raise SystemExit(f"Unexpected data for {target.name}. Run anon setup again.")
    part.replace(target)
    shutil.rmtree(tmp)


def fetch(url, part):
    with urlopen(url, timeout=90) as response, part.open("wb") as file:
        shutil.copyfileobj(response, file)


def check_programs():
    tools = ("tesseract", "pdfinfo", "pdftotext", "pdfimages", "pdftoppm", *([] if WINDOWS else ["less"]))
    if missing := [t for t in tools if not tool(t)]:
        print(f"Missing programs for documents or preview: {', '.join(missing)}\n{HINTS}")
    if not (WINDOWS or MACOS) and not any(shutil.which(t[0]) for t in TERMINALS):
        print("The review window needs kitty, alacritty, foot or xterm. Install one, or start sessions with --no-review.")
    if not (shutil.which("claude") or shutil.which("agy")):
        print("Install Claude Code or agy and sign in before you start a session.")


def download_models(ocr_only=False):
    ROOT.mkdir(parents=True, exist_ok=True)
    if not ocr_only:
        os.environ.pop("HF_HUB_OFFLINE", None)
        from huggingface_hub import hf_hub_download
        for folder, (repo, revision, files) in HUB.items():
            for name, digest in files.items():
                def download(part):
                    source = hf_hub_download(repo, name, revision=revision, local_dir=part.parent / "hub")
                    shutil.move(source, part)
                install(ROOT / folder / name, digest, download)
    for lang, digest in OCR.items():
        path = ROOT / "ocr" / f"{lang}.traineddata"
        repo = ("tessdata/ced78752cc61322fb554c280d13360b35b8684e4" if lang == "osd" else
                "tessdata_best/e12c65a915945e4c28e237a9b52bc4a8f39a0cec")

        install(path, digest, lambda part: fetch(f"https://raw.githubusercontent.com/tesseract-ocr/{repo}/{path.name}", part))
    build, digest = FZF[platform.system(), platform.machine()]
    name = "fzf.exe" if WINDOWS else "fzf"

    def fzf(part):
        archive = part.with_suffix(".archive")
        fetch(f"https://github.com/junegunn/fzf/releases/download/v0.60.0/fzf-0.60.0-{build}", archive)
        if WINDOWS:
            with zipfile.ZipFile(archive) as files:
                part.write_bytes(files.read(name))
        else:
            with tarfile.open(archive) as tar:
                part.write_bytes(tar.extractfile(name).read())
        part.chmod(0o755)

    install(ROOT / name, digest, fzf)


def main(args):
    if args not in ([], ["--ocr-only"]):
        raise SystemExit("Usage: anon setup")
    if (platform.system(), platform.machine()) not in FZF:
        raise SystemExit(f"{platform.system()} on {platform.machine()} is not supported")
    check_programs()
    print(f"Models: {ROOT} (about 1.9 GB, only missing files are downloaded)", flush=True)
    try:
        download_models(bool(args))
    except KeyboardInterrupt:
        raise SystemExit("\nInterrupted. Run anon setup again to continue. Finished files are kept.") from None
    print("Ready. Start with: anon claude" if shutil.which("claude") or not shutil.which("agy") else "Ready. Start with: anon agy")
    return 0
