好，正式开始开发 **FluxDown v0.3.0（流光全能下载器）**。

这次在你原来的下载器基础上升级，不需要重新创建 GitHub 仓库，也不需要删除之前的软件。

我们先把最重要的底层下载引擎做好，再逐步集成网盘、视频、磁力等下载渠道。避免像之前一样，虽然编译成功，但实际使用存在大量问题。

# 第一阶段：重构下载内核

本次提供的代码主要解决以下问题：

| 功能 | v0.2.0 | 本次新内核 |
|---|---|---|
| 多线程下载 | 固定平均分片 | 动态领取分片任务 |
| 服务器能力检测 | HEAD 请求 | 实际 Range 请求验证 |
| 单线程速度显示 | 存在错误 | 实时计算 |
| 下载失败重试 | 无 | 最多5次尝试 |
| 分片异常处理 | 整体失败 | 支持安全降级 |
| 分片位置校验 | 无 | 校验 HTTP 206 和 Content-Range |
| 下载完整性 | 不完善 | 校验传输长度 |
| 暂停继续 | 可能重新下载 | 保留已完成的有效分片 |
| 同名文件保护 | 无 | 自动重命名 |
| 软件主动限速 | 无 | 无 |
| 真实网盘接入 | 未实现 | 后续独立模块 |
| YouTube 引擎升级 | 未实现 | 后续独立模块 |

本次先完成普通文件引擎。代码尚未经过你的 GitHub 云端和实机测试，因此先作为测试版本使用。

---

# 第一步：创建新版下载内核

为了避免新代码影响已经能运行的旧版本，建议先在 GitHub 仓库中建立测试分支。

进入：

