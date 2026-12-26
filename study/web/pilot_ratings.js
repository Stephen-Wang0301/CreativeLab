(() => {
  "use strict";

  const {el, api, button, copyText, notice, localTime, table} = Creative;
  const div = (cls, ...children) => el("div", {class:cls}, children);
  const p = (text, cls = "hint") => el("p", {class:cls}, text);
  const row = (...items) => div("button-row", items);
  const roles = {expert:"专家", consumer:"消费者"};
  const score = value => value == null ? "—" : Number(value).toFixed(2);

  // The report supplies the current, authenticated dashboard in its single initial read.
  function panel(initial, url, localURL, refresh) {
    const section = el("section", {class:"card stack"});
    if (!initial) {
      section.hidden = true;
      return section;
    }
    const endpoint = url("x2-ratings");
    const revision = initial.revision;
    const feedback = el("div", {role:"status", hidden:true});
    let busy = false;

    function message(value, kind = "info") {
      feedback.textContent = value;
      feedback.className = "notice inset " + kind;
      feedback.hidden = !value;
    }
    async function manage(role) {
      if (busy) return;
      busy = true;
      message(role ? "正在生成链接…" : "正在刷新…");
      try {
        const next = await api(endpoint, {revision, role});
        if (!section.isConnected || next.revision !== revision) return;
        render(next);
        message(role ? "已生成" + roles[role] + "链接，请复制列表首行的链接。" : "评分已刷新。");
      } catch (error) {
        message(error.message, "error");
      } finally {
        busy = false;
      }
    }
    function actions(link) {
      if (!localURL) return "本机入口不可用";
      const href = new URL(Creative.route("/rate/#key=" + encodeURIComponent(link.key)), localURL).href;
      return row(link.completed === link.total && el("span", {class:"pill"}, "已完成"),
        button("复制链接", async () => {
        try {
          if (await copyText(href)) {
            message("已复制 " + link.rater + " 的" + roles[link.role] + "链接。");
            return;
          }
        } catch {}
        message("请右键单击“打开”并选择复制链接。", "warn");
      }), el("a", {href, target:"_blank", rel:"noopener noreferrer"}, "打开"));
    }
    function render(data) {
      const {works, eligible, links, enabled} = data;
      const ready = Boolean(enabled && localURL && eligible);
      const instructions = [
        el("h2", {}, "X2 作品盲评"),
        p("本版本已完成 " + works.length + " 幅，可评 " + eligible + " 幅。专家已评 " +
          works.filter(w => w.n_expert).length + " 幅，消费者已评 " + works.filter(w => w.n_consumer).length + " 幅。", "readable"),
        p("每人使用一条本机链接。请分别邀请两批人员，专家与消费者互不重叠。每条链接按随机顺序展示生成链接时全部可评的作品。已提交的评分不能修改。"),
        p("专家先评原创性 O（三题均分），再评适切性 U（单题），均为 1–9 分。消费者评购买意愿 PI（三题均分），采用 1–7 分，统一价格为 39.90 元。"),
      ];
      if (!enabled || !localURL) instructions.push(p("请从本机阶段一入口管理评审链接。", "notice warn inset"));
      if (works.length > eligible) instructions.push(p("有作品缺少可用的第二阶段图片，详情见下表。", "notice warn inset"));
      if (enabled && localURL) {
        instructions.push(row(
          button("生成专家链接", () => manage("expert"), "primary", {disabled:!ready}),
          button("生成消费者链接", () => manage("consumer"), "primary", {disabled:!ready}),
          button("刷新评分", () => {
            if (!busy) return refresh ? refresh() : manage();
          })
        ));
      }
      instructions.push(feedback);
      if (links.length) {
        instructions.push(div("scroll-panel", table(["评审编号", "身份", "已提交 / 分配", "创建时间", "评审链接"],
          links.map(link => [link.rater, roles[link.role], link.completed + " / " + link.total,
            localTime(link.created), actions(link)]))));
      }
      if (works.length) {
        instructions.push(el("details", {class:"panel"}, el("summary", {}, "逐幅查看评分均值"),
          div("scroll-panel", table(["作品编号", "图片", "专家人数", "O", "U", "消费者人数", "PI"],
            works.map(w => [w.ID, w.available ? "可用" : "缺失", w.n_expert, score(w.O), score(w.U),
              w.n_consumer, score(w.PI)])))));
      }
      section.replaceChildren(...instructions);
    }
    render(initial);
    return section;
  }
  window.PilotRatings = {panel};

  const content = document.getElementById("x2-content");
  if (!content) return;
  const key = new URLSearchParams(location.hash.slice(1)).get("key");
  window.addEventListener("hashchange", () => location.reload());

  function item([id, text], index, scale) {
    const options = Array.from({length:scale}, (_, i) =>
      el("label", {}, el("input", {type:"radio", name:id, value:i + 1, required:true}),
        el("span", {}, i + 1)));
    return el("fieldset", {}, el("legend", {}, (index + 1) + ". " + text),
      div("pr-scale", options),
      div("card-heading hint", el("span", {}, "非常不同意"), el("span", {}, "非常同意")));
  }

  function show(view) {
    notice("");
    window.scrollTo(0, 0);
    const {total, completed, questions, scale, ticket} = view;
    if (completed === total) {
      content.replaceChildren(div("card stack", el("h1", {}, "评价已完成"),
        p("感谢你的参与。已保存全部 " + total + " 幅作品的评价，可以关闭此页面。", "readable")));
      return;
    }
    const final = completed + 1 === total;
    const save = el("button", {class:"button primary", type:"submit", disabled:true},
      final ? "提交并完成评价" : "提交并查看下一幅");
    const image = el("img", {
      class:"pr-img", alt:"咖啡豆商品主图",
      onload:() => { save.disabled = false; },
      onerror:() => {
        save.disabled = true;
        notice("图片加载失败，请刷新页面重试。", "error");
      },
      src:"/rate/product/" + encodeURIComponent(ticket)
    });
    const product = div("card stack x2-work", image,
      div("card-heading", el("h2", {}, view.product), view.price && el("strong", {}, view.price)),
      view.brief && div("panel stack-sm", el("h3", {}, "任务书"), p(view.brief, "readable")));
    const form = el("form", {class:"card stack pr-question", autocomplete:"off"},
      p(view.brief ? "请参照常见的咖啡豆商品主图，评价这幅作品的构思与表达。请将创意与个人审美偏好、画面精细程度分开判断。" : "假设你近期打算购买日常饮用的咖啡豆，正在电商平台浏览商品。请根据主图、商品信息和价格回答。", "readable"),
      p("请逐题选择你的同意程度。1 表示非常不同意，" + scale + " 表示非常同意。", "readable"),
      questions.map((question, i) => item(question, i, scale)),
      p("每幅作品提交后即保存，无法修改。再次打开原链接可以继续评价。"),
      save);
    form.onsubmit = async event => {
      event.preventDefault();
      if (save.disabled) return;
      save.disabled = true;
      const scores = Object.fromEntries([...new FormData(form)].map(([id, value]) => [id, Number(value)]));
      form.inert = true;
      try {
        show(await api("/rate/api/submit", {key, ticket, scores}));
      } catch (error) {
        form.inert = false;
        save.disabled = error.status === 409;
        notice(error.message, "error");
        window.scrollTo(0, 0);
      }
    };
    content.replaceChildren(div("card-heading", el("h1", {}, "商品主图评价"),
      el("span", {class:"pill"}, "第 " + (completed + 1) + " 幅 / 共 " + total + " 幅")),
      div("x2-layout", product, form));
  }

  async function resume() {
    try {
      show(await api("/rate/api/state", {key}));
    } catch (error) {
      content.replaceChildren(div("card stack", el("h1", {}, "商品主图评价"),
        p(error.message, "readable"), row(button("重试", resume))));
    }
  }
  resume();
})();
