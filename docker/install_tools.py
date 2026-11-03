"""Download kind and kubectl for the architecture of the image and check them against their published SHA-256."""
from __future__ import annotations

import argparse
import hashlib
import os
import urllib.request

BIN = "/usr/local/bin"


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=300) as r:
        return r.read()


def install(name: str, url: str, sha_url: str):
    data = fetch(url)
    expected = fetch(sha_url).decode().split()[0].strip().lower()
    got = hashlib.sha256(data).hexdigest()
    if got != expected:
        raise SystemExit(f"{name}: SHA-256 {got} does not match the published {expected}")
    path = os.path.join(BIN, name)
    with open(path, "wb") as fh:
        fh.write(data)
    os.chmod(path, 0o755)
    print(f"{name} installed and checked ({expected[:12]}…)")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--arch", required=True, choices=["amd64", "arm64"])
    p.add_argument("--kind", required=True)
    p.add_argument("--kubectl", required=True)
    a = p.parse_args()
    kind = f"https://github.com/kubernetes-sigs/kind/releases/download/v{a.kind}/kind-linux-{a.arch}"
    install("kind", kind, kind + ".sha256sum")
    kubectl = f"https://dl.k8s.io/release/v{a.kubectl}/bin/linux/{a.arch}/kubectl"
    install("kubectl", kubectl, kubectl + ".sha256")


if __name__ == "__main__":
    main()
