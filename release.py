# -*- coding: utf-8 -*-
"""
위젯 배포 스크립트
================================================================
    python release.py "바뀐 내용"          # 버전 +1 → exe 빌드 → 깃허브 릴리스
    python release.py --same "첫 배포"     # 버전을 올리지 않고 지금 버전 그대로 배포
    python release.py --build              # 빌드만 해 본다 (버전·깃허브 그대로)

배포하면 각 PC 의 위젯이 6시간 안에(또는 다시 켤 때) 스스로 새 버전으로 바뀐다.
처음 한 번: python -m venv .venv  →  .venv\\Scripts\\pip install PySide6-Essentials pyinstaller
"""
from __future__ import annotations

import datetime
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

for s in (sys.stdout, sys.stderr):
    s.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "hub_widget.py"
LOG = ROOT / "CHANGELOG.md"
EXE = ROOT / "dist" / "HubWidget.exe"
VER_RE = re.compile(r'^VERSION = "(\d+)\.(\d+)\.(\d+)"', re.M)


def run(*cmd: str) -> str:
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd[:3])} 실패\n{(r.stdout + r.stderr)[-2000:]}")
    return r.stdout.strip()


def build() -> None:
    run(str(ROOT / ".venv" / "Scripts" / "python.exe"), "-m", "PyInstaller", "--noconfirm", "HubWidget.spec")
    print(f"  빌드 완료 · {EXE.stat().st_size / 1048576:.1f}MB")


def main() -> None:
    args = sys.argv[1:]
    if "--build" in args:
        build()
        return
    same = "--same" in args
    notes = " ".join(a for a in args if a != "--same").strip()
    if not notes:
        sys.exit('바뀐 내용을 적어 주세요. 예: python release.py "아이콘 크기 변경"')

    src = SRC.read_bytes().decode("utf-8")
    m = VER_RE.search(src)
    major, minor, patch = map(int, m.groups())
    ver = f"{major}.{minor}.{patch if same else patch + 1}"
    old_log = LOG.read_bytes() if LOG.exists() else None
    # 공개 저장소다. 웹앱 주소가 섞여 들어가면 멈춘다
    for f in run("git", "-c", "core.quotepath=off", "ls-files", "-co", "--exclude-standard").splitlines():
        if (ROOT / f).is_file() and re.search(rb"AKfyc[\w-]{20,}", (ROOT / f).read_bytes()):
            sys.exit(f"[중단] {f} 에 웹앱 주소가 들어 있습니다. 공개 저장소라 올릴 수 없습니다.")
    try:
        SRC.write_bytes(src.replace(m.group(0), f'VERSION = "{ver}"').encode("utf-8"))
        print(f"v{ver} · {notes}")
        build()
    except Exception as e:
        SRC.write_bytes(src.encode("utf-8"))
        sys.exit(f"[중단] 빌드 실패, 버전을 되돌렸습니다\n{e}")

    info = ROOT / "dist" / "version.json"
    info.write_text(json.dumps({"version": ver, "sha256": hashlib.sha256(EXE.read_bytes()).hexdigest(),
                                "notes": notes}, ensure_ascii=False), encoding="utf-8")
    head = "# 바뀐 내용\n\n"
    body = (old_log or b"").decode("utf-8").replace("\r\n", "\n").removeprefix(head)
    LOG.write_text(f"{head}- **v{ver}** ({datetime.date.today()}) {notes}\n{body}", encoding="utf-8")

    run("git", "add", "-A")
    run("git", "commit", "-m", f"v{ver} {notes}\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>")
    run("git", "push", "-u", "origin", "main")
    # 파일을 다 올린 뒤에 공개한다 (반쯤 올라간 릴리스를 위젯이 받지 않게)
    run("gh", "release", "create", f"v{ver}", str(EXE), str(info), "--draft",
        "--title", f"v{ver}", "--notes", notes, "--target", "main")
    run("gh", "release", "edit", f"v{ver}", "--draft=false", "--latest")
    print("  깃허브 릴리스에 올렸습니다")


if __name__ == "__main__":
    main()
