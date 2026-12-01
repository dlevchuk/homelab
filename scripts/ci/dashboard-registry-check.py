"""Verify that a GHCR tag serves a public multi-platform image index."""
import hashlib
import json
import sys
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def public_index_digest(image):
    repository, tag = image.removeprefix("ghcr.io/").rsplit(":", 1)
    query = urlencode({"service": "ghcr.io", "scope": f"repository:{repository}:pull"})
    with urlopen(f"https://ghcr.io/token?{query}", timeout=15) as response:
        token = json.load(response)["token"]
    request = Request(f"https://ghcr.io/v2/{repository}/manifests/{tag}", headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.oci.image.index.v1+json, "
                  "application/vnd.docker.distribution.manifest.list.v2+json",
    })
    with urlopen(request, timeout=15) as response:
        content = response.read()
        registry_digest = response.headers.get("Docker-Content-Digest")
    digest = f"sha256:{hashlib.sha256(content).hexdigest()}"
    if digest != registry_digest:
        raise ValueError("Registry digest does not match the downloaded image index")
    platforms = {
        (item["platform"]["os"], item["platform"]["architecture"])
        for item in json.loads(content).get("manifests", [])
    }
    missing = {("linux", "amd64"), ("linux", "arm64")} - platforms
    if missing:
        raise ValueError(f"Missing image platforms: {sorted(missing)}")
    return digest


if __name__ == "__main__":
    print(public_index_digest(sys.argv[1]))
