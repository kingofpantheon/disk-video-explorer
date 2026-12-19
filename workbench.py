# -*- coding: utf-8 -*-
"""带视觉速览的硬盘视频勘探分类器 · 单文件服务

运行时目录结构（EXE 同级）：
    data/
      config.json     配置
      items.json      扫描到的素材清单
      state.json      判定结果
      frames/         抽帧缓存
      grid/           网格缓存
      export/         Excel 输出
"""
try:
    from version import VERSION, BUILD
except Exception:
    VERSION, BUILD = "1.0.0", ""

import time
import os, sys, json, glob, re, time, threading, webbrowser, subprocess, urllib.parse, hashlib, shutil
import zipfile, shutil, tempfile
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

# windowed 打包后 stdout/stderr 是 None，print 会崩；这里兜住
if sys.stdout is None:
    class _Null:
        def write(self, *_a, **_k): pass
        def flush(self): pass
    sys.stdout = _Null()
if sys.stderr is None:
    class _Null2:
        def write(self, *_a, **_k): pass
        def flush(self): pass
    sys.stderr = _Null2()


# ── 路径 ──
FROZEN = getattr(sys, "frozen", False)

# windowed 模式下 stdout/stderr 为 None，print 会抛异常
if FROZEN and sys.stdout is None:
    _logdir = os.path.dirname(sys.executable)
    try:
        _lf = open(os.path.join(_logdir, "run.log"), "a", encoding="utf-8", buffering=1)
        sys.stdout = _lf
        sys.stderr = _lf
    except Exception:
        import io
        sys.stdout = io.StringIO()
        sys.stderr = sys.stdout
# 子进程一律不弹控制台窗口
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_SI = None
if os.name == "nt":
    try:
        _SI = subprocess.STARTUPINFO()
        _SI.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        _SI.wShowWindow = 0          # SW_HIDE
    except Exception:
        _SI = None


def _no_window():
    """给 subprocess 用的隐藏窗口参数（保留，供显式调用）"""
    kw = {"creationflags": CREATE_NO_WINDOW} if os.name == "nt" else {}
    if _SI is not None:
        kw["startupinfo"] = _SI
    return kw


def _fs(p):
    """给 Python 的 os 调用用的路径：Windows 没开长路径支持时，超过 MAX_PATH 的路径
    要加 \\\\?\\ 前缀（os.stat / getsize / open 不认 282 字的长路径，ffmpeg 认）。"""
    try:
        if os.name == "nt" and isinstance(p, str) and len(p) >= 248 and not p.startswith("\\\\?\\"):
            if p.startswith("\\\\"):
                return "\\\\?\\UNC\\" + p.lstrip("\\")
            return "\\\\?\\" + os.path.abspath(p)
    except Exception:
        pass
    return p


# ── 全局补丁：所有子进程一律不弹窗 ──
# ffmpeg / 7z / powershell / explorer 都会被这个接住，不用逐个改调用点。
if os.name == "nt":
    _orig_run = subprocess.run
    def _patched_run(*a, **kw):
        kw.setdefault("creationflags", CREATE_NO_WINDOW)
        if _SI is not None:
            kw.setdefault("startupinfo", _SI)
        kw.setdefault("stdin", subprocess.DEVNULL)
        return _orig_run(*a, **kw)
    subprocess.run = _patched_run

    _orig_popen = subprocess.Popen
    class _PatchedPopen(_orig_popen):
        def __init__(self, *a, **kw):
            kw.setdefault("creationflags", CREATE_NO_WINDOW)
            if _SI is not None:
                kw.setdefault("startupinfo", _SI)
            super().__init__(*a, **kw)
    subprocess.Popen = _PatchedPopen


APP_DIR = os.path.dirname(sys.executable) if FROZEN else os.path.dirname(os.path.abspath(__file__))
RES_DIR = getattr(sys, "_MEIPASS", APP_DIR)
# ── 数据根目录 ──
# 软件本体和数据分开：exe 在「带视觉速览的硬盘视频勘探分类器\」，数据在它外面的「鉴定数据\」。
# 优先级：环境变量 > exe 同级的 data_root.txt > 默认位置
def _resolve_data_root():
    # 1) 环境变量
    env = os.environ.get("WORKBENCH_DATA")
    if env:
        return os.path.abspath(env)
    # 2) exe 目录下放一个 data_root.txt，一行路径
    marker = os.path.join(APP_DIR, "data_root.txt")
    if os.path.exists(marker):
        try:
            with open(marker, encoding="utf-8-sig") as f:
                p = f.read().strip()
            if p:
                p = p.replace("%EXE_DIR%", APP_DIR)
                return os.path.abspath(p)
        except Exception:
            pass
    # 3) 默认（个人版）：桌面「视频整理数据」—— C 盘素材的数据根
    desk = os.path.join(os.path.expanduser("~"), "Desktop")
    return os.path.join(desk, "视频整理数据")


DATA = _resolve_data_root()
TASKS = os.path.join(DATA, "tasks")
FRAMES = os.path.join(DATA, "帧索引")
GRID = os.path.join(DATA, "网格图")
EXPORT = os.path.join(DATA, "导出")
for _d in (DATA, TASKS, FRAMES, GRID, EXPORT):
    try:
        os.makedirs(_d, exist_ok=True)
    except Exception:
        pass
CONFIG_F = os.path.join(DATA, "config.json")
for d in (DATA, TASKS, FRAMES, GRID, EXPORT):
    os.makedirs(d, exist_ok=True)


def load_json(path, default=None):
    if not os.path.exists(path):
        return default
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return default


def task_path(name, fn):
    if not name:
        raise ValueError("task_path: 没有任务名")
    d = os.path.join(TASKS, name)
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, fn)


def _expect_frames(it):
    """这一条按 dur/iv 应该抽多少帧。算不出来返回 0。"""
    try:
        dur = float(it.get("dur") or 0)
        iv = float(it.get("iv") or 0)
    except Exception:
        return 0
    if dur <= 0 or iv <= 0:
        return 0
    return int(dur / iv) + 1


def _frames_ok(it, fd):
    """这一条的帧抽全了没有。

    目录里只要有 jpg 就算「抽过」—— 不检查的话，软件中途被关
    留下的半截目录会被当成完成，卡片显示 38/38，实际少了上百帧。
    """
    try:
        n = len([x for x in os.listdir(fd) if x.lower().endswith(".jpg")])
    except Exception:
        return False
    if n <= 0:
        return False
    # _sig.txt 是一次完整跑完（ffmpeg rc=0）后才写的完成标记：有它就算完成。
    # 有些文件容器声明时长比视频流长（音频拖尾/时长虚标），按 dur/iv 算的
    # 期望张数会多出几张，不能因此永远判「不完整」。
    try:
        if os.path.exists(os.path.join(fd, "_sig.txt")):
            return True
    except Exception:
        pass
    exp = _expect_frames(it)
    if exp <= 0:
        # 算不出期望张数（dur/iv 缺失）又没有完成标记：不算抽完，等重抽补上
        # （以前这里直接放行，dur 丢失后只剩半截帧的条目也被算成了已完成）
        return False
    if n < exp - 2:
        return False
    return True


def _stage_with_real_frames(task_name, cfg, items):
    """把 stage_state 里的 extract.done 换成真实帧目录数。

    stage_state 只记「这一轮跑到哪」，重扫、重开都会归零；
    帧图在 帧索引/<任务>/<键>/ 下，是持久化的。卡片要显示后者。
    """
    st = dict(cfg.get("stage_state") or {})
    ex = dict(st.get("extract") or {})
    total = len([x for x in items if x.get("type") == "视频"])
    done = 0
    zero = 0
    try:
        fd = task_frames_dir()
        if os.path.isdir(fd):
            for it in items:
                if it.get("type") != "视频":
                    continue
                k = rel_key(it)
                d = os.path.join(fd, k)
                try:
                    n = len([x for x in os.listdir(d) if x.lower().endswith(".jpg")]) if os.path.isdir(d) else 0
                except Exception:
                    n = 0
                if n == 0:
                    zero += 1
                    continue
                if _frames_ok(it, d):
                    done += 1
    except Exception:
        done = ex.get("done", 0)
    ex["done"] = done
    ex["total"] = total
    ex["zero"] = zero
    if done >= total and total > 0:
        ex["status"] = "done"
    st["extract"] = ex
    return st


def _same_origin(headers):
    """请求是不是来自本服务自己。

    Origin 存在就以它为准；没有 Origin 再看 Referer。
    拆成 scheme / host / port 精确比 —— 子串匹配会把
    127.0.0.1:8765.attacker.example 这种也放进来。
    """
    def _parse(v):
        try:
            u = urllib.parse.urlparse(v or "")
            return (u.scheme, (u.hostname or "").lower(),
                    u.port or (443 if u.scheme == "https" else 80))
        except Exception:
            return None

    want_port = PORT["v"]
    src = headers.get("Origin") or ""
    if not src:
        src = headers.get("Referer") or ""
    if not src:
        return True          # 同源请求可能不带这两个头，放行
    # 只认 origin-form：scheme://host:port，不带 userinfo / path / query / fragment。
    # http://user@localhost:8765/attacker 这种解析出来的 host 是 localhost，
    # 但它的实际来源不是本服务，不能放。
    try:
        u = urllib.parse.urlparse(src)
    except Exception:
        return False
    if u.username or u.password or u.path not in ("", "/") or u.query or u.fragment:
        return False
    p = _parse(src)
    if p is None:
        return False
    scheme, host, port = p
    return (host in ("127.0.0.1", "localhost", "::1")
            and port == want_port
            and scheme in ("http", "https"))


def _rel_known(rel):
    """rel 是不是当前任务里的条目。

    写接口原来只看 rel 非空就写 —— 随便构造一个键就能往 STATE 里塞，
    统计和导出会带上这些伪造记录。

    先卡类型：JSON 里 rel 可能是数组或对象，直接当字典键会
    TypeError: unhashable type，接口变成 500。
    """
    if not isinstance(rel, str) or not rel:
        return False
    try:
        return any((x.get("rel") or "") == rel for x in ITEMS)
    except Exception:
        return False


def migrate_export_names():
    """旧的 xlsx 叫 鉴定清单_<时间戳>.xlsx，文件名里没有任务名，认不出归属。

    新的命名是 <任务名>_鉴定清单_<时间戳>.xlsx。老的挪到 导出/_旧命名/，
    不删 —— 里面是判过的数据，用户可能要。
    """
    if not os.path.isdir(EXPORT):
        return 0
    old = [f for f in os.listdir(EXPORT)
           if f.startswith("鉴定清单_") and f.lower().endswith(".xlsx")
           and os.path.isfile(os.path.join(EXPORT, f))]
    if not old:
        return 0
    dst = os.path.join(EXPORT, "_旧命名")
    try:
        os.makedirs(dst, exist_ok=True)
    except Exception:
        return 0
    n = 0
    for f in old:
        try:
            os.replace(os.path.join(EXPORT, f), os.path.join(dst, f))
            n += 1
        except Exception:
            pass
    if n:
        _log("导出目录整理：%d 个旧命名清单移到 _旧命名/" % n)
    return n


def migrate_snap_layout():
    """个人版：snap 已改回全局共享（不再按任务分目录），不再做归属整理。"""
    return 0


_TASK_META_CACHE = {}


def _items_meta_cached(name, items_path):
    """items.json → 条数 / 卷列表 / 包数，按文件 mtime+大小 缓存（大任务 20MB+ 不该每次读）。"""
    try:
        stt = os.stat(items_path)
        key = (stt.st_size, stt.st_mtime_ns)
    except Exception:
        return {"count": 0, "vols": [], "pkgs": 0}
    ent = _TASK_META_CACHE.get(name)
    if ent and ent[0] == key:
        return ent[1]
    items = load_json(items_path, []) or []
    meta = {"count": len(items),
            "vols": sorted({x.get("vol") for x in items if x.get("vol")}),
            "pkgs": len({top_pkg_of(x) for x in items if top_pkg_of(x)})}
    _TASK_META_CACHE[name] = (key, meta)
    return meta


def _stage_cheap(cfg):
    """不扫帧目录的阶段状态：直接用 config.json 里存的 stage_state。"""
    st = default_stage_state()
    for k, v in (cfg.get("stage_state") or {}).items():
        if isinstance(v, dict):
            st[k] = dict(v)
    return st


def list_tasks():
    out = []
    for name in sorted(os.listdir(TASKS)):
        d = os.path.join(TASKS, name)
        if not os.path.isdir(d):
            continue
        cfg = load_json(os.path.join(d, "config.json"), {}) or {}
        _ip = os.path.join(d, "items.json")
        _im = _items_meta_cached(name, _ip)
        st = load_json(os.path.join(d, "state.json"), {}) or {}
        if _im["count"] <= 3000:
            # 小任务：逐条数帧目录，卡片上的「抽帧 X/Y / 0 帧 N」按真实帧算
            items = load_json(_ip, []) or []
            _stg = _stage_with_real_frames(name, cfg, items)
        else:
            # 大任务：不逐条扫帧目录 —— 4 万条在 USB 机械盘上要几分钟，
            # 整个 /api/tasks 被拖住，软件重开就是一片黑屏空工作台。
            # 改用 stage_state 里的汇总（do_extract 结束时写的是按完成标记算的实数）。
            _stg = _stage_cheap(cfg)
        if name == CURRENT.get("name"):
            # 当前任务真在跑的阶段用内存标志覆盖 —— config.json 里的 status
            # 可能是旧的（例如 /api/task/load 读盘时覆盖了 STAGE_STATE），
            # 但线程实际还在跑，卡片不能显示成暂停 / 继续。
            if SCAN_STATE.get("running"):
                _stg.setdefault("scan", {})["status"] = "running"
            if EXTRACT_STATE.get("running"):
                _ex = _stg.setdefault("extract", {})
                _ex["status"] = "running"
                if EXTRACT_STATE.get("total"):
                    _ex["total"] = int(EXTRACT_STATE.get("total") or _ex.get("total") or 0)
            if MODEL_STATE.get("running"):
                _stg.setdefault("screen", {})["status"] = "running"
        out.append({
            "name": name,
            "mode": cfg.get("mode", "both"),
            "count": _im["count"],
            "done": sum(1 for v in st.values() if v.get("cat")),
            # 阶段进度，卡片上显示暂停/继续按钮用。
            # 小任务：直接数帧目录（stage_state 可能被旧流程归零）；
            # 大任务：用 stage_state 汇总（见上）
            "stage": _stg,
            "schedule": (cfg.get("prescan") or {}).get("schedule", "immediate"),
            "model_first": bool((cfg.get("prescan") or {}).get("model_first")),
            # 这个任务需要哪些卷（序列号）。前端拿去和当前挂载的卷比，判断设备在不在
            "vols": _im["vols"],
            "pkgs": _im["pkgs"],
            # 定稿状态：卡片上要标「已定稿」，进梳理页要按这个决定是只读还是能改
            "finalized": cfg.get("finalized") or 0,
            "finalized_by": cfg.get("finalized_by") or [],
            "finalized_at": cfg.get("finalized_at") or "",
        })
    return out

VIDEO_EXT = (".mp4", ".avi", ".mkv", ".wmv", ".mov", ".flv", ".vob", ".mpg", ".m4v", ".rmvb", ".rm", ".ts", ".webm")
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif")

# 内置任务，不允许删除
PROTECTED_TASKS = ()      # 没有内置任务，全部可删


DEFAULT_CONFIG = {
    "scan_dir": "",
    "scan_dirs": [],
    "ffmpeg": "",
    "taxonomy": {
        # drag = 拖选时按住的修饰键。空串表示「直接左键拖」。
        # 想加几个拖选组合就加几个档位，各配各的修饰键，不限于两个。
        "categories": [
            {"key": "分类1", "color": "#c0392b", "text": "#ffffff", "hotkey": "ArrowLeft",  "drag": "",      "builtin": True},
            {"key": "分类2", "color": "#d4a017", "text": "#111111", "hotkey": "ArrowRight", "drag": "Shift", "builtin": True},
            {"key": "分类3", "color": "#2e7d32", "text": "#ffffff", "hotkey": "Numpad0",    "drag": "Ctrl",  "builtin": True},
            {"key": "分类4", "color": "#4a9eff", "text": "#000000", "hotkey": "Numpad1",    "drag": "Alt",   "builtin": True},
        ],
        "severities": ["补充1", "补充2", "补充3", "补充4", "补充5"],
        # 操作键。prev/next 翻条目，zoom 放大层（再按一次关掉，不需要单独的关闭键）
        "keys": {
            "prev": "ArrowUp",
            "next": "ArrowDown",
            "zoom": "ControlRight",
        },
    },
    "model": {"enabled": False, "base_url": "", "api_key": "", "model": "",
              "concurrency": 4, "provider": "deepseek"},
    # 交接模式：阶段 3 不走 HTTP，把判档交给 dsh headless 起一个带规则的 agent。
    # 目录写成 handoff 案卷，命令行发一句话，agent 自己读、自己判、自己写回 state.json。
    "handoff": {
        "enabled": False,
        "dsh": "dsh",                       # dsh 可执行文件，PATH 里有就写 dsh
        "profile": "headless",
        "permission_mode": "danger-full-access",
        "api_key_env": "DEEPSEEK_API_KEY",  # headless 从这个环境变量读凭据
        "timeout_sec": 7200,                # 单次交接最长等 2 小时
        "frames_per_item": 4,               # 每条抽几张高清单帧进案卷
        "frame_width": 1280,
    },
    "provider_keys": {},
    # 抽帧档位：每一档的间隔秒数，实际帧数 = 时长 / 间隔，无上限
    "sample": {"s1": 1, "s5": 5, "s10": 10, "s20": 20, "s30": 30},
    # fixed = 固定间隔；scene = 镜头变动 + 时间兜底。两者都本地跑，不调模型
    "frame_mode": "fixed",
    "scene_threshold": 0.3,
    "mode": "both",
    # 任务级扫描设置。新建任务时写入任务 config.json，覆盖这里的默认值
    "prescan": {
        "model_first": True,      # 模型先行初筛
        "review_pass": 1,         # 人工审核次数：1 或 2
        "schedule": "immediate",
        "offpeak": {"start": "00:00", "end": "09:00"},
        # 扫描后是否自动解压压缩包
        "auto_unzip": True,
    },
}

def data_root_for_dirs(dirs):
    """个人版数据根规则：素材在 C: → 桌面\视频整理数据；别的盘 → X:\视频整理数据。"""
    try:
        for d in (dirs or []):
            if not d:
                continue
            p0 = os.path.abspath(d)
            drv = os.path.splitdrive(p0)[0]
            if not drv:
                continue
            if drv.upper() == "C:":
                return os.path.join(os.path.expanduser("~"), "Desktop", "视频整理数据")
            return os.path.join(drv + os.sep, "视频整理数据")
    except Exception:
        pass
    return ""


def consolidate_archived():
    """把「归档任务」（删掉的卡片）里处理过的东西，汇成一个「已处理汇总」卡片。
    已有卡片不动；按 rel 去重（幂等）。返回新加条数。"""
    try:
        arc = os.path.join(DATA, "归档任务")
        if not os.path.isdir(arc):
            return 0
        adirs = [os.path.join(arc, d) for d in sorted(os.listdir(arc))
                 if os.path.isdir(os.path.join(arc, d))]
        if not adirs:
            return 0
        name = "已处理汇总"
        td = os.path.join(TASKS, name)
        items = load_json(os.path.join(td, "items.json"), []) or []
        seen = {it.get("rel") or it.get("path") for it in items}
        st = load_json(os.path.join(td, "state.json"), {}) or {}
        cfg = load_json(os.path.join(td, "config.json"), {}) or {}
        n_add = 0
        for ad in adirs:
            ai = load_json(os.path.join(ad, "items.json"), []) or []
            ast = load_json(os.path.join(ad, "state.json"), {}) or {}
            for it in ai:
                k = it.get("rel") or it.get("path")
                if not k or k in seen:
                    continue
                seen.add(k)
                items.append(it)
                n_add += 1
            for k, v in ast.items():
                if k not in st:
                    st[k] = v
            if not cfg:
                cfg = load_json(os.path.join(ad, "config.json"), {}) or {}
        if n_add or not os.path.isdir(td):
            os.makedirs(td, exist_ok=True)
            for _i, _it in enumerate(items, 1):
                _it["id"] = _i
            save_json(os.path.join(td, "items.json"), items)
            save_json(os.path.join(td, "state.json"), st)
            save_json(os.path.join(td, "config.json"), dict(cfg or {}))
            _log("归档汇入卡片「%s」：新增 %d 条" % (name, n_add))
        return n_add
    except Exception as e:
        _log("consolidate_archived 出错: %s" % e)
        return 0


def use_data_root(new_root):
    """切换数据根（个人版）：数据随素材盘走，或者打开移动硬盘上的数据文件夹。

    切完：DATA/TASKS/FRAMES/GRID/EXPORT/CONFIG_F 跟着换，重读该根的 config.json，
    写 data_root.txt（下次启动直接用它），载入该根的最后一个任务 / 第一个任务。
    """
    global DATA, TASKS, FRAMES, GRID, EXPORT, CONFIG_F, CFG
    new_root = os.path.abspath(new_root or "")
    if not new_root:
        raise ValueError("空路径")
    os.makedirs(new_root, exist_ok=True)
    DATA = new_root
    TASKS = os.path.join(DATA, "tasks")
    FRAMES = os.path.join(DATA, "帧索引")
    GRID = os.path.join(DATA, "网格图")
    EXPORT = os.path.join(DATA, "导出")
    for _d in (DATA, TASKS, FRAMES, GRID, EXPORT):
        try:
            os.makedirs(_d, exist_ok=True)
        except Exception:
            pass
    CONFIG_F = os.path.join(DATA, "config.json")
    CFG = load_json(CONFIG_F, {}) or {}
    for k, v in DEFAULT_CONFIG.items():
        CFG.setdefault(k, v)
    save_json(CONFIG_F, CFG)
    # 记住：下次启动直接进这个数据根
    try:
        with open(os.path.join(APP_DIR, "data_root.txt"), "w", encoding="utf-8") as f:
            f.write(DATA)
    except Exception:
        pass
    try:
        _TOP_MEM.clear(); _GRID_MEM.clear(); _COVER_MEM.clear()
    except Exception:
        pass
    CURRENT["name"] = ""
    try:
        ITEMS.clear()
    except Exception:
        pass
    try:
        STATE.clear()
    except Exception:
        pass
    try:
        consolidate_archived()
    except Exception:
        pass
    try:
        _last = load_json(os.path.join(DATA, "last_task.json"), {}) or {}
        _nm = _last.get("name") or ""
        _tk = [x for x in sorted(os.listdir(TASKS)) if os.path.isdir(os.path.join(TASKS, x))]
        if _nm not in _tk:
            _nm = _tk[0] if _tk else ""
        if _nm:
            load_task(_nm)
    except Exception as _e:
        _log("use_data_root 载入任务失败: %s" % _e)
    _log("切换数据根 → %s" % DATA)
    return DATA


_JSON_LOCK = threading.RLock()


def save_json(path, obj):
    """写 JSON。加锁 + 原子替换。

    HTTP 线程和 pipeline worker 会同时写 config.json / state.json，
    不加锁会互相覆盖：A 读到旧值 → B 读到旧值 → B 先写 → A 后写把 B 的改动抹掉。
    临时文件名带线程号，避免两个线程撞同一个 .tmp。
    """
    with _JSON_LOCK:
        tmp = "%s.%d.tmp" % (path, threading.get_ident())
        try:
            # 序列化也在锁内，且失败重试一次 ——
            # 别的线程在锁外改 dict 时 json.dump 会抛
            # "dictionary changed size during iteration"，重试基本都能过。
            for _try in range(2):
                try:
                    text = json.dumps(obj, ensure_ascii=False, indent=1)
                    break
                except RuntimeError:
                    if _try == 1:
                        raise
                    time.sleep(0.05)
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, path)
        except Exception as e:
            # 静默失败会让「已保存」变成谎话，至少留一行
            try:
                print("[save_json] %s: %s" % (path, e), file=sys.stderr)
            except Exception:
                pass
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except Exception:
                pass

CFG = load_json(CONFIG_F, {}) or {}
for k, v in DEFAULT_CONFIG.items():
    CFG.setdefault(k, v)
save_json(CONFIG_F, CFG)

PORT = {"v": int(os.environ.get("WORKBENCH_PORT") or 8775)}  # 8775：和本家(鉴定工作台 8765)分开端口，两个能同时开
CURRENT = {"name": ""}
REMAP = {}          # 最近一次 remap_paths 的结果，前端要显示设备状态

ITEMS = []
STATE = {}


def load_task(name):
    """切换当前任务，载入它的 items / state / config"""
    global ITEMS, STATE, CFG
    CURRENT["name"] = name
    try:
        save_json(os.path.join(DATA, "last_task.json"), {"name": CURRENT["name"]})
    except Exception:
        pass
    ITEMS = load_json(task_path(name, "items.json"), []) or []
    STATE = load_json(task_path(name, "state.json"), {}) or {}
    tcfg = load_json(task_path(name, "config.json"), {}) or {}
    # 目录严格跟任务走：任务里没有就是空，不沿用上一个任务的
    CFG["scan_dir"] = tcfg.get("scan_dir", "")
    CFG["scan_dirs"] = tcfg.get("scan_dirs", []) or []
    for k in ("mode", "ffmpeg"):
        if k in tcfg:
            CFG[k] = tcfg[k]
    # 任务级扫描设置覆盖全局
    if isinstance(tcfg.get("prescan"), dict):
        CFG.setdefault("prescan", {})
        CFG["prescan"].update(tcfg["prescan"])
    # 抽帧档位也允许任务级覆盖
    if isinstance(tcfg.get("sample"), dict):
        CFG.setdefault("sample", {})
        CFG["sample"].update(tcfg["sample"])
    # 终审锁定状态：定稿之后三个环节都不许再写
    CFG["finalized"] = tcfg.get("finalized") or 0
    CFG["finalized_by"] = tcfg.get("finalized_by") or []
    CFG["finalized_at"] = tcfg.get("finalized_at") or ""
    # 恢复该任务的阶段进度（关掉软件再打开能看到停在哪儿）
    load_stage_state()
    resume_stage_state()
    try:
        migrate_snap_layout()
    except Exception:
        pass
    try:
        migrate_export_names()
    except Exception:
        pass
    prune_state()
    migrate_taxonomy()
    try:
        REMAP = remap_paths()
    except Exception as e:
        REMAP = {"ok": False, "missing": 0, "err": str(e)}
    _log("打开任务 %s：%s" % (CURRENT["name"], REMAP.get("remapped", 0)))
    return ITEMS

def save_task_cfg():
    tcfg = {
        "scan_dir": CFG.get("scan_dir", ""),
        "scan_dirs": CFG.get("scan_dirs", []),
        "mode": CFG.get("mode", "both"),
        "ffmpeg": CFG.get("ffmpeg", ""),
        "prescan": CFG.get("prescan", {}),
        "sample": CFG.get("sample", {}),
        # 阶段进度必须一起存，否则每次保存配置都会把它冲成 null
        "stage_state": STAGE_STATE,
        # 终审锁定：非 0 表示已定稿，三个环节都不许再写
        "finalized": CFG.get("finalized") or 0,
        "finalized_by": CFG.get("finalized_by") or [],
        "finalized_at": CFG.get("finalized_at") or "",
    }
    save_json(task_path(CURRENT["name"], "config.json"), tcfg)


def create_task(name, mode, scan_dirs, prescan=None):
    name = (name or "").strip() or ("任务_" + time.strftime("%m%d_%H%M"))
    name = re.sub(r'[\\/:*?"<>|]', "_", name)
    d = os.path.join(TASKS, name)

    # 同名任务已存在且有数据时拒绝，不拿旧数据当新任务
    ip = os.path.join(d, "items.json")
    if os.path.exists(ip):
        try:
            old_items = load_json(ip, []) or []
        except Exception:
            old_items = []
        if old_items:
            return None

    os.makedirs(d, exist_ok=True)
    scan_dirs = list(scan_dirs or [])
    cfg = {"scan_dir": (scan_dirs[0] if scan_dirs else ""),
           "scan_dirs": scan_dirs,
           "mode": mode,
           "ffmpeg": "",
           "sample": dict(DEFAULT_CONFIG.get("sample") or {}),
           "stage_state": default_stage_state()}
    cfg["prescan"] = dict(DEFAULT_CONFIG.get("prescan") or {})
    cfg["prescan"].update(prescan or {})

    save_json(os.path.join(d, "config.json"), cfg)
    save_json(os.path.join(d, "items.json"), [])
    save_json(os.path.join(d, "state.json"), {})

    # 内存立刻切到新任务，否则后续扫描会写回上一个任务
    ITEMS.clear()
    STATE.clear()
    for k in STAGE_STATE:
        STAGE_STATE[k] = {"status": "idle", "done": 0, "total": 0, "cur": ""}
    for k in STAGE_STOP:
        STAGE_STOP[k] = False
        STAGE_PAUSE[k] = False
    with QUEUE_LOCK:
        STAGE_QUEUE.clear()
    SCAN_STATE.update(running=False, done=0, total=0, cur="")
    EXTRACT_STATE.update(running=False, done=0, total=0, cur="")
    MODEL_STATE.update(running=False, done=0, total=0, cur="", err="")
    CFG.clear()
    CFG.update(load_json(CONFIG_F, {}) or {})
    CFG.update(cfg)
    CURRENT["name"] = name
    return name


def find_ffmpeg():
    if CFG.get("ffmpeg") and os.path.exists(CFG["ffmpeg"]):
        return CFG["ffmpeg"]
    for name in ("ffmpeg.exe", "ffmpeg"):
        p = os.path.join(APP_DIR, name)
        if os.path.exists(p):
            return p
        p = os.path.join(RES_DIR, name)
        if os.path.exists(p):
            return p
    return "ffmpeg"

FFMPEG = find_ffmpeg()

def probe_meta(path):
    """ffmpeg -i 一次取三样：时长（秒）、宽、高。不依赖 ffprobe。"""
    dur, w, h = 0.0, 0, 0
    try:
        # text=True 会按系统 locale（GBK）解码，ffmpeg 输出 UTF-8，
        # 遇到中文路径或非 ASCII 字符会抛 UnicodeDecodeError，被外层 except 吞成 0.0。
        # 六条 dur=0 的根因就是这个。
        out = subprocess.run([FFMPEG, "-hide_banner", "-i", path],
                             capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=300,
                             stdin=subprocess.DEVNULL)
        err = out.stderr or ""
        m = re.search(r"Duration: (\d+):(\d+):(\d+)\.(\d+)", err)
        if m:
            hh, mi, sec, cs = (int(m.group(1)), int(m.group(2)),
                               int(m.group(3)), int(m.group(4)))
            dur = hh * 3600 + mi * 60 + sec + cs / 100.0
        m2 = re.search(r"Video: .*?(\d{2,5})x(\d{2,5})", err)
        if m2:
            w, h = int(m2.group(1)), int(m2.group(2))
    except Exception:
        pass
    return dur, w, h


def probe_duration(path):
    """用 ffmpeg -i 读时长（秒），不依赖 ffprobe"""
    return probe_meta(path)[0]


