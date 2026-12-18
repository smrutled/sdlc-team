'use strict';
const $ = id => document.getElementById(id);
const labels = {
  starting:'Starting', planning:'Planning', designing_tests:'Designing tests', planned:'Plan only',
  waiting_for_build:'Waiting for build',
  checking_baseline:'Checking baseline', implementing:'Implementing', verifying:'Verifying',
  testing_mutations:'Testing mutations', reviewing:'In review', repairing:'Repairing', blocked:'Blocked',
  ready_for_human_review:'Ready for your review', todo:'To do', queued:'Queued', working:'Working',
  drafted:'Drafted', review:'Integrated', done:'Done', pass:'Passed', fail:'Failed', error:'Error',
  expected_failure:'Expected failure', detected:'Detected', survived:'Survived', inconclusive:'Inconclusive',
  changes_requested:'Changes requested', running:'Running', interrupted:'Interrupted', pending:'Pending', missing:'No result',
  checked:'Evidence checked', invalid:'Evidence issue', merged:'Merged'
};
const roles = {'bug-hunter':'Bug hunter', 'feature-dev':'Feature developer', misc:'Generalist'};
const good = ['pass','detected','done','checked','merged'];
const bad = ['blocked','fail','error','survived','changes_requested','invalid','interrupted'];
const quiet = ['todo','pending','queued','drafted','ready_for_human_review','review','missing'];
const warn = ['expected_failure','planned','inconclusive'];
const terminal = ['ready_for_human_review','blocked','planned','merged','invalid'];
const steps = ['Planning','Implementation','Verification','AI review','Your review'];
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
  const filtered = current.runs.filter(r => [issueText(r),...r.combined_ids,r.ticket_id,r.ticket_source,r.project,r.group,r.goal,r.run,r.status,label(r.status)]
    .join(' ').toLowerCase().includes(search));
  const items = filtered.map(r => {
    const b = button(div('item-wrap',
      div('line',text(r.ticket_id || (r.combined_ids.length?'Combined review':r.batch?'Item '+r.batch.number:r.project||r.group||'Local run'),'list-id'),text(clock(r.updated),'stamp')),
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
    route.append(div('step '+(r.merge?'past':cls),text(String(i+1),'num'),text(r.merge&&i===4?'Merged':s)));
  });
  return route;
}
let batchView={};
function batchGroup(status) {
  if (status==='merged') return 'Merged';
  if (status==='invalid') return 'Blocked';
  if (status==='queued') return 'Queued';
  if (status==='blocked') return 'Blocked';
  if (status==='planned') return 'Planned';
  if (status==='ready_for_human_review') return 'Your review';
  return 'Active';
}
function batchPanel(r) {
  if (batchView.group!==r.group) batchView={group:r.group,filter:'All',picked:new Set(),query:''};
  const view=batchView;
  const count=r.peers.reduce((sum,p)=>sum+p.batch.issues.length,0);
  const planning=r.batch.phase==='plan';
  const panel=div('panel batch-panel',div('section-head',el('h2','',planning?'Batch planning':'Batch execution'),
    text(count+(count===1?' issue':' issues')+' · '+r.peers.length+(r.peers.length===1?' item':' items'),'small')));
  const filters=div('filters');
  const rows=div('batch-rows');
  const actions=div('selection');
  const eligible=r.peers.filter(p=>p.selectable);
  const query=el('input','batch-search');
  query.type='search';
  query.placeholder='Find a ticket, team or shared file in this batch';
  query.setAttribute('aria-label','Search this batch');
  query.value=view.query;
  query.oninput=()=>{
    pinBatch();
    view.query=query.value;
    rows.scrollTop=0;
    render();
  };
  const selected=()=>eligible.filter(p=>view.picked.has(p.id));
  function pinBatch() {
    if (!pinned) {
      pinned=r.id;
      sequence++;
      $('follow').setAttribute('aria-pressed','false');
    }
  }
  function chooseFilter(name) {
    pinBatch();
    view.filter=name;
    rows.scrollTop=0;
    render();
  }
  function matches(p,name) {
    if (view.query.trim()&&![issueText(p),'item '+p.batch.number,p.batch.team?'team '+p.batch.team:'',
        ...p.batch.overlaps,p.current].join(' ').toLowerCase().includes(view.query.toLowerCase().trim())) return false;
    return name==='All'||(name==='Shared files'?p.batch.overlaps.length>0:batchGroup(p.status)===name);
  }
  function selection() {
    const picked=selected();
    const numbers=picked.map(p=>p.batch.number).join(', ');
    const scope=(picked.length===1?'item ':'items ')+numbers+' of batch '+r.approval_id;
    const issues=picked.reduce((n,p)=>n+p.batch.issues.length,0);
    actions.replaceChildren();
    if (!eligible.length) return;
    const hidden=picked.filter(p=>!matches(p,view.filter)).length;
    const selectionLabel=(picked.length===1?'Item ':'Items ')+numbers+' · '+issues+' issue'+(issues===1?'':'s');
    actions.append(div('line',text(picked.length?selectionLabel:planning?'Select items to review or approve together':'Select completed items for one PR','bold'),
      button(picked.length?'Clear selection':'Select visible','copy',()=>{
        pinBatch();
        view.picked.clear();
        if (!picked.length) for (const p of eligible) if (matches(p,view.filter)) view.picked.add(p.id);
        render();
      })));
    if (!picked.length) return;
    if (hidden) actions.append(div('shared',hidden+' selected outside this filter. The message includes every selected item.'));
    if (!planning) {
      if (picked.length<2) actions.append(text('Select at least two completed items.','small'));
      else {
        const message='SDLC Team, preview one combined PR for only items '+numbers+' of execution '+r.combine_from+
          ' from plan '+r.plan_id+'. Check the original evidence, list commits and shared files, and explain how you will verify them together. Wait for my approval. Do not publish.';
        actions.append(div('meta',text('Preview in Copilot Chat before combining branches.'),
          copyButton(message,'Copy combined PR preview','Copy preview request')));
      }
      return;
    }
    const review='Use SDLC Team to review only '+scope+'. Get a second opinion on each plan using Copilot subagents if available. Explain gaps and prior runs. Do not implement.';
    const approval='I approve only '+scope+'. Check the saved inputs and prior runs. Stop if already started or changed. Implement the selection in one SDLC Team batch on separate branches at the saved concurrency. Do not publish.';
    actions.append(div('meta',text('Paste into Copilot Chat. Copying starts no work.'),
      copyButton(review,'Copy review request','Copy review request'),
      copyButton(approval,'Copy approval for selection','Copy approval message')));
  }
  function render() {
    const active=document.activeElement?.dataset.filter;
    filters.replaceChildren();
    for (const name of ['All','Active','Queued',...(planning?['Planned']:['Your review','Merged']),'Blocked','Shared files']) {
      const total=r.peers.filter(p=>matches(p,name)).length;
      if (name==='Shared files'&&!total&&name!==view.filter) continue;
      const b=button('','filter',()=>chooseFilter(name));
      b.replaceChildren(text(name),text(String(total),'filter-count'));
      b.dataset.filter=name;
      b.setAttribute('aria-pressed',String(name===view.filter));
      filters.append(b);
      if (name===active) b.focus({preventScroll:true});
    }
    const top=rows.scrollTop;
    rows.replaceChildren();
    for (const peer of r.peers.filter(p=>matches(p,view.filter))) {
      const b=peer.batch;
      const details=div('issue-name');
      for (const issue of b.issues) {
        const identity=[issue.ticket_source,issue.ticket_id].filter(Boolean).join(' / ');
        details.append(div('',identity?div('small',identity):null,div('bold',issue.title)));
      }
      if (peer.current&&!terminal.includes(peer.status)) details.append(div('now-working',peer.current));
      if (b.overlaps.length) details.append(div('shared','Shared · '+b.overlaps.join(', ')));
      const line=div('batch-line');
      if (peer.selectable) {
        const check=el('input','pick');
        check.type='checkbox';
        check.checked=view.picked.has(peer.id);
        check.setAttribute('aria-label','Select item '+b.number);
        check.onchange=()=>{
          pinBatch();
          if (check.checked) view.picked.add(peer.id); else view.picked.delete(peer.id);
          selection();
        };
        line.append(check);
      }
      const row=button(div('batch-item',
        div('item-num',text('Item '+b.number,'bold'),div('small',b.team?'Team '+b.team:'Unassigned')),
        details,badge(peer.status)),'batch-select',()=>select(peer.id));
      row.setAttribute('aria-current',String(peer.id===r.id));
      line.append(row);
      if (peer.execution) line.append(button('View run','copy',()=>select(peer.execution)));
      rows.append(line);
    }
    if (!rows.childElementCount) rows.append(div('hint','No items match this filter.'));
    rows.scrollTop=top;
    selection();
  }
  if (r.peers.length>6||view.query) panel.append(query);
  panel.append(filters,rows,actions);
  render();
  return panel;
}
function planPanel(r) {
  const panel=div('note warn',el('strong','','Proposed work · No implementation or tests ran here.'));
  if (r.plan?.count) {
    const extra=r.plan.count-r.plan.files.length;
    panel.append(div('','Planned files · '+r.plan.files.join(', ')+(extra?' and '+extra+' more':'')));
  }
  const prior=r.peers?.find(p=>p.id===r.id)?.execution;
  if (prior) {
    panel.append(div('line',text('This item has a linked execution.'),button('View latest execution','copy',()=>select(prior))));
    return panel;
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
// Keep generated instructions independent of free-form board text and logs.
function messageTarget(r, commit) {
  const ticket=/^[\w#.-]{1,70}$/.test(r.ticket_id)?'ticket '+r.ticket_id+', ':'';
  const run=/^\d{8}-\d{6}-[0-9a-f]{8}(?:-\d{4,})?$/.test(r.run)?'run '+r.run:'';
  const sha=/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(commit)?'commit '+commit:'';
  return run||sha?ticket+[run,sha].filter(Boolean).join(', '):'';
}
function compose(r) {
  const target=messageTarget(r,r.review_head);
  const options=[];
  if (r.merge) options.push(['Check the merge','Summarize the recorded merge, what matched and any gaps. Separate original tests from post-merge checks.']);
  if (r.status==='blocked'||r.status==='invalid') options.push(['Explain the blocker','Identify the first failure, show the evidence and suggest the smallest next step. Do not retry yet.']);
  if (r.status==='planned') options.push(['Explain the plan','Explain the proposed changes, checks, risks and any previous executions. Do not start implementation.']);
  if (r.status==='ready_for_human_review') options.push(['Show the evidence','Check the exact run and commit. What changed, which tests ran and what should I review?']);
  options.push(['What needs attention?','Summarize progress, blockers and the next decision for this run.']);
  const sessions=el('select','session-choice');
  sessions.setAttribute('aria-label','Copilot worker session');
  for (const entry of [...r.sessions].reverse()) {
    const option=el('option','',entry.role+' · '+entry.call+' · reply '+entry.attempt+
      (entry.accepted?'':' (rejected)'));
    option.value=entry.call+' reply '+entry.attempt;
    sessions.append(option);
  }
  if (sessions.length) options.push(['Ask about a session','',false,true]);
  if (r.batch) options.push(['Check all teams','Summarize this entire batch by ticket. Show blockers, pending decisions and shared files first.']);
  if (r.status==='ready_for_human_review'&&!r.sample&&r.review_head) {
    options.push(['I merged the PR','I merged the PR. Confirm the host and exact commit before recording the merge locally. Check related open PRs. Ask for the link if unclear.',true]);
  }
  const dialog=el('dialog','review-dialog chief-dialog');
  dialog.setAttribute('aria-label','Message the chief');
  const choices=div('controls');
  const notes=el('textarea','review-notes');
  notes.setAttribute('aria-label','Optional message');
  const preview=div('message-preview');
  const actions=div('line');
  let chosen=0;
  function update() {
    const [,prompt,merge,history]=options[chosen];
    sessions.hidden=!history;
    const request=history?'Look up only the local Copilot session for '+sessions.value+
      ' in this run. Summarize its final response and compare it with the saved evidence. Flag rejected replies and missing evidence.':prompt;
    const body='SDLC Team, use '+target+'. '+request+
      (merge?' Do not change the remote or ticket.':' Read only. Do not start work or publish.')+
      (notes.value.trim()?'\n\n'+notes.value.trim():'');
    preview.textContent=body;
    const copy=copyButton(body,'Copy message','Copy this message for Copilot');
    copy.className='primary';
    actions.replaceChildren(text('Paste into Copilot Chat. Nothing is sent here.','small'),copy);
  }
  function choose(index) {
    chosen=index;
    [...choices.children].forEach((b,i)=>b.setAttribute('aria-pressed',String(i===index)));
    notes.placeholder=options[chosen][2]?'Paste the PR link if needed':'Add a question or context (optional)';
    update();
  }
  options.forEach(([title],i)=>choices.append(button(title,'',()=>choose(i))));
  notes.oninput=update;
  sessions.onchange=update;
  choose(0);
  dialog.append(div('line',el('h2','','Message the chief'),button('Close','',()=>dialog.close())),
    div('bold',title(r)),choices,sessions,notes,text('Message preview','small'),preview,actions);
  dialog.onclose=()=>dialog.remove();
  document.body.append(dialog);
  dialog.showModal();
}
function intro(r) {
  const state = evidence?.verified===false?'invalid':evidence?.verified&&!r.merge?'checked':r.status;
  const card=div('panel intro',
    div('line',div('eyebrow',[r.sample?'Practice run':r.project||r.group,r.batch?'Item '+r.batch.number:'',r.ticket_source,r.ticket_id].filter(Boolean).join(' / ')||'Local run'),badge(state)),
    el('h1','',title(r)),
    div('meta',text('Updated '+clock(r.updated)),r.model?text('Requested model · '+r.model):null,
      r.candidate?code(r.candidate):r.base?code('Base '+r.base):null),
    timeline(r),
    div('line path',div('meta',code(r.run),copyButton(r.folder,'Copy run path')),
      messageTarget(r,r.review_head)?button('Message the chief','',()=>compose(r)):null));
  if (r.current&&!terminal.includes(r.status)) card.append(div('note active',el('strong','','Current work'),r.current));
  if (r.batch?.phase==='execute') card.append(div('meta',code(r.branch),text('Independent branch · Combined changes untested')));
  if (r.combined.length) card.append(div('note active',el('strong','','Combined branch · '+r.combined.length+' items'),
    div('',r.combined_ids.filter(Boolean).join(' · ')),
    div('meta',...r.combined.map(s=>code('Item '+s.number+' · '+s.candidate)))));
  if (r.batch?.overlaps.length) card.append(div('note warn','Shared files in the plans · '+r.batch.overlaps.join(', ')+'. Check for conflicts during PR review.'));
  if (r.status==='planned') card.append(planPanel(r));
  if (r.verification_gaps.length) card.append(div('note warn',el('strong','','Verification gaps from the plan'),
    ...r.verification_gaps.map(gap=>div('',gap))));
  if (idle(r)) card.append(div('note warn','No board update for over five minutes. The runner may still be busy or may have stopped.'));
  if (r.status==='blocked'||r.error||r.questions.length) {
    card.append(div('note bad',el('strong','',r.blocked_during?'Blocked during '+label(r.blocked_during).toLowerCase():'Run blocked'),
      div('',r.questions.join(' ')||r.error||'Check the saved run summary for details.')));
  }
  if (r.status==='invalid') card.append(div('note bad','Merge record is inconsistent. Ask Copilot to check the saved evidence.'));
  if (r.merge) {
    const m=r.merge;
    card.append(div('note '+(m.same_tree?'good':'warn'),
      div('line',text('Merged into '+m.target,'bold'),code(m.landed.slice(0,12))),
      m.review_ref?div('small',m.review_ref):null,
      div('',m.same_tree?'The merged files match the reviewed commit.':'Merged files differ from the reviewed commit. Verify the merged version separately.'),
      div('small','Checks below cover the original candidate. Merge recorded '+clock(Date.parse(m.recorded_at))+'.')));
  }
  if (r.status==='ready_for_human_review'||r.merge) {
    const b=button(checking?'Checking…':'Recheck evidence','',()=>verify(false));
    const open=button(r.merge?'View original diff':'Review changes','primary',()=>verify(true));
    b.disabled=open.disabled=checking;
    const message=checking?'Checking the saved proof and comparing the diff with Git. Large changes may take a moment.':
      evidence?.verified?'Saved evidence checked at '+evidence.when+(r.merge?'.':'. Review the diff before requesting a PR.'):
      evidence?'Could not verify this run. Ask Copilot for the failure details before proceeding.':
      r.merge?'View the original changes or recheck their saved evidence.':
      'Review changes checks the saved evidence and opens the local diff. Nothing is published here.';
    card.append(div('note review-actions '+(evidence?.verified?'good':evidence?'bad':'active'),text(message),div('controls',open,b)));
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
let expandedActivity='';
function duration(ms) {
  const sec=Math.floor(ms/1000);
  return sec<60?sec+'s':sec<3600?Math.floor(sec/60)+'m '+sec%60+'s':Math.floor(sec/3600)+'h '+Math.floor(sec/60)%60+'m';
}
function updateTimes() {
  const r=current?.selected;
  if (!r||!$('elapsed')) return;
  const ago=Math.max(0,Date.now()-r.updated);
  const span=r.merge?null:terminal.includes(r.status)?r.updated-r.started:Date.now()-r.started;
  $('elapsed').textContent=(r.started&&span!=null&&span>=0?duration(span)+(terminal.includes(r.status)?' recorded':' since start')+' · ':'')+
    (ago<1000?'Updated just now':'Updated '+duration(ago)+' ago');
}
function activityPanel(r) {
  const elapsed=text('','small');
  elapsed.id='elapsed';
  const panel=div('panel activity',div('section-head',el('h2','','Activity'),elapsed));
  const events=r.activity.slice().reverse();
  if (!events.length) {
    panel.append(div('hint','No activity history was recorded for this run.'));
    return panel;
  }
  const expanded=expandedActivity===r.id;
  const list=div('events');
  const kinds={stage:'Workflow',task:'Task',review:'Review',check:'Check'};
  for (const e of events.slice(0,expanded?events.length:4)) {
    const time=new Date(e.at);
    const stamp=el('time','small',time.toLocaleTimeString());
    stamp.title=time.toLocaleString();
    list.append(div('event',stamp,div('event-name',text(kinds[e.kind],'small'),text(e.name,'bold')),badge(e.state)));
  }
  panel.append(list);
  if (events.length>4) panel.append(button(expanded?'Show latest four':'Show '+events.length+' recorded events','copy',()=>{
    expandedActivity=expanded?'':r.id;
    panel.replaceWith(activityPanel(r));
    updateTimes();
  }));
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
  const active=document.activeElement;
  const focus=active.matches('.batch-search,.pick')?active.getAttribute('aria-label'):null;
  const cursor=active.matches('.batch-search')?[active.selectionStart,active.selectionEnd]:null;
  const scroll=$('detail').querySelector('.events')?.scrollTop || 0;
  const sections=[...(r.batch?[batchPanel(r)]:[]),intro(r),assignments(r),verification(r)];
  if (r.activity.length) sections.splice(r.status==='planned'?sections.length:(r.batch?2:1),0,activityPanel(r));
  $('detail').replaceChildren(...sections);
  updateTimes();
  if (expandedActivity===r.id&&$('detail').querySelector('.events')) $('detail').querySelector('.events').scrollTop=scroll;
  if (r.batch) $('detail').querySelector('.batch-rows').scrollTop=previousScroll;
  if (focus) {
    const field=Array.from($('detail').querySelectorAll('.batch-search,.pick')).find(i=>i.getAttribute('aria-label')===focus);
    field?.focus({preventScroll:true});
    if (field&&cursor) field.setSelectionRange(...cursor);
  }
}
const reviewDrafts=new Map();
function reviewChanges(r, data) {
  const key=r.id+':'+data.commit;
  const draft=reviewDrafts.get(key)||{line:null,comment:''};
  reviewDrafts.set(key,draft);
  // Use generated identifiers only. Never insert code, titles or arbitrary paths into a chat instruction.
  const target=messageTarget(r,data.commit);
  const dialog=el('dialog','review-dialog');
  dialog.setAttribute('aria-label','Review changes');
  const close=button('Close','',()=>dialog.close());
  dialog.onclose=()=>dialog.remove();
  const diff=div('patch');
  const actions=div('review-actions');
  const location=text('','small');
  const notes=el('textarea','review-notes');
  notes.setAttribute('aria-label','Review comment');
  notes.placeholder='What should change? Your notes stay in this tab until you copy and send them.';
  notes.value=draft.comment;
  function messages() {
    const where=draft.line?'candidate.diff line '+draft.line:'Whole change';
    location.textContent=where;
    const feedback='SDLC Team review feedback for '+target+'. '+where+'. Check this exact candidate. Propose a follow-up plan and wait for approval. Do not publish.\n\n'+draft.comment.trim();
    const pr='I reviewed '+target+'. Recheck the exact saved evidence, confirm the repository and target branch, and open a draft PR for this commit. Stop if ambiguous or already submitted. Do not merge or close the ticket.';
    const copy=copyButton(feedback,'Copy feedback','Copy review feedback');
    copy.disabled=!draft.comment.trim();
    if (r.merge||data.merged) {
      actions.replaceChildren(text('Merged · Send feedback as a follow-up.','small'),copy);
      return;
    }
    const request=copyButton(pr,'Copy draft PR request','Copy draft PR request');
    request.disabled=!messageTarget(r,'')||!!draft.comment.trim()||!!draft.line||!!r.sample;
    actions.replaceChildren(text('Paste one message into Copilot Chat.','small'),div('controls',copy,request));
  }
  notes.oninput=()=>{draft.comment=notes.value;messages();};
  const lines=data.diff.split('\n');
  if (!lines.at(-1)) lines.pop();
  // Render in pages so large patches cannot flood the browser with DOM nodes.
  let start=draft.line?Math.floor((draft.line-1)/250)*250:0;
  const nav=div('line');
  function render() {
    const back=button('Previous','copy',()=>{start-=250;render();});
    const next=button('Next','copy',()=>{start+=250;render();});
    back.disabled=start===0;
    next.disabled=start+250>=lines.length;
    nav.replaceChildren(back,text('Diff lines '+(start+1)+'–'+Math.min(start+250,lines.length)+' of '+lines.length,'small'),next);
    nav.hidden=lines.length<=250;
    diff.replaceChildren();
    lines.slice(start,start+250).forEach((line,index)=>{
      const number=start+index+1;
      const tone=line.startsWith('diff ')||line.startsWith('@@')?'hunk':line.startsWith('+')?'addition':line.startsWith('-')?'deletion':'';
      const b=button(String(number),'line-no',()=>{
        draft.line=draft.line===number?null:number;
        for (const item of diff.querySelectorAll('button')) item.setAttribute('aria-pressed',String(item.textContent===String(draft.line)));
        messages();
        notes.focus({preventScroll:true});
      });
      b.setAttribute('aria-pressed',String(draft.line===number));
      b.setAttribute('aria-label','Comment on diff line '+number);
      diff.append(div('patch-row '+tone,b,code(line)));
    });
    diff.scrollTop=0;
  }
  render();
  messages();
  dialog.append(div('line',el('h2','','Review changes'),close),div('bold',title(r)),
    div('meta',code(r.run),code(data.commit.slice(0,12)),text('Evidence checked · '+evidence.when)),
    div('small','Select a diff line number to reference it in your feedback. Select it again to clear.'),
    nav,diff,div('line',location,button('Clear draft','copy',()=>{
      draft.line=null;draft.comment='';notes.value='';messages();render();
    })),notes,actions);
  document.body.append(dialog);
  dialog.showModal();
}
async function verify(changes) {
  const r=current.selected;
  pinned=r.id;
  sequence++;
  drawList();
  checking=true;
  drawDetail();
  try {
    const res=await fetch((changes?'changes/':'evidence/')+r.id);
    if (!res.ok) throw Error();
    const data=await res.json();
    if (current.selected?.id===r.id && current.selected.updated===r.updated) {
      evidence={unreported:data.unreported,verified:data.verified&&data.candidate===r.candidate&&/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(data.commit),
        when:new Date().toLocaleTimeString()};
      if (changes&&evidence.verified) reviewChanges(r,data);
    }
  } catch {
    if (current.selected?.id===r.id) evidence={verified:false};
  } finally {
    checking=false;
    drawDetail();
  }
}
let stream=null, live=false, failed=false, lastRefresh=0;
function syncLabel() {
  $('sync').className=pause?'paused':failed?'offline':'online';
  $('sync').textContent=pause?'Paused':failed?'Disconnected':live?'Live':'Auto-refresh · 3s';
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
    if (next.selected?.merge && !current?.selected?.merge) document.querySelector('dialog.review-dialog:not(.chief-dialog)')?.close();
    current=next;
    failed=false;
    lastRefresh=Date.now();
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
    failed=true;
    syncLabel();
    $('connection').textContent='Updates stopped. Showing the last snapshot. Check the dashboard terminal or reopen the dashboard.';
    $('connection').hidden=false;
  }
}
$('refresh').onclick=refresh;
$('follow').onclick=()=>select('');
$('search').oninput=drawList;
function watch() {
  stream?.close();
  stream=null;
  live=false;
  sequence++;
  if (pause||document.hidden) {syncLabel();return;}
  refresh();
  if (!window.EventSource) return;
  const channel=new EventSource('events');
  stream=channel;
  channel.onmessage=()=>{
    if (stream!==channel) return;
    live=true;
    refresh();
  };
  channel.onerror=()=>{
    if (stream!==channel) return;
    live=false;
    refresh();
  };
}
$('pause').onclick=()=>{
  pause=!pause;
  $('pause').textContent=pause?'Resume':'Pause';
  watch();
};
watch();
setInterval(()=>{
  if (pause||document.hidden) return;
  updateTimes();
  // Refresh periodically even on a quiet stream, for elapsed warnings and file-only changes.
  if (Date.now()-lastRefresh>=(live&&!failed?30000:3000)) {
    lastRefresh=Date.now();
    refresh();
  }
},1000);
document.addEventListener('visibilitychange',watch);
