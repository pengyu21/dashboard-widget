# -*- coding: utf-8 -*-
"""
통합 대시보드 위젯
================================================================
화면 가장자리에 아이콘 바를 띄워 대시보드들의 정상 여부를 늘 보여 주고,
트레이 아이콘으로 전체 상태를 함께 알려 준다.

· 상태 판정은 하지 않는다. 통합 대시보드 웹앱의 ?json=1 결과를 그대로 그린다.
· 웹앱 주소는 이 코드에 넣지 않는다(저장소가 공개라서).
  처음 실행할 때 한 번 붙여 넣으면 config.json 에 저장된다.
· exe 를 아무 폴더에서 실행하면 %LOCALAPPDATA%\\HubWidget 에 스스로 설치된다.
· 깃허브 릴리스에 새 버전이 있으면 스스로 받아서 교체한다.
"""
from __future__ import annotations

import ctypes
import getpass
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import (QEasingCurve, QObject, QPoint, QPropertyAnimation, QRect, QRectF,
                            Qt, QTimer, QUrl, Signal)
from PySide6.QtGui import (QAction, QActionGroup, QColor, QCursor, QDesktopServices, QFont,
                           QFontMetrics, QGuiApplication, QIcon, QPainter, QPen, QPixmap)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QMenu, QMessageBox, QPushButton, QSystemTrayIcon,
                               QVBoxLayout, QWidget)

VERSION = "1.0.5"                  # release.py 가 올린다 (직접 고치지 말 것)
APP_NAME = "통합 대시보드 위젯"
APP_ID = "HubWidget"
EXE_NAME = "HubWidget.exe"
GITHUB = "https://github.com/pengyu21/dashboard-widget"

POLL_SEC = 180                     # 상태를 다시 받아 오는 간격 (점검 한 번에 30초쯤 걸려 너무 잦으면 서버에 부담)
RETRY_SEC = 60                     # 받아 오기에 실패했을 때 다시 시도하는 간격
FETCH_TIMEOUT = 120
OFFLINE_AFTER = 3                  # 이만큼 연달아 실패하면 '연결 안 됨' 으로 표시
UPDATE_EVERY_MS = 6 * 3600 * 1000

FROZEN = bool(getattr(sys, "frozen", False))
HOME = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / APP_ID
CONFIG = HOME / "config.json"
LOG = HOME / "widget.log"
INSTALLED_EXE = HOME / EXE_NAME
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall" + "\\" + APP_ID
SERVER_NAME = f"{APP_ID}-{getpass.getuser()}"

# 상태 → 색 · 기호 · 이름 (웹 화면과 같게)
LEVEL = {
    "ok":   {"color": "#16a34a", "mark": "✓", "label": "정상",     "soft": "#dcfce7", "deep": "#0f7a37"},
    "warn": {"color": "#f59e0b", "mark": "!", "label": "확인 필요", "soft": "#fef3c7", "deep": "#b45309"},
    "bad":  {"color": "#ef4444", "mark": "✕", "label": "이상",     "soft": "#fee2e2", "deep": "#b91c1c"},
    "acked": {"color": "#64748b", "mark": "✓", "label": "확인함", "soft": "#f1f4f9", "deep": "#475569"},
    "none": {"color": "#94a3b8", "mark": "…", "label": "확인 중",  "soft": "#f1f4f9", "deep": "#475569"},
}
# 대시보드 고유 색 · 아이콘 (키 = 웹앱 SERVICES 의 id). 목록에 없는 대시보드가 늘어나도 기본 모양으로 나온다
LOOK = {
    "cs":        ("#4f46e5", "💬"),
    "cafe":      ("#0284c7", "☕"),
    "rotation":  ("#7c3aed", "📝"),
    "gbComment": ("#ea580c", "💌"),
    "wp":        ("#334155", "📰"),
    "sungyesa":  ("#db2777", "🏥"),
    "naverRank": ("#0e7490", "🔎"),
    "upload":    ("#1e3a8a", "📤"),
}
LOOK_DEFAULT = ("#475569", "📊")
CHIP_COLORS = {                    # 바탕, 글자
    "ok": ("#e8f7ee", "#0f7a37"), "info": ("#e8f0fe", "#1d4ed8"), "bad": ("#fdecec", "#b91c1c"),
    "star": ("#fff6e0", "#a16207"), "": ("#eef1f6", "#3a4456"),
}
CHIP_TONE = [(r"실패|오류|끊김", "bad"), (r"성공|완료|발행|등록|정상|노출", "ok"),
             (r"예정|예약|대기|일시정지", "info"), (r"^★", "star")]


def log(msg: str) -> None:
    try:
        HOME.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > 300_000:
            LOG.replace(LOG.with_suffix(".old.log"))
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass


# ── 설정 ────────────────────────────────────────────────────────────
DEFAULTS = {"url": "", "side": "left", "screen": "", "screen_at": None, "y": 0.5, "visible": True,
            "autohide": False, "notify": True, "min_told": False}


def load_config() -> dict:
    c = dict(DEFAULTS)
    try:
        c.update(json.loads(CONFIG.read_text(encoding="utf-8")))
    except FileNotFoundError:
        pass
    except Exception as e:
        log(f"설정 읽기 실패: {e}")
    return c


def save_config(c: dict) -> None:
    try:
        HOME.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG.with_suffix(".tmp")
        tmp.write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(CONFIG)
    except Exception as e:
        log(f"설정 저장 실패: {e}")


def normalize_url(text: str) -> str:
    """붙여 넣은 글에서 웹앱 주소를 찾아 로그인이 필요 없는 모양으로 바꾼다. 못 찾으면 빈 문자열."""
    m = re.search(r"https://script\.google\.com/\S*?/s/([\w-]{30,})/exec", text or "")
    return f"https://script.google.com/macros/s/{m.group(1)}/exec" if m else ""


# ── 통신 ────────────────────────────────────────────────────────────
def http_get(url: str, timeout: int) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": APP_ID, "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def fetch_status(url: str, force: bool = False) -> dict:
    body = http_get(url + "?json=1" + ("&force=1" if force else ""), FETCH_TIMEOUT)
    try:
        d = json.loads(body.decode("utf-8"))
        if not isinstance(d["services"], list) or not isinstance(d["checkedAt"], str):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise RuntimeError("통합 대시보드의 응답이 아닙니다")
    return d


def send_ack(url: str, problems: list[tuple[str, str]]) -> dict[str, str]:
    """(대시보드 id, 단계) 들을 '확인함' 으로 서버에 적는다. {id: 확인한 시각} 을 돌려준다."""
    body = http_get(url + "?ack=" + ",".join(f"{i}:{lv}" for i, lv in problems), FETCH_TIMEOUT)
    try:
        d = json.loads(body.decode("utf-8"))
        return {i: str(d["at"]) for i in d["acked"]}
    except (ValueError, KeyError, TypeError):
        raise RuntimeError("통합 대시보드가 확인을 저장하지 못했습니다")


class Job(QObject):
    """함수를 뒤에서 돌리고 결과를 화면 쪽으로 넘긴다."""
    done = Signal(object, object)          # 결과, 오류

    def start(self, fn, *args) -> None:
        def work():
            try:
                res, err = fn(*args), None
            except Exception as e:
                res, err = None, e
            try:
                self.done.emit(res, err)
            except RuntimeError:           # 그 사이 프로그램이 끝남
                pass
        threading.Thread(target=work, daemon=True).start()


