# -*- coding: utf-8 -*-
"""打包脚本：PyInstaller onefile

用法：
    python build.py

产物：dist/带视觉速览的硬盘视频勘探分类器.exe
"""
import os
import sys

# Windows 控制台默认 GBK，preflight 输出里有非 GBK 字符时 print 会直接崩。
# 打包脚本自己先崩，比打包失败更难查。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
import shutil
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(HERE, "dist")
BUILD = os.path.join(HERE, "build")
APPNAME = "带视觉速览的硬盘视频勘探分类器"


def _verify_env():
    """给「打包后验证」起的那个 exe 准备环境。

    dist 里的 exe 默认去找它同级外一层的 鉴定数据/，那里是空的 ——
    verify_ui 一跑就报「没有任务」，把好包当成坏包删掉。
    这里把数据根指到真实数据目录：先看 WORKBENCH_DATA，再看 data_root.txt，
    最后回落到用户桌面那个。
    """
    env = dict(os.environ)
    if env.get("WORKBENCH_DATA"):
        return env
    marker = os.path.join(HERE, "data_root.txt")
    if os.path.exists(marker):
        try:
            with open(marker, encoding="utf-8-sig") as f:
                p = f.read().strip()
            if p:
                env["WORKBENCH_DATA"] = os.path.abspath(p.replace("%EXE_DIR%", HERE))
                return env
        except Exception:
            pass
    guess = os.path.join(os.path.expanduser("~"), "Desktop", "鉴定数据")
    if os.path.isdir(guess):
        env["WORKBENCH_DATA"] = guess
    return env

