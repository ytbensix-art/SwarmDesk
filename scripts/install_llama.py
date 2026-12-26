"""Install the pinned x64 llama.cpp distribution without administrator privileges."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tarfile
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[1] / ".runtime"
TAG = "b13171"
URL = f"https://github.com/ggml-org/llama.cpp/releases/download/{TAG}/"
SHA256 = {
    "llama-b13171-bin-win-cpu-x64.zip": "5d91f747a77f5418ba825ec7f6b7a51c31fdbada720a51ad6ba3c3982525fbef",
    "llama-b13171-bin-win-cuda-13.5-x64.zip": "a3dda258640781774c571ad944708a854f8058970c5a64494c8e9af7d13b106a",
    "cudart-llama-bin-win-cuda-13.5-x64.zip": "c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba",
    "llama-b13171-bin-win-cuda-12.4-x64.zip": "eeb76673d161f9711eccc069628d922ed2e21447f9204908a8b51c48bf07207b",
    "cudart-llama-bin-win-cuda-12.4-x64.zip": "8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6",
    "llama-b13171-bin-ubuntu-x64.tar.gz": "9dfd06783e12d2d03db426fa77497f380acea847b8b3ce1c24b9d6b11b401e9b",
    "llama-b13171-bin-ubuntu-cuda-13.5-x64.tar.gz": "1ebb1a1c3a1bd818a7f8e626ce1722c29cfec232636425f0b5ae750e0d493116",
    "cudart-llama-b13171-bin-ubuntu-cuda-13.5-x64.tar.gz": "857bdea2a7756053af923f8773f994c2c249dd338c67a7708a3ba7c28e5b033f",
    "llama-b13171-bin-ubuntu-cuda-12.8-x64.tar.gz": "cf3216ad10c759152cefae78fd99ed06c3463a0fbe0ca90d03acf237cf666742",
    "cudart-llama-b13171-bin-ubuntu-cuda-12.8-x64.tar.gz": "ae71fc04fd352174d58f64280ffec8fef0b082e78abab54cf32b711581878699",
}


def files(backend):
    if platform.machine().lower() not in ("amd64", "x86_64") or platform.system() not in ("Windows", "Linux"):
        raise SystemExit("Pinned packages support Windows / Ubuntu x86-64")
    win = os.name == "nt"
    platform_id, suffix = ("win", ".zip") if win else ("ubuntu", ".tar.gz")
    version = 0
    if backend != "cpu" and shutil.which("nvidia-smi"):
        try:
            output = subprocess.check_output(["nvidia-smi"], timeout=8, text=True,
                                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if match := re.search(r"CUDA (?:UMD )?Version:\s+(\d+\.\d+)", output):
                version = float(match[1])
        except (OSError, subprocess.SubprocessError):
            pass
    if backend == "auto":
        backend = "cuda" if version >= (12.4 if win else 12.8) else "cpu"
    if backend == "cpu":
        return [f"llama-{TAG}-bin-{platform_id}{'-cpu' if win else ''}-x64{suffix}"]
    cuda = "13.5" if version >= 13.5 else ("12.4" if win else "12.8")
    variant = f"bin-{platform_id}-cuda-{cuda}-x64{suffix}"
    return [f"llama-{TAG}-{variant}", ("cudart-llama-" if win else f"cudart-llama-{TAG}-") + variant]


def verify(archive):
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != SHA256[archive.name]:
        raise RuntimeError(f"SHA-256 mismatch: {archive.name}")
    print("SHA-256 OK", archive.name)


def install(backend="auto", cache=None):
    names = files(backend)
    ROOT.mkdir(parents=True, exist_ok=True)
    target = ROOT / "llama"
    exe = "llama-server" + (".exe" if os.name == "nt" else "")
    rpc = "ggml-rpc-server" + (".exe" if os.name == "nt" else "")
    manifest = target / "release.json"
    if manifest.is_file() and all((target / name).is_file() for name in (exe, rpc)):
        if json.loads(manifest.read_text())["archives"] == names:
            print("Installed", TAG, target)
            return
    with TemporaryDirectory(dir=ROOT) as temp:
        tmp = Path(temp)
        stage = tmp / "stage"
        stage.mkdir()
        for i, name in enumerate(names):
            archive = Path(cache) / name if cache else tmp / name
            if not archive.exists():
                archive = tmp / name
                print("Downloading", URL + name, flush=True)
                req = Request(URL + name, headers={"User-Agent": "SwarmDesk"})
                with urlopen(req, timeout=120) as response, archive.open("xb") as out:
                    shutil.copyfileobj(response, out, 2**20)
            verify(archive)
            extract = tmp / f"part{i}"
            if name.endswith(".zip"):
                with zipfile.ZipFile(archive) as data:
                    data.extractall(extract)
            else:
                with tarfile.open(archive) as data:
                    data.extractall(extract, filter="data")
            for path in extract.rglob("*"):
                if path.is_file():
                    out = stage / path.name
                    if path.is_symlink():
                        out.symlink_to(path.resolve().name)
                    else:
                        shutil.copy2(path, out)
        if not (stage / rpc).exists():
            raise RuntimeError("Missing ggml-rpc-server in the pinned release")
        env = dict(os.environ, LD_LIBRARY_PATH=str(stage))
        version = subprocess.run([stage / exe, "--version"], capture_output=True, text=True, timeout=60,
                                 check=True, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if TAG[1:] not in version.stdout + version.stderr:
            raise RuntimeError("Unexpected llama.cpp version")
        (stage / "release.json").write_text(json.dumps({"build": TAG, "archives": names,
                                                        "sha256": [SHA256[n] for n in names]}, indent=2))
        previous = tmp / "previous"
        if target.exists():
            if not manifest.exists():
                raise RuntimeError(f"Unmanaged directory {target}. Move it aside before installing.")
            target.rename(previous)
        try:
            stage.rename(target)
        except OSError:
            if previous.exists():
                previous.rename(target)
            raise
    print("Installed", TAG, target)


EXPERIMENTAL = "inferssd-261211.614-windows-x64-cuda"
SHA256[EXPERIMENTAL + ".zip"] = "f207f3efd4730441c4772db9c54f3f7ae274f6fcc092bf8863ebae0370e684db"


def install_experimental(cache=None):
    if os.name != "nt" or platform.machine().lower() not in ("amd64", "x86_64"):
        raise SystemExit("The experimental package requires Windows x86-64 and NVIDIA CUDA")
    ROOT.mkdir(parents=True, exist_ok=True)
    target = ROOT / EXPERIMENTAL
    exe = Path("bin/inferssd-server.exe")
    if (target / exe).exists():
        print("Installed", target)
        return
    with TemporaryDirectory(dir=ROOT) as temp:
        tmp = Path(temp)
        name = EXPERIMENTAL + ".zip"
        archive = Path(cache) / name if cache else tmp / name
        if not archive.exists():
            archive = tmp / name
            url = "https://github.com/wici-ai/inferssd/releases/download/261211.614/" + name
            print("Downloading", url, flush=True)
            with urlopen(url, timeout=120) as response, archive.open("xb") as out:
                shutil.copyfileobj(response, out, 2**20)
        verify(archive)
        with zipfile.ZipFile(archive) as data:
            for item in data.namelist():
                parts = item.split("/")
                if len(parts) > 1 and parts[1] in ("bin", "licenses", "templates", "engine-resources.json"):
                    data.extract(item, tmp)
        stage = tmp / EXPERIMENTAL
        if not (stage / exe).exists():
            raise RuntimeError("Missing experimental server")
        stage.rename(target)
    print("Installed", target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", choices=["auto", "cpu", "cuda"], default="auto")
    parser.add_argument("--cache", type=Path, help="Local archive directory")
    parser.add_argument("--experimental", action="store_true", help="Also install optional InferSSD llama.cpp CUDA fork")
    opts = parser.parse_args()
    install(opts.backend, opts.cache)
    if opts.experimental:
        install_experimental(opts.cache)
