"""Install missing local inference assets. Verify local model and OCR data on explicit setup."""
import hashlib
import platform
import shutil
import sys
import tarfile
from pathlib import Path
from urllib.request import urlopen

from huggingface_hub import hf_hub_download

ROOT = Path(__file__).resolve().parent / "models"
MODELS = {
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

FZF = {  # machine: (name of the release, checksum of the program)
    "x86_64": ("amd64", "b71cac8f7f4a3473ac3ede7fb69f4aceedef6e82743474b2698cc902fabac40b"),
    "aarch64": ("arm64", "e518b2db27efcd3df8f6f893edb48ab8216be25d6ff228edc2b17793133f483e"),
}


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
                         "then run setup again. Finished files are kept.") from None
    if not valid(part, digest):
        shutil.rmtree(tmp)
        raise SystemExit(f"Unexpected data for {target.name}. Run setup again.")
    part.replace(target)
    shutil.rmtree(tmp)


def fetch(url, part):
    with urlopen(url, timeout=90) as response, part.open("wb") as file:
        shutil.copyfileobj(response, file)


def main():
    if "--ocr-only" not in sys.argv:
        for folder, (repo, revision, files) in MODELS.items():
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
    if platform.machine() not in FZF:
        raise SystemExit(f"Only x86_64 and aarch64 are supported, not {platform.machine()}")
    arch, digest = FZF[platform.machine()]

    def fzf(part):
        archive = part.with_suffix(".tgz")
        fetch(f"https://github.com/junegunn/fzf/releases/download/v0.60.0/fzf-0.60.0-linux_{arch}.tar.gz", archive)
        with tarfile.open(archive) as tar:
            part.write_bytes(tar.extractfile("fzf").read())
        part.chmod(0o755)

    install(ROOT / "fzf", digest, fzf)
    print("Requested model files verified.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        raise SystemExit("\nInterrupted. Run setup again to continue. Finished files are kept.") from None
