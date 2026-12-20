import sys
import os
import re
import time
import uuid
import threading

from pathlib import Path
from urllib.parse import urlparse, unquote

import requests
import yt_dlp

from PySide6.QtCore import (
    Qt,
    QThread,
    Signal,
    QUrl
)

from PySide6.QtGui import (
    QDesktopServices
)

from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QLineEdit,
    QComboBox,
    QFileDialog,
    QMessageBox,
    QProgressBar,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QAbstractItemView,
    QFrame
)


APP_NAME = "FluxDown"

DEFAULT_DIR = (
    Path.home()
    / "Downloads"
    / APP_NAME
)

DEFAULT_DIR.mkdir(
    parents=True,
    exist_ok=True
)


STYLE = """
QWidget {
    background-color: #10131B;
    color: #E8ECF5;
    font-size: 14px;
}

QFrame#sidebar {
    background-color: #171C28;
    border: none;
    border-radius: 14px;
}

QFrame#panel {
    background-color: #171C28;
    border: 1px solid #242D40;
    border-radius: 14px;
}

QLabel {
    background: transparent;
}

QLabel#logo {
    color: #729BFF;
    font-size: 26px;
    font-weight: bold;
}

QLabel#title {
    color: #FFFFFF;
    font-size: 25px;
    font-weight: bold;
}

QLabel#subtitle {
    color: #8B98B2;
    font-size: 13px;
}

QLabel#stat {
    color: #6FA4FF;
    font-size: 23px;
    font-weight: bold;
}

QPushButton {
    background-color: #252D40;
    color: #E8ECF5;
    border: none;
    border-radius: 8px;
    padding: 11px 16px;
}

QPushButton:hover {
    background-color: #34425D;
}

QPushButton:pressed {
    background-color: #1A2335;
}

QPushButton#primary {
    background-color: #386DF5;
    color: white;
    font-weight: bold;
}

QPushButton#primary:hover {
    background-color: #5082FF;
}

QPushButton#danger {
    background-color: #402632;
    color: #FF8C9E;
}

QPushButton#menu {
    background-color: transparent;
    color: #9FABBF;
    text-align: left;
    padding: 13px;
}

QPushButton#menu:hover {
    background-color: #26334D;
    color: white;
}

QPushButton#menu:checked {
    background-color: #233763;
    color: #8EB2FF;
}

QLineEdit, QComboBox {
    background-color: #202738;
    color: #F0F3FA;
    border: 1px solid #313D55;
    border-radius: 8px;
    padding: 10px;
}

QLineEdit:focus {
    border: 1px solid #5487FF;
}

QComboBox::drop-down {
    border: none;
    width: 24px;
}

QComboBox QAbstractItemView {
    background-color: #202738;
    selection-background-color: #386DF5;
}

QTableWidget {
    background-color: #171C28;
    alternate-background-color: #1A2130;
    border: 1px solid #283248;
    border-radius: 10px;
    gridline-color: #252F42;
    selection-background-color: #263B61;
    selection-color: white;
}

QTableWidget::item {
    padding: 6px;
}

QHeaderView::section {
    background-color: #202838;
    color: #9DAAC1;
    padding: 12px;
    border: none;
    font-weight: bold;
}

QProgressBar {
    background-color: #293449;
    color: white;
    border: none;
    border-radius: 6px;
    text-align: center;
    min-height: 18px;
    max-height: 18px;
}

QProgressBar::chunk {
    background-color: #3976FA;
    border-radius: 6px;
}

QScrollBar:vertical {
    background: #171C28;
    width: 8px;
}

QScrollBar::handle:vertical {
    background: #394760;
    border-radius: 4px;
    min-height: 25px;
}

QScrollBar::add-line:vertical,
QScrollBar::sub-line:vertical {
    height: 0px;
}
"""


def format_size(size):

    if size is None:
        return "--"

    value = float(size)

    for unit in (
        "B",
        "KB",
        "MB",
        "GB",
        "TB"
    ):

        if value < 1024:
            return f"{value:.2f} {unit}"

        value /= 1024

    return f"{value:.2f} PB"


def format_speed(speed):

    if not speed:
        return "--"

    return format_size(speed) + "/s"


def safe_filename(name):

    name = re.sub(
        r'[<>:"/\\|?*\x00-\x1f]',
        "_",
        name
    )

    name = name.strip(" .")

    if not name:
        name = "download"

    if re.fullmatch(
        r"(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])",
        name.split(".")[0],
        re.I
    ):
        name = "_" + name

    return name[:150]


