(() => {
  "use strict";
  const {el, api, button, field, table, anchor, localTime} = window.Creative;
  const states = new Map();
  const p = (text, css = "") => el("p", {class: css}, text);
  const row = (...nodes) => el("div", {class: "button-row"}, nodes);
  const panel = (...nodes) => el("section", {class: "panel stack"}, nodes);
  function select(label, choices, value, change) {
    const node = el("select", {"aria-label": label}, choices.map(([id, text]) => el("option", {value: id}, text)));
    node.value = value;
    node.addEventListener("change", async () => {
      const restored = await change(node.value);
      if (typeof restored === "string" && node.isConnected) node.value = restored;
    });
    return field(label, node);
  }
  const semantic = (order) => order.indexOf("timing_suggestion") < order.indexOf("timing_ideas") ? "early" : "late";

  function create({mode, section, config, settings, save, canPreview, setDirty}) {
    const memo = states.get(mode) || {group: 1, timing: "early", node: "main_edit", source: "draft", speed: "real", session: null};
    states.set(mode, memo);
    const schema = settings.flow_editor.schema;
    config.flow ||= structuredClone(schema.defaults);
    for (const key of ["low", "high"]) config.flow.recovery[key] = {...schema.defaults.recovery[key], ...config.flow.recovery[key]};
    if (section === "edit") memo.source = "draft";
    const activeProtocol = () => section === "preview" && memo.source === "published" ? settings.active.protocol : config;
    const flow = () => {
      const value = activeProtocol().flow || schema.defaults;
      return {...value, recovery: Object.fromEntries(["low", "high"].map((key) => [key, {...schema.defaults.recovery[key], ...value.recovery[key]}]))};
    };
    const profileKey = () => [1, 3].includes(memo.group) ? "low" : "high";
    const profile = () => flow().recovery[profileKey()];
    const root = el("div", {class: "stack flow-designer"});
    const controls = el("div", {class: "designer-controls group-layout"});
    const graph = el("div", {class: "flow-graph stack", "aria-label": "实验步骤流程"});
    const running = p("", "notice inset"); running.hidden = true;
    const stimuli = el("div", {class: "equal-columns"});
    const properties = el("section", {class: "flow-properties stack", "aria-label": "步骤属性"});
    const previewArea = el("section", {class: "flow-preview stack", "aria-label": "定向预览区域"});
    let frame = null;
    const message = p("", "notice"); message.hidden = true;
    const alert = (text, failed = false) => { message.hidden = false; message.textContent = text; message.className = "notice inset " + (failed ? "error" : "info"); };
    async function change(object, key, value, caption) {
      const previous = structuredClone(object[key]);
      object[key] = value;
      await save(caption, () => { object[key] = previous; });
    }
    function textInput(object, key, label, maximum, multiline = false) {
      const node = el(multiline ? "textarea" : "input", {"aria-label": label, maxlength: maximum,
        type: multiline ? undefined : "text", rows: multiline ? 3 : undefined});
      node.value = object[key];
      node.addEventListener("input", () => setDirty(node.value !== object[key]));
      node.addEventListener("change", async () => {
        setDirty(false);
        if (node.value !== object[key]) await change(object, key, node.value, label);
        if (node.isConnected) node.value = object[key];
      });
      return field(label, node);
    }
    function choice(object, key, label, choices) {
      return select(label, Object.entries(choices), object[key], async (value) => {
        await change(object, key, value, label); return object[key];
      });
    }
    function renderControls() {
      const protocol = activeProtocol();
      const main = protocol.main_briefs.find((x) => x.id === memo.main) || protocol.main_briefs[0];
      const timing = protocol.timing_briefs.find((x) => x.id === memo.second) || protocol.timing_briefs[0];
      memo.main = main.id; memo.second = timing.id;
      if (!main.intentions.some((x) => x.id === memo.intent)) memo.intent = main.intentions[0].id;
      if (!timing.suggestions.some((x) => x.id === memo.suggestion)) memo.suggestion = timing.suggestions[0].id;
      if (!timing.intentions.some((x) => x.id === memo.timingIntent)) memo.timingIntent = timing.intentions[0].id;
      controls.replaceChildren(
        select("预览主任务条件", [1, 2, 3, 4].map((g) => [g, "G" + g + " · " + (g < 3 ? "契合" : "偏离") + " × " +
          schema.recovery_paths[flow().recovery[[1, 3].includes(g) ? "low" : "high"].path]]), memo.group,
          (value) => { memo.group = Number(value); renderGraph(); renderProperties(); }),
        select("预览建议时机", [["early", "早期：先读建议，再构思"], ["late", "延后：先构思，再读建议"]], memo.timing,
          (value) => { memo.timing = value; renderGraph(); }),
        select("预览主任务简报", protocol.main_briefs.map((x) => [x.id, x.title || x.id]), memo.main,
          (value) => { memo.main = value; memo.intent = ""; renderControls(); }),
        select("预览主任务意图", main.intentions.map((x) => [x.id, x.label || x.id]), memo.intent, (value) => { memo.intent = value; renderControls(); }),
        select("预览时机任务简报", protocol.timing_briefs.map((x) => [x.id, x.title || x.id]), memo.second,
          (value) => { memo.second = value; memo.suggestion = ""; memo.timingIntent = ""; renderControls(); }),
        select("预览固定 AI 建议", timing.suggestions.map((x, i) => [x.id, "建议 " + (i + 1) + " · " + x.id]), memo.suggestion, (value) => { memo.suggestion = value; }),
        select("预览时机任务意图", timing.intentions.map((x) => [x.id, x.label || x.id]), memo.timingIntent, (value) => { memo.timingIntent = value; }),
        select("预览计时", [["real", "方案原计时"], ["fast", "加速演示（阅读≤3秒，作答≤30秒）"]], memo.speed, (value) => { memo.speed = value; }));
      const fields = [...controls.children];
      const materials = el("details", {class: "designer-materials panel"}, el("summary", {}, "指定简报、意图与固定建议（可选）"),
        el("div", {class: "group-layout"}, fields.slice(2, -1)));
      controls.replaceChildren(...fields.slice(0, 2), ...(section === "overview" ? [] : [fields.at(-1)]), materials);
      const chosen = main.intentions.find((x) => x.id === memo.intent) || main.intentions[0];
      const other = main.intentions.find((x) => x.id !== chosen.id);
      stimuli.replaceChildren(...[["契合工作稿", chosen], ["偏离工作稿", other]].map(([label, item]) => panel(
        el("h3", {}, label), p("封存意图：" + chosen.label, "hint"), el("strong", {}, item.draft.title), p(item.draft.concept, "readable"))));
      if (section === "preview") controls.prepend(select("预览材料来源", [["draft", "当前未发布草稿"], ...(settings.active ? [["published", "当前已发布材料"]] : [])], memo.source,
        (value) => { memo.source = value; renderControls(); renderGraph(); }));
    }
    function ids() {
      const orders = flow().timing_orders;
      const branch = Object.values(orders).find((value) => semantic(value) === memo.timing) || orders.early;
      const imageEnabled = section === "preview" && memo.source === "published" ? settings.active.image_provider : settings.image_provider;
      return ["main_brief", "main_draft", "main_edit", ...(imageEnabled ? ["main_image"] : []), "main_post", "timing_intro", ...branch];
    }
    function renderGraph() {
      if (!ids().includes(memo.node)) memo.node = "main_edit";
      graph.replaceChildren(el("h3", {}, "实际流程路径"), p("点击步骤，可选择预览起点" + (section === "edit" ? "并编辑属性。" : "。"), "hint"));
      for (const id of ids()) {
        const step = flow().steps[id];
        const changed = settings.flow_editor.changes.some((x) => x.path.startsWith("flow.steps." + id) || x.path === "durations_seconds." + id || id === "main_edit" && x.path.startsWith("flow.recovery"));
        const node = button("", () => { memo.node = id; renderGraph(); renderProperties(); }, "secondary",
          {class: "flow-node" + (id === memo.node ? " selected" : ""), "data-phase": id, "aria-pressed": String(id === memo.node)});
        node.append(el("strong", {}, step.title),
          p(schema.ends[step.end] + (schema.timed.includes(id) && step.end !== "submit" ? " · " + activeProtocol().durations_seconds[id] + " 秒" : ""), "hint"));
        if (id === "main_edit") node.append(p("恢复：" + schema.recovery_paths[profile().path] + "（" + schema.recovery_clicks[profile().path].length + " 步） · " + schema.positions[profile().position], "flow-manipulation"),
          p("出现：" + schema.show_conditions[profile().show_when] + (profile().show_when === "after_delay" ? " · " + profile().delay_seconds + " 秒" : ""), "hint"));
        if (id === "timing_suggestion") node.append(p(memo.timing === "early" ? "操控：构思两案之前出现" : "操控：构思两案之后出现", "flow-manipulation"));
        if (changed) node.append(el("span", {class: "pill"}, "草稿有改动"));
        graph.append(node, el("span", {class: "flow-arrow", "aria-hidden": true}, "↓"));
      }
      graph.append(p("完成并封存", "pill"));
      const origin = previewArea.querySelector('[aria-label="定向预览起点"]');
      if (origin) {
        origin.replaceChildren(...ids().map((id) => el("option", {value: id}, flow().steps[id].title)));
        origin.value = memo.node;
      }
    }
    function renderProperties() {
      if (section !== "edit") return;
      const step = config.flow.steps[memo.node];
      properties.replaceChildren(el("h3", {}, "步骤属性 · " + step.title),
        p("修改经确认后保存在草稿中。已有预览保持创建时的方案，调整后请新建预览核对。", "hint"),
        textInput(step, "title", "步骤标题", 100), textInput(step, "description", "步骤说明", 1000, true),
        textInput(step, "submit_label", "提交按钮文案", 60),
        choice(step, "submit_position", "提交按钮位置", {top: "表单顶部", bottom: "表单底部"}));
      if (schema.timed.includes(memo.node)) {
        const duration = el("input", {type: "number", min: 1, max: 3600, value: config.durations_seconds[memo.node], "aria-label": "步骤时长（秒）"});
        duration.addEventListener("input", () => setDirty(duration.valueAsNumber !== config.durations_seconds[memo.node]));
        duration.addEventListener("change", async () => {
          setDirty(false); await change(config.durations_seconds, memo.node, Number.isFinite(duration.valueAsNumber) ? duration.valueAsNumber : null, "步骤时长");
          if (duration.isConnected) duration.value = config.durations_seconds[memo.node];
        });
        properties.append(textInput(step, "start_label", "开始按钮文案", 60), field("步骤时长（秒）", duration), choice(step, "end", "步骤结束方式", schema.ends));
      }
      if (memo.node === "main_edit") {
        const key = profileKey(), recovery = config.flow.recovery[key];
        properties.append(el("hr", {class: "divider"}), el("h3", {}, key === "low" ? "低成本恢复条件（G1/G3）" : "高成本恢复条件（G2/G4）"),
          choice(recovery, "path", "恢复操作路径", schema.recovery_paths), textInput(recovery, "label", "恢复按钮文案", 60),
          choice(recovery, "position", "恢复按钮区域", schema.positions),
          choice(recovery, "show_when", "恢复按钮出现条件", schema.show_conditions),
          select("参考稿排列", [["own,ai", "我的原稿 → AI 草稿"], ["ai,own", "AI 草稿 → 我的原稿"]], recovery.references.join(","),
            (value) => change(recovery, "references", value.split(","), "参考稿排列")),
          button("同步两种条件的按钮区域", async () => {
            const previous = structuredClone(config.flow.recovery);
            config.flow.recovery.low.position = config.flow.recovery.high.position = recovery.position;
            await save("同步两种恢复条件的按钮区域", () => { config.flow.recovery = previous; });
          }));
        const delay = el("input", {type: "number", min: 0, max: 3600, value: recovery.delay_seconds,
          "aria-label": "恢复按钮延迟（秒）", disabled: recovery.show_when !== "after_delay"});
        delay.addEventListener("input", () => setDirty(delay.valueAsNumber !== recovery.delay_seconds));
        delay.addEventListener("change", async () => {
          setDirty(false); await change(recovery, "delay_seconds", Number.isFinite(delay.valueAsNumber) ? delay.valueAsNumber : null, "恢复按钮延迟");
          if (delay.isConnected) delay.value = recovery.delay_seconds;
        });
        properties.append(field("恢复按钮延迟（秒）", delay, "只计算本步骤实际编辑时间，暂停期间不累计。"));
      }
      if (memo.node.startsWith("timing_")) {
        properties.append(el("hr", {class: "divider"}), el("h3", {}, "建议时机的两条分支"));
        for (const branch of ["early", "late"]) {
          const order = config.flow.timing_orders[branch];
          properties.append(p((branch === "early" ? "分支 A：" : "分支 B：") + order.map((id) => config.flow.steps[id].title).join(" → "), "hint"),
            button("交换分支 " + (branch === "early" ? "A" : "B") + " 的阅读与构思顺序", () =>
              change(config.flow.timing_orders, branch, [order[1], order[0], order[2]], "调整建议呈现时机")));
        }
        properties.append(p("最终提案始终在阅读建议和构思两案之后。两条分支相同时可保存草稿，但检查会阻止发布。", "hint"));
      }
      if (memo.node === "timing_suggestion") properties.append(
        choice(config.flow.suggestion, "display", "AI 建议呈现方式", {automatic: "进入后自动展示", expand: "点击后展开"}),
        textInput(config.flow.suggestion, "open_label", "建议展开按钮文案", 60));
    }
    function renderPreview() {
      previewArea.replaceChildren(el("h3", {}, "实际受试者页面"), p("预览使用独立调试记录，刷新可继续。跳到后续步骤会自动补齐演示作答。", "hint"));
      const launch = button("创建定向预览", async () => {
        if (!canPreview()) { alert("请先确认或取消正在编辑的草稿，再创建预览。", true); return; }
        launch.disabled = true; launch.textContent = "正在准备预览…";
        try {
          memo.session = await api("/research/api/" + mode + "/previews", {source: memo.source, editor_version: settings.editor_version,
            ...(memo.source === "published" ? {revision: settings.active.id} : {}), speed: memo.speed, options: {
              group: memo.group, timing: memo.timing, main_brief: memo.main, intent: memo.intent,
              timing_brief: memo.second, timing_intent: memo.timingIntent, suggestion: memo.suggestion, start_phase: memo.node}});
          alert("已冻结所选方案和条件，新预览从选中步骤开始。调试记录单独保存。");
          renderPreview();
        } catch (error) { alert(error.message, true); }
        finally { launch.disabled = false; launch.textContent = "创建定向预览"; }
      }, "primary");
      const start = select("定向预览起点", ids().map((id) => [id, flow().steps[id].title]), memo.node,
        (value) => { memo.node = value; renderGraph(); renderProperties(); });
      previewArea.append(start, row(launch));
      if (memo.session) {
        const session = memo.session;
        previewArea.append(p("当前打开：G" + session.options.group + " · " + (session.options.timing === "early" ? "早期建议" : "延后建议") + " · " + session.source_version + " · " + (session.speed === "fast" ? "加速演示" : "原计时"), "notice inset"),
          row(anchor("新窗口打开此预览", session.url), anchor("下载此调试记录 ZIP", "/research/api/" + mode + "/previews/" + session.id + "/raw.zip")));
        previewArea.querySelector('a').target = "_blank";
        previewArea.querySelector('a').rel = "noopener";
        frame = el("iframe", {src: session.url, title: "受试者定向预览", class: "participant-preview-frame", referrerpolicy: "no-referrer"});
        previewArea.append(frame);
      } else previewArea.append(p("选择条件和起点，再点击创建。预览中的实际分组由服务器固定，不需要随机抽取。", "empty"));
      const recent = el("details", {class: "panel"}, el("summary", {}, "已保存的调试预览（最近 20 条）"));
      const list = el("div", {class: "stack-sm"}); recent.append(list);
      recent.addEventListener("toggle", async () => {
        if (!recent.open) return;
        try {
          const answer = await api("/research/api/" + mode + "/previews");
          list.replaceChildren(...(answer.previews.length ? answer.previews.map((item) => row(
            p(localTime(item.created) + " · G" + item.options.group + " · " + item.source_version, "hint"),
            button("继续此预览", () => { memo.session = item; renderPreview(); }))) : [p("尚无调试预览。", "hint")]));
        } catch (error) { list.replaceChildren(p(error.message, "error")); }
      });
      previewArea.append(recent);
    }
    root.append(message, controls);
    if (section === "overview") {
      root.append(panel(el("h3", {}, "操控条件对照"), table(["主任务组别", "AI 工作稿", "恢复操作", "按钮区域", "出现条件", "参考稿顺序"],
          [1, 2, 3, 4].map((g) => { const r = flow().recovery[[1, 3].includes(g) ? "low" : "high"]; return ["G" + g, g < 3 ? "契合所选意图" : "偏离所选意图", schema.recovery_clicks[r.path].join(" → "), schema.positions[r.position], schema.show_conditions[r.show_when] + (r.show_when === "after_delay" ? " · " + r.delay_seconds + " 秒" : ""), r.references.map((x) => x === "own" ? "本人原稿" : "AI 草稿").join(" → ")]; })),
        p("主任务四种条件与第二项任务的早/晚时机分别分配；下方路径按当前所选条件展示。", "hint")),
        panel(el("h3", {}, "同一优先意图下的 AI 工作稿对照"), stimuli),
        panel(el("h3", {}, "建议时机对照"), Object.entries(flow().timing_orders).map(([key, order]) =>
          p((key === "early" ? "分支 A：" : "分支 B：") + order.map((id) => flow().steps[id].title).join(" → "), "readable"))), graph);
    } else {
      const layout = el("div", {class: "designer-layout" + (section === "edit" ? " editing" : "")}, graph, previewArea,
        section === "edit" && properties);
      root.append(running, layout);
      renderPreview();
      window.addEventListener("message", function onState(event) {
        if (!root.isConnected) { window.removeEventListener("message", onState); return; }
        if (event.origin !== location.origin || event.source !== frame?.contentWindow || event.data?.type !== "creative-preview-state" || event.data.id !== memo.session?.id) return;
        running.hidden = false;
        running.textContent = "预览正在：" + event.data.title;
        graph.querySelectorAll(".flow-node").forEach((node) => node.classList.toggle("running", node.dataset.phase === event.data.phase));
      });
    }
    renderControls(); renderGraph(); renderProperties();
    return root;
  }

  function review({mode, config, settings}) {
    const root = panel(el("h2", {}, "发布前检查与差异"));
    const result = el("div", {class: "stack"});
    const value = (item) => {
      const schema = settings.flow_editor.schema;
      const labels = {...schema.positions, ...schema.ends, ...schema.recovery_paths, ...schema.show_conditions, own: "本人原稿", ai: "AI 草稿", top: "表单顶部", bottom: "表单底部", automatic: "自动展示", expand: "点击展开"};
      const text = typeof item === "string" ? (labels[item] || item) :
        Array.isArray(item) && item.every((x) => typeof x === "string") ? item.map((x) => labels[x] || config.flow?.steps[x]?.title || x).join(" → ") : JSON.stringify(item);
      return p(text == null ? "无" : text.length > 350 ? text.slice(0, 350) + "…" : text, "readable hint");
    };
    const show = (inspection) => {
      result.replaceChildren(p(inspection.valid ? "必要材料与流程检查通过。" : "检查未通过：请修正以下问题后发布或试跑。", "notice inset " + (inspection.valid ? "" : "error")),
        inspection.errors.length > 0 && el("ul", {}, inspection.errors.map((text) => el("li", {}, text))),
        inspection.warnings.length > 0 && panel(el("h3", {}, "需要核对的操控变化"), inspection.warnings.map((text) => p(text, "hint"))),
        p("以下与当前已发布方案比较。修改流程、按钮位置、暴露时机或作答材料后发布，将进入下一内容版本；已有参与者继续原方案。", "hint"),
        inspection.changes.length ? table(["项目", "当前已发布", "当前草稿"], inspection.changes.map((change) => [change.label, value(change.before), value(change.after)])) : p("草稿与当前已发布方案相同。", "empty"));
    };
    show(settings.flow_editor);
    const check = button("重新检查当前草稿", async () => {
      check.disabled = true;
      try { show(await api("/research/api/" + mode + "/flow-inspect", {protocol: config})); }
      catch (error) { result.prepend(p(error.message, "notice error inset")); }
      finally { check.disabled = false; }
    });
    root.append(row(check), result);
    return root;
  }
  window.FlowDesigner = {create, review};
})();
