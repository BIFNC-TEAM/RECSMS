/* Optional account-scoped walkthrough. Navigation never changes document data. */
window.StandardsOnboarding=(()=>{
 let current=null,steps=[];
 const line=(wide=false)=>`<i class="mini-line ${wide?'wide':''}"></i>`;
 function illustration(scene){
  const rows=Array.from({length:3},()=>`<div class="mini-list-row">${line(true)}${line()}</div>`).join('');
  const pictures={
   home:`<div class="mini-metrics">${['files','tasks','published'].map(icon=>`<span>${uiIcon(icon)}${line()}</span>`).join('')}</div><div class="mini-two-panels"><div>${rows}</div><div class="mini-calendar">${uiIcon('tasks')}${line(true)}${line()}</div></div>`,
   directory:`<div class="mini-folder-list">${['files','folder','folder','folder'].map((icon,i)=>`<div class="${i===1?'selected':''}"><span>${uiIcon(icon)}</span>${line(true)}<b>›</b></div>`).join('')}</div>`,
   search:`<div class="mini-search">${uiIcon('search')}${line(true)}<b></b></div><div class="mini-filters"><span></span><span></span><span></span></div>${rows}`,
   editor:`<div class="mini-editor-bar"><b>B</b><em>I</em><u>U</u><span></span></div><div class="mini-paper">${line()}${line(true)}${line(true)}<div class="mini-selection">${line(true)}</div>${line(true)}${line()}</div>`,
   review:`<div class="mini-review-flow"><span>起草</span><b>›</b><span class="selected">评审</span><b>›</b><span>发布</span></div><div class="mini-review-note">${uiIcon('published')}<div>${line(true)}${line()}${line(true)}</div></div>`,
   tasks:`<div class="mini-task-list">${['tasks','published','tasks'].map((icon,i)=>`<div><span class="task-${i}">${uiIcon(icon)}</span><div>${line(true)}${line()}</div><b></b></div>`).join('')}</div>`,
   help:`<div class="mini-help-icon">${uiIcon('help')}</div><div class="mini-help-lines">${line()}${line(true)}${line(true)}${line()}</div>`,
   favorites:`<div class="mini-saved-heading">${uiIcon('favorites')}${line(true)}</div><div class="mini-folder-list">${[0,1,2].map(()=>`<div><span>${uiIcon('files')}</span>${line(true)}<b class="mini-star">☆</b></div>`).join('')}</div>`,
   admin:`<div class="mini-settings-title">${uiIcon('admin')}${line()}</div><div class="mini-setting-rows">${[0,1,2].map((_,i)=>`<div>${line(true)}<span class="mini-switch ${i===1?'off':''}"></span></div>`).join('')}</div>`,
   profile:`<div class="mini-user-avatar">${uiIcon('profile')}</div><div class="mini-profile-fields">${line()}<span></span>${line()}<span></span></div>`
  };
  const icon={directory:'folder',editor:'files',review:'published'}[scene]||scene;
  return `<div class="tour-art" aria-hidden="true"><span class="tour-orbit"></span><span class="tour-spark spark-one"></span><span class="tour-spark spark-two"></span><div class="tour-browser"><div class="mini-browser-bar"><i></i><i></i><i></i></div><div class="mini-app"><div class="mini-sidebar">${uiIcon('home')}${uiIcon('files')}${uiIcon('tasks')}</div><div class="mini-content scene-${scene}">${pictures[scene]}</div></div></div><span class="tour-art-badge">${uiIcon(icon)}</span></div>`;
 }
 function close(){
  if(!current)return;const entry=current;current=null;
  window.removeEventListener('resize',place);window.removeEventListener('scroll',place,true);
  entry.dialog.close();entry.dialog.remove();entry.focus.remove();entry.onClose?.();
  const restore=entry.trigger?.isConnected?entry.trigger:document.querySelector('.app-sidebar [data-page="files"]');restore?.focus({preventScroll:true});
 }
 function place(){
  if(!current)return;
  const {dialog,focus,index}=current,r=document.querySelector(steps[index].target)?.getBoundingClientRect();
  const visible=r&&r.width&&r.height&&r.bottom>0&&r.top<innerHeight&&r.right>0&&r.left<innerWidth,margin=16,width=Math.min(440,innerWidth-margin*2);dialog.style.width=width+'px';
  const height=dialog.offsetHeight;let x=(innerWidth-width)/2,y=(innerHeight-height)/2;
  focus.classList.toggle('is-centered',!visible);
  if(visible){
   const left=Math.max(4,r.left-5),top=Math.max(4,r.top-5),right=Math.min(innerWidth-4,r.right+5),bottom=Math.min(innerHeight-4,r.bottom+5);
   Object.assign(focus.style,{left:left+'px',top:top+'px',width:(right-left)+'px',height:(bottom-top)+'px'});
   if(innerWidth>760&&right+20+width<=innerWidth-margin){x=right+20;y=top-12;}
   else if(innerWidth>760&&left-width-20>=margin){x=left-width-20;y=top-12;}
   else if(bottom+20+height<=innerHeight-margin)y=bottom+20;
  }else Object.assign(focus.style,{left:'0',top:'0',width:'100%',height:'100%'});
  Object.assign(dialog.style,{left:Math.max(margin,Math.min(x,innerWidth-width-margin))+'px',top:Math.max(margin,Math.min(y,innerHeight-height-margin))+'px'});
 }
 function render(){
  const {dialog,index,loading}=current,step=steps[index];
  dialog.innerHTML=`${illustration(step.scene)}<button type="button" class="tour-skip" data-tour-skip>跳过</button><div class="tour-body"><h2 id="tour-title">${step.title}</h2><p id="tour-description">${step.text}</p><p class="tour-error" role="status">${loading?'正在定位页面…':''}</p><footer><div class="tour-dots" role="img" aria-label="第 ${index+1} 步，共 ${steps.length} 步">${steps.map((_,i)=>`<span class="${i===index?'current':''}"></span>`).join('')}</div><div class="tour-actions"><button type="button" data-tour-back ${loading||!index?'disabled':''}>上一步</button><button type="button" data-tour-next ${loading?'disabled':''}>${index===steps.length-1?'开始使用':'下一步'}</button></div></footer></div>`;
  dialog.querySelector('[data-tour-skip]').onclick=()=>finish('skipped');
  dialog.querySelector('[data-tour-back]').onclick=()=>goTo(index-1,'[data-tour-back]');
  dialog.querySelector('[data-tour-next]').onclick=()=>index===steps.length-1?finish('done'):goTo(index+1);place();
 }
 async function goTo(index,selector='[data-tour-next]'){
  if(!current||current.loading||current.saving||index<0||index>=steps.length)return;
  const entry=current;entry.index=index;entry.loading=true;render();let error=false;
  try{await entry.navigate?.(steps[index].page);}catch{error=true;}
  if(current!==entry||entry.saving)return;
  const target=!error&&document.querySelector(steps[index].target);
  if(!target||target.disabled||!target.getBoundingClientRect().width||!target.getBoundingClientRect().height){
   steps.splice(index,1);entry.loading=false;
   if(!steps.length){close();return;}
   return goTo(Math.min(selector==='[data-tour-back]'?Math.max(0,index-1):index,steps.length-1),selector);
  }
  target.scrollIntoView({block:'nearest',inline:'nearest',behavior:'instant'});
  entry.loading=false;render();
  if(error)entry.dialog.querySelector('.tour-error').textContent='页面定位失败，可继续教程或稍后重试。';
  entry.dialog.querySelector(selector)?.focus({preventScroll:true});place();
 }
 async function finish(state){
  if(!current||current.saving)return;
  const entry=current;entry.saving=true;for(const button of entry.dialog.querySelectorAll('button'))button.disabled=true;
  try{const result=await entry.api('onboarding',{state});entry.onFinish(result.state);close();}
  catch{if(current===entry){entry.saving=false;render();entry.dialog.querySelector('.tour-error').textContent='教程进度保存失败，请重试。';entry.dialog.querySelector('[data-tour-next]').focus({preventScroll:true});place();}}
 }
 function open({steps:guideSteps,api,onFinish,navigate,onClose}){
  if(current||!guideSteps?.length)return;steps=[...guideSteps];
  const trigger=document.activeElement,dialog=document.createElement('dialog'),focus=document.createElement('div');
  dialog.className='onboarding-dialog';dialog.setAttribute('aria-labelledby','tour-title');dialog.setAttribute('aria-describedby','tour-description');focus.className='tour-focus';focus.setAttribute('aria-hidden','true');document.body.append(focus,dialog);
  current={dialog,focus,trigger,index:0,api,onFinish,navigate,onClose,saving:false,loading:false};
  dialog.addEventListener('cancel',e=>{e.preventDefault();finish('skipped');});render();dialog.showModal();window.addEventListener('resize',place);window.addEventListener('scroll',place,true);goTo(0);
 }
 return {open,isOpen:()=>Boolean(current)};
})();