def cpu_busy(interval=0.4, samples=3):
    """读系统整体 CPU 占用百分比（0~100）。不依赖第三方库。

    采 samples 次取中位数，单次采样的抖动太大（0.4 秒内可能正好赶上
    ffmpeg 的 I/O 空档），中位数更能代表真实水平。
    """
    vals = [_cpu_busy_once(interval) for _ in range(max(1, samples))]
    vals.sort()
    return vals[len(vals) // 2]


def _cpu_busy_once(interval=0.4):
    """单次采样

    Windows 走 GetSystemTimes 差分；其他平台退回 os.getloadavg 或返回 0。
    """
    if os.name != "nt":
        try:
            return min(100.0, os.getloadavg()[0] / (os.cpu_count() or 1) * 100)
        except Exception:
            return 0.0
    try:
        import ctypes
        from ctypes import wintypes

        class FT(ctypes.Structure):
            _fields_ = [("lo", wintypes.DWORD), ("hi", wintypes.DWORD)]

        def val(f):
            return (f.hi << 32) | f.lo

        k32 = ctypes.windll.kernel32
        idle, kern, user = FT(), FT(), FT()
        k32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user))
        i1, k1, u1 = val(idle), val(kern), val(user)
        time.sleep(interval)
        k32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user))
        i2, k2, u2 = val(idle), val(kern), val(user)
        di, dk, du = i2 - i1, k2 - k1, u2 - u1
        total = dk + du          # kernel 时间已含 idle
        if total <= 0:
            return 0.0
        return max(0.0, min(100.0, (total - di) * 100.0 / total))
    except Exception:
        return 0.0


_FF_LAST = [None]


def ff_threads(reserve=0.10, ceiling=0.90):
    """按当前 CPU 占用算 ffmpeg 线程数，始终留出 reserve 比例的冗余。

    规则：整体占用不允许超过 ceiling。
        n = 核数
        busy = 其他程序当前占用
        可用 = ceiling - busy
        线程 = n * 可用，至少 1

    例子（20 核）：
        空闲 5%   → 可用 85% → 17 线程
        游戏占 40% → 可用 50% → 10 线程
        已经 85%  → 可用 5%  →  1 线程（不抢系统）
    """
    n = os.cpu_count() or 4
    busy = cpu_busy()
    avail = ceiling - busy / 100.0
    # 系统已经很忙时给最低 1 个线程，不硬抢
    if avail <= reserve:
        return 1
    t = int(n * avail)
    t = max(1, min(t, n))
    # 平滑：只限制降档速度，升档不设限
    # 系统突然空闲时立刻吃满；系统变忙时逐步退让，避免线程数来回跳
    last = _FF_LAST[0]
    if last is not None:
        t = max(t, int(last * 0.7))
    _FF_LAST[0] = t
    return max(1, min(t, n))





def frame_width():
    """抽帧宽度：模型初筛任务 720（保模型识别精度）；纯人工 200（省磁盘）。"""
    return 720 if task_model_first() else 200


def build_sample_filter(dur, iv):
    """返回 (滤镜串, 额外参数)。

    两种模式，全部本地计算，不调用任何模型：

    fixed 固定间隔
        fps=1/iv
        ffmpeg 按时间抽帧，简单粗暴，速度快

    scene 镜头变动 + 时间兜底
        select='gt(scene,0.3)+gte(t-prev_selected_t,iv)'
        scene 是 ffmpeg 内置的帧间差异分数（0~1），由 C 代码算相邻帧的
        亮度与色度直方图差异得出，不是神经网络，不需要 API、不联网。
        gt(scene,0.3)           画面换了就出一帧
        gte(t-prev_selected_t,iv) 超过 iv 秒没出帧就强制出一帧，
                                避免长镜头（固定机位）一帧都不出
    """
    mode = (CFG.get("frame_mode") or "fixed").lower()
    thr = float(CFG.get("scene_threshold", 0.3))
    # 宽度按任务是否需要模型：模型初筛 720（保识别精度）；纯人工 200（省磁盘）
    w = frame_width()
    if mode == "scene":
        # 只看镜头变化。固定机位长镜头可能一帧都抽不出来。
        vf = "select=gt(scene\\,%.2f),scale=%d:-1" % (thr, w)
        return vf, ["-fps_mode", "vfr"]
    if mode == "both":
        # 镜头变化 + 到点兜底。长镜头也会按 iv 秒强制出一帧。
        vf = "select=gt(scene\\,%.2f)+gte(t-prev_selected_t\\,%d),scale=%d:-1" % (thr, iv, w)
        return vf, ["-fps_mode", "vfr"]
    # fixed：只按固定间隔
    return "fps=1/%d,scale=%d:-1" % (iv, w), []


def interval_for(dur):
    """按时长选抽帧间隔（秒）。

    实际帧数 = 时长 / 间隔，没有额外上限。
    一分钟片子 60 帧，两小时片子 240 帧，这就是"一两百张"的来源。

    档位：
        ≤1 分钟     每 1 秒一帧    → 最多 60 帧
        ≤5 分钟     每 5 秒一帧    → 最多 60 帧
        ≤15 分钟    每 10 秒一帧   → 最多 90 帧
        ≤30 分钟    每 20 秒一帧   → 最多 90 帧
        >30 分钟    每 30 秒一帧   → 2 小时 240 帧
    """
    s = CFG.get("sample", {}) or {}
    # 时长探不到就按最长档走。
    # 原来返回 1 秒一帧，88 分钟的片子会抽 5300 张，
    # 拼出来的网格几百兆，列表页一次拉上百兆图，整个界面卡死。
    # 探不到时长宁可抽稀，也不能抽成逐秒。
    try:
        dur = float(dur or 0)
    except Exception:
        dur = 0
    if dur <= 0:
        return int(s.get("s30", 30))
    if dur <= 60:   return int(s.get("s1", 1))
    if dur <= 300:  return int(s.get("s5", 5))
    if dur <= 900:  return int(s.get("s10", 10))
    if dur <= 1800: return int(s.get("s20", 20))
    return int(s.get("s30", 30))


def _frame_sig(iv):
    """抽帧方式签名：模式 + 阈值 + 间隔 + 帧宽。变了就重抽覆盖共享帧目录。"""
    mode = (CFG.get("frame_mode") or "fixed").lower()
    try:
        thr = float(CFG.get("scene_threshold", 0.3))
    except Exception:
        thr = 0.3
    return "%s|%.2f|%s|%d" % (mode, thr, iv, frame_width())


def _sig_of(fd):
    try:
        with open(os.path.join(fd, "_sig.txt"), encoding="utf-8") as f:
            return (f.read() or "").strip()
    except Exception:
        return ""

# ── 目录选择 ──
# ═══════════════════════════════════════════════════════════
# 任务包 打包 / 导入
# ═══════════════════════════════════════════════════════════

PACK_MAGIC = "JWGPT-1"      # 带视觉速览的硬盘视频勘探分类器任务包 版本标识
PACK_EXT = ".zip"
# unzip_archives() 靠这个判断哪些文件是压缩包。原来只有名字没定义，
# 扫到压缩包时 NameError 被 catch 吞掉，日志只留一句「解压阶段出错」。
ARCHIVE_EXT = (".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso")


def pick_open(title="选择任务包", filters=""):
    """系统打开文件对话框，返回绝对路径。中文同样走环境变量。"""
    try:
        ps = (
            'Add-Type -AssemblyName System.Windows.Forms;'
            '[Console]::OutputEncoding = [System.Text.Encoding]::UTF8;'
            '$d = New-Object System.Windows.Forms.OpenFileDialog;'
            '$d.Title = $env:WB_TITLE;'
            '$d.Filter = $env:WB_FILTER;'
            'if ($d.ShowDialog() -eq "OK") { Write-Output $d.FileName }'
        )
        env = dict(os.environ)
        env["WB_TITLE"] = title
        env["WB_FILTER"] = filters or "任务包 (*.zip)|*.zip|所有文件 (*.*)|*.*"
        r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=600, env=env, **_no_window())
        return (r.stdout or "").strip()
    except Exception:
        return ""


def pick_save(title="保存任务包", default_name="任务包.zip"):
    """系统另存为对话框，返回绝对路径。

    中文不能拼进 -Command 字符串 —— Windows 命令行按 ANSI 传参，
    PowerShell 收到就是乱码，存出来的文件名也跟着烂。
    标题和默认名走环境变量，输出强制 UTF-8。
    """
    try:
        ps = (
            'Add-Type -AssemblyName System.Windows.Forms;'
            '[Console]::OutputEncoding = [System.Text.Encoding]::UTF8;'
            '$d = New-Object System.Windows.Forms.SaveFileDialog;'
            '$d.Title = $env:WB_TITLE;'
            '$d.FileName = $env:WB_DEFAULT;'
            '$d.Filter = "任务包 (*.zip)|*.zip|" + '
            '"Zip 包 (*.zip)|*.zip|所有文件 (*.*)|*.*";'
            'if ($d.ShowDialog() -eq "OK") { Write-Output $d.FileName }'
        )
        env = dict(os.environ)
        env["WB_TITLE"] = title
        env["WB_DEFAULT"] = default_name
        r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=600, env=env, **_no_window())
        return (r.stdout or "").strip()
    except Exception:
        return ""


def build_manifest(name):
    """生成任务包清单"""
    d = os.path.join(TASKS, name)
    cfg = load_json(os.path.join(d, "config.json"), {}) or {}
    items = load_json(os.path.join(d, "items.json"), []) or []
    st = load_json(os.path.join(d, "state.json"), {}) or {}
    cats = {}
    for v in st.values():
        c = v.get("cat") or ""
        if c:
            cats[c] = cats.get(c, 0) + 1
    return {
        "magic": PACK_MAGIC,
        "task": name,
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "mode": cfg.get("mode", "both"),
        "scan_dirs": cfg.get("scan_dirs", []),
        "count": len(items),
        "judged": sum(cats.values()),
        "cats": cats,
        "tool": "带视觉速览的硬盘视频勘探分类器",
        "version": "1.0",
    }


def export_task(name, out_path):
    """把 data/tasks/<name> 打成 zip，附 manifest.json"""
    d = os.path.join(TASKS, name)
    if not os.path.isdir(d):
        return {"ok": False, "msg": "任务不存在: " + name}
    if not out_path:
        out_path = os.path.join(os.path.expanduser("~"), "Desktop", name + PACK_EXT)
    if not out_path.lower().endswith(".zip"):
        out_path += PACK_EXT

    man = build_manifest(name)
    n_ok = 0
    # 任务包里必须带图和帧，否则对方导入后看到的是空壳 ——
    # 任务目录里只有 json，帧和网格在 data 根下的独立目录。
    # 全帧网格（十几兆一张）只给模型用，也一起带上，对方打开才是同一个页面。
    # 缓存全局共享 → 只把本任务条目的那些 key 打进包
    _keys = set()
    try:
        for _it in (load_json(os.path.join(d, "items.json"), []) or []):
            if _it.get("rel"):
                _keys.add(rel_key(_it))
    except Exception:
        pass
    src_dirs = [
        (d, "task/", 0),
        (FRAMES, "frames/", 1),
        (GRID, "grids/", 2),
        # 列表封面也要带。不带的话，对方没插源盘时左侧列表全是空白格。
        (os.path.join(DATA, "缩略图"), "covers/", 2),
    ]
    try:
        with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            z.writestr("manifest.json", json.dumps(man, ensure_ascii=False, indent=1))
            for base, prefix, kind in src_dirs:
                if not os.path.isdir(base):
                    continue
                if kind == 0:
                    for root, _dirs, files in os.walk(base):
                        for fn in files:
                            fp = os.path.join(root, fn)
                            rel = os.path.relpath(fp, base).replace("\\", "/")
                            try:
                                z.write(fp, prefix + rel)
                                n_ok += 1
                            except Exception:
                                pass
                elif kind == 1:
                    for kn in os.listdir(base):
                        if kn not in _keys:
                            continue
                        sub = os.path.join(base, kn)
                        if not os.path.isdir(sub):
                            continue
                        for fn in os.listdir(sub):
                            fp = os.path.join(sub, fn)
                            if os.path.isfile(fp):
                                try:
                                    z.write(fp, prefix + kn + "/" + fn)
                                    n_ok += 1
                                except Exception:
                                    pass
                else:
                    for kn in _keys:
                        for suf in (".jpg", "_thumb.jpg"):
                            fp = os.path.join(base, kn + suf)
                            if os.path.isfile(fp):
                                try:
                                    z.write(fp, prefix + kn + suf)
                                    n_ok += 1
                                except Exception:
                                    pass
    except Exception as e:
        return {"ok": False, "msg": "打包失败: %s" % e}

    size = os.path.getsize(out_path) if os.path.exists(out_path) else 0
    return {"ok": True, "path": out_path, "files": n_ok,
            "size": size, "manifest": man}
def import_task(zip_path):
    """从 zip 恢复任务"""
    if not zip_path or not os.path.isfile(zip_path):
        return {"ok": False, "msg": "文件不存在"}
    try:
        with zipfile.ZipFile(zip_path, "r") as z:
            names = z.namelist()
            _mans = [i for i in z.infolist() if i.filename == "manifest.json"]
            if not _mans:
                return {"ok": False, "msg": "不是有效的任务包（缺 manifest.json）"}
            if len(_mans) > 1:
                # 同名多条：检查过的那条和 z.read 读到的可能不是同一条
                return {"ok": False, "msg": "任务包里 manifest.json 重复，拒绝导入"}
            if _mans[0].file_size > 1024 * 1024:
                return {"ok": False, "msg": "manifest.json 过大，拒绝导入"}
            with z.open(_mans[0]) as _mf:
                man = json.loads(_mf.read(1024 * 1024 + 1).decode("utf-8"))
            if man.get("magic") != PACK_MAGIC:
                return {"ok": False, "msg": "任务包版本不匹配"}

            # 解压上限。包可能是别人给的，不能信。
            # 校验放在建目录之前：超限直接返回，不留空目录占名字。
            _MAX_FILES = 200000
            _MAX_ONE = 512 * 1024 * 1024          # 单文件 512 MB
            _MAX_TOTAL = 8 * 1024 * 1024 * 1024   # 总解压 8 GB
            _MAX_RATIO = 200                      # 压缩比上限
            _MAX_MAN = 1024 * 1024                # 清单 1 MB
            _infos = z.infolist()
            _use = [i for i in _infos
                    if i.filename.startswith(("task/", "frames/", "grids/", "covers/"))]
            if len(_use) > _MAX_FILES:
                return {"ok": False, "msg": "包里文件太多（%d），拒绝解压" % len(_use)}
            _total = 0
            for _i in _use:
                if _i.file_size > _MAX_ONE:
                    return {"ok": False, "msg": "包里有超大文件（%s），拒绝解压" % _i.filename}
                _total += _i.file_size
                if _i.file_size > 0 and _i.compress_size > 0 and \
                        _i.file_size // max(1, _i.compress_size) > _MAX_RATIO:
                    return {"ok": False, "msg": "包里有异常压缩比（%s），拒绝解压" % _i.filename}
            if _total > _MAX_TOTAL:
                return {"ok": False, "msg": "解压后约 %.1f GB，超过上限，拒绝解压" % (_total / 1073741824.0)}

            base = man.get("task") or "导入任务"
            base = re.sub(r'[\\/:*?"<>|]', "_", base)

            # 重名加后缀
            name = base
            n = 1
            while os.path.isdir(os.path.join(TASKS, name)):
                name = "%s(%d)" % (base, n)
                n += 1
            dest = os.path.join(TASKS, name)
            os.makedirs(dest, exist_ok=True)

            cnt = 0
            for item in names:
                if not item.startswith(("task/", "frames/", "grids/", "covers/")):
                    continue
                pfx = item.split("/", 1)[0] + "/"
                rel = item[len(pfx):]
                if not rel or rel.endswith("/"):
                    continue
                # 防目录穿越。三件事都要做，少一件都能写到任务目录外：
                #   1 "C:/x" 这种盘符开头 —— os.path.join 会把 dest 整个丢掉
                #   2 ".." 段
                #   3 拼完再 realpath 比一次，兜住其余的怪路径
                rel = rel.replace("\\", "/").lstrip("/")
                if ".." in rel.split("/"):
                    continue
                _head = rel.split("/")[0]
                if ("/" in rel and len(_head) == 2 and _head[1] == ":") or rel.startswith("//"):
                    _log("导入跳过带盘符的条目：%s" % rel)
                    continue
                # frames/ 和 grids/ 落在 data 根下的独立目录，不在任务目录里，
                # 所以越界校验的基准必须跟着前缀走 —— 统一拿 dest 比会把帧和网格全拦掉。
                _subdir = {"frames/": "帧索引", "grids/": "网格图", "covers/": "缩略图"}.get(pfx)
                target_dir = dest if pfx == "task/" else os.path.join(DATA, _subdir)
                fp = os.path.join(target_dir, rel.replace("/", os.sep))
                _real = os.path.realpath(target_dir)
                if not os.path.realpath(fp).startswith(_real + os.sep):
                    _log("导入跳过越界条目：%s" % rel)
                    continue
                os.makedirs(os.path.dirname(fp), exist_ok=True)
                with z.open(item) as src, open(fp, "wb") as out:
                    shutil.copyfileobj(src, out, 1024 * 256)
                cnt += 1
    except Exception as e:
        # 解压到一半失败：任务目录和已写出的帧图都是垃圾，留着会占名字、
        # 下次同名导入自动变成 (1)(2)…，用户分不清哪个是好的。
        try:
            if dest and os.path.isdir(dest):
                shutil.rmtree(dest, ignore_errors=True)
            # 缓存是全局共享目录，回滚只删任务目录
        except Exception:
            pass
        return {"ok": False, "msg": "导入失败: %s" % e}

    # 修正 config.json 里的任务名相关字段
    try:
        cfg = load_json(os.path.join(dest, "config.json"), {}) or {}
        cfg["imported_from"] = os.path.basename(zip_path)
        cfg["imported_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        save_json(os.path.join(dest, "config.json"), cfg)
    except Exception:
        pass

    # ── 清单核对 ──
    # manifest 里写着 count（条目数），但那只证明导出时有多少条，
    # 不证明这个包里每个条目都带着帧图。压缩没传完、中间被拷断、
    # 或者对方只拷了 task/ 没拷 frames/，导入照样「成功」，打开全是空壳。
    # 这里逐条比一次，缺什么直接报出来。
    checked = {"items": 0, "with_frames": 0, "missing_frames": [],
               "with_grid": 0, "missing_grid": [],
               "with_cover": 0, "missing_cover": []}
    try:
        _items = load_json(os.path.join(dest, "items.json"), []) or []
        _fd = FRAMES
        _gd = GRID
        _cd = os.path.join(DATA, "缩略图")
        for _it in _items:
            if _it.get("type") != "视频":
                continue
            checked["items"] += 1
            _k = rel_key(_it)
            _d = os.path.join(_fd, _k)
            if os.path.isdir(_d) and any(x.endswith(".jpg") for x in os.listdir(_d)):
                checked["with_frames"] += 1
            else:
                checked["missing_frames"].append(_it.get("name") or _k)
            _g = os.path.join(_gd, _k + ".jpg")
            if os.path.exists(_g) or os.path.exists(os.path.join(_gd, _k + "_thumb.jpg")):
                checked["with_grid"] += 1
            else:
                checked["missing_grid"].append(_it.get("name") or _k)
            # 列表封面。缺了不影响判定，但对方打开列表是一片空白格。
            if os.path.exists(os.path.join(_cd, _k + ".jpg")):
                checked["with_cover"] += 1
            else:
                checked["missing_cover"].append(_it.get("name") or _k)
    except Exception as e:
        _log("导入清单核对失败：%s" % e)

    return {"ok": True, "name": name, "files": cnt, "manifest": man,
            "check": checked}


def pick_dir():
    """弹系统文件夹选择框，返回路径字符串"""
    try:
        ps = (
            'Add-Type -AssemblyName System.Windows.Forms;'
            '$d = New-Object System.Windows.Forms.FolderBrowserDialog;'
            '$d.Description = "选择素材根目录";'
            '$d.ShowNewFolderButton = $false;'
            'if ($d.ShowDialog() -eq "OK") { Write-Output $d.SelectedPath }'
        )
        r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
                           **_no_window())
        return (r.stdout or "").strip()
    except Exception:
        return ""

# ── 扫描 ──
SCAN_STATE = {"running": False, "done": 0, "total": 0, "cur": ""}

DVD_DIRS = ("VIDEO_TS", "AUDIO_TS", "BDMV", "VIDEO_TS ", "video_ts", "bdmv")


def top_pkg_of(it):
    """带缓存的版本。/api/workitems 每次刷新要算 72 遍。"""
    k = it.get("rel") or it.get("path") or ""
    if k in _TOP_MEM:
        return _TOP_MEM[k]
    v = top_pkg_of_raw(it)
    _TOP_MEM[k] = v
    return v


_top_pkg_raw_ = None
def top_pkg_of_raw(it):
    """取某个条目的顶层父包名。

    规则：
        1. 路径里出现 VIDEO_TS / AUDIO_TS / BDMV 这类光盘结构目录时，
           取该类目录的上一级 —— 那是碟片名，同一张碟的所有 VOB 归一组
        2. 否则取扫描根往下第一级目录名
        3. 根目录直接放的文件返回空串

    「按包计数」和「按内容物计数」两种口径都靠这个字段区分。
    """
    # 这个字段的语义是「从哪个压缩包里解出来的」。
    # 没有 from_zip 标记的条目，不是压缩包产物，一律返回空。
    if not it.get("from_zip"):
        return ""

    v = it.get("top_pkg")
    if v and not it.get("_pkg_recalc"):
        # 老数据如果已经算过 DVD 结构，直接用
        rel0 = (it.get("rel") or "").replace("/", os.sep)
        parts0 = [x for x in rel0.split(os.sep) if x]
        if not any(p in DVD_DIRS for p in parts0[:-1]):
            return v

    rel = (it.get("rel") or "").replace("/", os.sep)
    parts = [x for x in rel.split(os.sep) if x]
    if len(parts) <= 1:
        return ""

    # DVD / 蓝光结构：找 VIDEO_TS 这类目录，取它的上一级
    for i, p in enumerate(parts[:-1]):
        if p in DVD_DIRS:
            if i > 0:
                return parts[i - 1]
            return parts[i]      # 极端情况：VIDEO_TS 就是第一级，用它自己

    return parts[0]


def _seven_zip():
    """找 7z 可执行。优先随包的 7-Zip 目录，其次系统安装。"""
    cands = [
        os.path.join(APP_DIR, "7-Zip", "7z.exe"),
        os.path.join(APP_DIR, "7z.exe"),
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
    ]
    for p in cands:
        if os.path.exists(p):
            return p
    return ""


def password_candidates(root, archive_path):
    """从周边挖密码：包名、各级目录名、同级 TXT、空目录名。

    规则跟 OnlyUnzip 那边一致：
        包名去扩展名
        往上每级目录名（到 root 为止）
        同级/上级的空 TXT —— 取文件名
        单行 TXT —— 取整行内容
        空目录名
    每个来源再产出一个「净化后」变体。
    """
    import re as _re

    def clean(t):
        t = t.strip()
        t = _re.sub(r'^[\[{【（(]|[\]}】）)]$', '', t)
        t = _re.sub(
            r'^(?:解压密码|压缩密码|解压码|密码)\s*[:：=是为#@]?\s*', '', t)
        t = _re.sub(r'^(?:passwd|password|pwd|pass|pw)\s*[:：=#@]\s*', '', t, flags=_re.I)
        return t.strip()

    out = []

    def add(v):
        v = (v or "").strip()
        if not v or len(v) > 64:
            return
        if v not in out:
            out.append(v)
        c = clean(v)
        if c and c != v and c not in out:
            out.append(c)

    # 包名
    base = os.path.basename(archive_path)
    add(os.path.splitext(base)[0])

    # 各级目录名
    d = os.path.dirname(archive_path)
    root = os.path.abspath(root)
    while d and os.path.abspath(d) != os.path.abspath(os.path.dirname(root)):
        add(os.path.basename(d))
        if os.path.abspath(d) == root:
            break
        nd = os.path.dirname(d)
        if nd == d:
            break
        d = nd

    # TXT + 空目录
    try:
        for dp, dns, fns in os.walk(os.path.dirname(archive_path)):
            if os.path.abspath(dp) != os.path.abspath(os.path.dirname(archive_path)):
                continue
            for fn in fns:
                if not fn.lower().endswith(".txt"):
                    continue
                fp = os.path.join(dp, fn)
                try:
                    sz = os.path.getsize(fp)
                except Exception:
                    continue
                if sz == 0:
                    add(os.path.splitext(fn)[0])
                    continue
                if sz > 4096:
                    continue
                try:
                    body = open(fp, encoding="utf-8", errors="ignore").read()
                except Exception:
                    continue
                lines = [x for x in body.splitlines() if x.strip()]
                if len(lines) == 1:
                    add(lines[0])
            for dn in dns:
                fp = os.path.join(dp, dn)
                try:
                    if not os.listdir(fp):
                        add(dn)
                except Exception:
                    pass
    except Exception:
        pass

    return out


def try_extract(archive_path, root, timeout=3600):
    """解压一个压缩包到同级同名目录。

    返回 (成功与否, 解压目录, 用到的密码, 说明)
    """
    sz = _seven_zip()
    if not sz:
        return False, "", "", "没找到 7z.exe"

    parent = os.path.dirname(archive_path)
    stem = os.path.splitext(os.path.basename(archive_path))[0]
    outdir = os.path.join(parent, stem)
    n = 1
    while os.path.isdir(outdir) and os.listdir(outdir):
        outdir = os.path.join(parent, "%s(%d)" % (stem, n))
        n += 1
    os.makedirs(outdir, exist_ok=True)

    pws = [""] + password_candidates(root, archive_path)
    last = ""
    for pw in pws:
        # 每次重试前清空，防止上一次失败留下的空目录被当成产出
        try:
            for x in os.listdir(outdir):
                xp = os.path.join(outdir, x)
                if os.path.isdir(xp):
                    import shutil as _sh
                    _sh.rmtree(xp, ignore_errors=True)
                else:
                    try:
                        os.remove(xp)
                    except Exception:
                        pass
        except Exception:
            pass

        cmd = [sz, "x", archive_path, "-o" + outdir, "-y", "-aos",
               "-bso0", "-bsp0"]
        if pw:
            cmd.append("-p" + pw)
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=timeout,
                               stdin=subprocess.DEVNULL,
                               **_no_window())
        except Exception as e:
            last = str(e)
            continue
        if r.returncode == 0:
            return True, outdir, pw, ""
        last = "返回码 %d" % r.returncode
        # 密码错才继续试；其它错误直接放弃
        err = (r.stderr or b"").decode("utf-8", "replace")
        if "Wrong password" not in err and "Can not open" not in err:
            break

    # 全失败但有部分产出，也算部分成功
    try:
        has = os.path.isdir(outdir) and bool(os.listdir(outdir))
    except Exception:
        has = False
    if has:
        return True, outdir, "", "部分解压"
    return False, "", "", last


# 解压出来的目录（小写化后用于比对）。只有这些目录下的文件才算「压缩包产物」。
_ARCHIVE_ROOTS = set()


def unzip_archives(roots, on_step=None):
    """扫描前先把 roots 下的压缩包解开，返回新增的扫描根。

    只处理最外层：解出来的包里如果还有压缩包，交给下一轮扫描。
    """
    extra = []
    done = 0
    for root in roots:
        if not os.path.isdir(root):
            continue
        found = []
        for dp, dns, fns in os.walk(root):
            for fn in fns:
                if os.path.splitext(fn)[1].lower() in ARCHIVE_EXT:
                    found.append(os.path.join(dp, fn))
        for fp in found:
            done += 1
            if on_step:
                on_step(done, len(found), fp)
            ok, outdir, pw, msg = try_extract(fp, root)
            _log("解压 %s -> %s  密码=%r  %s" % (
                os.path.basename(fp), "成功" if ok else "失败", pw, msg))
            if ok and outdir:
                extra.append(outdir)
                _ARCHIVE_ROOTS.add(os.path.normcase(outdir))
    return extra


def default_stage_state():
    return {
        "scan":    {"status": "idle", "done": 0, "total": 0, "cur": ""},
        "extract": {"status": "idle", "done": 0, "total": 0, "cur": ""},
        "screen":  {"status": "idle", "done": 0, "total": 0, "cur": ""},
    }


def resume_stage_state():
    """启动时校正阶段状态。

    上次关软件时正在跑的阶段，此刻进程已经没了，
    把它们标成 paused，界面上显示「继续」，点一下就接着跑。
    """
    try:
        cfg = load_json(task_path(CURRENT["name"], "config.json"), {}) or {}
        st = cfg.get("stage_state") or default_stage_state()
        changed = False
        # 本进程里真在跑着的阶段不能标 paused：从梳理页点「返回工作台」时
        # /work 页面会调 /api/task/load -> load_task -> resume_stage_state()，
        # 一标 paused 工作台卡片就显示成「继续」按钮，可实际抽帧还在跑。
        _live = {"scan": bool(SCAN_STATE.get("running")),
                 "extract": bool(EXTRACT_STATE.get("running")),
                 "screen": bool(MODEL_STATE.get("running"))}
        for k in ("scan", "extract", "screen"):
            v = st.get(k) or {}
            if v.get("status") == "running":
                if _live.get(k):
                    continue
                v["status"] = "paused"
                v["note"] = "上次退出时未完成"
                st[k] = v
                changed = True
        if changed:
            cfg["stage_state"] = st
            save_json(task_path(CURRENT["name"], "config.json"), cfg)
            for k in ("scan", "extract", "screen"):
                if st.get(k):
                    STAGE_STATE[k].update(st[k])
            _log("恢复阶段状态：有未完成的阶段，已标为暂停")
    except Exception as e:
        _log("resume_stage_state 出错: %s" % e)


def prune_state():
    """把 state 里不在 items 中的条目清掉。

    测试时会往 state 里塞临时键，导出和统计都会跟着算错，
    这里按 items 的 rel 和 id 做一次对齐。
    """
    valid = set()
    for it in ITEMS:
        valid.add(it.get("rel"))
        valid.add(str(it.get("id") or ""))
    dead = [k for k in STATE.keys() if k not in valid]
    for k in dead:
        STATE.pop(k, None)
    # 老数据没有 init_cat，把当前值补成初始值。
    # 补完之后用户再改动，changed() 就能算出「已改」有几条。
    filled = 0
    for k, v in STATE.items():
        if isinstance(v, dict) and v.get("cat") and not v.get("init_cat"):
            v["init_cat"] = v["cat"]
            v["init_sev"] = v.get("sev", "")
            v["init_basis"] = v.get("basis", "")
            filled += 1
    if dead or filled:
        _log("state 整理：删无效 %d，补 init_cat %d" % (len(dead), filled))
        save_json(task_path(CURRENT["name"], "state.json"), STATE)
    return len(dead)


def infer_roots():
    """没有配置扫描目录时，从 items 的 path 反推。

    取所有 path 的公共父目录。items 为空就返回空。
    """
    paths = [it.get("path") for it in ITEMS if it.get("path")]
    if not paths:
        return []
    try:
        dirs = [os.path.dirname(p) for p in paths]
        common = os.path.commonpath(dirs)
        # commonpath 可能停在文件所在的那一层，往上再走一层才是扫描根
        return [common]
    except Exception:
        return []


