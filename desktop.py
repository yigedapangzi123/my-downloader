**这里什么都不需要改，什么也不用填！** 

GitHub 已经自动帮你写好了。

👉 **直接点击弹窗右下角绿色的 `Commit changes` 按钮即可！**

---

点击之后，第一个文件就保存好了。

### 下一步：创建第二个核心文件 `desktop.py`

点击保存后，直接在浏览器中打开下面这个链接：

👉 **[点击这里创建 desktop.py](https://github.com/yigedapangzi123/my-downloader/new/main?filename=desktop.py)**

打开页面后：
1. 点击下方代码框右上角的 **Copy（复制）**，把完整代码粘贴到网页空白处：

```python
import os
import sys
import time
import shutil
from concurrent.futures import ThreadPoolExecutor

import requests
import yt_dlp
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLineEdit, QPushButton, QProgressBar, QLabel, QSpinBox,
    QFileDialog, QTextEdit, QMessageBox, QTabWidget, QComboBox
)

def get_ffmpeg_path():
    return shutil.which('ffmpeg') or 'ffmpeg'

class DownloadThread(QThread):
    progress_update = Signal(int, str, str)
    download_finished = Signal(bool, str)

    def __init__(self, mode, url, save_dir, threads=16, custom_ua="", cookie=""):
        super().__init__()
        self.mode = mode
        self.url = url
        self.save_dir = save_dir
        self.threads = threads
        self.custom_ua = custom_ua
        self.cookie = cookie
        self.is_running = True
        self.downloaded_bytes = 0
        self.total_bytes = 0
        self.start_time = 0

    def run(self):
        self.start_time = time.time()
        try:
            if self.mode == "youtube":
                self.process_youtube()
            else:
                self.process_accelerated()
        except Exception as e:
            self.download_finished.emit(False, str(e))

    def process_accelerated(self):
        headers = {
            'User-Agent': self.custom_ua if self.custom_ua else 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)',
            'Accept-Encoding': 'identity',
            'Connection': 'keep-alive'
        }
        if self.cookie:
            headers['Cookie'] = self.cookie

        res = requests.head(self.url, headers=headers, allow_redirects=True, timeout=15)
        self.total_bytes = int(res.headers.get('content-length', 0))
        accept_ranges = res.headers.get('accept-ranges', '').lower() == 'bytes'

        filename = self.url.split('/')[-1].split('?')[0] or f"download_{int(time.time())}.bin"
        output_file = os.path.join(self.save_dir, filename)

        if not accept_ranges or self.total_bytes == 0:
            self.progress_update.emit(0, "0 MB/s", "单线程下载中...")
            with requests.get(self.url, headers=headers, stream=True, timeout=30) as r, open(output_file, 'wb') as f:
                for chunk in r.iter_content(chunk_size=64*1024):
                    if not self.is_running: return
                    f.write(chunk)
                    self.downloaded_bytes += len(chunk)
                    self._report_progress()
        else:
            self.progress_update.emit(0, "0 MB/s", f"已启动 {self.threads} 线程分片加速...")
            with open(output_file, 'wb') as f:
                f.truncate(self.total_bytes)

            chunk_size = self.total_bytes // self.threads
            futures = []
            with ThreadPoolExecutor(max_workers=self.threads) as executor:
                for i in range(self.threads):
                    start = i * chunk_size
                    end = self.total_bytes - 1 if i == self.threads - 1 else (start + chunk_size - 1)
                    futures.append(executor.submit(self._download_range, start, end, output_file, headers))
                for f in futures:
                    f.result()

        self.download_finished.emit(True, f"下载完成！文件保存在:\n{output_file}")

    def _download_range(self, start, end, file_path, headers):
        range_headers = headers.copy()
        range_headers['Range'] = f"bytes={start}-{end}"
        with requests.get(self.url, headers=range_headers, stream=True, timeout=30) as resp:
            with open(file_path, 'r+b') as f:
                f.seek(start)
                for chunk in resp.iter_content(chunk_size=64*1024):
                    if not self.is_running: return
                    f.write(chunk)
                    self.downloaded_bytes += len(chunk)
                    self._report_progress()

    def process_youtube(self):
        self.progress_update.emit(0, "0 MB/s", "正在解析油管视频及流媒体数据...")
        ffmpeg_bin = get_ffmpeg_path()

        def hook(d):
            if d['status'] == 'downloading':
                downloaded = d.get('downloaded_bytes', 0)
                total = d.get('total_bytes') or d.get('total_bytes_estimate', 0)
                speed = d.get('speed', 0) or 0
                speed_str = f"{speed / (1024*1024):.2f} MB/s" if speed else "-- MB/s"
                pct = int(downloaded / total * 100) if total > 0 else 0
                self.progress_update.emit(pct, speed_str, f"正在极速拉取并合并... {pct}%")

        ydl_opts = {
            'format': 'bestvideo+bestaudio/best',
            'outtmpl': os.path.join(self.save_dir, '%(title)s.%(ext)s'),
            'progress_hooks': [hook],
            'ffmpeg_location': ffmpeg_bin,
            'concurrent_fragment_downloads': self.threads,
            'quiet': True
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([self.url])

        self.download_finished.emit(True, "YouTube 高画质音视频合并下载完成！")

    def _report_progress(self):
        if self.total_bytes == 0: return
        elapsed = time.time() - self.start_time
        speed = (self.downloaded_bytes / elapsed) if elapsed > 0 else 0
        pct = int((self.downloaded_bytes / self.total_bytes) * 100)
        self.progress_update.emit(pct, f"{speed / (1024*1024):.2f} MB/s", f"下载进度: {pct}%")

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("FluxDown - 极速多线程下载器")
        self.resize(750, 480)
        self.worker = None
        self.init_ui()

    def init_ui(self):
        layout = QVBoxLayout()
        self.tabs = QTabWidget()

        # 直链加速 / 网盘加速标签页
        tab_cloud = QWidget()
        c_layout = QVBoxLayout()
        self.cloud_url = QLineEdit()
        self.cloud_url.setPlaceholderText("粘贴普通文件直链 或 网盘解析直链 (Direct Download Link)...")
        c_layout.addWidget(QLabel("下载直链 URL:"))
        c_layout.addWidget(self.cloud_url)

        self.ua_box = QComboBox()
        self.ua_box.addItems(["默认浏览器 UA", "百度网盘客户端协议 (netdisk;PC)", "夸克客户端协议 (QuarkPC)"])
        self.ua_box.currentIndexChanged.connect(self.change_ua)
        c_layout.addWidget(QLabel("协议突破优化:"))
        c_layout.addWidget(self.ua_box)

        self.ua_input = QLineEdit()
        self.ua_input.setPlaceholderText("自定义 User-Agent (可选)")
        c_layout.addWidget(self.ua_input)
        tab_cloud.setLayout(c_layout)
        self.tabs.addTab(tab_cloud, "网盘直链 & 极速下载")

        # YouTube 解析标签页
        tab_yt = QWidget()
        y_layout = QVBoxLayout()
        self.yt_url = QLineEdit()
        self.yt_url.setPlaceholderText("粘贴 YouTube 视频或 Shorts 链接...")
        y_layout.addWidget(QLabel("YouTube 视频链接:"))
        y_layout.addWidget(self.yt_url)
        y_layout.addWidget(QLabel("提示：自动提取最高 4K/1080P 分离画质轨与音频轨，无损下载合并。"))
        y_layout.addStretch()
        tab_yt.setLayout(y_layout)
        self.tabs.addTab(tab_yt, "YouTube 极速解析")

        layout.addWidget(self.tabs)

        # 下载参数
        cfg_layout = QHBoxLayout()
        self.save_path = QLineEdit(os.path.expanduser("~/Downloads"))
        self.browse_btn = QPushButton("浏览...")
        self.browse_btn.clicked.connect(self.choose_dir)
        cfg_layout.addWidget(QLabel("保存目录:"))
        cfg_layout.addWidget(self.save_path)
        cfg_layout.addWidget(self.browse_btn)

        self.thread_spin = QSpinBox()
        self.thread_spin.setRange(1, 64)
        self.thread_spin.setValue(16)
        cfg_layout.addWidget(QLabel("加速线程:"))
        cfg_layout.addWidget(self.thread_spin)
        layout.addLayout(cfg_layout)

        # 进度与状态条
        self.progress_bar = QProgressBar()
        self.progress_bar.setValue(0)
        self.progress_bar.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.progress_bar)

        info_layout = QHBoxLayout()
        self.status_lbl = QLabel("就绪")
        self.speed_lbl = QLabel("0.0 MB/s")
        info_layout.addWidget(self.status_lbl)
        info_layout.addStretch()
        info_layout.addWidget(self.speed_lbl)
        layout.addLayout(info_layout)

        self.start_btn = QPushButton("开始满速下载")
        self.start_btn.setFixedHeight(42)
        self.start_btn.setStyleSheet("background-color: #007AFF; color: white; font-weight: bold; font-size: 14px;")
        self.start_btn.clicked.connect(self.start_download)
        layout.addWidget(self.start_btn)

        self.log_box = QTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumHeight(85)
        layout.addWidget(self.log_box)

        c = QWidget()
        c.setLayout(layout)
        self.setCentralWidget(c)

    def change_ua(self, idx):
        uas = [
            "",
            "netdisk;p2sp;2.2.60.26;netdisk;11.12.3;PC;PC-Windows;10.0.19042;WindowsBaiduYunGuanJia",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) QuarkPC/1.5.2"
        ]
        self.ua_input.setText(uas[idx])

    def choose_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择保存目录", self.save_path.text())
        if d: self.save_path.setText(d)

    def start_download(self):
        is_cloud = (self.tabs.currentIndex() == 0)
        url = self.cloud_url.text().strip() if is_cloud else self.yt_url.text().strip()
        if not url:
            QMessageBox.warning(self, "警告", "请先输入下载链接！")
            return
        
        self.start_btn.setEnabled(False)
        self.progress_bar.setValue(0)
        mode = "cloud" if is_cloud else "youtube"
        self.worker = DownloadThread(mode, url, self.save_path.text(), self.thread_spin.value(), self.ua_input.text())
        self.worker.progress_update.connect(lambda p, s, st: (self.progress_bar.setValue(p), self.speed_lbl.setText(s), self.status_lbl.setText(st)))
        self.worker.download_finished.connect(self.done)
        self.worker.start()

    def done(self, ok, msg):
        self.start_btn.setEnabled(True)
        self.log_box.append(f"[{time.strftime('%H:%M:%S')}] {msg}")
        if ok: QMessageBox.information(self, "完成", msg)
        else: QMessageBox.critical(self, "错误", msg)

if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    w = MainWindow()
    w.show()
    sys.exit(app.exec())
```

2. 粘贴完后，同样点击右上角绿色的 **`Commit changes...`**，弹窗里再点一次绿色的 **`Commit changes`**。

保存好后告诉我，我们最后放一个自动编译脚本就大功告成了！