# ═══════════════════════════════════════════════════════════
# 前置门禁：不过就不打包
#
# AGENTS.md 里的规则只是注入到提示词里的文字，没有任何强制力。
# 真正能拦住的是这一段代码 —— preflight 退出码非 0 就直接退，
# 产物根本不生成。绕过它需要显式加 --skip-preflight，日志留痕。
# ═══════════════════════════════════════════════════════════
if "--skip-preflight" not in sys.argv:
    _pf = os.path.join(HERE, "preflight.py")
    if os.path.exists(_pf):
        _r = subprocess.run([sys.executable, _pf],
                            cwd=HERE, capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
        print(_r.stdout or "")
        if _r.returncode != 0:
            print(_r.stderr or "")
            # 光 sys.exit 不够：上一次成功打包的 dist 还在，看着像「打出来了」。
            # 门禁说不过，产物就必须消失，否则这个门禁等于没生效。
            shutil.rmtree(DIST, ignore_errors=True)
            shutil.rmtree(BUILD, ignore_errors=True)
            sys.exit("\n前置检查没通过，dist 已删除。修完再来。")
    else:
        print("  [警告] 找不到 preflight.py，跳过前置检查")
else:
    print("  [警告] 本次跳过前置检查（--skip-preflight）")

# 干净目录构建
for d in (DIST, BUILD):
    if os.path.isdir(d):
        shutil.rmtree(d, ignore_errors=True)

# 生成 PyInstaller 的版本资源
_vf = os.path.join(BUILD, "version_info.txt")
os.makedirs(BUILD, exist_ok=True)
sys.path.insert(0, HERE)
try:
    from version import VERSION, BUILD as _B
except Exception:
    VERSION, _B = "1.0.0", ""
_parts = (VERSION.split(".") + ["0", "0", "0"])[:3]
with open(_vf, "w", encoding="utf-8") as f:
    f.write("""VSVersionInfo(
  ffi=FixedFileInfo(filevers=(%s,0,0,0), prodvers=(%s,0,0,0),
    mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0,0)),
  kids=[
    StringFileInfo([StringTable('080404b0', [
      StringStruct('CompanyName', ''),
      StringStruct('FileDescription', '带视觉速览的硬盘视频勘探分类器'),
      StringStruct('FileVersion', '%s'),
      StringStruct('InternalName', '带视觉速览的硬盘视频勘探分类器'),
      StringStruct('OriginalFilename', '带视觉速览的硬盘视频勘探分类器.exe'),
      StringStruct('ProductName', '带视觉速览的硬盘视频勘探分类器'),
      StringStruct('ProductVersion', '%s')])]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)""" % (_parts[0], _parts[0], VERSION, VERSION))

cmd = [
    sys.executable, "-m", "PyInstaller",
    "--version-file", _vf,
    "--noconfirm",
    "--icon", os.path.join(HERE, "app.ico"),
    "--clean",
    "--onedir",
    "--windowed",
    "--name", APPNAME,
    "--add-data", os.path.join(HERE, "workbench.html") + ";.",
    "--add-data", os.path.join(HERE, "console.html") + ";.",
    "--add-data", os.path.join(HERE, "work.html") + ";.",
    "--add-binary", os.path.join(HERE, "ffmpeg.exe") + ";.",
    "--hidden-import", "openpyxl",
    "--hidden-import", "PIL.Image",
    "--hidden-import", "PIL.ImageDraw",
    "--hidden-import", "PIL.ImageFont",
    "--hidden-import", "comtypes",
    "--collect-submodules", "comtypes",
    "--collect-submodules", "pycaw",
    "--hidden-import", "winrt.windows.media.control",
    "--hidden-import", "winrt.windows.foundation",
    "--hidden-import", "winrt.runtime",
    "--distpath", DIST,
    "--workpath", BUILD,
    "--specpath", BUILD,
    os.path.join(HERE, "workbench.py"),
]

print("构建命令：")
print(" ".join(cmd))
print()
r = subprocess.run(cmd, cwd=HERE)
if r.returncode != 0:
    print("构建失败", r.returncode)
    sys.exit(r.returncode)

out = os.path.join(DIST, APPNAME, APPNAME + ".exe")
if not os.path.exists(out):
    print("未找到产物")
    sys.exit(1)

# ═══════════════════════════════════════════════════════════
# 打包后真交互验证 —— 这是规则 15 的第二道闸
#
# preflight 只查「页面能加载、console 没异常」，它一个按钮都不点。
# 所以「终止不生效」「目录展不开」「按钮跑到别处」这类问题它全查不出来。
# verify_ui.mjs 走 CDP 真启浏览器、真点、真读状态。
#
# 这一步不过，dist 直接删掉 —— 编不出可交付的包。
# 绕过同样要显式 --skip-preflight。
# ═══════════════════════════════════════════════════════════
_vu = os.path.join(HERE, "verify_ui.mjs")
_node = shutil.which("node")
if "--skip-preflight" not in sys.argv and os.path.exists(_vu) and _node:
    print()
    print("=" * 56)
    print("  真交互验证（CDP 真点按钮）")
    print("=" * 56)
    import time
    import urllib.request
    # 先清掉占着 8775 的旧进程
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Get-Process -Name '带视觉速览的硬盘视频勘探分类器' -ErrorAction SilentlyContinue | Stop-Process -Force"],
                   capture_output=True)
    time.sleep(3)
    _proc = subprocess.Popen([out], cwd=os.path.dirname(out), env=_verify_env())
    _ok = False
    for _ in range(40):
        time.sleep(1)
        try:
            urllib.request.urlopen("http://127.0.0.1:8775/api/version", timeout=2).read()
            _ok = True
            break
        except Exception:
            continue
    if not _ok:
        print("  [FAIL] 打包出来的 exe 起不来（8775 没响应）")
        try: _proc.kill()
        except Exception: pass
        shutil.rmtree(DIST, ignore_errors=True)
        sys.exit("\n验证没过，dist 已删除。修完再来。")
    _vr = subprocess.run([_node, _vu], cwd=HERE, capture_output=True, text=True,
                         encoding="utf-8", errors="replace")
    print(_vr.stdout or "")
    try: _proc.kill()
    except Exception: pass
    if _vr.returncode != 0:
        print(_vr.stderr or "")
        shutil.rmtree(DIST, ignore_errors=True)
        sys.exit("\n真交互验证没过，dist 已删除。修完再来。")
elif not _node:
    print("  [警告] 找不到 node，跳过真交互验证")

mb = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(os.path.dirname(out)) for f in fs) / 1048576
print()
print("构建完成：", out)
print("体积：%.1f MB" % mb)