**[👉 打开你的下载器仓库](https://github.com/yigedapangzi123/my-downloader)**

点击左上方的 `main` 分支按钮，输入：

```text
dev-v03
```

选择：

```text
Create branch: dev-v03 from main
```

创建成功后，点击下面的链接。

## 👉 [点击创建 download_engine.py 下载内核](https://github.com/yigedapangzi123/my-downloader/new/dev-v03?filename=download_engine.py)

注意文件名：

```text
download_engine.py
```

这是新增文件，不是替换原来的 `main.py`。

# 第二步：复制下载内核代码

**只复制下面代码框里面的内容，不要复制中文说明。**

```python
import os
import re
import json
import time
import uuid
import queue
import shutil
import hashlib
import threading

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import requests


BUFFER_SIZE = 256 * 1024

CHUNK_SIZE = 4 * 1024 * 1024

MAX_ATTEMPTS = 5

TIMEOUT = (15, 35)


class DownloadPaused(Exception):
    pass


class RangeUnsupported(Exception):
    pass


class DownloadError(Exception):
    pass


def format_bytes(value):

    if value is None:
        return "--"

    number = float(value)

    for unit in (
        "B",
        "KB",
        "MB",
        "GB",
        "TB"
    ):

        if number < 1024:
            return f"{number:.2f} {unit}"

        number /= 1024

    return f"{number:.2f} PB"


def clean_filename(name):

    name = re.sub(
        r'[<>:"/\\|?*\x00-\x1f]',
        "_",
        str(name)
    ).strip(" .")

    if not name:
        name = "download"

    reserved = {
        "CON",
        "PRN",
        "AUX",
        "NUL"
    }

    reserved.update(
        f"COM{i}" for i in range(1, 10)
    )

    reserved.update(
        f"LPT{i}" for i in range(1, 10)
    )

    if name.split(".")[0].upper() in reserved:
        name = "_" + name

    while len(name.encode("utf-8")) > 190:
        name = name[:-1]

    return name


def publish_file(source, target):

    target = Path(target)

    for index in range(10000):

        if index == 0:

            candidate = target

        else:

            candidate = target.with_name(
                f"{target.stem} ({index})"
                f"{target.suffix}"
            )

        try:

            os.link(source, candidate)

        except FileExistsError:

            continue

        except OSError:

            try:

                output = open(candidate, "xb")

            except FileExistsError:

                continue

            try:

                with output:

                    with open(source, "rb") as src:

                        shutil.copyfileobj(
                            src,
                            output,
                            BUFFER_SIZE
                        )

                    output.flush()

                    os.fsync(output.fileno())

            except Exception:

                candidate.unlink(missing_ok=True)

                raise

        source.unlink(missing_ok=True)

        return candidate

    raise DownloadError(
        "同名文件数量过多，请更换保存目录。"
    )


class ProgressMeter:

    def __init__(self, callback):

        self.callback = callback

        self.lock = threading.Lock()

        self.reset(0, 0)

    def reset(self, completed, total):

        with self.lock:

            self.completed = completed

            self.total = total

            self.last_bytes = completed

            self.last_time = time.monotonic()

    def add(self, count):

        with self.lock:

            self.completed += count

            now = time.monotonic()

            elapsed = now - self.last_time

            if elapsed < 0.35:
                return

            speed = max(
                0.0,
                (self.completed - self.last_bytes)
                / elapsed
            )

            self.last_time = now

            self.last_bytes = self.completed

            if self.total:

                percent = min(
                    99,
                    int(
                        self.completed
                        * 100
                        / self.total
                    )
                )

            else:

                percent = 0

            size_text = (
                format_bytes(self.completed)
                + " / "
                + (
                    format_bytes(self.total)
                    if self.total
                    else "--"
                )
            )

        self.callback(
            percent,
            speed,
            size_text
        )

    def rollback(self, count):

        with self.lock:

            self.completed = max(
                0,
                self.completed - count
            )

            self.last_bytes = self.completed

            self.last_time = time.monotonic()


class HTTPDownloadEngine:

    def __init__(
        self,
        task,
        progress_callback,
        status_callback,
        pause_event
    ):

        self.task = dict(task)

        self.url = self.task["url"]

        self.folder = Path(
            self.task["folder"]
        ).expanduser().resolve()

        self.folder.mkdir(
            parents=True,
            exist_ok=True
        )

        self.filename = clean_filename(
            self.task["filename"]
        )

        self.target = (
            self.folder
            / self.filename
        )

        self.threads = max(
            1,
            min(
                32,
                int(self.task.get("threads", 8))
            )
        )

        self.progress_callback = (
            progress_callback
        )

        self.status_callback = (
            status_callback
        )

        self.pause_event = pause_event

        self.abort_event = threading.Event()

        self.meter = ProgressMeter(
            progress_callback
        )

        self.session_local = threading.local()

        self.headers = {

            "User-Agent":
                "FluxDown/0.3.0",

            "Accept":
                "*/*",

            "Accept-Encoding":
                "identity"
        }

        self.total_size = 0

        self.etag = None

        self.task_key = hashlib.sha256(

            (
                self.url
                + "\n"
                + str(
                    self.task.get(
                        "id",
                        uuid.uuid4().hex
                    )
                )
            ).encode("utf-8")

        ).hexdigest()[:24]

        self.temp_dir = (

            self.folder

            / ".fluxdown"

            / self.task_key
        )

        self.temp_dir.mkdir(
            parents=True,
            exist_ok=True
        )

        self.meta_path = (
            self.temp_dir
            / "metadata.json"
        )

        self.sessions = []

        self.sessions_lock = threading.Lock()

    def session(self):

        if not hasattr(
            self.session_local,
            "session"
        ):

            session = requests.Session()

            session.headers.update(
                self.headers
            )

            self.session_local.session = session

            with self.sessions_lock:

                self.sessions.append(session)

        return self.session_local.session

    def close_sessions(self):

        with self.sessions_lock:

            for session in self.sessions:

                session.close()

            self.sessions.clear()

    def status(self, text):

        self.status_callback(text)

    def check_pause(self):

        if self.pause_event.is_set():

            raise DownloadPaused(
                "下载已暂停"
            )

    def wait_retry(self, attempt):

        seconds = min(
            12,
            2 ** attempt
        )

        if self.pause_event.wait(seconds):

            raise DownloadPaused(
                "下载已暂停"
            )

    def check_response(self, response):

        response.raise_for_status()

        content_type = (
            response.headers.get(
                "Content-Type",
                ""
            ).lower()
        )

        if "text/html" in content_type:

            raise DownloadError(
                "该地址返回的是网页，而不是文件。"
                "可能是网盘分享页面或登录页面。"
            )

        encoding = response.headers.get(
            "Content-Encoding",
            "identity"
        ).lower()

        if encoding not in ("", "identity"):

            raise DownloadError(
                "服务器返回了压缩传输内容，"
                "当前下载模式不支持。"
            )

    def probe(self):

        self.status(
            "检测服务器能力"
        )

        self.check_pause()

        headers = {

            "Range": "bytes=0-0"
        }

        try:

            with self.session().get(

                self.url,

                headers=headers,

                stream=True,

                timeout=TIMEOUT,

                allow_redirects=True

            ) as response:

                if response.status_code != 206:

                    return False

                self.check_response(response)

                value = response.headers.get(
                    "Content-Range",
                    ""
                )

                match = re.fullmatch(
                    r"bytes 0-0/(\d+)",
                    value.strip()
                )

                if not match:
                    return False

                self.total_size = int(
                    match.group(1)
                )

                self.etag = (
                    response.headers.get(
                        "ETag"
                    )
                )

                if not self.etag:

                    return False

                if self.etag.startswith("W/"):

                    return False

                if self.total_size < CHUNK_SIZE:

                    return False

                return True

        except requests.RequestException:

            return False

    def prepare_metadata(self):

        metadata = {

            "version": 1,

            "size": self.total_size,

            "etag": self.etag,

            "chunk_size": CHUNK_SIZE
        }

        previous = None

        if self.meta_path.exists():

            try:

                previous = json.loads(

                    self.meta_path.read_text(
                        encoding="utf-8"
                    )
                )

            except (
                OSError,
                ValueError
            ):

                previous = None

        if previous != metadata:

            for item in self.temp_dir.glob(
                "segment-*"
            ):

                item.unlink(
                    missing_ok=True
                )

        temporary = (
            self.temp_dir
            / "metadata.tmp"
        )

        temporary.write_text(

            json.dumps(
                metadata,
                ensure_ascii=False
            ),

            encoding="utf-8"
        )

        os.replace(
            temporary,
            self.meta_path
        )

    def get_segment_path(self, index):

        return (

            self.temp_dir

            / f"segment-{index:08d}.part"
        )

    def create_segments(self):

        segments = []

        index = 0

        start = 0

        while start < self.total_size:

            end = min(

                self.total_size - 1,

                start + CHUNK_SIZE - 1
            )

            segments.append(
                (
                    index,
                    start,
                    end
                )
            )

            start = end + 1

            index += 1

        return segments

    def download_segment(
        self,
        index,
        start,
        end
    ):

        expected_size = (
            end - start + 1
        )

        output_path = (
            self.get_segment_path(index)
        )

        headers = {

            "Range":
                f"bytes={start}-{end}",

            "If-Range":
                self.etag
        }

        for attempt in range(MAX_ATTEMPTS):

            self.check_pause()

            if self.abort_event.is_set():
                return

            transferred = 0

            try:

                with self.session().get(

                    self.url,

                    headers=headers,

                    stream=True,

                    timeout=TIMEOUT,

                    allow_redirects=True

                ) as response:

                    if response.status_code in (
                        200,
                        416
                    ):

                        raise RangeUnsupported(
                            "资源已变化或不支持分片。"
                        )

                    self.check_response(response)

                    if response.status_code != 206:

                        raise RangeUnsupported(
                            "未返回有效的206响应。"
                        )

                    expected_range = (
                        f"bytes {start}-{end}"
                        f"/{self.total_size}"
                    )

                    actual_range = (
                        response.headers.get(
                            "Content-Range",
                            ""
                        ).strip()
                    )

                    if actual_range != expected_range:

                        raise RangeUnsupported(
                            "服务器返回分片位置不正确。"
                        )

                    actual_etag = (
                        response.headers.get(
                            "ETag"
                        )
                    )

                    if (
                        actual_etag
                        and actual_etag != self.etag
                    ):

                        raise RangeUnsupported(
                            "下载期间文件版本发生变化。"
                        )

                    with open(
                        output_path,
                        "wb"
                    ) as output:

                        for block in response.iter_content(
                            BUFFER_SIZE
                        ):

                            self.check_pause()

                            if self.abort_event.is_set():
                                return

                            if not block:
                                continue

                            if (
                                transferred
                                + len(block)
                                > expected_size
                            ):

                                raise RangeUnsupported(
                                    "分片数据超过预期长度。"
                                )

                            output.write(block)

                            transferred += len(block)

                            self.meter.add(
                                len(block)
                            )

                    if transferred != expected_size:

                        raise requests.ConnectionError(
                            "分片传输不完整"
                        )

                return

            except (
                requests.RequestException
            ) as exc:

                self.meter.rollback(
                    transferred
                )

                output_path.unlink(
                    missing_ok=True
                )

                if attempt + 1 >= MAX_ATTEMPTS:

                    raise DownloadError(
                        f"第{index + 1}个分片下载失败："
                        f"{exc}"
                    ) from exc

                self.status(
                    f"分片重试 {attempt + 1}"
                )

                self.wait_retry(attempt)

    def merge_segments(self, segments):

        self.status(
            "正在合并并检查文件"
        )

        merged = (
            self.temp_dir
            / "merged.tmp"
        )

        with open(merged, "wb") as output:

            for index, start, end in segments:

                self.check_pause()

                path = self.get_segment_path(
                    index
                )

                expected_size = (
                    end - start + 1
                )

                if not path.exists():

                    raise DownloadError(
                        "存在缺失分片，请继续下载。"
                    )

                if (
                    path.stat().st_size
                    != expected_size
                ):

                    raise DownloadError(
                        "分片长度校验失败。"
                    )

                with open(
                    path,
                    "rb"
                ) as source:

                    shutil.copyfileobj(
                        source,
                        output,
                        BUFFER_SIZE
                    )

            output.flush()

            os.fsync(
                output.fileno()
            )

        if (
            merged.stat().st_size
            != self.total_size
        ):

            raise DownloadError(
                "最终文件长度与服务器不一致。"
            )

        self.check_pause()

        return publish_file(
            merged,
            self.target
        )

    def multi_download(self):

        self.prepare_metadata()

        segments = self.create_segments()

        pending = queue.Queue()

        completed = 0

        for index, start, end in segments:

            path = self.get_segment_path(
                index
            )

            expected_size = end - start + 1

            if (
                path.exists()
                and path.stat().st_size
                == expected_size
            ):

                completed += expected_size

            else:

                path.unlink(
                    missing_ok=True
                )

                pending.put(
                    (
                        index,
                        start,
                        end
                    )
                )

        self.meter.reset(
            completed,
            self.total_size
        )

        workers = min(
            self.threads,
            max(1, pending.qsize())
        )

        self.status(
            f"多连接下载 · {workers}路"
        )

        def worker():

            while not self.abort_event.is_set():

                self.check_pause()

                try:

                    item = pending.get_nowait()

                except queue.Empty:

                    return

                try:

                    self.download_segment(
                        *item
                    )

                except Exception:

                    self.abort_event.set()

                    raise

                finally:

                    pending.task_done()

        with ThreadPoolExecutor(
            max_workers=workers
        ) as pool:

            futures = [

                pool.submit(worker)

                for _ in range(workers)
            ]

            for future in futures:

                future.result()

        self.check_pause()

        return self.merge_segments(
            segments
        )

    def single_download(self):

        self.status(
            "普通连接下载"
        )

        partial = (
            self.temp_dir
            / "single.part"
        )

        for attempt in range(MAX_ATTEMPTS):

            self.check_pause()

            try:

                with self.session().get(

                    self.url,

                    stream=True,

                    timeout=TIMEOUT,

                    allow_redirects=True

                ) as response:

                    self.check_response(response)

                    if response.status_code != 200:

                        raise DownloadError(
                            "服务器没有返回完整文件。"
                        )

                    total = int(

                        response.headers.get(
                            "Content-Length",
                            0
                        )
                    )

                    self.total_size = total

                    self.meter.reset(
                        0,
                        total
                    )

                    received = 0

                    with open(
                        partial,
                        "wb"
                    ) as output:

                        for block in response.iter_content(
                            BUFFER_SIZE
                        ):

                            self.check_pause()

                            if not block:
                                continue

                            output.write(block)

                            received += len(block)

                            self.meter.add(
                                len(block)
                            )

                        output.flush()

                        os.fsync(
                            output.fileno()
                        )

                    if (
                        total
                        and received != total
                    ):

                        raise requests.ConnectionError(
                            "下载长度不完整。"
                        )

                    self.check_pause()

                    self.total_size = received

                    return publish_file(
                        partial,
                        self.target
                    )

            except requests.RequestException as exc:

                if isinstance(
                    exc,
                    requests.HTTPError
                ):

                    response = exc.response

                    if (
                        response is not None
                        and response.status_code
                        in (400, 401, 403, 404, 410)
                    ):

                        raise DownloadError(

                            f"服务器返回 HTTP "
                            f"{response.status_code}，"
                            "请检查链接有效性或访问权限。"

                        ) from exc

                if attempt + 1 >= MAX_ATTEMPTS:

                    raise DownloadError(
                        f"网络连接失败：{exc}"
                    ) from exc

                self.status(
                    f"正在重试 {attempt + 1}"
                )

                self.wait_retry(attempt)

    def run(self):

        try:

            self.check_pause()

            use_ranges = self.probe()

            if use_ranges:

                try:

                    result = self.multi_download()

                except RangeUnsupported:

                    self.abort_event.clear()

                    self.status(
                        "分片不可用，切换普通下载"
                    )

                    result = self.single_download()

            else:

                result = self.single_download()

            final_size = (
                result.stat().st_size
            )

            self.progress_callback(

                100,

                0.0,

                format_bytes(final_size)
            )

            shutil.rmtree(
                self.temp_dir,
                ignore_errors=True
            )

            return result

        finally:

            self.close_sessions()
```

---

# 第三步：保存这个文件

点击右上角绿色按钮：

**Commit changes...**

提交说明可以填写：

```text
Add FluxDown v0.3.0 HTTP download engine
```

保持提交到当前 `dev-v03` 分支，然后点击绿色的 **Commit changes**。

---

# 第四步：将新内核集成到原来的下载器中

创建完成后，点击：

## 👉 [编辑测试分支中的 main.py](https://github.com/yigedapangzi123/my-downloader/edit/dev-v03/main.py)

这次不需要清空整个文件，只需要修改几个地方。

### 修改位置一：导入新内核

找到：

```python
import requests
import yt_dlp
```

在下面增加：

```python
from download_engine import (
    HTTPDownloadEngine,
    DownloadPaused as EnginePaused
)
```

修改完成后应该是：

```python
import requests
import yt_dlp

from download_engine import (
    HTTPDownloadEngine,
    DownloadPaused as EnginePaused
)
```

### 修改位置二：接入新的下载引擎

找到原来的：

```python
    def download_multithread(self):
```

从这一行开始，删除整个旧的普通下载方法，直到下面这一行之前：

```python
    def download_youtube_boosted(self):
```

注意保留 `download_youtube_boosted` 及其后面的代码。

将删除的部分替换为：

```python
    def download_multithread(self):

        def update_progress(
            percent,
            speed,
            size_text
        ):

            self.progress.emit(

                self.task_id,

                int(percent),

                float(speed),

                size_text
            )

        def update_status(text):

            self.status_changed.emit(

                self.task_id,

                text
            )

        engine = HTTPDownloadEngine(

            task=self.task,

            progress_callback=update_progress,

            status_callback=update_status,

            pause_event=self.stop_event
        )

        try:

            saved_file = engine.run()

            self.title_changed.emit(

                self.task_id,

                saved_file.name
            )

        except EnginePaused:

            raise DownloadPaused()
```

### 修改位置三：更新软件版本

找到：

```python
self.setWindowTitle("FluxDown v0.2.0 · IDM级多线程极速下载器")
```

替换为：

```python
self.setWindowTitle("FluxDown v0.3.0 · 流光全能下载器")
```

找到：

```python
subtitle = QLabel("IDM 级极速版 v0.2.0")
```

替换为：

```python
subtitle = QLabel("全能下载器 v0.3.0")
```

### 修改位置四：调整默认线程

找到：

```python
self.thread_spin.setValue(16)
```

修改为：

```python
self.thread_spin.setValue(8)
```

默认使用8个连接，依然允许手动选择其他连接数量。不是所有服务器都适合16个连接。

### 修改位置五：修复任务线程管理

找到：

```python
w.finished.connect(lambda: self.on_worker_fin(w))
```

替换为：

```python
w.finished.connect(self.on_worker_fin)
```

再找到：

```python
    def on_worker_fin(self, w):
```

替换成：

```python
    def on_worker_fin(self):

        w = self.sender()
```

原来这个方法后面的代码保留。

这是为了避免多个任务同时运行时，旧代码中的匿名函数引用错下载任务。

完成后点击绿色 **Commit changes** 保存。

---

# 第五步：确认工程文件

现在测试分支应该有这些文件：

```text
my-downloader/
│
├── .github/
│   └── workflows/
│       └── build.yml
│
├── README.md
├── desktop.py
├── main.py
├── requirements.txt
└── download_engine.py          ← 新增加的下载内核
```

**暂时不要合并到 main 分支。** 你原来的自动发布配置监听的是 `main`，而我们现在使用 `dev-v03` 开发，避免未经测试的新代码直接覆盖原来的正式下载包。

---

# 第六步：接下来开发哪些模块

本次是底层下载内核的第一阶段，后面继续在同一个项目中扩展。

| 模块 | 文件名称 | 开发状态 |
|---|---|---|
| 普通下载引擎 | `download_engine.py` | 🟡 本次源码已提供，待测试 |
| 智能链接识别 | `link_detector.py` | 下一步 |
| SQLite 下载数据库 | `database.py` | 待开发 |
| 网盘统一接口 | `cloud_engine.py` | 待开发 |
| 视频解析中心 | `video_engine.py` | 待开发 |
| FFmpeg 自动集成 | `media_engine.py` | 待开发 |
| 磁力下载 | `torrent_engine.py` | 待开发 |
| 浏览器扩展 | `extension/` | 待开发 |
| 下载自动化测试 | `test_engine.py` | 待添加 |
| 新版自动编译 | `build.yml` | 待更新 |

需要明确的是，新内核目前采用固定连接上限、动态领取分片的方式，并不是完整的自适应带宽算法；分片续传依赖服务器提供稳定的强 ETag，普通单连接回退模式暂时仍会重新下载。分片合并也需要额外磁盘空间。这些后续还需要进一步优化。

**你现在先完成第一步到第四步，把测试分支中的仓库文件列表截图发给我。下一步我们增加真正的统一链接识别模块、任务数据库以及自动测试配置，让新版本通过测试后再发布。**
