(() => {
  "use strict";
  const {el,button,field,notice}=Creative;
  const div=(cls,...nodes)=>el("div",{class:cls},nodes);
  const card=(...nodes)=>el("section",{class:"card stack"},nodes);
  const text=(s,cls="readable")=>el("p",{class:cls},s);
  const cap=s=>el("span",{class:"kicker"},s);
  const h=s=>el("h2",{},s);
  const list=items=>el("ol",{class:"pr-intent"},items.map(x=>el("li",{},x)));
  const choices=["own","ai","blank"];
  const agreement={
    5:["非常不同意","不同意","中立","同意","非常同意"],
    7:["非常不同意","不同意","有点不同意","中立","有点同意","同意","非常同意"]
  };
  const numeral=["","一","二","三"];
  const visible=node=>{
    const b=node.getBoundingClientRect();
    const shown=Math.min(innerHeight,b.bottom)-Math.max(b.top,0);
    return !document.hidden && node.isConnected && shown>=Math.min(b.height*.55,innerHeight*.45) && b.width>0 && b.height>0;
  };
  function create(s,ctx) {
    const {act,register,endpoint,current,stageRequest,busy,refresh}=ctx;
    const phase=s.phase, two=s.two_stage, unit=two?"阶段":"轮";
    let lastView=s, mountedAt=performance.now();
    const root=div("pr-root stack");
    const alive=()=>root.isConnected && current()?.seq===s.seq && !current()?.pause;
    const img=(file,n)=>el("img",{class:"pr-img",src:endpoint+"image/"+file+(s.access_scope?"?access="+s.access_scope:""),alt:"第"+numeral[n]+unit+"作品"});
    const tryRecord=(op,extra={})=>stageRequest(op,extra).catch(()=>null);
    const reference=(title,kind,...items)=>el("details",{class:"panel pr-ref",ontoggle:e=>{
      if(e.target.open && alive()) tryRecord("reference",{reference:kind});
    }},el("summary",{},title),items);
    // A receipt is sent after decode and a visible layout. The server gates the next step.
    // The server counts only short, acknowledged intervals with X1 on screen.
    function viewFirst(image, job, output, meter, receipt) {
      const total=s.view_seconds, fill=meter.firstElementChild, hint=meter.nextElementSibling;
      const reduced=matchMedia("(prefers-reduced-motion: reduce)").matches;
      // The animation uses visible browser time. Only the server can unlock advancement.
      let seen=receipt.viewed, displayed=seen, last=performance.now(), next=last+900;
      let active=true, watching=true, pending=false, advancing=false, fail=0, seconds;
      const sync=async (now, visibleNow)=>{
        pending=true;
        const v=await tryRecord("view_tick",{job,visible:visibleNow});
        pending=false;
        if(!alive())return;
        if(!v){
          next=performance.now()+600;
          if(++fail===3){err.hidden=false;refresh();}
          return;
        }
        fail=0;err.hidden=true;
        seen=Math.max(seen,v.viewed);
        active=visibleNow;
        // Measure the interval from dispatch. A slow reply must not add a second wait.
        next=now+Math.min(900,Math.max(100,(total-seen)*1000));
      };
      const reset=()=>{last=performance.now();watching=false;next=0;};
      document.addEventListener("visibilitychange",reset);
      const frame=now=>{
        if(!alive()){
          document.removeEventListener("visibilitychange",reset);
          return;
        }
        const wasWatching=watching;
        watching=visible(image) && !busy();
        // Never count a sleeping tab or interpolate indefinitely through a lost connection.
        if(watching && wasWatching){
          const dt=Math.max(0,Math.min(0.2,(now-last)/1000));
          displayed=Math.min(total,seen+3.25,displayed+dt);
        }
        last=now;
        const left=Math.max(0,total-displayed), value=Math.ceil(left);
        if(value!==seconds){
          seconds=value;
          output.textContent=value+" 秒";
          meter.setAttribute("aria-valuenow",value);
        }
        const scale="scaleX("+((reduced?value:left)/total)+")";
        if(fill.style.transform!==scale)fill.style.transform=scale;
        const msg=advancing || !left || displayed>=seen+3.25 ? "正在确认查看时间…"
          : watching?"稍作等待进入实验后续阶段":"请将图片移回可见区域以继续计时";
        if(hint.textContent!==msg)hint.textContent=msg;
        if(!pending && !advancing){
          if(watching && !left && seen>=total && now>=next){
            advancing=true;
            act("advance",{job}).finally(()=>{advancing=false;next=performance.now()+1000;});
          }else if(seen<total && ((active!==watching && !fail) || ((watching || fail) && now>=next))){
            sync(now,watching);
          }
        }
        requestAnimationFrame(frame);
      };
      requestAnimationFrame(frame);
    }
    function gate(target,controls,job,err,onShow) {
      let loaded=!job, running=false,tries=0;
      const step=async()=>{
        if(!alive()) return;
        if(!running && !busy() && visible(target)) {
          running=true;
          if(job && !loaded) {
            if(!target.complete || !target.naturalWidth) {setTimeout(step,450);running=false;return;}
            try {await target.decode();} catch {err.hidden=false;return;}
            if(!alive())return;
            loaded=!!await tryRecord("loaded",{job});
          }
          if(loaded && alive() && !busy() && visible(target)) {
            if(current().hidden || tries) await tryRecord("foreground");
            const receipt=alive() && !busy() && visible(target) && await tryRecord(job?"shown":"exposed",job?{job}:{});
            if(receipt) {
              if(alive() && onShow)onShow(receipt);
              if(alive()) {controls.forEach(b=>b.disabled=false);err.hidden=true;}
              return;
            }
          }
          if(++tries>3) err.hidden=false;
          running=false;
        }
        if(alive())setTimeout(step,tries>3?2200:350);
      };
      requestAnimationFrame(()=>requestAnimationFrame(step));
    }
    const err=el("div",{class:"notice warn inset",hidden:true},"显示确认未完成，请检查网络。",button("重新载入",()=>location.reload()));
    const status=text("输入后自动保存","saved");
    const submit=label=>div("pr-submit",status,el("button",{type:"submit",class:"button primary","data-action":"submit"},label));
    const form=el("form",{class:"stack"});
    const controls={};
    function input(k,title,max=s.instructions.prompt_limit) {
      const elem=el(k==="prompt"?"textarea":"input",{type:k==="prompt"?null:"text",name:k,required:true,
        maxlength:max,rows:k==="prompt"?6:null,autocomplete:"off"});
      elem.value=s.work[k]||"";
      controls[k]=elem;
      const count=el("span",{class:"hint"},elem.value.length+" / "+max);
      elem.addEventListener("input",()=>{count.textContent=elem.value.length+" / "+max;});
      return field(div("card-heading",title,count),elem);
    }
    function bind() {
      register(form,()=>Object.fromEntries(Object.entries(controls).map(([k,node])=>[k,node.value])),status);
    }
    if(phase==="pre" || phase==="survey") {
      const pre=phase==="pre";
      const names=two?["基本情况","回顾创作过程","回看最初的构思","看看你的最终作品"]:["基本情况","回想前两轮创作","回看最初的意图","回顾三轮创作","看看你的最终作品"];
      const subtitle=two?["请选择最符合你情况的选项。","请回想两个阶段的完整创作过程。","请对照最初的三个构思，回想第二阶段的修改。","请根据你对最终作品的感受回答。"]:["请选择最符合你情况的选项。","请把第一轮和第二轮放在一起考虑。","请对照你最初写下的三条意图，回想前两轮的修改。","请根据整个创作过程回答。","请根据你对第三轮作品的感受回答。"];
      const head=div("stack-sm",cap(pre?"开始前 · "+s.questions.length+" 题":"创作回顾 · "+s.page+" / "+(s.post_pages||4)),el("h1",{},names[s.page]),text(subtitle[s.page],"subtle"));
      form.classList.add("pr-question");
      if(s.intentions) form.append(div("panel",list(s.intentions)));
      for (const q of s.questions) {
        const options=el("div",{class:q.options?"pr-opts":"pr-scale"});
        const anchors=two && !pre && !q.options && agreement[q.scale];
        if(anchors)options.classList.add("pr-anchored");
        const values=q.options || Array.from({length:q.scale},(_,i)=>i+1);
        for (const v of values) options.append(el("label",{},el("input",{type:"radio",required:true,
            name:q.id,value:String(v),checked:s.work[q.id]===v}),el("span",{},v,
            anchors && el("small",{},anchors[v-1]))));
        const ends=q.scale===9?["非常低","非常高"]:["非常不同意","非常同意"];
        form.append(el("fieldset",{},el("legend",{},q.text),options,!pre && !anchors && div("card-heading hint",ends.map(x=>el("span",{},x)))));
      }
      form.append(submit(pre?"阅读任务书":s.page===(s.post_pages||4)?"提交问卷":"继续"));
      register(form,()=>Object.fromEntries([...form.querySelectorAll("input:checked")].map(x=>[x.name,pre?x.value:Number(x.value)])),status);
      root.append(head,s.final?div(two?"pr-grid pr-final-survey":"pr-grid",img(s.final,s.stages||3),card(form)):card(form));
      return [root];
    }
    const briefCopy=two && s.brief.brief==="请为「拾豆里」咖啡豆设计一张正方形的电商商品主图。这款咖啡豆每袋 200 克，面向日常饮用咖啡的消费者。商家希望这张图片能吸引顾客的注意，让他们对这款咖啡豆产生购买兴趣。\n\n请采用写实商品广告风格。画面呈现什么、如何呈现、突出什么，由你决定。"
      ? "请为「拾豆里」咖啡豆设计一张正方形的电商商品主图。这款咖啡豆每袋200克，面向日常饮用咖啡的消费者。商家希望这张图片能吸引顾客的注意，对这款咖啡豆产生购买兴趣。\n\n请采用写实商品广告风格。画面呈现什么、如何呈现、突出什么，由你决定。"
      : s.brief.brief;
    const brief=div("stack",cap("创作任务"),h(s.brief.title),
      div("pr-brief-copy",briefCopy.split(/\r?\n\s*\r?\n/).map(part=>text(part))));
    if(s.diagram)brief.append(el("figure",{class:"pr-diagram"},
      el("figcaption",{class:"hint"},"你马上将要创作的图片作为商品主图，会被放在红框中。"),
      el("img",{src:(s.preview?"/research/assets/":"/assets/")+s.diagram,alt:"两行电商商品列表。红色箭头指向左侧的主图位置。"})));
    const n=s.round, round="第"+numeral[n]+unit;
    const strip=div("pr-strip",cap("创作进度"),(two?[1,2]:[1,2,3]).map(k=>el("span",{class:k===n?"pr-current":k<n?"pr-past":""},(k<n?"✓ ":"")+"第"+numeral[k]+unit)));
    if(phase==="initial") {
      if(two)root.append(strip);
      form.append(h(s.instructions.goals),text(s.instructions.hint,"subtle"),
        ...[1,2,3].map(n=>input("i"+n,(two?"构思":"意图 ")+n,s.instructions.goal_limit)),el("hr",{class:"divider"}),
        input("prompt",s.instructions.draft));
      if(!two)form.append(text("确认后仍可查看初始提示词。下一步进入第一轮，本页不生成图片。","hint"));
      form.append(submit(s.initial_button));
      bind();
      root.append(div("pr-grid",div("card brief pr-sticky",brief),card(form)));
      return [root];
    }
    const refs=div("stack-sm",reference("任务书","task",brief),reference(two?"我的三个构思":"我的三条意图","intentions",list(s.intentions)),reference(two?"第一阶段提示词":"我的初始提示词","initial",text(s.initial)));
    const feed=div("stack");
    root.append(strip,div("pr-layout",div("pr-sticky stack",h(s.brief.title),refs),feed));
    const pair=()=>div("stack pr-pair",div("stack-sm pr-own",cap("我的提示词"),text(s.own)),
      el("hr",{class:"divider"}),div("stack-sm pr-ai",cap("AI建议"),text(s.suggestion)));
    if(s.locked_choice) {
      const options=choices.map((key,i)=>el("button",{type:"button",class:"button secondary",disabled:true,
        "aria-pressed":String(key===s.locked_choice)},(key===s.locked_choice?"✓ ":"")+s.labels[i]));
      feed.append(card(cap("第一阶段 · 已选择编辑起点"),div("pr-options pr-locked",pair(),
        div("stack",h("第二阶段的编辑起点"),text("选择已保存，进入第二阶段后可以自由编辑。","hint"),options))));
    }
    for (const r of s.history) {
      const latest=r.round===n && phase==="generate";
      const priorImage=s.retain_first && phase==="advice" && r.round===1;
      const box=div("stack-sm pr-history",cap("第"+numeral[r.round]+unit+" · 已提交"),
        s.locked_choice ? null : two && latest && r.file && !s.retain_first ?
          reference("查看已提交的提示词","history",text(r.prompt)):text(r.prompt));
      if(priorImage)box.classList.add("pr-first");
      if(r.file) {
        const image=img(r.file,r.round);
        const reload=button("图片加载失败，重新加载",()=>{reload.hidden=true;image.src=image.src;});
        reload.hidden=true;
        image.addEventListener("error",()=>{reload.hidden=false;});
        if(latest && two && n===1) {
          box.append(text("这是你第一阶段提示词生成的图片，请查看模型生成结果","pr-image-guide"));
        }
        box.append(image,reload);
        if(latest && two && n===1) {
          box.classList.add("pr-first");
          const left=Math.max(0,s.view_seconds-s.viewed);
          const output=el("strong",{class:"pr-seconds",role:"timer"},Math.ceil(left)+" 秒");
          const meter=div("pr-track",el("span",{style:"transform:scaleX("+(left/s.view_seconds)+")"}));
          for(const [k,v] of Object.entries({role:"progressbar","aria-label":"剩余查看时间（秒）",
            "aria-valuemin":0,"aria-valuemax":s.view_seconds,"aria-valuenow":Math.ceil(left)}))meter.setAttribute(k,v);
          box.append(err,div("pr-view",
            div("pr-timing",output,meter,text("稍作等待进入实验后续阶段","hint"))));
          gate(image,[],r.job,err,v=>viewFirst(image,r.job,output,meter,v));
        } else if(latest) {
          const next=button(s.advance,()=>act("advance",{job:r.job}),"primary",{disabled:true});
          box.append(err,div("pr-submit",text(two?"第二阶段已完成，请查看最终作品。":n===3?"三轮创作已完成":"查看作品后，继续下一轮。","hint"),next));
          gate(image,[next],r.job,err);
        }
      } else if(latest) {
        if(s.local_live && s.service_hold){
          const message = ["http_402","account_balance"].includes(s.service_hold) ? "请检查千问账户余额。" : "请核对千问密钥及模型权限。";
          box.append(h("生图服务已暂停"),text(message+" 提示词已保存，核对后可在本机研究后台恢复队列。"));
        } else if(two && n===1 && s.status==="review"){
          box.append(h("第一阶段提示词未通过图片服务审核"),text("请将本页实验编号提供给研究人员。"));
        } else if(s.status==="review"){
          box.append(h("这段文字未通过图片服务的内容审核"),text("请调整提示词后再提交。"),
            button("返回修改",()=>act("revise",{job:r.job}),"primary"));
        } else if(s.status==="failed") {
          box.append(h(two?"本阶段图片未生成":"本轮图片未生成"),text("提示词已保留，可以用原文再次尝试。"),
            button("用原文重试",()=>act("retry",{job:r.job}),"primary"));
        } else if(["uncertain","held","held_failure"].includes(s.status)) {
          box.append(h("这次生成需要核对"),text("文字和进度已保留，请向研究人员提供你的参与编号。页面将自动检查进度。"));
        } else {
          box.append(div("pr-wait",div("pr-spinner"),h(s.status==="queued"?"正在排队":"正在生成图片"),text("提示词已保存，请稍候。","hint")));
        }
      }
      feed.append(card(box));
    }
    if(phase==="advice") {
      const options=choices.map((key,i)=>button(s.labels[i],()=>act("choose",{choice:key}),"secondary",{disabled:true,"data-choice":key}));
      const drafts=pair();
      const guide=two ? el("p",{class:"hint pr-choice-guide"},
        "请你阅读",el("span",{class:"pr-beside"},"左侧"),el("span",{class:"pr-above"},"上方"),
        "AI建议的提示词，选择修改提示词的起点。")
        : text("选择后，你可以自由修改提示词。","hint");
      const section=card(cap(round+" · 选择编辑起点"),div("pr-options",drafts,
        div("stack pr-choice-panel",h("从哪里继续？"),guide,options,err)));
      section.classList.add("pr-current-card");
      feed.append(section);
      gate(drafts.lastElementChild,options,null,err);
    }
    if(phase==="compose") {
      if(s.suggestion) form.append(reference("查看我的提示词和AI建议","advice",pair()));
      const remind=text("如果已经写好，可以提交生成。你也可以继续修改。","notice inset");
      remind.hidden=true;
      form.append(input("prompt",round+"提示词"));
      if(!two)form.append(text(s.instructions.edit,"hint"));
      form.append(remind,submit(s.buttons));
      bind();
      const guide=two && n===2 && el("p",{class:"pr-edit-guide"},
        s.suggestion?"请你在上一阶段选择的基础上，":"请你在第一阶段提示词的基础上，",
        "继续自由编辑提示词。本次提交后系统会生成商品主图，作为你本次实验的最终作品。");
      const box=card(cap(round+" · 编辑"),guide,form);
      box.classList.add("pr-current-card");
      feed.append(box);
      if(s.reminder) {
        const tick=()=>{
          if(!alive())return;
          const v=current();
          if(lastView!==v){lastView=v;mountedAt=performance.now();}
          remind.hidden=document.hidden || v.elapsed+(performance.now()-mountedAt)/1000<v.reminder;
          if(remind.hidden)setTimeout(tick,1600);
        };
        setTimeout(tick,200);
      }
    }
    return [root];
  }
  function mounted(s,workspace) {
    requestAnimationFrame(()=>{
      const target=workspace.querySelector(".pr-current-card");
      if (s.two_stage && s.phase==="generate" && s.round===1 && s.history?.[0]?.file) {
        workspace.querySelector(".pr-first .pr-image-guide")?.scrollIntoView({block:"start"});
      } else if (s.phase==="generate") workspace.querySelectorAll(".pr-history").item(s.round-1)?.scrollIntoView({block:"start"});
      else if(target && (s.round>1 || (s.retain_first && s.phase==="advice" && s.history.length))) {
        target.scrollIntoView({block:target.offsetHeight>innerHeight-145?"start":"end"});
      }
      else window.scrollTo(0,0);
    });
  }
  window.PilotPage={create,mounted};
})();