# ── 설치 · 자동 실행 · 업데이트 ──────────────────────────────────────
def spawn(exe: Path, *args: str) -> None:
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    subprocess.Popen([str(exe), *args], env=env, cwd=str(exe.parent), close_fds=True)


def autostart_get() -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_ID)
            return True
    except OSError:
        return False


def autostart_set(on: bool) -> None:
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP_ID, 0, winreg.REG_SZ, f'"{INSTALLED_EXE}"')
        else:
            try:
                winreg.DeleteValue(k, APP_ID)
            except FileNotFoundError:
                pass


def powershell(script: str) -> str:
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                        "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + script],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL,
                       creationflags=subprocess.CREATE_NO_WINDOW, timeout=60)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip())
    return r.stdout.strip()


def make_shortcuts() -> None:
    target = str(INSTALLED_EXE).replace("'", "''")
    powershell(
        "$ErrorActionPreference='Stop'; $w=New-Object -ComObject WScript.Shell; "
        "foreach($d in 'Desktop','Programs'){ "
        f"$s=$w.CreateShortcut((Join-Path ([Environment]::GetFolderPath($d)) '{APP_NAME}.lnk')); "
        f"$s.TargetPath='{target}'; $s.Save() }}")


AUMID = f"{APP_ID}.Widget"          # 알림 머리글 이름의 열쇠 (계정 아이디를 넣지 않는다)


def register_app_name() -> None:
    """알림 머리글에 AUMID 대신 APP_NAME 이 보이도록 이름을 등록한다."""
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\AppUserModelId" + "\\" + AUMID) as k:
            winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
    except OSError as e:
        log(f"앱 이름 등록 실패: {e}")


def register_uninstall() -> None:
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
        for name, value in (("DisplayName", APP_NAME), ("DisplayVersion", VERSION),
                            ("DisplayIcon", str(INSTALLED_EXE)), ("Publisher", APP_NAME),
                            ("UninstallString", f'"{INSTALLED_EXE}" --uninstall')):
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
        for name in ("NoModify", "NoRepair"):
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, 1)


def swap_exe(new_file: Path) -> None:
    """설치된 exe 를 새 파일로 바꾼다. 실행 중인 exe 도 이름은 바꿀 수 있어 옛것을 옆으로 치운다."""
    old = None
    if INSTALLED_EXE.exists():
        old = HOME / f"{APP_ID}.old-{int(time.time())}.exe"
        INSTALLED_EXE.replace(old)
    try:
        new_file.replace(INSTALLED_EXE)
    except Exception:
        if old:
            old.replace(INSTALLED_EXE)
        raise


def clean_old_exe() -> None:
    for p in HOME.glob(f"{APP_ID}.old-*.exe"):
        try:
            p.unlink()
        except OSError:                    # 아직 끝나는 중이면 다음 실행 때 지운다
            pass


def ask_running(cmd: str) -> bool:
    """이미 떠 있는 위젯에게 말을 건다. 떠 있지 않으면 False."""
    s = QLocalSocket()
    s.connectToServer(SERVER_NAME)
    if not s.waitForConnected(400):
        return False
    s.write(cmd.encode())
    s.waitForBytesWritten(1000)
    s.disconnectFromServer()
    return True


def stop_running() -> None:
    for _ in range(40):
        if not ask_running("quit"):
            return
        time.sleep(0.25)
    raise RuntimeError("실행 중인 위젯을 끝내지 못했습니다. 트레이에서 종료한 뒤 다시 실행해 주세요.")


def install_self() -> None:
    stop_running()
    HOME.mkdir(parents=True, exist_ok=True)
    tmp = HOME / f"{APP_ID}.new.exe"
    shutil.copyfile(sys.executable, tmp)
    swap_exe(tmp)
    register_uninstall()
    try:
        make_shortcuts()
    except Exception as e:
        log(f"바로가기 만들기 실패: {e}")
    log(f"설치 완료 v{VERSION}")


def uninstall_self() -> None:
    import winreg
    stop_running()
    autostart_set(False)
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
    except FileNotFoundError:
        pass
    try:
        powershell("foreach($d in 'Desktop','Programs'){ Remove-Item -ErrorAction SilentlyContinue -LiteralPath "
                   f"(Join-Path ([Environment]::GetFolderPath($d)) '{APP_NAME}.lnk') }}; exit 0")
    except Exception as e:
        log(f"바로가기 지우기 실패: {e}")
    # 자기 자신은 실행 중에 못 지우므로, 이 프로그램이 만든 파일만 잠시 뒤에 지운다
    home = str(HOME).replace("'", "''")
    subprocess.Popen(
        ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command",
         f"Start-Sleep 5; $h='{home}'; "
         f"foreach($n in '{APP_ID}*.exe','config.json','widget*.log'){{ "
         "Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path $h $n) }; "
         "if(-not (Get-ChildItem -Force $h)){ Remove-Item $h }"],
        creationflags=subprocess.CREATE_NO_WINDOW, cwd=os.environ.get("TEMP"))


