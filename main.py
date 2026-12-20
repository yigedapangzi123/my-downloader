import sys
import os
import re
import time
import uuid
import threading
from pathlib import Path
from urllib.parse import urlparse, unquote
from concurrent.futures import ThreadPoolExecutor

import requests
import yt_dlp

from PySide6.QtCore import Qt, QThread, Signal, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QLineEdit, QComboBox, QFileDialog,
    QMessageBox, QProgressBar, QTableWidget, QTableWidgetItem,
    QHeaderView, QAbstractItemView, QFrame, QSpinBox
)

APP_NAME = "FluxDown"
DEFAULT_DIR = Path.home() / "Downloads" / APP_NAME
DEFAULT_DIR.mkdir(parents=True, exist_ok=True)

CHROME_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"

STYLE = """
QWidget {
    background-color: #10131B;
    color: #E8ECF5;
    font-size: 14px;
}
QFrame#sidebar {
    background-color: #171C28;
    border-radius: 14px;
}
QFrame#panel {
    background-color: #171C28;
    border: 1px solid #242D40;
    border-radius: 14px;
}
QLabel { background: transparent; }
QLabel#logo { color: #729BFF; font-size: 26px; font-weight: bold; }
QLabel#title { color: #FFFFFF; font-size: 25px; font-weight: bold; }
QLabel#subtitle { color: #8B98B2; font-size: 13px; }
QLabel#stat { color: #6FA4FF; font-size: 23px; font-weight: bold; }
QPushButton {
    background-color: #252D40;
    color: #E8ECF5;
    border-radius: 8px;
    padding: 10px 15px;
}
QPushButton:hover { background-color: #34425D; }
QPushButton#primary { background-color: #386DF5; color: white; font-weight: bold; }
QPushButton#primary:hover { background-color: #5082FF; }
QPushButton#danger { background-color: #402632; color: #FF8C9E; }
QPushButton#menu {
    background-color: transparent;
    color: #9FABBF;
    text-align: left;
    padding: 12px;
}
QPushButton#menu:hover { background-color: #26334D; color: white; }
QPushButton#menu:checked { background-color: #233763; color: #8EB2FF; }
QLineEdit, QComboBox, QSpinBox {
    background-color: #202738;
    color: #F0F3FA;
    border: 1px solid #313D55;
    border-radius: 8px;
    padding: 9px;
}
QLineEdit:focus { border: 1px solid #5487FF; }
QTableWidget {
    background-color: #171C28;
    border: 1px solid #283248;
    border-radius: 10px;
    gridline-color: #252F42;
}
QProgressBar {
    background-color: #293449;
    color: white;
    border-radius: 6px;
    text-align: center;
    max-height: 18px;
}
QProgressBar::chunk { background-color: #3976FA; border-radius: 6px; }
"""

def format_size(size):
    if size is None or size < 0: return "--"
    v = float(size)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if v < 1024: return f"{v:.2f} {u}"
        v /= 1024
    return f"{v:.2f} PB"

def format_speed(speed):
    if not speed or speed <= 0: return "--"
    return format_size(speed) + "/s"

