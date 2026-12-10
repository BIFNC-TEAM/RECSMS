'use strict';
const app=document.querySelector('#app'), modal=document.querySelector('#modal');
const PLATFORM_NAME='机器人与国产操作系统标准文件协作编辑及版本管理平台',PLATFORM_ENGLISH='Robot Evaluation Center Standards Management System';
const states={draft:'编辑',public:'公开',published:'发布'};
const roles={admin:'管理员',editor:'编辑 / 起草',reviewer:'评审人员',reader:'只读用户'};
let me,dirs=[],users=[],docs=[],selected=null,tab='body',page='library',filter='',toastTimer;
const viewedVersions=new Map();
let selectedIssue=null,issueFilter='open',loginPolicy=null;
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const eventLabels={review:'提交评审（历史）',approved:'批准发布',scheduled:'定时发布（历史）',obsolete:'已废止'};
const badge=s=>`<span class="badge ${esc(s)}">${esc(states[s]||eventLabels[s]||s)}</span>`;
const stamp=s=>s?new Date(s).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'—';
function uiIcon(name){
 const paths={folder:'<path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>',home:'<path d="m3 10 9-7 9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1Z"/>',files:'<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z"/><path d="M14 2v6h6M8 13h8M8 17h6"/>',tasks:'<rect x="5" y="4" width="14" height="18" rx="2"/><path d="M9 4V2h6v2M9 11l2 2 4-4M9 17h6"/>',favorites:'<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-3-5.6 3 1.1-6.2L3 9.6l6.2-.9Z"/>',published:'<path d="M8 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-3M9 11l3 3L22 4"/>',help:'<circle cx="12" cy="12" r="9"/><path d="M9.5 9a2.5 2.5 0 1 1 4 2c-1 .7-1.5 1-1.5 3M12 17h.01"/>',admin:'<path d="M4 6h16M4 12h16M4 18h16"/><circle cx="8" cy="6" r="2"/><circle cx="16" cy="12" r="2"/><circle cx="9" cy="18" r="2"/>',profile:'<circle cx="12" cy="8" r="4"/><path d="M4 22v-2a8 8 0 0 1 16 0v2"/>',search:'<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>'};
 return `<svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name]||paths.files}</svg>`;
}
function toast(s){clearTimeout(toastTimer);const el=document.querySelector('#toast');el.textContent=s;el.style.display='block';toastTimer=setTimeout(()=>el.style.display='none',4000)}
async function api(path,data){const r=await fetch('/api/'+path,{method:data?'POST':'GET',headers:data?{'Content-Type':'application/json','X-Requested-With':'StandardsPlatform'}:{},body:data?JSON.stringify(data):undefined});let v;try{v=await r.json()}catch{throw Error('服务返回异常')}if(!r.ok){const e=Error(v.error||'请求失败');e.status=r.status;throw e;}return v}
function field(name,label,type='text',value='',attrs=''){if(type==='datetime-local')return `<label>${esc(label)}<span class="date-time-control ${value?'has-value':''}"><input name="${name}" type="datetime-local" value="${esc(value)}" aria-label="${esc(label)}" ${attrs}><span class="date-time-placeholder" aria-hidden="true">请选择时间</span></span></label>`;return `<label>${esc(label)}<input name="${name}" type="${type}" value="${esc(value)}" ${attrs}></label>`;}
function setupDateTimes(container){for(const input of container.querySelectorAll('.date-time-control input')){const wrap=input.parentElement;input.addEventListener('input',()=>wrap.classList.toggle('has-value',Boolean(input.value)));input.addEventListener('change',()=>wrap.classList.toggle('has-value',Boolean(input.value)));input.addEventListener('keydown',e=>{if(/^[0-9]$/.test(e.key)||e.key.startsWith('Arrow'))wrap.classList.add('is-typing');});input.addEventListener('blur',()=>wrap.classList.remove('is-typing'));}}