def ver_tuple(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


def download_update() -> str | None:
    """새 버전이 있으면 받아서 교체하고 그 버전을 돌려준다. 최신이면 None."""
    info = json.loads(http_get(f"{GITHUB}/releases/latest/download/version.json", 20).decode("utf-8"))
    ver = str(info["version"])
    if ver_tuple(ver) <= ver_tuple(VERSION):
        return None
    data = http_get(f"{GITHUB}/releases/download/v{ver}/{EXE_NAME}", 300)
    if hashlib.sha256(data).hexdigest() != info["sha256"]:
        raise RuntimeError("내려받은 파일이 온전하지 않습니다")
    tmp = HOME / f"{APP_ID}.new.exe"
    tmp.write_bytes(data)
    swap_exe(tmp)
    return ver


# ── 그리기 도우미 ────────────────────────────────────────────────────
def ui_font(px: float, bold: bool = False) -> QFont:
    f = QFont("Malgun Gothic")
    f.setPixelSize(max(1, round(px)))
    f.setBold(bold)
    return f


def emoji_font(px: int) -> QFont:
    f = QFont("Segoe UI Emoji")
    f.setPixelSize(px)
    return f


def draw_badge(p: QPainter, rect: QRectF, level: str, text: str = "", ring: str = "") -> None:
    p.setPen(QPen(QColor(ring), 2) if ring else Qt.NoPen)
    p.setBrush(QColor(LEVEL[level]["color"]))
    p.drawEllipse(rect)
    p.setPen(QColor("#fff"))
    p.setFont(ui_font(rect.height() * 0.62, True))
    p.drawText(rect, Qt.AlignCenter, text or LEVEL[level]["mark"])


def status_icon(level: str, text: str = "", inverted: bool = False) -> QIcon:
    """inverted = 깜빡일 때 번갈아 보이는 그림 (흰 바탕에 색 테두리·숫자)"""
    icon = QIcon()
    for size in (16, 20, 24, 32, 48, 64):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(0.5, 0.5, size - 1, size - 1)
        draw_badge(p, rect, level, text)
        if inverted:
            edge = max(1.5, size / 10)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#fff"))
            p.drawEllipse(rect.adjusted(edge, edge, -edge, -edge))
            p.setPen(QColor(LEVEL[level]["color"]))
            p.drawText(rect, Qt.AlignCenter, text or LEVEL[level]["mark"])
        p.end()
        icon.addPixmap(pm)
    return icon


def level_of(s: dict) -> str:
    return s.get("level") if s.get("level") in LEVEL else "none"


def shown_level(s: dict) -> str:
    """화면에 보일 단계. 누군가 확인한 문제는 '확인함'(회색)으로 조용히 보여 준다"""
    level = level_of(s)
    return "acked" if s.get("ackedAt") and level in ("warn", "bad") else level


def unacked(services: list[dict]) -> list[dict]:
    """문제가 있는데 아직 아무도 확인하지 않은 대시보드들"""
    return [s for s in services if shown_level(s) in ("warn", "bad")]


def overall_of(data: dict | None, offline: bool) -> str:
    if offline or not data:
        return "none"
    levels = [shown_level(s) for s in data["services"]]
    return "bad" if "bad" in levels else "warn" if "warn" in levels else "ok"


def split_chips(value: str) -> list[str]:
    """'성공 2 · 예정 3' → 칩 글자 목록 (웹 화면의 chips() 와 같은 규칙)"""
    out = []
    for part in str(value).split(" · "):
        part = part.strip()
        if not part:
            continue
        m = (re.match(r"^(.*[\d)])\s+(발행|등록|완료)$", part)
             or re.match(r"^(.+?)\s*\(([^)]{2,})\)$", part))
        out += [m.group(1), m.group(2)] if m else [part]
    return out


def chip_tone(t: str) -> str:
    return next((tone for pat, tone in CHIP_TONE if re.search(pat, t)), "")


class ChipRow(QWidget):
    """값 칩들을 오른쪽 정렬로 그린다. 폭이 모자라면 다음 줄로 넘긴다."""
    H, GAP, PAD = 20, 4, 7

    def __init__(self, value: str, width: int):
        super().__init__()
        self.normal, self.bold = ui_font(11), ui_font(12, True)
        fn, fb = QFontMetrics(self.normal), QFontMetrics(self.bold)
        rows, row, used = [], [], 0
        for t in split_chips(value):
            segs = [(s, bool(re.match(r"\d", s))) for s in re.split(r"(\d[\d,:.\-]*)", t) if s]
            w = sum((fb if b else fn).horizontalAdvance(s) for s, b in segs) + self.PAD * 2
            if row and used + self.GAP + w > width:
                rows.append(row)
                row, used = [], 0
            used += w + (self.GAP if row else 0)
            row.append((segs, w, chip_tone(t)))
        if row:
            rows.append(row)
        self.rows = rows
        self.setFixedSize(width, max(1, len(rows)) * (self.H + self.GAP) - self.GAP)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        for i, row in enumerate(self.rows):
            x = self.width() - sum(w for _, w, _ in row) - self.GAP * (len(row) - 1)
            y = i * (self.H + self.GAP)
            for segs, w, tone in row:
                bg, fg = CHIP_COLORS[tone]
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(bg))
                p.drawRoundedRect(QRectF(x, y, w, self.H), self.H / 2, self.H / 2)
                p.setPen(QColor(fg))
                tx = x + self.PAD
                for s, b in segs:
                    f = self.bold if b else self.normal
                    p.setFont(f)
                    adv = QFontMetrics(f).horizontalAdvance(s)
                    p.drawText(QRectF(tx, y, adv + 4, self.H), Qt.AlignVCenter | Qt.AlignLeft, s)
                    tx += adv
                x += w + self.GAP


def text_label(text: str, width: int, px: float = 12, color: str = "#141a26", bold: bool = False,
               max_lines: int = 0) -> QLabel:
    """폭에 맞춰 줄바꿈한 글. 높이를 미리 정해 두어 카드가 잘리지 않게 한다."""
    font = ui_font(px, bold)
    fm = QFontMetrics(font)
    lb = QLabel()
    lb.setTextFormat(Qt.PlainText)
    lb.setFont(font)
    lb.setStyleSheet(f"color:{color}; background:transparent;")
    if max_lines == 1:
        lb.setText(fm.elidedText(text, Qt.ElideRight, width))
        lb.setFixedSize(width, fm.height() + 1)
        return lb
    lb.setWordWrap(True)
    lb.setText(text)
    h = lb.heightForWidth(width)
    if max_lines:
        h = min(h, fm.lineSpacing() * max_lines)
        lb.setAlignment(Qt.AlignTop)
    lb.setFixedSize(width, h)
    return lb


class Dot(QWidget):
    def __init__(self, level: str, size: int = 16):
        super().__init__()
        self.level = level
        self.setFixedSize(size, size)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        draw_badge(p, QRectF(0, 0, self.width(), self.height()), self.level)


def overlay_flags() -> Qt.WindowType:
    # 눌러도 작업 중인 창의 입력 커서를 빼앗지 않는다
    return (Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)


