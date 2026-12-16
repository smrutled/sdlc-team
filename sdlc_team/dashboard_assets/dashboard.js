'use strict';
const $ = id => document.getElementById(id);
const labels = {
  starting:'Starting', planning:'Planning', designing_tests:'Designing tests', planned:'Plan only',
  waiting_for_build:'Waiting for build',
  checking_baseline:'Checking baseline', implementing:'Implementing', verifying:'Verifying',
  testing_mutations:'Testing mutations', reviewing:'In review', repairing:'Repairing', blocked:'Blocked',
  ready_for_human_review:'Handoff recorded', todo:'To do', queued:'Queued', working:'Working',
  drafted:'Drafted', review:'Integrated', done:'Done', pass:'Passed', fail:'Failed', error:'Error',
  expected_failure:'Expected failure', detected:'Detected', survived:'Survived', inconclusive:'Inconclusive',
  changes_requested:'Changes requested', running:'Running', interrupted:'Interrupted', pending:'Pending', missing:'No result',
  checked:'Evidence checked', invalid:'Evidence issue'
};
const roles = {'bug-hunter':'Bug hunter', 'feature-dev':'Feature developer', misc:'Generalist'};
const good = ['pass','detected','done','checked'];
const bad = ['blocked','fail','error','survived','changes_requested','invalid','interrupted'];
const quiet = ['todo','pending','queued','drafted','ready_for_human_review','review','missing'];
const warn = ['expected_failure','planned','inconclusive'];
const terminal = ['ready_for_human_review','blocked','planned'];
const steps = ['Planning','Implementation','Verification','Review','Handoff'];
const stage = {starting:0,planning:0,designing_tests:0,planned:0,checking_baseline:1,implementing:1,
  verifying:2,waiting_for_build:2,testing_mutations:2,repairing:1,reviewing:3,ready_for_human_review:4};
const tone = state => good.includes(state) ? 'good' : bad.includes(state) ? 'bad' :
  warn.includes(state) ? 'warn' : quiet.includes(state) ? 'quiet' : 'active';
const label = state => Object.hasOwn(labels,state) ? labels[state] : 'Unknown';
let current = null, pinned = '', pause = false, round = null, evidence = null;
let sequence = 0, previous = '', checking = false;

