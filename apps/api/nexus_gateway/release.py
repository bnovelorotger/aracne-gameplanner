"""Stream the private release into an isolated directory and authenticate before restore."""

import json
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

SECRETS = Path("/etc/secrets")


def decrypt(source: Path, target: Path, key: bytes) -> None:
    with source.open("rb") as stream:
        nonce = stream.read(12)
        stream.seek(-16, 2)
        tag = stream.read(16)
        remaining = stream.tell() - 28
        stream.seek(12)
        decoder = Cipher(algorithms.AES(key), modes.GCM(nonce, tag)).decryptor()
        with target.open("xb") as output:
            while remaining > 0:
                chunk = stream.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise ValueError("Incomplete package")
                remaining -= len(chunk)
                output.write(decoder.update(chunk))
            output.write(decoder.finalize())


def materialize(bundle: Path) -> str:
    values = json.loads((SECRETS / "aracne-runtime.json").read_bytes())
    decrypt(Path("/run/private/runtime.enc"), bundle, bytes.fromhex(values["key"]))
    return str(values["sha256"])
