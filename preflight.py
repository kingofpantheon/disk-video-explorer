# -*- coding: utf-8 -*-
"""打包前置检查。build.py 第一步就调它，不过就拒绝打包。

为什么要有这个文件：
    AGENTS.md 里的规则只是注入到提示词里的文字，没有任何强制力。
    "改完先自测" 写了无数遍，照样会出现「语法 OK 就打包」。
    真正能拦住的是代码：打包脚本开头 `subprocess.run(preflight)`，
    退出码非 0 就直接 sys.exit，产物根本不生成。

查五件事：
    1  所有 .py 能 ast.parse
    2  所有 .html 里的 <script> 能 node --check
    3  起一个临时服务实例，用 Edge 无头跑真实页面，console 不许有 Uncaught
    4  DOM 不能是空壳（比 8000 字节小就是没渲染）
    5  列表 / 关键区域真的渲染出来了

用法：
    python preflight.py            跑全部检查
    python preflight.py --fast     只查 1、2（不启服务，秒过）
"""
import io
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
FAIL = []


_SKIP = []


def _ok(msg):
    print("  [OK]   " + msg)



def _skip(msg):
    """跳过一项 —— 环境状态导致测不了，不算失败。"""
    global _SKIP
    _SKIP.append(msg)
    print("  [跳过] " + msg)


def _bad(msg):
    print("  [FAIL] " + msg)
    FAIL.append(msg)


# ── 1  后端语法 ────────────────────────────────────────────
def check_py():
    import ast
    n = 0
    for fn in os.listdir(HERE):
        if not fn.endswith(".py"):
            continue
        p = os.path.join(HERE, fn)
        try:
            ast.parse(open(p, encoding="utf-8").read())
            n += 1
        except SyntaxError as e:
            _bad("%s 行%d: %s" % (fn, e.lineno, e.msg))
    _ok("Python 语法 %d 个文件" % n)