def safe_filename(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return (name or "download")[:150]

def is_youtube(url):
    host = (urlparse(url).hostname or "").lower()
    return host in ("youtu.be", "youtube.com") or host.endswith(".youtube.com")

class DownloadPaused(Exception):
    pass

class DownloadWorker(QThread):
    progress = Signal(str, int, float, str)
    title_changed = Signal(str, str)
    status_changed = Signal(str, str)
    result = Signal(str, str, str)

    def __init__(self, task):
        super().__init__()
        self.task = dict(task)
        self.task_id = task["id"]
        self.stop_event = threading.Event()
        self.downloaded_bytes = 0
        self.total_bytes = 0
        self.lock = threading.Lock()

    def pause(self):
        self.stop_event.set()

    def check_pause(self):
        if self.stop_event.is_set():
            raise DownloadPaused()

    def run(self):
        try:
            self.check_pause()
            if self.task["mode"] == "普通文件":
                self.download_multithread()
            else:
                self.download_youtube_boosted()
            self.result.emit(self.task_id, "已完成", "")
        except DownloadPaused:
            self.result.emit(self.task_id, "已暂停", "")
        except Exception as exc:
            self.result.emit(self.task_id, "已暂停" if self.stop_event.is_set() else "下载失败", str(exc))

    # ================= IDM 级多线程分块下载引擎 =================
    def download_multithread(self):
        task = self.task
        url = task["url"]
        folder = Path(task["folder"])
        folder.mkdir(parents=True, exist_ok=True)
        filename = task["filename"]
        target = folder / filename

        self.title_changed.emit(self.task_id, filename)
        self.status_changed.emit(self.task_id, "探测服务器分片能力...")

        sess = requests.Session()
        headers = {"User-Agent": CHROME_UA, "Accept-Encoding": "identity"}

        # 探测是否支持分片与总大小
        try:
            resp = sess.head(url, headers=headers, timeout=15, allow_redirects=True)
            self.total_bytes = int(resp.headers.get("Content-Length", 0))
            accept_ranges = resp.headers.get("Accept-Ranges", "").lower() == "bytes"
        except Exception:
            self.total_bytes = 0
            accept_ranges = False

        threads = task.get("threads", 16)

        # 如果不支持 Range 或文件极小，降级为高速单连接
        if not accept_ranges or self.total_bytes < 1024 * 1024:
            self.status_changed.emit(self.task_id, "单通道满速拉取中...")
            with sess.get(url, headers=headers, stream=True, timeout=20) as r:
                r.raise_for_status()
                with open(target, "wb") as f:
                    for chunk in r.iter_content(chunk_size=256*1024):
                        self.check_pause()
                        if chunk:
                            f.write(chunk)
                            self.downloaded_bytes += len(chunk)
                            self.progress.emit(self.task_id, 50, 0.0, format_size(self.downloaded_bytes))
            return

        # 开启多线程 IDM 模式
        self.status_changed.emit(self.task_id, f"已开启 {threads} 线程极速并发...")
        
        # 预分配空间
        with open(target, "wb") as f:
            f.truncate(self.total_bytes)

        chunk_size = self.total_bytes // threads
        tasks = []
        start_time = time.time()

        def _worker_chunk(start, end):
            r_headers = headers.copy()
            r_headers["Range"] = f"bytes={start}-{end}"
            with requests.get(url, headers=r_headers, stream=True, timeout=30) as r:
                r.raise_for_status()
                with open(target, "r+b") as fp:
                    fp.seek(start)
                    for chunk in r.iter_content(chunk_size=128*1024):
                        self.check_pause()
                        if chunk:
                            fp.write(chunk)
                            with self.lock:
                                self.downloaded_bytes += len(chunk)
                                elapsed = time.time() - start_time
                                spd = (self.downloaded_bytes / elapsed) if elapsed > 0 else 0
                                pct = min(99, int(self.downloaded_bytes * 100 / self.total_bytes))
                                sz_str = f"{format_size(self.downloaded_bytes)} / {format_size(self.total_bytes)}"
                                self.progress.emit(self.task_id, pct, spd, sz_str)

        with ThreadPoolExecutor(max_workers=threads) as executor:
            for i in range(threads):
                s = i * chunk_size
                e = self.total_bytes - 1 if i == threads - 1 else (s + chunk_size - 1)
                tasks.append(executor.submit(_worker_chunk, s, e))
            for f in tasks:
                f.result()

        self.progress.emit(self.task_id, 100, 0.0, format_size(self.total_bytes))

    # ================= YouTube 破除限速下载引擎 =================
    def download_youtube_boosted(self):
        task = self.task
        folder = Path(task["folder"])
        folder.mkdir(parents=True, exist_ok=True)
        self.status_changed.emit(self.task_id, "正在破除 YouTube 码率限速...")

        def hook(d):
            self.check_pause()
            if d['status'] == 'downloading':
                info = d.get('info_dict', {})
                if info.get('title'):
                    self.title_changed.emit(self.task_id, info['title'])
                dl = d.get('downloaded_bytes', 0)
                tot = d.get('total_bytes') or d.get('total_bytes_estimate', 0)
                spd = d.get('speed', 0) or 0
                pct = min(99, int(dl * 100 / tot)) if tot else 0
                self.status_changed.emit(self.task_id, f"极速拉取中... [{pct}%]")
                sz_str = f"{format_size(dl)} / {format_size(tot)}"
                self.progress.emit(self.task_id, pct, float(spd), sz_str)
            elif d['status'] == 'finished':
                self.status_changed.emit(self.task_id, "视频流封装中...")

        ydl_opts = {
            'outtmpl': str(folder / '%(title).150B [%(id)s].%(ext)s'),
            'noplaylist': True,
            'continuedl': True,
            'progress_hooks': [hook],
            'concurrent_fragment_downloads': task.get("threads", 16),
            'http_chunk_size': 10485760,  # 关键：10MB 强制分片突破油管限速
            'buffersize': 1024 * 1024,
            'user_agent': CHROME_UA,
            'quiet': True,
        }

        quality = task.get("quality", "最佳画质")
        if task["mode"] == "原始音频":
            ydl_opts['format'] = 'bestaudio/best'
        else:
            if quality == "最佳画质":
                ydl_opts['format'] = 'bestvideo+bestaudio/best'
            else:
                ydl_opts['format'] = f'bestvideo[height<={quality}]+bestaudio/best[height<={quality}]'
            ydl_opts['merge_output_format'] = 'mp4'

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            self.check_pause()
            info = ydl.extract_info(task["url"], download=True)
            self.title_changed.emit(self.task_id, info.get("title", "视频已完成"))

class FluxDown(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("FluxDown v0.2.0 · IDM级多线程极速下载器")
        self.resize(1260, 780)
        self.tasks = {}
        self.workers = {}
        self.max_active = 4
        self.current_filter = "全部任务"
        self.menu_buttons = {}
        self.closing = False
        self.create_ui()

    def create_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(18)

        # 侧边栏
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(200)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(15, 20, 15, 20)
        side.setSpacing(10)

        logo = QLabel("⚡ FluxDown")
        logo.setObjectName("logo")
        side.addWidget(logo)
        subtitle = QLabel("IDM 级极速版 v0.2.0")
        subtitle.setObjectName("subtitle")
        side.addWidget(subtitle)
        side.addSpacing(25)

        for key, text in [("全部任务", "▣  全部任务"), ("下载中", "↓  下载中"), ("已暂停", "Ⅱ  已暂停"), ("已完成", "✓  已完成"), ("下载失败", "×  下载失败")]:
            btn = QPushButton(text)
            btn.setObjectName("menu")
            btn.setCheckable(True)
            btn.clicked.connect(lambda ch=False, k=key: self.apply_filter(k))
            self.menu_buttons[key] = btn
            side.addWidget(btn)
        self.menu_buttons["全部任务"].setChecked(True)

        side.addStretch()
        root.addWidget(sidebar)

        # 工作区
        workspace = QVBoxLayout()
        title = QLabel("下载加速中心")
        title.setObjectName("title")
        workspace.addWidget(title)

        # 统计卡片
        stats = QHBoxLayout()
        self.speed_lbl = self.add_stat(stats, "实时总速度")
        self.active_lbl = self.add_stat(stats, "并发连接任务")
        self.total_lbl = self.add_stat(stats, "总任务数")
        workspace.addLayout(stats)

        # 输入控制面板
        panel = QFrame()
        panel.setObjectName("panel")
        form = QVBoxLayout(panel)
        
        row1 = QHBoxLayout()
        self.url = QLineEdit()
        self.url.setPlaceholderText("粘贴普通下载链接、YouTube 链接或网盘直链...")
        row1.addWidget(self.url)
        paste_btn = QPushButton("粘贴")
        paste_btn.clicked.connect(lambda: self.url.setText(QApplication.clipboard().text().strip()))
        row1.addWidget(paste_btn)
        form.addLayout(row1)

        row2 = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItems(["自动识别", "普通文件", "YouTube 视频", "原始音频"])
        row2.addWidget(self.mode)

        self.quality = QComboBox()
        self.quality.addItems(["最佳画质", "1080", "720", "480"])
        row2.addWidget(self.quality)

        row2.addWidget(QLabel("并发线程数:"))
        self.thread_spin = QSpinBox()
        self.thread_spin.setRange(1, 32)
        self.thread_spin.setValue(16)  # 默认开启 16 线程 IDM 模式！
        row2.addWidget(self.thread_spin)

        self.folder = QLineEdit(str(DEFAULT_DIR))
        row2.addWidget(self.folder, 1)
        browse_btn = QPushButton("选择目录")
        browse_btn.clicked.connect(self.choose_dir)
        row2.addWidget(browse_btn)

        dl_btn = QPushButton("＋ 满速下载")
        dl_btn.setObjectName("primary")
        dl_btn.clicked.connect(self.add_task)
        row2.addWidget(dl_btn)
        form.addLayout(row2)
        workspace.addWidget(panel)

        # 控制条
        toolbar = QHBoxLayout()
        for t, a in [("▶ 继续", self.resume_sel), ("Ⅱ 暂停", self.pause_sel), ("全部暂停", self.pause_all), ("打开目录", self.open_dir), ("错误详情", self.show_err)]:
            b = QPushButton(t)
            b.clicked.connect(a)
            toolbar.addWidget(b)
        toolbar.addStretch()
        del_btn = QPushButton("删除任务")
        del_btn.setObjectName("danger")
        del_btn.clicked.connect(self.del_sel)
        toolbar.addWidget(del_btn)
        workspace.addLayout(toolbar)

        # 表格
        self.table = QTableWidget()
        self.table.setColumnCount(6)
        self.table.setHorizontalHeaderLabels(["文件名称", "类型", "文件大小", "下载进度", "实时速度", "状态"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setShowGrid(False)
        workspace.addWidget(self.table, 1)

        root.addLayout(workspace, 1)

    def add_stat(self, layout, title):
        f = QFrame()
        f.setObjectName("panel")
        l = QVBoxLayout(f)
        t = QLabel(title); t.setObjectName("subtitle")
        v = QLabel("0"); v.setObjectName("stat")
        l.addWidget(t); l.addWidget(v)
        layout.addWidget(f)
        return v

    def choose_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择下载路径", self.folder.text())
        if d: self.folder.setText(d)

    def add_task(self):
        u = self.url.text().strip()
        if not u: return
        tid = uuid.uuid4().hex
        m = self.mode.currentText()
        if m == "自动识别":
            m = "YouTube 视频" if is_youtube(u) else "普通文件"
        
        parsed = urlparse(u)
        fname = safe_filename(unquote(Path(parsed.path).name) or f"download-{tid[:8]}")
        row = self.table.rowCount()
        self.table.insertRow(row)

        task = {
            "id": tid, "url": u, "folder": self.folder.text(), "filename": fname,
            "mode": m, "quality": self.quality.currentText(), "threads": self.thread_spin.value(),
            "status": "等待中", "speed": 0, "error": "", "row": row
        }
        self.tasks[tid] = task

        item = QTableWidgetItem(fname if m == "普通文件" else "等待解析视频...")
        item.setData(Qt.UserRole, tid)
        self.table.setItem(row, 0, item)
        self.table.setItem(row, 1, QTableWidgetItem(m))
        self.table.setItem(row, 2, QTableWidgetItem("--"))

        bar = QProgressBar()
        bar.setValue(0)
        self.table.setCellWidget(row, 3, bar)
        self.table.setItem(row, 4, QTableWidgetItem("--"))
        self.table.setItem(row, 5, QTableWidgetItem("等待中"))

        self.url.clear()
        self.schedule()

    def schedule(self):
        for tid, t in self.tasks.items():
            if len(self.workers) >= self.max_active: break
            if t["status"] != "等待中" or tid in self.workers: continue
            w = DownloadWorker(t)
            self.workers[tid] = w
            w.progress.connect(self.on_prog)
            w.title_changed.connect(lambda i, name: self.table.item(self.tasks[i]["row"], 0).setText(name))
            w.status_changed.connect(lambda i, st: self.set_status(i, st))
            w.result.connect(self.on_done)
            w.finished.connect(lambda: self.on_worker_fin(w))
            self.set_status(tid, "连接中...")
            w.start()

    def on_prog(self, tid, pct, spd, sz):
        t = self.tasks.get(tid)
        if not t: return
        t["speed"] = spd
        r = t["row"]
        self.table.cellWidget(r, 3).setValue(pct)
        self.table.item(r, 2).setText(sz)
        self.table.item(r, 4).setText(format_speed(spd))
        self.update_stats()

    def set_status(self, tid, st):
        t = self.tasks.get(tid)
        if t:
            t["status"] = st
            self.table.item(t["row"], 5).setText(st)

    def on_done(self, tid, st, err):
        t = self.tasks.get(tid)
        if not t: return
        t["speed"] = 0
        t["error"] = err
        self.set_status(tid, st)
        if st == "已完成":
            self.table.cellWidget(t["row"], 3).setValue(100)
        self.table.item(t["row"], 4).setText("--")
        self.update_stats()

    def on_worker_fin(self, w):
        self.workers.pop(w.task_id, None)
        w.deleteLater()
        self.schedule()
        self.update_stats()

    def update_stats(self):
        tot_spd = sum(t["speed"] for t in self.tasks.values())
        self.speed_lbl.setText(format_speed(tot_spd))
        self.active_lbl.setText(str(len(self.workers)))
        self.total_lbl.setText(str(len(self.tasks)))

    def pause_sel(self):
        for tid in self.get_sel():
            if tid in self.workers:
                self.set_status(tid, "正在暂停...")
                self.workers[tid].pause()

    def resume_sel(self):
        for tid in self.get_sel():
            t = self.tasks[tid]
            if t["status"] in ("已暂停", "下载失败") and tid not in self.workers:
                t["error"] = ""
                self.set_status(tid, "等待中")
        self.schedule()

    def pause_all(self):
        for w in self.workers.values(): w.pause()

    def del_sel(self):
        for tid in self.get_sel():
            if tid in self.workers: continue
            r = self.tasks[tid]["row"]
            self.table.removeRow(r)
            self.tasks.pop(tid)
            for row in range(self.table.rowCount()):
                i = self.table.item(row, 0).data(Qt.UserRole)
                self.tasks[i]["row"] = row
        self.update_stats()

    def get_sel(self):
        return [self.table.item(i.row(), 0).data(Qt.UserRole) for i in self.table.selectionModel().selectedRows()]

    def open_dir(self):
        s = self.get_sel()
        p = self.tasks[s[0]]["folder"] if s else self.folder.text()
        QDesktopServices.openUrl(QUrl.fromLocalFile(p))

    def show_err(self):
        s = self.get_sel()
        if s:
            msg = self.tasks[s[0]].get("error") or "暂无错误信息"
            QMessageBox.information(self, "任务状态详情", msg)

    def apply_filter(self, k):
        for name, b in self.menu_buttons.items(): b.setChecked(name == k)
        for t in self.tasks.values():
            vis = True if k == "全部任务" else (t["status"] in ("下载中", "极速并发中", "等待中") if k == "下载中" else t["status"] == k)
            self.table.setRowHidden(t["row"], not vis)

def run():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    w = FluxDown()
    w.show()
    sys.exit(app.exec())

if __name__ == "__main__":
    run()
