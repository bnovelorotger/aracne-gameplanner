"""BuildKit stage. Only ciphertext may cross into the private runtime image."""

import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit

import httpx


def fetch(config: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if not config.is_file():
        return
    settings = json.loads(config.read_bytes())
    url = settings["url"]
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != "release-assets.githubusercontent.com":
        raise ValueError("Invalid host")
    checksum = hashlib.sha256()
    with httpx.stream("GET", url, timeout=120, trust_env=False) as response:
        if response.status_code != 200:
            raise ValueError("Invalid response")
        with target.open("xb") as file:
            for part in response.iter_bytes(1024 * 1024):
                if file.tell() + len(part) > 400 * 1024 * 1024:
                    raise ValueError("Package too large")
                checksum.update(part)
                file.write(part)
    if checksum.hexdigest() != settings["sha256"]:
        raise ValueError("Invalid checksum")


if __name__ == "__main__":
    try:
        fetch(Path("/run/secrets/aracne-fetch"), Path("/run/private/runtime.enc"))
    except Exception:
        raise SystemExit("Unable to stage authenticated ciphertext. Refresh the build secret.") from None