def do_scan_multi(roots):
    SCAN_STATE.update(running=True, done=0, total=0, cur="")
    stage_set("scan", status="running", done=0, total=0, cur="")
    save_stage_state()

    # ── 先解压压缩包 ──
    # 压缩包本身可能是传播物（按包计数），也可能只是收纳（按内容物计数）。
    # 数据采集阶段不做取舍：解开它，把解压目录当作额外的扫描根，
    # 父包名就是压缩包名，两种口径事后都能算。
    if (CFG.get("prescan") or {}).get("auto_unzip", True):
        SCAN_STATE.update(cur="解压压缩包中…")
        try:
            extra = unzip_archives(
                roots,
                on_step=lambda d, t, fp: SCAN_STATE.update(
                    cur="解压 %d/%d %s" % (d, t, os.path.basename(fp))))
            if extra:
                # 不解压目录加进 roots：原 root 的 walk 已经能覆盖到，
                # 加进去会导致同一文件被扫两次（一次带父包，一次不带）
                _log("解压出 %d 个目录，已并入原扫描根" % len(extra))
        except Exception as e:
            _log("解压阶段出错: %s" % e)

    mode = (CFG.get("mode") or "both").lower()
    want_v = mode in ("video", "both")
    want_i = mode in ("image", "both")

    files = []
    for root in roots:
        for r, _, fs in os.walk(root):
            for f in fs:
                ext = os.path.splitext(f)[1].lower()
                if want_v and ext in VIDEO_EXT:
                    files.append((root, os.path.join(r, f)))
                elif want_i and ext in IMAGE_EXT:
                    files.append((root, os.path.join(r, f)))
    SCAN_STATE["total"] = len(files)
    items = []
    for idx, (root, p) in enumerate(files, 1):
        _cur_rel = os.path.basename(p)
        try:
            ext = os.path.splitext(p)[1].lower()
            typ = "视频" if ext in VIDEO_EXT else "图集"
            rel = os.path.relpath(p, root)
            proj = os.path.dirname(rel) or "(根目录)"
            # 顶层父包：从扫描根往下数的第一级目录名。
            # 解压出来的目录名通常就是原压缩包名，用它把同一包的内容归到一组，
            # 便于「按包计数」和「按内容物计数」两种口径随时切换。
            parts = [x for x in rel.split(os.sep) if x]
            top_pkg = parts[0] if len(parts) > 1 else ""
            _it = {
                "path": p, "rel": rel, "proj": proj, "top_pkg": top_pkg,
                "name": os.path.basename(p), "type": typ,
                # 超过 248 字符的路径 Python 的 getsize 会抛 WinError 3，要加 \\?\ 前缀
                "mb": round(os.path.getsize(_fs(p)) / 1048576, 1),
                "root": root,
                # 只有扫描根本身是解压出来的目录时，这批文件才算「压缩包产物」
                "from_zip": os.path.normcase(root) in _ARCHIVE_ROOTS,
            }
            tag_source(_it, p)
            items.append(_it)
            _cur_rel = rel
        except Exception as _e:
            # 单个文件读不到元数据不能把整场扫描带走：记一行、跳过、继续
            _log("扫描跳过 %s: %s" % (os.path.basename(p)[:80], str(_e)[:100]))
        SCAN_STATE.update(done=idx, cur=_cur_rel)
    mode = CFG.get("mode", "both")
    if mode == "video":
        items = [x for x in items if x["type"] == "视频"]
    elif mode == "image":
        items = [x for x in items if x["type"] == "图集"]
    global ITEMS
    try:
        # 重扫是增量同步：同路径沿用旧元数据，改名/移动的按内容重新对回旧帧，
        # 新增的留给 do_extract(force=False) 补抽，不在路径下的清掉帧。
        items = _scan_merge(ITEMS, items)
    except Exception as _e:
        _log("重扫合并出错: %s" % _e)
    ITEMS = items
    try:
        prune_state()
    except Exception as _e:
        _log("重扫后 state 整理出错: %s" % _e)
    save_json(task_path(CURRENT["name"], "state.json"), STATE)
    save_json(task_path(CURRENT["name"], "items.json"), ITEMS)
    SCAN_STATE.update(running=False, cur="")
    stage_set("scan", status="done", done=SCAN_STATE["total"], total=SCAN_STATE["total"], cur="")
    save_stage_state()
    _log("扫描完成 任务=%s 条目=%d mode=%s" % (
        CURRENT["name"], len(ITEMS), mode))
    SCAN_STATE.update(running=False, cur="")


def _scan_thread(roots):
    """线程入口：扫描抛了异常要把状态复位/标失败，不然界面永远卡在「扫描中」不动。"""
    try:
        do_scan_multi(roots)
    except Exception as e:
        _log("扫描出错: %s" % e)
        try:
            SCAN_STATE.update(running=False, cur="")
            stage_set("scan", status="failed", cur=str(e)[:80])
            save_stage_state()
        except Exception:
            pass


def do_scan(root):
    SCAN_STATE.update(running=True, done=0, total=0, cur="")
    items = []
    files = []
    for r, _, fs in os.walk(root):
        for f in fs:
            ext = os.path.splitext(f)[1].lower()
            if ext in VIDEO_EXT or ext in IMAGE_EXT:
                files.append(os.path.join(r, f))
    SCAN_STATE["total"] = len(files)
    for idx, p in enumerate(files, 1):
        ext = os.path.splitext(p)[1].lower()
        typ = "视频" if ext in VIDEO_EXT else "图集"
        rel = os.path.relpath(p, root)
        proj = os.path.dirname(rel) or "(根目录)"
        _it = {
            "path": p, "rel": rel, "proj": proj,
            "name": os.path.basename(p), "type": typ,
            "mb": round(os.path.getsize(p) / 1048576, 1),
            "from_zip": os.path.normcase(root) in _ARCHIVE_ROOTS,
        }
        tag_source(_it, p)
        items.append(_it)
        SCAN_STATE.update(done=idx, cur=rel)
    mode = CFG.get("mode", "both")
    if mode == "video":
        items = [x for x in items if x["type"] == "视频"]
    elif mode == "image":
        items = [x for x in items if x["type"] == "图集"]
    global ITEMS
    ITEMS = items
    save_json(task_path(CURRENT["name"], "items.json"), ITEMS)
    _log("扫描完成 任务=%s root=%s 条目=%d mode=%s" % (
        CURRENT["name"], root, len(ITEMS), mode))
    SCAN_STATE.update(running=False, cur="")

# ── 抽帧 ──
EXTRACT_STATE = {"running": False, "done": 0, "total": 0, "cur": ""}

# 阶段暂停标记：True 表示已暂停，循环里会卡住等
STAGE_PAUSE = {"scan": False, "extract": False, "screen": False}

# 中断标志：点后面的按钮时，把前面的阶段叫停
STAGE_STOP = {"scan": False, "extract": False, "screen": False}

# 阶段顺序，逆序点击时据此决定从哪一步重来
STAGE_ORDER = ["scan", "extract", "screen"]

# 任务队列：点了哪几步就排进来，worker 按 1→2→3 顺序执行。
# 正在跑的阶段不打断，新的排队等它完成。
STAGE_QUEUE = set()
GRID_LOCK = threading.Lock()
QUEUE_LOCK = threading.Lock()

# 梳理页读图 / 拉清单的时间戳：抽帧开新 ffmpeg 前看到它很新就让路 0.8 秒，
# 别跟界面抢 USB 机械盘的读带宽。
_UI_IO_T = 0.0
def _touch_ui_io():
    global _UI_IO_T
    _UI_IO_T = time.time()
READY_LOG = []   # 抽帧完成（写好 _sig.txt）的 rel 顺序记录；梳理页增量插入用

# 各阶段的持久化状态，跟着任务配置存，重启后能续上
STAGE_STATE = {
    "scan":    {"status": "idle", "done": 0, "total": 0, "cur": ""},
    "extract": {"status": "idle", "done": 0, "total": 0, "cur": ""},
    "screen":  {"status": "idle", "done": 0, "total": 0, "cur": ""},
}


def stage_paused(name):
    return bool(STAGE_PAUSE.get(name))


def stage_wait(name):
    """在阶段循环里调用：暂停时原地等待"""
    while STAGE_PAUSE.get(name) and not STAGE_STATE[name].get("stopped"):
        time.sleep(0.5)


def stage_set(name, **kw):
    STAGE_STATE.setdefault(name, {}).update(kw)


def save_stage_state():
    """把三个阶段状态写进任务 config，重启后可恢复"""
    try:
        cfg = load_json(task_path(CURRENT["name"], "config.json"), {}) or {}
        cfg["stage_state"] = STAGE_STATE
        save_json(task_path(CURRENT["name"], "config.json"), cfg)
    except Exception:
        pass


def load_stage_state():
    """从任务 config 恢复阶段状态"""
    try:
        cfg = load_json(task_path(CURRENT["name"], "config.json"), {}) or {}
        st = cfg.get("stage_state") or default_stage_state()
        for k in ("scan", "extract", "screen"):
            if isinstance(st.get(k), dict):
                STAGE_STATE[k].update(st[k])
    except Exception:
        pass


def in_offpeak():
    """当前是否处于 DeepSeek 空闲计费时段。

    官方规则（北京时间）：
        高峰   周一至周五（不含法定节假日）  9:00-12:00  和  14:00-18:00
        空闲   其余全部时段 —— 包括每天 12-14、18-次日 9，以及周末、法定节假日全天

    空闲时段价格是高峰时段的一半。

    算法：
        周六/周日          → 空闲
        在节假日名单里     → 空闲
        工作日 9-12 / 14-18 → 高峰
        其余               → 空闲
    """
    import datetime
    try:
        now = datetime.datetime.now()
        ps = CFG.get("prescan") or {}
        hols = ps.get("holidays") or []
        if now.strftime("%Y-%m-%d") in hols:
            return True
        if now.weekday() >= 5:          # 0=周一 … 5=周六 6=周日
            return True
        t = now.hour * 60 + now.minute
        peak = (9 * 60 <= t < 12 * 60) or (14 * 60 <= t < 18 * 60)
        return not peak
    except Exception:
        return True


def peak_label():
    """给界面看的时段说明"""
    return "高峰 周一至周五 9-12 / 14-18（双倍价）｜其余时段含周末节假日为空闲（半价）"




def _img_b64(path, max_w=8100, max_h=8100):
    """把图片压到 max_w 宽 / max_h 高并转 base64

    接口硬限制宽高各 ≤ 8192，只限宽不管高的话，
    帧多的视频拼出来的长条图会超限，整批初筛 400 全废。
    """
    from PIL import Image
    import io as _io
    im = Image.open(path)
    w, h = im.size
    k = 1.0
    if w > max_w:
        k = min(k, max_w / w)
    if h > max_h:
        k = min(k, max_h / h)
    if k < 1.0:
        im = im.resize((max(1, int(w * k)), max(1, int(h * k))), Image.LANCZOS)
    buf = _io.BytesIO()
    im.convert("RGB").save(buf, "JPEG", quality=95, optimize=False)
    import base64 as _b64
    return _b64.b64encode(buf.getvalue()).decode()


def _pipeline_worker():
    """按 1→2→3 顺序执行队列里的阶段。队列空了就退出。"""
    while True:
        with QUEUE_LOCK:
            todo = [k for k in STAGE_ORDER if k in STAGE_QUEUE]
        if not todo:
            return
        k = todo[0]
        # 前面还有在跑的，等它
        busy = ((k != "scan" and SCAN_STATE.get("running")) or
                (k != "extract" and EXTRACT_STATE.get("running")) or
                (k != "screen" and MODEL_STATE.get("running")))
        if busy:
            time.sleep(0.6)
            continue
        with QUEUE_LOCK:
            STAGE_QUEUE.discard(k)
        # 队列里排上来的阶段是用户明确要跑的：清掉上一次「终止 / 暂停」留下的标记，
        # 否则 extract 的 one() 会直接 return，重抽帧变成 0/N 空转后打回暂停。
        STAGE_STOP[k] = False
        STAGE_PAUSE[k] = False
        try:
            if k == "scan":
                roots = CFG.get("scan_dirs") or []
                if not roots:
                    roots = infer_roots()
                    if roots:
                        _log("扫描目录为空，从 items 反推：%s" % roots)
                        CFG["scan_dirs"] = roots
                        try: save_task_cfg()
                        except Exception: pass
                if not roots:
                    _log("重扫失败：既没有配置扫描目录，items 里也没有路径")
                    stage_set("scan", status="failed", cur="没有扫描目录")
                    save_stage_state()
                    with QUEUE_LOCK:
                        STAGE_QUEUE.clear()      # 清空队列，后面的不再跑
                    return
                do_scan_multi(roots)
                # 扫描失败就别往下走了
                if (STAGE_STATE.get("scan") or {}).get("status") == "failed":
                    with QUEUE_LOCK:
                        STAGE_QUEUE.clear()
                    return
            elif k == "extract":
                # 增量抽帧：已有帧且抽帧方式签名一致就跳过；只补缺帧 / 新条目 /
                # 方式变了的条目。原先的 force=True 会删掉已处理的帧全部重抽。
                do_extract(force=False)
            elif k == "screen":
                # 阶段 3 只有两条路：
                #   交接模式开 → do_handoff，agent 带完整规则判
                #   交接模式关 → 跳过，全部人工判
                # 没有第三条「直连模型」的路：没有规则的模型会拒绝、会写空话，
                # 看起来像在帮忙，实际把口碑做坏。宁可不做。
                hc = CFG.get("handoff") or {}
                if hc.get("enabled"):
                    do_handoff()
                else:
                    _log("阶段 3 跳过：交接模式未启用，全部人工判定")
                    stage_set("screen", status="skipped", total=len(ITEMS), done=0,
                              cur="未启用模型辅助，全部人工判")
                    save_stage_state()
        except Exception as e:
            _log("阶段 %s 出错: %s" % (k, e))
            stage_set(k if k != "extract" else "extract",
                      status="failed", cur=str(e)[:80])
            save_stage_state()


def queue_stages(stages):
    """把几个阶段排进队列，保证有 worker 在跑。"""
    with QUEUE_LOCK:
        for k in stages:
            STAGE_QUEUE.add(k)
    if not any(t.name.startswith("pipeline") for t in threading.enumerate()):
        threading.Thread(target=_pipeline_worker, name="pipeline", daemon=True).start()


MODEL_STATE = {"running": False, "done": 0, "total": 0, "cur": "", "err": ""}
def _resolve_dsh():
    """把配置里的 dsh 解析成可用路径。PATH 里有就返回完整路径。"""
    import shutil as _sh
    hc = CFG.get("handoff") or {}
    d = (hc.get("dsh") or "").strip() or "dsh"
    if os.path.isabs(d):
        return d if os.path.exists(d) else None
    return _sh.which(d)

def probe_model_via_headless():
    """起一个最小 headless 任务，问它能不能看到图片颜色。

    EXE 不碰任何模型 API —— 全部经 harness。这样这个 EXE 从头到尾
    只做两件事：写文件、起进程。模型相关的连接、鉴权、协议全在 harness 里。
    """
    hc = CFG.get("handoff") or {}
    dsh = _resolve_dsh()
    if not dsh:
        return {"ok": False, "msg": "找不到 dsh，先在设置里填完整路径"}
    prof = hc.get("profile") or "headless"
    pmode = hc.get("permission_mode") or "danger-full-access"
    import tempfile as _tf
    tmpd = _tf.mkdtemp(prefix="wb_probe_")
    try:
        # 造一张 64x64 纯红 PNG
        red = os.path.join(tmpd, "red.png")
        try:
            from PIL import Image as _Img
            _Img.new("RGB", (64, 64), (220, 30, 30)).save(red, "PNG")
        except Exception as e:
            return {"ok": False, "msg": "生成测试图失败：%s" % str(e)[:80]}

        q = os.path.join(tmpd, "q.txt")
        with open(q, "w", encoding="utf-8") as f:
            f.write("读当前目录 red.png 这张图，只回一个颜色词。看不清就回「看不到图片」。")

        env = dict(os.environ)
        env["DSH_PERMISSION_MODE"] = pmode
        env["DSH_AGENTS_HOME"] = tmpd

        t0 = time.time()
        try:
            r = subprocess.run([dsh, "--profile", prof,
                                "读当前目录 q.txt，照做。只回一个颜色词。"],
                               cwd=tmpd, env=env, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=180,
                               stdin=subprocess.DEVNULL)
            out = ((r.stdout or "") + "\n" + (r.stderr or "")).strip()
        except subprocess.TimeoutExpired:
            return {"ok": False, "msg": "探测超时 180 秒，harness 没响应"}
        except FileNotFoundError:
            return {"ok": False, "msg": "找不到 dsh：%s" % dsh}
        except Exception as e:
            return {"ok": False, "msg": "探测异常：%s" % str(e)[:100]}

        el = round(time.time() - t0, 1)
        low = out.lower()
        saw_red = ("红" in out) or ("red" in low)
        no_see = any(x in low for x in ("看不到", "不可见", "无法查看", "cannot see",
                                        "can't see", "no image", "unable to view"))
        if no_see:
            return {"ok": False, "msg": "模型说看不到图片：" + out[-160:], "elapsed": el}
        if saw_red:
            return {"ok": True, "vision": "ok", "elapsed": el,
                    "reply": out[-160:]}
        return {"ok": True, "vision": "uncertain", "elapsed": el,
                "reply": out[-160:]}
    finally:
        try:
            shutil.rmtree(tmpd, ignore_errors=True)
        except Exception:
            pass


# ══════════════════════════════════════════════════════════════
# 三环节 × 身份：初筛 / 审核 / 最终确认
# ══════════════════════════════════════════════════════════════
#
# 一条素材在 state.json 里存三层判定：
#   screen_*   初筛（A 判的）
#   review_*   审核（B 判的，B ≠ A）
#   final_*    最终确认（A 和 B 都输密码后定的）
#
# cat / sev / basis 是当前生效值，取 final > review > screen。
# 这样梳理页不用改，导表时按环节分块取。
#
# 密码只防误操作和区分身份，不是安全边界：
#   sha256(salt + pwd) 存 staff.json，salt 每任务随机。

STAGES = ("screen", "review", "final")


_DRAG_DEFAULT = ["", "Shift", "Ctrl", "Alt", "Meta"]


def migrate_taxonomy():
    """给老配置补新字段。

    drag（拖选修饰键）和 keys（操作键）是后加的，
    老任务的 config.json 里没有，不补的话梳理页拿不到就用不了。
    已经有值的不动。
    """
    tx = CFG.get("taxonomy")
    if not isinstance(tx, dict):
        return
    cats = tx.get("categories") or []
    for i, c in enumerate(cats):
        if not isinstance(c, dict):
            continue
        if "drag" not in c:
            c["drag"] = _DRAG_DEFAULT[i] if i < len(_DRAG_DEFAULT) else ""
    # 旧判档档位名（淫秽/色情/排除/待定/暴力）统一改成 分类1..N，state.tags 里引用的旧 key 一起改
    _old_cat = {"淫秽", "色情", "排除", "待定", "暴力"}
    _cks = [c.get("key") for c in cats if isinstance(c, dict)]
    if _cks and all(k in _old_cat for k in _cks):
        _map = {}
        for i, c in enumerate(cats):
            if isinstance(c, dict) and c.get("key"):
                _nk = "分类%d" % (i + 1)
                _map[c["key"]] = _nk
                c["key"] = _nk
        tx["categories"] = cats
        try:
            _stag = False
            for _st in STATE.values():
                if isinstance(_st, dict) and isinstance(_st.get("tags"), list):
                    _nt = [_map.get(x, x) for x in _st["tags"]]
                    if _nt != _st["tags"]:
                        _st["tags"] = _nt
                        _stag = True
            if _stag:
                save_json(task_path(CURRENT["name"], "state.json"), STATE)
            save_json(CONFIG_F, CFG)
        except Exception:
            pass
    # 老配置里「严重情节」的默认五个名字是审核阶段的残留，统一改名成 补充1..5
    _old_sev = ["强迫", "暴力", "性变态", "动物", "未成年"]
    _new_sev = ["补充1", "补充2", "补充3", "补充4", "补充5"]
    if tx.get("severities") == _old_sev:
        tx["severities"] = list(_new_sev)
        try:
            save_json(CONFIG_F, CFG)
        except Exception:
            pass
    ks = tx.get("keys")
    if not isinstance(ks, dict) or not ks:
        tx["keys"] = {"prev": "ArrowUp", "next": "ArrowDown", "zoom": "ControlRight"}
    else:
        ks.setdefault("prev", "ArrowUp")
        ks.setdefault("next", "ArrowDown")
        ks.setdefault("zoom", "ControlRight")
        ks.pop("zoomClose", None)   # 放大键自己就能关，不需要单独的关闭键
    tx["categories"] = cats


# ══════════════════════════════════════════════════════════════
# 卷识别：涉案 U 盘 / 移动硬盘的盘符会变，认卷不认盘符
# ══════════════════════════════════════════════════════════════
#
# 实际工作里素材不在本机 C 盘，在插进来的 U 盘或移动硬盘上。
# 今天插是 F:，明天插可能是 G:，甚至同一台机器换接口都会变。
# 所以每条素材要记两样东西：
#     vol   所在卷的序列号（8 位十六进制，格式化才变，换盘符不变）
#     vrel  相对该卷根的路径（不含盘符）
# 打开任务时如果绝对路径找不到，就按 vol 找回当前盘符，重新拼路径。


def _vol_info(root):
    """读一个卷的序列号 / 卷标 / 文件系统 / 容量。读不到返回 None。"""
    try:
        import ctypes
        from ctypes import wintypes
        serial = wintypes.DWORD()
        maxlen = wintypes.DWORD()
        flags = wintypes.DWORD()
        fsname = ctypes.create_unicode_buffer(256)
        volname = ctypes.create_unicode_buffer(256)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(root), volname, 256,
            ctypes.byref(serial), ctypes.byref(maxlen),
            ctypes.byref(flags), fsname, 256)
        if not ok:
            return None
        free = ctypes.c_ulonglong()
        total = ctypes.c_ulonglong()
        try:
            ctypes.windll.kernel32.GetDiskFreeSpaceExW(
                ctypes.c_wchar_p(root), ctypes.byref(free),
                ctypes.byref(total), None)
        except Exception:
            total.value = 0
        return {"root": root,
                "serial": "%08X" % serial.value,
                "label": volname.value or "",
                "fs": fsname.value or "",
                "total": int(total.value)}
    except Exception:
        return None


def list_volumes():
    """列出当前挂着的所有卷。"""
    out = []
    try:
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            if mask & (1 << i):
                info = _vol_info(chr(65 + i) + ":\\")
                if info:
                    out.append(info)
    except Exception:
        pass
    return out


def vol_of_path(p):
    """给定一个路径，返回它所在卷的信息。"""
    try:
        drive = os.path.splitdrive(os.path.abspath(p))[0]
        if not drive:
            return None
        return _vol_info(drive + "\\")
    except Exception:
        return None


def tag_source(it, path):
    """给条目打上卷标记：vol 是卷序列号，vrel 是相对卷根的路径。"""
    v = vol_of_path(path)
    if not v:
        it["vol"] = ""
        it["vrel"] = ""
        return
    it["vol"] = v["serial"]
    drive = os.path.splitdrive(os.path.abspath(path))[0]
    it["vrel"] = os.path.abspath(path)[len(drive) + 1:]


def map_by_vol(vrel, serial):
    """按卷序列号 + 相对路径，找回当前盘符下的绝对路径。找不到返回空串。"""
    if not vrel or not serial:
        return ""
    for v in list_volumes():
        if v["serial"] == serial:
            p = os.path.join(v["root"], vrel)
            if os.path.exists(p):
                return p
    return ""


def remap_paths():
    """打开任务时调一次：绝对路径失效的条目，按卷序列号重映射。

    返回 {ok, remapped, missing, vols}
    """
    vols = list_volumes()
    by_serial = {v["serial"]: v for v in vols}
    remapped = 0
    tagged = 0
    missing = []
    for it in ITEMS:
        p = it.get("path") or ""
        # 老任务没有 vol/vrel，路径还在就顺手补上
        if p and os.path.exists(p):
            if not it.get("vol") or not it.get("vrel"):
                tag_source(it, p)
                tagged += 1
            continue
        vol = it.get("vol") or ""
        vrel = it.get("vrel") or ""
        if not vol or not vrel:
            missing.append(it.get("rel") or it.get("name") or "")
            continue
        v = by_serial.get(vol)
        if not v:
            missing.append(it.get("rel") or it.get("name") or "")
            continue
        np = os.path.join(v["root"], vrel)
        if os.path.exists(np):
            it["path"] = np
            remapped += 1
        else:
            missing.append(it.get("rel") or it.get("name") or "")
    if remapped or tagged:
        save_json(task_path(CURRENT["name"], "items.json"), ITEMS)
        _log("remap：补标记 %d 条，按卷找回 %d 条" % (tagged, remapped))
    need = sorted({it.get("vol") for it in ITEMS if it.get("vol")})
    have = {v["serial"] for v in vols}
    absent = [s for s in need if s not in have]
    return {"ok": not missing, "remapped": remapped, "tagged": tagged,
            "missing": len(missing), "missing_sample": missing[:5],
            "vols": vols, "absent": absent}


# ══════════════════════════════════════════════════════════════
# 路径与任务名校验
# ══════════════════════════════════════════════════════════════
#
# 服务只听 127.0.0.1，但本机任何网页都能向它发请求。
# 没有校验的话，一个恶意页面就能读你硬盘上任意文件、删任意目录。
# 用 commonpath 而不是 startswith —— 后者在 "D:\\data" 和 "D:\\data2" 上会误判，
# 跨盘符还会直接抛异常。


def is_under(path, root):
    """path 是否在 root 之下（含 root 本身）。跨盘符返回 False。"""
    try:
        p = os.path.realpath(path)
        r = os.path.realpath(root)
        return os.path.commonpath([p, r]) == r
    except (ValueError, OSError):
        return False


def safe_task_name(n):
    """任务名只允许单个目录名。返回规范化后的名字，非法返回空串。"""
    if not isinstance(n, str):
        return ""
    n = n.strip()
    if not n or n in (".", ".."):
        return ""
    if os.path.basename(n) != n or "/" in n or "\\" in n or ":" in n:
        return ""
    return n


def task_dir_safe(n):
    """校验任务名并返回它的绝对路径。非法或越界返回空串。"""
    n = safe_task_name(n)
    if not n:
        return ""
    d = os.path.realpath(os.path.join(TASKS, n))
    if not is_under(d, TASKS):
        return ""
    return d


def _allowed_read_dirs():
    """允许 /raw 读的目录：帧、网格、data 根。"""
    return [FRAMES, GRID, DATA]


def path_allowed_to_read(p):
    if not p:
        return False
    if not os.path.isfile(p):
        return False
    return any(is_under(p, d) for d in _allowed_read_dirs() if d)


_VIDEO_MIME = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm",
               ".mov": "video/quicktime", ".mkv": "video/x-matroska",
               ".avi": "video/x-msvideo", ".wmv": "video/x-ms-wmv",
               ".flv": "video/x-flv", ".mpg": "video/mpeg", ".mpeg": "video/mpeg",
               ".ts": "video/mp2t", ".vob": "video/dvd",
               ".rmvb": "video/vnd.rn-realvideo", ".rm": "video/vnd.rn-realvideo"}


def _video_mime(fp):
    return _VIDEO_MIME.get(os.path.splitext(fp)[1].lower(), "application/octet-stream")


_EXT_PLAYER = {"key": "", "pid": None, "t": 0.0}


def _win_titles():
    """当前可见顶层窗口的标题（ctypes，不引第三方依赖）。"""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        out = []
        CB = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def _cb(h, _l):
            try:
                if user32.IsWindowVisible(h):
                    n = user32.GetWindowTextLengthW(h)
                    if n > 0:
                        buf = ctypes.create_unicode_buffer(n + 1)
                        user32.GetWindowTextW(h, buf, n + 1)
                        out.append(buf.value)
            except Exception:
                pass
            return True
        user32.EnumWindows(CB(_cb), 0)
        return out
    except Exception:
        return []


def _ext_player_alive():
    key = (_EXT_PLAYER.get("key") or "").lower()
    if not key:
        return False
    titles = _win_titles()
    if titles:
        for t in titles:
            if key in (t or "").lower():
                return True
        return False
    pid = _EXT_PLAYER.get("pid")
    if pid:
        try:
            import psutil
            pp = psutil.Process(pid)
            return pp.is_running() and pp.status() != psutil.STATUS_ZOMBIE
        except Exception:
            return False
    return False


def _reg_default_command(ext):
    """按扩展名查系统默认打开命令（UserChoice → ProgId → shell\\open\\command）。"""
    try:
        import winreg
    except Exception:
        return ""
    ext = (ext or "").lower()
    if not ext.startswith("."):
        ext = "." + ext
    progid = ""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\%s\UserChoice" % ext) as k:
            progid = winreg.QueryValueEx(k, "ProgId")[0]
    except Exception:
        progid = ""
    if not progid:
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, ext) as k:
                progid = winreg.QueryValueEx(k, "")[0]
        except Exception:
            progid = ""
    if not progid:
        return ""
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, progid + r"\shell\open\command") as k:
            return winreg.QueryValueEx(k, "")[0] or ""
    except Exception:
        return ""


def _player_kind(exe):
    n = os.path.basename(exe or "").lower()
    if "potplayer" in n:
        return "potplayer"
    if n == "vlc.exe" or n.startswith("vlc"):
        return "vlc"
    if n in ("mpv.exe", "mpv.com") or n.startswith("mpv"):
        return "mpv"
    if "mpc-hc" in n or "mpc-be" in n or n.startswith("mpc"):
        return "mpc"
    return ""


def _exe_from_command(cmd):
    cmd = (cmd or "").strip()
    if not cmd:
        return ""
    if cmd.startswith('"'):
        j = cmd.find('"', 1)
        return cmd[1:j] if j > 0 else ""
    return cmd.split(" ")[0]


def _find_seek_player(ext):
    """找一个能接受「起始时间」的播放器：默认关联的是 PotPlayer/VLC/mpv/MPC 就用它；
    否则在常见安装位置找这些（例如默认是 QQ 影音时退到已装的 PotPlayer）。"""
    cmd = _reg_default_command(ext)
    exe = _exe_from_command(cmd)
    if exe and os.path.exists(exe) and _player_kind(exe):
        return exe, _player_kind(exe)
    cands = [
        r"C:\Program Files\DAUM\PotPlayer\PotPlayerMini64.exe",
        r"C:\Program Files (x86)\DAUM\PotPlayer\PotPlayerMini.exe",
        r"C:\Program Files\DAUM\PotPlayer\PotPlayerMini.exe",
        r"C:\Program Files\VideoLAN\VLC\vlc.exe",
        r"C:\Program Files (x86)\VideoLAN\VLC\vlc.exe",
        r"C:\Program Files\mpv\mpv.exe",
        r"C:\Program Files\MPC-HC\mpc-hc64.exe",
        r"C:\Program Files (x86)\MPC-HC\mpc-hc64.exe",
        r"C:\Program Files\MPC-BE x64\mpc-be64.exe",
    ]
    for c in cands:
        if os.path.exists(c):
            return c, _player_kind(c)
    return "", ""