# ── 펼침 카드 ────────────────────────────────────────────────────────
class Flyout(QWidget):
    """아이콘에 마우스를 올리면 옆에 펼쳐지는 카드."""
    W = 348
    open_url = Signal(str)
    ack = Signal(str)                      # 확인 단추를 누른 대시보드 id

    def __init__(self):
        super().__init__(None, overlay_flags())
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(0, 0, 0, 0)
        self.card: QFrame | None = None
        self.key = None

    def _begin(self, color: str, icon: str, title: str, url: str) -> QVBoxLayout:
        if self.card:
            self.outer.removeWidget(self.card)
            self.card.hide()
            self.card.deleteLater()
        self.card = QFrame()
        self.card.setObjectName("card")
        self.card.setFixedWidth(self.W)
        self.card.setStyleSheet("#card{background:#fff;border:1px solid #cfd6e2;border-radius:12px;}")
        self.outer.addWidget(self.card)
        v = QVBoxLayout(self.card)
        v.setContentsMargins(1, 1, 1, 12)
        v.setSpacing(0)

        head = QFrame()
        head.setObjectName("head")
        head.setStyleSheet(f"#head{{background:{color};border-top-left-radius:11px;border-top-right-radius:11px;}}")
        h = QHBoxLayout(head)
        h.setContentsMargins(12, 8, 10, 8)
        h.setSpacing(8)
        ic = QLabel(icon)
        ic.setFont(emoji_font(17))
        ic.setStyleSheet("color:#fff;background:transparent;")
        name = QLabel(title)
        name.setTextFormat(Qt.PlainText)
        name.setFont(ui_font(14, True))
        name.setStyleSheet("color:#fff;background:transparent;")
        btn = QPushButton("열기 ↗")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFont(ui_font(12, True))
        btn.setStyleSheet("QPushButton{color:#fff;background:rgba(255,255,255,50);border:0;border-radius:7px;padding:4px 9px;}"
                          "QPushButton:hover{background:rgba(255,255,255,95);}")
        btn.clicked.connect(lambda: self.open_url.emit(url))
        h.addWidget(ic)
        h.addWidget(name)
        h.addStretch()
        h.addWidget(btn)
        v.addWidget(head)

        body = QVBoxLayout()
        body.setContentsMargins(12, 10, 12, 0)
        body.setSpacing(8)
        v.addLayout(body)
        return body

    def show_service(self, s: dict, stale: str) -> None:
        color, icon = LOOK.get(s.get("id"), LOOK_DEFAULT)
        level = shown_level(s)
        lv = LEVEL[level]
        b = self._begin(color, icon, str(s.get("name", "")), str(s.get("url", "")))
        inner = self.W - 26

        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(Dot(level, 18))
        st = QLabel(lv["label"])
        st.setFont(ui_font(13, True))
        st.setStyleSheet(f"color:{lv['deep']};")
        row.addWidget(st)
        row.addStretch()
        if s.get("host"):
            host = "실행 PC  " + str(s["host"])
            row.addWidget(text_label(host, min(210, QFontMetrics(ui_font(11)).horizontalAdvance(host) + 4),
                                     11, "#697386", max_lines=1))
        b.addLayout(row)
        if stale:
            b.addWidget(text_label(stale, inner, 12, LEVEL["bad"]["deep"], True))
        if level != "ok" and s.get("summary"):
            box = QFrame()
            box.setObjectName("sum")
            box.setStyleSheet(f"#sum{{background:{lv['soft']};border-radius:8px;}}")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(10, 7, 10, 7)
            bl.addWidget(text_label(str(s["summary"]), inner - 20, 13, lv["deep"], True))
            b.addWidget(box)
        if level == "acked":
            b.addWidget(text_label(f"{str(s['ackedAt'])[5:16]} 에 확인함 · 새 문제가 생기면 다시 알립니다", inner, 12, "#697386"))
        elif level in ("warn", "bad") and not stale:
            btn = QPushButton("확인 (모든 PC 깜빡임 끄기)")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFont(ui_font(12, True))
            btn.setStyleSheet("QPushButton{color:#141a26;background:#fff;border:1px solid #cfd6e2;border-radius:7px;padding:5px 9px;}"
                              "QPushButton:hover{background:#f1f4f9;}")
            btn.clicked.connect(lambda: self.ack.emit(str(s.get("id"))))
            b.addWidget(btn)

        metrics = (s.get("metrics") or [])[:3]
        if metrics:
            mr = QHBoxLayout()
            mr.setSpacing(6)
            mw = (inner - 6 * (len(metrics) - 1)) // len(metrics)
            for m in metrics:
                f = QFrame()
                f.setObjectName("m")
                f.setFixedWidth(mw)
                f.setStyleSheet("#m{background:#f6f8fb;border:1px solid #e3e7ee;border-radius:8px;}")
                fl = QVBoxLayout(f)
                fl.setContentsMargins(9, 5, 6, 6)
                fl.setSpacing(0)
                fl.addWidget(text_label(str(m.get("value", "")), mw - 17, 18, bold=True, max_lines=1))
                fl.addWidget(text_label(str(m.get("label", "")), mw - 17, 11, "#697386", max_lines=1))
                mr.addWidget(f)
            b.addLayout(mr)

        lines = s.get("lines") or []
        if lines:
            f = QFrame()
            f.setObjectName("ls")
            f.setStyleSheet("#ls{background:#f6f8fb;border:1px solid #e3e7ee;border-radius:8px;}")
            fl = QVBoxLayout(f)
            fl.setContentsMargins(10, 7, 10, 7)
            fl.setSpacing(5)
            lw = inner - 22
            for ln in lines:
                label = str(ln.get("label", ""))
                r = QHBoxLayout()
                r.setSpacing(6)
                w = min(130, QFontMetrics(ui_font(12)).horizontalAdvance(label) + 3) if label else 0
                if label:
                    r.addWidget(text_label(label, w, 12, "#697386", max_lines=1), 0, Qt.AlignTop)
                r.addWidget(ChipRow(str(ln.get("value", "")), lw - w - (6 if label else 0)))
                fl.addLayout(r)
                if ln.get("sub"):
                    fl.addWidget(text_label(str(ln["sub"]), lw, 12, max_lines=1))
            b.addWidget(f)

        if s.get("quote"):
            b.addWidget(text_label(str(s["quote"]), inner, 12, "#3a4456", max_lines=3))

        for d in s.get("details") or []:
            dl = level_of(d)
            if level == "acked" and dl in ("warn", "bad"):
                dl = "acked"
            text = str(d.get("text", ""))
            if dl == "ok" and text.startswith("웹앱 응답: 정상"):
                continue
            r = QHBoxLayout()
            r.setSpacing(7)
            r.addWidget(Dot(dl, 15), 0, Qt.AlignTop)
            r.addWidget(text_label(text, inner - 22, 12))
            b.addLayout(r)

    def show_overall(self, data: dict | None, error: str, hub_url: str) -> None:
        b = self._begin("#141a26", "📊", "통합 대시보드", hub_url)
        inner = self.W - 26
        if error:
            b.addWidget(text_label(error, inner, 12, LEVEL["bad"]["deep"], True))
        if not data:
            if not error:
                b.addWidget(text_label("첫 점검 중입니다. 30초쯤 걸립니다.", inner, 13))
            return
        for s in data["services"]:
            level = shown_level(s)
            r = QHBoxLayout()
            r.setSpacing(7)
            r.addWidget(Dot(level, 16))
            r.addWidget(text_label(str(s.get("name", "")), 210, 13, max_lines=1))
            r.addStretch()
            r.addWidget(text_label(LEVEL[level]["label"], 60, 12, LEVEL[level]["deep"], True, 1))
            b.addLayout(r)
        b.addWidget(text_label(f"마지막 점검 {data['checkedAt'][11:16]} · {POLL_SEC // 60}분마다 자동 갱신",
                               inner, 11, "#697386"))

    def place(self, bar: QRect, anchor_y: int, side: str, area: QRect) -> None:
        self.card.layout().activate()
        h = self.card.sizeHint().height()
        self.setFixedSize(self.W, h)
        x = bar.right() + 7 if side == "left" else bar.left() - 6 - self.W
        y = max(area.top() + 6, min(anchor_y - 24, area.bottom() - h - 6))
        self.move(x, y)
        self.show()
        self.raise_()