function select(name,label,items,value=''){return `<label>${esc(label)}<select name="${name}" aria-label="${esc(label)}">${items.map(([k,v])=>`<option value="${esc(k)}" ${String(k)===String(value)?'selected':''}>${esc(v)}</option>`).join('')}</select></label>`}
function form(title,html,submit){document.querySelector('#cancel').textContent='取消';const submitButton=document.querySelector('#modal-form button[type=submit]');submitButton.hidden=false;submitButton.disabled=false;submitButton.textContent='确认';document.querySelector('#modal-content').innerHTML=`<h2>${esc(title)}</h2><p class="form-error" role="alert" hidden></p>${html}`;document.querySelector('#modal-form').onsubmit=async e=>{e.preventDefault();const b=e.submitter;b.disabled=true;try{await submit(Object.fromEntries(new FormData(e.target)));modal.close()}catch(err){const error=modal.querySelector('.form-error');error.textContent=err.message;error.hidden=false;toast(err.message)}finally{b.disabled=false}};setupDateTimes(modal);modal.showModal()}
document.querySelector('#cancel').onclick=()=>modal.close();
function dirLabel(id,seen=new Set()){const d=dirs.find(d=>d.id===Number(id));if(!d||seen.has(d.id))return '';seen.add(d.id);return (d.parent_id?dirLabel(d.parent_id,seen)+' / ':'')+d.name}
function loginConsent(){if(!document.querySelector('#login-consent')?.checked)throw Error('请先阅读并勾选接受服务协议和隐私政策');if(!loginPolicy)throw Error('协议版本加载失败，请刷新页面重试');return {accepted:true,terms_version:loginPolicy.terms_version,privacy_version:loginPolicy.privacy_version};}
function smsFields(phone='',submit=true){return field('phone','手机号','tel',phone,'required autocomplete="tel" inputmode="tel"')+`<label>短信验证码<div class="sms-code-row"><input name="code" inputmode="numeric" autocomplete="one-time-code" pattern="[0-9]{6}" maxlength="6" placeholder="输入6位验证码" required><button type="button" data-sms-send>获取验证码</button></div></label><p class="muted sms-status" role="status"></p>${submit?`<button class="primary" type="submit">${phone?'验证手机号':'登录 / 注册'}</button>`:''}`;}
async function showTencentCaptcha(appId){
 if(!/^[0-9]{5,20}$/.test(String(appId)))throw Error('图形验证配置无效');
 return new Promise((resolve,reject)=>{
  const nonce=Array.from(crypto.getRandomValues(new Uint8Array(16)),v=>v.toString(16).padStart(2,'0')).join('');
  const frame=document.createElement('iframe');frame.className='captcha-frame';frame.title='图形安全验证';frame.src='/captcha.html?app_id='+encodeURIComponent(appId)+'&nonce='+nonce;
  let timer;
  function finish(result){clearTimeout(timer);window.removeEventListener('message',receive);frame.remove();if(result.ret===0&&result.ticket&&!result.ticket.startsWith('trerror'))resolve(result);else reject(Error(result.ret===2?'已取消安全验证':result.message||'安全验证未完成，请重试'));}
  function receive(e){if(e.origin!==location.origin||e.source!==frame.contentWindow||e.data?.nonce!==nonce)return;if(e.data?.type==='phone-captcha-ready'){clearTimeout(timer);return;}if(e.data?.type!=='phone-captcha')return;finish(e.data.result||{});}
  window.addEventListener('message',receive);timer=setTimeout(()=>finish({message:'图形验证加载超时，请检查网络后重试'}),45000);document.body.append(frame);
 });
}
function setupSmsForm(form,bind=false){
 const send=form.querySelector('[data-sms-send]'),status=form.querySelector('.sms-status');let challenge=null,sentPhone='',cooldown=0;
 function normalized(){return form.elements.phone.value.replace(/[\s()-]/g,'').replace(/^\+86/,'');}
 function tick(){if(!send.isConnected)return;const left=Math.ceil((cooldown-Date.now())/1000);send.disabled=left>0||(!bind&&!document.querySelector('#login-consent')?.checked);send.textContent=left>0?left+'秒后重试':'获取验证码';if(left>0)setTimeout(tick,500);}
 send.onclick=async()=>{send.disabled=true;try{const consent=bind?{}:loginConsent();const phone=normalized();if(!/^1[3-9]\d{9}$/.test(phone))throw Error('请输入有效的中国大陆手机号');const cfg=await api('phone/status');if(!cfg.configured)throw Error('短信与图形验证服务尚未配置，请联系管理员');status.textContent='请完成腾讯云图形安全验证…';const captcha=await showTencentCaptcha(cfg.captcha_app_id);if(!form.isConnected)return;const result=await api('phone/send-code',{...consent,phone,purpose:bind?'bind':'login',ticket:captcha.ticket,randstr:captcha.randstr});if(!form.isConnected)return;challenge=result.challenge_id;sentPhone=phone;cooldown=Date.now()+result.cooldown*1000;status.textContent='验证码已发送，请查收短信，'+Math.round(result.expires_in/60)+'分钟内有效。';}catch(e){if(status.isConnected)status.textContent=e.message;}finally{tick();}};
 form.onsubmit=async e=>{e.preventDefault();const button=e.submitter;button.disabled=true;try{const consent=bind?{}:loginConsent();if(!challenge||normalized()!==sentPhone)throw Error('请先为当前手机号获取验证码');await api('phone/verify',{...consent,challenge_id:challenge,code:form.elements.code.value});await boot();toast(bind?'手机号验证成功':'登录成功');}catch(e){if(status.isConnected)status.textContent=e.message;}finally{button.disabled=!bind&&!document.querySelector('#login-consent')?.checked;}};
 form.onConsentChange=tick;tick();
}
function phoneBindingPage(){page='profile';selected=null;shell(`<section class="panel phone-binding"><h1>验证绑定手机号</h1><p class="muted">短信验证后，将保留当前账号与文档归属，并匹配该手机号的文档邀请。</p><form id="phone-bind">${smsFields(me.phone||'')}</form><button data-page="files">返回文档库</button></section>`);const form=document.querySelector('#phone-bind');if(me.phone)form.elements.phone.readOnly=true;setupSmsForm(form,true);}
async function login(){
 page='login';StandardsOffice.unmount();loginPolicy=await api('policies').catch(()=>null);
 app.innerHTML=`<section class="login"><img class="login-logo" src="/logo.png" alt="平台标志" width="96" height="96"><h1>${PLATFORM_NAME}</h1><div class="login-methods" role="tablist" aria-label="登录方式"><button id="phone-tab" type="button" role="tab" aria-selected="true" aria-controls="phone-login" data-login-method="phone">手机号登录</button><button id="password-tab" type="button" role="tab" aria-selected="false" aria-controls="login" tabindex="-1" data-login-method="password">切换到旧版登录</button></div><form id="phone-login" aria-labelledby="phone-tab">${smsFields('',false)}</form><form id="login" aria-labelledby="password-tab" hidden>${field('username','账号 / 已绑定手机号','text','','required autocomplete="username"')}${field('password','原密码','password','','required autocomplete="current-password"')}</form><label class="login-consent"><input id="login-consent" type="checkbox"><span>我已接受<strong>${PLATFORM_NAME}</strong>的<a href="/legal/terms" target="_blank" rel="noopener">服务协议</a>和<a href="/legal/privacy" target="_blank" rel="noopener">隐私政策</a></span></label><p class="policy-preview-note">${loginPolicy?'协议为预览草案，运营主体及联系方式待补全。':'协议版本加载失败，请刷新页面重试。'}</p><button id="login-submit" class="primary" type="submit" form="phone-login" disabled>登录 / 注册</button><a class="login-help" href="/help" target="_blank" rel="noopener">使用说明</a></section>`;
 const phone=document.querySelector('#phone-login'),password=document.querySelector('#login'),submit=document.querySelector('#login-submit'),consent=document.querySelector('#login-consent');
 setupSmsForm(phone);
 consent.onchange=()=>{submit.disabled=!consent.checked||!loginPolicy;phone.onConsentChange();};
 for(const button of document.querySelectorAll('[data-login-method]'))button.onclick=()=>{const isPhone=button.dataset.loginMethod==='phone';phone.hidden=!isPhone;password.hidden=isPhone;submit.setAttribute('form',isPhone?'phone-login':'login');submit.textContent=isPhone?'登录 / 注册':'登录';for(const tab of document.querySelectorAll('[data-login-method]')){const active=tab===button;tab.setAttribute('aria-selected',String(active));tab.tabIndex=active?0:-1;}};
 document.querySelector('.login-methods').onkeydown=e=>{if(!['ArrowLeft','ArrowRight'].includes(e.key))return;e.preventDefault();const next=document.querySelector('[data-login-method][aria-selected="false"]');next.click();next.focus();};
 password.onsubmit=async e=>{e.preventDefault();submit.disabled=true;try{await api('login',{...Object.fromEntries(new FormData(password)),...loginConsent()});await boot()}catch(err){toast(err.message)}finally{submit.disabled=!consent.checked||!loginPolicy}};
}
async function fileData(file){if(!file)throw Error('请选择文件');if(file.size>16*1024*1024)throw Error('文件不能超过 16MB');const bytes=new Uint8Array(await file.arrayBuffer());let s='';for(let i=0;i<bytes.length;i+=8192)s+=String.fromCharCode(...bytes.subarray(i,i+8192));return {name:file.name,data:btoa(s)}}