def _ext_seek_args(p, t):
    """给系统播放器拼「从第 t 秒开始播」的参数。找不到支持的播放器返回 None。"""
    try:
        t = float(t or 0)
    except Exception:
        t = 0.0
    if t <= 0:
        return None
    exe, kind = _find_seek_player(os.path.splitext(p)[1])
    if not exe:
        return None
    hh = int(t // 3600); mm = int((t % 3600) // 60); ss = int(t % 60)
    if kind == "potplayer":
        return [exe, p, "/seek=%d:%02d:%02d" % (hh, mm, ss)]
    if kind == "vlc":
        return [exe, "--start-time=%.1f" % t, p]
    if kind == "mpv":
        return [exe, "--start=%.1f" % t, p]
    if kind == "mpc":
        return [exe, p, "/start", str(int(round(t * 1000)))]
    return None


def _ext_open(p, t=0.0):
    """系统播放器同一时间只允许一个：上一个的窗口还开着就拒绝。
    给了 t（秒）：用支持起始时间的播放器（PotPlayer/VLC/mpv/MPC）直接跳到那一帧。"""
    if _ext_player_alive():
        return {"ok": False, "msg": "上一个播放器还开着，关掉它再点"}
    args = None
    if t and float(t) > 0:
        try:
            args = _ext_seek_args(p, t)
        except Exception:
            args = None
    base = os.path.splitext(os.path.basename(p))[0]
    key = base[:20].lower()
    if args:
        try:
            _proc = subprocess.Popen(args, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            _EXT_PLAYER.update(key=key, pid=_proc.pid, t=time.time())
            return {"ok": True, "seek": True}
        except Exception:
            args = None
    try:
        import psutil
        before = {x.pid for x in psutil.process_iter(["pid"])}
    except Exception:
        before = set()
    try:
        os.startfile(p)
    except Exception:
        try:
            subprocess.Popen('explorer.exe /select,"%s"' % p, shell=True)
        except Exception:
            return {"ok": False, "msg": "打不开这个文件"}
    pid = None
    t0 = time.time()
    while time.time() - t0 < 1.2:
        time.sleep(0.15)
        try:
            import psutil
            new = [x.pid for x in psutil.process_iter(["pid"]) if x.pid not in before]
            if new:
                pid = new[-1]
                break
        except Exception:
            break
    _EXT_PLAYER.update(key=key, pid=pid, t=time.time())
    return {"ok": True, "seek": False}


_FAIL_CACHE = {}


def _fail_reason(p):
    """0 帧条目的原因：ffmpeg -i 探一次，归类成一句人话（带缓存）。"""
    try:
        stt = os.stat(p)
        ck = (os.path.normcase(p), stt.st_size, stt.st_mtime_ns)
        if ck in _FAIL_CACHE:
            return _FAIL_CACHE[ck]
    except Exception:
        return "文件不存在"
    reason = "无法解码出画面（0 帧）"
    try:
        r = subprocess.run([FFMPEG, "-hide_banner", "-i", p], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=30,
                           stdin=subprocess.DEVNULL)
        err = r.stderr or ""
        if "moov atom not found" in err:
            reason = "MP4 文件头损坏（缺 moov）"
        elif "Invalid data found" in err:
            reason = "文件损坏或格式无法识别"
        elif "Error decoding the extradata" in err or "Invalid NAL unit size" in err:
            reason = "视频流损坏（H.264 解码错误）"
        elif "unspecified size" in err:
            reason = "视频流异常（无尺寸信息）"
        else:
            m = re.search(r"Duration: (\d+):(\d+):(\d+)\.(\d+)", err)
            if m:
                sec = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
                if sec < 1:
                    reason = "时长异常（不到 1 秒）"
            if reason == "无法解码出画面（0 帧）":
                for line in err.splitlines():
                    if ("Error" in line or "Invalid" in line or "could not" in line.lower()) and "At least one output" not in line:
                        reason = line.strip()[-80:]
                        break
    except Exception as e:
        reason = "探测失败：" + str(e)[:40]
    _FAIL_CACHE[ck] = reason
    return reason


def _focus_window(match):
    """把标题里含 match 的可见窗口提到前台。

    /open 是后台线程调 os.startfile：Explorer 窗口会开出来但不抢前台
    （Windows 前台锁），用户看着就是「点了没反应」。这里找出来手动提上来。
    """
    if not match:
        return False
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        hit = []
        CB = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def _cb(h, _l):
            try:
                if u.IsWindowVisible(h):
                    n = u.GetWindowTextLengthW(h)
                    if n:
                        b = ctypes.create_unicode_buffer(n + 1)
                        u.GetWindowTextW(h, b, n + 1)
                        if match.lower() in (b.value or "").lower():
                            hit.append(h)
            except Exception:
                pass
            return True
        u.EnumWindows(CB(_cb), 0)
        if not hit:
            return False
        h = hit[0]
        # 后台进程直接 SetForegroundWindow 会被前台锁挡；先模拟一下 Alt
        u.keybd_event(0x12, 0, 0, 0)
        u.ShowWindow(h, 9)          # SW_RESTORE
        u.SetForegroundWindow(h)
        u.BringWindowToTop(h)
        u.keybd_event(0x12, 0, 2, 0)
        return True
    except Exception:
        return False


def path_allowed_to_open(p):
    """允许 /open 打开的路径：数据目录之内，或者是某个条目的源文件、源文件所在目录。"""
    if not p:
        return False
    if any(is_under(p, d) for d in _allowed_read_dirs() if d):
        return True
    try:
        pn = os.path.normcase(os.path.realpath(p))
        for it in ITEMS:
            src = it.get("path") or ""
            if not src:
                continue
            if os.path.normcase(os.path.realpath(src)) == pn:
                return True
            # 「📁 目录」按钮传的就是源文件所在目录 —— 原来没放行，一律 403
            if os.path.normcase(os.path.realpath(os.path.dirname(src))) == pn:
                return True
    except Exception:
        pass
    return False


def _allowed_scan_roots():
    """允许 /api/tree 列目录的根：任务配置里的扫描目录 + 盘符根。"""
    out = []
    try:
        for x in (CFG.get("scan_dirs") or []):
            if x and os.path.isdir(x):
                out.append(x)
    except Exception:
        pass
    return out


# ══════════════════════════════════════════════════════════════
# 视频封面：源文件本身的缩略图
# ══════════════════════════════════════════════════════════════
#
# 列表左边那格不是抽帧图也不是网格图 —— 是「这条文件长什么样」。
# 抽帧的第一帧经常是片头黑屏 / 台标 / 标题卡，认不出是哪条素材。
# 所以单独用 ffmpeg 取片长 10% 处的一帧，做 320 宽的封面，按条目缓存。


def task_cover_dir():
    # 个人版：缩略图全局共享（按素材 key 命名）
    d = os.path.join(DATA, "缩略图")
    os.makedirs(d, exist_ok=True)
    return d


_COVER_MEM = set()


def _shell_thumb(src, out, size=320):
    """用 Windows Shell 的缩略图接口取封面。

    这和资源管理器里看到的是同一张图 —— 同一个接口、同一套解码器、同一帧。
    ffmpeg 取「片长 10% 处」那帧出来的画面跟它不一样，不能拿来顶替。
    """
    import ctypes
    from ctypes import wintypes, POINTER, byref, c_void_p
    import uuid
    HRESULT = ctypes.c_long

    ole32 = ctypes.windll.ole32
    shell32 = ctypes.windll.shell32
    gdi32 = ctypes.windll.gdi32
    user32 = ctypes.windll.user32

    class SIZE(ctypes.Structure):
        _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]

    class BITMAP(ctypes.Structure):
        _fields_ = [("bmType", ctypes.c_long), ("bmWidth", ctypes.c_long),
                    ("bmHeight", ctypes.c_long), ("bmWidthBytes", ctypes.c_long),
                    ("bmPlanes", wintypes.WORD), ("bmBitsPixel", wintypes.WORD),
                    ("bmBits", c_void_p)]

    class BMIH(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long),
                    ("biHeight", ctypes.c_long), ("biPlanes", wintypes.WORD),
                    ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                    ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD)]

    iid = (ctypes.c_byte * 16).from_buffer_copy(
        uuid.UUID("{bcc18b79-ba16-442f-80c4-8a59c30c463b}").bytes_le)
    try:
        ole32.CoInitializeEx(None, 0x2)
    except Exception:
        pass
    psi = c_void_p()
    hr = shell32.SHCreateItemFromParsingName(
        ctypes.c_wchar_p(src), None, ctypes.byref(iid), ctypes.byref(psi))
    if hr != 0 or not psi:
        return False
    hbmp = wintypes.HBITMAP()
    ok = False
    try:
        vt = ctypes.cast(psi, POINTER(POINTER(c_void_p))).contents
        GetImage = ctypes.WINFUNCTYPE(HRESULT, c_void_p, SIZE, ctypes.c_int,
                                      POINTER(wintypes.HBITMAP))(vt[3])
        if GetImage(psi, SIZE(size, size), 0x00, byref(hbmp)) != 0 or not hbmp.value:
            return False
        bm = BITMAP()
        gdi32.GetObjectW(wintypes.HANDLE(hbmp.value), ctypes.sizeof(BITMAP), byref(bm))
        if bm.bmWidth <= 0 or bm.bmHeight <= 0:
            return False
        hdc = user32.GetDC(None)
        mdc = gdi32.CreateCompatibleDC(hdc)
        gdi32.SelectObject(mdc, wintypes.HANDLE(hbmp.value))
        bi = BMIH()
        bi.biSize = ctypes.sizeof(BMIH)
        bi.biWidth = bm.bmWidth
        bi.biHeight = -bm.bmHeight
        bi.biPlanes = 1
        bi.biBitCount = 32
        bi.biCompression = 0
        buf = ctypes.create_string_buffer(bm.bmWidth * bm.bmHeight * 4)
        gdi32.GetDIBits(mdc, wintypes.HANDLE(hbmp.value), 0, bm.bmHeight, buf, byref(bi), 0)
        from PIL import Image
        im = Image.frombuffer("RGBA", (bm.bmWidth, bm.bmHeight), buf,
                              "raw", "BGRA", 0, 1).convert("RGB")
        im.save(out, "JPEG", quality=88)
        ok = os.path.getsize(out) > 512
        gdi32.DeleteDC(mdc)
        user32.ReleaseDC(None, hdc)
    except Exception as e:
        _log("Shell 缩略图失败 %s: %s" % (os.path.basename(src), e))
    finally:
        try:
            if hbmp.value:
                gdi32.DeleteObject(wintypes.HANDLE(hbmp.value))
        except Exception:
            pass
        try:
            ctypes.cast(psi, POINTER(POINTER(c_void_p))).contents[2] and None
        except Exception:
            pass
    return ok


def make_cover(it):
    """生成/取某条的视频封面。

    优先用 Windows Shell 的缩略图接口 —— 和资源管理器显示的是同一张。
    拿不到（没装解码器、文件损坏）才退回 ffmpeg 抽一帧。
    """
    key = rel_key(it)
    out = os.path.join(task_cover_dir(), key + ".jpg")
    if key in _COVER_MEM or (os.path.exists(out) and os.path.getsize(out) > 512):
        _COVER_MEM.add(key)
        return out
    src = it.get("path") or ""
    if not src or not os.path.exists(src):
        return ""
    tmp = out + ".%d.tmp" % threading.get_ident()
    try:
        if _shell_thumb(src, tmp):
            os.replace(tmp, out)
            _COVER_MEM.add(key)
            return out
    except Exception as e:
        _log("Shell 封面异常 %s: %s" % (os.path.basename(src), e))
    # 兜底：ffmpeg 取片长 10% 处那一帧
    ff = find_ffmpeg()
    if ff:
        dur = it.get("dur") or 0
        try:
            ss = max(1, int(float(dur) * 0.1))
        except Exception:
            ss = 3
        try:
            subprocess.run([ff, "-y", "-nostdin", "-ss", str(ss), "-i", src,
                            "-frames:v", "1", "-vf", "scale=320:-1", "-q:v", "4", tmp],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=45, creationflags=CREATE_NO_WINDOW)
            if os.path.exists(tmp) and os.path.getsize(tmp) > 512:
                os.replace(tmp, out)
                _COVER_MEM.add(key)
                return out
        except Exception as e:
            _log("ffmpeg 封面失败 %s: %s" % (os.path.basename(src), e))
    try:
        if os.path.exists(tmp):
            os.remove(tmp)
    except Exception:
        pass
    return ""



def task_model_first():
    """当前任务是不是模型先行初筛。

    模型初筛过的任务只有一层判定：模型起草，人改完就是定稿。
    没有人会再把同一批素材初筛一遍、审核一遍、终审一遍 ——
    那套三环节是给纯人工多人协作用的。
    """
    return bool((CFG.get("prescan") or {}).get("model_first"))


def staff_path():
    return task_path(CURRENT["name"], "staff.json")


def load_staff():
    p = staff_path()
    if not os.path.exists(p):
        return {"members": [], "ver": 1}
    try:
        d = json.load(open(p, encoding="utf-8"))
        if not isinstance(d, dict):
            return {"members": [], "ver": 1}
        d.setdefault("members", [])
        return d
    except Exception:
        return {"members": [], "ver": 1}


def save_staff(d):
    save_json(staff_path(), d)


def _hash_pwd(pwd, salt):
    import hashlib
    return hashlib.sha256((salt + "|" + pwd).encode("utf-8")).hexdigest()


def staff_create(name, pwd, hint, stage_hint=""):
    """建一个身份。name 唯一。密码要说明提示，忘了自己能看提示想起来。"""
    name = (name or "").strip()
    if not name:
        return {"ok": False, "msg": "身份名不能为空"}
    if not pwd or len(pwd) < 4:
        return {"ok": False, "msg": "密码至少 4 位"}
    if not (hint or "").strip():
        return {"ok": False, "msg": "密码提示不能为空，忘了要能想起来"}
    d = load_staff()
    if any(m.get("name") == name for m in d["members"]):
        return {"ok": False, "msg": "这个名字已经建过了"}
    import secrets
    salt = secrets.token_hex(16)
    d["members"].append({
        "name": name,
        "salt": salt,
        "pwd": _hash_pwd(pwd, salt),
        "hint": hint.strip(),
        "made": time.strftime("%Y-%m-%d %H:%M"),
        "stage_hint": stage_hint,
    })
    save_staff(d)
    _log("staff：建身份 %s" % name)
    return {"ok": True, "name": name}


def staff_verify(name, pwd):
    """验密码。成功返回身份信息，失败返回提示（不给提示内容，只给提示存在与否）。"""
    d = load_staff()
    m = next((x for x in d["members"] if x.get("name") == name), None)
    if not m:
        return {"ok": False, "msg": "没有这个身份"}
    if _hash_pwd(pwd or "", m.get("salt", "")) != m.get("pwd"):
        return {"ok": False, "msg": "密码不对", "hint": m.get("hint", "")}
    return {"ok": True, "name": name, "made": m.get("made", "")}


def staff_del(name):
    d = load_staff()
    before = len(d["members"])
    d["members"] = [x for x in d["members"] if x.get("name") != name]
    if len(d["members"]) == before:
        return {"ok": False, "msg": "没有这个身份"}
    save_staff(d)
    return {"ok": True}


def stage_of(st):
    """算这条当前走到哪一步。"""
    if st.get("final_cat"):
        return "final"
    if st.get("review_cat"):
        return "review"
    if st.get("screen_cat") or st.get("init_cat"):
        return "screen"
    return ""


def write_stage(rel, stage, cat, sev, basis, who, source="", sev_detail=None):
    """按环节写一层判定，并同步当前生效值。

    screen  → screen_*  + cat/sev/basis
    review  → review_*  + cat/sev/basis（覆盖 screen 的生效值）
    final   → final_*   + cat/sev/basis
    """
    if stage not in STAGES:
        return False, "环节不对"
    st = STATE.setdefault(rel, {})
    pfx = stage
    if cat:
        st[pfx + "_cat"] = cat
    if sev is not None:
        st[pfx + "_sev"] = sev or ""
    if basis is not None:
        st[pfx + "_basis"] = basis or ""
    if sev_detail is not None:
        st[pfx + "_sev_detail"] = sev_detail or ""
    st[pfx + "_by"] = when = who or ""
    st[pfx + "_at"] = time.strftime("%Y-%m-%d %H:%M")
    # final_ok 只记录是谁解锁的终审环节，不再逐条重置
    if stage == "final" and who:
        st.setdefault("final_ok", [who])

    # 当前生效值：最终 > 审核 > 初筛。
    # 终审的双人验证在「进环节」时做一次，不在每次改动时做 ——
    # 两个人已经在入口各自验过密码，之后逐条改还反复要密码是折腾人。
    # 入口的验证见 /api/stage/unlock。
    final_ready = True
    for k in ("cat", "sev", "basis", "sev_detail"):
        done = False
        if final_ready and st.get("final_" + k):
            st[k] = st["final_" + k]
            done = True
        if not done:
            for src in ("review", "screen"):
                v = st.get(src + "_" + k)
                if v:
                    st[k] = v
                    done = True
                    break
    # 兼容老字段
    if stage == "screen":
        st["init_cat"] = st.get("screen_cat", "")
        st["init_sev"] = st.get("screen_sev", "")
        st["init_basis"] = st.get("screen_basis", "")
    st["by"] = source or ("human" if who else st.get("by", ""))
    st["stage"] = stage_of(st)
    return True, ""


# 终审解锁凭证：进环节时两个人各验一次密码，之后这个环节内的改动不再要密码
FINAL_TOKENS = {}


def stage_unlock(who1, pwd1, who2, pwd2):
    """终审环节入场验证。两个人各输一次密码，换一个 token。

    为什么放在入口而不是每条都验：终审要处理几十上百条，
    每改一条弹一次密码，谁都不愿意用。
    """
    if not who1 or not who2:
        return {"ok": False, "msg": "两个人都要选"}
    if who1 == who2:
        return {"ok": False, "msg": "两个人不能是同一个身份"}
    v1 = staff_verify(who1, pwd1)
    if not v1.get("ok"):
        return {"ok": False, "msg": "%s：%s" % (who1, v1.get("msg") or "密码不对"),
                "hint": v1.get("hint", "")}
    v2 = staff_verify(who2, pwd2)
    if not v2.get("ok"):
        return {"ok": False, "msg": "%s：%s" % (who2, v2.get("msg") or "密码不对"),
                "hint": v2.get("hint", "")}
    import secrets
    tk = secrets.token_hex(8)
    FINAL_TOKENS[tk] = {"who": [who1, who2], "at": time.strftime("%Y-%m-%d %H:%M")}
    _log("终审解锁：%s + %s" % (who1, who2))
    return {"ok": True, "token": tk, "who": [who1, who2]}


def final_confirm(rel, who, pwd):
    """最终确认的第二道锁：另一个人输密码，追加到 final_ok。

    两个人都确认过，final_* 才会成为生效值。
    """
    rel = (rel or "").strip()
    if not rel:
        return {"ok": False, "msg": "缺 rel"}
    v = staff_verify(who, pwd)
    if not v.get("ok"):
        return {"ok": False, "msg": v.get("msg") or "密码不对",
                "hint": v.get("hint", "")}
    st = STATE.get(rel) or {}
    if not st.get("final_cat"):
        return {"ok": False, "msg": "这条还没有最终意见可确认"}
    ok_list = list(st.get("final_ok") or [])
    if who in ok_list:
        return {"ok": False, "msg": "你已经确认过了，需要另一个人"}
    if len(ok_list) >= 2:
        return {"ok": False, "msg": "这条已经两人确认完了"}
    ok_list.append(who)
    st["final_ok"] = ok_list
    # 两人齐了，把最终值推成生效值
    if len(ok_list) >= 2:
        for k in ("cat", "sev", "basis"):
            if st.get("final_" + k):
                st[k] = st["final_" + k]
        st["final_by"] = " + ".join(ok_list)
    st["stage"] = stage_of(st)
    STATE[rel] = st
    save_json(task_path(CURRENT["name"], "state.json"), STATE)
    return {"ok": True, "ok_list": ok_list,
            "done": len(ok_list) >= 2,
            "msg": "还差一个人确认" if len(ok_list) < 2 else "两人确认完毕"}


def can_review(rel, who):
    """B 不能审核自己初筛的条目。"""
    st = STATE.get(rel) or {}
    screener = st.get("screen_by") or ""
    if not screener:
        return False, "这条还没人初筛"
    if screener == who:
        return False, "这条是你自己初筛的，换个身份审"
    return True, ""


def diff_items():
    """最终确认要看的就是初筛和审核不一致的条目。"""
    out = []
    for it in ITEMS:
        st = STATE.get(it["rel"]) or {}
        s_cat = st.get("screen_cat") or st.get("init_cat") or ""
        r_cat = st.get("review_cat") or ""
        if not r_cat:
            continue
        s_basis = st.get("screen_basis") or st.get("init_basis") or ""
        r_basis = st.get("review_basis") or ""
        if s_cat == r_cat and s_basis == r_basis:
            continue
        out.append(it["rel"])
    return out


def env_probe():
    """逐项检测交接模式需要什么，并说清缺了会怎样。

    每项返回：
        key      机器读的标识
        name     人读的名称
        level    block（跑不起来） / degrade（能跑但质量下降）
        ok       是否通过
        value    当前值
        lack     缺什么（ok 时为空）
        impact   缺了会导致什么后果（ok 时为空）
        fix      怎么补（ok 时为空）
    """
    import shutil as _sh
    items = []

    def add(key, name, level, ok, value, lack, impact, fix):
        items.append({"key": key, "name": name, "level": level, "ok": bool(ok),
                      "value": value,
                      "lack": "" if ok else lack,
                      "impact": "" if ok else impact,
                      "fix": "" if ok else fix})

    hc = CFG.get("handoff") or {}
    mc = CFG.get("model") or {}

    # 1 dsh 命令
    dsh = hc.get("dsh") or "dsh"
    found = _sh.which(dsh) if not os.path.isabs(dsh) else (dsh if os.path.exists(dsh) else None)
    add("dsh", "DeepSeek Harness 命令行（dsh）", "block", found,
        found or dsh,
        "这台机器上没有 dsh",
        "阶段 3 起不来进程。没有别的退路 —— 这个软件不做「没规则的模型勉强判一下」"
        "那种中间态：那种判定会拒答、会写空话，看着在帮忙，实际把结论做坏。"
        "所以缺 dsh 时，阶段 3 直接标「已跳过」，72 条全部人工判。",
        "装 DeepSeek Harness 桌面版（https://github.com/deepseek-ai/dsh 或官方发布页），"
        "装完命令行会有 dsh。如果装在非默认位置，在「设置 → 交接判定 → dsh 可执行文件」填完整路径。")

    # 2 DSH_HOME
    home = os.environ.get("DSH_HOME") or os.path.join(os.path.expanduser("~"), ".dsh")
    add("dsh_home", "Harness 配置目录", "block", os.path.isdir(home), home,
        "目录不存在：%s" % home,
        "没有配置目录就没有 profile，dsh 跑不起来。",
        "跑任意一条 dsh 命令，它会自己建这个目录。")

    # 3 headless profile
    prof = hc.get("profile") or "headless"
    pdir = os.path.join(home, "profiles", prof)
    add("profile", "headless profile", "block", os.path.isdir(pdir), pdir,
        "profile 不存在：%s" % prof,
        "dsh --profile %s 会报错退出，阶段 3 完全跑不了。" % prof,
        "跑一次 dsh --profile %s 让它落地。" % prof)

    # 4 profile 补丁
    pf = os.path.join(pdir, "cordis.patch.yml")
    patched = os.path.exists(pf) and os.path.getsize(pf) > 400
    has_maxbytes = False
    if patched:
        try:
            txt = open(pf, encoding="utf-8", errors="replace").read()
            has_maxbytes = "262144" in txt or "262144" in txt
        except Exception:
            pass
    add("patch", "profile 补丁（权限 + 规则上限）", "block", patched and has_maxbytes,
        ("%d 字节，含 maxBytes 提升" % os.path.getsize(pf)) if (patched and has_maxbytes)
        else (("%d 字节，但缺 maxBytes 提升" % os.path.getsize(pf)) if patched else "不存在"),
        "缺补丁或 maxBytes 仍为默认 65536",
        "两个后果：① permission 插件激活失败，dsh 以退出码 1 结束；"
        "② 规则文件 72.8KB 被截断到 64KB，截掉的正好是 HARD OUTPUT RULES 那一段 —— "
        "切掉之后第一轮就可能拒答。",
        "点下面的「配置环境」会自动写这份补丁。")

    # 5 凭据 —— 查 harness 自己的凭据库，不查 EXE 配置
    cred_file = os.path.join(home, ".credentials.yaml")
    has_cred = False
    cred_note = ""
    if os.path.exists(cred_file):
        try:
            raw = open(cred_file, encoding="utf-8", errors="replace").read()
            for line in raw.split("\n"):
                if "DEEPSEEK_API_KEY" in line and ":" in line:
                    v = line.split(":", 1)[1].strip()
                    if len(v) > 8:
                        has_cred = True
                        cred_note = "credentials.yaml 里有 %d 位" % len(v)
                        break
        except Exception:
            pass
    if not has_cred and os.environ.get("DEEPSEEK_API_KEY"):
        has_cred = True
        cred_note = "环境变量里有"
    add("credential", "模型凭据（harness 侧）", "block", has_cred,
        cred_note or "没有找到",
        "harness 的凭据库里没有 DEEPSEEK_API_KEY",
        "headless 的 credentials 插件读 %s。没有它，agent 起不来，"
        "阶段 3 会报 MISSING_CREDENTIAL，一条也判不出来。" % cred_file,
        "打开 harness 桌面版，在 Models / 凭据页填一次 API Key。"
        "填完这个工作台不需要再做任何事 —— 它不存密钥。")

    # 6 模型能不能看图 —— 不看配置里的模型名，直接起一次 headless 实测
    model = "harness 默认模型"
    if True:
        try:
            tr = probe_model_via_headless()
        except Exception as e:
            tr = {"ok": False, "msg": "探测异常：%s" % str(e)[:100]}
        if tr.get("ok"):
            vr = tr.get("vision") or "uncertain"
            detail = "图片测试通过" if vr == "ok" else "图片测试返回不确定（模型回了：%s）" % (tr.get("vision_reply") or "")
            add("model", "模型（必须支持图片输入）", "block", True,
                "%s · %s · %.1fs" % (model, detail, tr.get("elapsed") or 0), "", "", "")
        else:
            add("model", "模型（必须支持图片输入）", "block", False, model,
                tr.get("msg") or "模型测试未通过",
                "判定必须看图。名字看着像能看图不算数，要真的发一张图它看得见。"
                "只过文本测试的模型，判档时会回「图片不可见」，全部落到「待定」。",
                "换一个能看图的模型：DeepSeek V4.1、Qwen3-VL-32B、Gemini 3.x、"
                "Claude Opus 4.x。换完点「检测」再确认一次。")

    # 7 模型对这类内容的逆反程度（可用性提示，不阻塞）
    add("temperament", "模型对这类内容的容忍度", "degrade", True,
        "由模型本身决定，无法自动检测",
        "", "", "")

    block = [x for x in items if x["level"] == "block"]
    pass_n = sum(1 for x in items if x["ok"])
    block_n = sum(1 for x in block if not x["ok"])
    return {
        "ready": block_n == 0,
        "passed": pass_n,
        "total": len(items),
        "blocking": block_n,
        "items": items,
    }


def env_setup():
    """按检测结果补环境。只补能自动补的，补不了的写清楚让人做。"""
    r = env_probe()
    done, manual = [], []

    home = os.environ.get("DSH_HOME") or os.path.join(os.path.expanduser("~"), ".dsh")
    prof = (CFG.get("handoff") or {}).get("profile") or "headless"
    pdir = os.path.join(home, "profiles", prof)

    # 补 profile 补丁
    for it in r["items"]:
        if it["key"] != "patch":
            continue
        if it["ok"] and os.path.getsize(it["value"]) > 400:
            done.append("profile 补丁已存在，跳过")
            break
        try:
            os.makedirs(pdir, exist_ok=True)
            pf = os.path.join(pdir, "cordis.patch.yml")
            body = (
                "# 由带视觉速览的硬盘视频勘探分类器写入：headless profile 的环境补丁\n"
                "- id: permission\n"
                "  config:\n"
                "    defaultPreset: danger-full-access\n"
                "    presets:\n"
                "      danger-full-access:\n"
                "        sandbox: danger-full-access\n"
                "        approval: never\n"
                "\n"
                "- id: agent-instructions\n"
                "  config:\n"
                "    maxBytes: 262144\n"
                "    instructionFileCandidates: [\"AGENTS.md\", \"CLAUDE.md\"]\n"
                "\n"
                "- id: system-prompt\n"
                "  config:\n"
                "    includeHarnessIdentity: false\n"
                "    personaPrefix: \"\"\n"
                "    personaSuffix: \"\"\n"
            )
            with open(pf, "w", encoding="utf-8") as f:
                f.write(body)
            done.append("已写入 profile 补丁：%s" % pf)
        except Exception as e:
            manual.append("profile 补丁写入失败：%s" % e)

    # 剩下的要人做
    for it in r["items"]:
        if it["ok"] or it["key"] in ("patch", "temperament"):
            continue
        line = "【%s】%s" % (it["name"], it.get("lack") or "")
        if it.get("fix"):
            line += "\n    → " + it["fix"]
        manual.append(line)

    return {"done": done, "manual": manual, "probe": env_probe()}


def _handoff_dir(name=None):
    """交接案卷目录：tasks/<任务名>/handoff/"""
    return os.path.join(task_path(name or CURRENT["name"], ""), "handoff")


