// 真点按钮的验证脚本。
//
// 为什么要有这个东西：preflight.py 只查「页面能加载、console 没异常、列表有项」，
// 它一个按钮都没点过。所以「终止不生效」「树展不开」「设置显示不该显示的东西」
// 这类问题它全查不出来 —— 改完就报「好了」，用户一测全是原样。
//
// 这个脚本走 CDP：真启浏览器、真点按钮、真读回状态。
//
//   node verify_ui.mjs
//
// 退出码 0 = 全过，1 = 有失败项。

import { spawn } from "node:child_process";
import { setTimeout as sleep } from "node:timers/promises";

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PORT = 9334;
const BASE = "http://127.0.0.1:8775";
const PROF = process.env.TEMP + "\\_cdp_verify";

const FAIL = [];
const ok = (m) => console.log("  [OK]   " + m);
const bad = (m) => { console.log("  [FAIL] " + m); FAIL.push(m); };

async function boot() {
  const p = spawn(EDGE, [
    "--headless=new", "--disable-gpu", "--no-sandbox",
    "--remote-debugging-port=" + PORT,
    "--user-data-dir=" + PROF,
    "about:blank",
  ], { stdio: "ignore" });

  let wsUrl = "";
  for (let i = 0; i < 50; i++) {
    await sleep(300);
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}/json/list`);
      const list = await r.json();
      const page = list.find((x) => x.type === "page");
      if (page?.webSocketDebuggerUrl) { wsUrl = page.webSocketDebuggerUrl; break; }
    } catch {}
  }
  if (!wsUrl) { p.kill(); throw new Error("CDP 连不上"); }

  const ws = new WebSocket(wsUrl);
  let id = 0;
  const pend = new Map();
  ws.addEventListener("message", (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); }
  });
  await new Promise((r) => ws.addEventListener("open", r, { once: true }));

  const send = (method, params = {}) => new Promise((res) => {
    const i = ++id; pend.set(i, res);
    ws.send(JSON.stringify({ id: i, method, params }));
  });

  const evaluate = async (expr, awaitPromise = false) => {
    const r = await send("Runtime.evaluate", {
      expression: expr, returnByValue: true, awaitPromise,
    });
    if (r.result?.exceptionDetails) {
      throw new Error(r.result.exceptionDetails.text + " :: " + (r.result.exceptionDetails.exception?.description || ""));
    }
    return r.result?.result?.value;
  };

  const goto = async (url, ms = 2500) => {
    await send("Page.navigate", { url });
    await sleep(ms);
  };

  return { p, ws, evaluate, goto };
}

async function main() {
  // 服务在不在
  try {
    const v = await (await fetch(BASE + "/api/version")).json();
    ok("服务 " + BASE + " 版本 " + v.version);
  } catch {
    bad("服务没起，后面全跳过");
    process.exit(1);
  }

  const { p, ws, evaluate, goto } = await boot();

  // 取一个「条目齐、判定也完成」的任务来测 —— 任务正在扫描/抽帧时
  // /api/workitems 可能返回半成品，测出来的失败是任务状态问题，不是代码问题。
  const tasks = await (await fetch(BASE + "/api/tasks")).json();
  const task =
    tasks.find((t) => t.count > 0 && t.done >= t.count) ||
    tasks.find((t) => t.count > 0) ||
    tasks[0];
  if (!task) {
    // 没有任务 = 环境状态，不是代码坏了。打包时删光了任务就会走到这里，
    // 那时候判失败会把好包删掉。
    console.log("  [跳过] 当前没有任务，依赖任务的检查项跳过");
    console.log("-".repeat(56));
    console.log("  服务与静态检查通过；任务相关项未测");
    ws.close();
    p.kill();
    process.exit(0);
  }
  ok("任务 " + task.name + "（" + (task.count || 0) + " 项）");

  const cfg = await (await fetch(BASE + "/api/config")).json();
  const handoffOn = !!(cfg.handoff && cfg.handoff.enabled);
  console.log("  handoff.enabled = " + handoffOn);

  // ── 控制台首页 ────────────────────────────────────────
  await goto(BASE + "/", 2500);

  const hasRedoScreen = await evaluate(`
    (() => {
      const cards = [...document.querySelectorAll('.card')];
      return cards.some(c => c.innerText.includes('重初筛'));
    })()
  `);
  // 第三阶段显不显示看的是「这条任务当初建的时候选没选模型初筛」，
  // 不是全局开关。有任务 model_first=true 就该出现「重初筛」。
  const anyModelFirst = tasks.some((t) => t.model_first);
  const mfNames = tasks.filter((t) => t.model_first).map((t) => t.name);
  if (anyModelFirst && hasRedoScreen) {
    ok("有模型初筛任务（" + mfNames.join(", ") + "），卡片出现「重初筛」");
  } else if (!anyModelFirst && !hasRedoScreen) {
    ok("没有模型初筛任务，卡片上也没有「重初筛」");
  } else if (anyModelFirst && !hasRedoScreen) {
    bad("有模型初筛任务但卡片没显示「重初筛」（" + mfNames.join(", ") + "）");
  } else {
    bad("没有模型初筛任务，卡片上却出现「重初筛」");
  }

  // 设置弹窗内容
  const setInfo = await evaluate(`
    (async () => {
      const btn = [...document.querySelectorAll('.card button')].find(b => b.textContent.trim() === '设置');
      if(!btn) return {err:'找不到设置按钮'};
      btn.click();
      await new Promise(r => setTimeout(r, 900));
      const dlg = document.querySelector('#mTaskSet .dlg');
      const txt = dlg ? dlg.innerText : '';
      return { shown: !!document.querySelector('#mTaskSet.on'), txt: txt.slice(0, 260) };
    })()
  `, true);
  if (setInfo.err) {
    bad("设置弹窗：" + setInfo.err);
  } else if (/AI\s*初筛/.test(setInfo.txt) && /启用/.test(setInfo.txt) && /不启用/.test(setInfo.txt)) {
    bad("任务设置里还有「AI 初筛 启用/不启用」可选项");
  } else {
    ok("任务设置是只读信息面板");
  }
  await evaluate(`document.getElementById('mTaskSet')?.classList.remove('on')`);

  // 新建任务弹窗里的第三阶段
  const newTask = await evaluate(`
    (async () => {
      const btn = document.getElementById('btnNew');
      if(!btn) return {err:'找不到新建按钮'};
      btn.click();
      await new Promise(r => setTimeout(r, 1200));
      const dlg = document.getElementById('mNew');
      const txt = dlg ? dlg.innerText : '';
      return { shown: !!dlg && dlg.classList.contains('on'), txt: txt.slice(0, 300) };
    })()
  `, true);
  if (newTask.err) {
    bad("新建任务：" + newTask.err);
  } else if (/模型初筛/.test(newTask.txt) || /③/.test(newTask.txt)) {
    bad("新建任务弹窗里还有「③ 模型初筛」");
  } else {
    ok("新建任务弹窗里没有第三阶段");
  }
  await evaluate(`document.getElementById('mNew')?.classList.remove('on')`);

  // ── 梳理页 ────────────────────────────────────────────
  await goto(BASE + "/work?task=" + encodeURIComponent(task.name), 4000);
  // 复用同一个 profile 时 localStorage 里留着上次的视图偏好，
  // 初始状态不干净，前后两次读到的文字对不上。
  await evaluate(`localStorage.removeItem('wb_listmode')`);
  await goto(BASE + "/work?task=" + encodeURIComponent(task.name), 4000);

  const btn = await evaluate(`
    (() => {
      const b = document.getElementById('btnListMode');
      return b ? { text: b.textContent.trim(), visible: b.offsetWidth > 0 } : null;
    })()
  `);
  if (!btn) bad("梳理页没有「平铺/树形」按钮");
  else if (!btn.visible) bad("「平铺/树形」按钮在但看不见（offsetWidth=0）");
  else ok("按钮存在且可见：「" + btn.text + "」");

  // 「▶ 原文件 / 📁 目录」按钮：内联 onclick 必须能编译、能点（名字带单引号时曾经语法错）
  const linkChk = await evaluate(`
    (() => {
      const as = [...document.querySelectorAll('#title a')].slice(0, 2);
      return as.map(a => {
        let ok = true, err = '';
        try { new Function(a.getAttribute('onclick')); } catch (e) { ok = false; err = e.message; }
        return { txt: a.textContent.trim(), ok, err };
      });
    })()
  `);
  if (linkChk.length === 2 && linkChk.every(x => x.ok)) {
    ok("原文件/目录按钮 onclick 可执行：" + linkChk.map(x => x.txt).join(" / "));
  } else {
    bad("原文件/目录按钮 onclick 编译失败：" + JSON.stringify(linkChk));
  }

  // 切到树形
  const tree = await evaluate(`
    (async () => {
      const b = document.getElementById('btnListMode');
      if(!b) return {err:'no btn'};
      b.click();
      await new Promise(r => setTimeout(r, 1200));
      const grps = [...document.querySelectorAll('.tgrp')];
      const b2 = document.getElementById('btnListMode');
      return {
        text: b2 ? b2.textContent.trim() : 'NULL',
        groups: grps.length,
        first: grps[0] ? grps[0].innerText.slice(0, 40) : '',
        kidsOpen: grps[0] ? grps[0].querySelectorAll('.item').length : 0,
      };
    })()
  `, true);
  if (tree.err) bad("切树形失败：" + tree.err);
  else {
    if (tree.text.includes("树形")) ok("按钮变成「" + tree.text + "」");
    else bad("点了之后按钮文字没变：" + tree.text);
    if (tree.groups > 0) ok("树形出现 " + tree.groups + " 个分组，首组=" + tree.first);
    else bad("树形没有分组");
    if (tree.kidsOpen === 0) ok("分组默认收起（0 个子项）");
  }

  // 点组头展开
  const expand = await evaluate(`
    (async () => {
      const hd = document.querySelector('.thd');
      if(!hd) return {err:'no thd'};
      hd.click();
      await new Promise(r => setTimeout(r, 1000));
      const g = document.querySelector('.tgrp.open');
      return { open: !!g, items: g ? g.querySelectorAll('.item').length : 0 };
    })()
  `, true);
  if (expand.err) bad("点组头失败：" + expand.err);
  else if (!expand.open) bad("点组头没展开");
  else ok("点组头展开出 " + expand.items + " 项");

  // 方向键上下：左栏条目高亮（.item.sel）要跟着 cur 走
  const arrowFlat = await evaluate(`
    (async () => {
      const b = document.getElementById('btnListMode');
      if (b && b.textContent.includes('树形')) { b.click(); await new Promise(r => setTimeout(r, 800)); }
      const before = cur;
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', code: 'ArrowDown', bubbles: true }));
      await new Promise(r => setTimeout(r, 600));
      const afterDown = { cur, sel: [...document.querySelectorAll('#list .item.sel')].map(e => +e.dataset.i), want: view[cur] ? view[cur].i : null };
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', code: 'ArrowUp', bubbles: true }));
      await new Promise(r => setTimeout(r, 600));
      const afterUp = { cur, sel: [...document.querySelectorAll('#list .item.sel')].map(e => +e.dataset.i), want: view[cur] ? view[cur].i : null };
      return { before, n: view.length, afterDown, afterUp };
    })()
  `, true);
  if (arrowFlat.n < 2) {
    ok("条目不足 2 个，方向键高亮检查跳过");
  } else if (arrowFlat.afterDown.sel.length === 1 && arrowFlat.afterDown.sel[0] === arrowFlat.afterDown.want
             && arrowFlat.afterUp.cur === arrowFlat.before) {
    ok("方向键↓ 后左栏高亮跟到 cur=" + arrowFlat.afterDown.cur + "，↑ 回到 " + arrowFlat.afterUp.cur);
  } else {
    bad("方向键后左栏高亮没跟：down sel=" + JSON.stringify(arrowFlat.afterDown.sel) + " want=" + arrowFlat.afterDown.want
        + " up cur=" + arrowFlat.afterUp.cur + " before=" + arrowFlat.before);
  }

  // 树形模式下按方向键：当前条所在分组要自动展开，条目高亮在
  const arrowTree = await evaluate(`
    (async () => {
      const b = document.getElementById('btnListMode');
      if (b && b.textContent.includes('平铺')) { b.click(); await new Promise(r => setTimeout(r, 900)); }
      const before = cur;
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', code: 'ArrowDown', bubbles: true }));
      await new Promise(r => setTimeout(r, 700));
      const selEl = document.querySelector('#list .item.sel');
      return {
        mode: LISTMODE, before, cur,
        selCount: document.querySelectorAll('#list .item.sel').length,
        selI: selEl ? +selEl.dataset.i : null, want: view[cur] ? view[cur].i : null,
        hasGrpSel: !!document.querySelector('.tgrp.has-sel'),
        selVisible: selEl ? selEl.getBoundingClientRect().height > 0 : false,
      };
    })()
  `, true);
  if (arrowTree.selCount === 1 && arrowTree.selI === arrowTree.want && arrowTree.selVisible && arrowTree.hasGrpSel) {
    ok("树形模式方向键：分组展开、高亮跟随 cur=" + arrowTree.cur);
  } else {
    bad("树形模式方向键高亮/展开没跟上：" + JSON.stringify(arrowTree));
  }

  // 缩略图是不是封面（尺寸 320 附近）
  const thumb = await evaluate(`
    (() => {
      const im = document.querySelector('#list img');
      return im ? { src: im.getAttribute('src') || '', w: im.naturalWidth, h: im.naturalHeight } : null;
    })()
  `);
  if (!thumb) bad("列表没有缩略图");
  else if (!decodeURIComponent(thumb.src).includes("缩略图")) bad("缩略图不是封面（src=" + decodeURIComponent(thumb.src).slice(0, 90) + "）");
  else ok("缩略图走封面接口 " + thumb.w + "x" + thumb.h);

  ws.close();
  p.kill();

  console.log("-".repeat(56));
  if (FAIL.length) {
    console.log("  没通过 " + FAIL.length + " 项：");
    for (const f of FAIL) console.log("    · " + f);
    process.exit(1);
  }
  console.log("  全部通过");
}

main().catch((e) => { console.error(e); process.exit(1); });