function el(tag, cls, ...children) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  for (const child of children) if (child !== null && child !== undefined) node.append(child);
  return node;
}
const div = (cls,...kids) => el('div',cls,...kids);
const text = (value,cls) => el('span',cls,value);
const code = value => el('code','',value);
const badge = state => text(label(state),'badge '+tone(state));
function button(title, cls, fn) {
  const b = el('button',cls,title);
  b.onclick = fn;
  return b;
}
function clock(stamp) {
  return new Date(stamp).toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit',second:'2-digit'});
}
function title(run) {
  return run.goal || run.ticket_id || run.project || run.run;
}
function idle(run) {
  return !terminal.includes(run.status) && run.status!=='queued' && Date.now()-run.updated > 300000;
}
function issueText(run) {
  return (run.batch?.issues||[]).flatMap(i=>[i.ticket_id,i.ticket_source,i.title]).join(' ');
}
function drawList() {
  if (!current) return;
  const search = $('search').value.toLowerCase().trim();
  const filtered = current.runs.filter(r => [issueText(r),r.ticket_id,r.ticket_source,r.project,r.group,r.goal,r.run,r.status,label(r.status)]
    .join(' ').toLowerCase().includes(search));
  const items = filtered.map(r => {
    const b = button(div('item-wrap',
      div('line',text(r.ticket_id || (r.batch?'Item '+r.batch.number:r.project||r.group||'Local run'),'list-id'),text(clock(r.updated),'stamp')),
      div('run-title',title(r)),div('line',badge(r.status),text(idle(r)?'Quiet':r.sample?'Sample':r.batch?.team?'Team '+r.batch.team:r.project,'small'))),
      'run',()=>select(r.id));
    b.setAttribute('aria-current',String(r.id===current.selected?.id));
    b.title = [r.ticket_source,r.project,r.run].filter(Boolean).join(' · ');
    return b;
  });
  $('runs').replaceChildren(...(items.length?items:[div('hint',search?'No matching runs.':'No runs yet.')]));
  $('follow').setAttribute('aria-pressed',String(!pinned));
  $('listInfo').textContent = filtered.length+' shown · Most recently updated'+
    (current.skipped?' · '+current.skipped+' unreadable':'');
}
function select(id) {
  pinned=id;
  round=null;
  evidence=null;
  previous='';
  refresh();
}
function copyButton(path, title, fallback='Copy this local path') {
  const b = button(title,'copy',async()=>{
    try {
      await navigator.clipboard.writeText(path);
      b.textContent='Copied';
      setTimeout(()=>{b.textContent=title;},1400);
    } catch {
      window.prompt(fallback,path);
    }
  });
  b.title=path;
  return b;
}
function timeline(r) {
  const position = stage[r.blocked_during||r.status];
  const route=div('stages');
  steps.forEach((s,i)=>{
    const cls=i===position?(r.status==='blocked'?'stop':'now'):i<position?'past':'';
    route.append(div('step '+cls,text(String(i+1),'num'),text(s)));
  });
  return route;
}
function batchPanel(r) {
  const count=r.peers.reduce((sum,p)=>sum+p.batch.issues.length,0);
  const blocked=r.peers.filter(p=>p.status==='blocked').length;
  const stageName=r.batch.phase==='plan'?'Batch planning':'Batch execution';
  const panel=div('panel batch-panel',div('section-head',el('h2','',stageName),
    text(count+' issues · '+r.peers.length+' items · '+blocked+' blocked',blocked?'failure':'small')));
  const rows=div('batch-rows');
  for (const peer of r.peers) {
    const b=peer.batch;
    for (const issue of b.issues) {
      const identity=[issue.ticket_source,issue.ticket_id].filter(Boolean).join(' / ');
      const details=div('issue-name',identity?div('small',identity):null,div('bold',issue.title));
      const buttonRow=button(div('batch-item',
        div('item-num',text('Item '+b.number,'bold'),div('small',b.team?'Team '+b.team:'Unassigned')),
        details,badge(peer.status)),'batch-select',()=>select(peer.id));
      buttonRow.setAttribute('aria-current',String(peer.id===r.id));
      rows.append(buttonRow);
    }
  }
  panel.append(rows);
  return panel;
}
function planPanel(r) {
  const panel=div('note warn',el('strong','','Proposed work · No implementation or tests ran here.'));
  if (r.plan?.count) {
    const extra=r.plan.count-r.plan.files.length;
    panel.append(div('','Planned files · '+r.plan.files.join(', ')+(extra?' and '+extra+' more':'')));
  }
  if (!r.plan?.id) {
    panel.append(div('','Ask Copilot to review the saved plan and check its inputs before approving.'));
    return panel;
  }
  const scope=r.batch?'item '+r.batch.number+' of batch '+r.plan.id:'plan '+r.plan.id;
  const review='Use SDLC Team to show me '+scope+'. Explain the changes, checks, gaps and any prior runs. Do not start work.';
  const approve='I approve only '+scope+'. Use SDLC Team to check the saved inputs and implement it. Stop if already started or the plan changed. Do not publish.';
  const count=r.batch?.issues.length || 1;
  panel.append(div('',count>1?'All '+count+' issues in this item share one approval.':null),
    div('','Review the plan first. Paste a message into Copilot Chat to continue.'),
    div('meta',copyButton(review,'Copy review request','Copy review request'),
      copyButton(approve,r.batch?'Copy approval for item '+r.batch.number:'Copy approval message','Copy approval message')));
  return panel;
}
function intro(r) {
  const state = evidence?.verified===false?'invalid':evidence?.verified?'checked':r.status;
  const card=div('panel intro',
    div('line',div('eyebrow',[r.sample?'Practice run':r.project||r.group,r.batch?'Item '+r.batch.number:'',r.ticket_source,r.ticket_id].filter(Boolean).join(' / ')||'Local run'),badge(state)),
    el('h1','',title(r)),
    div('meta',text('Updated '+clock(r.updated)),r.model?text('Requested model · '+r.model):null,
      r.candidate?code(r.candidate):r.base?code('Base '+r.base):null),
    timeline(r),
    div('line path',code(r.run),copyButton(r.folder,'Copy run path')));
  if (r.batch?.phase==='execute') card.append(div('meta',code(r.branch),text('Independent branch · Combined changes untested')));
  if (r.batch?.overlaps.length) card.append(div('note warn','Shared files in the plans · '+r.batch.overlaps.join(', ')+'. Check for conflicts during PR review.'));
  if (r.status==='planned') card.append(planPanel(r));
  if (idle(r)) card.append(div('note warn','No board update for over five minutes. The runner may still be busy or may have stopped.'));
  if (r.status==='blocked'||r.error||r.questions.length) {
    card.append(div('note bad',el('strong','',r.blocked_during?'Blocked during '+label(r.blocked_during).toLowerCase():'Run blocked'),
      div('',r.questions.join(' ')||r.error||'Check the saved run summary for details.')));
  }
  if (r.status==='ready_for_human_review') {
    const b=button(checking?'Checking…':'Recheck evidence','primary',verify);
    b.disabled=checking;
    const message=evidence?.verified?'Saved evidence checked at '+evidence.when+'. Ready for human review.':
      evidence?'Could not verify saved evidence. Use the Copilot status report before handoff.':
      'Saved results only. Recheck the evidence before handoff.';
    card.append(div('note line '+(evidence?.verified?'good':evidence?'bad':'active'),text(message),b));
    if (evidence?.unreported?.length) card.append(div('note warn','Declared names absent from CTest reports · '+evidence.unreported.join(', ')));
  }
  return card;
}
function assignments(r) {
  const section=div('panel',div('section-head',el('h2','','Assignments'),text(r.tickets.length===1?'1 ticket':r.tickets.length+' tickets','count')));
  if (!r.tickets.length) section.append(div('hint','No assignments recorded yet.'));
  for (const item of r.tickets) {
    const role=Object.hasOwn(roles,item.role)?roles[item.role]:item.role||'Unassigned';
    const agent=div('agent',text(role.split(' ').map(w=>w[0]).join('').slice(0,2).toUpperCase(),'avatar'),
      div('',div('bold',role),div('small',item.model?'Requested · '+item.model:'Default model')));
    const details=div('task',div('bold',item.title||item.id),
      div('meta',code(item.id),item.commit?code(item.commit):null,item.reused?text('Reused draft'):null));
    if (item.depends_on.length) details.append(div('small','Depends on '+item.depends_on.join(', ')));
    if (item.error) details.append(div('failure',item.error));
    section.append(div('assignment',agent,details,badge(item.state)));
  }
  return section;
}
function checkRow(c,r) {
  const row=div('check',div('line',div('check-name',text(c.name,'bold'),
      c.seconds!=null?text(c.seconds+' s','small'):null),badge(c.status)));
  const info=[];
  if (c.exit!=null) info.push('Exit '+c.exit);
  if (c.passed!=null) info.push(c.passed===1?'1 test passed':c.passed+' tests passed',c.failed+' failed');
  if (c.qa_total) info.push((c.qa_total-c.qa_failed.length)+' of '+c.qa_total+' QA cases matched');
  if (info.length||c.log) {
    const sep=r.folder.includes('\\')?'\\':'/';
    row.append(div('line',text(info.join(' · '),'small'),
      c.log?copyButton(r.folder+sep+c.log.replaceAll('/',sep),'Copy log path'):null));
  }
  if (c.failed_names?.length) row.append(div(c.status==='expected_failure'?'small':'failure',
    'Failing tests · '+c.failed_names.join(', ')+(c.failed>c.failed_names.length?' …':'')));
  if (c.qa_failed?.length) row.append(div('failure','Unmatched QA cases · '+c.qa_failed.join(', ')));
  if (c.detail) row.append(div('failure',c.detail));
  return row;
}
function verification(r) {
  const panel=div('panel',div('section-head',el('h2','','Verification'),text('Recorded results','small')));
  const selected=r.rounds.find(a=>a.number===round) || r.rounds.at(-1);
  if (!selected) {
    panel.append(div('hint',r.checks.length?'Planned checks · No results yet':'No checks recorded yet.'));
    for (const name of r.checks) panel.append(checkRow({name,status:'pending'},r));
    return panel;
  }
  const tabs=div('tabs');
  for (const item of r.rounds) {
    const b=button(item.number?'Attempt '+item.number:'Baseline','tab',()=>{
      round=item===r.rounds.at(-1)?null:item.number;
      drawDetail();
    });
    b.setAttribute('aria-pressed',String(selected===item));
    tabs.append(b);
  }
  panel.append(tabs);
  const results=selected.checks;
  const n=results.filter(c=>c.status==='pass').length;
  const f=results.filter(c=>bad.includes(c.status)).length;
  const exp=results.filter(c=>c.status==='expected_failure').length;
  panel.append(div('summary',text(n===1?'1 check passed':n+' checks passed',n?'positive':''),text(f+' failed or errored',f?'failure':''),
    exp?text(exp===1?'1 expected failure':exp+' expected failures'):null,code(selected.commit)));
  for (const check of results) panel.append(checkRow(check,r));
  if (selected.current) panel.append(checkRow({name:selected.current,status:selected.interrupted?'interrupted':'running'},r));
  if (selected.number) {
    const remaining=r.checks.slice(results.length+(selected.current?1:0));
    const status=selected.current&&!selected.interrupted?'pending':'missing';
    for (const name of remaining) panel.append(checkRow({name,status},r));
  }
  for (const [i,m] of selected.mutations.entries()) {
    const testing=r.status==='testing_mutations' && selected===r.rounds.at(-1) &&
      i===selected.mutations.length-1 && m.status==='inconclusive';
    panel.append(div('check',div('line',text('Mutation · '+m.name,'bold'),badge(testing?'running':m.status)),
      m.detected_by.length?div('small','Detected by '+m.detected_by.join(', ')):null));
  }
  if (selected.review || (r.status==='reviewing' && selected===r.rounds.at(-1))) {
    panel.append(div('check line',text('Independent review','bold'),badge(selected.review||'reviewing')));
  }
  return panel;
}
function drawDetail() {
  const r=current?.selected;
  if (!r) {
    $('detail').replaceChildren(div('panel empty',el('h1','',pinned?'Run unavailable':'No runs to show'),
      div('hint',pinned?'Choose another run or follow the latest update.':'Ask Copilot to plan a change. New runs appear here automatically.')));
    return;
  }
  const previousScroll=$('detail').querySelector('.batch-rows')?.scrollTop || 0;
  $('detail').replaceChildren(...(r.batch?[batchPanel(r)]:[]),intro(r),assignments(r),verification(r));
  if (r.batch) $('detail').querySelector('.batch-rows').scrollTop=previousScroll;
}
async function verify() {
  const r=current.selected;
  checking=true;
  drawDetail();
  try {
    const res=await fetch('evidence/'+r.id);
    if (!res.ok) throw Error();
    const data=await res.json();
    if (current.selected?.id===r.id && current.selected.updated===r.updated) {
      evidence={...data,verified:data.verified&&data.candidate===r.candidate,when:new Date().toLocaleTimeString()};
    }
  } catch {
    if (current.selected?.id===r.id) evidence={verified:false};
  } finally {
    checking=false;
    drawDetail();
  }
}
function syncLabel(offline=false) {
  $('sync').className=offline?'offline':pause?'paused':'online';
  $('sync').textContent=offline?'Disconnected':pause?'Paused':'Auto-refresh · 3s';
}
async function refresh() {
  const seq=++sequence;
  try {
    const res=await fetch(pinned?'state/'+pinned:'state');
    if (!res.ok) throw Error();
    const next=await res.json();
    if (seq!==sequence) return;
    if (next.selected?.id!==current?.selected?.id || next.selected?.updated!==current?.selected?.updated) {
      evidence=null;
      if (next.selected?.id!==current?.selected?.id) round=null;
    }
    current=next;
    const signature=JSON.stringify(next)+(next.selected&&idle(next.selected));
    if (signature!==previous) {
      previous=signature;
      drawList();
      drawDetail();
    }
    $('connection').hidden=!next.skipped;
    if (next.skipped) $('connection').textContent='Some run records are unreadable or inconsistent. The latest update may be missing.';
    syncLabel();
  } catch {
    if (seq!==sequence) return;
    syncLabel(true);
    $('connection').textContent='Updates stopped. Showing the last snapshot. Check the dashboard terminal or reopen the dashboard.';
    $('connection').hidden=false;
  }
}
$('refresh').onclick=refresh;
$('follow').onclick=()=>select('');
$('search').oninput=drawList;
$('pause').onclick=()=>{
  pause=!pause;
  $('pause').textContent=pause?'Resume':'Pause';
  if (pause) {sequence++; syncLabel();} else refresh();
};
refresh();
setInterval(()=>{if (!pause && !document.hidden) refresh();},3000);
document.addEventListener('visibilitychange',()=>{if (!pause&&!document.hidden) refresh();});