def is_youtube(url):

    host = (
        urlparse(url).hostname or ""
    ).lower()

    return (
        host == "youtu.be"
        or host == "youtube.com"
        or host.endswith(".youtube.com")
    )


class DownloadPaused(Exception):
    pass


class DownloadWorker(QThread):

    progress = Signal(
        str,
        int,
        float,
        str
    )

    title_changed = Signal(
        str,
        str
    )

    status_changed = Signal(
        str,
        str
    )

    result = Signal(
        str,
        str,
        str
    )

    def __init__(self, task):

        super().__init__()

        self.task = dict(task)

        self.task_id = task["id"]

        self.stop_event = threading.Event()

    def pause(self):

        self.stop_event.set()

    def check_pause(self):

        if self.stop_event.is_set():

            raise DownloadPaused()

    def run(self):

        try:

            self.check_pause()

            if self.task["mode"] == "普通文件":

                self.download_file()

            else:

                self.download_video()

            self.result.emit(
                self.task_id,
                "已完成",
                ""
            )

        except DownloadPaused:

            self.result.emit(
                self.task_id,
                "已暂停",
                ""
            )

        except Exception as exc:

            if self.stop_event.is_set():

                self.result.emit(
                    self.task_id,
                    "已暂停",
                    ""
                )

            else:

                self.result.emit(
                    self.task_id,
                    "下载失败",
                    str(exc)
                )

    def download_file(self):

        task = self.task

        url = task["url"]

        folder = Path(task["folder"])

        folder.mkdir(
            parents=True,
            exist_ok=True
        )

        filename = task["filename"]

        target = folder / filename

        partial = folder / (
            filename
            + "."
            + self.task_id[:8]
            + ".part"
        )

        if target.exists():

            raise FileExistsError(
                "目标文件已经存在，请更换保存目录或文件名。"
            )

        self.title_changed.emit(
            self.task_id,
            filename
        )

        self.status_changed.emit(
            self.task_id,
            "连接中"
        )

        for attempt in range(4):

            self.check_pause()

            downloaded = (
                partial.stat().st_size
                if partial.exists()
                else 0
            )

            headers = {
                "Accept-Encoding": "identity"
            }

            if downloaded:

                headers["Range"] = (
                    f"bytes={downloaded}-"
                )

            try:

                with requests.get(

                    url,

                    headers=headers,

                    stream=True,

                    timeout=(15, 30),

                    allow_redirects=True

                ) as response:

                    response.raise_for_status()

                    content_type = response.headers.get(
                        "Content-Type",
                        ""
                    ).lower()

                    if "text/html" in content_type:

                        raise ValueError(
                            "该链接返回的是网页，"
                            "请使用有效的文件下载直链。"
                        )

                    if response.status_code == 206:

                        content_range = (
                            response.headers.get(
                                "Content-Range",
                                ""
                            )
                        )

                        match = re.fullmatch(
                            r"bytes (\d+)-(\d+)/(\d+|\*)",
                            content_range
                        )

                        if (
                            not match
                            or int(match.group(1))
                            != downloaded
                        ):

                            raise ValueError(
                                "服务器返回的续传位置不正确。"
                            )

                        total = (
                            int(match.group(3))
                            if match.group(3) != "*"
                            else 0
                        )

                        file_mode = "ab"

                    else:

                        downloaded = 0

                        total = int(
                            response.headers.get(
                                "Content-Length",
                                0
                            )
                        )

                        file_mode = "wb"

                    if response.headers.get(
                        "Content-Encoding",
                        "identity"
                    ).lower() != "identity":

                        raise ValueError(
                            "服务器返回了不支持续传的压缩内容。"
                        )

                    self.status_changed.emit(
                        self.task_id,
                        "下载中"
                    )

                    last_time = time.monotonic()

                    last_bytes = downloaded

                    with open(
                        partial,
                        file_mode
                    ) as output:

                        for chunk in response.iter_content(
                            chunk_size=256 * 1024
                        ):

                            self.check_pause()

                            if not chunk:
                                continue

                            output.write(chunk)

                            downloaded += len(chunk)

                            now = time.monotonic()

                            elapsed = now - last_time

                            if elapsed >= 0.3:

                                speed = (
                                    downloaded - last_bytes
                                ) / elapsed

                                percent = (
                                    min(
                                        99,
                                        int(
                                            downloaded
                                            * 100
                                            / total
                                        )
                                    )
                                    if total
                                    else 0
                                )

                                size_text = (
                                    format_size(downloaded)
                                    + " / "
                                    + (
                                        format_size(total)
                                        if total
                                        else "--"
                                    )
                                )

                                self.progress.emit(
                                    self.task_id,
                                    percent,
                                    speed,
                                    size_text
                                )

                                last_time = now

                                last_bytes = downloaded

                    self.check_pause()

                    if total and downloaded != total:

                        raise requests.ConnectionError(
                            "文件传输不完整。"
                        )

                    if target.exists():

                        raise FileExistsError(
                            "目标文件已存在。"
                        )

                    os.replace(
                        partial,
                        target
                    )

                    self.progress.emit(
                        self.task_id,
                        100,
                        0.0,
                        format_size(downloaded)
                    )

                    return

            except requests.RequestException:

                if attempt == 3:
                    raise

                self.status_changed.emit(
                    self.task_id,
                    "正在重试"
                )

                if self.stop_event.wait(2):

                    raise DownloadPaused()

    def video_progress(self, data):

        self.check_pause()

        if data["status"] == "downloading":

            info = data.get(
                "info_dict",
                {}
            )

            title = info.get("title")

            if title:

                self.title_changed.emit(
                    self.task_id,
                    title
                )

            downloaded = (
                data.get("downloaded_bytes")
                or 0
            )

            total = (
                data.get("total_bytes")
                or data.get("total_bytes_estimate")
                or 0
            )

            speed = data.get("speed") or 0

            percent = (
                min(
                    99,
                    int(downloaded * 100 / total)
                )
                if total
                else 0
            )

            self.status_changed.emit(
                self.task_id,
                "下载中"
            )

            self.progress.emit(

                self.task_id,

                percent,

                float(speed),

                format_size(downloaded)
                + " / "
                + (
                    format_size(total)
                    if total
                    else "--"
                )
            )

        elif data["status"] == "finished":

            self.status_changed.emit(
                self.task_id,
                "视频处理中"
            )

    def download_video(self):

        task = self.task

        folder = Path(task["folder"])

        folder.mkdir(
            parents=True,
            exist_ok=True
        )

        self.status_changed.emit(
            self.task_id,
            "正在解析"
        )

        options = {

            "outtmpl": str(
                folder
                / "%(title).150B [%(id)s].%(ext)s"
            ),

            "noplaylist": True,

            "continuedl": True,

            "overwrites": False,

            "retries": 5,

            "fragment_retries": 5,

            "concurrent_fragment_downloads": 8,

            "socket_timeout": 25,

            "quiet": True,

            "no_warnings": True,

            "windowsfilenames": True,

            "progress_hooks": [
                self.video_progress
            ]
        }

        if task["mode"] == "原始音频":

            options["format"] = "bestaudio/best"

        else:

            quality = task["quality"]

            import shutil

            ffmpeg = shutil.which("ffmpeg")

            if ffmpeg:

                options["ffmpeg_location"] = (
                    str(Path(ffmpeg).parent)
                )

                if quality == "最佳画质":

                    options["format"] = (
                        "bestvideo+bestaudio/best"
                    )

                else:

                    height = int(quality)

                    options["format"] = (
                        f"bestvideo[height<={height}]"
                        f"+bestaudio/"
                        f"best[height<={height}]"
                    )

                options["merge_output_format"] = "mkv"

            else:

                if quality == "最佳画质":

                    options["format"] = "best"

                else:

                    height = int(quality)

                    options["format"] = (
                        f"best[height<={height}]"
                    )

        with yt_dlp.YoutubeDL(options) as downloader:

            self.check_pause()

            info = downloader.extract_info(
                task["url"],
                download=True
            )

            if not info:

                raise ValueError(
                    "未能解析视频。"
                )

            self.title_changed.emit(
                self.task_id,
                info.get("title", "视频文件")
            )