# ── 아이콘 바 ────────────────────────────────────────────────────────
class Bar(QWidget):
    W, TILE, GAP, TOP = 54, 38, 9, 52
    REFRESH_H, MIN_H = 30, 30              # 맨 아래 두 단추(다시 점검 · 최소화)의 높이
    TIPS = {"refresh": "지금 다시 점검", "min": "최소화 (트레이로 들어감)"}
    hovered = Signal(object)               # 'all' · 'refresh' · 'min' · 대시보드 번호 · None
    clicked = Signal(object)               # 'all' · 'refresh' · 'min' · 대시보드 번호
    moved = Signal()
    menu_wanted = Signal(QPoint)

    def __init__(self):
        super().__init__(None, overlay_flags())
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.services: list[dict] = []
        self.overall, self.count_text = "none", ""
        self.offline = self.busy = self.flash_on = False
        self.flashing: set[str] = set()
        self.hot = None
        self.press: QPoint | None = None
        self.dragging = False
        self.spin = 0
        self.resize_for(8)

    def resize_for(self, n: int) -> None:
        self.setFixedSize(self.W, self.TOP + n * (self.TILE + self.GAP) + self.REFRESH_H + self.MIN_H)

    def tile_rect(self, i: int) -> QRect:
        return QRect((self.W - self.TILE) // 2, self.TOP + i * (self.TILE + self.GAP), self.TILE, self.TILE)

    def part_at(self, pos: QPoint):
        if not self.rect().contains(pos):
            return None
        if pos.y() < self.TOP - 4:
            return "all"
        if pos.y() >= self.height() - self.MIN_H:
            return "min"
        if pos.y() >= self.height() - self.MIN_H - self.REFRESH_H:
            return "refresh"
        i = (pos.y() - self.TOP + self.GAP // 2) // (self.TILE + self.GAP)
        return i if 0 <= i < len(self.services) else None

    def anchor_y(self, part) -> int:
        return self.y() + (self.tile_rect(part).top() + 10 if isinstance(part, int) else 24)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(255, 255, 255, 45), 1))
        p.setBrush(QColor(20, 26, 38, 238))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.W - 1, self.height() - 1), 15, 15)

        # 맨 위 = 전체 상태 (여기를 잡고 끌면 자리를 옮긴다)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 70))
        p.drawRoundedRect(QRectF(self.W / 2 - 9, 6, 18, 3), 1.5, 1.5)
        draw_badge(p, QRectF(self.W / 2 - 14, 14, 28, 28), self.overall, self.count_text)

        for i, s in enumerate(self.services):
            r = QRectF(self.tile_rect(i))
            color, icon = LOOK.get(s.get("id"), LOOK_DEFAULT)
            level = "none" if self.offline else shown_level(s)
            if level in ("warn", "bad"):
                lit = s.get("id") not in self.flashing or self.flash_on
                c = QColor(LEVEL[level]["color"])
                c.setAlpha(255 if lit else 60)
                p.setPen(QPen(c, 3))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(r.adjusted(-3, -3, 3, 3), 12, 12)
            base = QColor(color)
            p.setPen(Qt.NoPen)
            p.setBrush(base.lighter(125) if self.hot == i else base)
            p.drawRoundedRect(r, 10, 10)
            p.setPen(QColor("#fff"))
            p.setFont(emoji_font(20))
            p.drawText(r, Qt.AlignCenter, icon)
            draw_badge(p, QRectF(r.right() - 11, r.bottom() - 11, 15, 15), level, ring="#141a26")

        # 최소화 단추
        y = self.height() - self.MIN_H
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 60 if self.hot == "min" else 26))
        p.drawRoundedRect(QRectF(self.W / 2 - 17, y + 2, 34, 20), 6, 6)
        p.setBrush(QColor(255, 255, 255, 255 if self.hot == "min" else 190))
        p.drawRoundedRect(QRectF(self.W / 2 - 6, y + 11, 12, 2.4), 1.2, 1.2)

        p.setPen(QColor(255, 255, 255, 235 if self.hot == "refresh" else 150))
        p.setFont(ui_font(17, True))
        p.translate(self.W / 2, y - self.REFRESH_H / 2)
        if self.busy:
            p.rotate(self.spin)
        p.drawText(QRectF(-14, -14, 28, 28), Qt.AlignCenter, "↻")

    def set_hot(self, part) -> None:
        if part != self.hot:
            self.hot = part
            self.setToolTip(self.TIPS.get(part, ""))
            self.update()
            self.hovered.emit(part)

    def mouseMoveEvent(self, e):
        if self.press is not None and e.buttons() & Qt.LeftButton:
            g = e.globalPosition().toPoint()
            if not self.dragging and (g - self.press - self.pos()).manhattanLength() > 8:
                self.dragging = True
                self.set_hot(None)
            if self.dragging:
                self.move(g - self.press)
            return
        self.set_hot(self.part_at(e.position().toPoint()))

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.press = e.position().toPoint()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton or self.press is None:
            return
        start, self.press = self.press, None
        if self.dragging:
            self.dragging = False
            self.moved.emit()
        else:
            part = self.part_at(e.position().toPoint())
            if part is not None and part == self.part_at(start):
                self.clicked.emit(part)

    def leaveEvent(self, _):
        if not self.dragging:
            self.set_hot(None)

    def contextMenuEvent(self, e):
        self.menu_wanted.emit(e.globalPos())


# ── 처음 설정 창 ─────────────────────────────────────────────────────
class SetupDialog(QDialog):
    def __init__(self, url: str = "", first: bool = True):
        super().__init__(None, Qt.Dialog | Qt.WindowStaysOnTopHint)
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(status_icon("ok"))
        self.setMinimumWidth(500)
        self.url = ""
        self.candidate = ""
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 20, 22, 18)
        v.setSpacing(10)
        title = QLabel("통합 대시보드 주소를 붙여 넣어 주세요")
        title.setFont(ui_font(17, True))
        v.addWidget(title)
        hint = QLabel("브라우저에서 통합 대시보드를 열고 주소창의 주소를 복사해 오면 됩니다.\n"
                      "script.google.com 으로 시작하고 /exec 로 끝나는 주소입니다.")
        hint.setFont(ui_font(12))
        v.addWidget(hint)
        self.edit = QLineEdit(url or normalize_url(QGuiApplication.clipboard().text()))
        self.edit.setFont(ui_font(13))
        self.edit.setPlaceholderText("https://script.google.com/…/exec")
        self.edit.setMinimumHeight(34)
        v.addWidget(self.edit)
        self.auto = QCheckBox("윈도우를 켤 때 자동으로 실행")
        self.auto.setFont(ui_font(12))
        self.auto.setChecked(True)
        self.auto.setVisible(first and FROZEN)
        v.addWidget(self.auto)
        self.msg = QLabel(" ")
        self.msg.setFont(ui_font(12))
        self.msg.setWordWrap(True)
        v.addWidget(self.msg)
        row = QHBoxLayout()
        row.addStretch()
        cancel = QPushButton("취소")
        cancel.clicked.connect(self.reject)
        self.ok = QPushButton("설치하고 시작" if first and FROZEN else "저장")
        self.ok.setDefault(True)
        self.ok.clicked.connect(self.check)
        for b in (cancel, self.ok):
            b.setFont(ui_font(13))
            b.setMinimumSize(96, 34)
            row.addWidget(b)
        v.addLayout(row)
        self.job = Job()
        self.job.done.connect(self.checked)

    def check(self) -> None:
        self.candidate = normalize_url(self.edit.text())
        if not self.candidate:
            self.msg.setText("⚠ 주소 모양이 맞지 않습니다. /exec 로 끝나는 주소인지 확인해 주세요.")
            return
        self.ok.setEnabled(False)
        self.edit.setEnabled(False)
        self.msg.setText("연결을 확인하고 있습니다. 30초쯤 걸릴 수 있습니다…")
        self.job.start(fetch_status, self.candidate)

    def checked(self, data, err) -> None:
        self.ok.setEnabled(True)
        self.edit.setEnabled(True)
        if err:
            self.msg.setText(f"⚠ 연결하지 못했습니다: {err}")
            return
        self.url = self.candidate
        self.accept()


# ── 전체 화면 감지 ────────────────────────────────────────────────────
class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


U32 = ctypes.WinDLL("user32")
U32.GetForegroundWindow.restype = wintypes.HWND
U32.MonitorFromWindow.restype = wintypes.HMONITOR
U32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
U32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
U32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
U32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
U32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]


def fullscreen_over(win_id: int) -> bool:
    """맨 앞 창이 win_id 창과 같은 모니터를 꽉 채우고 있는지 (동영상·게임 전체 화면)"""
    hwnd = U32.GetForegroundWindow()
    if not hwnd:
        return False
    name = ctypes.create_unicode_buffer(64)
    U32.GetClassNameW(hwnd, name, 64)
    if name.value in ("Progman", "WorkerW", "Shell_TrayWnd", "XamlExplorerHostIslandWindow"):
        return False
    # 최대화한 보통 창은 제목 줄 스타일이 있다 → 작업 표시줄 없는 모니터에서 전체 화면으로 잘못 보지 않게 뺀다
    if U32.GetWindowLongW(hwnd, -16) & 0x00C00000 == 0x00C00000:
        return False
    mon = U32.MonitorFromWindow(hwnd, 2)
    if mon != U32.MonitorFromWindow(win_id, 2):
        return False
    r, mi = wintypes.RECT(), MONITORINFO()
    mi.cbSize = ctypes.sizeof(mi)
    U32.GetWindowRect(hwnd, ctypes.byref(r))
    U32.GetMonitorInfoW(mon, ctypes.byref(mi))
    m = mi.rcMonitor
    return r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom


# ── 본체 ─────────────────────────────────────────────────────────────
class Widget(QObject):
    def __init__(self, cfg: dict):
        super().__init__()
        self.cfg = cfg
        self.data: dict | None = None
        self.error = ""
        self.fails = 0
        self.busy = False
        self.told: dict[str, str] = {}      # 대시보드별로 마지막에 알린 단계
        self.pending: dict[str, int] = {}   # '확인 필요' 가 몇 번째 이어지는지
        self.alarm: set[str] = set()        # 트레이를 깜빡이게 하는 문제 (풀리거나 누군가 확인할 때까지)
        self.acked: set[str] = set()        # 서버에 '확인함' 으로 적혀 있던 문제
        self.toast_url = ""
        self.tucked = False
        self.covered = False
        self.left_at = time.monotonic()

        self.bar = Bar()
        self.fly = Flyout()
        self.fly.open_url.connect(self.open_url)
        self.fly.ack.connect(self.mute)
        self.bar.hovered.connect(self.on_hover)
        self.bar.clicked.connect(self.on_click)
        self.bar.moved.connect(self.on_moved)
        self.slide = QPropertyAnimation(self.bar, b"pos", self)
        self.slide.setDuration(160)
        self.slide.setEasingCurve(QEasingCurve.OutCubic)

        self.tray_icons = (status_icon("none"), status_icon("none"))   # 평소 · 깜빡일 때
        self.tray = QSystemTrayIcon(self.tray_icons[0])
        self.menu = self.build_menu()
        self.tray.setContextMenu(self.menu)
        self.tray_now = None
        self.tray.activated.connect(self.on_tray)
        self.tray.messageClicked.connect(self.on_toast_click)
        self.tray.show()
        self.bar.menu_wanted.connect(self.on_menu)

        self.job = Job()
        self.job.done.connect(self.on_status)
        self.ack_job = Job()
        self.ack_job.done.connect(self.on_ack)
        self.upd_job = Job()
        self.upd_job.done.connect(self.on_update)
        self.upd_manual = self.upd_busy = False

        self.poll = QTimer(self)
        self.poll.setSingleShot(True)
        self.poll.timeout.connect(self.refresh)
        self.tick = QTimer(self)
        self.tick.timeout.connect(self.on_tick)
        self.tick.start(120)
        self.ticks = 0
        self.upd = QTimer(self)
        self.upd.timeout.connect(self.check_update)

        app = QGuiApplication.instance()
        for sc in app.screens():
            self.watch_screen(sc)
        app.screenAdded.connect(self.watch_screen)
        app.screenRemoved.connect(lambda _: QTimer.singleShot(500, self.place_bar))

        self.render()
        self.place_bar()
        self.apply_visible()
        self.refresh()
        if FROZEN:
            self.upd.start(UPDATE_EVERY_MS)
            QTimer.singleShot(20_000, self.check_update)

    # 메뉴
    def build_menu(self) -> QMenu:
        m = QMenu()
        m.setFont(ui_font(13))

        def add(text, fn, checked=None):
            a = QAction(text, m)
            if checked is not None:
                a.setCheckable(True)
                a.setChecked(checked)
                a.toggled.connect(fn)
            else:
                a.triggered.connect(lambda _=False: fn())
            m.addAction(a)
            return a
        add("통합 대시보드 열기", lambda: self.open_url(self.cfg["url"]))
        add("지금 다시 점검", lambda: self.refresh(True))
        self.act_mute = add("확인 (모든 PC 깜빡임 끄기)", self.mute)
        self.act_mute.setEnabled(False)
        m.addSeparator()
        self.act_visible = add("아이콘 바 보이기", lambda on: self.set_opt("visible", on), self.cfg["visible"])
        self.act_autohide = add("가장자리에 자동 숨김", lambda on: self.set_opt("autohide", on), self.cfg["autohide"])
        side = m.addMenu("바 위치")
        side.setFont(m.font())
        group = QActionGroup(side)
        self.act_side = {}
        for key, text in (("left", "왼쪽"), ("right", "오른쪽")):
            a = side.addAction(text)
            a.setCheckable(True)
            a.setChecked(self.cfg["side"] == key)
            a.triggered.connect(lambda _=False, k=key: self.set_opt("side", k))
            group.addAction(a)
            self.act_side[key] = a
        m.addSeparator()
        add("이상이 생기면 알림", lambda on: self.set_opt("notify", on), self.cfg["notify"])
        if FROZEN:
            add("윈도우 시작 시 자동 실행", autostart_set, autostart_get())
        add("연결 주소 바꾸기…", self.change_url)
        if FROZEN:
            add(f"업데이트 확인 (지금 v{VERSION})", lambda: self.check_update(True))
        m.addSeparator()
        add("종료", QApplication.quit)
        return m

    def on_menu(self, pos: QPoint) -> None:
        self.hide_fly()
        # 바는 입력 초점을 받지 않아서, 메뉴를 앞으로 가져와야 바깥을 눌렀을 때 닫힌다
        U32.SetForegroundWindow(wintypes.HWND(int(self.menu.winId())))
        self.menu.popup(pos)
        self.menu.activateWindow()

    def set_opt(self, key: str, value) -> None:
        self.cfg[key] = value
        if key == "visible" and not value:
            self.bar.flashing.clear()       # 바를 보고 나서 넣은 것이니 바의 깜빡임은 멈춘다 (트레이는 계속)
        save_config(self.cfg)
        self.tucked = False
        self.left_at = time.monotonic()
        self.place_bar()
        self.apply_visible()

    def change_url(self) -> None:
        d = SetupDialog(self.cfg["url"], first=False)
        if d.exec() == QDialog.Accepted:
            self.cfg["url"] = d.url
            save_config(self.cfg)
            self.refresh()

    def open_url(self, url: str) -> None:
        if str(url).startswith("https://"):
            self.hide_fly()
            QDesktopServices.openUrl(QUrl(url))

    def on_tray(self, reason) -> None:
        if reason == QSystemTrayIcon.Trigger:
            self.act_visible.toggle()

    def on_toast_click(self) -> None:
        self.bar.flashing.clear()
        self.open_url(self.toast_url)

    def mute(self, only: str = "") -> None:
        """지금 있는 문제(only 를 주면 그것만)를 확인한 것으로 서버에 적어 모든 PC 의 깜빡임을 끈다.
        이 PC 는 바로, 다른 PC 는 다음 점검 때 꺼진다. 새 문제가 생기거나 더 나빠지면 다시 깜빡인다."""
        todo = [(str(s.get("id")), level_of(s)) for s in unacked(self.bar.services) if only in ("", s.get("id"))]
        if not todo:
            return
        for sid, level in todo:
            self.told[sid] = level          # 저장이 끝나기 전에 온 점검 결과로 다시 깜빡이지 않게
            self.alarm.discard(sid)
            self.bar.flashing.discard(sid)
        self.bar.update()
        self.paint_tray()
        self.ack_job.start(send_ack, self.cfg["url"], todo)

    def on_ack(self, done, err) -> None:
        if err:
            log(f"확인 저장 실패: {err}")
            self.say("확인을 저장하지 못해 이 PC 의 깜빡임만 껐습니다. 잠시 뒤 다시 눌러 주세요.",
                     QSystemTrayIcon.Warning)
            return
        for s in self.bar.services:
            if s.get("id") in done and level_of(s) in ("warn", "bad"):
                s["ackedAt"] = done[s["id"]]
        self.render()
        if self.fly.isVisible() and self.fly.key is not None:
            self.draw_fly(self.fly.key)

    def paint_tray(self) -> None:
        """문제가 풀릴 때까지 트레이 아이콘을 깜빡인다. 바의 아이콘과 달리 마우스를 올려도 멈추지 않는다."""
        self.act_mute.setEnabled(not self.bar.offline and bool(unacked(self.bar.services)))
        blink = self.alarm and self.bar.overall in ("warn", "bad") and not self.bar.flash_on
        icon = self.tray_icons[1 if blink else 0]
        if icon is not self.tray_now:
            self.tray_now = icon
            self.tray.setIcon(icon)

    def minimize(self) -> None:
        self.act_visible.setChecked(False)
        if not self.cfg["min_told"]:        # 어디로 갔는지 처음 한 번만 알려 준다
            self.cfg["min_told"] = True
            save_config(self.cfg)
            self.say("트레이로 들어갔습니다. 트레이 아이콘을 누르면 다시 나옵니다.")

    def show_again(self) -> None:
        self.act_visible.setChecked(True)
        self.tucked = False
        self.left_at = time.monotonic()
        self.place_bar()
        self.apply_visible()

    # 자리
    def watch_screen(self, sc) -> None:
        sc.availableGeometryChanged.connect(lambda _: QTimer.singleShot(300, self.place_bar))

    def screen(self):
        # 같은 모델 모니터를 여러 대 쓰면 이름이 같다 → 자리까지 맞는 것을 먼저 고른다
        named = [s for s in QGuiApplication.screens() if s.name() == self.cfg["screen"]]
        exact = [s for s in named if [s.geometry().x(), s.geometry().y()] == self.cfg["screen_at"]]
        return (exact or named or [QGuiApplication.primaryScreen()])[0]

    def home_pos(self) -> QPoint:
        a = self.screen().availableGeometry()
        room = max(0, a.height() - self.bar.height())
        y = a.top() + round(room * min(1.0, max(0.0, float(self.cfg["y"]))))
        x = a.left() + 4 if self.cfg["side"] == "left" else a.right() - self.bar.width() - 3
        return QPoint(x, y)

    def tuck_pos(self) -> QPoint:
        a, h = self.screen().availableGeometry(), self.home_pos()
        return QPoint(a.left() - self.bar.width() + 6 if self.cfg["side"] == "left" else a.right() - 5, h.y())

    def place_bar(self) -> None:
        if self.bar.dragging:
            return
        self.slide.stop()
        self.bar.move(self.tuck_pos() if self.tucked else self.home_pos())

    def on_moved(self) -> None:
        """끌어다 놓으면 가까운 쪽 가장자리에 붙는다."""
        c = self.bar.geometry().center()
        sc = QGuiApplication.screenAt(c) or self.screen()
        a = sc.availableGeometry()
        room = max(1, a.height() - self.bar.height())
        side = "left" if c.x() < a.center().x() else "right"
        self.cfg.update(screen=sc.name(), screen_at=[sc.geometry().x(), sc.geometry().y()], side=side,
                        y=min(1.0, max(0.0, (self.bar.y() - a.top()) / room)))
        save_config(self.cfg)
        self.act_side[side].setChecked(True)
        self.place_bar()

    def apply_visible(self) -> None:
        show = self.cfg["visible"] and not self.covered
        if show != self.bar.isVisible():
            self.bar.setVisible(show)
        if not show:
            self.bar.set_hot(None)
            self.hide_fly()

    def slide_to(self, tucked: bool) -> None:
        if self.tucked == tucked:
            return
        self.tucked = tucked
        self.slide.stop()
        self.slide.setEndValue(self.tuck_pos() if tucked else self.home_pos())
        self.slide.start()

    # 주기 작업: 카드 닫기, 자동 숨김, 전체 화면 감지, 깜빡임
    def on_tick(self) -> None:
        self.ticks += 1
        pos = QCursor.pos()
        on_bar = self.bar.isVisible() and self.bar.geometry().adjusted(-4, 0, 4, 0).contains(pos)
        on_fly = self.fly.isVisible() and self.fly.geometry().adjusted(-10, -4, 10, 4).contains(pos)
        trouble = self.bar.overall in ("warn", "bad")
        now = time.monotonic()
        if on_bar or on_fly or self.menu.isVisible() or self.bar.dragging:
            self.left_at = now
        elif self.fly.isVisible() and now - self.left_at > 0.25:
            self.hide_fly()
        if on_bar or trouble:               # 문제가 있을 때는 숨기지 않는다
            self.slide_to(False)
        elif self.cfg["autohide"] and now - self.left_at > 0.8:
            self.slide_to(True)
        if self.bar.busy:
            self.bar.spin = (self.bar.spin + 30) % 360
            self.bar.update()
        if self.ticks % 5 == 0 and (self.bar.flashing or self.alarm):
            self.bar.flash_on = not self.bar.flash_on
            self.bar.update()
            self.paint_tray()
        if self.ticks % 8 == 0:
            covered = fullscreen_over(int(self.bar.winId()))
            if covered != self.covered:
                self.covered = covered
                self.apply_visible()

    # 펼침 카드
    def on_hover(self, part) -> None:
        if part is None or part in ("refresh", "min"):
            return                          # 닫는 것은 on_tick 이 조금 늦게 한다(카드로 건너갈 시간)
        if self.bar.dragging or self.menu.isVisible():
            return
        if isinstance(part, int):
            self.bar.flashing.discard(self.bar.services[part].get("id"))   # 봤으면 바의 깜빡임 멈춤
        self.draw_fly(part)

    def draw_fly(self, part) -> None:
        self.fly.key = part
        if isinstance(part, int) and self.data and part < len(self.data["services"]):
            stale = f"연결이 끊겨 {self.data['checkedAt'][11:16]} 점검 결과를 보여 줍니다" if self.bar.offline else ""
            self.fly.show_service(self.data["services"][part], stale)
        else:
            self.fly.show_overall(self.data, self.error, self.cfg["url"])
        self.fly.place(QRect(self.home_pos(), self.bar.size()), self.bar.anchor_y(part), self.cfg["side"],
                       self.screen().availableGeometry())

    def hide_fly(self) -> None:
        self.fly.hide()
        self.fly.key = None

    def on_click(self, part) -> None:
        if part == "refresh":
            self.refresh(True)
        elif part == "min":
            self.minimize()
        elif part == "all":
            self.open_url(self.cfg["url"])
        elif self.data and part < len(self.data["services"]):
            self.open_url(self.data["services"][part].get("url", ""))

    # 상태 받기
    def refresh(self, force: bool = False) -> None:
        if self.busy:
            return
        self.busy = self.bar.busy = True
        self.poll.stop()
        self.job.start(fetch_status, self.cfg["url"], force)

    def on_status(self, data, err) -> None:
        self.busy = self.bar.busy = False
        if err:
            self.fails += 1
            self.error = f"상태를 받아 오지 못했습니다: {err}"
            log(f"점검 실패 {self.fails}회째: {err}")
            if self.fails == OFFLINE_AFTER:
                self.toast("통합 대시보드에 연결되지 않음", "인터넷 연결을 확인해 주세요. 계속 다시 시도합니다.",
                           self.cfg["url"], QSystemTrayIcon.Warning)
        else:
            self.fails, self.error, self.data = 0, "", data
            self.notify_changes(data["services"])
        self.render()
        if self.fly.isVisible() and self.fly.key is not None:
            self.draw_fly(self.fly.key)
        self.poll.start((RETRY_SEC if err else POLL_SEC) * 1000)

    def notify_changes(self, services: list[dict]) -> None:
        """이상은 바로, 확인 필요는 두 번 이어질 때 알린다(잠깐 스치는 것은 무시)."""
        news = []
        for s in services:
            sid, level = s.get("id"), level_of(s)
            if level == "none":
                continue
            if s.get("ackedAt"):            # 누군가 확인했다 → 알리지도 깜빡이지도 않는다
                self.acked.add(sid)
                self.told[sid] = level
                self.pending.pop(sid, None)
                self.alarm.discard(sid)
                self.bar.flashing.discard(sid)
                continue
            if sid in self.acked:
                self.acked.discard(sid)
                if level != "ok":           # 점검 사이에 풀렸다가 다시 생겼거나 더 나빠졌다 → 새 문제로 본다
                    self.told.pop(sid, None)
            prev = self.told.get(sid, "ok")
            if level == "warn":
                self.pending[sid] = self.pending.get(sid, 0) + 1
                if prev == "ok" and self.pending[sid] < 2:
                    continue
            else:
                self.pending.pop(sid, None)
            if level == prev:
                continue
            self.told[sid] = level
            if level == "ok":
                self.bar.flashing.discard(sid)
                self.alarm.discard(sid)
            elif not (prev == "bad" and level == "warn"):   # 나아진 것으로는 다시 깜빡이지 않는다
                self.bar.flashing.add(sid)
                self.alarm.add(sid)
            news.append(s)
        if not news:
            return
        worst = max(news, key=lambda s: ("ok", "warn", "bad").index(s["level"]))
        text = "\n".join(f"[{LEVEL[s['level']]['label']}] {s.get('name')} — {s.get('summary') or ''}" for s in news[:4])
        title = {"ok": "다시 정상으로 돌아왔습니다", "warn": "확인이 필요합니다", "bad": "이상이 생겼습니다"}[worst["level"]]
        icon = {"ok": QSystemTrayIcon.Information, "warn": QSystemTrayIcon.Warning, "bad": QSystemTrayIcon.Critical}
        self.toast(title, text, worst.get("url", "") if len(news) == 1 else self.cfg["url"], icon[worst["level"]])

    def toast(self, title: str, text: str, url: str, icon) -> None:
        if self.cfg["notify"]:
            self.toast_url = url
            self.tray.showMessage(title, text, icon, 10_000)

    def render(self) -> None:
        b = self.bar
        b.offline = self.fails >= OFFLINE_AFTER
        b.overall = overall_of(self.data, b.offline)
        b.services = self.data["services"] if self.data else [{"id": k} for k in LOOK]
        problems = unacked(b.services)
        known = sum(shown_level(s) == "acked" for s in b.services)
        b.count_text = str(len(problems)) if b.overall in ("warn", "bad") else ""
        h = b.height()
        b.resize_for(len(b.services))
        if b.height() != h:
            self.place_bar()
        b.update()
        self.tray_icons = (status_icon(b.overall, b.count_text), status_icon(b.overall, b.count_text, True))
        self.paint_tray()
        if b.offline:
            tip = "연결 안 됨"
        elif not self.data:
            tip = "첫 점검 중"
        elif problems:
            tip = "\n".join(f"[{LEVEL[s['level']]['label']}] {s.get('name')}" for s in problems)
        else:
            tip = f"새 문제 없음 (확인한 문제 {known}건)" if known else f"{len(b.services)}개 모두 정상"
        when = f" · {self.data['checkedAt'][11:16]}" if self.data else ""
        self.tray.setToolTip(f"통합 대시보드{when}\n{tip}"[:127])

    # 업데이트
    def check_update(self, manual: bool = False) -> None:
        if self.upd_busy:
            return
        self.upd_busy, self.upd_manual = True, manual
        self.upd_job.start(download_update)

    def on_update(self, ver, err) -> None:
        self.upd_busy = False
        if err:
            log(f"업데이트 확인 실패: {err}")
            if self.upd_manual:
                self.say(f"업데이트를 확인하지 못했습니다: {err}", QSystemTrayIcon.Warning)
        elif ver:
            log(f"업데이트 v{VERSION} → v{ver}")
            if SERVER:
                SERVER.close()              # 새로 뜨는 쪽이 '이미 실행 중' 으로 보지 않게
            spawn(INSTALLED_EXE, "--updated")
            QApplication.quit()
        elif self.upd_manual:
            self.say(f"이미 최신 버전입니다 (v{VERSION})")

    def say(self, text: str, icon=QSystemTrayIcon.Information) -> None:
        self.toast_url = ""
        self.tray.showMessage(APP_NAME, text, icon)