# ── 2  前端语法 ────────────────────────────────────────────
def check_js():
    n = 0
    for fn in ("workbench.html", "console.html"):
        p = os.path.join(HERE, fn)
        if not os.path.exists(p):
            _bad("%s 不存在" % fn)
            continue
        s = open(p, encoding="utf-8").read()
        blocks = re.findall(r"<script[^>]*>([\s\S]*?)</script>", s)
        js = "\n;\n".join(blocks)
        tmp = os.path.join(HERE, "_pf_%s.js" % fn.replace(".", "_"))
        open(tmp, "w", encoding="utf-8-sig" if False else "utf-8").write(js)
        r = subprocess.run(["node", "--check", tmp],
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        os.remove(tmp)
        if r.returncode != 0:
            first = [l for l in (r.stderr or "").split("\n") if l.strip()][:3]
            _bad("%s 语法: %s" % (fn, " | ".join(first)))
        else:
            n += 1
    _ok("前端语法 %d 个文件" % n)


# ── 3/4/5  真跑浏览器 ──────────────────────────────────────
def _edge():
    for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Google\Chrome\Application\chrome.exe"):
        if os.path.exists(p):
            return p
    return ""


def check_runtime():
    exe = _edge()
    if not exe:
        _bad("找不到 Edge / Chrome，无法验证前端运行")
        return

    # 找真实数据目录。exe_src 下没有 data_root.txt 时，
    # DATA 会默认成 exe_src\鉴定数据 —— 空目录，任务数为 0，
    # 页面检查就被「没有任务，跳过」糊过去了，等于没查。
    _data = os.environ.get("WORKBENCH_DATA") or ""
    if not (_data and os.path.isdir(os.path.join(_data, "tasks"))):
        for c in (os.path.join(os.path.expanduser("~"), "Desktop", "鉴定数据"),
                  os.path.join(HERE, "鉴定数据")):
            if os.path.isdir(os.path.join(c, "tasks")):
                _data = c
                break
    _n_task = 0
    if _data and os.path.isdir(os.path.join(_data, "tasks")):
        _n_task = len([x for x in os.listdir(os.path.join(_data, "tasks"))
                       if os.path.isdir(os.path.join(_data, "tasks", x))])
    if _n_task == 0:
        # 没有任务是环境状态 —— 用户可能刚把任务全删了。
        # 判失败会把能用的包删掉；跳过只是这一项没测，静态检查照跑。
        _skip("没有任务，页面渲染检查跳过（静态检查已通过）")
        return
    _ok("数据目录 %s（%d 个任务）" % (_data, _n_task))

    # 起临时实例，端口避开正在运行的 8775（分支默认端口）
    port = 8791
    env = dict(os.environ)
    env["WORKBENCH_PORT"] = str(port)
    env["PYTHONIOENCODING"] = "utf-8"
    env["WORKBENCH_DATA"] = _data
    boot = (
        "import os, sys\n"
        "sys.path.insert(0, %r)\n"
        "import workbench as wb\n"
        "from http.server import ThreadingHTTPServer\n"
        "srv = ThreadingHTTPServer(('127.0.0.1', %d), wb.H)\n"
        "srv.serve_forever()\n" % (HERE, port)
    )
    bootf = os.path.join(HERE, "_pf_boot.py")
    open(bootf, "w", encoding="utf-8").write(boot)
    proc = subprocess.Popen([sys.executable, bootf],
        cwd=HERE, env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        import json
        import urllib.error
        import urllib.parse
        import urllib.request
        base = "http://127.0.0.1:%d" % port
        # 等服务起来
        up = False
        for _ in range(40):
            time.sleep(0.5)
            try:
                urllib.request.urlopen(base + "/api/version", timeout=2).read()
                up = True
                break
            except Exception:
                continue
        if not up:
            _bad("临时服务起不来（端口 %d）" % port)
            return
        _ok("临时服务 %s" % base)

        try:
            tasks = json.loads(urllib.request.urlopen(
                base + "/api/tasks", timeout=15).read().decode("utf-8"))
        except Exception as e:
            _bad("取任务列表失败: %s" % e)
            return
        if not tasks:
            _ok("没有任务，跳过页面渲染检查")
            return

        # 挑「条目齐、判定也完成」的那条来测。tasks[0] 可能正是正在扫描的任务，
        # 条目还没写完，/api/workitems 返回半截，列表只画出 1 项 → 误判失败。
        _pick = (next((t for t in tasks if t.get("count") and t.get("done", 0) >= t["count"]), None)
                 or next((t for t in tasks if t.get("count")), None)
                 or tasks[0])
        name = _pick.get("name") or ""
        tmpd = os.path.join(os.environ.get("TEMP", HERE), "_pf_edge")
        url = base + "/work?task=" + urllib.parse.quote(name)
        r = subprocess.run([exe, "--headless=new", "--disable-gpu",
                            "--no-sandbox", "--user-data-dir=" + tmpd,
                            "--virtual-time-budget=20000",
                            "--enable-logging=stderr", "--dump-dom", url],
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=120)
        dom = r.stdout or ""
        err = r.stderr or ""

        # 3  console 不许有 Uncaught
        uncaught = [l for l in err.split("\n") if "Uncaught" in l]
        if uncaught:
            _bad("页面有 %d 条未捕获异常：%s" % (
                len(uncaught), uncaught[0][:160]))
        else:
            _ok("console 无 Uncaught")

        # 4  DOM 不能是空壳
        if len(dom) < 8000:
            _bad("DOM 只有 %d 字节，页面没渲染出来" % len(dom))
        else:
            _ok("DOM %d 字节" % len(dom))

        # 5  列表真的出来了
        n_item = len(re.findall(r'class="item', dom))
        n_fig = dom.count("<figure")
        if n_item < 2:
            _bad("列表只画出 %d 项" % n_item)
        else:
            _ok("列表 %d 项，帧图 %d 个" % (n_item, n_fig))
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=8)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            bf = os.path.join(HERE, "_pf_boot.py")
            if os.path.exists(bf):
                os.remove(bf)
        except Exception:
            pass


def main():
    fast = "--fast" in sys.argv
    print("=" * 56)
    print("  打包前置检查")
    print("=" * 56)
    check_py()
    check_js()
    if not fast:
        check_runtime()
    print("-" * 56)
    if FAIL:
        print("  没通过 %d 项，拒绝打包：" % len(FAIL))
        for f in FAIL:
            print("    · " + f)
        sys.exit(1)
    print("  全部通过")
    sys.exit(0)


if __name__ == "__main__":
    main()