class FluxDown(QMainWindow):

    def __init__(self):

        super().__init__()

        self.setWindowTitle(
            "FluxDown · 流光下载器"
        )

        self.resize(1250, 780)

        self.setMinimumSize(1050, 650)

        self.tasks = {}

        self.workers = {}

        self.max_active = 3

        self.current_filter = "全部任务"

        self.menu_buttons = {}

        self.closing = False

        self.create_ui()

        self.update_statistics()

    def create_ui(self):

        central = QWidget()

        self.setCentralWidget(central)

        root = QHBoxLayout(central)

        root.setContentsMargins(
            18, 18, 18, 18
        )

        root.setSpacing(18)

        sidebar = QFrame()

        sidebar.setObjectName("sidebar")

        sidebar.setFixedWidth(195)

        side = QVBoxLayout(sidebar)

        side.setContentsMargins(
            14, 22, 14, 18
        )

        side.setSpacing(8)

        logo = QLabel("⚡ FluxDown")

        logo.setObjectName("logo")

        side.addWidget(logo)

        subtitle = QLabel("流光下载器")

        subtitle.setObjectName("subtitle")

        side.addWidget(subtitle)

        side.addSpacing(26)

        menus = [

            ("全部任务", "▣  全部任务"),

            ("下载中", "↓  下载中"),

            ("已暂停", "Ⅱ  已暂停"),

            ("已完成", "✓  已完成"),

            ("下载失败", "×  下载失败")
        ]

        for key, text in menus:

            button = QPushButton(text)

            button.setObjectName("menu")

            button.setCheckable(True)

            button.clicked.connect(

                lambda checked=False, k=key:

                self.apply_filter(k)
            )

            self.menu_buttons[key] = button

            side.addWidget(button)

        self.menu_buttons[
            "全部任务"
        ].setChecked(True)

        side.addSpacing(25)

        tools = QLabel("视频工具")

        tools.setObjectName("subtitle")

        side.addWidget(tools)

        video_button = QPushButton(
            "▶  YouTube 视频"
        )

        video_button.setObjectName("menu")

        video_button.clicked.connect(

            lambda:

            self.mode.setCurrentText(
                "YouTube 视频"
            )
        )

        side.addWidget(video_button)

        audio_button = QPushButton(
            "♫  原始音频"
        )

        audio_button.setObjectName("menu")

        audio_button.clicked.connect(

            lambda:

            self.mode.setCurrentText(
                "原始音频"
            )
        )

        side.addWidget(audio_button)

        side.addStretch()

        version = QLabel(
            "FluxDown v0.1.0"
        )

        version.setObjectName("subtitle")

        side.addWidget(version)

        root.addWidget(sidebar)

        workspace = QVBoxLayout()

        workspace.setSpacing(15)

        title = QLabel("下载中心")

        title.setObjectName("title")

        workspace.addWidget(title)

        description = QLabel(
            "管理普通文件、授权网盘直链和视频下载"
        )

        description.setObjectName("subtitle")

        workspace.addWidget(description)

        stats = QHBoxLayout()

        self.speed_label = self.create_stat(
            stats,
            "实时下载速度"
        )

        self.active_label = self.create_stat(
            stats,
            "活动任务"
        )

        self.total_label = self.create_stat(
            stats,
            "全部任务"
        )

        self.done_label = self.create_stat(
            stats,
            "已完成"
        )

        workspace.addLayout(stats)

        panel = QFrame()

        panel.setObjectName("panel")

        form = QVBoxLayout(panel)

        form.setContentsMargins(
            16, 16, 16, 16
        )

        form.setSpacing(12)

        url_row = QHBoxLayout()

        self.url = QLineEdit()

        self.url.setPlaceholderText(
            "粘贴文件地址、YouTube 视频地址或授权网盘下载直链..."
        )

        self.url.returnPressed.connect(
            self.add_download
        )

        url_row.addWidget(self.url)

        paste_button = QPushButton("粘贴")

        paste_button.clicked.connect(
            self.paste_url
        )

        url_row.addWidget(paste_button)

        form.addLayout(url_row)

        options = QHBoxLayout()

        self.mode = QComboBox()

        self.mode.addItems([

            "自动识别",

            "普通文件",

            "YouTube 视频",

            "原始音频"
        ])

        options.addWidget(self.mode)

        self.quality = QComboBox()

        self.quality.addItems([

            "最佳画质",

            "4320",

            "2160",

            "1440",

            "1080",

            "720",

            "480",

            "360"
        ])

        options.addWidget(self.quality)

        self.folder = QLineEdit(
            str(DEFAULT_DIR)
        )

        options.addWidget(
            self.folder,
            1
        )

        choose_button = QPushButton("选择目录")

        choose_button.clicked.connect(
            self.select_directory
        )

        options.addWidget(choose_button)

        download_button = QPushButton(
            "＋ 立即下载"
        )

        download_button.setObjectName(
            "primary"
        )

        download_button.clicked.connect(
            self.add_download
        )

        options.addWidget(download_button)

        form.addLayout(options)

        workspace.addWidget(panel)

        toolbar = QHBoxLayout()

        buttons = [

            ("▶ 继续", self.resume_selected),

            ("Ⅱ 暂停", self.pause_selected),

            ("全部暂停", self.pause_all),

            ("打开目录", self.open_directory),

            ("错误详情", self.show_error)
        ]

        for text, action in buttons:

            button = QPushButton(text)

            button.clicked.connect(action)

            toolbar.addWidget(button)

        toolbar.addStretch()

        remove = QPushButton("删除任务")

        remove.setObjectName("danger")

        remove.clicked.connect(
            self.remove_selected
        )

        toolbar.addWidget(remove)

        workspace.addLayout(toolbar)

        self.table = QTableWidget()

        self.table.setColumnCount(6)

        self.table.setHorizontalHeaderLabels([

            "文件名称",

            "类型",

            "大小",

            "下载进度",

            "速度",

            "状态"
        ])

        self.table.verticalHeader().setVisible(
            False
        )

        self.table.verticalHeader().setDefaultSectionSize(
            56
        )

        self.table.setSelectionBehavior(
            QAbstractItemView.SelectRows
        )

        self.table.setEditTriggers(
            QAbstractItemView.NoEditTriggers
        )

        self.table.setAlternatingRowColors(
            True
        )

        self.table.setShowGrid(False)

        header = self.table.horizontalHeader()

        header.setSectionResizeMode(
            0,
            QHeaderView.Stretch
        )

        self.table.setColumnWidth(1, 115)

        self.table.setColumnWidth(2, 170)

        self.table.setColumnWidth(3, 145)

        self.table.setColumnWidth(4, 120)

        self.table.setColumnWidth(5, 110)

        self.table.cellDoubleClicked.connect(
            lambda row, col:
            self.open_directory()
        )

        workspace.addWidget(
            self.table,
            1
        )

        self.footer = QLabel(
            "就绪 · FluxDown Desktop"
        )

        self.footer.setObjectName("subtitle")

        workspace.addWidget(self.footer)

        root.addLayout(
            workspace,
            1
        )

    def create_stat(self, layout, title):

        frame = QFrame()

        frame.setObjectName("panel")

        column = QVBoxLayout(frame)

        column.setContentsMargins(
            16, 14, 16, 14
        )

        caption = QLabel(title)

        caption.setObjectName("subtitle")

        value = QLabel("0")

        value.setObjectName("stat")

        column.addWidget(caption)

        column.addWidget(value)

        layout.addWidget(frame)

        return value

    def paste_url(self):

        text = (
            QApplication.clipboard()
            .text()
            .strip()
        )

        self.url.setText(text)

        try:

            if is_youtube(text):

                self.mode.setCurrentText(
                    "YouTube 视频"
                )

            else:

                self.mode.setCurrentText(
                    "自动识别"
                )

        except ValueError:

            pass

    def select_directory(self):

        result = QFileDialog.getExistingDirectory(

            self,

            "选择下载目录",

            self.folder.text()
        )

        if result:

            self.folder.setText(result)

    def add_download(self):

        if self.closing:
            return

        url = self.url.text().strip()

        try:

            parsed = urlparse(url)

            if (
                parsed.scheme not in (
                    "https",
                    "http"
                )
                or not parsed.hostname
            ):

                raise ValueError()

        except ValueError:

            QMessageBox.warning(

                self,

                "地址错误",

                "请输入正确的 HTTP 或 HTTPS 地址。"
            )

            return

        folder_text = self.folder.text().strip()

        if not folder_text:

            QMessageBox.warning(
                self,
                "提示",
                "请选择保存目录。"
            )

            return

        try:

            folder = Path(
                folder_text
            ).expanduser().resolve()

            folder.mkdir(
                parents=True,
                exist_ok=True
            )

        except OSError as exc:

            QMessageBox.warning(
                self,
                "目录错误",
                str(exc)
            )

            return

        mode = self.mode.currentText()

        if mode == "自动识别":

            mode = (
                "YouTube 视频"
                if is_youtube(url)
                else "普通文件"
            )

        for task in self.tasks.values():

            if (
                task["url"] == url
                and task["folder"] == str(folder)
                and task["mode"] == mode
                and task["status"] != "已完成"
            ):

                QMessageBox.information(
                    self,
                    "提示",
                    "下载列表中已有相同任务。"
                )

                return

        task_id = uuid.uuid4().hex

        filename = safe_filename(

            unquote(
                Path(parsed.path).name
            )
            or f"download-{task_id[:8]}"
        )

        if mode == "普通文件":

            existing_names = {

                task["filename"]

                for task in self.tasks.values()

                if task["folder"] == str(folder)
            }

            original = Path(filename)

            index = 1

            while (
                (folder / filename).exists()
                or filename in existing_names
            ):

                filename = (
                    original.stem
                    + f" ({index})"
                    + original.suffix
                )

                index += 1

        title = (
            filename
            if mode == "普通文件"
            else "等待解析视频..."
        )

        row = self.table.rowCount()

        self.table.insertRow(row)

        task = {

            "id": task_id,

            "url": url,

            "folder": str(folder),

            "filename": filename,

            "mode": mode,

            "quality": self.quality.currentText(),

            "status": "等待下载",

            "speed": 0,

            "error": "",

            "row": row
        }

        self.tasks[task_id] = task

        name_item = QTableWidgetItem(title)

        name_item.setData(
            Qt.UserRole,
            task_id
        )

        self.table.setItem(
            row,
            0,
            name_item
        )

        self.table.setItem(
            row,
            1,
            QTableWidgetItem(mode)
        )

        self.table.setItem(
            row,
            2,
            QTableWidgetItem("--")
        )

        bar = QProgressBar()

        bar.setRange(0, 100)

        bar.setValue(0)

        self.table.setCellWidget(
            row,
            3,
            bar
        )

        self.table.setItem(
            row,
            4,
            QTableWidgetItem("--")
        )

        self.table.setItem(
            row,
            5,
            QTableWidgetItem("等待下载")
        )

        self.url.clear()

        self.apply_filter("全部任务")

        self.schedule()

        self.update_statistics()

    def schedule(self):

        if self.closing:
            return

        for task_id, task in self.tasks.items():

            if len(self.workers) >= self.max_active:
                break

            if task["status"] != "等待下载":
                continue

            if task_id in self.workers:
                continue

            worker = DownloadWorker(task)

            self.workers[task_id] = worker

            worker.progress.connect(
                self.update_progress
            )

            worker.title_changed.connect(
                self.update_title
            )

            worker.status_changed.connect(
                self.update_status
            )

            worker.result.connect(
                self.download_finished
            )

            worker.finished.connect(
                self.worker_finished
            )

            self.update_status(
                task_id,
                "连接中"
            )

            worker.start()

    def update_title(self, task_id, title):

        task = self.tasks.get(task_id)

        if not task:
            return

        self.table.item(
            task["row"],
            0
        ).setText(title)

    def update_progress(
        self,
        task_id,
        percent,
        speed,
        size
    ):

        task = self.tasks.get(task_id)

        if not task:
            return

        row = task["row"]

        task["speed"] = speed

        self.table.cellWidget(
            row,
            3
        ).setValue(percent)

        self.table.item(
            row,
            2
        ).setText(size)

        self.table.item(
            row,
            4
        ).setText(
            format_speed(speed)
        )

        self.update_statistics()

    def update_status(self, task_id, status):

        task = self.tasks.get(task_id)

        if not task:
            return

        if (
            task["status"] == "正在暂停"
            and status not in (
                "已暂停",
                "已完成",
                "下载失败"
            )
        ):
            return

        task["status"] = status

        self.table.item(
            task["row"],
            5
        ).setText(status)

        self.apply_filter(
            self.current_filter
        )

        self.update_statistics()

    def download_finished(
        self,
        task_id,
        status,
        error
    ):

        task = self.tasks.get(task_id)

        if not task:
            return

        task["speed"] = 0

        task["error"] = error

        row = task["row"]

        if status == "已完成":

            self.table.cellWidget(
                row,
                3
            ).setValue(100)

        self.table.item(
            row,
            4
        ).setText("--")

        self.update_status(
            task_id,
            status
        )

        if error:

            self.footer.setText(
                "下载失败，请选择任务查看错误详情。"
            )

        else:

            self.footer.setText(
                "任务状态：" + status
            )

    def worker_finished(self):

        worker = self.sender()

        task_id = worker.task_id

        self.workers.pop(
            task_id,
            None
        )

        worker.deleteLater()

        self.update_statistics()

        if self.closing:

            if not self.workers:

                self.close()

        else:

            self.schedule()

    def selected_ids(self):

        result = []

        rows = (
            self.table
            .selectionModel()
            .selectedRows()
        )

        for index in rows:

            item = self.table.item(
                index.row(),
                0
            )

            if item:

                result.append(
                    item.data(Qt.UserRole)
                )

        return result

    def pause_selected(self):

        for task_id in self.selected_ids():

            self.pause_task(task_id)

    def pause_task(self, task_id):

        task = self.tasks.get(task_id)

        if not task:
            return

        worker = self.workers.get(task_id)

        if worker:

            if task["status"] in (
                "已完成",
                "下载失败",
                "已暂停"
            ):
                return

            self.update_status(
                task_id,
                "正在暂停"
            )

            worker.pause()

        elif task["status"] == "等待下载":

            self.update_status(
                task_id,
                "已暂停"
            )

    def pause_all(self):

        for task_id in list(self.tasks):

            self.pause_task(task_id)

    def resume_selected(self):

        for task_id in self.selected_ids():

            task = self.tasks[task_id]

            if task_id in self.workers:
                continue

            if task["status"] in (
                "已暂停",
                "下载失败"
            ):

                task["error"] = ""

                self.update_status(
                    task_id,
                    "等待下载"
                )

        self.schedule()

    def remove_selected(self):

        selected = self.selected_ids()

        for task_id in selected:

            if task_id in self.workers:

                QMessageBox.information(

                    self,

                    "提示",

                    "请先暂停任务，等待暂停完成后再删除。"
                )

                return

        rows = sorted(

            [

                self.tasks[task_id]["row"]

                for task_id in selected
            ],

            reverse=True
        )

        for row in rows:

            task_id = self.table.item(
                row,
                0
            ).data(Qt.UserRole)

            self.tasks.pop(task_id)

            self.table.removeRow(row)

        for row in range(
            self.table.rowCount()
        ):

            task_id = self.table.item(
                row,
                0
            ).data(Qt.UserRole)

            self.tasks[task_id]["row"] = row

        self.update_statistics()

    def apply_filter(self, key):

        self.current_filter = key

        for name, button in self.menu_buttons.items():

            button.setChecked(
                name == key
            )

        for task in self.tasks.values():

            if key == "全部任务":

                visible = True

            elif key == "下载中":

                visible = task["status"] in (

                    "下载中",

                    "正在解析",

                    "连接中",

                    "等待下载",

                    "正在重试",

                    "视频处理中"
                )

            else:

                visible = task["status"] == key

            self.table.setRowHidden(

                task["row"],

                not visible
            )

    def update_statistics(self):

        speed = sum(

            task["speed"]

            for task in self.tasks.values()
        )

        completed = sum(

            task["status"] == "已完成"

            for task in self.tasks.values()
        )

        self.speed_label.setText(

            format_speed(speed)

            if speed

            else "0 MB/s"
        )

        self.active_label.setText(
            str(len(self.workers))
        )

        self.total_label.setText(
            str(len(self.tasks))
        )

        self.done_label.setText(
            str(completed)
        )

    def open_directory(self):

        selected = self.selected_ids()

        if selected:

            folder = self.tasks[
                selected[0]
            ]["folder"]

        else:

            folder = self.folder.text()

        QDesktopServices.openUrl(
            QUrl.fromLocalFile(folder)
        )

    def show_error(self):

        selected = self.selected_ids()

        if not selected:
            return

        task = self.tasks[selected[0]]

        QMessageBox.information(

            self,

            "任务详情",

            task.get("error")
            or "当前没有错误信息。"
        )

    def closeEvent(self, event):

        if self.workers:

            if not self.closing:

                self.closing = True

                self.pause_all()

                self.setEnabled(False)

                self.footer.setText(
                    "正在停止下载任务，请稍候..."
                )

            event.ignore()

        else:

            event.accept()


def run():

    app = QApplication(sys.argv)

    app.setApplicationName("FluxDown")

    app.setOrganizationName("FluxDown")

    app.setStyle("Fusion")

    app.setStyleSheet(STYLE)

    window = FluxDown()

    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":

    run()
