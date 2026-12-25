"""Opt in to local BGE inference. Never sends a résumé or an interview."""

from hashlib import file_digest
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx

ROOT = Path(__file__).resolve().parents[1] / "data" / "bge-small-zh-v1.5"
REVISION = "75c43b069aac4d136ba6bc1122f995fedcfd2781"
BASE = f"https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/{REVISION}"
FILES = {
    "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
    "onnx/model_quantized.onnx": "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc",
}


def digest(path):
    with path.open("rb") as handle:
        return file_digest(handle, "sha256").hexdigest()


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    for name, expected in FILES.items():
        target = ROOT / Path(name).name
        if target.exists() and digest(target) == expected:
            print("Verified", target.name)
            continue
        with NamedTemporaryFile(dir=ROOT, delete=False) as handle:
            pending = Path(handle.name)
        try:
            with httpx.stream(
                "GET", f"{BASE}/{name}", follow_redirects=True, timeout=90
            ) as r:
                r.raise_for_status()
                with pending.open("wb") as out:
                    for chunk in r.iter_bytes():
                        out.write(chunk)
            if digest(pending) != expected:
                raise ValueError("Embedding asset checksum mismatch")
            pending.replace(target)
            print("Installed", target.name)
        finally:
            pending.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
