(() => {
  "use strict";
  const {el, api, identifier, notice, button, field, anchor, copyText, localTime, table} = window.Creative;
  const root = "/research/api/";
  const workspace = document.getElementById("workspace");
  const toolbar = document.getElementById("toolbar");
  const nav = document.getElementById("research-nav");
  const logout = document.getElementById("logout");
  const connection = document.getElementById("connection");
  const environments={"/formal":"正式实验 · 真实生图","/rehearsal":"正式实验 · 模拟生图","/sim":"内部测试 · 模拟生图","/live":"内部测试 · 真实生图"};
  const rehearsal = Creative.mount === "/rehearsal";
  const formalCohort = Creative.mount === "/formal" || rehearsal;
  const modes = formalCohort ? {formal:"正式实验"} : Creative.mount ? {pilot:"内部测试"} : {pilot: "预试", formal: "正式"};
  const pages = {overview: "运行概览", protocol: "方案与招募", people: "参与者数据", analysis: "盲评与分析"};
  const imageNames = {
    queued:"排队中", sending:"提交中", poll:"生成中", download:"保存中", held:"等待恢复", uncertain:"待核对", done:"已保存", review:"内容审核",held_failure:"重试用尽",withdrawn:"已退出",
    pending: "尚未进入", not_configured: "插件未接入", no_complete_text: "文字未完成",
    provider_unavailable: "插件不可用", ready: "待生成", generating: "生成中", available: "待选图",
    failed: "生成失败", selected: "已选图", skipped_by_participant: "主动跳过",
  };
  const stageDurations = {
    main_brief: "阅读简报参考时长", main_draft: "独立原稿", main_edit: "编辑定稿",
    timing_suggestion: "建议阅读", timing_ideas: "两条构思", timing_final: "视觉提案",
  };
  let mode = formalCohort ? "formal" : "pilot";
  let page = "overview";
  let protocolSection = "overview";
  let revision = "";
  let health = null;
  let settings = null;
  let overview = null;
  let analysis = null;
  let config = null;
  let editingInput = false;
  let draftPending = false;
  let busy = false;
  let loading = false;
  let loadGeneration = 0;
  const pageCache = new Map();
  let invitations = [];
  let invitationOffset = 0;
  let selectedPerson = null;
  let listPosition = 0;
  const filter = {text: "", group: "", phase: ""};

  const p = (value, className = "") => el("p", {class: className}, value);
  const card = (...children) => el("section", {class: "card stack"}, children);
  const row = (...children) => el("div", {class: "button-row"}, children);
  const title = (value, note) => el("div", {class: "stack-sm"}, el("h2", {}, value), note && p(note, "hint"));
  const empty = (text) => p(text, "empty");
  const imgState = (value) => imageNames[value] || value || "—";
  const entryName = (value) => value === "early" ? "早期" : value === "late" ? "延后" : "—";
  const fnum = (value) => value == null ? "—" : Number(value).toFixed(3);
  const url = (name, withRevision = false) => root + mode + "/" + name +
    (withRevision && revision ? "?revision=" + encodeURIComponent(revision) : "");
  const capsule = (value, css = "") => el("span", {class: "pill " + css}, value);
  const releaseCode = (value) => value.release_code || value.version_code;

  function select(options, value, handler) {
    const control = el("select", {}, options.map(([key, caption]) => el("option", {value: key}, caption)));
    control.value = value;
    if (handler) control.addEventListener("change", () => handler(control.value, control));
    return control;
  }

  function setConnection(connected, text) {
    connection.className = "connection" + (connected ? "" : " offline");
    connection.replaceChildren(el("span", {class: "status-dot"}), text);
  }

  function resetConfig() {
    config = structuredClone(settings.saved_draft || settings.active?.protocol || settings.draft);
    editingInput = false;
  }

  async function transact(job, success, redraw = true) {
    if (busy) return;
    busy = true;
    ++loadGeneration;
    loading = false;
    pageCache.clear();
    workspace.setAttribute("aria-busy", "false");
    notice("");
    const active = document.activeElement;
    if (active instanceof HTMLButtonElement) active.disabled = true;
    try {
      const result = await job();
      if (typeof success === "function") await success(result);
      else if (success) notice(success);
      if (redraw) render();
    } catch (error) {
      if (error.status === 401) login();
      notice(error.message, "error");
    } finally {
      if (active instanceof HTMLButtonElement) active.disabled = false;
      busy = false;
    }
  }

  function useDashboard(payload) {
    health = payload.health;
    if (health.network.api_lab && page==="overview") {
      page="protocol";protocolSection="trials";setTimeout(()=>load(),0);
    }
    settings = payload.settings;
    revision = String(payload.revision || "");
    overview = payload.overview || null;
    analysis = payload.analysis || null;
    invitations = payload.invitations || [];
    invitationOffset = 0;
    if (settings.draft) resetConfig();
    logout.hidden = false;
  }

  async function load(change) {
    if (busy || draftPending) return;
    if (editingInput && ["creative-3r-v1","creative-2s-v1"].includes(config?.schema) && !confirm("离开会丢弃尚未保存的编辑，继续离开？")) return;
    editingInput=false;
    if (change) { selectedPerson=null; change(); }
    const generation = ++loadGeneration;
    const requestMode = mode, requestPage = page, requestRevision = revision;
    const key = requestMode + ":" + requestRevision + ":" + requestPage;
    const cached = pageCache.get(key);
    const showCached = (page === "overview" || page === "people") && cached && Date.now() - cached.at < 30000;
    loading = true;
    if (showCached) useDashboard(cached.value);
    else { health = settings = overview = analysis = null; }
    render();
    setConnection(true, showCached ? "正在刷新数据…" : "正在读取数据…");
    try {
      const path = root + requestMode + "/dashboard?page=" + requestPage +
        (requestRevision ? "&revision=" + encodeURIComponent(requestRevision) : "");
      const payload = await api(path);
      if (generation !== loadGeneration) return;
      useDashboard(payload);
      const entry = {value: payload, at: Date.now()};
      pageCache.set(key, entry);
      pageCache.set(mode + ":" + revision + ":" + page, entry);
      loading = false;
      render();
      setConnection(true, health.network.admin_url ? "服务器已连接" : "电脑预览服务已连接");
    } catch (error) {
      if (generation !== loadGeneration) return;
      loading = false;
      workspace.setAttribute("aria-busy", "false");
      if (error.status === 401) login();
      else { setConnection(false, "读取失败，可点击刷新重试"); notice(error.message, "error"); }
    }
  }

  function login() {
    ++loadGeneration;
    loading = false;
    pageCache.clear();
    settings = null;
    health = null;
    nav.replaceChildren();
    toolbar.replaceChildren();
    logout.hidden = true;
    setConnection(false, "等待登录");
    const key = el("input", {type: "password", autocomplete: "current-password", required: true});
    const form = el("form", {class: "stack"}, el("h1", {}, "登录研究后台"),
      p(Creative.mount ? "双击电脑上的「登录在线研究后台.bat」即可登录并切换四个实验环境。也可使用本环境的独立访问密钥。" : "请输入研究后台访问密钥，可直接粘贴。", "subtle"),
      field("访问密钥", key), row(el("button", {class: "button primary", type: "submit"}, "登录"),
        button("显示密钥", (event) => {
          key.type = key.type === "password" ? "text" : "password";
          event.currentTarget.textContent = key.type === "password" ? "显示密钥" : "隐藏密钥";
        })));
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      try {
        await api(root + "login", {key: key.value.trim()});
        notice("");
        await load();
      } catch (error) {
        notice(error.message, "error");
      }
    });
    workspace.replaceChildren(el("section", {class: "card login-card"}, form));
  }

  function personalLink(invitation) {
    const net = health.network;
    const base = net.public_url || (net.admin_url ? new URL(net.admin_url).origin : null) || net.lan_url || net.local_url;
    const suffix = Creative.mount ? "/" : "/p/" + mode + "/";
    return base.replace(/\/$/, "") + suffix + "#invite=" + encodeURIComponent(invitation.token);
  }

  function showInvitation(invitation, caption = "个人邀请已生成") {
    const link = personalLink(invitation);
    const input = el("input", {type: "text", readonly: true, value: link, class: "mono", "aria-label": "个人邀请链接"});
    const close = () => { dialog.close(); dialog.remove(); };
    const dialog = el("dialog", {"aria-label": caption}, el("div", {class: "stack"},
      el("h2", {}, caption), p("版本 " + releaseCode(invitation), "mono"),
      p("参与编号 " + invitation.participant_code, "mono"), input,
      p(Creative.mount ? "只发给对应参与者。此链接只用于恢复已有编号和进度。" : "只发送给对应测试者。同一份链接用于同一次参与，重新打开会继续原记录；再次体验请生成另一份个人邀请。", "hint"),
      row(button("复制个人邀请链接", async () => {
        notice(await copyText(link) ? "已复制个人邀请链接。" : "请手动复制链接。");
      }, "primary"), button("关闭", close))));
    dialog.addEventListener("cancel", (event) => { event.preventDefault(); close(); });
    document.body.append(dialog);
    dialog.showModal();
  }

  function createPersonalInvitation() {
    return transact(() => api(url("invitations"), {revision: settings.active?.id}), (invitation) => {
      invitations = [invitation, ...invitations.filter((item) => item.id !== invitation.id)];
      invitationOffset = 0;
      showInvitation(invitation);
    });
  }

  function invitationPage(offset) {
    return transact(() => api(url("invitations") + "?revision=" + settings.active.id + "&offset=" + offset), (answer) => {
      invitations = answer.invitations;
      invitationOffset = offset;
    });
  }

  function recoverPerson(bundle) {
    const plan = bundle.recovery;
    if (!plan?.allowed) { notice(plan?.reason || "请刷新详情后再恢复。", "warn"); return; }
    const info = bundle.progress;
    const reason = el("textarea", {rows: 2, maxlength: 500, "aria-label": "恢复原因"});
    reason.value = "测试中断，协助参与者继续已保存的进度。";
    const close = () => { if (!busy) { dialog.close(); dialog.remove(); } };
    const confirm = button("确认恢复", async () => {
      await transact(() => api(url("person/" + info.id + "/recover"), {
        expected_serial: plan.expected_serial, reason: reason.value,
      }), (answer) => {
        selectedPerson = answer.person;
        overview = answer.overview;
        dialog.close(); dialog.remove();
        showInvitation(answer.invitation, "任务已恢复，发送此链接继续");
        notice("已恢复到“" + plan.phase_name + "”。原始记录保留，并标记了人工恢复。");
      });
    }, "primary");
    const dialog = el("dialog", {"aria-label": "恢复参与者任务"}, el("div", {class: "stack"},
      el("h2", {}, "恢复参与者任务"), p(info.participant_code + " · 版本 " + plan.version_code, "mono"),
      p("根据已保存记录，将回到“" + plan.phase_name + "”。"),
      p(plan.seconds_on_start ? "再次开始该阶段时可用 " + plan.seconds_on_start + " 秒，已保存内容会载入。" : "已完成内容与原分组保留。", "hint"),
      p("恢复前会保存完整状态快照，保留原有超时记录，并标记人工干预。已完成或主动退出的记录不会重新打开。", "hint"),
      field("恢复原因", reason), row(confirm, button("取消", close))));
    dialog.addEventListener("cancel", (event) => { event.preventDefault(); close(); });
    document.body.append(dialog);
    dialog.showModal();
  }

  function editQuotas() {
    if (loading || busy) return;
    const q = settings.quota;
    const modal = el("dialog", {"aria-label":"调整招募名额"});
    const message = p("", "hint");
    const error = el("p",{role:"alert",class:"notice error",hidden:true});
    const fields = {};
    const saveButton=el("button",{type:"submit",class:"button primary"},"保存名额");
    const close = () => { if (!busy) modal.close(); };
    const data = () => Object.fromEntries(Object.entries(fields).map(([g,f])=>[g,f.valueAsNumber]));
    function summary() {
      const next=data(), arms=["G1","G2"];
      const invalid=arms.find(g=>!fields[g].validity.valid);
      saveButton.disabled=!!invalid || arms.every(g=>next[g]===q.limits[g]);
      if(invalid){message.textContent=invalid+" 名额应为不低于 "+q.used[invalid]+" 的整数。";return;}
      const left=arms.map(g=>next[g]-q.used[g]);
      const right=left[0] && left[1] ? "两组等概率分配，一组满后只分到另一组。" :
        left[0]+left[1] ? "后续仅分到 "+(left[0]?"G1":"G2")+"。" : "已满额，停止发放新编号。";
      message.textContent="共 "+(next.G1+next.G2)+" 个名额，G1 还可招 "+left[0]+" 人，G2 还可招 "+left[1]+" 人。"+right+
        (settings.recruiting?"":" 当前已暂停新报名，修改后仍保持暂停。");
    }
    const form=el("form",{class:"stack"},el("h2",{},"调整招募名额"),
      p(environments[Creative.mount]+" · "+settings.active.release_code,"kicker"),
      p("填写每组累计领号上限。补招 2 人时，将原上限从 20 改为 22。退出和未完成的编号继续计数。","hint"),
      el("div",{class:"equal-columns"},["G1","G2"].map(g=>{
        const input=fields[g]=el("input",{name:g,type:"number",min:q.used[g],max:10000,step:1,
          value:q.limits[g],required:true,oninput:summary});
        return field(g+(g==="G1"?" · 先选起点":" · 先看首图"),input,"已领号 "+q.used[g]+" 人");
      })),message,error,row(saveButton,button("取消",close)));
    form.addEventListener("submit",async event=>{
      event.preventDefault();
      if (busy || saveButton.disabled) return;
      busy=true; saveButton.disabled=true; error.hidden=true;
      try {
        const saved=await api(url("settings"),{op:"quota",revision:q.revision,serial:q.serial,limits:data()});
        pageCache.clear();
        modal.close();
        notice("已保存名额，G1 共 "+saved.limits.G1+" 人，G2 共 "+saved.limits.G2+" 人。邀请网址保持不变。");
      } catch(e) {
        error.textContent=e.message;
        error.hidden=false;
        summary();
      } finally { busy=false; }
      if(!modal.open) await load();
    });
    modal.addEventListener("cancel",e=>{if (busy) e.preventDefault();});
    modal.addEventListener("close",()=>modal.remove());
    modal.append(form);document.body.append(modal);summary();modal.showModal();
  }

  function quotaHistory(q) {
    return el("details",{class:"panel"},el("summary",{},"名额调整记录 · "+q.history.length+" 次"),
      p("初始名额　G1 "+q.initial.G1+" 人，G2 "+q.initial.G2+" 人。","hint"),
      q.history.length ? table(["调整时间","G1 上限","G2 上限","调整时已领号 G1 / G2"],
        q.history.slice().reverse().map(x=>[localTime(x.changed),x.G1,x.G2,x.enrolled_G1+" / "+x.enrolled_G2])) : null);
  }

  function inviteCard() {
    const net = health.network;
    const publicMode = net.access === "pilot_tunnel" || net.access === "fixed";
    const pilotOnly = net.access === "pilot_tunnel" && mode === "formal";
    const verified = net.tunnel_status === "ready" && net.public_url;
    const label = publicMode
      ? verified ? (net.access === "fixed" ? "固定公网可访问" : "临时公网可访问")
        : (net.tunnel_status === "failed" ? "公网启动失败" : "公网未就绪")
      : net.lan_url ? "仅同一局域网" : "仅本机";
    const base = publicMode ? (verified || null) : net.lan_url;
    if (formalCohort) {
      const full = settings.full || (!!overview && overview.enrolled >= overview.cap);
      const href = new URL(settings.entry_path, net.public_url).href;
      const q=settings.quota;
      const switchEnrollment = async () => {
        if (busy || loading) return;
        await transact(() => api(url("settings"), {op:"recruiting", value:!settings.recruiting}), "", false);
        await load();
      };
      return card(title(rehearsal?"正式模拟 · 合作者体验":"正式招募 · 共用网址",
          rehearsal?"按正式流程随机分组，不调用付费接口。此网址仅供团队演练。":"确认同意后按领号顺序分配编号。再次打开进入原记录。"),
        row(button("调整招募名额",editQuotas),p("可继续招募　G1 "+q.remaining.G1+" 人　·　G2 "+q.remaining.G2+" 人","hint")),
        quotaHistory(q),
        p(full ? "名额已满，已领号的参与者仍可继续。" :
          settings.recruiting ? (rehearsal?"仅供演练，领号和记录与正式数据分开。":"正在招募。请将同一条完整链接发给每位参与者。") : "已暂停新报名，已有参与者可继续。", "hint"),
        settings.recruiting && !full && p(href,"mono local-path key-line"),
        row(settings.recruiting && !full && el("a",{class:"button secondary",href,target:"_blank",rel:"noopener noreferrer"},"打开被试端"),
          settings.recruiting && !full && button(rehearsal?"复制正式模拟网址":"复制正式被试网址",async () => {
          notice(await copyText(href) ? (rehearsal?"已复制正式模拟网址。":"已复制正式实验网址。") : "请手动复制完整网址。");
        },"primary"), !full && button(settings.recruiting ? "暂停新报名" : "开放新报名",switchEnrollment),
        button("刷新状态", () => load())),
        p("同一浏览器只领一个编号。清除站点数据、使用无痕窗口或换设备后仍可能重复报名。请结合时长和作答内容核查。","hint"));
    }
    if (Creative.mount === "/sim" || Creative.mount === "/live") {
      const sim = Creative.mount === "/sim";
      const name = sim ? "模拟内测" : "真实内测";
      const href = new URL(settings.entry_path, net.public_url).href;
      return card(title((sim ? "03 · " : "04 · ") + name,
        sim ? "使用模拟图片，不调用生图接口。" : "每次提交都会调用千问生图，按实际调用计费。"),
        p("可指定 G0、G1、G2 或随机分组。完成后可再测一次。内测链接仅供团队使用。","hint"),
        el("details",{},el("summary",{},"查看完整内测网址"),p(href,"mono local-path key-line")),
        row(el("a",{class:"button primary",href,target:"_blank",rel:"noopener noreferrer"},"打开"+name),
          button("复制"+name+"网址",async()=>{
            if (await copyText(href)) notice("已复制"+name+"网址，仅供内部使用。");
            else window.prompt("请复制完整内测链接",href);
          }),
          button("复制服务器数据路径",async()=>notice(await copyText(health.data_path)?"已复制服务器数据路径。":health.data_path)),
          button("刷新状态",()=>load())));
    }
    const suffix = "/p/" + mode + "/#invite=" + encodeURIComponent(settings.invite);
    const share = base && settings.recruiting && !pilotOnly ? base + suffix : null;
    const local = settings.recruiting && !pilotOnly ? net.local_url + suffix : null;
    const reason = pilotOnly ? "临时公网入口适用于预试，正式采集请使用固定 HTTPS 入口。"
      : !settings.recruiting ? "当前暂停新报名，已有参与者可继续。"
      : publicMode ? net.tunnel_detail || "正在检查公网 HTTPS 入口。"
      : net.lan_url ? "链接适用于和实验电脑在同一局域网的设备。"
      : "当前启动方式仅供本机使用。跨网络预试请用 Start_Internet_Pilot.bat 启动。";
    const folder = () => transact(() => api(root + "folder", {}), "已请求在运行服务的电脑上打开数据目录。", false);
    return card(el("div", {class: "card-heading"}, title("邀请与数据目录"),
      capsule(label, publicMode && !verified ? "warn" : "")),
      p("每次参与使用一份个人邀请；同一人要再次体验时，生成另一份即可。", "hint"),
      row(button("生成新的个人邀请", createPersonalInvitation, "primary", {disabled: !settings.active}),
      !publicMode && local && el("a", {class: "button secondary", href: local, target: "_blank", rel: "noopener"},
        "本机打开受试者页"),
      button(publicMode ? "复制服务器数据路径" : "打开电脑数据目录", publicMode ? async () => {
        notice(await copyText(health.data_path) ? "已复制服务器数据路径。" : health.data_path);
      } : folder), button("刷新状态", () => load())),
      invitations.length > 0 && el("details", {class: "panel"}, el("summary", {}, "待使用的个人邀请"),
        p("首次报名建立记录后，会自动从此列表隐藏；继续链接可在参与者详情中查看。", "hint"),
        table(["对应参与编号", "版本", "链接"], invitations.slice(0, 10).map((item) => [item.participant_code,
          releaseCode(item), button("查看/复制", () => showInvitation(item), "secondary")])),
        row(button("上一页", () => invitationPage(Math.max(0, invitationOffset - 10)), "secondary", {disabled: invitationOffset === 0}),
          p("第 " + (invitationOffset / 10 + 1) + " 页 · 每页最多 10 条", "hint"),
          button("下一页", () => invitationPage(invitationOffset + 10), "secondary", {disabled: invitations.length <= 10}))),
      el("details", {class: "panel"}, el("summary", {}, "通用邀请（当前发布内容版本）"),
        p("可发给首次参与、各自使用浏览器的多位测试者。同一浏览器会继续原记录；再次测试请生成个人邀请。", "hint"),
        share ? p(share, "mono local-path key-line") : empty(reason),
        share && button("复制通用邀请链接", async () => {
          notice(await copyText(share) ? "已复制通用邀请链接。重复测试建议使用不同的个人邀请。" : "请手动复制链接。");
        })),
      publicMode && !verified && p("如果持续连接失败，请查看 logs/cloudflared.log。", "hint"),
      settings.active && p("新邀请属于当前发布版本 " + releaseCode(settings.active) + "；已有个人邀请继续绑定原内容版本。", "hint"),
      net.quick && p("当前为快速演练，数据存入 quick-demo。", "hint"),
      p(health.data_path, "mono local-path subtle"));
  }

  function overviewPage() {
    const info = overview;
    if (!info) return card(empty("正在读取运行状态。"));
    if (info.pilot) return PilotAdmin.overview(info,inviteCard(),url,imgState,()=>load(),settings.quota);
    const metrics = el("div", {class: "metric-grid"},
      [[info.enrolled, "已报名"], [info.assigned, "完成主实验分组"], [info.completed, "两项文字任务均完成"], [info.withdrawn, "退出"]]
        .map(([value, label]) => el("section", {class: "card metric"},
          el("span", {class: "value"}, value), el("span", {class: "label"}, label))));
    const groups = table(["分组", "主实验分配", "文字定稿", "最终图像", "早期建议", "延后建议", "时机终稿"],
      info.groups.map((g) => ["G" + g.group + " · " + g.label, g.assigned, g.text, g.image, g.early, g.late, g.timing_final]));
    const counts = (mapping, names) => Object.keys(mapping).length ?
      table(["状态", "人数"], Object.entries(mapping).map(([key, value]) => [names(key), value])) : empty("暂无记录。");
    return el("div", {class: "stack"}, info.batch && card(
      title("正在查看 " + info.batch.stage_name + " " + releaseCode(info.batch),
        "按内容版本独立统计；功能补丁共用原批次和编号。已有参与者保留报名时的材料。"),
      p("批次 " + info.batch.batch_id + " · 数据目录 " + info.batch.data_directory, "mono hint")),
      info.archive_errors && Object.keys(info.archive_errors).length > 0 && card(
        p("版本归档文件尚未同步完成，数据库记录仍保留。请检查磁盘空间和服务日志。", "notice warn inset")),
      metrics, inviteCard(),
      info.unsynced.length > 0 && card(p("有 " + info.unsynced.length + " 个目录等待同步。服务器会自动重试。", "notice warn inset"),
        row(button("立即同步", () => transact(() => api(root + "sync", {}), (result) => {
          notice(result.errors.length ? "仍有目录未同步，请检查服务的数据目录权限和磁盘空间。" : "数据目录同步完成。");
        }, false)))),
      card(title("分组与完成情况", "按所选方案版本统计。"), groups),
      el("div", {class: "equal-columns"}, card(title("阶段分布"), counts(info.phases, (x) => x)),
        card(title("图像流程"), counts(info.images, imgState))));
  }

  function confirmDraftEdit(caption, persist) {
    return new Promise((resolve, reject) => {
      const finish = async (accepted) => {
        if (confirm.disabled) return;
        clearTimeout(timeout);
        clearInterval(interval);
        confirm.disabled = cancel.disabled = true;
        try {
          confirm.textContent = "正在保存…";
          resolve(accepted ? await persist() : null);
        } catch (error) {
          reject(error);
        } finally {
          dialog.close();
          dialog.remove();
        }
      };
      const confirm = button("确认（5 秒）", () => finish(true), "primary");
      const cancel = button("取消", () => finish(false), "secondary", {autofocus: true});
      const dialog = el("dialog", {"aria-labelledby": "draft-confirm-title", "aria-describedby": "draft-confirm-note"},
        el("div", {class: "stack"}, el("h2", {id: "draft-confirm-title"}, "保留这次修改？"),
          p(caption), el("p", {id: "draft-confirm-note", class: "hint"}, "倒计时结束后将自动确认，保存到当前服务的数据目录，尚不发布。"),
          row(confirm, cancel)));
      dialog.addEventListener("cancel", (event) => { event.preventDefault(); finish(false); });
      document.body.append(dialog);
      dialog.showModal();
      const deadline = performance.now() + 5000;
      const timeout = setTimeout(() => finish(true), 5000);
      const interval = setInterval(() => {
        confirm.textContent = `确认（${Math.max(1, Math.ceil((deadline - performance.now()) / 1000))} 秒）`;
      }, 250);
    });
  }

  async function saveDraft(caption, revert, redraw = false) {
    if (settings.editor_version === undefined) {
      revert();
      notice("请重启实验服务后再保存方案草稿。", "warn");
      return;
    }
    let saved = false;
    if (!busy) {
      draftPending = true;
      await transact(async () => {
        const answer = await confirmDraftEdit(caption, () => api(url("settings"), {
          op: "save_draft", protocol: config, editor_version: settings.editor_version,
        }));
        if (!answer) return;
        settings = answer;
        saved = true;
        if (redraw) { resetConfig(); render(); }
        notice(health.network.admin_url ? "已保存到服务器草稿，尚未发布。" : "已保存到电脑预览服务的草稿，尚未发布。");
      }, null, false);
      draftPending = false;
    }
    if (!saved) revert();
  }

  function editable(object, key, caption, maximum, type = "text", hint = "") {
    const node = el(type === "textarea" ? "textarea" : "input", {
      type: type === "textarea" ? undefined : type,
      maxlength: type === "number" ? undefined : maximum,
      min: type === "number" ? "1" : undefined, max: type === "number" ? maximum : undefined,
      rows: type === "textarea" ? 4 : undefined,
    });
    const display = () => Array.isArray(object[key]) ? object[key].join("\n") : String(object[key] ?? "");
    node.value = display();
    node.addEventListener("input", () => { editingInput = node.value !== display(); });
    node.addEventListener("change", async () => {
      editingInput = false;
      const previous = object[key];
      if (node.value === display()) return;
      object[key] = type === "number" ? (node.value === "" ? null : node.valueAsNumber) :
        Array.isArray(previous) ? node.value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean) : node.value;
      await saveDraft(caption, () => { object[key] = previous; });
      node.value = display();
    });
    return field(caption, node, hint);
  }

  function removeMaterial(list, index, minimum) {
    if (list.length <= minimum) return;
    const [item] = list.splice(index, 1);
    saveDraft("移除简报「" + (item.title || "未命名简报") + "」", () => list.splice(index, 0, item), true);
  }

  function materialBrief(item, index, type) {
    const first = type === "main_briefs";
    const entries = item.intentions.map((intent, i) => el("div", {class: "panel stack-sm"},
      el("h3", {}, "优先意图 " + (i + 1)),
      el("div", {class: "material-row"}, editable(intent, "id", "意图 ID", 40), editable(intent, "label", "意图名称", 100)),
      first && editable(intent, "detail", "向参与者展示的意图说明", 400, "textarea"),
      first && editable(intent.draft, "title", "对应 AI 工作稿标题", 100),
      first && editable(intent.draft, "concept", "对应 AI 工作稿正文", 1800, "textarea"),
      first && editable(intent.draft, "elements", "工作稿关键元素", 380, "textarea", "每行一项，填写 2–3 项。")));
    const suggestions = first ? [] : item.suggestions.map((suggestion, i) => el("div", {class: "panel stack-sm"},
      el("h3", {}, "AI 建议 " + (i + 1)), editable(suggestion, "id", "建议 ID", 40),
      editable(suggestion, "text", "建议正文", 1800, "textarea"),
      editable(suggestion, "features", "预定义特有特征", 980, "textarea", "每行一项，最多 8 项。")));
    return el("details", {class: "panel stack-sm", open: index === 0},
      el("summary", {}, (index + 1) + " · " + (item.title || "未命名简报")),
      el("div", {class: "stack"}, el("div", {class: "material-row"},
        editable(item, "id", "简报 ID", 40), editable(item, "title", "简报名称", 100)),
      editable(item, "brief", "简报正文", 2000, "textarea"),
      el("div", {class: "group-layout"}, entries), el("div", {class: "group-layout"}, suggestions),
      row(button("移除此简报", () => removeMaterial(config[type], index, first ? 1 : 2), "danger",
        {disabled: config[type].length <= (first ? 1 : 2)}))));
  }

  function materialSection(type, caption, note) {
    const list = config[type];
    const add = () => {
      const sample = structuredClone(settings.draft[type][0]);
      sample.id = (type === "main_briefs" ? "main-" : "timing-") + identifier().slice(0, 8);
      sample.title = "新简报";
      list.push(sample);
      saveDraft("添加简报", () => list.pop(), true);
    };
    return card(el("div", {class: "card-heading"}, title(caption, note),
      button("添加简报", add, "secondary", {disabled: list.length >= 8})),
    list.map((item, index) => materialBrief(item, index, type)));
  }

  function protocolPage() {
    if (formalCohort) {
      const brief = config.main_briefs[0];
      return el("div",{class:"stack"},inviteCard(),card(title(config.label,"首批正式材料已冻结。"),
        p("G1 先选起点后看图，G2 先看图后选起点。首图查看 20 秒。当前 G1 上限为 "+settings.quota.limits.G1+" 人，G2 为 "+settings.quota.limits.G2+" 人。"),
        p(config.consent, "readable"), el("h3",{},brief.title),p(brief.brief,"readable"),
        el("h3",{},"AI建议"),p(brief.advice,"readable")),
        ...[["前测",config.pre],["创作回顾",config.post]].map(([name,items])=>card(title(name),
          table(["题号","题项"],items.map(q=>[q.id,q.text])))));
    }
    const confirmed = el("input", {type: "checkbox"});
    const adults = el("input", {type: "checkbox", checked: config.adult_only !== false});
    adults.addEventListener("change", () => {
      const previous = config.adult_only;
      config.adult_only = adults.checked;
      saveDraft("报名年龄要求", () => { config.adult_only = adults.checked = previous; });
    });
    const change = (body, message, reset = false) => transact(() => api(url("settings"), body), (answer) => {
      settings = answer;
      if (reset) revision = "";
      resetConfig();
      notice(message);
    });
    const upload = el("input", {type: "file", accept: ".json,application/json"});
    upload.addEventListener("change", async () => {
      const file = upload.files[0];
      upload.value = "";
      if (!file || busy) return;
      const previous = config;
      try {
        if (file.size > 150000) throw new Error("请选择 150 KB 以内的方案文件。");
        const value = JSON.parse((await file.text()).replace(/^\uFEFF/, ""));
        if (busy || !upload.isConnected) return;
        config = value?.protocol || value;
        if (["creative-3r-v1","creative-2s-v1"].includes(config?.schema)) protocolSection="review";
        await saveDraft("用导入的 JSON 替换当前草稿", () => { config = previous; }, true);
      } catch (error) { notice(error.message, "error"); }
    });
    const download = () => {
      const object = URL.createObjectURL(new Blob([JSON.stringify(config, null, 2)], {type: "application/json"}));
      const link = el("a", {href: object, download: mode + "-v" + settings.next_version + "-draft.json"});
      link.click();
      setTimeout(() => URL.revokeObjectURL(object), 1000);
    };
    const save = () => change({op: "revision", protocol: config, confirmed: confirmed.checked,
      editor_version: settings.editor_version}, "已发布新方案版本，历史版本与数据继续保留。可开放招募。", true);
    const toggle = () => change({op: "recruiting", value: !settings.recruiting},
      settings.recruiting ? "已暂停新报名。" : "已开放新报名。");
    const rotate = () => {
      if (window.confirm("更换通用口令会让之前发出的通用报名链接失效；个人邀请和恢复链接不受影响。继续更换？")) {
        change({op: "rotate_invite"}, "已更换邀请口令。");
      }
    };
    if (["creative-3r-v1","creative-2s-v1"].includes(config.schema)) return PilotAdmin.protocol({settings,config,url,toggle,rotate,download,upload,save,
      section:protocolSection, setSection:key=>{protocolSection=key;render();}, dirty:value=>{editingInput=value;},
      persist:()=>change({op:"save_draft",protocol:config,editor_version:settings.editor_version},"已保存草稿，当前发布版本保持不变。")});
    return el("div", {class: "stack"},
      mode==="pilot" && settings.pilot_template && card(title("两阶段文生图 · 预测试阶段一","可先查看新方案。保存时才会替换当前草稿，已有发布版本和参与记录保留。"),
        row(button("载入阶段一咖啡方案",()=>{config=structuredClone(settings.pilot_template);protocolSection="overview";editingInput=true;render();},"primary"))),
      card(el("div", {class: "card-heading"}, title("招募设置", settings.active ?
        "当前发布版本 " + releaseCode(settings.active) : "正式招募须先发布版本 " + settings.next_version + "。"),
      capsule(settings.recruiting ? "招募开放" : "招募暂停", settings.recruiting ? "" : "warn")),
      p("新参与者使用当前版本。已报名参与者保留其报名时的方案和材料。", "hint"),
      p(settings.image_provider ? "本次运行的图像插件：" + settings.image_provider : "当前未接入图像插件，文字任务可完整运行。", "hint"),
      row(button(settings.recruiting ? "暂停新报名" : "开放新报名", toggle, "primary", {disabled: !settings.active}),
        !Creative.mount && button("更换通用邀请口令", rotate))),
      el("nav", {class: "protocol-tabs button-row", "aria-label": "方案设计区域"},
        [["overview", "流程总览"], ["preview", "定向预览"], ["edit", "流程编辑"], ["materials", "材料设置"], ["review", "检查与发布"]].map(([id, name]) =>
          button(name, () => { if (busy || draftPending || editingInput) return; protocolSection = id; render(); },
            protocolSection === id ? "primary" : "secondary", {"aria-pressed": String(protocolSection === id)}))),
      ["overview", "preview", "edit"].includes(protocolSection) && window.FlowDesigner.create({mode, section: protocolSection, config, settings,
        save: (caption, revert) => saveDraft(caption, revert, true), canPreview: () => !busy && !draftPending && !editingInput,
        setDirty: (dirty) => { editingInput = dirty; }}),
      protocolSection === "materials" && card(title("实验信息", health.network.admin_url ? "改完一项后，离开输入框即可确认保存到服务器草稿；不会立即发布。" :
        "改完一项后，离开输入框即可确认保存到电脑预览服务的草稿；不会立即发布。"),
        el("div", {class: "equal-columns"}, editable(config, "title", "实验名称", 100),
          editable(config, "cap", "本版本招募上限", 5000, "number"),
          editable(config, "contact", "联系方式", 500, "textarea")),
        editable(config, "consent", "知情同意说明", 4000, "textarea"),
        el("label", {class: "choice"}, adults, "报名时确认年满 18 周岁"),
        el("div", {class: "group-layout"}, Object.entries(stageDurations).map(([key, name]) =>
          editable(config.durations_seconds, key, name + "（秒）", 3600, "number")))),
      protocolSection === "materials" && materialSection("main_briefs", "主实验简报与工作稿", "每份简报有两项优先意图及两份对应的 AI 工作稿。"),
      protocolSection === "materials" && materialSection("timing_briefs", "时机实验简报与建议", "每份简报有两条固定建议，各有独立的特征编码清单。"),
      protocolSection === "review" && window.FlowDesigner.review({mode, config, settings}),
      protocolSection === "review" && card(title("发布版本 " + settings.next_version, settings.recruiting ?
        "草稿可随时保存。暂停新报名后，可发布下一版本；旧数据保留在原版本。" :
        "发布后，新报名者使用新版本。已有参与者继续原版本。草稿保存不会递增版本号。"),
        mode === "formal" && el("label", {class: "choice"}, confirmed, "我已核对正式材料、知情说明和联系方式。"),
        row(button("发布为 " + settings.next_version, save, "primary", {disabled: settings.recruiting || !settings.flow_editor.valid}), button("下载当前方案 JSON", download)),
        field("载入方案 JSON（可选）", upload)),
      protocolSection === "materials" && card(title("方案文件"), row(button("下载当前方案 JSON", download)), field("载入方案 JSON（可选）", upload)));
  }

  function versionDetails(bundle) {
    return el("details", {class: "panel"},
      el("summary", {}, "稿件版本 · " + bundle.versions.length),
      el("div", {class: "stack-sm scroll-panel"}, [...bundle.versions].reverse().map((version) =>
        el("details", {class: "panel"}, el("summary", {}, "#" + version.id + " · " + version.type + " · " + localTime(version.at)),
          p("父版本 " + (version.parent ?? "—") + "　恢复来源 " + (version.source ?? "—"), "hint"),
          el("pre", {}, JSON.stringify(version.contents, null, 2))))));
  }

  function draft(titleText, value) {
    return el("div", {class: "panel stack-sm"}, el("h3", {}, titleText),
      value?.title && el("strong", {}, value.title), p(value?.concept || "暂无", "readable subtle"),
      value?.elements?.filter(Boolean).length ? el("ul", {}, value.elements.filter(Boolean).map((item) => el("li", {}, item))) : null);
  }

  function personDetail(bundle) {
    const info = bundle.progress;
    const s = bundle.responses;
    const main = s.main;
    const timing = s.timing;
    const currentUrl = url("person/" + info.id);
    return el("section", {class: "card stack detail-section", id: "person-detail"},
      el("div", {class: "card-heading"}, title(info.participant_code || info.id,
        "方案 " + info.version_code + " · " + localTime(info.updated_at)),
        button("收起详情", () => { selectedPerson = null; render(); })),
      row(!Creative.mount && button("打开参与者文件夹", () => transact(() => api(root + "folder", {mode, id: info.id}),
        "已请求打开参与者文件夹。", false)),
      button("恢复任务", () => recoverPerson(bundle), "primary", {disabled: !bundle.recovery?.allowed}),
      button("查看/复制继续链接", () => transact(() => api(url("person/" + info.id + "/continue-link"), {}),
        (invitation) => showInvitation(invitation, "本次记录的继续链接"), false)),
      anchor("下载此参与者 ZIP", url("raw.zip") + "?id=" + encodeURIComponent(info.id))),
      info.paused && p("已暂停：继续链接不会重置计时、作答或分组。由受试者点击继续实验。", "notice inset"),
      info.restart_to && p("从头开始已封存，下一份参与编号：" + info.restart_to, "mono hint"),
      !bundle.recovery?.allowed && p(bundle.recovery?.reason || "", "hint"),
      info.recovery_count > 0 && p("人工恢复 " + info.recovery_count + " 次；原始中断记录和恢复日志均保留。", "notice warn inset"),
      s.pilot ? PilotAdmin.person(bundle,currentUrl) : el("div", {},
      el("div", {class: "group-layout"},
        el("div", {class: "panel stack-sm"}, el("h3", {}, "主实验"),
          p("简报 " + main.brief + "　组别 " + (main.group ? "G" + main.group : "—"), "mono"),
          p("封存意图　" + (main.intent_label || "—")), p("图像　" + imgState(info.image_status))),
        el("div", {class: "panel stack-sm"}, el("h3", {}, "时机实验"),
          p("简报 " + (timing.brief || "—") + "　" + entryName(timing.entry), "mono"),
          p("封存意图　" + (timing.intent_label || "—")),
          p("建议素材 " + (timing.suggestion || "—"), "mono"))),
      el("div", {class: "group-layout"}, draft("本人原稿", main.original),
        draft("AI 初稿", main.ai), draft("主实验文字定稿", main.final), draft("时机实验视觉提案", timing.final)),
      timing.ideas && el("div", {class: "panel stack-sm"}, el("h3", {}, "两条构思"), p(timing.ideas.idea1, "readable"), p(timing.ideas.idea2, "readable")),
      main.post && el("div", {class: "panel stack-sm"}, el("h3", {}, "意图回顾"),
        p(({yes: "有意改变", no: "仍沿着原方向", unsure: "不确定"})[main.post.changed]),
        p(main.post.reason, "readable subtle")),
      s.image.selected && el("div", {class: "image-grid"}, el("img", {src: currentUrl + "/image/" + s.image.selected, alt: "选定成品"})),
      info.missing.length > 0 && p("有 " + info.missing.length + " 个阶段记录了缺失或未完成。", "notice warn inset"),
      null),versionDetails(bundle),
      el("details", {class: "panel"}, el("summary", {}, "事件日志 · " + bundle.events.length),
        el("div", {class: "scroll-panel"}, table(["时间", "阶段", "事件", "详情"], [...bundle.events].reverse().map((event) =>
          [localTime(event.at), event.phase, event.type, JSON.stringify(event.details)])))),
      !s.pilot && el("details", {class: "panel"}, el("summary", {}, "评分记录 · " + bundle.ratings.length),
        el("div", {class: "scroll-panel"}, table(["任务", "评审编号", "评分", "备注"], bundle.ratings.map((r) =>
          [r.task, r.rater, JSON.stringify(r.score), r.notes || "—"])))));
  }

  function peoplePage() {
    const people = overview?.participants || [];
    const search = el("input", {type: "search", placeholder: "参与编号，如 S0-V01-P001，也可查原编号", autocomplete: "off"});
    search.value = filter.text;
    const list = el("div", {class: "stack"});
    const renderList = () => {
      const visible = people.filter((person) =>
        (person.id + " " + (person.participant_code || "") + " " + (person.invitation_label || "")).toLowerCase().includes(filter.text.trim().toLowerCase()) &&
        (!filter.group || String(person.group || "unassigned") === filter.group) &&
        (!filter.phase || person.phase === filter.phase));
      const pages = Math.max(1, Math.ceil(visible.length / 30));
      listPosition = Math.min(listPosition, pages - 1);
      const slice = visible.slice(listPosition * 30, (listPosition + 1) * 30);
      const open = (pid, recover = false) => transact(() => api(url("person/" + pid)), (bundle) => {
        selectedPerson = bundle;
        if (recover) recoverPerson(bundle);
        setTimeout(() => document.getElementById("person-detail")?.scrollIntoView({block: "start"}), 0);
      });
      list.replaceChildren(slice.length ? table(overview.pilot ? ["匿名编号","环节","分组","图片 / 后测","生成状态","目录","恢复","最近保存"] : ["匿名编号", "阶段", "主实验", "建议时机", "图像", "目录", "任务恢复", "最近保存"], slice.map((person) => [
        button(person.participant_code || person.id, () => open(person.id), "secondary", {class: "button mono"}), person.phase_name,
        overview.pilot ? person.group || "待分组" : person.group ? "G" + person.group : "—", overview.pilot ? person.images+" / "+person.post_count : entryName(person.timing_entry), imgState(person.image_status),
        person.synced ? capsule("已同步") : capsule("待同步", "warn"),
        button("恢复", () => open(person.id, true), "secondary", {disabled: person.paused || ["done", "withdrawn", "restarted"].includes(person.phase)}), localTime(person.updated),
      ])) : empty("当前筛选条件下没有参与者。"),
      row(button("上一页", () => { listPosition--; renderList(); }, "secondary", {disabled: listPosition <= 0}),
        p("第 " + (listPosition + 1) + " / " + pages + " 页 · " + visible.length + " 条", "hint"),
        button("下一页", () => { listPosition++; renderList(); }, "secondary", {disabled: listPosition >= pages - 1})));
    };
    const phases = new Map(people.map((item) => [item.phase, item.phase_name]));
    const group = select([["", "全部组别"], ["unassigned", "待分组"], ...(overview.pilot ? (formalCohort ? ["G1","G2"] : ["G0","G1","G2"]).map(g=>[g,g]) : [1,2,3,4].map(n=>[String(n),"G"+n]))],
      filter.group, (value) => { filter.group = value; listPosition = 0; renderList(); });
    const phase = select([["", "全部阶段"], ...phases], filter.phase,
      (value) => { filter.phase = value; listPosition = 0; renderList(); });
    search.addEventListener("input", () => { filter.text = search.value; listPosition = 0; renderList(); });
    renderList();
    return el("div", {class: "stack"}, card(el("div", {class: "card-heading"}, title("参与者记录"),
      row(people.length > 0 && anchor("下载此版本原始 ZIP", url("raw.zip", true)), button("刷新列表", () => load()))),
      el("div", {class: "group-layout"}, field("查找匿名编号", search),
        el("div", {class: "group-layout"}, field("主实验分组", group), field("实验阶段", phase))), list),
    selectedPerson && personDetail(selectedPerson));
  }

  function analysisPage() {
    if (analysis?.pilot) return PilotAdmin.report(analysis,url,health.network.local_url,()=>load());
    const report = analysis;
    if (!report) return card(empty("正在读取评分数据。"));
    const templates = table(["评分任务", "可评分作品", "已汇总", "盲评文件"], report.coverage.map((item) => [
      item.label, item.eligible, item.rated, item.eligible ? anchor("导出盲评包", url("packet/" + item.task, true)) : "—",
    ]));
    const task = select(Object.entries(health.tasks).map(([key, value]) => [key, value.label]), "h1");
    const taskHelp = p(health.tasks.h1.instructions, "hint");
    task.addEventListener("change", () => { taskHelp.textContent = health.tasks[task.value].instructions; });
    const rater = el("input", {maxlength: 32, placeholder: "例如 R01", autocomplete: "off"});
    const upload = el("input", {type: "file", accept: ".csv,text/csv"});
    const importFile = () => transact(async () => {
      const file = upload.files[0];
      if (!file || file.size > 2_000_000) throw new Error("请选择 2 MB 以内的评分 CSV。");
      if (!rater.value.trim()) throw new Error("请填写评审编号。");
      const result = await api(url("ratings", true), {task: task.value, rater: rater.value.trim(), csv: await file.text()},
        {timeout: 45000});
      analysis = await api(url("analysis", true));
      return result;
    }, (result) => notice("已导入 " + result.imported + " 件作品的评分。"));
    const comparisons = {
      h1: "H1　早期 − 延后", h2: "H2　G3 − G4", h3: "H3　(G3 − G4) − (G1 − G2)", h4: "H4　G3 − G4",
    };
    const cells = table(["假设与对比", "各条件 N / 均值", "差值", "近似 95% 区间"], report.contrasts.map((entry) => [
      comparisons[entry.task],
      entry.cells.map((cell) => (typeof cell.cell === "number" ? "G" + cell.cell : entryName(cell.cell)) +
        " " + cell.n + " / " + fnum(cell.mean)).join("　"),
      fnum(entry.estimate), entry.interval ? entry.interval.map(fnum).join(" 至 ") : "—",
    ]));
    return el("div", {class: "stack"}, card(title("盲评材料", "按指标分开导出。作品编号和材料顺序隐藏实验组别。"), templates),
      card(title("导入评审评分", "每位评审使用独立编号。以同一编号重新导入会更新其评分。"),
        el("div", {class: "group-layout"}, field("评分任务", task), field("评审编号", rater)),
        taskHelp, field("评分模板 CSV", upload, "按盲评包中的 ratings.csv 填写并保存为 UTF-8。"),
        row(button("导入评分", importFile, "primary"))),
      card(el("div", {class: "card-heading"}, title("四项假设的初步比较"),
        settings.revisions.length > 0 && anchor("下载分析 CSV", url("analysis.csv", true))),
      p("汇总需要至少三名独立评审。H2 平票保持空缺。以下为未调整描述性对比，正式推断按预设区组分析。", "hint"), cells));
  }

  function render() {
    if (settings) pages.analysis=overview?.pilot || analysis?.pilot || (page==="protocol" && ["creative-3r-v1","creative-2s-v1"].includes(config?.schema)) ? "整理与下载" : "盲评与分析";
    workspace.setAttribute("aria-busy", loading ? "true" : "false");
    nav.replaceChildren(...Object.entries(pages).map(([key, name]) => el("button", {
      type: "button", class: "nav-button" + (key === page ? " active" : ""), "aria-current": key === page ? "page" : undefined,
      onclick: () => {
        if (page !== key) load(() => { page = key; });
      },
    }, name)));
    const scope = Creative.mount ? select(Object.entries(environments),Creative.mount,(value,control)=>{
      control.value=Creative.mount;
      if (busy || draftPending || !environments[value] || value===Creative.mount) return;
      ++loadGeneration;
      location.assign(value+"/research/#page="+page);
    }) : select(Object.entries(modes), mode, (value, control) => {
      if (busy) { control.value = mode; return; }
      load(() => {
        mode = value; revision = ""; selectedPerson = null; listPosition = 0;
        filter.text = filter.group = filter.phase = "";
      });
    });
    const revisions = settings?.revisions.length ? settings.revisions.map((item) =>
      [String(item.id), releaseCode(item) + (item.id === settings.active?.id ? "（当前）" : "")]) : [["", "暂无已发布版本"]];
    const version = select(revisions, revision, (value, control) => {
      if (busy) { control.value = revision; return; }
      load(() => { revision = value; selectedPerson = null; listPosition = 0; });
    });
    scope.setAttribute("aria-label", "实验阶段");
    version.setAttribute("aria-label", "采集版本");
    toolbar.replaceChildren(el("div", {class: "stack-sm"}, el("span", {class: "kicker"}, "实验工作台"),
      el("h1", {}, pages[page])),
      row(field("实验阶段", scope), page !== "protocol" && field("采集版本", version)));
    if (!settings || !health) {
      workspace.replaceChildren(card(p("正在读取" + pages[page] + "…", "hint")));
      return;
    }
    if (health.network.api_lab) {
      nav.replaceChildren(); toolbar.replaceChildren(el("h1",{},"独立接口联调"));
      workspace.replaceChildren(settings.generation_status ? PilotAdmin.trials({settings,config,url}) : card(p("正在读取联调配置…")));
      return;
    }
    const content = {overview: overviewPage, protocol: protocolPage, people: peoplePage, analysis: analysisPage};
    workspace.replaceChildren(content[page]());
  }

  logout.addEventListener("click", async () => {
    if (busy) return;
    try {
      await api(root + "logout", {});
      notice("");
      login();
    } catch (error) { notice(error.message, "error"); }
  });

  window.addEventListener("beforeunload", (event) => {
    if (!editingInput && !draftPending) return;
    event.preventDefault();
    event.returnValue = "";
  });

  const hash = new URLSearchParams(location.hash.slice(1));
  const initialKey = hash.get("key");
  // A private operator index may link to one batch or one anonymous row.
  // Always load the authenticated dashboard first, including after login.
  if (Creative.mount && ["overview", "analysis", "people", "protocol"].includes(hash.get("page"))) {
    page = hash.get("page");
    const batch = hash.get("revision") || "";
    if (/^[1-9]\d{0,8}$/.test(batch)) revision = batch;
    const alias = hash.get("alias") || "";
    if (page === "people" && /^(?:[LQ]-S0|S1)-V\d{2,}-P\d{3,}$/.test(alias)) filter.text = alias;
  }
  if (initialKey || (Creative.mount && hash.has("page"))) history.replaceState(null, "", location.pathname);
  async function start() {
    try {
      if (initialKey) await api(root + "login", {key: initialKey});
      await load();
    } catch (error) {
      login();
      notice(error.message, "error");
    }
  }
  setInterval(() => {
    if (page === "overview" && settings && !document.hidden && !busy && !loading && !document.querySelector("dialog[open],details[open]")) load();
  }, 10000);
  start();
})();