const menu=[['home','工作台','▦'],['files','标准文件','▤'],['tasks','任务与消息','◷'],['favorites','我的收藏','☆'],['help','帮助中心','?']];
let metadataFields=[],routeSequence=0,lastRoute='home';
function shell(content,active=page){
  StandardsOffice.unmount();document.body.classList.remove('studio-fullscreen');
  const nav=[...menu,...(me.role==='admin'?[['admin','管理中心','⚙']]:[])];
  app.innerHTML=`<header class="app-header"><button class="mobile-menu" data-action="menu" aria-label="展开导航" aria-expanded="false">☰</button><a class="app-brand" href="#home" data-page="home"><img src="/logo.png" alt="平台标志"><span>${PLATFORM_NAME}</span></a><div class="header-account"><span class="role-label">${esc(roles[me.role])}</span><button data-page="profile">${esc(me.nickname||me.username)}</button><button class="account-logout" data-action="logout">退出账号</button></div></header><div class="app-layout"><aside class="app-sidebar" aria-label="主导航">${nav.map(([key,label,icon])=>`<a href="#${key}" data-page="${key}" class="nav-item ${active===key?'active':''}" ${active===key?'aria-current="page"':''}><span class="nav-icon shortcut-icon ${key}">${uiIcon(key)}</span>${label}</a>`).join('')}<div class="sidebar-bottom"><a href="#profile" data-page="profile" class="nav-item ${active==='profile'?'active':''}"><span class="nav-icon shortcut-icon profile">${uiIcon('profile')}</span>个人中心</a></div></aside><main class="studio-main" id="main-content">${content}</main></div>`;
}
function currentHash(){return location.hash.slice(1)||'home';}
async function navigate(hash,replace=false){
  if(!Studio.leave())return;
  if(hash!==currentHash())history[replace?'replaceState':'pushState'](null,'','#'+hash);
  await renderRoute();
}
async function renderRoute(){
  if(!me)return;
  const id=++routeSequence, hash=currentHash(), [path,query='']=hash.split('?');
  if(!Studio.leave()){history.replaceState(null,'','#'+lastRoute);return;}
  lastRoute=hash;document.body.classList.remove('nav-open');
  try{
    if(path.startsWith('file/')){const [,did,tabName='overview']=path.split('/');await Studio.open(Number(did),tabName);}
    else if(path.startsWith('release/'))await Studio.releasePage(Number(path.split('/')[1]));
    else if(path==='files'||path==='favorites')await Studio.projects(query,path==='favorites');
    else if(path==='tasks')await Studio.tasks(query);
    else if(path==='admin')await Management.open(query);
    else if(path==='profile')profileDialog();
    else if(path==='help')Studio.resources();
    else if(path==='bind-phone')phoneBindingPage();
    else await Studio.home();
    if(id===routeSequence)window.scrollTo(0,0);
  }catch(error){toast(error.message);if(id===routeSequence)shell(`<div class="empty"><h1>暂时无法打开此页面</h1><p>${esc(error.message)}</p><a href="#home" data-page="home">返回工作台</a></div>`,'');}
}
async function boot(){
  try{me=await api('me')}catch(e){if(e.status===401)return login();app.textContent='连接失败，请刷新重试';return;}
  try{
    [dirs,users,metadataFields]=await Promise.all([api('directories'),api('users'),api('metadata-fields')]);
    const hash=currentHash(), legacy=hash.match(/^project-(\d+)$/);
    const aliases={'studio-home':'home','studio-projects':'files','studio-tasks':'tasks','library':'files','todos':'tasks','guide':'help'};
    if(legacy)history.replaceState(null,'','#file/'+legacy[1]+'/overview');
    else if(aliases[hash])history.replaceState(null,'','#'+aliases[hash]);
    else if(hash.startsWith('share=')){const result=await api('shares/join',{token:new URLSearchParams(hash).get('share')});history.replaceState(null,'','#file/'+result.id+'/overview');}
    await renderRoute();
  }catch(error){toast(error.message);app.textContent='加载失败，请刷新重试';}
}
let tutorialPreparing=false;
async function startTutorial(){
 if(tutorialPreparing||StandardsOnboarding.isOpen()||!Studio.leave())return;
 tutorialPreparing=true;
 try{
  const list=(await api('documents')).filter(d=>d.project&&!d.release_only),activeId=Number(currentHash().match(/^file\/(\d+)/)?.[1]);
  const candidates=[...list].sort((a,b)=>(b.id===activeId)-(a.id===activeId));
  let chosen=null;
  for(const document of candidates.slice(0,6)){
   const model=await api(`documents/${document.id}/studio`),canDemonstrateEdit=model.can_edit&&(model.editor_type==='word'?model.pdf_available:model.clauses.length>0);
   if(!chosen)chosen={document,model};
   if(canDemonstrateEdit){chosen={document,model};break;}
  }
  const navigationSteps=[
   ['home','工作台','查看最近更新的标准文件、标准目录和待办消息。','home'],
   ['files','标准文件','按目录检索标准文件，进入正文、版本和评审意见。','directory'],
   ['tasks','任务与消息','集中处理评审待办，查看与文件有关的协作通知。','tasks'],
   ['favorites','我的收藏','快速找到已加星标的文件，收藏只影响自己的清单。','favorites'],
   ['help','帮助中心','查阅操作说明，需要时可重新打开新手教程。','help'],
   ...(me.role==='admin'?[['admin','管理中心','维护账号、标准目录和访问授权。此入口仅管理员可见。','admin']]:[]),
   ['profile','个人中心','设置昵称、头像和个人资料，查看手机号绑定状态。','profile']
  ];
  const steps=navigationSteps.map(([page,title,text,scene])=>({title,text,page,scene,target:`.app-sidebar [data-page="${page}"]`}));
  if(chosen){
   const {document:d,model:m}=chosen,base=`file/${d.id}/`,editable=m.can_edit&&(m.editor_type==='word'?m.pdf_available:m.clauses.length>0);
   steps.push({title:'打开文件',text:'点击“打开文件”，进入文件详情。正文、版本和评审意见都在这里。',page:'files?q='+encodeURIComponent(d.number),target:`.studio-table button[data-page="${base}overview"]`,scene:'directory'});
   if(editable)steps.push({title:'文档编辑',text:m.editor_type==='word'?'点击“打开协作编辑”修改 Word 正文，编辑时自动保存至平台。':'在左侧大纲选择条款，在正文中修改内容后，点击“保存条款”。',page:base+'authoring',target:m.editor_type==='word'?'[data-studio="word-edit"]:not(:disabled)':'[data-studio="save-clause"]:not(:disabled)',scene:'editor'});
   else steps.push({title:'查看正文',text:'点击“正文”，查阅当前文件内容。可编辑的文件还会显示编写入口。',page:base+'overview',target:'[data-studio="tab"][data-tab-name="authoring"]',scene:'editor'});
   if(m.can_manage&&m.can_edit)steps.push({title:'保存版本',text:'点击“保存当前版本”，填写版本号和变更说明，留存本次修改。',page:base+'versions',target:'[data-studio="snapshot"]:not(:disabled)',scene:'review'});
   else steps.push({title:'查看历史版本',text:'点击历史版本的“查看”，核对当时保存的正文。',page:base+'versions',target:'[data-studio="version-preview"]',scene:'review'});
   if(m.can_comment)steps.push({title:'提出评审意见',text:'点击“提出意见”，填写问题及建议。后续回复和处理结果也在这里查看。',page:base+'opinions',target:'[data-studio="new-issue"]:not(:disabled)',scene:'tasks'});
  }else{
   steps.push({title:'检索文件',text:'输入编号、名称或正文关键词，点击“检索标准”查找文件。',page:'home',target:'#home-search button',scene:'search'});
   if(['admin','editor'].includes(me.role))steps.push({title:'新建文件',text:'点击“新建标准文件”，选择正文类型并填写标准信息。',page:'files',target:'[data-studio="create"]',scene:'directory'});
  }
  StandardsOnboarding.open({steps,api,onFinish:state=>{me.onboarding_state=state;},navigate:async hash=>{if(currentHash()!==hash)await navigate(hash,true);},onClose:()=>{if(currentHash().endsWith('/authoring'))renderRoute();}});
 }finally{tutorialPreparing=false;}
}
function versionFields(){return field('label','版本号','text','','required maxlength="80"')+field('note','变更说明','text','','required maxlength="2000"');}
function dateTimeInput(value){return value?new Date(Date.parse(value)+8*3600000).toISOString().slice(0,16):'';}
function detail(id){return navigate('file/'+id+'/overview');}
function library(params='',favorite=false){return navigate((favorite?'favorites':'files')+(params?'?'+params:''));}
function adminPage(){return navigate('admin');}
function extraFields(extra={}){return metadataFields.map(f=>field('extra_'+f.name,f.label+(f.required?' *':''),f.kind,extra[f.name]??'',f.required?'required':'')).join('');}
function parseExtra(form,previous={}){const extra={...previous};for(const f of metadataFields){extra[f.name]=form['extra_'+f.name]??'';delete form['extra_'+f.name];}return extra;}
function pager(total,offset,limit,action){return `<div class="pagination"><span>共 ${total} 项，当前 ${total?offset+1:0}–${Math.min(offset+limit,total)} 项</span><button data-${action}="${Math.max(0,offset-limit)}" ${offset===0?'disabled':''}>上一页</button><button data-${action}="${offset+limit}" ${offset+limit>=total?'disabled':''}>下一页</button></div>`;}
document.addEventListener('click',async e=>{
 const b=e.target.closest('button,a');if(!b)return;
 try{
  if(b.dataset.page){e.preventDefault();await navigate(b.dataset.page);}
  else if(b.dataset.action){e.preventDefault();const name=b.dataset.action;
   if(name==='logout'){if(!Studio.leave())return;await api('logout',{});me=null;history.replaceState(null,'','#home');await login();}
   else if(name==='profile')await navigate('profile');
   else if(name==='bind-phone')await navigate('bind-phone');
   else if(name==='start-tour')await startTutorial();
   else if(name==='menu'){const open=document.body.classList.toggle('nav-open');b.setAttribute('aria-expanded',String(open));}
  }
 }catch(error){toast(error.message);}
});
window.addEventListener('popstate',()=>renderRoute());
window.addEventListener('hashchange',()=>{if(currentHash()!==lastRoute)renderRoute();});
document.addEventListener('DOMContentLoaded',boot,{once:true});
function profileDialog(){
 page='profile';selected=null;
 const avatar=me.avatar?`<img src="data:${esc(me.avatar_type)};base64,${esc(me.avatar)}" alt="我的头像">`:`<span>${esc((me.nickname||me.username).slice(0,1))}</span>`;
 shell(`<div class="profile-page"><div class="heading"><div><h1>个人中心</h1></div></div><div class="profile-layout"><section class="panel profile-summary"><div class="profile-avatar" id="profile-avatar">${avatar}</div><h2>${esc(me.nickname||me.username)}</h2><span class="badge">${esc(roles[me.role])}</span><p class="muted">账号：${esc(me.username)}</p></section><div class="profile-details"><section class="panel"><div class="profile-section-title"><h2>基本资料</h2></div><form id="profile-form"><div class="profile-avatar-control"><div><strong>个人头像</strong><p class="muted">PNG 或 JPEG · 不超过 2 MB</p></div><label class="profile-upload" for="avatar-file">更换头像<input id="avatar-file" type="file" accept="image/png,image/jpeg"></label></div><p id="avatar-filename" class="muted" role="status"></p>${field('nickname','昵称','text',me.nickname||me.username,'required maxlength="40" autocomplete="nickname"')}<div class="profile-fields">${select('identity','当前身份（可选）',[['','暂不填写'],['student','学生'],['employed','已工作'],['seeking','正在找工作']],me.identity||'')}${field('organization','在读学校 / 就职公司（可选）','text',me.organization||'','maxlength="120" autocomplete="organization"')}</div><div class="profile-save-row"><span id="profile-feedback" role="status"></span><button class="primary" type="submit">保存资料</button></div></form></section><section class="panel profile-security"><div><h2>账号安全</h2><p>绑定手机号 <strong>${me.phone?esc(me.phone.slice(0,3)+' **** '+me.phone.slice(-4)):'尚未绑定'}</strong> <span class="badge">${me.phone_verified?'已验证':'待验证'}</span></p></div><button data-action="bind-phone">${me.phone_verified?'验证手机号':'绑定手机号'}</button></section></div></div></div>`);
 const input=document.querySelector('#avatar-file'),feedback=document.querySelector('#profile-feedback');
 input.onchange=()=>{const file=input.files[0];if(!file)return;if(file.size>2*1024*1024||!['image/png','image/jpeg'].includes(file.type)){input.value='';toast('请选择不超过2MB的PNG或JPEG图片');return;}document.querySelector('#avatar-filename').textContent='已选择：'+file.name;const reader=new FileReader();reader.onload=()=>{const image=document.createElement('img');image.alt='新头像预览';image.src=reader.result;document.querySelector('#profile-avatar')?.replaceChildren(image);};reader.readAsDataURL(file);};
 document.querySelector('#profile-form').onsubmit=async e=>{e.preventDefault();const button=e.submitter;button.disabled=true;feedback.textContent='正在保存…';try{const data=Object.fromEntries(new FormData(e.target));if(input.files[0])data.avatar=(await fileData(input.files[0])).data;await api('profile',data);me=await api('me');profileDialog();document.querySelector('#profile-feedback').textContent='资料已保存';}catch(err){feedback.textContent=err.message;}finally{button.disabled=false;}};
}
