/* v2 增量界面
 *
 * 为什么单独一个文件：app.js 已经 1800 行，往里面继续塞容易碰坏现有逻辑。
 * 这里只做四件事 —— 实例、整合包、体检、CurseForge——
 * 全部靠后端新加的接口，不依赖 app.js 的内部状态。
 */
(function () {
  "use strict";

  // 版本标记：--selftest 用它确认 v2 脚本真的加载并执行了（而不是 404 或被 CSP 拦掉）
  window.__SMM_V2__ = "2.0.11";

  var q = function (s, r) { return (r || document).querySelector(s); };
  var qa = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function fmtSize(n) {
    n = Number(n || 0);
    if (n >= 1073741824) return (n / 1073741824).toFixed(2) + " GB";
    if (n >= 1048576) return (n / 1048576).toFixed(1) + " MB";
    if (n >= 1024) return (n / 1024).toFixed(0) + " KB";
    return n + " B";
  }

  /* ---------- 桥接 ---------- */
  var _ready = null;
  function apiReady() {
    if (_ready) return _ready;
    _ready = new Promise(function (res) {
      if (window.pywebview && window.pywebview.api) return res();
      window.addEventListener("pywebviewready", function () { res(); }, { once: true });
      var n = 0;
      var t = setInterval(function () {
        n++;
        if (window.pywebview && window.pywebview.api) { clearInterval(t); res(); }
        else if (n > 150) { clearInterval(t); res(); }
      }, 100);
    });
    return _ready;
  }

  function call(m) {
    var args = Array.prototype.slice.call(arguments, 1);
    return apiReady().then(function () {
      var bridge = window.pywebview && window.pywebview.api;
      if (!bridge || typeof bridge[m] !== "function") {
        return { ok: false, error: "接口 " + m + " 不存在（后端没更新？）" };
      }
      return bridge[m].apply(bridge, args).then(function (r) { return r; }, function (e) {
        return { ok: false, error: String((e && e.message) || e) };
      });
    });
  }

  function toast(msg, kind) {
    var box = q("#toasts");
    if (!box) return;
    var el = document.createElement("div");
    el.className = "toast" + (kind ? " " + kind : "");
    el.textContent = msg;
    box.appendChild(el);
    setTimeout(function () {
      el.classList.add("out");
      setTimeout(function () { el.remove(); }, 240);
    }, kind === "err" ? 5200 : 3200);
  }

  /* ============================================================
   * 实例
   * ============================================================ */
  var instState = { items: [], active: "default", loaded: false };

  function renderInstances() {
    var box = q("#v2-instances");
    if (!box) return;
    box.innerHTML = '<div class="v2-stack"><div class="v2-card"><h3>正在读取实例…</h3></div></div>';
    call("inst_list").then(function (r) {
      if (!r || !r.ok) {
        box.innerHTML = '<div class="v2-card"><h3>读不到实例列表</h3><p class="v2-sub">' +
          esc((r && r.error) || "未知错误") + "</p></div>";
        return;
      }
      instState.items = r.instances || [];
      instState.active = r.active || "default";
      instState.loaded = true;
      paintInstances(box);
      var nav = q("#nav-inst-count");
      if (nav) nav.textContent = String(instState.items.length);
    });
  }

  function paintInstances(box) {
    var cur = instState.items.filter(function (i) { return i.id === instState.active; })[0] || {};
    var rows = instState.items.map(function (i) {
      var isActive = i.id === instState.active;
      var locked = !!i.locked;
      return '' +
        '<div class="v2-row' + (isActive ? " is-active" : "") + '">' +
          '<div class="v2-grow">' +
            '<div class="v2-name">' + esc(i.name || i.id) +
              (isActive ? ' <span class="badge ok">当前</span>' : "") +
              (locked ? ' <span class="badge">内置</span>' : "") +
            "</div>" +
            '<div class="v2-meta">' +
              esc(i.note || (i.mods_path ? i.mods_path : "使用游戏目录下的 Mods")) +
              "　·　启用 " + (i.enabled || 0) + " / 共 " + ((i.enabled || 0) + (i.disabled || 0)) +
            "</div>" +
          "</div>" +
          '<div class="v2-acts">' +
            (isActive ? "" : '<button class="btn sm" data-inst-act="' + esc(i.id) + '">切换</button>') +
            (isActive ? '<button class="btn sm primary" data-inst-launch="' + esc(i.id) + '">启动游戏</button>' : "") +
            '<button class="btn ghost sm" data-inst-dup="' + esc(i.id) + '">复制</button>' +
            (i.id === "default" ? "" : '<button class="btn ghost sm" data-inst-rename="' + esc(i.id) + '">改名</button>') +
            (i.id === "default" ? "" : '<button class="btn danger sm" data-inst-del="' + esc(i.id) + '">删除</button>') +
          "</div>" +
        "</div>";
    }).join("");

    box.innerHTML = '' +
      '<div class="v2-stack">' +

        '<div class="v2-card">' +
          "<h3>当前实例：" + esc(cur.name || "默认") + "</h3>" +
          '<p class="v2-sub">每个实例是一套独立的 Mods 目录。换整合方案时切一下就行，互不干扰；' +
            "启动游戏会带上 <code>--mods-path</code>，所以不用来回搬文件。</p>" +
          '<div class="v2-form">' +
            '<input class="input" id="v2-inst-name" placeholder="新实例名字，例如「SVE 原味」" maxlength="40" />' +
            '<label class="v2-check"><input type="checkbox" id="v2-inst-clone" /> 从当前实例复制一份</label>' +
            '<button class="btn primary" id="v2-inst-create">新建实例</button>' +
          "</div>" +
        "</div>" +

        '<div class="v2-card">' +
          "<h3>全部实例<span class=\"badge\">" + instState.items.length + "</span></h3>" +
          '<p class="v2-sub">「默认」用的是游戏目录自带的 Mods，其余实例都放在配置文件旁边。</p>' +
          '<div class="v2-list">' + (rows || '<div class="v2-hint">还没有实例</div>') + "</div>" +
        "</div>" +

      "</div>";

    var nameEl = q("#v2-inst-name");
    var cloneEl = q("#v2-inst-clone");
    var btn = q("#v2-inst-create");
    if (btn) btn.addEventListener("click", function () {
      var name = (nameEl.value || "").trim();
      if (!name) { toast("先给实例起个名字", "err"); nameEl.focus(); return; }
      btn.disabled = true;
      call("inst_create", name, cloneEl.checked ? instState.active : "", "").then(function (r) {
        btn.disabled = false;
        if (r && r.ok) { toast("实例「" + name + "」建好了", "ok"); renderInstances(); }
        else toast((r && r.error) || "建实例失败", "err");
      });
    });

    qa("[data-inst-act]", box).forEach(function (b) {
      b.addEventListener("click", function () {
        call("inst_switch", b.getAttribute("data-inst-act")).then(function (r) {
          if (r && r.ok) { toast("已切换实例", "ok"); renderInstances(); refreshModsQuiet(); }
          else toast((r && r.error) || "切换失败", "err");
        });
      });
    });

    qa("[data-inst-launch]", box).forEach(function (b) {
      b.addEventListener("click", function () {
        call("inst_launch", b.getAttribute("data-inst-launch")).then(function (r) {
          if (r && r.ok) toast("游戏已启动", "ok");
          else if (r && r.need_smapi) toast("还没装 SMAPI，先用原版启动器跑不了 Mod", "err");
          else toast((r && r.error) || "启动失败", "err");
        });
      });
    });

    qa("[data-inst-dup]", box).forEach(function (b) {
      b.addEventListener("click", function () {
        var nm = prompt("复制成什么名字？", "副本");
        if (!nm) return;
        call("inst_duplicate", b.getAttribute("data-inst-dup"), nm).then(function (r) {
          if (r && r.ok) { toast("复制好了", "ok"); renderInstances(); }
          else toast((r && r.error) || "复制失败", "err");
        });
      });
    });

    qa("[data-inst-rename]", box).forEach(function (b) {
      b.addEventListener("click", function () {
        var id = b.getAttribute("data-inst-rename");
        var old = (instState.items.filter(function (i) { return i.id === id; })[0] || {}).name || "";
        var nm = prompt("改成什么名字？", old);
        if (!nm) return;
        call("inst_rename", id, nm).then(function (r) {
          if (r && r.ok) { toast("改好了", "ok"); renderInstances(); }
          else toast((r && r.error) || "改名失败", "err");
        });
      });
    });

    qa("[data-inst-del]", box).forEach(function (b) {
      b.addEventListener("click", function () {
        var id = b.getAttribute("data-inst-del");
        if (!confirm("删除这个实例？它自己的 Mods 会被移到回收目录（不会立刻删文件）。")) return;
        call("inst_delete", id, false).then(function (r) {
          if (r && r.ok) { toast("已删除，文件在 .trash 里", "ok"); renderInstances(); }
          else toast((r && r.error) || "删除失败", "err");
        });
      });
    });
  }

  function refreshModsQuiet() {
    if (typeof window.refreshMods === "function") { window.refreshMods(); return; }
    if (typeof window.loadMods === "function") { window.loadMods(); }
  }

  /* ============================================================
   * 整合包
   * ============================================================ */
  var packPreview = null;

  function renderPacks() {
    var box = q("#v2-packs");
    if (!box) return;
    box.innerHTML = '' +
      '<div class="v2-stack">' +

        '<div class="v2-card">' +
          "<h3>导出一份整合包</h3>" +
          '<p class="v2-sub">导出当前实例的启用列表，得到一个 <code>.smmpack</code>（其实就是 zip）。' +
            "默认只带清单和 Nexus ID，几百 KB —— 别人导入后按 ID 自动下载。" +
            "勾上「连文件一起打包」会变成几个 GB，但对方没有 Nexus 账号也能装。</p>" +
          '<div class="v2-form">' +
            '<input class="input" id="v2-pack-name" placeholder="整合包名字，例如「SVE 完整包」" maxlength="60" />' +
            '<label class="v2-check"><input type="checkbox" id="v2-pack-full" /> 连文件一起打包</label>' +
            '<label class="v2-check"><input type="checkbox" id="v2-pack-dis" /> 包含已禁用的</label>' +
            '<button class="btn primary" id="v2-pack-export">导出</button>' +
          "</div>" +
          '<div id="v2-pack-export-note" class="v2-hint" style="margin-top:10px">' +
            "<b>提示：</b>大包导出时会卡几秒到几分钟，进度在「下载」页能看到。" +
          "</div>" +
        "</div>" +

        '<div class="v2-card">' +
          "<h3>导入整合包</h3>" +
          '<p class="v2-sub">选一个 <code>.smmpack</code> 或别人给的 zip，先看清楚它会动什么，再决定装不装。</p>' +
          '<div class="v2-form">' +
            '<button class="btn" id="v2-pack-pick">选择整合包…</button>' +
            '<label class="v2-check"><input type="checkbox" id="v2-pack-only" checked /> 只装缺的（已有的跳过）</label>' +
          "</div>" +
          '<div id="v2-pack-preview" style="margin-top:12px"></div>' +
        "</div>" +

      "</div>";

    var expBtn = q("#v2-pack-export");
    expBtn.addEventListener("click", function () {
      var name = (q("#v2-pack-name").value || "").trim();
      var full = q("#v2-pack-full").checked;
      var dis = q("#v2-pack-dis").checked;
      expBtn.disabled = true;
      expBtn.textContent = "导出中…";
      call("modpack_export", name, full, dis).then(function (r) {
        expBtn.disabled = false;
        expBtn.textContent = "导出";
        if (r && r.ok) {
          var t = (r.task && r.task.result) || {};
          toast("导出完成：" + (t.path || "").split(/[\\/]/).pop() + "（" + fmtSize(t.size) + "）", "ok");
          q("#v2-pack-export-note").innerHTML =
            "<b>已导出：</b>" + esc(t.path || "") + "<br>包含 " + (t.mods || 0) + " 个模组" +
            (t.files ? "、" + t.files + " 个文件" : "") +
            ((t.warnings && t.warnings.length) ?
              '<div style="margin-top:8px;color:#ffcf70"><b>注意：</b><br>' +
              t.warnings.map(function (w) { return esc(w); }).join("<br>") + "</div>" : "");
        } else if (r && r.cancelled) {
          /* 用户在保存框点了取消 */
        } else {
          toast((r && r.error) || "导出失败", "err");
          var tr = (r && r.task && r.task.result) || {};
          var ew = (r && r.warnings) || tr.warnings || [];
          if (ew.length) {
            q("#v2-pack-export-note").innerHTML = '<div style="color:#ff8f80"><b>导出失败：</b>' +
              esc((r && r.error) || "") + (tr.limits ? "" : "") + "<br>" +
              ew.map(function (w) { return esc(w); }).join("<br>") + "</div>";
          }
        }
      });
    });

    q("#v2-pack-pick").addEventListener("click", function () {
      call("modpack_pick").then(function (r) {
        if (!r) return;
        if (r.cancelled) return;
        if (!r.ok) { toast(r.error || "读不了这个整合包", "err"); return; }
        packPreview = r;
        paintPackPreview(r);
      });
    });

    if (packPreview) paintPackPreview(packPreview);
  }

  function packSourceLabel(m, hasFiles) {
    var cf = Number(m.cf_id || 0);
    var cff = Number(m.cf_file_id || 0);
    if (String(m.source || "") === "curseforge" && cf > 0) {
      return "CurseForge #" + cf + (cff ? " / 文件 " + cff : "");
    }
    if (Number(m.nexus_id || 0) > 0) return "Nexus #" + m.nexus_id;
    if (cf > 0) return "CurseForge #" + cf + (cff ? " / 文件 " + cff : "");
    return hasFiles ? "无来源 ID（用包内文件）" : "无来源 ID（无法自动下载）";
  }

  function packIssueHtml(r) {
    var out = "";
    var issues = (r.report && r.report.issues) || [];
    var errors = r.errors || [];
    var missing = issues.filter(function (i) { return i.kind === "missing_dependency"; });
    var optional = issues.filter(function (i) { return i.kind === "missing_optional"; });
    var other = issues.filter(function (i) {
      return i.kind !== "missing_dependency" && i.kind !== "missing_optional" &&
        (i.severity === "error" || i.severity === "warn");
    });
    var warns = (r.warnings || []).filter(function (w) {
      return String(w).indexOf("缺少前置：") !== 0;
    });
    if (errors.length) {
      out += '<div class="v2-hint" style="color:#ff8f80;margin-top:8px"><b>清单错误（这些条目不会导入）：</b><br>' +
        errors.map(function (e) { return esc(e); }).join("<br>") + "</div>";
    }
    if (missing.length) {
      out += '<div class="v2-hint" style="color:#ff8f80;margin-top:8px"><b>缺少前置（' + missing.length + '）：</b><br>' +
        missing.map(function (i) { return esc(i.detail || ((i.mods || []).join("、") + " 需要 " + (i.missing || ""))); }).join("<br>") + "</div>";
    }
    if (optional.length) {
      out += '<div class="v2-hint" style="margin-top:8px"><b>可选联动没装（不影响运行）：</b><br>' +
        optional.map(function (i) { return esc(i.detail || i.missing || ""); }).join("<br>") + "</div>";
    }
    if (other.length) {
      out += '<div class="v2-hint" style="color:#ffcf70;margin-top:8px"><b>依赖/冲突提示：</b><br>' +
        other.map(function (i) { return esc(i.detail || i.title || ""); }).join("<br>") + "</div>";
    }
    if (warns.length) {
      out += '<div class="v2-hint" style="color:#ffcf70;margin-top:8px"><b>注意：</b><br>' +
        warns.map(function (w) { return esc(w); }).join("<br>") + "</div>";
    }
    return out;
  }

  function packRunHtml(t) {
    var r = (t && t.result) || {};
    var status = String(r.status || (t && t.status === "error" ? "error" : (t && t.status) || ""));
    var title = status === "ok" ? "导入完成" : status === "partial" ? "导入部分完成" :
      status === "cancelled" ? "导入已取消" : "导入失败";
    var installed = r.installed || [];
    var skipped = r.skipped || [];
    var pending = r.pending || [];
    var errors = r.errors || [];
    var missing = r.missing_dependencies || [];
    var warnings = r.warnings || [];
    var skipText = { already: "已装且不是旧版本，跳过", disabled: "清单里是禁用状态，跳过" };
    var h = '<div class="v2-card" style="background:var(--bg-2)"><h3>' + title + "</h3>" +
      '<p class="v2-sub">' +
        (r.meta && r.meta.name ? "整合包 " + esc(r.meta.name) + "　·　" : "") +
        "直接安装 " + installed.length + " 个 · 跳过 " + skipped.length + " 个 · 排队下载 " + pending.length +
        " 个 · 缺前置 " + missing.length + " 个 · 错误 " + errors.length + " 条" +
      "</p>";
    if (errors.length) {
      h += '<div class="v2-hint" style="color:#ff8f80"><b>错误：</b><br>' +
        errors.map(function (e) { return esc(e); }).join("<br>") + "</div>";
    }
    if (missing.length) {
      h += '<div class="v2-hint" style="color:#ff8f80"><b>缺少前置：</b><br>' +
        missing.map(function (m) { return esc(m.detail || ((m.mod || "") + " 需要 " + (m.missing || ""))); }).join("<br>") + "</div>";
    }
    if (installed.length) {
      h += '<div class="v2-hint" style="margin-top:8px"><b>已处理：</b><br>' +
        installed.map(function (i) {
          var tag = "";
          if (i.updated) tag += "（由 " + (i.previous_version || "旧版") + " 更新）";
          if (i.state_updated || i.enabled_changed) {
            tag += "（启停已按清单调整为" + (i.enabled ? "启用" : "禁用") + "）";
          }
          return esc((i.name || i.folder || "?") + (i.version ? " v" + i.version : "") + tag);
        }).join("<br>") + "</div>";
    }
    if (pending.length) {
      h += '<div class="v2-hint" style="margin-top:8px"><b>已加入下载队列（进度见「下载」页）：</b><br>' +
        pending.map(function (p) {
          return esc((p.name || p.folder || "?") + (p.version ? " v" + p.version : "") +
            " · " + packSourceLabel(p, !!r.has_files));
        }).join("<br>") + "</div>";
    }
    if (skipped.length) {
      h += '<div class="v2-hint" style="margin-top:8px"><b>已跳过：</b><br>' +
        skipped.map(function (s) {
          return esc((s.name || s.folder || "?") + " — " + (skipText[s.reason] || s.reason || "已存在"));
        }).join("<br>") + "</div>";
    }
    if (warnings.length) {
      h += '<div class="v2-hint" style="color:#ffcf70;margin-top:8px"><b>提示：</b><br>' +
        warnings.map(function (w) { return esc(w); }).join("<br>") + "</div>";
    }
    if (!installed.length && !pending.length && !errors.length && !skipped.length && !missing.length) {
      h += '<div class="v2-hint">没有需要处理的条目。</div>';
    }
    h += '<div class="v2-hint" style="margin-top:10px">回「我的 Mod」刷新即可看到最新状态。</div></div>';
    return h;
  }

  function pollPackTask(taskId, host) {
    var tries = 0;
    function tick() {
      call("task_status", taskId).then(function (st) {
        if (!host || !host.isConnected) return;
        var t = st && st.ok ? st.task : null;
        if (!t) {
          host.innerHTML = '<div class="v2-hint" style="color:#ff8f80">读取导入结果失败：' +
            esc((st && st.error) || "任务不存在") + "</div>";
          return;
        }
        if (["queued", "running", "waiting"].indexOf(t.status) >= 0 && tries < 2400) {
          tries++;
          host.innerHTML = '<div class="v2-hint">正在导入… ' + esc(t.sub && t.sub.label ? t.sub.label : "") + "</div>";
          setTimeout(tick, 500);
          return;
        }
        if (["queued", "running", "waiting"].indexOf(t.status) >= 0) {
          host.innerHTML = '<div class="v2-hint">导入仍在进行，请到「下载」页查看进度。</div>';
          return;
        }
        host.innerHTML = packRunHtml(t);
        var finalStatus = t.result && t.result.status;
        if (t.status === "ok") {
          toast(finalStatus === "partial" ? "导入完成，但有部分条目需要注意" : "导入完成", "ok");
        } else if (t.status === "error") {
          toast(t.error || "导入失败", "err");
        }
      });
    }
    tick();
  }

  function paintPackPreview(r) {
    var host = q("#v2-pack-preview");
    if (!host) return;
    var meta = r.meta || {};
    var st = r.stats || {};
    var rows = (r.mods || []).map(function (m) {
      var cls = "v2-st-" + (m.state || "missing");
      var label = m.state === "installed" ? "已装" : m.state === "outdated" ? "版本旧" : "缺";
      var localOn = m.state === "missing" ? "—" : (m.local_enabled ? "启用" : "禁用");
      if (m.state !== "missing" && m.enabled_mismatch) localOn += "（与清单不同）";
      return "<tr>" +
        "<td>" + esc(m.name || m.unique_id || m.folder) + "</td>" +
        '<td class="' + cls + '">' + label + "</td>" +
        "<td>" + esc(packSourceLabel(m, !!r.has_files)) + "</td>" +
        "<td>" + (m.enabled ? "启用" : "禁用") + "</td>" +
        "<td>" + esc(localOn) + "</td>" +
        "<td>" + esc(m.version || "") + " / " + esc(m.local_version || "—") + "</td>" +
        "</tr>";
    }).join("");
    var disabledStat = st.disabled_local ?
      '<div class="v2-stat warn"><div class="v2-k">本地禁用</div><div class="v2-v">' + st.disabled_local + "</div></div>" : "";

    host.innerHTML = '' +
      '<div class="v2-card" style="background:var(--bg-2)">' +
        "<h3>" + esc(meta.name || "整合包") + "</h3>" +
        '<p class="v2-sub">' +
          (meta.author ? "作者 " + esc(meta.author) + "　·　" : "") +
          "创建于 " + esc(meta.created_text || "") + "　·　" +
          (r.has_files ? "含完整文件" : "只有清单") +
        "</p>" +
        '<div class="v2-stats">' +
          '<div class="v2-stat"><div class="v2-k">总数</div><div class="v2-v">' + (st.total || 0) + "</div></div>" +
          '<div class="v2-stat good"><div class="v2-k">已装</div><div class="v2-v">' + (st.installed || 0) + "</div></div>" +
          '<div class="v2-stat warn"><div class="v2-k">版本旧</div><div class="v2-v">' + (st.outdated || 0) + "</div></div>" +
          '<div class="v2-stat bad"><div class="v2-k">缺</div><div class="v2-v">' + (st.missing || 0) + "</div></div>" +
          disabledStat +
        "</div>" +
        packIssueHtml(r) +
        '<div class="v2-form" style="margin-top:12px">' +
          '<button class="btn primary" id="v2-pack-do">导入这份</button>' +
          '<button class="btn ghost" id="v2-pack-cancel">不用了</button>' +
          '<span style="font-size:11.5px;color:var(--text-mute)">' +
            (r.has_files ? "会直接解压到当前实例" : "缺的会按来源 ID 排队下载") +
          "</span>" +
        "</div>" +
        '<div class="v2-scroll" style="margin-top:12px"><table class="v2-table">' +
          "<thead><tr><th>模组</th><th>状态</th><th>来源</th><th>清单启停</th><th>本地启停</th><th>包内 / 本地版本</th></tr></thead>" +
          "<tbody>" + (rows || '<tr><td colspan="6">清单是空的</td></tr>') + "</tbody>" +
        "</table></div>" +
      "</div>";

    q("#v2-pack-cancel").addEventListener("click", function () {
      packPreview = null;
      host.innerHTML = "";
    });

    q("#v2-pack-do").addEventListener("click", function () {
      var only = q("#v2-pack-only").checked;
      var b = q("#v2-pack-do");
      b.disabled = true;
      b.textContent = "导入中…";
      call("modpack_import", r.path, only).then(function (res) {
        if (res && res.ok && res.task && res.task.id) {
          toast("开始导入，结果会显示在这里", "ok");
          packPreview = null;
          host.innerHTML = '<div class="v2-hint">已提交导入任务，正在处理…</div>';
          pollPackTask(res.task.id, host);
        } else {
          b.disabled = false;
          b.textContent = "导入这份";
          toast((res && res.error) || "导入失败", "err");
        }
      });
    });
  }

  /* ============================================================
   * 体检
   * ============================================================ */
  function renderHealth(deep) {
    var box = q("#v2-health");
    if (!box) return;
    box.innerHTML = '<div class="v2-card"><h3>正在检查…</h3><p class="v2-sub">扫 manifest、比版本、查文件覆盖</p></div>';
    call("mods_analyze", !!deep).then(function (r) {
      if (!r || !r.ok) {
        box.innerHTML = '<div class="v2-card"><h3>检查失败</h3><p class="v2-sub">' +
          esc((r && r.error) || "") + "</p></div>";
        return;
      }
      paintHealth(box, r.report || {}, r.total || 0);
    });
  }

  function paintHealth(box, rep, total) {
    var counts = rep.counts || {};
    var health = Number(rep.health == null ? 100 : rep.health);
    var ringCls = health >= 85 ? "good" : health >= 60 ? "" : "bad";
    var issues = rep.issues || [];
    var sevName = { error: "错误", warn: "警告", info: "提示" };

    var groups = { error: [], warn: [], info: [] };
    issues.forEach(function (i) { (groups[i.severity] || groups.info).push(i); });

    function issueHtml(i) {
      return '<div class="v2-issue sev-' + esc(i.severity) + '">' +
        '<div class="v2-issue-body">' +
          '<div class="v2-issue-title">' + esc(i.title || "") + "</div>" +
          '<div class="v2-issue-detail">' + esc(i.detail || "") + "</div>" +
          (i.folders && i.folders.length
            ? '<div class="v2-issue-folders">' + i.folders.map(function (f) {
                return '<span class="badge">' + esc(f) + "</span>";
              }).join(" ") + "</div>"
            : "") +
          (i.action_hint ? '<div class="v2-issue-folders">→ ' + esc(i.action_hint) + "</div>" : "") +
        "</div>" +
      "</div>";
    }

    var sections = "";
    ["error", "warn", "info"].forEach(function (sev) {
      if (!groups[sev].length) return;
      sections += '<div class="v2-card"><h3>' + sevName[sev] +
        '<span class="badge ' + (sev === "error" ? "err" : sev === "warn" ? "warn" : "info") + '">' +
        groups[sev].length + "</span></h3>" +
        '<div class="v2-list">' + groups[sev].map(issueHtml).join("") + "</div></div>";
    });

    box.innerHTML = '' +
      '<div class="v2-stack">' +
        '<div class="v2-card">' +
          '<div class="v2-health-head">' +
            '<div class="v2-ring ' + ringCls + '" style="--p:' + Math.max(0, Math.min(100, health)) + '">' +
              "<span>" + health + "</span>" +
            "</div>" +
            "<div>" +
              "<h3>健康度 " + health + " / 100</h3>" +
              '<p class="v2-sub" style="margin-bottom:0">共 ' + total +
              ' 个模组；错误 ' + (counts.error || 0) + " 个、警告 " + (counts.warn || 0) +
              " 个、提示 " + (counts.info || 0) + " 个。</p>" +
            "</div>" +
          "</div>" +
          '<div class="v2-form">' +
            '<button class="btn" id="v2-health-re">重新检查</button>' +
            '<button class="btn ghost" id="v2-health-deep">深度检查（含文件覆盖）</button>' +
          "</div>" +
          '<div class="v2-hint" style="margin-top:10px">' +
            "<b>深度检查</b>会真的去列每个模组的文件，能查出「两个 Mod 都改了同一张图」这种冲突，" +
            "但 Mod 多的时候要等十几秒。" +
          "</div>" +
        "</div>" +
        (sections || '<div class="v2-card"><h3>没有发现问题</h3>' +
          '<p class="v2-sub">依赖齐、版本够、没有互相覆盖。可以放心开游戏。</p></div>') +
      "</div>";

    q("#v2-health-re").addEventListener("click", function () { renderHealth(false); });
    q("#v2-health-deep").addEventListener("click", function () { renderHealth(true); });

    var nav = q("#nav-health-count");
    if (nav) nav.textContent = String((counts.error || 0) + (counts.warn || 0));
  }

  /* ============================================================
   * 接管 switchView
   * ============================================================ */
  var META = {
    instances: ["实例", "并用多套 Mod 方案，随时切换"],
    packs: ["整合包", "导出整套配置，或导入别人做好的"],
    health: ["体检", "依赖、版本与文件冲突检查"],
  };

  function hookSwitch() {
    if (typeof window.switchView !== "function") {
      setTimeout(hookSwitch, 120);
      return;
    }
    var orig = window.switchView;
    window.switchView = function (name) {
      var r = orig.apply(this, arguments);
      if (META[name]) {
        var t = q("#view-title"), s = q("#view-sub");
        if (t) t.textContent = META[name][0];
        if (s) s.textContent = META[name][1];
      }
      try {
        if (name === "instances") renderInstances();
        else if (name === "packs") renderPacks();
        else if (name === "health") renderHealth(false);
      } catch (e) {
        console.error("[v2]", e);
      }
      return r;
    };
  }

  /* 启动：把侧边栏计数先填上，不打扰用户 */
  function boot() {
    hookSwitch();
    apiReady().then(function () {
      call("inst_list").then(function (r) {
        var nav = q("#nav-inst-count");
        if (nav && r && r.ok) nav.textContent = String((r.instances || []).length);
      });
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
