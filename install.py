"""Build the web client and install the exact engine and llama.cpp in this directory."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.chdir(HERE)


def run(*args, cwd=HERE):
    print(">", *args, flush=True)
    subprocess.run(list(map(str, args)), cwd=cwd, check=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", default="auto", choices=("auto", "cuda", "cpu"))
    parser.add_argument("--skip-web", action="store_true")
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        raise SystemExit("Requires Python 3.11+")
    for program in ("node", "git", "npm.cmd" if os.name == "nt" else "npm"):
        if not shutil.which(program):
            raise SystemExit(f"Install {program} and rerun install.py")
    npm = shutil.which(program)
    target = HERE / ".venv"
    py = target / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not py.exists():
        venv.EnvBuilder(with_pip=True, system_site_packages=sys.platform == "linux").create(target)
    if shutil.which("uv"):
        run("uv", "pip", "install", "--python", py, "-r", "requirements.txt")
    else:
        run(py, "-m", "ensurepip", "--upgrade")
        run(py, "-m", "pip", "install", "-r", "requirements.txt")
    runtime = HERE / ".runtime/engine"
    runtime.mkdir(parents=True, exist_ok=True)
    for name in ("package.json", "package-lock.json"):
        shutil.copy2(HERE / "engine" / name, runtime / name)
    expected = json.loads((runtime / "package.json").read_text())["dependencies"]["@opencode/cli"]
    folder = runtime / "node_modules/@opencode/cli"
    binaries = [folder / "bin" / n for n in ("opencode.exe", "opencode")]
    ready = lambda: any(
        p.is_file()
        and subprocess.check_output([str(p), "--version"], text=True).strip().removeprefix("opencode v")
        == expected
        for p in binaries
    )
    if not ready():
        run(npm, "ci", "--no-audit", "--no-fund", cwd=runtime)
        if not ready():
            run("node", folder / "postinstall.mjs", cwd=folder)
        if not ready():
            raise RuntimeError("Invalid OpenCode installation")
    run(py, "scripts/install_llama.py", "--backend", args.backend)
    if not args.skip_web:
        run(npm, "ci", "--no-audit", "--no-fund", cwd=HERE / "web")
        run(npm, "run", "build", cwd=HERE / "web")
    run(py, "-c", "from swarm.__main__ import Service; import swarm.opencode, swarm.team")
    print("Ready:", py, "-m swarm")
    if args.run:
        run(py, "-m", "swarm")


if __name__ == "__main__":
    main()