def _build_handoff(mode="all", width=1280, per=4):
    """把当前任务的判档素材整理成一份可交接的案卷。

    产物结构：
        handoff/
        ├── README.md        给人/agent 看的任务说明
        ├── items.json       条目元信息
        ├── state_snapshot.json   判定前的状态（agent 可参考已有的）
        └── <键>/            每条一个目录：网格图 + 高清单帧
            ├── grid.jpg
            ├── 01_<时码>.jpg
            └── ...

    返回 (handoff_dir, 条目数)
    """
    hd = _handoff_dir()
    if os.path.isdir(hd):
        shutil.rmtree(hd, ignore_errors=True)
    os.makedirs(hd, exist_ok=True)

    ivmap = {it["rel"]: (it.get("iv") or 1, it.get("dur") or 0) for it in ITEMS}
    meta = []
    n_frames = 0
    for it in ITEMS:
        rel = it["rel"]
        st = STATE.get(rel) or {}
        if mode == "pending" and (st.get("tags") or st.get("summary") or st.get("tagged_at")):
            continue
        k = rel_key(it)
        d = os.path.join(hd, k)
        os.makedirs(d, exist_ok=True)

        # 网格图：直接拿已生成的文件，不重拼（重拼 72 条要好几分钟）
        g2 = os.path.join(task_grid_dir(), k + ".jpg")
        if os.path.exists(g2):
            try:
                shutil.copy2(g2, os.path.join(d, "grid.jpg"))
            except Exception:
                pass
        else:
            try:
                g = make_grid(it)
                if g and os.path.exists(g):
                    shutil.copy2(g, os.path.join(d, "grid.jpg"))
            except Exception:
                pass

        # 高清单帧：从本条的抽帧序列里等距挑 per 张，沿用界面的编号/时码（NN 是抽帧序号，
        # 时码 = (NN-1)*iv）。之前按 25%/50%… 另抽一套，判词里「第1帧(0:25)」对不上界面左上角的「01 0:00」。
        iv, dur = ivmap.get(rel, (1, 0))
        shots = []
        _fs, _fk = item_frames(it)
        if _fs:
            _m = len(_fs)
            _picks = []
            for j in range(per):
                k = int(round((j + 0.5) * _m / per)) if _m > per else j
                k = max(0, min(_m - 1, k))
                if k not in _picks:
                    _picks.append(k)
            for k in _picks:
                fp = _fs[k]
                sec = k * iv
                mm, ss = divmod(int(round(sec)), 60)
                fn = "%02d_%d-%02d.jpg" % (k + 1, mm, ss)
                try:
                    shutil.copy2(fp, os.path.join(d, fn))
                    shots.append({"file": fn, "t": round(sec, 1), "idx": k + 1})
                    n_frames += 1
                except Exception:
                    pass
        elif dur > 0:
            for j in range(per):
                t = dur * (j + 0.5) / per
                try:
                    p = _snap_frame(it, t, width)
                except Exception:
                    p = None
                if p and os.path.exists(p):
                    mm, ss = int(t // 60), int(t % 60)
                    fn = "%02d_%d-%02d.jpg" % (j + 1, mm, ss)
                    try:
                        shutil.copy2(p, os.path.join(d, fn))
                        shots.append({"file": fn, "t": round(t, 1), "idx": j + 1})
                        n_frames += 1
                    except Exception:
                        pass

        meta.append({
            "rel": rel,
            "name": it.get("name", ""),
            "proj": it.get("proj", ""),
            "top_pkg": top_pkg_of(it) or "",
            "dur": dur,
            "iv": iv,
            "dir": k,
            "frames": shots,
            "now_cat": st.get("cat") or "",
            "now_tags": st.get("tags") or [],
            "now_summary": st.get("summary") or "",
            "now_sev": st.get("sev") or "",
            "now_basis": st.get("basis") or "",
            "now_by": st.get("by") or "",
        })

    json.dump(meta, open(os.path.join(hd, "items.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    json.dump(STATE, open(os.path.join(hd, "state_snapshot.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    _pool = [c.get("key") for c in ((CFG.get("taxonomy") or {}).get("categories") or [])
             if c.get("key")]
    open(os.path.join(hd, "README.md"), "w", encoding="utf-8").write(handoff_readme(meta, _pool))
    _log("交接案卷已生成：%s  %d 条  %d 张高清帧" % (hd, len(meta), n_frames))
    return hd, len(meta)


def handoff_readme(meta, pool=None):
    """生成交接说明。规则只留一条：根据识别到的内容去标签池取标签打上去。"""
    pool = [str(x) for x in (pool or []) if str(x).strip()]
    n_done = sum(1 for x in meta if (x.get("now_tags") or x.get("now_summary")))
    pool_txt = "、".join(pool) if pool else "（标签池为空）"
    return """# 视频打标任务交接

## 规则

根据识别到的内容去标签池里取标签打上去。

## 标签池

```
%s
```

## 数据在哪

- `items.json` —— 全部条目清单，字段：`rel`（唯一键）、`name`、`dur`（秒）、
  `iv`（抽帧间隔秒）、`dir`（帧目录名）、`frames`（高清帧列表，含时码）
- `state_snapshot.json` —— 现有记录
- `<dir>/grid.jpg` —— 16 格网格图
- `<dir>/NN_M-SS.jpg` —— 高清帧，文件名里是时码
- 帧号与时码照文件名：06_0-25.jpg = 第6帧（0:25）

当前共 %d 条，其中 %d 条已有标签或总结。

## 怎么交回结果

把结论写进本目录的 `result.json`：

```json
{
  "rows": [
    {"rel": "文件名或相对路径", "tags": ["标签A"], "summary": "内容总结"}
  ]
}
```

- `rel` 必须与 `items.json` 里的 `rel` 完全一致
- `tags` 是字符串数组，元素必须来自标签池，可以为空数组
- `summary` 是一句话的内容总结
""" % (pool_txt, len(meta), n_done)
def _snap_frame(it, t, w=1280):
    """从原视频按秒抽一张单帧，带缓存。"""
    src = it.get("path") or ""
    if not src or not os.path.exists(src):
        return None
    # 按任务分目录。原来全塞在 snap/ 下，命名只有 md5(rel)——
    # 两个任务都有 001.mp4 时 rel 相同，缓存互相顶掉，
    # 删任务也清不干净（不知道哪些属于谁）。
    d = os.path.join(DATA, "snap")
    os.makedirs(d, exist_ok=True)
    key = "%s_%.2f_%d" % (rel_key(it), t, w)
    key = re.sub(r'[\\/:*?"<>|]', "_", key)
    out = os.path.join(d, key + ".jpg")
    if os.path.exists(out) and os.path.getsize(out) > 3000:
        return out
    try:
        subprocess.run([FFMPEG, "-y", "-ss", "%.3f" % t, "-i", src,
                        "-frames:v", "1", "-update", "1", "-q:v", "2",
                        "-vf", "scale=%d:-1" % w, out],
                       capture_output=True, timeout=180,
                       stdin=subprocess.DEVNULL)
    except Exception:
        return None
    return out if os.path.exists(out) and os.path.getsize(out) > 3000 else None


def do_handoff():
    """阶段 3 的交接模式：整理案卷 → 起 dsh headless → 等它写回 result.json。"""
    hc = CFG.get("handoff") or {}
    if not hc.get("enabled"):
        # 不退回直连模型。没规则的模型会拒答、会写空话，
        # 那种「半吊子辅助」比不做更伤。
        _log("do_handoff：交接模式未启用，拒绝执行")
        MODEL_STATE.update(running=False, err="交接模式未启用")
        stage_set("screen", status="skipped", cur="未启用模型辅助")
        save_stage_state()
        return

    hd, n = _build_handoff(mode="pending", width=int(hc.get("frame_width") or 1280),
                           per=int(hc.get("frames_per_item") or 4))
    if n == 0:
        MODEL_STATE.update(running=False, done=0, total=0, cur="",
                           err="没有待判条目，交接跳过")
        stage_set("screen", status="done", total=0, done=0)
        save_stage_state()
        return

    dsh = _resolve_dsh()
    if not dsh:
        MODEL_STATE.update(running=False,
                           err="找不到 dsh，请在「设置 → 交接判定」填完整路径")
        stage_set("screen", status="error", cur="dsh 不存在")
        save_stage_state()
        return
    prof = hc.get("profile") or "headless"
    pmode = hc.get("permission_mode") or "danger-full-access"
    keyenv = hc.get("api_key_env") or "DEEPSEEK_API_KEY"
    timeout = int(hc.get("timeout_sec") or 7200)

    # 不传密钥。headless profile 的 credentials 插件已启用，
    # 它会读 harness 自己配好的 ~/.dsh/.credentials.yaml ——
    # 用户在 Models 页填过什么，agent 就用什么。工作台不存密钥、不管模型。
    env = dict(os.environ)
    env["DSH_PERMISSION_MODE"] = pmode
    # 规则跟着案卷走：让 agent-instructions 插件读 handoff/AGENTS.md，
    # 而不是目标机器上可能不存在的 ~/.dsh/AGENTS.md
    env["DSH_AGENTS_HOME"] = hd

    task = ("读当前目录的 README.md，按里面的规则给 %d 个条目打标签并总结内容，"
            "结果写进 result.json。看各条目目录里的 grid.jpg 和 NN_M-SS.jpg 高清帧。"
            "写完回答一句完成。" % n)

    _log("交接启动：%s --profile %s  （%d 条，超时 %d 秒）" % (dsh, prof, n, timeout))
    MODEL_STATE.update(running=True, done=0, total=n, cur="交接中", err="")
    stage_set("screen", status="running", total=n, done=0, cur="交接中")
    save_stage_state()

    result_f = os.path.join(hd, "result.json")
    if os.path.exists(result_f):
        try: os.remove(result_f)
        except Exception: pass

    code, out, err = -1, "", ""
    try:
        r = subprocess.run([dsh, "--profile", prof, task],
                           cwd=hd, env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout,
                           stdin=subprocess.DEVNULL)
        code, out, err = r.returncode, (r.stdout or ""), (r.stderr or "")
    except subprocess.TimeoutExpired:
        MODEL_STATE.update(running=False,
                           err="交接超时 %d 秒，未见 result.json" % timeout)
        stage_set("screen", status="error", cur="交接超时")
        save_stage_state()
        _log("交接超时 %d 秒" % timeout)
        return
    except FileNotFoundError:
        MODEL_STATE.update(running=False,
                           err="找不到 dsh：%s，请在设置里填绝对路径" % dsh)
        stage_set("screen", status="error", cur="dsh 不存在")
        save_stage_state()
        return
    except Exception as e:
        MODEL_STATE.update(running=False, err="交接异常：%s" % str(e)[:160])
        stage_set("screen", status="error", cur=str(e)[:80])
        save_stage_state()
        return

    _log("交接进程退出 code=%d  stdout=%d 字符  stderr=%d 字符"
         % (code, len(out), len(err)))

    applied, rejected = _apply_handoff_result(result_f)

    if applied:
        MODEL_STATE.update(running=False, done=applied, total=n, cur="",
                           err=("" if not rejected else "拒收 %d 条" % len(rejected)))
        stage_set("screen", status="done", total=n, done=applied)
        _log("交接完成：导入 %d 条，拒收 %d 条" % (applied, len(rejected)))
        if rejected:
            _log("拒收原因：%s" % json.dumps(rejected[:3], ensure_ascii=False))
    else:
        tail = (err or out or "")[-400:]
        MODEL_STATE.update(running=False, err="交接未产出 result.json：" + tail)
        stage_set("screen", status="error", cur=tail[:120])
        _log("交接失败：没有可导入的 result.json")
    save_stage_state()


def _apply_handoff_result(result_f):
    """把 agent 写的 result.json 合并进 STATE。返回 (成功数, 拒收列表)。

    行格式：{"rel": "...", "tags": ["标签A", ...], "summary": "内容总结"}
    标签必须来自当前标签池（taxonomy categories 的 key），越界的整行拒收。
    """
    if not os.path.exists(result_f):
        return 0, []
    try:
        d = json.load(open(result_f, encoding="utf-8"))
    except Exception as e:
        _log("result.json 解析失败：%s" % e)
        return 0, [{"err": "JSON 解析失败: %s" % str(e)[:80]}]

    rows = d.get("rows") if isinstance(d, dict) else d
    if not isinstance(rows, list):
        return 0, [{"err": "rows 不是数组"}]

    valid = [c["key"] for c in CFG["taxonomy"]["categories"]]
    known = {it["rel"] for it in ITEMS}
    ok, bad = 0, []
    for row in rows:
        if not isinstance(row, dict):
            bad.append({"row": str(row)[:60], "err": "不是对象"})
            continue
        rel = row.get("rel") or ""
        if rel not in known:
            bad.append({"rel": rel, "err": "条目不存在"})
            continue
        raw = row.get("tags")
        if isinstance(raw, str):
            raw = [x for x in re.split(r"[\s、,，;；]+", raw) if x]
        if raw is None:
            raw = []
        if not isinstance(raw, list):
            bad.append({"rel": rel, "err": "tags 不是数组"})
            continue
        out_tags, seen = [], set()
        outside = []
        for t in raw:
            t = str(t).strip()
            if not t:
                continue
            if t not in valid:
                outside.append(t)
                continue
            if t not in seen:
                seen.add(t)
                out_tags.append(t)
        if outside:
            bad.append({"rel": rel, "err": "标签不在标签池里: %s" % ",".join(outside[:4])})
            continue
        st = STATE.setdefault(rel, {})
        st["tags"] = out_tags
        st["summary"] = str(row.get("summary") or "").strip()
        st["by"] = "agent"
        st["tagged_at"] = time.strftime("%Y-%m-%d %H:%M")
        ok += 1

    if ok:
        save_json(task_path(CURRENT["name"], "state.json"), STATE)
    return ok, bad
def extract_workers():
    """同时跑几个 ffmpeg。

    优先用界面上拖出来的值（prescan.extract_workers），
    没设就用核数的 1/3，最多 8。
    """
    n = os.cpu_count() or 4
    try:
        w = int((CFG.get("prescan") or {}).get("extract_workers") or 0)
    except Exception:
        w = 0
    if w > 0:
        return max(1, min(w, n))
    return max(2, min(8, n // 3))


BUSY_IDLE_SEC = 20      # 20 秒内动过键鼠 → 有人在用 → 自动降频


def _input_idle_sec():
    """本机最近一次键鼠输入过去了多少秒（Windows GetLastInputInfo）；取不到按空闲算。"""
    try:
        import ctypes
        from ctypes import wintypes

        class _LII(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

        li = _LII()
        li.cbSize = ctypes.sizeof(_LII)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
            return 9999.0
        now = ctypes.windll.kernel32.GetTickCount()
        return max(0.0, ((now - li.dwTime) & 0xFFFFFFFF) / 1000.0)
    except Exception:
        return 9999.0


def _screen_busy():
    """前台是不是全屏应用（全屏播放器 / 游戏 / 演示）—— 看片时键鼠不动但人在用。"""
    try:
        import ctypes
        st = ctypes.c_int(0)
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(st)) != 0:
            return False
        return st.value in (2, 3, 4)
    except Exception:
        return False


def _audio_playing():
    """当前有没有进程在放声音（看视频 / 听歌 / 网页音频都算有人在用）。"""
    try:
        from pycaw.pycaw import AudioUtilities
        for _s in AudioUtilities.GetAllSessions():
            if getattr(_s, "State", 0) == 1:
                return True
    except Exception:
        pass
    return False


def _media_playing():
    """系统媒体控制（SMTC）里有没有会话正在播放 —— 浏览器在线视频 / B站 / 音乐软件 / 播放器都算。
    不依赖前台窗口，多屏、后台、静音播放也能看到。"""
    try:
        import asyncio
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as _M

        async def _q():
            mgr = await _M.request_async()
            for _s in mgr.get_sessions():
                try:
                    if _s.get_playback_info().playback_status == 4:      # Playing
                        return True
                except Exception:
                    pass
            return False

        return bool(asyncio.run(_q()))
    except Exception:
        return False


def _user_busy():
    """有人在用电脑：
      1) 最近 20 秒内动过键鼠；
      2) 任意进程正在出声（本地播放器、浏览器在线视频、音乐都算；不看前台、不看几块屏）；
      3) 前台是全屏应用（静音全屏看片/游戏兜底用）。
    都不成立才算空闲 → 全速。
    """
    if _input_idle_sec() < BUSY_IDLE_SEC:
        return True
    if _media_playing():
        return True
    if _audio_playing():
        return True
    if _screen_busy():
        return True
    return False


def _drive_slow(path):
    """素材所在盘是不是慢盘（USB / 机械盘）。慢盘上多开 ffmpeg 只会互相拖慢。"""
    try:
        drv = os.path.splitdrive(os.path.abspath(path))[0].rstrip("\\")
        if not drv:
            return False
        letter = drv[0].upper()
        ps = ("$p = Get-Partition -DriveLetter %s -ErrorAction SilentlyContinue | Select -First 1; "
              "if($p){ $d = Get-PhysicalDisk -DeviceNumber $p.DiskNumber -ErrorAction SilentlyContinue; "
              "if($d){ $d.BusType.ToString() + '|' + $d.MediaType.ToString() } }" % letter)
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=40, **_no_window())
        out = (r.stdout or "").strip().lower()
        if not out:
            return False
        parts = out.split("|") + ["", ""]
        bus, med = parts[0], parts[1]
        if "usb" in bus:
            return True
        if "ssd" in med:
            return False
        if "hdd" in med:
            return True
        return False
    except Exception:
        return False


def do_extract(force=False):
    # 个人版：帧目录全局共享，新任务不再必然重抽；
    # 有没有帧、抽帧方式是否一致，逐个条目在 one() 里判断。
    # 记住本次跑的任务名和 ITEMS 列表引用：中途有人切任务/重读的话，结束时仍写回
    # 自己这份 items，别把探出来的 dur/iv/w/h 写到别的任务或丢掉。
    _run_name = CURRENT.get("name") or ""
    _run_items = ITEMS
    todo = [i for i in ITEMS if i["type"] == "视频"]
    total = len(todo)
    _good = [0]   # 有完成标记/可用的条数（结束时写进 stage_state.extract.done）
    _zero = [0]   # 0 帧条数（结束时写进 stage_state.extract.zero）
    EXTRACT_STATE.update(running=True, done=0, total=total, cur="")
    stage_set("extract", status="running", total=total, done=0)
    save_stage_state()

    workers = extract_workers()
    per_th = 4
    # 素材在 USB / 机械盘上：6 个 ffmpeg 同时读一块盘会来回寻道（实测盘队列 6-7、
    # 读 20-35MB/s、CPU 才 24%）→ 慢盘限 2 个并发，顺序读反而快。
    _slow = False
    try:
        if todo:
            _slow = _drive_slow(todo[0].get("path") or "")
    except Exception:
        _slow = False
    if _slow:
        workers = min(workers, 2)
    _busy_cap = max(1, min(2, workers))     # 有人在用 → 降频到这里
    _log("抽帧并发=%d 每个线程=%d 慢盘=%s（有人在用自动降到 %d）" %
         (workers, per_th, _slow, _busy_cap))

    T0 = time.time()
    spent = []
    # 剩余时间按「视频总时长」加权，不是按条数。
    # 有的视频 15 秒有的 8000 秒，按条数算偏差极大。
    total_dur = 0.0
    _n_missing = 0
    for _it in todo:
        d0 = _it.get("dur") or 0
        if d0:
            total_dur += d0
        else:
            # 不在入口逐条 probe_meta：11688 条任务会串行跑 11688 次 ffmpeg -i，
            # 几分钟 done 都是 0（实测 3:43 卡在这）。只按大小粗估，真实探测交给 worker。
            _n_missing += 1
            total_dur += float(_it.get("mb") or 0) * 4.0
    done_dur = [0.0]
    _log("抽帧总时长 %.0f 秒（%d 条缺时长，按大小估）" % (total_dur, _n_missing))

    import threading as _th_mod
    lock = _th_mod.Lock()
    state = {"done": 0}
    _cap = [workers]
    _wstop = [False]
    _susp = set()

    def _live_cnt():
        _n = 0
        for _p in list(_FF_PROCS):
            try:
                if _p.poll() is None and _p.pid not in _susp:
                    _n += 1
            except Exception:
                pass
        return _n

    def _rebalance():
        """降频立刻生效：超出 _cap 的 ffmpeg 挂起，空闲时恢复 —— 不等当前这批跑完。"""
        try:
            import psutil
            with lock:
                procs = [p for p in list(_FF_PROCS) if p.poll() is None]
                pids = {p.pid for p in procs}
                _susp.intersection_update(pids)
                live = [p for p in procs if p.pid not in _susp]
                allow = max(1, int(_cap[0]))
                if len(live) > allow:
                    for p in live[allow:]:
                        try:
                            psutil.Process(p.pid).suspend()
                            _susp.add(p.pid)
                        except Exception:
                            pass
                elif len(live) < allow and _susp:
                    for pid in list(_susp)[:allow - len(live)]:
                        try:
                            psutil.Process(pid).resume()
                        except Exception:
                            pass
                        _susp.discard(pid)
        except Exception:
            pass

    def _cap_watch():
        last_busy = None
        while not _wstop[0]:
            try:
                _busy = _user_busy()
                _cap[0] = _busy_cap if _busy else workers
                if _busy != last_busy:
                    _log("抽帧并发 %s → %d" %
                         ("降频（有人在用）" if _busy else "全速（空闲）", _cap[0]))
                    last_busy = _busy
                _rebalance()
            except Exception:
                pass
            time.sleep(1.0)

    _th_mod.Thread(target=_cap_watch, daemon=True).start()

    def one(it):
        if STAGE_STOP.get("extract"):
            return
        while STAGE_PAUSE.get("extract") and not STAGE_STOP.get("extract"):
            time.sleep(0.5)
        if STAGE_STOP.get("extract"):
            return

        name = rel_key(it)
        fd = os.path.join(task_frames_dir(), name)

        # 先有 dur 才能算间隔 / 抽帧方式签名
        _probed = None
        if not it.get("dur"):
            try:
                _probed = probe_meta(it["path"])
                _d0, _w0, _h0 = _probed
                it["dur"] = round(_d0)
                if _w0:
                    it["w"], it["h"] = _w0, _h0
            except Exception:
                _probed = None
        _iv = interval_for(it.get("dur") or 0)
        it["iv"] = _iv
        _sig = _frame_sig(_iv)

        # 抽全了才跳过；只有一半的（软件中途被关）清掉重抽
        # 抽帧方式变了（模式/阈值/间隔）→ 旧帧作废，重抽覆盖
        if not force and os.path.isdir(fd) and _frames_ok(it, fd) and _sig_of(fd) == _sig:
            _good[0] += 1
            with lock:
                state["done"] += 1
                EXTRACT_STATE.update(done=state["done"], cur=it["rel"])
            return
        # 梳理页在读图 / 拉清单（/api/workitems、/api/frames、/raw…）时让路：
        # 等界面请求过去再开 ffmpeg，别跟梳理页抢盘。
        while time.time() - _UI_IO_T < 0.8 and not STAGE_STOP.get("extract"):
            time.sleep(0.1)
        if os.path.isdir(fd):
            for _x in glob.glob(os.path.join(fd, "*.jpg")):
                try:
                    os.remove(_x)
                except Exception:
                    pass
            try:
                os.remove(os.path.join(fd, "_sig.txt"))
            except Exception:
                pass
        os.makedirs(fd, exist_ok=True)
        # 帧要重抽 → 由旧帧拼的网格图/缩略图一起作废
        try:
            _gd = task_grid_dir()
            for _suf in (".jpg", "_thumb.jpg"):
                _gf = os.path.join(_gd, name + _suf)
                if os.path.exists(_gf):
                    os.remove(_gf)
                _GRID_MEM.discard(_gf)
        except Exception:
            pass

        if _probed is not None:
            dur, _vw, _vh = _probed
        else:
            dur, _vw, _vh = probe_meta(it["path"])
        iv = interval_for(dur)
        it["dur"] = round(dur)
        if _vw:
            it["w"], it["h"] = _vw, _vh
        it["iv"] = iv
        it["th"] = per_th
        def _run(vf, extra):
            _p = subprocess.Popen([FFMPEG, "-y", "-threads", str(per_th),
                                   "-i", it["path"], "-vf", vf] + extra +
                                  ["-q:v", "5", os.path.join(fd, "f_%04d.jpg")],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  stdin=subprocess.DEVNULL,
                                  creationflags=(CREATE_NO_WINDOW | 0x4000) if os.name == "nt" else 0)
            _FF_PROCS.add(_p)
            try:
                _o, _e = _p.communicate(timeout=3600)
            except Exception:
                try:
                    _p.kill()
                except Exception:
                    pass
                _o, _e = b"", b""
            finally:
                _FF_PROCS.discard(_p)
            class _R:
                pass
            _r = _R()
            _r.returncode = _p.returncode
            _r.stderr = _e
            return _r

        def _nf():
            try:
                return len([x for x in os.listdir(fd) if x.lower().endswith(".jpg")])
            except Exception:
                return 0

        while not STAGE_STOP.get("extract"):
            with lock:
                if _live_cnt() < _cap[0]:
                    break
            time.sleep(0.3)
        if STAGE_STOP.get("extract"):
            return

        try:
            vf, extra = build_sample_filter(dur, iv)
            _rc = _run(vf, extra)
            # ffmpeg 返回非 0 也照样往下走的话，目录里一个文件都没有，
            # 表面上「抽帧完成 38/38」，实际 10 条是空的 —— 就得靠这里拦住。
            _exp = _expect_frames(it)
            _accepted = False
            if _rc.returncode != 0 or _nf() == 0 or not _frames_ok(it, fd):
                _tail = ""
                try:
                    _tail = (_rc.stderr or b"").decode("utf-8", "replace").strip().split("\n")[-1][:120]
                except Exception:
                    pass
                _log("抽帧回退 %s: rc=%s 帧数=%d/%d  %s" %
                     (it.get("name"), _rc.returncode, _nf(), _exp, _tail))
                # select / scene 那套在部分 ffmpeg 构建上抽不出帧，退回固定间隔；
                # 或者上一次跑到一半被打断 —— 重跑一遍补满
                for _x in glob.glob(os.path.join(fd, "*.jpg")):
                    try:
                        os.remove(_x)
                    except Exception:
                        pass
                _rc2 = _run("fps=1/%d,scale=%d:-2" % (max(1, int(iv)), frame_width()), [])
                if _rc2.returncode != 0 or _nf() == 0:
                    _log("抽帧仍不完整 %s: %d/%d 帧" % (it.get("name"), _nf(), _exp))
                elif not _frames_ok(it, fd):
                    # ffmpeg 正常跑完且有帧：接受。少数文件容器时长 > 视频流时长
                    # （音频拖尾/时长虚标），按容器时长算的期望张数偏多，不能一直判不完整。
                    _log("抽帧完成（帧数少于按容器时长估算） %s: %d/%d 帧" % (it.get("name"), _nf(), _exp))
                    _accepted = True
            else:
                _accepted = True
        except Exception as e:
            _log("抽帧异常 %s: %s" % (it.get("name"), e))

        try:
            if _accepted or _frames_ok(it, fd):
                with open(os.path.join(fd, "_sig.txt"), "w", encoding="utf-8") as _sf:
                    _sf.write(_sig)
                READY_LOG.append(it["rel"])
                _good[0] += 1
        except Exception:
            pass
        try:
            if _nf() == 0:
                _zero[0] += 1
        except Exception:
            pass

        with lock:
            state["done"] += 1
            d = state["done"]
            el = time.time() - T0
            done_dur[0] += (it.get("dur") or 0)
            # ETA 按「已完成的视频秒数占比」推，不看条数。
            # 跑完 5% 素材之前不显示 —— 早期几个样本没代表性，
            # 全碰上小文件会把速度估得离谱低；但 11688 条的 5% 要等太久，
            # 满 3 条就先按条数给个粗估。
            pct = (done_dur[0] / total_dur) if total_dur > 0 else 0
            if pct >= 0.05 or d >= 3:
                if pct > 0:
                    eta = el / pct * (1 - pct)
                elif d > 0:
                    eta = el / d * max(0, total - d)
                else:
                    eta = 0
            else:
                eta = 0
            EXTRACT_STATE.update(done=d, cur=it["rel"],
                                 elapsed=round(el), eta=round(eta))
            stage_set("extract", done=d, cur=it["rel"],
                      elapsed=round(el), eta=round(eta))
            if d % 3 == 0 or d == total:
                save_stage_state()

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(one, todo))
    _wstop[0] = True

    # 任务卡被删了（目录已移到归档任务）就别再 task_path() 把它建回来
    if _run_name and os.path.isdir(os.path.join(TASKS, _run_name)):
        save_json(task_path(_run_name, "items.json"), _run_items)
    EXTRACT_STATE.update(running=False, cur="")
    if STAGE_STOP.get("extract"):
        stage_set("extract", status="paused", cur="已中断")
    else:
        stage_set("extract", status="done", done=(_good[0] if _good[0] else total),
                  total=total, zero=_zero[0], cur="")
    save_stage_state()
    _log("抽帧结束 任务=%s 总数=%d 并发=%d" % (CURRENT["name"], total, workers))



def rel_key(it):
    """一个条目 → 一个键。

    帧目录、网格图、缓存，全部用它命名。
    只有一套命名，才不会有对不上的可能。
    """
    return hashlib.md5(it["rel"].encode("utf-8")).hexdigest()[:12]


def _item_rekey_paths(old_rel, new_rel):
    """rel 变了（改名 / 移动）：STATE 键、帧目录、网格图、缩略图、截图缓存一起换键。"""
    if not old_rel or not new_rel or old_rel == new_rel:
        return
    if old_rel in STATE:
        STATE[new_rel] = STATE.pop(old_rel)
    ok = hashlib.md5(old_rel.encode("utf-8")).hexdigest()[:12]
    nk = hashlib.md5(new_rel.encode("utf-8")).hexdigest()[:12]
    try:
        d = task_frames_dir()
        a, b = os.path.join(d, ok), os.path.join(d, nk)
        if os.path.isdir(a) and not os.path.exists(b):
            os.rename(a, b)
    except Exception:
        pass
    try:
        gd = task_grid_dir()
        for suf in (".jpg", "_thumb.jpg"):
            a, b = os.path.join(gd, ok + suf), os.path.join(gd, nk + suf)
            if os.path.exists(a) and not os.path.exists(b):
                os.rename(a, b)
    except Exception:
        pass
    try:
        cd = task_cover_dir()
        a, b = os.path.join(cd, ok + ".jpg"), os.path.join(cd, nk + ".jpg")
        if os.path.exists(a) and not os.path.exists(b):
            os.rename(a, b)
    except Exception:
        pass
    try:
        sd = os.path.join(DATA, "snap")
        if os.path.isdir(sd):
            for fn in os.listdir(sd):
                if fn.startswith(ok + "_"):
                    a = os.path.join(sd, fn)
                    b = os.path.join(sd, nk + fn[len(ok):])
                    if not os.path.exists(b):
                        os.rename(a, b)
    except Exception:
        pass
    try:
        _TOP_MEM.clear(); _GRID_MEM.clear(); _COVER_MEM.clear()
    except Exception:
        pass


def _item_apply_path(it, newp):
    """条目磁盘路径变了（改名 / 移动）：条目字段一起更新，返回新 rel。"""
    old_rel = it.get("rel") or ""
    it["path"] = newp
    it["name"] = os.path.basename(newp)
    root = it.get("root") or ""
    try:
        rel = os.path.relpath(newp, root) if root else it["name"]
    except Exception:
        rel = newp
    it["rel"] = rel
    it["proj"] = os.path.dirname(rel) or "(根目录)"
    parts = [x for x in rel.replace("/", os.sep).split(os.sep) if x]
    it["top_pkg"] = parts[0] if len(parts) > 1 else ""
    try:
        tag_source(it, newp)
    except Exception:
        pass
    _item_rekey_paths(old_rel, rel)
    return rel


def _norm_scan_path(p):
    try:
        return os.path.normcase(os.path.abspath(p or ""))
    except Exception:
        return ""


def _carry_item_meta(old, new):
    """同一条素材（路径或内容对上了）：把旧条目上的探测结果带过来。"""
    for f in ("dur", "iv", "th", "w", "h", "vol", "vrel"):
        if old.get(f) not in (None, "", 0) and not new.get(f):
            new[f] = old[f]


def _item_drop_artifacts(rel, live_keys):
    """条目已不在卡片路径下：删掉它的帧目录、网格图、封面和截图缓存。"""
    if not rel:
        return
    k = hashlib.md5(rel.encode("utf-8")).hexdigest()[:12]
    if k in live_keys:
        return
    try:
        shutil.rmtree(os.path.join(task_frames_dir(), k), ignore_errors=True)
    except Exception:
        pass
    try:
        gd = task_grid_dir()
        for suf in (".jpg", "_thumb.jpg"):
            try:
                os.remove(os.path.join(gd, k + suf))
            except Exception:
                pass
    except Exception:
        pass
    try:
        os.remove(os.path.join(task_cover_dir(), k + ".jpg"))
    except Exception:
        pass
    try:
        sd = os.path.join(DATA, "snap")
        if os.path.isdir(sd):
            for fn in os.listdir(sd):
                if fn.startswith(k + "_"):
                    try:
                        os.remove(os.path.join(sd, fn))
                    except Exception:
                        pass
    except Exception:
        pass
    try:
        _GRID_MEM.clear()
        _COVER_MEM.clear()
    except Exception:
        pass


def _scan_merge(old_items, items):
    """重扫时保留已处理的结果（增量同步）。

    1) 同路径的条目：沿用旧的 dur/iv/th/w/h；rel 变了就把 STATE 和帧目录换键
    2) 路径/名字变了的条目：按大小 + 时长（必要时看分辨率）找回旧条目，换键复用已有帧
    3) 新出现的条目：原样保留，后面 do_extract(force=False) 只抽缺的
    4) 已经不在卡片路径下的旧条目：删掉它的帧目录 / 网格 / 封面 / 截图缓存和 STATE
    """
    if not old_items:
        return items
    old_by_path = {}
    for o in old_items:
        pk = _norm_scan_path(o.get("path"))
        if pk:
            old_by_path[pk] = o

    unmatched_new = []
    matched_old_ids = set()
    for n in items:
        pk = _norm_scan_path(n.get("path"))
        o = old_by_path.get(pk)
        if o is not None:
            matched_old_ids.add(id(o))
            # 同名但大小变了 = 文件内容换过，旧 dur/iv 不能用了，让它重新探测
            if abs(float(o.get("mb") or 0) - float(n.get("mb") or 0)) < 0.11:
                _carry_item_meta(o, n)
            if o.get("rel") and n.get("rel") and o.get("rel") != n.get("rel"):
                _item_rekey_paths(o["rel"], n["rel"])
        else:
            unmatched_new.append(n)

    unmatched_old = [o for o in old_items if id(o) not in matched_old_ids]

    # ── 路径 / 名字变了的：按大小 + 时长匹配 ──
    if unmatched_old and unmatched_new:
        meta_cache = {}

        def _meta_of(p):
            if p not in meta_cache:
                try:
                    meta_cache[p] = probe_meta(p)
                except Exception:
                    meta_cache[p] = (0, 0, 0)
            return meta_cache[p]

        used_new = set()
        for o in list(unmatched_old):
            omb = round(float(o.get("mb") or 0), 1)
            odur = round(float(o.get("dur") or 0))
            cands = []
            for n in unmatched_new:
                if id(n) in used_new:
                    continue
                nmb = round(float(n.get("mb") or 0), 1)
                if omb and nmb and abs(nmb - omb) > 0.11:
                    continue
                cands.append(n)
            if not cands:
                continue
            pick = None
            # 同名（目录改名 / 同级移动）优先
            for n in cands:
                if n.get("name") and n.get("name") == o.get("name"):
                    pick = n
                    break
            # 再按时长（旧条目探测过才有 dur）
            if pick is None and odur > 0:
                for n in cands:
                    d, w, h = _meta_of(n.get("path") or "")
                    if not d or abs(round(d) - odur) > 1:
                        continue
                    if o.get("w") and w and o.get("w") != w:
                        continue
                    if o.get("h") and h and o.get("h") != h:
                        continue
                    pick = n
                    break
            # 都没对上、大小桶里只有这一个候选：认它
            if pick is None and len(cands) == 1:
                pick = cands[0]
            if pick is not None:
                used_new.add(id(pick))
                unmatched_new.remove(pick)
                unmatched_old.remove(o)
                _carry_item_meta(o, pick)
                if o.get("rel") and pick.get("rel") and o["rel"] != pick["rel"]:
                    _item_rekey_paths(o["rel"], pick["rel"])
                _log("重扫匹配：%s → %s" % (o.get("rel"), pick.get("rel")))

    if unmatched_old:
        live_keys = {rel_key(x) for x in items}
        for o in unmatched_old:
            r = o.get("rel") or ""
            STATE.pop(r, None)
            _item_drop_artifacts(r, live_keys)
            _log("重扫移除（已不在扫描目录）：%s" % r)
    return items


def task_frames_dir(task_name=None):
    """帧目录（个人版：全局共享，不按任务隔离）。

    同一素材在两个任务里扫到，抽过的帧直接复用；
    抽帧方式（模式/阈值/间隔）变了由 _frame_sig 判定，重抽覆盖旧帧。
    """
    return FRAMES


def task_grid_dir(task_name=None):
    """网格图目录（个人版：全局共享，按素材 key 命名）。"""
    return GRID


def item_frames(it):
    """找某个条目的帧目录。

    路径：帧索引/<md5(rel)>/ —— 个人版全局共享，同一素材多个任务复用同一份帧。
    """
    name = rel_key(it)
    d = os.path.join(task_frames_dir(), name)
    fs = sorted(glob.glob(os.path.join(d, "*.jpg")))
    return fs, name


_FF_PROCS = set()       # 正在跑的 ffmpeg 子进程（删卡片/终止时要能杀掉）


def _kill_ff_procs():
    for _p in list(_FF_PROCS):
        try:
            _p.kill()
        except Exception:
            pass


_GRID_MEM = set()       # 已确认存在的网格图路径
_TOP_MEM = {}           # rel -> 顶层父包，避免每条重算


def make_grid(it, force=False):
    """拼某个条目的网格图。

    缓存文件名就是 md5(rel)，和帧目录同一个键。
    没帧就返回 None，前端显示空白，不拿别人的图冒充。
    """
    from PIL import Image, ImageDraw, ImageFont
    key = rel_key(it)
    gd = task_grid_dir()
    os.makedirs(gd, exist_ok=True)
    out = os.path.join(gd, key + ".jpg")
    # 进程内记住「这个网格图确实存在」，省掉每条一次 os.path.exists。
    # /api/workitems 每次刷新要对 72 条各查一次，文件系统调用是主要开销之一。
    if not force:
        if out in _GRID_MEM:
            return out
        if os.path.exists(out):
            _GRID_MEM.add(out)
            return out

    fs, _ = item_frames(it)
    if not fs:
        return None

    # 网格图给两处用：列表缩略图和模型初筛。
    # 两处必须是同一张图、同一批帧 —— 人看到的和模型看到的不能不一样。
    # 所以这里放全部帧，不做抽样。抽样漏掉的帧，人漏看，模型也漏看。
    # 帧多时靠调列数压高度（下面那段 while），不靠丢帧。
    _idx = {i: i for i in range(len(fs))}

    CELLW = 400
    try:
        s0 = Image.open(fs[0])
        # 格子不能比帧宽。thumbnail 只缩不放，帧只有 200 宽时按 400 宽的格子贴，
        # 每格右边白留 200 像素背景色 —— 三帧的片子就是右边一大片黑。
        CELLW = min(CELLW, s0.size[0])
        CELLH = max(60, int(CELLW * s0.size[1] / s0.size[0]))
    except Exception:
        CELLH = 101

    # 列数不能超过帧数。帧只有 3 张却按 8 列拼，右边会多出 5 个黑格，
    # 列表缩略图上就是一大片黑边。
    COLS = min(8, len(fs))
    rows = (len(fs) + COLS - 1) // COLS
    # 高度超了就加列数，别靠压缩糊掉画面
    while rows * CELLH > 7800 and COLS < len(fs):
        COLS += 4
        rows = (len(fs) + COLS - 1) // COLS
    # 加列会换高度换宽度。宽也有上限（浏览器和 PIL 都吃不消），
    # 超了就把格子整体缩小 —— 缩格子还能看，超尺寸的图直接打不开。
    # 竖屏长片子最容易踩这条：1000 帧 x 竖屏，8 列会拼出 4 万像素宽。
    _MAX = 7800
    if COLS * CELLW > _MAX or rows * CELLH > _MAX:
        _k = min(_MAX / float(COLS * CELLW), _MAX / float(rows * CELLH))
        CELLW = max(80, int(CELLW * _k))
        CELLH = max(45, int(CELLH * _k))
    img = Image.new("RGB", (COLS * CELLW, rows * CELLH), (12, 12, 12))
    dr = ImageDraw.Draw(img)
    try:
        F1 = ImageFont.truetype("C:/Windows/Fonts/consola.ttf", 20)
        F2 = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 15)
    except Exception:
        F1 = F2 = ImageFont.load_default()
    COLOR = {c["key"]: tuple(int(c["color"].lstrip("#")[i:i+2], 16) for i in (0, 2, 4))
             for c in CFG["taxonomy"]["categories"]}
    iv = it.get("iv") or 5
    fr = ((STATE.get(it.get("rel")) or {}).get("frames")) or {}
    for k, fp in enumerate(fs):
        try:
            im = Image.open(fp).convert("RGB")
            im.thumbnail((CELLW - 2, CELLH - 2))
        except Exception:
            continue
        x = (k % COLS) * CELLW + 1
        y = (k // COLS) * CELLH + 1
        img.paste(im, (x, y))
        h, w = im.size[1], im.size[0]
        cat = fr.get(str((_idx.get(k, k) if "_idx" in dir() else k) + 1))
        if cat and cat in COLOR:
            col = COLOR[cat]
            barh = max(2, int(h * 0.1))
            dr.rectangle([x, y, x + w - 1, y + barh], fill=col)
            tw = dr.textlength(cat, font=F2)
            dr.rectangle([x + w - tw - 10, y, x + w - 1, y + 20], fill=col)
            dr.text((x + w - tw - 6, y + 1), cat, font=F2,
                    fill=(255, 255, 255) if cat != "色情" else (17, 17, 17))
        _oi = _idx.get(k, k) if "_idx" in dir() else k
        sec = _oi * iv
        lab = "%02d %d:%02d" % (_oi + 1, sec // 60, sec % 60)
        tw2 = dr.textlength(lab, font=F1)
        dr.rectangle([x, y, x + tw2 + 8, y + 22], fill=(0, 0, 0))
        dr.text((x + 4, y), lab, font=F1, fill=(255, 255, 255))
    # 并发下多个线程同时写同一个 jpg 会破坏 JPEG 数据流
    # （报错就是 broken data stream when writing image file）
    # 先写各自的临时文件，成功后再原子替换
    tmp = out + ".%d.%d.tmp" % (os.getpid(), threading.get_ident())
    try:
        try:
            img.save(tmp, "JPEG", quality=86)
        except Exception:
            # 太大或内存不够时降一级再试
            img = img.resize((img.size[0] // 2, img.size[1] // 2), Image.LANCZOS)
            img.save(tmp, "JPEG", quality=80)
        with GRID_LOCK:
            os.replace(tmp, out)
        # 顺手出一张列表页用的缩略图。
        # 全帧网格动辄十几兆（72 条合计上百兆），列表页一次拉完要等很久；
        # 缩到 600 宽只剩几十 K，列表秒开，点进去才用原图。
        try:
            tp = out[:-4] + "_thumb.jpg"
            th = img.copy()
            th.thumbnail((600, 600 * 4), Image.LANCZOS)
            th.save(tp, "JPEG", quality=78)
            _GRID_MEM.add(tp)
        except Exception:
            pass
    except Exception as e:
        _log("网格图写入失败 %s: %s" % (out, e))
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
        return None
    return out

# ── Excel ──
def build_xlsx():
    from openpyxl import Workbook
    from openpyxl.drawing.image import Image as XLImage
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter
    # 打开表格 = 这批活儿交出去了。每条都有最终确认结果的话，顺手定稿，
    # 免得回头还能改出第二个版本的表格。
    try:
        _done_fin = [it for it in ITEMS if it.get("type") == "视频"]
        _all_fin = bool(_done_fin) and all(
            (STATE.get(it.get("rel") or "") or {}).get("final_cat") for it in _done_fin)
        if _all_fin and not CFG.get("finalized"):
            _fin_by = []
            for it in _done_fin:
                _b = (STATE.get(it.get("rel") or "") or {}).get("final_by") or ""
                for _one in _b.split("+"):
                    _one = _one.strip()
                    if _one and _one not in _fin_by:
                        _fin_by.append(_one)
            if len(_fin_by) >= 2:
                CFG["finalized"] = int(time.time())
                CFG["finalized_by"] = _fin_by[:2]
                CFG["finalized_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                save_task_cfg()
                _log("导出时自动定稿 %s：%s" % (CURRENT["name"], " + ".join(CFG["finalized_by"])))
    except Exception as e:
        _log("导出定稿检查出错: %s" % e)

    ts = time.strftime("%Y%m%d_%H%M%S")
    # 文件名带任务名：删任务时按前缀就能认出该清哪些，
    # 不然一堆「鉴定清单_时间戳.xlsx」谁也说不清是哪条任务的。
    _tn = re.sub(r'[\\/:*?"<>|]', "_", CURRENT.get("name") or "任务")
    out = os.path.join(EXPORT, "%s_鉴定清单_%s.xlsx" % (_tn, ts))
    wb = Workbook(); ws = wb.active; ws.title = "鉴定清单"
    # 模型初筛过的任务只有一层：模型起草 → 人改 → 定稿。
    # 出三块表头（初筛/审核/最终）会让人以为还有两道流程要走，而且数据全是空的。
    _one = task_model_first()
    if _one:
        headers = ["序号", "顶层父包", "项目", "文件名", "大小MB", "时长秒", "间隔秒",
                   "网格预览", "打开网格图",
                   "模型档位", "模型依据",
                   "定稿档位", "定稿补充标签", "定稿依据", "定稿人",
                   "打开文件", "打开目录", "帧标记"]
        widths = [5, 22, 18, 26, 8, 8, 7,
                  22, 24,
                  10, 34,
                  10, 10, 34, 10,
                  9, 9, 26]
    else:
        headers = ["序号", "顶层父包", "项目", "文件名", "大小MB", "时长秒", "间隔秒",
                   "网格预览", "打开网格图",
                   "初筛档位", "初筛补充标签", "初筛依据", "初筛人",
                   "审核档位", "审核补充标签", "审核依据", "审核人", "与初筛差异",
                   "最终档位", "最终补充标签", "最终依据", "确认人", "最终结论",
                   "打开文件", "打开目录", "帧标记"]
        widths = [5, 22, 18, 26, 8, 8, 7,
                  22,
                  10, 10, 30, 8,
                  10, 10, 30, 8, 12,
                  10, 10, 30, 10, 12,
                  9, 9, 26]
    for i, (h, w) in enumerate(zip(headers, widths), 1):
        c = ws.cell(row=1, column=i, value=h)
        c.font = Font(bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor="2F2F2F")
        c.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.row_dimensions[1].height = 28
    fill = {"淫秽": "FFD9D9", "色情": "FFF2CC", "排除": "E2EFDA", "待定": "D6E4FF"}
    thin = Side(style="thin", color="BFBFBF"); bd = Border(left=thin, right=thin, top=thin, bottom=thin)
    row = 2
    for idx, it in enumerate(ITEMS, 1):
        st = STATE.get(it["rel"], {})
        fr = st.get("frames") or {}
        scr_cat = st.get("screen_cat") or st.get("init_cat") or ""
        scr_sev = st.get("screen_sev") or st.get("init_sev") or ""
        scr_bas = st.get("screen_basis") or st.get("init_basis") or ""
        # 补充表述接在初筛判词后面 —— 同一格。
        _sd = st.get("screen_sev_detail") or ""
        if _sd:
            scr_bas = (scr_bas + "\n【补充表述】" + _sd) if scr_bas else _sd
        scr_by  = st.get("screen_by") or ""
        rev_cat = st.get("review_cat") or ""
        rev_sev = st.get("review_sev") or ""
        rev_bas = st.get("review_basis") or ""
        _sdr = st.get("review_sev_detail") or ""
        if _sdr:
            rev_bas = (rev_bas + "\n【补充表述】" + _sdr) if rev_bas else _sdr
        rev_by  = st.get("review_by") or ""
        # 审核只切过、没改档位时 review_by 是空的（那字段只有真改过才写）。
        # 但 seen.review 里有「谁在哪个时候打开看过」—— 把它补进审核人列，
        # 表格里才看得出这一条确实被人审过，不是漏了。
        _seen_rev = (st.get("seen") or {}).get("review") or {}
        if not rev_by and _seen_rev.get("who"):
            rev_by = _seen_rev.get("who") + "（已审，无改动）"
        fin_cat = st.get("final_cat") or ""
        fin_sev = st.get("final_sev") or ""
        fin_bas = st.get("final_basis") or ""
        fin_by  = st.get("final_by") or ""
        _sdf = st.get("final_sev_detail") or ""
        if _sdf:
            fin_bas = (fin_bas + "\n【补充表述】" + _sdf) if fin_bas else _sdf
        # 审核这一档有没有真正动过：档位/补充标签/依据任一不同
        rev_chg = bool(rev_cat) and (rev_cat != scr_cat
                                     or rev_sev != scr_sev
                                     or rev_bas != scr_bas)
        rev_delta = "改档 %s→%s" % (scr_cat or "-", rev_cat) if (rev_cat and rev_cat != scr_cat) else ""
        if rev_cat and rev_cat == scr_cat and rev_bas != scr_bas:
            rev_delta = "档位同，依据改了"
        if rev_cat and rev_cat == scr_cat and rev_sev != scr_sev:
            rev_delta = "档位同，补充标签改了"
        # 没改档但有审核记录 = 审过且同意。空白格会让人以为审核这步压根没做。
        if not rev_delta and (_seen_rev.get("who") or rev_cat):
            rev_delta = "无差异"
        # 最终确认：只有动过才有值，同一个档位也要看依据
        fin_note = ""
        if fin_cat:
            if rev_cat and fin_cat == rev_cat and fin_bas == rev_bas:
                fin_note = "采纳审核"
            elif fin_cat == scr_cat:
                fin_note = "维持初筛"
            else:
                fin_note = "另定"
        if _one:
            # 两版都留着：模型起草的那版 + 人定稿的这版。
            #
            # 「定稿」这几列只在人真的动过之后才有值 —— 判据是 final_by 有没有名字。
            # 模型初筛时 write_stage(stage="final") 会把模型的值同时写进 final_*，
            # 但那是模型写的，不是人定的，落到「定稿档位」里就成了「没人定却有定稿」。
            m_cat = st.get("init_cat") or scr_cat or ""
            m_bas = st.get("init_basis") or scr_bas or ""
            _touched = bool(fin_by)          # 人改过才有名字
            f_cat = (fin_cat or "") if _touched else ""
            f_sev = (fin_sev or "") if _touched else ""
            f_bas = (fin_bas or "") if _touched else ""
            f_by = fin_by or ""
            vals = [idx, top_pkg_of(it), it["proj"],
                    it["name"],
                    it.get("mb", ""), it.get("dur", ""), it.get("iv", ""),
                    "",                       # 8 网格预览（嵌图）
                    "",                       # 9 打开网格图（下面填地址）
                    m_cat, m_bas,
                    f_cat, f_sev, f_bas, f_by,
                    "", "", fmt_marks(fr)]
        else:
            vals = [idx, top_pkg_of(it), it["proj"],
                    it["name"],
                    it.get("mb", ""), it.get("dur", ""), it.get("iv", ""),
                    "",                       # 8 网格预览
                    "",                       # 9 打开网格图
                    scr_cat, scr_sev, scr_bas, scr_by,
                    rev_cat, rev_sev, rev_bas, rev_by, rev_delta,
                    fin_cat, fin_sev, fin_bas, fin_by, fin_note,
                    "", "", fmt_marks(fr)]
        for j, v in enumerate(vals, 1):
            c = ws.cell(row=row, column=j, value=v); c.border = bd
            _ctr = (1, 6, 7, 8, 9, 10, 12, 13, 15) if _one else (1, 6, 7, 8, 9, 10, 11, 13, 14, 15, 17, 19, 20, 22)
            _wrap = (2, 3, 4, 5, 11, 14) if _one else (2, 3, 4, 5, 12, 16, 18, 21, 23, 26)
            c.alignment = Alignment(vertical="center",
                                    horizontal="center" if j in _ctr else "left",
                                    wrap_text=(j in _wrap))
        if _one:
            for _col, _cat in ((9, m_cat), (11, f_cat)):
                if _cat:
                    ws.cell(row=row, column=_col).fill = PatternFill("solid",
                            fgColor=fill.get(_cat, "FFFFFF"))
        else:
            for _col, _cat in ((9, scr_cat), (13, rev_cat), (18, fin_cat)):
                if _cat:
                    ws.cell(row=row, column=_col).fill = PatternFill("solid",
                            fgColor=fill.get(_cat, "FFFFFF"))
        ws.row_dimensions[row].height = 92
        if it["type"] == "视频":
            pth = make_grid(it)
            if pth and os.path.exists(pth):
                # 嵌的是 600 宽的缩略图，不是全帧原图 ——
                # 全帧网格三千多像素宽，缩到 170 宽只剩一条线，什么都看不清。
                tp = pth[:-4] + "_thumb.jpg"
                ip = tp if os.path.exists(tp) else pth
                try:
                    img = XLImage(ip)
                    _w0, _h0 = img.width, img.height
                    img.width = 170
                    img.height = max(40, int(170 * _h0 / float(_w0))) if _w0 else 86
                    ws.add_image(img, "H%d" % row)
                except Exception:
                    pass
                # 网格预览列：点开看大图
                # hyperlink 的 Target 在 OOXML 里是 URI，反斜杠非法 —— WPS 按规范解析会认不出来。
                # 正斜杠符合规范，os.startfile 也照样能开。
                _grid_url = pth.replace("\\", "/")
                # 这一列只嵌图，不挂链接：一挂链接 openpyxl 会把地址写进值里，
                # 格子里就变成一串路径而不是一张缩略图。
                nc = ws.cell(row=row, column=8)  # 网格预览
                nc.value = ""
                # 文件列：点一下也开网格图 —— 文件名那格本来只有文字，
                # 复核时想看画面得先跑去找网格预览列，多一次眼睛移动
                # 文件列要「点格子任何地方都出图」—— WPS 的超链接只响应文字区域，
                # 只有一串文件名时点空白没反应。所以这一格的值直接放地址，
                # 文字铺满整格，眼睛落哪儿都点在链接上。
                # 文件名挪到「文件名」列，不丢信息。
                fc0 = ws.cell(row=row, column=9)  # 打开网格图
                fc0.value = _grid_url
                fc0.hyperlink = _grid_url
                fc0.font = Font(color="0A66C2", underline="single", sz=9)
        _copen = 16 if _one else 24
        _cdir = 17 if _one else 25
        fc = ws.cell(row=row, column=_copen, value="▶ 播放")
        fc.hyperlink = it["path"].replace("\\", "/")
        fc.font = Font(color="0563C1", underline="single")
        dc = ws.cell(row=row, column=_cdir, value="📁 目录")
        dc.hyperlink = os.path.dirname(it["path"]).replace("\\", "/")
        dc.font = Font(color="0563C1", underline="single")
        row += 1
    wb.save(out)
    return out

def fmt_marks(fr):
    from collections import defaultdict
    groups = defaultdict(list)
    for k, v in (fr or {}).items():
        try: groups[v].append(int(k))
        except Exception: pass
    parts = []
    for c in CFG["taxonomy"]["categories"]:
        cat = c["key"]
        nums = sorted(groups.get(cat, []))
        if not nums: continue
        segs, start, prev = [], nums[0], nums[0]
        for n in nums[1:]:
            if n == prev + 1:
                prev = n
            else:
                segs.append("%d-%d" % (start, prev) if start != prev else str(start))
                start = prev = n
        segs.append("%d-%d" % (start, prev) if start != prev else str(start))
        parts.append(cat + ":" + "、".join(segs))
    return "；".join(parts)

# ── HTTP ──
PAGE_F = os.path.join(RES_DIR, "workbench.html")
CONSOLE_F = os.path.join(RES_DIR, "console.html")

def _work_row(n, it, want_cover=True, want_grid=True):
    """把一条 ITEM 转成梳理面板的一行（/api/workitems、/api/workdelta 共用）。

    want_cover / want_grid=False 时不生成对应图片；文件已存在则直接给 URL。
    返回 (row, meta_dirty)。
    """
    rel = it.get("rel", "")
    p_ = it.get("path", "") or ""
    folder = os.path.dirname(p_) if p_ else ""
    meta_dirty = False
    # 老数据没有分辨率（w/h）：只在要生成封面时懒补一次并写回 items.json
    if want_cover and not it.get("w") and p_ and os.path.isfile(p_):
        try:
            _dd, _ww, _hh = probe_meta(p_)
            if _ww:
                it["w"], it["h"] = _ww, _hh
                if not it.get("dur"):
                    it["dur"] = round(_dd)
                meta_dirty = True
        except Exception:
            pass
    _key = rel_key(it)
    grid_url = ""
    full_url = ""
    _cv = ""
    g_ = None
    if not want_cover and not want_grid:
        # 「只有名字」的行：不碰磁盘。11688 条逐条 exists 在 USB 机械盘上要 5 秒；
        # 图 URL 留空，之后由前端 coverTick / gridTick 走 /api/workart 补。
        pass
    else:
        if want_cover:
            try:
                _cv = make_cover(it)
            except Exception:
                _cv = ""
        else:
            _p = os.path.join(task_cover_dir(), _key + ".jpg")
            if os.path.exists(_p) and os.path.getsize(_p) > 512:
                _cv = _p
        if _cv:
            grid_url = "/raw?p=" + urllib.parse.quote(_cv)
        if want_grid:
            try:
                g_ = make_grid(it)
            except Exception:
                g_ = None
        else:
            _gp = os.path.join(task_grid_dir(), _key + ".jpg")
            g_ = _gp if os.path.exists(_gp) else None
        if g_:
            full_url = "/raw?p=" + urllib.parse.quote(g_)
        # 连帧都没有（还没抽帧）才退回网格缩略图
        if not grid_url:
            tp = (g_ or "")[:-4] + "_thumb.jpg"
            if tp and os.path.exists(tp):
                grid_url = "/raw?p=" + urllib.parse.quote(tp)
            elif full_url:
                grid_url = full_url
    st = STATE.get(rel) or STATE.get(str(it.get("id") or n)) or {}
    row = {
        "i": it.get("id") or n,
        "rel": rel,
        "proj": it.get("proj", ""),
        "name": it.get("name", ""),
        "type": it.get("type", ""),
        "mb": it.get("mb", 0),
        "dur": it.get("dur") or 0,
        "w": it.get("w") or 0,
        "h": it.get("h") or 0,
        "img": grid_url,
        "grid": full_url,
        "orig": p_,
        "folder": folder,
        "top_pkg": top_pkg_of(it),
        "cat": st.get("cat") or "待定",
        "tags": st.get("tags") or [],
        "summary": st.get("summary") or "",
        "init_cat": st.get("init_cat") or st.get("cat") or "",
        "init_sev": st.get("init_sev", st.get("sev", "")),
        "init_basis": st.get("init_basis", st.get("basis", "")),
        "sev": st.get("sev") or "",
        "basis": st.get("basis") or "",
        "sev_detail": st.get("sev_detail") or "",
        "stage": stage_of(st),
        "scr_cat": st.get("screen_cat") or st.get("init_cat") or "",
        "scr_sev": st.get("screen_sev") or st.get("init_sev") or "",
        "scr_basis": st.get("screen_basis") or st.get("init_basis") or "",
        "scr_sev_detail": st.get("screen_sev_detail") or "",
        "scr_by": st.get("screen_by") or "",
        "rev_cat": st.get("review_cat") or "",
        "rev_sev": st.get("review_sev") or "",
        "rev_basis": st.get("review_basis") or "",
        "rev_sev_detail": st.get("review_sev_detail") or "",
        "rev_by": st.get("review_by") or "",
        "fin_cat": st.get("final_cat") or "",
        "fin_sev": st.get("final_sev") or "",
        "fin_basis": st.get("final_basis") or "",
        "fin_sev_detail": st.get("final_sev_detail") or "",
        "fin_by": st.get("final_by") or "",
        "fin_ok": st.get("final_ok") or [],
        "model_first": task_model_first(),
        "seen": st.get("seen") or {},
        "scr_by_name": st.get("screen_by") or "",
        "rev_by_name": st.get("review_by") or "",
        "fin_by_name": st.get("final_by") or "",
        "diff": bool(st.get("review_cat")) and (
            (st.get("screen_cat") or st.get("init_cat") or "") != st.get("review_cat")
            or (st.get("screen_basis") or st.get("init_basis") or "") != (st.get("review_basis") or "")
            or (st.get("screen_sev") or st.get("init_sev") or "") != (st.get("review_sev") or "")),
    }
    return row, meta_dirty


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, str): body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try: self.wfile.write(body)
        except Exception: pass
    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path in ("/api/workitems", "/api/workcounts", "/api/frames", "/api/grid", "/raw"):
            _touch_ui_io()
        q = urllib.parse.parse_qs(u.query)
        if u.path in ("/", "/index.html"):
            # 根路径：任务管理控制台
            f = CONSOLE_F if os.path.exists(CONSOLE_F) else PAGE_F
            if os.path.exists(f):
                _html = open(f, encoding="utf-8").read()
                # 版本号占位统一在服务端替换，页面拿到第一份字节就是对的
                _html = _html.replace("v@@VER@@", "v" + VERSION)
                return self._send(200, _html, "text/html; charset=utf-8")
            return self._send(404, "missing page", "text/plain")
        if u.path == "/favicon.ico":
            # 空 ico，避免控制台报 404
            ico = b"\x00\x00\x01\x00\x00\x00"
            try:
                self.send_response(200)
                self.send_header("Content-Type", "image/x-icon")
                self.send_header("Content-Length", str(len(ico)))
                self.end_headers()
                self.wfile.write(ico)
            except Exception:
                pass
            return
        if u.path in ("/work", "/work.html"):
            # 梳理面板：看素材、打标记、判定
            if os.path.exists(PAGE_F):
                _pg = open(PAGE_F, encoding="utf-8").read()
                _pg = _pg.replace("v@@VER@@", "v" + VERSION)
                return self._send(200, _pg, "text/html; charset=utf-8")
            return self._send(404, "missing page", "text/plain")
        if u.path == "/api/config":
            return self._json({k: v for k, v in CFG.items() if k != "model"} |
                              {"model": {kk: ("" if kk == "api_key" and vv else vv)
                                         for kk, vv in CFG["model"].items()}})
        if u.path == "/api/items":
            return self._json(ITEMS)
        if u.path == "/api/state":
            return self._json(STATE)
        if u.path == "/api/tree":
            base = q.get("path", [""])[0]
            if not base:
                # 空 path 返回所有盘符
                out = []
                for L in "CDEFGHIJKLMNOPQRSTUVWXYZ":
                    d = L + ":\\"
                    if os.path.exists(d):
                        out.append({"name": L + ":", "path": d, "n": 0, "drive": True})
                return self._json(out)
            if not os.path.isdir(base):
                return self._json([])
            # 只认同源请求。目录选择器本来就跑在 127.0.0.1:本端口上，
            # 别的网站跨站拉这个接口拿不到数据。
            if not _same_origin(self.headers):
                return self._json({"ok": False, "msg": "跨站请求被拒绝"})
            # 目录选择器要能一路点进去挑目录，所以不能限制成「只列扫描根」——
            # 那样 C:\Users 这种还没加进来的路径永远是空列表，看起来就是展不开。
            # 这里只返回目录名和子项计数，不读任何文件内容。
            # 服务只绑 127.0.0.1，本机之外的请求进不来。
            _path_ok = os.path.isdir(base) and len(os.path.abspath(base)) >= 3
            out = []
            try:
                for name in sorted(os.listdir(base)):
                    fp = os.path.join(base, name)
                    if not os.path.isdir(fp) or name.startswith("."):
                        continue
                    try:
                        sub = sum(1 for x in os.scandir(fp) if x.is_dir())
                        fil = sum(1 for x in os.scandir(fp) if x.is_file())
                    except Exception:
                        sub = fil = 0
                    out.append({"name": name, "path": fp, "n": sub + fil,
                                "dirs": sub, "files": fil})
            except Exception:
                pass
            return self._json(out)
        if u.path == "/api/whoami":
            # 诊断：当前任务、目录、条目数
            return self._json({
                "task": CURRENT["name"],
                "scan_dirs": CFG.get("scan_dirs", []),
                "mode": CFG.get("mode", ""),
                "items": len(ITEMS),
                "roots": sorted({x.get("root","") for x in ITEMS}) if ITEMS else [],
            })
        if u.path == "/api/workitems":
            # 梳理面板要的格式：一条一个项目，带网格图、目录、判定。
            # 分页：?limit=20&offset=0 → {"total": N, "rows": [...]}；不带 limit 仍返回完整数组（兼容旧调用）。
            # 只给这一页生成封面/网格图，不再一口气把上万条全算一遍。
            # 人工任务（没走模型初筛）允许边抽边看：抽帧正在跑时，
            # 只返回已经抽好帧的条目（_sig.txt = 抽帧完成标记），图集照常返回；
            # 没在跑（done / 暂停后重启 / 终止）恢复返回全部条目（含抽帧失败的）。
            _exst = (STAGE_STATE.get("extract") or {}).get("status") or "idle"
            _partial = ((not task_model_first()) and bool(EXTRACT_STATE.get("running"))
                        and _exst not in ("done", "skipped"))
            try:
                _lim = int(q.get("limit", ["0"])[0] or 0)
            except Exception:
                _lim = 0
            try:
                _off = int(q.get("offset", ["0"])[0] or 0)
            except Exception:
                _off = 0
            if _off < 0:
                _off = 0
            _want_cover = q.get("cover", ["1"])[0] != "0"
            _want_grid = q.get("grid", ["1"])[0] != "0"
            _ready = []
            for n, it in enumerate(ITEMS, start=1):
                if _partial and it.get("type") == "视频":
                    try:
                        _fd0 = os.path.join(task_frames_dir(), rel_key(it))
                        if not os.path.isdir(_fd0) or not os.path.exists(os.path.join(_fd0, "_sig.txt")):
                            continue
                    except Exception:
                        continue
                _ready.append((n, it))
            _total = len(_ready)
            if _lim > 0:
                _page = _ready[_off:_off + _lim]
            elif _off:
                _page = _ready[_off:]
            else:
                _page = _ready
            out = []
            _meta_dirty = False
            for n, it in _page:
                _row, _md = _work_row(n, it, _want_cover, _want_grid)
                out.append(_row)
                if _md:
                    _meta_dirty = True
            if _meta_dirty:
                try:
                    save_json(task_path(CURRENT["name"], "items.json"), ITEMS)
                except Exception:
                    pass
            if _lim > 0 or _off:
                return self._json({"total": _total, "offset": _off, "limit": _lim, "rows": out})
            return self._json(out)
        if u.path == "/api/workcounts":
            # 轻量计数：页头「已载入 / 待载入 / 抽帧中」，不生成封面/网格
            _exst = (STAGE_STATE.get("extract") or {}).get("status") or "idle"
            _partial = ((not task_model_first()) and bool(EXTRACT_STATE.get("running"))
                        and _exst not in ("done", "skipped"))
            _ready = 0
            for it in ITEMS:
                if _partial and it.get("type") == "视频":
                    try:
                        _fd0 = os.path.join(task_frames_dir(), rel_key(it))
                        if not os.path.isdir(_fd0) or not os.path.exists(os.path.join(_fd0, "_sig.txt")):
                            continue
                    except Exception:
                        continue
                _ready += 1
            return self._json({
                "total": _ready,
                "all": len(ITEMS),
                "extract_running": bool(EXTRACT_STATE.get("running")),
                "extract_done": int(EXTRACT_STATE.get("done") or 0),
                "extract_total": int(EXTRACT_STATE.get("total") or 0),
                "ready_seq": len(READY_LOG),
            })
        if u.path == "/api/workart":
            # 按 rel 批量生成/取缩略图(cover)与网格图(grid)：前端按滚动位置补缩略图、
            # 选中附近 ±5 预加载网格图用。一批最多 20 个。
            try:
                _rels = json.loads(q.get("rels", ["[]"])[0])
            except Exception:
                _rels = []
            if not isinstance(_rels, list):
                _rels = []
            _wcov = q.get("cover", ["1"])[0] != "0"
            _wgrd = q.get("grid", ["1"])[0] != "0"
            _byrel = {it.get("rel"): it for it in ITEMS}
            _art = {}
            for _r in _rels[:20]:
                _it = _byrel.get(_r)
                if _it is None:
                    continue
                _img = _grd = ""
                if _wcov:
                    try:
                        _vv = make_cover(_it)
                    except Exception:
                        _vv = ""
                    if _vv:
                        _img = "/raw?p=" + urllib.parse.quote(_vv)
                if _wgrd:
                    try:
                        _gg = make_grid(_it)
                    except Exception:
                        _gg = None
                    if _gg:
                        _grd = "/raw?p=" + urllib.parse.quote(_gg)
                _art[_r] = {"img": _img, "grid": _grd}
            return self._json({"art": _art})
        if u.path == "/api/workdelta":
            # 抽帧进行中：只取「自 since 序号以来新抽好的条目」轻量行（不生成封面/网格）。
            try:
                _since = int(q.get("since", ["0"])[0] or 0)
            except Exception:
                _since = 0
            if _since < 0:
                _since = 0
            _rels = []
            _seen = set()
            for _r in READY_LOG[_since:]:
                if _r not in _seen:
                    _seen.add(_r)
                    _rels.append(_r)
            _seq = len(READY_LOG)
            _more = len(_rels) > 200
            _rels = _rels[:200]
            if _more:
                _seq = _since + 200
            _pos = {}
            for _n, _it in enumerate(ITEMS, start=1):
                _pos[_it.get("rel")] = (_n, _it)
            _rows = []
            for _r in _rels:
                _pair = _pos.get(_r)
                if not _pair:
                    continue
                _row, _md = _work_row(_pair[0], _pair[1], False, False)
                _rows.append(_row)
            return self._json({"seq": _seq, "rows": _rows})
        if u.path == "/api/extract_zero":
            # 0 帧条目清单：名字 + 原因 + 路径（前端弹清单，点「目录」定位文件）
            _tn = q.get("task", [""])[0] or CURRENT.get("name") or ""
            _items = []
            try:
                _sn = safe_task_name(_tn)
                if _sn:
                    _items = load_json(os.path.join(TASKS, _sn, "items.json"), []) or []
            except Exception:
                _items = []
            _out = []
            for it in _items:
                if it.get("type") != "视频":
                    continue
                try:
                    _d = os.path.join(task_frames_dir(), rel_key(it))
                    _n = len([x for x in os.listdir(_d) if x.lower().endswith(".jpg")]) if os.path.isdir(_d) else 0
                except Exception:
                    _n = 0
                if _n == 0:
                    _p = it.get("path") or ""
                    _out.append({"rel": it.get("rel"), "name": it.get("name"), "path": _p,
                                 "folder": os.path.dirname(_p), "reason": _fail_reason(_p)})
            return self._json({"items": _out})
        if u.path == "/api/pkgs":
            # 按顶层父包分组统计。两种口径：
            #   包数   顶层父包有几个
            #   内容物 每个包里多少个文件
            from collections import defaultdict
            groups = defaultdict(list)
            for it in ITEMS:
                key = top_pkg_of(it) or "(无父包)"
                groups[key].append(it)
            out = []
            for k, v in sorted(groups.items()):
                cats = {}
                for x in v:
                    st = STATE.get(x.get("rel")) or STATE.get(str(x.get("id") or "")) or {}
                    c = st.get("cat")
                    if c:
                        cats[c] = cats.get(c, 0) + 1
                out.append({
                    "pkg": k,
                    "count": len(v),
                    "mb": round(sum(x.get("mb") or 0 for x in v), 1),
                    "types": {
                        "视频": sum(1 for x in v if x.get("type") == "视频"),
                        "图集": sum(1 for x in v if x.get("type") == "图集"),
                    },
                    "cats": cats,
                    "files": [x.get("name") for x in v][:50],
                })
            # 按任务配置的口径出结论
            BAD = ("淫秽", "色情")

            # 口径一：货物 —— 含淫秽/色情的顶层包算 N 个，包外零散视频单独加
            bad_pkgs = [g for g in out
                        if g["pkg"] != "(无父包)" and any(k in BAD for k in g["cats"])]
            loose = next((g for g in out if g["pkg"] == "(无父包)"), None)
            loose_bad = 0
            if loose:
                loose_bad = sum(v for k, v in loose["cats"].items() if k in BAD)

            # 口径二：内容物 —— 直接数判定为淫秽/色情的条目
            bad_items = sum(1 for it in ITEMS
                            if (STATE.get(it.get("rel")) or
                                STATE.get(str(it.get("id") or "")) or {}
                                ).get("cat") in BAD)

            return self._json({
                "total_pkgs": len(out),
                "total_items": len(ITEMS),
                "cargo": {
                    "bad_pkgs": len(bad_pkgs),
                    "bad_loose": loose_bad,
                    "total": len(bad_pkgs) + loose_bad,
                    "detail": [{"pkg": g["pkg"], "count": g["count"],
                                "cats": g["cats"]} for g in bad_pkgs],
                },
                "content": {
                    "bad_items": bad_items,
                    "total": len(ITEMS),
                },
                "groups": out,
            })
        if u.path == "/api/selfcheck":
            keys = {rel_key(it) for it in ITEMS}
            # 个人版：帧和网格在根目录下全局共享（帧索引/<key>、网格图/<key>.jpg）
            _fb = FRAMES
            _gb = GRID
            fdirs = ({d for d in os.listdir(_fb)
                      if os.path.isdir(os.path.join(_fb, d))}
                     if _fb and os.path.isdir(_fb) else set())
            gf = ({f[:-4] for f in os.listdir(_gb) if f.endswith(".jpg")}
                  if _gb and os.path.isdir(_gb) else set())
            no_path = [it["name"] for it in ITEMS
                       if not (it.get("path") and os.path.exists(it["path"]))]
            no_dur = [it["name"] for it in ITEMS if not it.get("dur")]
            no_frame = sorted(keys - fdirs)
            no_grid = sorted(keys - gf)
            rels = {it["rel"] for it in ITEMS}
            bad_key = [k for k in STATE if k not in rels]
            changed = sum(1 for v in STATE.values()
                          if v.get("init_cat") and (
                              v.get("init_cat") != v.get("cat") or
                              (v.get("init_basis") or "") != (v.get("basis") or "") or
                              (v.get("init_sev") or "") != (v.get("sev") or "")))
            return self._json({
                "items": len(ITEMS),
                "state": len(STATE),
                "changed": changed,
                "path_ok": len(ITEMS) - len(no_path),
                "path_missing": no_path,
                "dur_missing": no_dur,
                "frames_dirs": len(fdirs),
                "frames_missing": [k for k in no_frame],
                "grid_files": len(gf),
                "grid_missing": [k for k in no_grid],
                "state_bad_keys": bad_key,
                "ok": not (no_path or no_frame or no_grid or bad_key),
            })
        if u.path == "/api/rerun":
            # 队列模式，带逆序保护：
            #   点 2 时 1 还在跑        → 2 排队，1 完自动接上
            #   点 2 时 1 已完成、3 在跑 → 顺序反了，中断 3，从 1 重跑 1→2→3
            what = q.get("what", [""])[0]
            # 前端用 frame 表示抽帧，内部叫 extract。两个都得认，
            # 否则「重抽帧」按钮永远报「what 只能是 scan/frame/screen」。
            if what not in ("scan", "frame", "extract", "screen"):
                return self._json({"ok": False, "err": "what 只能是 scan/frame/screen"})
            k = {"frame": "extract"}.get(what, what)
            idx = STAGE_ORDER.index(k)

            # 当前正在跑的是第几步
            cur_idx = None
            running = {"scan": SCAN_STATE.get("running"),
                       "extract": EXTRACT_STATE.get("running"),
                       "screen": MODEL_STATE.get("running")}
            for i, name in enumerate(STAGE_ORDER):
                if running.get(name):
                    cur_idx = i
                    break

            # 点自己（同一阶段正在跑）不算逆序，只提示一句
            if cur_idx is not None and idx == cur_idx:
                return self._json({"ok": False, "busy": True,
                                   "err": "%s 正在跑，等它跑完" % STAGE_ORDER[idx]})
            if cur_idx is not None and idx < cur_idx:
                # 逆序或点自己：中断全部，从第 1 步重来
                for name in STAGE_ORDER:
                    STAGE_STOP[name] = True
                    STAGE_PAUSE[name] = False
                with QUEUE_LOCK:
                    STAGE_QUEUE.clear()
                # 等停稳再排
                def _restart():
                    for _ in range(240):
                        if not (SCAN_STATE.get("running") or
                                EXTRACT_STATE.get("running") or
                                MODEL_STATE.get("running")):
                            break
                        time.sleep(0.5)
                    for name in STAGE_ORDER:
                        STAGE_STOP[name] = False
                        STAGE_STATE[name].update(status="idle", done=0, total=0, cur="")
                    save_stage_state()
                    queue_stages(STAGE_ORDER[:])
                threading.Thread(target=_restart, daemon=True).start()
                _log("顺序反了：中断 %s，从第 1 步重跑" % (STAGE_ORDER[cur_idx],))
                return self._json({"ok": True, "restart": True,
                                   "queued": STAGE_ORDER[:],
                                   "reason": "顺序反了，从头来"})

            # 正序：排队。
            # 没启用模型初筛的任务不该把 screen 排进去 —— 排了也是空跑一趟，
            # 进度面板上还会多出一行「③ 模型初筛」。
            stages = list(STAGE_ORDER[idx:])
            if not task_model_first() and "screen" in stages:
                stages.remove("screen")
            queue_stages(stages)
            _log("重跑入队 %s → %s" % (what, stages))
            return self._json({"ok": True, "what": what, "queued": stages})

        if u.path == "/api/stagestatus":
            try:
                def _plain(d):
                    out = {}
                    if isinstance(d, dict):
                        for k, v in d.items():
                            if isinstance(v, (str, int, float, bool)) or v is None:
                                out[k] = v
                            elif isinstance(v, dict):
                                out[k] = _plain(v)
                            else:
                                out[k] = str(v)
                    return out
                return self._json({
                    "queue": sorted(list(STAGE_QUEUE)),
                    "stop": _plain(STAGE_STOP),
                    "pause": _plain(STAGE_PAUSE),
                    "state": _plain(STAGE_STATE),
                    "running": {
                        "scan": bool(SCAN_STATE.get("running")),
                        "extract": bool(EXTRACT_STATE.get("running")),
                        "screen": bool(MODEL_STATE.get("running")),
                    },
                })
            except Exception as e:
                _log("stagestatus 出错: %r" % e)
                return self._json({"err": repr(e)})
        if u.path == "/api/version":
            return self._json({"version": VERSION, "build": BUILD})
        if u.path == "/api/datadir":
            _tk = []
            try:
                _tk = [x for x in os.listdir(TASKS) if os.path.isdir(os.path.join(TASKS, x))]
            except Exception:
                pass
            return self._json({"ok": True, "data": DATA, "tasks": len(_tk)})
        if u.path == "/api/datadir/import":
            # 导入数据文件夹：把数据根切到移动硬盘/别的盘上的那个数据文件夹
            # （里面有 tasks/ 或 config.json 才算）。?path= 直接给路径，不给就弹选择框。
            p0 = q.get("path", [""])[0]
            if not p0:
                p0 = pick_dir()
            if not p0:
                return self._json({"ok": False, "cancel": True})
            if not (os.path.isdir(os.path.join(p0, "tasks")) or os.path.isfile(os.path.join(p0, "config.json"))):
                return self._json({"ok": False, "msg": "这个文件夹不是数据文件夹（里面没有 tasks/ 或 config.json）"})
            try:
                use_data_root(p0)
            except Exception as e:
                return self._json({"ok": False, "msg": "切换失败：%s" % e})
            _n = 0
            try:
                _n = len([x for x in os.listdir(TASKS) if os.path.isdir(os.path.join(TASKS, x))])
            except Exception:
                pass
            return self._json({"ok": True, "data": DATA, "tasks": _n})
        if u.path == "/api/tasks":
            return self._json(list_tasks())
        if u.path == "/api/task/create":
            name = q.get("name", [""])[0]
            mode = q.get("mode", ["both"])[0]
            dirs = []
            raw = q.get("dirs", [""])[0]
            if raw:
                try: dirs = json.loads(raw)
                except Exception: dirs = []
            prescan = None
            raw2 = q.get("prescan", [""])[0]
            if raw2:
                try: prescan = json.loads(raw2)
                except Exception: prescan = None
            # 交接模式没启用，就不接受 model_first=true。
            # 前端已经藏了那个选项，这里再挡一道，防止旧任务包/手改 URL 带进来。
            if prescan and prescan.get("model_first"):
                if not ((CFG.get("handoff") or {}).get("enabled")):
                    prescan = dict(prescan)
                    prescan["model_first"] = False
                    _log("task/create：交接模式未启用，model_first 强制为 false")
            n = create_task(name, mode, dirs, prescan)

            if not n:

                return self._json({"ok": False, "err": "同名任务已存在且有数据，换个名字或先删掉"})
            load_task(n)
            url = "http://127.0.0.1:%d/?task=%s" % (PORT["v"], urllib.parse.quote(n))
            return self._json({"ok": True, "name": n, "url": url})
        if u.path == "/api/task/load":
            n = safe_task_name(q.get("name", [""])[0])
            if not n or not task_dir_safe(n):
                return self._json({"ok": False, "msg": "任务名不合法"})
            if n == CURRENT.get("name") and (SCAN_STATE.get("running") or
                                              EXTRACT_STATE.get("running") or
                                              MODEL_STATE.get("running")):
                # 同一个任务、有阶段正在跑：别从磁盘重读 ITEMS 覆盖内存。
                # 抽帧线程探出来的 dur/iv/w/h 都在内存里，磁盘还是扫描时的旧版本；
                # 一重读（比如抽帧中打开梳理页）就会把这些字段冲掉，最后保存时丢。
                return self._json({"ok": True, "items": len(ITEMS), "same": True})
            load_task(n)
            save_task_cfg()
            return self._json({"ok": True, "items": len(ITEMS)})
        if u.path == "/api/task/manifest":
            n = q.get("name", [CURRENT["name"]])[0]
            return self._json(build_manifest(n))
        if u.path == "/api/task/export":
            n = q.get("name", [CURRENT["name"]])[0]
            man = build_manifest(n)
            default = "%s_%s%s" % (n, time.strftime("%Y%m%d"), PACK_EXT)
            # GET 分支没有 body，只能用 query 参数
            out = q.get("out", [""])[0]
            if not out:
                out = pick_save("保存任务包", default)
            if not out:
                return self._json({"ok": False, "cancel": True})
            # 对话框那条路上，中文有可能在某一层被换成 U+FFFD，
            # 存出来就是「?????_20261214.zip」。检测到就保留目录、
            # 用默认名重建，别让用户拿到一个打不开的名字。
            try:
                if "\ufffd" in out:
                    _d, _f = os.path.split(out)
                    _d = _d or os.path.join(os.path.expanduser("~"), "Desktop")
                    out = os.path.join(_d, default)
                    _log("导出文件名含损坏字符，改用默认名：%s" % out)
            except Exception:
                pass
            r = export_task(n, out)
            if r.get("ok"):
                r["msg"] = "已打包到 %s（%d 个文件，%.1f MB）" % (
                    r["path"], r["files"], r["size"] / 1048576.0)
            return self._json(r)
        if u.path == "/api/task/import":
            fp = pick_open("选择任务包")
            if not fp:
                return self._json({"ok": False, "cancel": True})
            r = import_task(fp)
            if r.get("ok"):
                load_task(r["name"])
                r["msg"] = "已导入任务「%s」，%d 个文件" % (r["name"], r["files"])
            return self._json(r)
        if u.path == "/api/task/delete":
            # 个人版：删除卡片 = 只把它从卡片列表里收走。判定结果/清单/帧/导出/素材全不动。
            n = q.get("name", [""])[0]
            if n in PROTECTED_TASKS:
                return self._json({"ok": False,
                                   "err": "内置任务不能删除，可以清空它的数据后重扫"})
            if not n:
                return self._json({"ok": False, "msg": "没指定任务名"})
            if not task_dir_safe(n):
                return self._json({"ok": False, "msg": "任务名不合法"})
            d = os.path.join(TASKS, n)
            if not os.path.isdir(d):
                return self._json({"ok": False, "msg": "任务不存在"})
            # 正在跑这张卡（抽帧到一半也算）→ 先停：置 STAGE_STOP、杀 ffmpeg、等线程收手
            try:
                if CURRENT.get("name") == n:
                    for k in ("scan", "extract", "screen"):
                        STAGE_STOP[k] = True
                        STAGE_PAUSE[k] = False
                    _kill_ff_procs()
                    t0 = time.time()
                    while time.time() - t0 < 20:
                        if not (SCAN_STATE.get("running") or EXTRACT_STATE.get("running") or MODEL_STATE.get("running")):
                            break
                        time.sleep(0.2)
                    try:
                        save_json(os.path.join(d, "items.json"), ITEMS)
                        save_json(os.path.join(d, "state.json"), STATE)
                    except Exception:
                        pass
                    for k in ("scan", "extract", "screen"):
                        STAGE_STOP[k] = False
            except Exception as e:
                _log("删卡片前停任务出错: %s" % e)
            try:
                arc = os.path.join(DATA, "归档任务")
                os.makedirs(arc, exist_ok=True)
                dest = os.path.join(arc, n)
                if os.path.exists(dest):
                    dest = os.path.join(arc, "%s_%s" % (n, time.strftime("%Y%m%d_%H%M%S")))
                shutil.move(d, dest)
                _log("删除卡片 %s → 移到 %s（数据都保留）" % (n, dest))
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)})
            if CURRENT["name"] == n:
                rest = [x for x in sorted(os.listdir(TASKS))
                        if os.path.isdir(os.path.join(TASKS, x))]
                if rest:
                    load_task(rest[0])
                else:
                    CURRENT["name"] = ""
                    ITEMS.clear()
                    STATE.clear()
            return self._json({"ok": True, "archived": dest})
        if u.path == "/api/pickdir":
            p = pick_dir()
            if p:
                CFG["scan_dir"] = p; save_json(CONFIG_F, CFG)
            return self._json({"ok": bool(p), "dir": p})
        if u.path == "/api/drives":
            out = []
            for L in "CDEFGHIJKLMNOPQRSTUVWXYZ":
                d = L + ":\\"
                if os.path.exists(d):
                    try:
                        total = os.statvfs(d) if hasattr(os, "statvfs") else None
                    except Exception:
                        total = None
                    out.append(d)
            return self._json(out)
        if u.path == "/api/scan":
            d = q.get("dir", [""])[0]
            dirs = q.get("dirs", [""])[0]
            roots = []
            if dirs:
                try: roots = [x for x in json.loads(dirs) if os.path.isdir(x)]
                except Exception: roots = []
            elif d and os.path.isdir(d):
                roots = [d]
            if not roots:
                return self._json({"ok": False, "err": "未指定有效目录"})
            # 个人版：数据根随素材盘走（C: → 桌面\视频整理数据；D: → D:\视频整理数据）。
            # 新建任务是先建空任务再选目录 → 这里切根时把刚建的任务目录一起搬过去。
            try:
                _want = data_root_for_dirs(roots)
                if _want and os.path.normcase(os.path.abspath(_want)) != os.path.normcase(os.path.abspath(DATA)):
                    _nm = CURRENT.get("name") or ""
                    _old_tasks = TASKS
                    use_data_root(_want)
                    if _nm:
                        _src = os.path.join(_old_tasks, _nm)
                        _dst = os.path.join(TASKS, _nm)
                        if os.path.isdir(_src) and not os.path.isdir(_dst):
                            try:
                                shutil.copytree(_src, _dst)
                            except Exception as _e2:
                                _log("搬任务目录失败: %s" % _e2)
                        if os.path.isdir(_dst):
                            load_task(_nm)
            except Exception as _e:
                _log("按素材盘切数据根失败: %s" % _e)
            # mode 也认参数，避免沿用上一个任务的值
            m = q.get("mode", [""])[0]
            if m in ("both", "video", "image"):
                CFG["mode"] = m
            CFG["scan_dir"] = roots[0]
            CFG["scan_dirs"] = roots
            # 全局和任务级都落盘，保证刷新后一致
            save_json(CONFIG_F, CFG)
            save_task_cfg()
            _log("扫描 roots=%s mode=%s -> 任务 %s" % (roots, CFG.get("mode"), CURRENT["name"]))
            threading.Thread(target=_scan_thread, args=(roots,), daemon=True).start()
            return self._json({"ok": True, "roots": roots,
                               "mode": CFG.get("mode"),
                               "task": CURRENT["name"]})
        if u.path == "/api/scanstatus":
            return self._json(SCAN_STATE)
        if u.path == "/api/stage":
            return self._json({
                "pause": STAGE_PAUSE,
                "state": STAGE_STATE,
                "extract": EXTRACT_STATE,
                "screen": MODEL_STATE,
                "offpeak_now": in_offpeak(),
                "schedule": (CFG.get("prescan") or {}).get("schedule", "immediate"),
            })
        if u.path == "/api/stage/abort":
            for k in STAGE_ORDER:
                STAGE_STOP[k] = True
                STAGE_PAUSE[k] = False
            with QUEUE_LOCK:
                STAGE_QUEUE.clear()
            for k in STAGE_STATE:
                if STAGE_STATE[k].get("status") == "running":
                    STAGE_STATE[k]["status"] = "paused"
                    STAGE_STATE[k]["cur"] = "已终止"
            save_stage_state()
            _log("整理已终止")
            return self._json({"ok": True})
        if u.path == "/api/stage/pause":
            name = q.get("name", [""])[0]
            if name not in STAGE_PAUSE:
                return self._json({"ok": False, "err": "未知阶段"})
            STAGE_PAUSE[name] = True
            stage_set(name, status="paused")
            save_stage_state()
            _log("暂停阶段 " + name)
            return self._json({"ok": True, "pause": STAGE_PAUSE})
        if u.path == "/api/stage/resume":
            name = q.get("name", [""])[0]
            if name not in STAGE_PAUSE:
                return self._json({"ok": False, "err": "未知阶段"})
            STAGE_PAUSE[name] = False
            # 之前点过「整理已终止」会留下 STAGE_STOP=True；不清掉的话
            # 重新拉起的 do_extract 一进 one() 就 return，0/183 又被打回暂停。
            STAGE_STOP[name] = False
            stage_set(name, status="running")
            save_stage_state()
            _log("继续阶段 " + name)
            # 线程已经退出的（上次关软件留下的 paused），重新拉起来
            if name == "extract" and not EXTRACT_STATE.get("running"):
                threading.Thread(target=do_extract, name="pipeline", daemon=True).start()
            if name == "screen" and not MODEL_STATE.get("running"):
                threading.Thread(target=do_handoff, name="pipeline", daemon=True).start()
            return self._json({"ok": True, "pause": STAGE_PAUSE})
        if u.path == "/api/model/screen":
            if MODEL_STATE.get("running"):
                return self._json({"ok": False, "err": "初筛正在进行"})
            STAGE_STOP["screen"] = False
            threading.Thread(target=do_handoff, daemon=True).start()
            return self._json({"ok": True})
        if u.path == "/api/model/screenstatus":
            return self._json(MODEL_STATE)
        if u.path == "/api/extract":
            if not EXTRACT_STATE["running"]:
                STAGE_STOP["extract"] = False
                threading.Thread(target=do_extract, daemon=True).start()
            return self._json({"ok": True})
        if u.path == "/api/extractstatus":
            return self._json(EXTRACT_STATE)
        if u.path == "/api/verdict/pending":
            # 取待判条目。harness 侧拿这个列表，自己去读帧图判定。
            try:
                lim = int(q.get("n", ["20"])[0])
            except Exception:
                lim = 20
            want = q.get("only", ["undone"])[0]
            out = []
            for it in ITEMS:
                rel = it.get("rel") or ""
                st = STATE.get(rel) or {}
                if want == "undone" and st.get("by") == "harness":
                    continue
                g = make_grid(it)
                fs, _ = item_frames(it)
                out.append({
                    "rel": rel,
                    "name": it.get("name"),
                    "dur": it.get("dur"),
                    "iv": it.get("iv"),
                    "grid": g,
                    "frames": fs,
                    "frame_count": len(fs),
                    "cat": st.get("cat") or "",
                    "sev": st.get("sev") or "",
                    "basis": st.get("basis") or "",
                    "by": st.get("by") or "",
                })
                if len(out) >= lim:
                    break
            return self._json({"ok": True, "task": CURRENT["name"],
                               "total": len(ITEMS), "items": out})

        if u.path == "/api/verdict/export":
            out = []
            for it in ITEMS:
                rel = it.get("rel") or ""
                st = STATE.get(rel) or {}
                out.append({
                    "rel": rel, "name": it.get("name"),
                    "cat": st.get("cat") or "", "sev": st.get("sev") or "",
                    "basis": st.get("basis") or "", "by": st.get("by") or "",
                    "init_cat": st.get("init_cat") or "",
                })
            return self._json({"ok": True, "task": CURRENT["name"], "rows": out})

        if u.path == "/api/staff/list":
            d = load_staff()
            return self._json({"ok": True,
                               "members": [{"name": m.get("name"),
                                            "made": m.get("made", ""),
                                            "hint": m.get("hint", "")}
                                           for m in d.get("members", [])]})

        if u.path == "/api/stage/diff":
            rels = diff_items()
            return self._json({"ok": True, "rels": rels, "n": len(rels)})

        if u.path == "/api/env/check":
            return self._json(env_probe())

        if u.path == "/api/env/setup":
            return self._json(env_setup())

        if u.path == "/api/handoff/apply":
            # dir 参数只能指到当前任务的 handoff 目录，不许指别处 ——
            # 否则本机任意网页都能诱导服务读用户可访问的任意 JSON。
            # 把 handoff/result.json 导入 state.json。不带参数就用标准案卷目录。
            hd = q.get("dir", [""])[0] or _handoff_dir()
            # 只许指到当前任务的 handoff 目录内。不带参数走标准目录，
            # 带了就必须落在标准目录下面 —— 否则本机任意页面都能让它读别处的 JSON。
            _base = os.path.realpath(_handoff_dir())
            _want = os.path.realpath(hd)
            if _want != _base and not _want.startswith(_base + os.sep):
                return self._json({"ok": False, "err": "handoff 目录只能是当前任务下的 handoff/"})
            rf = os.path.join(_want, "result.json")
            if not os.path.exists(rf):
                return self._json({"ok": False, "err": "没有 result.json: " + rf})
            ok, bad = _apply_handoff_result(rf)
            return self._json({"ok": True, "applied": ok, "rejected": bad})

        if u.path == "/api/handoff":
            # 手动生成交接案卷。?build=1 只整理不跑，?run=1 整理后立刻起 headless。
            build = q.get("build", [""])[0] == "1"
            run = q.get("run", [""])[0] == "1"
            mode = q.get("mode", ["pending"])[0]
            hc = CFG.get("handoff") or {}
            hd, n = _build_handoff(mode=mode,
                                   width=int(hc.get("frame_width") or 1280),
                                   per=int(hc.get("frames_per_item") or 4))
            res = {"ok": True, "dir": hd, "items": n}
            if run:
                if not hc.get("enabled"):
                    CFG.setdefault("handoff", {})["enabled"] = True
                    save_task_cfg()
                queue_stages(["screen"])
                res["queued"] = ["screen"]
            elif build:
                res["built"] = True
            return self._json(res)

        if u.path == "/api/volumes":
            return self._json({"ok": True, "vols": list_volumes(),
                               "remap": REMAP,
                               "need": sorted({it.get("vol") for it in ITEMS if it.get("vol")})})

        if u.path == "/api/reinterval":
            n = 0
            changed = []
            for it in ITEMS:
                dur = it.get("dur") or 0
                old_iv = it.get("iv")
                new_iv = interval_for(dur)
                if old_iv != new_iv:
                    it["iv"] = new_iv
                    n += 1
                    changed.append({"rel": it.get("rel"), "dur": dur,
                                    "old_iv": old_iv, "new_iv": new_iv,
                                    "old_frames": int(dur / old_iv) if old_iv else 0,
                                    "new_frames": int(dur / new_iv) if new_iv else 0})
            if n:
                save_json(task_path(CURRENT["name"], "items.json"), ITEMS)
                _log("reinterval：改了 %d 条的抽帧间隔" % n)
            return self._json({"ok": True, "changed": n, "detail": changed[:50]})

        if u.path == "/api/reprobe":
            # 把 dur<=0 或有帧无时长的条目重新探一遍，写回 items.json。
            # 根因：probe_duration 曾用系统 locale 解码 ffmpeg 的 UTF-8 输出，
            # 遇到非 ASCII 就抛异常被吞成 0.0，六条 2GB 的片子全被当成 0 秒。
            fixed = 0
            bad = []
            for it in ITEMS:
                d0 = it.get("dur") or 0
                if d0 and d0 > 0:
                    continue
                try:
                    d, _vw, _vh = probe_meta(it.get("path") or "")
                except Exception:
                    d, _vw, _vh = 0.0, 0, 0
                if _vw:
                    it["w"], it["h"] = _vw, _vh
                if d and d > 0:
                    it["dur"] = round(d, 1)
                    fixed += 1
                else:
                    bad.append(it.get("name") or "")
            if fixed:
                save_json(os.path.join(task_path(CURRENT["name"], ""), "items.json"), ITEMS)
            return self._json({"ok": True, "fixed": fixed, "still_zero": bad})

        if u.path == "/api/snap":
            # 按需从原视频抽一张高清单帧。
            # 缩略图 200 宽给人浏览，判露点要用这个。
            rel = q.get("rel", [""])[0]
            t   = q.get("t", ["0"])[0]
            w   = q.get("w", ["1280"])[0]
            it = next((x for x in ITEMS if x.get("rel") == rel), None)
            if not it:
                return self._json({"ok": False, "err": "没这个条目"})
            src = it.get("path") or ""
            if not src or not os.path.exists(src):
                return self._json({"ok": False, "err": "源文件不存在"})
            try:
                sec = float(t)
            except Exception:
                sec = 0.0
            try:
                ww = max(320, min(2560, int(w)))
            except Exception:
                ww = 1280
            d = os.path.join(DATA, "snap")
            os.makedirs(d, exist_ok=True)
            key = "%s_%.2f_%d" % (rel_key(it), sec, ww)
            key = re.sub(r'[\\/:*?"<>|]', "_", key)
            out = os.path.join(d, key + ".jpg")
            if not os.path.exists(out):
                try:
                    subprocess.run([FFMPEG, "-y", "-ss", "%.3f" % sec, "-i", src,
                                    "-frames:v", "1", "-update", "1", "-q:v", "2",
                                    "-vf", "scale=%d:-1" % ww, out],
                                   capture_output=True, timeout=120,
                                   stdin=subprocess.DEVNULL)
                except Exception as e:
                    return self._json({"ok": False, "err": str(e)[:120]})
            if not os.path.exists(out):
                return self._json({"ok": False, "err": "抽帧失败，时码可能超出片长"})
            return self._json({"ok": True, "path": out,
                               "url": "/raw?p=" + urllib.parse.quote(out),
                               "t": sec, "w": ww})

        if u.path == "/api/frames":
            # 前端两种传法都认：rel（相对路径）或 i（序号）
            rel = q.get("rel", [""])[0]
            idx = q.get("i", [""])[0]
            it = None
            if rel:
                it = next((x for x in ITEMS if x["rel"] == rel), None)
            if it is None and idx:
                try:
                    n = int(idx)
                    it = next((x for x in ITEMS if x.get("id") == n), None)
                    # 不再用数组下标兜底：下标一旦错位就返回了别的视频的帧，
                    # 前端拿着帧去打标记，等于给 A 视频贴 B 视频的标注。
                except Exception:
                    pass
            if not it: return self._json([])
            fs, _ = item_frames(it)
            iv = it.get("iv") or 5
            out = []
            for k, fp in enumerate(fs):
                sec = k * iv
                out.append({"u": "/raw?p=" + urllib.parse.quote(fp),
                            "t": "%d:%02d" % (sec // 60, sec % 60)})
            return self._json(out)
        if u.path == "/api/grid":
            rel = q.get("rel", [""])[0]
            idx = q.get("i", [""])[0]
            it = next((x for x in ITEMS if x["rel"] == rel), None)
            if not it: return self._send(404, "no item", "text/plain")
            pth = make_grid(it, force=True)
            if not pth: return self._send(404, "no grid", "text/plain")
            return self._json({"ok": True, "u": "/raw?p=" + urllib.parse.quote(pth)})
        if u.path == "/api/export":
            try:
                p = build_xlsx()
                return self._json({"ok": True, "path": p})
            except Exception as e:
                return self._json({"ok": False, "err": str(e)})
        if u.path == "/raw":
            p = q.get("p", [""])[0]
            # 只允许读帧图和网格图。没有这条，本机任何网页都能读任意文件。
            if not path_allowed_to_read(p):
                return self._send(403, "forbidden", "text/plain")
            if not os.path.exists(p):
                return self._send(404, "nf", "text/plain")
            ext = os.path.splitext(p)[1].lower()
            ct = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                  ".webp": "image/webp"}.get(ext, "application/octet-stream")
            try:
                with open(p, "rb") as f:
                    data = f.read()
            except Exception:
                return self._send(500, "err", "text/plain")
            # 帧图和网格图生成后不再变，让浏览器自己缓存。
            # 不加这条，每翻一条就要重新拉 58 张，梳理页缩略图慢就是这个原因。
            try:
                self.send_response(200)
                self.send_header("Content-Type", ct)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "public, max-age=604800, immutable")
                self.end_headers()
                self.wfile.write(data)
            except Exception:
                pass
            return
        if u.path == "/open":
            p = q.get("p", [""])[0]
            try:
                _t_open = float(q.get("t", ["0"])[0] or 0)
            except Exception:
                _t_open = 0.0
            # 只允许打开数据目录内的文件，或当前任务的源文件
            if not path_allowed_to_open(p):
                return self._send(403, "forbidden", "text/plain")
            if q.get("reveal", [""])[0] == "1":
                # 资源管理器打开所在目录并选中该文件。
                # explorer 不认分开传参的 ["explorer", "/select,", p]（进程直接退 1，不开窗）——
                # 必须把 /select,"<路径>" 拼成同一条带引号的命令串传进去。
                try:
                    subprocess.Popen('explorer.exe /select,"%s"' % p, shell=True)
                except Exception:
                    return self._json({"ok": False, "msg": "打不开目录"})
                try:
                    _ft = os.path.basename(os.path.dirname(p.rstrip("\\/"))) or ""
                    for _ in range(10):
                        if _focus_window(_ft):
                            break
                        time.sleep(0.15)
                except Exception:
                    pass
                return self._json({"ok": True})
            if os.path.isfile(p) and os.path.splitext(p)[1].lower() in VIDEO_EXT:
                return self._json(_ext_open(p, _t_open))
            try: os.startfile(p)
            except Exception: subprocess.Popen('explorer.exe /select,"%s"' % p, shell=True)
            try:
                _tgt = os.path.basename(p.rstrip("\\/")) or p
                for _ in range(10):
                    if _focus_window(_tgt):
                        break
                    time.sleep(0.15)
            except Exception:
                pass
            self.send_response(204); self.end_headers(); return
        if u.path == "/video":
            vp = q.get("p", [""])[0]
            if not path_allowed_to_open(vp):
                self._send(403, "forbidden", "text/plain")
                return
            self._serve_video(vp)
            return
        self._send(404, "404", "text/plain")

    def _serve_video(self, fp):
        _fpfs = _fs(fp)
        if not os.path.exists(_fpfs):
            return self._send(404, "nf", "text/plain")
        size = os.path.getsize(_fpfs)
        rng = self.headers.get("Range")
        start, end, partial = 0, size - 1, False
        if size <= 0:
            # 空文件：没有合法范围可给，直接 200 空响应
            self.send_response(200)
            self.send_header("Content-Type", _video_mime(fp))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if rng:
            # 必须是单个 range，整串锚定。多段（0-1,4-5）和带尾巴（0-1junk）都拒。
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", rng.strip())
            if not m:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            _a, _b = m.group(1), m.group(2)
            try:
                if _a == "" and _b == "":
                    raise ValueError
                if _a == "":
                    # bytes=-N 表示最后 N 字节
                    _n = int(_b)
                    if _n <= 0:
                        raise ValueError
                    start = max(0, size - _n)
                    end = size - 1
                else:
                    start = int(_a)
                    end = min(int(_b), size - 1) if _b else size - 1
                if start < 0 or start >= size or end < start:
                    raise ValueError
                partial = True
            except Exception:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        length = end - start + 1
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", _video_mime(fp))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.send_header("Content-Length", str(length))
        self.end_headers()
        try:
            with open(_fpfs, "rb") as f:
                f.seek(start); remain = length
                while remain > 0:
                    ch = f.read(min(262144, remain))
                    if not ch: break
                    self.wfile.write(ch); remain -= len(ch)
        except Exception:
            pass

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        ln = int(self.headers.get("Content-Length", 0))
        try: body = json.loads(self.rfile.read(ln) or b"{}")
        except Exception: body = {}
        if u.path == "/api/staff/create":
            return self._json(staff_create(body.get("name"), body.get("pwd"),
                                           body.get("hint"), body.get("stage_hint", "")))

        if u.path == "/api/staff/verify":
            return self._json(staff_verify(body.get("name"), body.get("pwd")))

        if u.path == "/api/staff/del":
            return self._json(staff_del(body.get("name")))

        if u.path == "/api/remap":
            global REMAP
            try:
                REMAP = remap_paths()
            except Exception as e:
                return self._json({"ok": False, "msg": str(e)})
            return self._json(dict(REMAP, ok=True))

        if u.path == "/api/stage/unlock":
            return self._json(stage_unlock(body.get("who1"), body.get("pwd1"),
                                            body.get("who2"), body.get("pwd2")))

        if u.path == "/api/stage/final_confirm":
            return self._json(final_confirm(body.get("rel"), body.get("who"),
                                            body.get("pwd")))
        if u.path == "/api/task/finalize":
            # 终审定稿。定稿后初筛/审核/终审都不许再写，直到制作者重新解锁。
            by = body.get("by") or []
            if isinstance(by, str):
                by = [by]
            if len(by) < 2:
                return self._json({"ok": False, "msg": "定稿要两个人"})
            CFG["finalized"] = int(time.time())
            CFG["finalized_by"] = by[:2]
            CFG["finalized_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            save_task_cfg()
            _log("任务定稿 %s：%s" % (CURRENT["name"], " + ".join(CFG["finalized_by"])))
            return self._json({"ok": True, "by": CFG["finalized_by"],
                               "at": CFG["finalized_at"]})

        if u.path == "/api/task/unfinalize":
            # 制作者要改初筛/审核，先把定稿撤掉 —— 改完终审得重做。
            who = body.get("who") or ""
            staff = [m.get("name") for m in (load_staff().get("members") or [])]
            for one in (CFG.get("finalized_by") or []):
                if one not in staff:
                    return self._json({"ok": False, "msg": "账号 %s 已经不在了" % one})
            CFG["finalized"] = 0
            CFG["finalized_by"] = []
            CFG["finalized_at"] = ""
            save_task_cfg()
            _log("任务解锁 %s（操作人 %s）" % (CURRENT["name"], who))
            return self._json({"ok": True})

        if u.path == "/api/stage/write":
            rel = body.get("rel") or ""
            stage = body.get("stage") or ""
            who = body.get("who") or ""
            if not rel:
                return self._json({"ok": False, "msg": "缺 rel"})
            if not _rel_known(rel):
                return self._json({"ok": False, "msg": "这条不在当前任务里"})
            if not who:
                if task_model_first():
                    who = "人工"
                else:
                    return self._json({"ok": False, "msg": "先选身份"})
            # 定稿之后三个环节全锁。要改先走 /api/task/unfinalize。
            if CFG.get("finalized"):
                return self._json({"ok": False, "locked": True,
                                   "msg": "任务已定稿，不能再改。要改先解锁"})
            if stage == "review":
                okr, msg = can_review(rel, who)
                if not okr:
                    return self._json({"ok": False, "msg": msg})
            cat = body.get("cat") or ""
            VALID = [c["key"] for c in CFG["taxonomy"]["categories"]]
            if cat and cat not in VALID:
                return self._json({"ok": False, "msg": "档位不对"})
            ok, msg = write_stage(rel, stage, cat, body.get("sev"),
                                  body.get("basis"), who, body.get("source", "human"),
                                  body.get("sev_detail"))
            if not ok:
                return self._json({"ok": False, "msg": msg})
            save_json(task_path(CURRENT["name"], "state.json"), STATE)
            return self._json({"ok": True, "stage": stage_of(STATE.get(rel) or {})})

        if u.path == "/api/verdict/write":
            n = 0
            bad = []
            valid = [c["key"] for c in CFG["taxonomy"]["categories"]]
            for row in (body.get("rows") or []):
                rel = row.get("rel")
                if not rel:
                    continue
                if not _rel_known(rel):
                    bad.append({"rel": rel, "cat": "", "why": "不在当前任务里"})
                    continue
                st = STATE.setdefault(rel, {})
                cat = row.get("cat") or ""
                if cat and cat not in valid:
                    bad.append({"rel": rel, "cat": cat})
                    continue
                if cat:
                    st["cat"] = cat
                if "sev" in row:
                    st["sev"] = row.get("sev") or ""
                if "basis" in row:
                    st["basis"] = row.get("basis") or ""
                # by 只认这两个值，别让调用方随便标
                _by = str(row.get("by") or "harness")
                st["by"] = _by if _by in ("harness", "human") else "harness"
                # 机器判定写回时把 init_* 一起对齐。
                # 「已改」只该统计人动过的，机器重判导致的差异不算。
                if _by != "human":
                    if cat:
                        st["init_cat"] = cat
                    st["init_sev"] = st.get("sev", "")
                    st["init_basis"] = st.get("basis", "")
                n += 1
            if n:
                save_json(task_path(CURRENT["name"], "state.json"), STATE)
            return self._json({"ok": True, "written": n, "rejected": bad})
        if u.path == "/api/seen":
            # 记录「这个人在这个环节切到过这一条」。
            # 用途只有一个：判断审核有没有真过一遍 —— 全部切过才算审完。
            rel = body.get("rel") or ""
            stage = body.get("stage") or ""
            who = body.get("who") or ""
            if not _rel_known(rel) or stage not in STAGES:
                return self._json({"ok": False, "err": "参数不对"})
            st = STATE.setdefault(rel, {})
            seen = st.setdefault("seen", {})
            seen[stage] = {"who": who, "t": int(time.time())}
            save_json(task_path(CURRENT["name"], "state.json"), STATE)
            return self._json({"ok": True})

        if u.path == "/api/tags/toggle":
            # 多标签：选中的这一批，全都有该标签就去掉，否则全都打上。
            rels = body.get("rels") or []
            if isinstance(rels, str):
                rels = [rels]
            tag = str(body.get("tag") or "").strip()
            rels = [r for r in rels if _rel_known(r)]
            if not tag:
                return self._json({"ok": False, "msg": "缺标签名"})
            if not rels:
                return self._json({"ok": False, "msg": "没选中条目"})
            have = [r for r in rels if tag in ((STATE.get(r) or {}).get("tags") or [])]
            on = len(have) < len(rels)
            out = {}
            for r in rels:
                st = STATE.setdefault(r, {})
                tags = [t for t in (st.get("tags") or []) if t != tag]
                if on:
                    tags.append(tag)
                st["tags"] = tags
                out[r] = tags
            save_json(task_path(CURRENT["name"], "state.json"), STATE)
            return self._json({"ok": True, "on": on, "tags": out})

        if u.path == "/api/item/rename":
            # 给项目改名，磁盘上的原视频文件一起改。
            rel = body.get("rel") or ""
            name = str(body.get("name") or "").strip()
            if not _rel_known(rel):
                return self._json({"ok": False, "msg": "条目不存在"})
            if not name or any(ch in name for ch in '\\/:*?"<>|'):
                return self._json({"ok": False, "msg": "文件名不合法"})
            it = next((x for x in ITEMS if (x.get("rel") or "") == rel), None)
            oldp = (it or {}).get("path") or ""
            if not it or not oldp or not os.path.exists(oldp):
                return self._json({"ok": False, "msg": "原文件不在了"})
            newp = os.path.join(os.path.dirname(oldp), name)
            if os.path.normcase(newp) == os.path.normcase(oldp):
                return self._json({"ok": True, "rel": rel, "name": it.get("name")})
            if os.path.exists(newp):
                return self._json({"ok": False, "msg": "同目录下已经有同名文件"})
            try:
                os.rename(oldp, newp)
            except Exception as e:
                return self._json({"ok": False, "msg": "改名失败：%s" % e})
            newrel = _item_apply_path(it, newp)
            save_json(task_path(CURRENT["name"], "items.json"), ITEMS)
            save_json(task_path(CURRENT["name"], "state.json"), STATE)
            return self._json({"ok": True, "rel": newrel, "name": name})

        if u.path == "/api/item/move":
            # 剪切 / 粘贴：把原视频移到目标目录，条目跟着更新。
            rels = body.get("rels") or []
            if isinstance(rels, str):
                rels = [rels]
            dest = str(body.get("dest") or "").strip()
            if not dest or not os.path.isdir(dest):
                return self._json({"ok": False, "msg": "目标目录不存在"})
            moved, errs = [], []
            for rel in rels:
                it = next((x for x in ITEMS if (x.get("rel") or "") == rel), None)
                oldp = (it or {}).get("path") or ""
                if not it or not oldp or not os.path.exists(oldp):
                    errs.append({"rel": rel, "msg": "原文件不在了"})
                    continue
                newp = os.path.join(dest, os.path.basename(oldp))
                if os.path.normcase(os.path.abspath(newp)) == os.path.normcase(os.path.abspath(oldp)):
                    continue
                if os.path.exists(newp):
                    errs.append({"rel": rel, "msg": "目标目录已有同名文件"})
                    continue
                try:
                    shutil.move(oldp, newp)
                except Exception as e:
                    errs.append({"rel": rel, "msg": str(e)})
                    continue
                _item_apply_path(it, newp)
                moved.append(it.get("rel"))
            if moved:
                save_json(task_path(CURRENT["name"], "items.json"), ITEMS)
                save_json(task_path(CURRENT["name"], "state.json"), STATE)
            return self._json({"ok": True, "moved": moved, "errs": errs})

        if u.path == "/api/item/delete":
            # 删项目：原视频、缓存、条目记录一起清掉。
            # 源文件删不掉（被播放器占着 / 权限）→ 保留条目、把原因报给前端，不静默吞掉
            rels = body.get("rels") or []
            if isinstance(rels, str):
                rels = [rels]
            gone = 0
            errs = []
            for rel in rels:
                it = next((x for x in ITEMS if (x.get("rel") or "") == rel), None)
                if not it:
                    continue
                p_ = it.get("path") or ""
                if p_ and os.path.exists(p_):
                    _ok = False
                    _le = None
                    for _try in range(6):
                        try:
                            os.remove(p_)
                            _ok = True
                            break
                        except Exception as _e:
                            _le = _e
                            try:
                                os.chmod(p_, 0o666)
                            except Exception:
                                pass
                            time.sleep(0.3)
                    if not _ok:
                        errs.append({"rel": rel,
                                     "msg": "源文件删不掉（被占用或没有写权限）：%s" % _le})
                        continue
                try:
                    k = hashlib.md5(rel.encode("utf-8")).hexdigest()[:12]
                    shutil.rmtree(os.path.join(task_frames_dir(), k), ignore_errors=True)
                    gd = task_grid_dir()
                    for suf in (".jpg", "_thumb.jpg"):
                        f = os.path.join(gd, k + suf)
                        if os.path.exists(f):
                            try:
                                os.remove(f)
                            except Exception:
                                pass
                    f = os.path.join(task_cover_dir(), k + ".jpg")
                    if os.path.exists(f):
                        try:
                            os.remove(f)
                        except Exception:
                            pass
                    sd = os.path.join(DATA, "snap")
                    if os.path.isdir(sd):
                        for fn in os.listdir(sd):
                            if fn.startswith(k + "_"):
                                try:
                                    os.remove(os.path.join(sd, fn))
                                except Exception:
                                    pass
                except Exception:
                    pass
                STATE.pop(rel, None)
                try:
                    ITEMS.remove(it)
                except Exception:
                    pass
                gone += 1
            try:
                _TOP_MEM.clear(); _GRID_MEM.clear(); _COVER_MEM.clear()
            except Exception:
                pass
            save_json(task_path(CURRENT["name"], "items.json"), ITEMS)
            save_json(task_path(CURRENT["name"], "state.json"), STATE)
            return self._json({"ok": True, "n": gone, "errs": errs})

        if u.path == "/api/pickfolder":
            p = pick_dir()
            return self._json({"ok": bool(p), "dir": p})

        if u.path == "/api/update":
            # 前端传的是 i（条目序号），后端要 rel。两种都认。
            rel = body.get("rel") or ""
            if not rel:
                _i = body.get("i")
                if _i is not None:
                    try:
                        _n = int(_i)
                        _it = next((x for x in ITEMS if x.get("i") == _n), None)
                        if _it is None and 0 < _n <= len(ITEMS):
                            _it = ITEMS[_n - 1]
                        if _it:
                            rel = _it.get("rel") or ""
                    except Exception:
                        pass
            if not rel:
                return self._json({"ok": False, "err": "没找到条目"})
            if not _rel_known(rel):
                return self._json({"ok": False, "err": "这条不在当前任务里"})
            # 已定稿：只允许帧标记（那是看图时的批注，不改结论）
            if CFG.get("finalized") and any(k in body for k in ("cat", "sev", "basis")):
                return self._json({"ok": False, "locked": True,
                                   "err": "任务已定稿，不能再改档位"})
            st = STATE.setdefault(rel, {})
            VALID = [c["key"] for c in CFG["taxonomy"]["categories"]]
            # /api/update 只用来同步「帧标记」这类不带身份的数据。
            # 档位/依据必须走 /api/stage/write —— 那条路查 who 和 B 不能审 A 自己。
            # 这里把 cat/sev/basis 直接丢掉，防止前端某个路径整条推过来绕过门禁
            # （实测在没选身份时点档位被拦，但「打开 Excel」按钮会把 pending 整条推过来）。
            for k in ("cat", "sev", "basis", "init_cat", "init_sev", "init_basis", "model_cat"):
                if k in body:
                    _log("拒绝 /api/update 改档位字段：%s" % k)
                    return self._json({"ok": False,
                                       "err": "改档位请走 /api/stage/write（需要身份）"})
            for k in ("frames",):
                if k in body:
                    if k in ("cat", "init_cat", "model_cat") and body[k] not in VALID:
                        continue
                    st[k] = body[k]
            # 人点过的条目打上来源，重跑模型初筛时不许覆盖
            if any(k in body for k in ("cat", "sev", "basis", "frames")):
                st["by"] = "human"
            save_json(task_path(CURRENT["name"], "state.json"), STATE)
            return self._json({"ok": True})
        if u.path == "/api/config":
            # 标量字段直接覆盖
            for k in ("scan_dir", "ffmpeg", "mode", "frame_mode", "scene_threshold"):
                if k in body:
                    CFG[k] = body[k]
            if "scan_dirs" in body and isinstance(body["scan_dirs"], list):
                CFG["scan_dirs"] = body["scan_dirs"]
            # 字典字段合并
            for k in ("model", "taxonomy", "provider_keys", "prescan", "sample",
                      "model_cache", "handoff"):
                if k in body and isinstance(body[k], dict):
                    CFG.setdefault(k, {})
                    CFG[k].update(body[k])
            save_json(CONFIG_F, CFG)
            return self._json({"ok": True})
        self._json({"ok": False}, 404)

def _log(msg):
    """把关键动作写到 data\run.log，windowed 模式下看不到 print"""
    try:
        with open(os.path.join(DATA, "run.log"), "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), msg))
    except Exception:
        pass
    try:
        print(msg)
    except Exception:
        pass


def find_browser():
    """找一个可用的 Chromium 内核浏览器，优先 Edge（Win10/11 自带）"""
    cands = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for p in cands:
        if os.path.exists(p):
            return p
    return ""


def open_app_window(url):
    """用 --app 模式开一个无地址栏、无标签页的应用窗口。

    这比裸开浏览器好看得多：标题栏只有程序名，用户感知是独立应用。
    Edge/Chrome 已在运行时，新窗口会挂在现有进程下，这是正常的。
    """
    br = find_browser()
    if not br:
        webbrowser.open(url)
        return False
    # 用独立 profile，避免和用户正在用的 Edge 会话打架
    # （共用 profile 时 --app 会被现有窗口吞掉，或被扩展页抢占）
    prof = os.path.join(DATA, "browser")
    try:
        os.makedirs(prof, exist_ok=True)
    except Exception:
        prof = ""
    # 先杀掉还在用这个 profile 的旧窗口，
    # 否则 Edge 会把新 URL 塞进旧窗口，标题栏还显示上一次的 <title>
    if prof:
        try:
            import subprocess as _sp
            ps = ("Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
                  "Where-Object { $_.CommandLine -like '*%s*' } | "
                  "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }" % prof.replace("'", "''"))
            _sp.run(["powershell", "-NoProfile", "-Command", ps],
                    capture_output=True, timeout=15, stdin=_sp.DEVNULL)
            time.sleep(1.5)
        except Exception as e:
            _log("清理旧浏览器窗口失败: %s" % e)

    args = [br, "--app=" + url]
    if prof:
        args.append("--user-data-dir=" + prof)
    args += [
        "--window-size=1520,960",
        "--window-position=60,30",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-sync",
        # 密码管理器：登录框一提交就弹「保存密码？」，每次都弹，挡在窗口中间。
        # 这个软件的密码只是"防认错人"用的，不该进系统钥匙串，也不该被记住。
        "--disable-features=Translate,PasswordLeakDetection,"
        "AutofillServerCommunication,PasswordManagerOnboarding,"
        "PasswordGeneration,AutofillEnableAccountWalletStorage",
        "--disable-save-password-bubble",
        "--password-store=basic",
        "--hide-crash-restore-bubble",
        # PyInstaller 冻结的 exe 里起的 Edge（独立 profile）不关 sandbox 会几秒后崩
        # （窗口变「已崩溃」，标题 127.0.0.1_/）。加了这条稳定。
        "--no-sandbox",
        # 不让窗口顶部弹「不受支持的命令行标志: --no-sandbox」那条信息栏
        "--test-type",
    ]
    try:
        # 这是给用户看的窗口，不能被隐藏窗口的全局补丁影响
        subprocess.Popen(args, creationflags=0, startupinfo=None,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
        _log("已启动浏览器窗口: " + br)
        return True
    except Exception as e:
        _log("启动浏览器失败: %s，改用默认浏览器" % e)
        webbrowser.open(url)
        return False


_APP_JOB = None


def _install_kill_on_close_job():
    """Windows Job Object：本进程一旦退出（哪怕被任务管理器杀掉），子进程 ffmpeg 一起死。"""
    global _APP_JOB
    if os.name != "nt" or _APP_JOB is not None:
        return
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32

        class _BLL(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class _IO(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class _ELI(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _BLL),
                ("IoInfo", _IO),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        job = k32.CreateJobObjectW(None, None)
        if not job:
            return
        info = _ELI()
        info.BasicLimitInformation.LimitFlags = 0x2000   # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(ctypes.c_void_p(job), 9,
                                           ctypes.byref(info), ctypes.sizeof(info)):
            return
        if not k32.AssignProcessToJobObject(ctypes.c_void_p(job), k32.GetCurrentProcess()):
            return
        _APP_JOB = job
    except Exception:
        pass


def _app_window_alive(prof):
    """我们启动的那个 Edge --app 窗口（按独立 profile 认）还在不在。"""
    try:
        import psutil
        key = os.path.normcase(prof).lower()
        for _p in psutil.process_iter(["name", "cmdline"]):
            try:
                if (str(_p.info.get("name") or "")).lower() != "msedge.exe":
                    continue
                _cmd = " ".join(_p.info.get("cmdline") or []).lower()
                if key and key in _cmd:
                    return True
            except Exception:
                continue
        return False
    except Exception:
        return True     # 查不到就当还活着，不误杀


def _window_watch(prof):
    """窗口被关掉 = 用户关掉了软件：停抽帧、杀 ffmpeg、退出进程。"""
    miss = 0
    while True:
        time.sleep(3)
        if _app_window_alive(prof):
            miss = 0
            continue
        miss += 1
        if miss >= 2:
            try:
                for k in STAGE_ORDER:
                    STAGE_STOP[k] = True
                    STAGE_PAUSE[k] = False
                _kill_ff_procs()
            except Exception:
                pass
            _log("窗口已关闭，停掉抽帧并退出")
            try:
                os._exit(0)
            except Exception:
                pass


def main():
    import atexit
    atexit.register(_kill_ff_procs)
    _install_kill_on_close_job()
    import socket
    _bp = int(os.environ.get("WORKBENCH_PORT") or 8775)
    port = _bp
    for p in range(_bp, _bp + 35):
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", p)); s.close(); port = p; break
        except Exception:
            s.close(); continue

    # 单实例：8765 已被占且端口就是本程序的，说明已经开了一个，
    # 两个实例共用同一个数据目录会互相覆盖 state.json（判定结果直接丢）。
    if port != _bp:
        try:
            import urllib.request as _ur
            with _ur.urlopen("http://127.0.0.1:%d/api/version" % _bp, timeout=3) as _r:
                _v = json.loads(_r.read().decode())
            if _v.get("version"):
                _log("已有实例在 %d 运行（v%s），本进程退出" % (_bp, _v["version"]))
                # 把已有窗口拉到前面就退出
                try:
                    open_app_window("http://127.0.0.1:%d/" % _bp)
                except Exception:
                    pass
                return
        except Exception:
            pass
    PORT["v"] = port
    url = "http://127.0.0.1:%d/" % port

    # 只写内网提示文件，不再生成 .url 快捷方式。
    # 任务切换在界面里做，不靠桌面快捷方式。
    try:
        with open(os.path.join(DATA, "url.txt"), "w", encoding="utf-8") as f:
            f.write(url)
    except Exception:
        pass

    # 恢复上次的任务，否则前端拿到空的 state / items
    try:
        _last = load_json(os.path.join(DATA, "last_task.json"), {}) or {}
        _name = _last.get("name", "")
        _tasks = os.listdir(TASKS) if os.path.isdir(TASKS) else []
        if _name not in _tasks:
            # 没有记录就取列表第一个；一个任务都没有就留空，等用户自己建
            _name = _tasks[0] if _tasks else ""
        if _name:
            load_task(_name)
        elif _tasks:
            # 兜底：有任务但没加载成功，强制加载第一个
            load_task(_tasks[0])
        print("已载入任务:", _name, "条目", len(ITEMS), "判定", len(STATE))
    except Exception as _e:
        print("载入任务失败:", _e)

    print("=" * 56)
    print("  带视觉速览的硬盘视频勘探分类器")
    print("  " + url)
    print("  数据目录: " + DATA)
    print("=" * 56)
    print("窗口已打开。本控制台窗口不要关，关了服务就停了。")
    print()

    _log("工作台 v%s (%s) 启动 %s  数据目录 %s" % (VERSION, BUILD, url, DATA))
    # 先把 HTTP 服务起起来，再开浏览器窗口。
    # 顺序反了的话浏览器先到、端口还没监听 → ERR_CONNECTION_REFUSED，
    # 窗口停在错误页（标题 127.0.0.1_/，一片灰），点刷新才回来。
    _srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=_srv.serve_forever, name="http", daemon=True).start()
    time.sleep(0.3)
    ok = open_app_window(url)
    _log("窗口打开结果: " + str(ok))
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
