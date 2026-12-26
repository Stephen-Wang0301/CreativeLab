(() => {
  "use strict";
  const {el,api,button,anchor,field,notice,table,localTime,identifier}=Creative;
  const div=(cls,...children)=>el("div",{class:cls},children);
  const card=(...c)=>el("section",{class:"card stack"},c);
  const stack=(...c)=>div("stack pr-admin",c);
  const row=(...c)=>div("button-row",c);
  const text=(v,cls="readable")=>el("p",{class:cls},v);
  const hint=v=>text(v,"hint");
  const h=v=>el("h2",{},v);
  const sub=v=>el("h3",{},v);
  const detail=(name,...items)=>el("details",{class:"panel"},el("summary",{},name),div("stack",items));
  const pick=(items,value)=>el("select",{},items.map(([k,t])=>el("option",{value:k,selected:k===value},t)));
  const at=t=>t?localTime(t*1000):"—";
  const names={"qwen-image-3.0":"千问 3.0 标准版","qwen-image-3.0-pro":"千问 3.0 Pro","wan2.6-t2i":"万相 2.6"};
  const groups=[["G0","G0 · 自主创作"],["G1","G1 · 首图前"],["G2","G2 · 首图后"]];
  const links=url=>row(anchor("下载完整研究数据 ZIP",url("raw.zip",true),"primary"),anchor("下载分析宽表 CSV",url("analysis.csv",true)));
  const safe=async fn=>{try{return await fn();}catch(e){notice(e.message,"error");window.scrollTo(0,0);}};
  function resolution(j,url,refresh) {
    return button(j.status==="held_failure"?"再允许重试一次":j.status==="held"?"恢复查询或下载":"确认接口未受理",()=>safe(async()=>{
      const reason=prompt("请先核对服务商记录，再填写依据。此操作将写入干预记录。");
      if(reason) {await api(url("resolve/"+j.id),{reason,decision:j.status==="held_failure"?"extra_try":j.status==="held"?"resume":"rejected"});refresh();}
    }));
  }
  function holds(x,url,refresh){
    return (x.holds||[]).map(item=>div("notice warn inset",text("接口暂停 · "+item.reason+"　请检查账户余额、密钥或权限。"),
      button("已核实，恢复队列",()=>safe(async()=>{
        if(confirm("将继续排队中的真实请求，确认恢复？")) {
          await api(url("release-hold"),{scope:item.scope});await refresh();
        }
      }))));
  }
  function overview(x,invite,url,label,refresh,quota) {
    const stats=[[x.enrolled+" / "+x.cap,"报名 / 名额"],[x.assigned,quota?"已分组":"已提交初始提示词"],[x.completed,"完成后测"],[x.waiting,"生图处理中"]];
    return stack(card(div("card-heading",h(x.two_stage?"阶段一 · 两阶段文生图":"阶段一 · 三轮文生图"),text(x.demo?(Creative.mount?"在线演练 · 仅模拟图":"本机演练 · 仅模拟图"):x.enabled?"已开启真实生图":"真实生图关闭","pill")),
      quota && hint((x.demo?"正式模拟 · 独立记录，不调用千问。":"正式实验 · 真实生图。")+"领号时在 G1 和 G2 间等概率随机分配，一组满后分入另一组。退出与未完成记录仍占名额。"),
      x.local_live && hint(Creative.mount?"内部实测 · 可指定组别或随机分配。每个阶段调用一次千问 3.0 标准版。定向预览使用模拟图。":x.two_stage?"本机实测 · 可指定组别或随机分配。每个阶段调用一次千问 3.0 标准版。后台定向预览使用模拟图。":"本机实测 · 开始页可指定分组或选择随机。L- 编号单独保存，三轮均使用千问 3.0 标准版。后台定向预览仍使用模拟图。"),
      hint("当前查看 "+x.batch.release_code+"　"+x.batch.data_directory+"　"+names[x.model]),
      div("metric-grid",stats.map(([value,title])=>div("metric",el("span",{class:"value"},value),el("span",{class:"label"},title)))),
      table(["组别","建议介入","已分组","主动选择","保存图片","已完成"],x.groups.map(g=>[g.group,x.two_stage?({G0:"无建议",G1:"先选起点，后看首图",G2:"先看首图，后选起点"})[g.group]:g.advice?"第 "+g.advice+" 轮":"全程自主",quota?g.assigned+" / "+quota.limits[g.group]:g.assigned,g.choices,g.images,g.completed])),
      holds(x,url,refresh),x.enrolled>0 && links(url)),invite,
      card(h("生成与存档"),text("平均生成等待 "+(x.latency==null?"暂无记录":x.latency+" 秒")+"　·　估计占用 ¥"+x.cost.toFixed(2)+"　·　预算余额 ¥"+(x.budget-x.cost).toFixed(2)),
        hint("按方案参考单价预留。模拟图免费，真实费用以服务商账单为准。"),
        row(Object.entries(x.jobs).map(([k,v])=>text(label(k)+" "+v,"pill"))),
        x.issues.map(j=>row(text(j.code+" · "+j.id+" · "+label(j.status),"mono"),resolution(j,url,refresh))),
        text("待同步 "+x.unsynced.length+" 人　·　归档异常 "+Object.keys(x.archive_errors).length+" 项"),
        row(button("刷新状态",refresh),button("同步数据目录",()=>safe(async()=>{await api("/research/api/sync",{});refresh();})))),
      card(h("当前进度"),table(["环节","人数"],Object.entries(x.phases))));
  }
  function report(x,url,localURL,refresh) {
    if(x.two_stage) return stack(
      card(h("两阶段数据与盲评"),text("本版本共 "+x.total+" 份记录。导出保留未完成与退出记录。"),
        x.total>0&&links(url),hint("宽表关联 H1、H2、两张图片、呈现顺序、选择和后测。完整数据另含过程日志、盲评明细与中介待编码表。"),
        hint("下表按内容批次汇总。若同一批次包含不同的首图时长或问卷，请按宽表中的登记版本（enrolled_release）和首图规定秒数（X1_required_seconds）区分。")),
      PilotRatings.panel(x.ratings,url,localURL,refresh),
      card(h("已完成的创作"),hint("计时单位为秒。第一阶段包括填写意图；第二阶段从编辑框载入起计。"),
        table(["组别","人数","第一阶段","第二阶段","实现自评","重构自评"],x.groups.map(g=>[g.group,g.count,g.ET1,g.ET2,g.GA_self,g.GR_self])),
        table(["组别","监控","自主性受挫","作品归属","原创性 O","适切性 U","购买意愿 PI"],x.groups.map(g=>[g.group,g.E,g.AF,g.OW,g.O,g.U,g.PI])),
        hint("各组盲评分数按已评分作品等权平均。自评单题仅作辅助。")),
      card(h("数据核对"),hint("保留全部记录，标记供研究人员核查。"),Object.keys(x.flags).length?table(["标记","记录数"],Object.entries(x.flags)):text("暂无待核对项。")));

    return stack(card(h("整理与下载"),text("当前批次共 "+x.total+" 份记录。导出保留退出、重开和未完成记录，可按状态筛选。"),
      x.total>0&&links(url),hint("压缩包中按匿名编号归档提示词、图片、版本和事件。问卷按题保存，另附宽表、长表、变量字典及待编码表。")),
      card(h("完成者概况"),hint("用时以秒计。目标实现与目标重构两列为后测自评的组内均值。行为中介另行编码。"),
        table(["组别","完成","首轮用时","第二轮","第三轮","实现自评","重构自评"],x.groups.map(g=>[g.group,g.count,g.ET1,g.ET2,g.ET3,g.GA_self,g.GR_self])),
        table(["组别","监控","自主性受挫","心理努力","操作负担","归属感"],x.groups.map(g=>[g.group,g.E,g.AF,g.ME,g.OP,g.OW]))),
      card(h("数据核对"),hint("标记仅供检查，全部保留。"),Object.keys(x.flags).length?table(["标记","记录数"],Object.entries(x.flags)):text("暂无待核对项。")));
  }
  function person(b,path) {
    const s=b.responses,m=s.main,two=!!s.two_stage,unit=two?" 阶段":" 轮";
    const first=m.rounds?.[0];
    const show=obj=>table(["项目","回答"],Object.entries(obj||{}));
    const rounds=m.rounds||[];
    const compare=div("stack");
    const side=()=>compare.replaceChildren(div("equal-columns",
      [...(two?[]:[["初始提示词 H₀",m.H0]]),...rounds.map(r=>[two?"H"+r.round:"第 "+r.round+" 轮",r.prompt]),...(m.advice?[["AI建议",m.advice]]:[])].map(([k,v])=>div("panel stack-sm",sub(k),text(v||"尚未确认")))));
    const pictures=()=>compare.replaceChildren(div("pr-line",rounds.filter(r=>r.file).map(r=>div("stack-sm",sub("第 "+r.round+unit),
       el("a",{href:path+"/image/"+r.file,target:"_blank",rel:"noopener"},el("img",{class:"pr-mini",src:path+"/image/"+r.file,alt:"第 "+r.round+unit}))))));
    const timeline=()=>compare.replaceChildren(table(["时间","环节","事件",two?"阶段":"轮次"],b.events.map(e=>[localTime(e.at),e.phase,e.type,e.details.round||"—"])));
    side();
    return stack(row(text(m.group||"尚未分组","pill"),text((m.round?"第 "+m.round+unit+" · ":"")+b.assignments.main_material.title)),
      two&&div("panel stack-sm",sub("首图与选择起点的顺序"),text(({advice_first:"先选起点再看图",image_first:"先看图再选起点",no_advice:"全程自主创作"})[m.order]||"尚未提交第一阶段"),
        hint("分配方式　"+(m.allocation==="remaining"?"另一组已满":!s.test_group || s.test_group==="random"?"随机":(Creative.mount?"在线测试指定 ":"本机指定 ")+s.test_group)),
        hint("首图可见 "+at(first?.shown)+" · 已查看 "+(first?.visible_seconds||0).toFixed(1)+" 秒 · 完成 "+at(first?.advanced)),
        hint("建议可见 "+at(m.exposed)+" · 选择提交 "+at(m.choice?.selected))),
      row(button("文本对照",side),button("图片对照",pictures),button("创作时间线",timeline)),compare,
      detail("前测",show(m.pre)),sub("最初的三条意图"),el("ol",{},(m.I0||[]).map(x=>el("li",{},x))),
      ...two?[]:[sub("初始提示词 H₀"),text(m.H0||"尚未确认")],m.advice&&detail("AI建议与选择",text(m.advice),
        text(m.choice?"起点 "+m.choice.S+" · "+m.choice.CT+" 秒":"尚未选择"),text("展示于 "+at(m.exposed))),
      (m.rounds||[]).map(r=>div("panel stack",sub("第 "+r.round+unit+" · "+(r.origin||"待选择")),
        r.origin&&r.origin!=="independent"&&detail("载入文字",text(r.start_text||"空白")),text(r.prompt||"尚未提交"),
        r.file&&el("a",{href:path+"/image/"+r.file,target:"_blank",rel:"noopener"},el("img",{class:"pr-mini",src:path+"/image/"+r.file,alt:"第 "+r.round+unit})),
        hint("编辑 "+(r.edit_seconds??"—")+" 秒 · 提交 "+at(r.submitted)+" · 保存 "+at(r.stored)+" · 加载 "+at(r.loaded)+" · 展示 "+at(r.shown)))),
      detail("后测 · "+Object.keys(m.answers||{}).length+(two?" / 11":" / 14"),show(m.answers)),
      !["done","restarted","withdrawn"].includes(s.phase)&&detail("当前填写内容",show(s.work)),
      detail("生图记录",table([two?"阶段":"轮次","尝试","模型","种子","状态","错误"],b.generation.map(j=>[j.round,j.attempt,j.model,j.seed,j.status,j.error])),
        el("pre",{},JSON.stringify(b.generation,null,2))));
  }
  function trials(c) {
    const {settings,url}=c, status=settings.generation_status||{};
    const model=pick(Object.entries(names),c.config.generation.model);
    const promptBox=el("textarea",{maxlength:800,rows:4},c.config.main_briefs[0].advice);
    const seed=el("input",{type:"number",value:20261220});
    const budget=el("input",{type:"number",value:100,min:1,max:1000});
    const log=div("stack");
    let command=identifier().slice(0,24);
    async function load() {
      const x=await api(url("trials"));
      log.replaceChildren(...holds(x,url,load),text("累计预留 "+x.used+" 分"),...x.items.map(j=>div("panel stack-sm",
        text(names[j.model]+" · "+j.status+" · "+(j.ended?(j.ended-j.created).toFixed(1)+" 秒":"处理中")),
        hint("种子 "+j.seed+"　"+j.body.input.messages[0].content[0].text),
        j.file&&el("img",{class:"pr-mini",src:url("trials/"+j.file),alt:"联调结果"}),
        j.error&&text(j.error),["uncertain","held"].includes(j.status)&&resolution(j,url,()=>safe(load)))));
    }
    const send=button("确认付费生成一张",()=>safe(async()=>{
      if(!confirm("本次调用 "+names[model.value]+"，预计 "+settings.model_rates[model.value]+" 分，将发送以上联调提示词。继续？")) return;
      send.disabled=true;
      try {
        await api(url("trials"),{model:model.value,prompt:promptBox.value,seed:+seed.value,command,budget_fen:+budget.value,confirm:true});
        command=identifier().slice(0,24);await load();
      } finally {send.disabled=false;}
    }),"primary",{disabled:!status.enabled});
    return card(h("独立接口联调"),text((status.host||"请核对服务配置")+" · "+(status.key?"已配置凭据":"未配置凭据")+" · "+(status.enabled?"真实调用已开启":"真实调用关闭")),
      hint("日常演练始终使用模拟图。若要单独测试真实图片，请在电脑上运行 Start_API_Lab.bat。每次调用前均需确认，费用按参考价估算。"),
      field("模型",model),field("测试提示词",promptBox),row(field("种子",seed),field("独立累计上限（分）",budget)),
      row(send,button("刷新联调结果",()=>safe(load))),log);
  }

  function preview(c) {
    const {settings,config,url}=c;
    const group=pick(groups,"G2"), task=pick(config.main_briefs.map(t=>[t.id,t.title]),config.main_briefs[0].id);
    const source=pick([["draft","当前草稿"],...settings.revisions.filter(r=>r.pilot).map(r=>[String(r.id),"已发布 "+r.release_code])],"draft");
    const staged = config.schema==="creative-2s-v1";
    const phases2=[["pre","基本情况"],["initial","第一阶段 · 意图与提示词"],["advice","第一阶段 · 比较提示词和AI建议，选择编辑起点"],
      ...[1,2].flatMap(i=>[...(i===2?[["compose2","第二阶段 · 编辑提示词"]]:[]),...[["wait","生成中"],["fail","生成失败"],["image","查看图片"]].map(([v,k])=>[v+i,"第 "+i+" 阶段 · "+k])]),
      ...[1,2,3].map(i=>["survey"+i,"创作回顾第 "+i+" 页"]),["done","完成页"]];
    const phases=[["pre","基本情况"],["initial","初始意图与初始提示词"],["advice","比较提示词和AI建议"],
      ...[1,2,3].flatMap(i=>[["compose","编辑"],["wait","等待生图"],["fail","生成失败"],["image","查看图片"]].map(([v,k])=>[v+i,"第 "+i+" 轮 · "+k])),
      ...[1,2,3,4].map(i=>["survey"+i,"后测第 "+i+" 页"]),["done","完成页"]];
    const phase=pick(staged?phases2:phases,"pre"), choice=pick(config.flow.choices.map((x,i)=>[x,config.flow.choice_labels[i]]),"own");
    const speed=pick([["real","方案原时间"],["fast","加速演示（新版看图 3 秒）"]],"real");
    const screen=div("stack"),history=div("stack-sm");
    const links=x=>row(anchor("独立打开",x.url),anchor("下载预览数据",url("previews/"+x.id+"/raw.zip")));
    function show(x){
      const frame=el("iframe",{class:"pr-preview",src:x.url,title:"阶段一被试端预览"});
      const newTab=el("a",{class:"button secondary",target:"_blank",rel:"noopener",href:x.url},"在新窗口打开");
      screen.replaceChildren(row(newTab,anchor("下载该次数据",url("previews/"+x.id+"/raw.zip"))),frame);
      frame.scrollIntoView({block:"nearest"});
    }
    const list=async()=>{
      const results=await api(url("previews"));
      history.replaceChildren(...results.previews.filter(x=>x.options.pilot).map(x=>row(text(localTime(x.created)+" · "+x.options.group+" · "+x.options.start_phase,"hint"),button("继续",()=>show(x)),links(x))));
    };
    source.onchange=()=>{
      task.disabled=source.value!=="draft";
      const isTwo=task.disabled?settings.revisions.find(r=>String(r.id)===source.value)?.two_stage:staged;
      phase.replaceChildren(...(isTwo?phases2:phases).map(([value,label])=>el("option",{value},label)));
      group.onchange();
    };
    group.onchange=()=>{phase.querySelector('[value=advice]').disabled=group.value==="G0";if(group.value==="G0"&&phase.value==="advice")phase.value="initial";};
    const create=button("开始定向预览",()=>safe(async()=>{
      const draft=source.value==="draft";
      if(draft&&c.changed())throw Error("请先保存当前草稿，再创建预览。");
      create.disabled=true;
      try {
        const data=await api(url("previews"),{source:draft?"draft":"published",revision:draft?undefined:+source.value,
          editor_version:settings.editor_version,speed:speed.value,options:{group:group.value,choice:choice.value,start_phase:phase.value,main_brief:draft?task.value:undefined}});
        show(data);await list();
      }finally{create.disabled=false;}
    }),"primary");
    if(c.jump){
      group.value=c.jump.group;phase.value=c.jump.phase;
      setTimeout(()=>{if(create.isConnected)create.click();},0);
    }
    return card(h("定向预览"),hint("自动补齐选定节点之前的操作。预览编号和图片独立保存，不占采集名额。已发布版本默认预览第一份任务。"),
      row(field("材料来源",source),field("任务",task),field("分组",group)),
      row(field("开始节点",phase),field("补齐时采用的起点",choice),field("时间",speed)),row(create,button("查看近期预览",()=>safe(list))),history,screen);
  }
  let jump=null;
  function protocol(c) {
    const {settings,config:f,section,dirty,setSection,persist}=c, flow=f.flow,gen=f.generation;
    const changed=()=>JSON.stringify(f)!==JSON.stringify(settings.saved_draft||settings.active?.protocol||{});
    const state=text("","hint");
    function mark() {
      dirty(changed());state.textContent=changed()?"有未保存的修改":settings.saved_draft?"已保存为草稿":"与当前版本一致";
    }
    function input(obj,k,name,multiline=false) {
      const arr=Array.isArray(obj[k]);
      const control=el(multiline?"textarea":"input",{type:multiline?null:typeof obj[k]==="number"?"number":"text",rows:multiline?4:null});
      control.value=arr?obj[k].join("\n"):obj[k];
      control.oninput=()=>{obj[k]=arr?control.value.split("\n"):control.type==="number"?Number(control.value):control.value;mark();};
      return field(name,control);
    }
    const tabs=[["overview","流程总览"],["preview","定向预览"],["edit","流程编辑"],["materials","材料设置"],["review","检查与发布"],["trials","接口联调"]];
    const localLive = settings.generation_status?.local_live, two=f.schema==="creative-2s-v1";
    if(localLive) tabs.pop();
    const content=stack();
    const goto=(group,phase)=>{jump={group,phase};setSection("preview");};
    const jumpBtn=(label,g,phase)=>button(label,()=>goto(g,phase),"secondary",{class:"text-button"});
    if(section==="overview" && two)content.append(card(h("三组 · 两个阶段 · 集中后测"),
      text("前测 5 题 → 三条意图与 H1 → 生成 X1。第一次提交完成后按组呈现，H1 是生成首图的提示词，也可用作编辑起点。"),
      hint("点击下面的环节，用已保存方案进行定向预览。预览使用模拟图片。"),
      groups.map(([g])=>div("panel stack-sm",sub(g+"　"+({G0:"自主创作",G1:"先选起点再看首图",G2:"先看首图再选起点"})[g]),
        row(jumpBtn("前测",g,"pre"),jumpBtn("第一阶段 · 提交 H1",g,"initial"),
          g==="G1"&&jumpBtn("比较并选择",g,"advice"),jumpBtn("查看 X1 · "+flow.first_view_seconds+" 秒",g,"image1"),
          g==="G2"&&jumpBtn("比较并选择",g,"advice")),
        row(jumpBtn("第二阶段 · 编辑 H2",g,"compose2"),jumpBtn("查看 X2",g,"image2"),jumpBtn("创作回顾",g,"survey1")))),
      hint(flow.retain_first ? "首图计时 "+flow.first_view_seconds+" 秒，提示为“稍作等待进入实验后续阶段”。G1 选择后保留提示词、AI建议和已锁定的选择。G2 看图结束后保留 H1 和 X1，再展示同样的提示词、AI建议和选择按钮。" : "三组首图可见时间均为 "+flow.first_view_seconds+" 秒。G1 选好后才展示首图，G2 看完后收起首图再选起点。G0 直接从 H1 继续。"),
      flow.retain_first && hint("第二阶段保留 H1 和 X1。G1、G2 无论选哪种起点，都能展开“查看我的提示词和AI建议”。G0 直接从 H1 继续。CT 从AI建议首次可见计至选择，扣除暂停和页面后台时长。"),
      text("后测 3 页共 11 题。提交后在「整理与下载」发放专家与消费者独立盲评链接。")));
    if(section==="overview" && !two)content.append(card(h("三组 · 三轮 · 一次后测"),text(localLive ?
      "本机选组或随机 → 知情同意 → 基本情况 → 任务书、三条意图与初始提示词 → 按组进入创作" :
      "知情同意 → 基本情况 → 任务书、三条意图与初始提示词 → 等比例区组随机"),
      hint("点击节点可用已保存的方案进入相应预览。"),
      groups.map(([key])=>div("stack-sm",div("pr-branch",sub(key),[1,2,3].map(n=>div("stack-sm",sub("第 "+n+" 轮"),
        row(flow.advice_round[key]===n?jumpBtn("比较并选择起点",key,"advice"):hint("沿用上轮提示词"),jumpBtn("编辑",key,"compose"+n),jumpBtn("看图",key,"image"+n))))),
        row(jumpBtn("前测",key,"pre"),jumpBtn("任务书和初始提示词",key,"initial"),jumpBtn("集中后测",key,"survey1")))),
      hint("首图进入可见区域并点击继续后，G2 才收到AI建议。三组均在最终图展示后完成 4 页共 14 题。"),
      row(button("去预览",()=>setSection("preview"),"primary"),button("调整咖啡任务",()=>setSection("materials")))));
    if(section==="preview"){content.append(preview({...c,changed,jump}));jump=null;}
    if(section==="trials")content.append(trials(c));
    if(section==="edit"){
      const model=pick(Object.entries(names),gen.model);
      model.disabled=!!localLive;
      const size=pick([["1280*1280","1280 × 1280"],["1024*1024","1024 × 1024"]],gen.size);
      size.onchange=()=>{gen.size=size.value;mark();};
      model.onchange=()=>{gen.model=model.value;gen.unit_fen=settings.model_rates[model.value];mark();setSection("edit");};
      content.append(card(h("编辑与生成"),hint(two?"两阶段各生成一张，同一人的种子固定。首图累计可见 "+flow.first_view_seconds+" 秒，结束后自动继续。":"每轮一张，同一参与者三轮种子固定。原文提交，关闭自动改写。"),
        row(field("模型",model),field("尺寸",size),input(f.durations_seconds,"compose","编辑提醒秒数（0 关闭）")),
        row(input(f,"cap","招募人数"),input(gen,"unit_fen","单张估价（分）"),input(gen,"budget_fen","版本预算（分）")),
        h("提示词与意图"),input(f.instructions,"goals","意图标题"),input(f.instructions,"hint","意图说明"),
        input(f.instructions,"draft","提示词填写说明"),input(f.instructions,"edit",two?"第二阶段说明":"每轮说明"),
        row(input(f.instructions,"goal_limit","每条意图上限"),input(f.instructions,"prompt_limit","提示词字数上限")),
        h("操作按钮"),input(flow,"initial",two?"第一阶段提交":"初始提示词确认"),flow.choice_labels.map((_,i)=>input(flow.choice_labels,i,["本人提示词","AI建议","空白"][i])),
        input(flow,"submit",two?"第二阶段提交":"每轮提交"),row(!two&&input(flow,"advance","前两轮继续"),input(flow,"finish",two?"最终图后继续":"第三轮继续"))));
    }
    if(section==="materials")content.append(card(h("材料与招募说明"),input(f,"label","方案名称"),input(f,"title","参与者端标题"),
      input(f,"consent","知情同意",true),input(f,"contact","联系方式")),
      card(h("创作任务"),two&&el("img",{class:"pr-mini",alt:"主图位置示意",src:"/research/assets/"+flow.diagram}),hint("多任务按版本平衡抽取。同一任务的 G1 与 G2 使用相同的AI建议。"),
        f.main_briefs.map((t,i)=>div("panel stack",row(input(t,"id","任务编号"),input(t,"title","任务名称")),
          input(t,"brief","任务书",true),input(t,"advice","AI建议",true),
          f.main_briefs.length>1&&button("移除此任务",()=>{f.main_briefs.splice(i,1);mark();setSection(section);}))),
        row(button("添加任务",()=>{f.main_briefs.push({id:"task-"+identifier().slice(0,5),title:"",brief:"",advice:""});mark();setSection(section);}))),
      card(h("问卷内容"),detail("前测 · "+f.pre.length+" 题",f.pre.map((q,i)=>div("stack-sm",input(q,"text",q.id),input(q,"options","选项，每行一项",true),
        i>0&&button("上移一题",()=>{f.pre.splice(i-1,0,...f.pre.splice(i,1));mark();setSection(section);})))),
        (two?[1,2,3]:[1,2,3,4]).map(i=>detail("后测第 "+i+" 页",f.post.filter(q=>q.page===i).map(q=>input(q,"text",q.id+" · "+q.scale+" 点"))))));
    if(section==="review"){
      const result=div("stack-sm"),publish=button("发布为 "+settings.next_version,()=>{
        if(!changed()&&confirm("发布当前草稿？后续新报名使用新版本。"))c.save();
      },"primary",{disabled:true});
      content.append(card(h("检查与发布"),text("按当前估价，完成 "+f.cap+" 人、每人 "+flow.rounds+" 张共需 ¥"+(gen.unit_fen*f.cap*flow.rounds/100).toFixed(2)+"。"),
        hint("发布会创建新的内容批次。请先保存草稿并暂停新报名。"),row(button("检查方案",()=>safe(async()=>{
          const x=await api(c.url("flow-inspect"),{protocol:f});
          const fields={instructions:"输入说明和上限",main_briefs:"任务与建议",generation:"生图参数",consent:"知情说明",pre:"前测",post:"后测",durations_seconds:"提醒时间",flow:"流程按钮",cap:"招募人数"};
          result.replaceChildren(text(x.valid?"检查通过":"请修正以下问题"),x.errors.map(e=>text(e,"notice error")),hint("与已发布版不同的字段　"+x.changes.map(k=>fields[k]||k).join("、")));
          publish.disabled=!x.valid||changed()||settings.recruiting||!settings.saved_draft;
        })),publish),result,row(button("下载方案 JSON",c.download),field("导入方案",c.upload))));
    }
    mark();
    return stack(card(div("card-heading",h(f.label),text(settings.recruiting?"招募开放":"暂停招募","pill")),
      hint("当前发布版本 "+(settings.active?.release_code||"无")+"　·　下次发布 "+settings.next_version+"　·　"+names[gen.model]),
      row(button(settings.recruiting?"暂停新报名":"开放新报名",c.toggle),button("更换通用口令",c.rotate),
        button("保存草稿",()=>{if(!settings.saved_draft||settings.saved_draft.schema===f.schema||confirm("保存会替换先前的旧方案草稿，继续？"))persist();},"primary"),state)),
      row(tabs.map(([key,label])=>button(label,()=>setSection(key),section===key?"primary":"secondary"))),content);
  }
  window.PilotAdmin={protocol,overview,report,person,trials};
})();