SERVER: QLocalServer | None = None


def serve(app: QApplication, widget: Widget) -> None:
    global SERVER
    SERVER = QLocalServer()
    SERVER.setSocketOptions(QLocalServer.UserAccessOption)

    def incoming():
        s = SERVER.nextPendingConnection()
        if s.bytesAvailable() or s.waitForReadyRead(1000):
            cmd = bytes(s.readAll()).decode(errors="replace")
            if cmd == "quit":
                SERVER.close()
                app.quit()
            elif cmd == "show":
                widget.show_again()
    SERVER.newConnection.connect(incoming)
    if not SERVER.listen(SERVER_NAME):
        log(f"중복 실행 확인용 통로를 열지 못함: {SERVER.errorString()}")


def main() -> int:
    register_app_name()
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(AUMID)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_ID)
    app.setApplicationDisplayName(APP_NAME)
    app.setWindowIcon(status_icon("ok"))
    app.setQuitOnLastWindowClosed(False)

    if "--uninstall" in sys.argv:
        if QMessageBox.question(None, APP_NAME, "위젯을 이 PC에서 지울까요?") == QMessageBox.Yes:
            uninstall_self()
        return 0

    cfg = load_config()
    installed = FROZEN and Path(sys.executable).resolve() == INSTALLED_EXE.resolve()

    if (installed or not FROZEN) and ask_running("show"):
        return 0

    if not normalize_url(cfg["url"]):
        d = SetupDialog()
        if d.exec() != QDialog.Accepted:
            return 0
        cfg["url"] = d.url
        save_config(cfg)
        if FROZEN:
            autostart_set(d.auto.isChecked())

    if FROZEN and not installed:
        try:
            install_self()
            spawn(INSTALLED_EXE)
        except Exception as e:
            log(f"설치 실패: {e}")
            QMessageBox.critical(None, APP_NAME, f"설치하지 못했습니다.\n\n{e}")
            return 1
        return 0

    if installed:
        clean_old_exe()
        try:
            register_uninstall()            # 업데이트 뒤 버전 표시를 맞춘다
        except OSError as e:
            log(f"프로그램 목록 등록 실패: {e}")
    log(f"시작 v{VERSION}")
    widget = Widget(cfg)
    serve(app, widget)
    if "--updated" in sys.argv:
        widget.say(f"v{VERSION} 으로 업데이트했습니다")
    code = app.exec()
    widget.tray.hide()
    log("종료")
    return code


if __name__ == "__main__":
    sys.exit(main())
