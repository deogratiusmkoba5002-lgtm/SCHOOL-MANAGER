/* DrDemic Tuition: solving sessions (questions, predicted wrong answers, help requests) */
let SOLVE_RULES=[];
const freshRules=()=>[{answer:"",correct:true,feedback:"Well done!"},{answer:"",correct:false,feedback:""}];

async function openSolve(sid,r){
  show("room");
  const s=r.session,T=me.role==="teacher";
  ROOM={sid,last:0,student:null,status:s.status,s,paid:r.paid,qid:null};
  const head=`<div class="row"><button onclick="openCourse(CUR.id)">← Back</button><h2>${esc(s.title)}</h2>
    <span class="badge">✏️ Solving session</span><span id="st"></span><span class="sp"></span><span id="av" class="muted"></span></div>`;
  if(T){
    SOLVE_RULES=freshRules();
    $("v-room").innerHTML=head+`
      <div class="panel"><div class="row"><button class="red" onclick="endSession()">End session</button>
        <span class="muted">Starts ${fdt(s.scheduled_at)}. Students can attempt questions from the start time.</span></div></div>
      <div class="panel"><h3>Add a question</h3>
        <textarea id="sq-body" rows="3" placeholder="e.g. Simplify 3(4 × 5 + 2)"></textarea>
        <div class="row" style="margin-top:8px"><input id="sq-img" type="file" accept="image/*"><span class="muted">Optional picture / diagram</span></div>
        <b>Answers you expect</b>
        <p class="muted" style="margin:4px 0 8px">Tick <i>Correct</i> for right answers. Add the wrong answers students are likely to give, each with a hint they will see.</p>
        <div id="sq-rules"></div>
        <button type="button" onclick="addRule()">+ Add another answer</button>
        <div style="margin-top:12px"><span class="muted">If the answer matches none of the above, the student sees:</span>
          <textarea id="sq-other" rows="2" placeholder="Not correct. Try again. Remember what we did on BODMAS (see Example 3)."></textarea></div>
        <div style="margin-top:12px"><button class="pri" onclick="saveQuestion()">Save question</button></div></div>
      <div id="qlist"></div>
      <div class="panel"><b>Students who need help</b><div id="inbox"></div></div>
      <div class="panel" id="tp" style="display:none"><b id="tn"></b><div id="att" class="muted" style="margin:6px 0"></div>
        <div id="thr" style="margin:8px 0"></div>
        <textarea id="q" rows="2" placeholder="Reply, attach a photo of the solution…"></textarea>
        <div class="row" style="margin-top:6px"><input id="qi" type="file" accept="image/*"><button class="pri" onclick="sendMsg()">Send</button></div></div>`;
    drawRules();loadQuestions();
    beat();timers.push(setInterval(beat,10000));
    pollTeacher();timers.push(setInterval(pollTeacher,4000));
    timers.push(setInterval(loadAttempts,6000));
  }else{
    $("v-room").innerHTML=head+`
      <div id="end" class="alert" style="display:none">This session has ended. Thank you!</div>
      <div id="qlist"></div>
      <div class="panel"><b>Message your teacher</b> <span id="qtag" class="badge"></span>
        <textarea id="q" rows="2" placeholder="Describe where you are stuck. Attach a photo of your working." style="margin-top:6px"></textarea>
        <div class="row" style="margin-top:6px"><input id="qi" type="file" accept="image/*"><button class="pri" onclick="sendMsg()">Send</button></div></div>
      <div class="panel"><b>Conversation</b><div id="thr" style="margin-top:8px"></div></div>`;
    loadQuestions();pollStudent();timers.push(setInterval(pollStudent,4000));
  }
  applyStatus(s);
}

/* ── teacher: build questions ── */
function drawRules(){
  $("sq-rules").innerHTML=SOLVE_RULES.map((x,i)=>`<div class="panel" style="padding:10px;margin-bottom:8px">
    <div class="row"><input placeholder="Answer, e.g. 84" value="${esc(x.answer)}" oninput="SOLVE_RULES[${i}].answer=this.value">
      <label class="muted" style="white-space:nowrap"><input type="checkbox" style="width:auto" ${x.correct?"checked":""} onchange="SOLVE_RULES[${i}].correct=this.checked"> Correct</label>
      <button class="red" type="button" onclick="delRule(${i})">×</button></div>
    <input placeholder="What the student sees (hint or praise)" value="${esc(x.feedback)}" oninput="SOLVE_RULES[${i}].feedback=this.value"></div>`).join("");}
function addRule(){SOLVE_RULES.push({answer:"",correct:false,feedback:""});drawRules();}
function delRule(i){SOLVE_RULES.splice(i,1);drawRules();}
async function saveQuestion(){
  const fd=new FormData();
  fd.append("body",$("sq-body").value);
  fd.append("rules",JSON.stringify(SOLVE_RULES));
  fd.append("other_feedback",$("sq-other").value);
  const f=$("sq-img").files[0];if(f)fd.append("image",f);
  const r=await api(`/sessions/${ROOM.sid}/questions`,"POST",fd,true);
  if(!r.ok)return toast(r.error);
  toast("Question saved");
  $("sq-body").value="";$("sq-other").value="";$("sq-img").value="";
  SOLVE_RULES=freshRules();drawRules();loadQuestions();}
async function delQuestion(id){
  if(!confirm("Delete this question and all attempts on it?"))return;
  const r=await api("/questions/"+id,"DELETE");if(!r.ok)return toast(r.error);loadQuestions();}

/* ── both roles: question list ── */
async function loadQuestions(){
  const el=$("qlist");if(!el)return;
  const r=await api(`/sessions/${ROOM.sid}/questions`);
  if(!r.ok){el.innerHTML=`<div class="alert">${esc(r.error||"Could not load questions")}</div>`;return;}
  const T=me.role==="teacher";
  if(!r.questions.length){el.innerHTML=`<div class="empty">${T?"No questions yet. Add your first one above.":"Your teacher has not added questions yet."}</div>`;return;}
  el.innerHTML=r.questions.map(q=>{
    const img=q.has_image?`<img src="${U(`/questions/${q.id}/image`)}" style="max-width:280px;border-radius:8px;margin:6px 0">`:"";
    if(T)return `<div class="panel"><div class="row"><b>Q${q.position}</b><span class="badge">${q.tried} tried · ${q.solved} solved</span><span class="sp"></span>
      <button class="red" onclick="delQuestion(${q.id})">Delete</button></div>
      <p style="white-space:pre-wrap">${esc(q.body)}</p>${img}
      <table>${q.rules.map(x=>`<tr><td>${x.correct?"✅":"❌"} <b>${esc(x.answer)}</b></td><td class="muted">${esc(x.feedback)}</td></tr>`).join("")}
      ${q.other_feedback?`<tr><td class="muted">Anything else</td><td class="muted">${esc(q.other_feedback)}</td></tr>`:""}</table></div>`;
    return `<div class="panel"><div class="row"><b>Q${q.position}</b>
      ${q.solved?'<span class="badge on">✅ Solved</span>':(q.attempts?`<span class="badge warn">${q.attempts} attempt${q.attempts===1?"":"s"}</span>`:"")}</div>
      <p style="white-space:pre-wrap">${esc(q.body)}</p>${img}
      <div class="row"><input id="ans-${q.id}" placeholder="Your answer" onkeydown="if(event.key==='Enter')attempt(${q.id})">
        <button class="pri" onclick="attempt(${q.id})">Check</button></div>
      <div id="sfb-${q.id}" class="alert ${q.last_correct?"ok":""}" style="display:${q.last_feedback?"block":"none"}">${q.last_feedback?(q.last_correct?"✅ ":"❌ ")+esc(q.last_feedback):""}</div>
      <div class="row"><button onclick="askSolution(${q.id},${q.position})">I'm stuck: send me the solution</button>
        <button onclick="askCheck(${q.id},${q.position})">📷 Check my working</button></div></div>`;
  }).join("");
}

/* ── student actions ── */
async function attempt(qid){
  const v=$("ans-"+qid).value.trim();if(!v)return toast("Type your answer");
  const r=await api(`/questions/${qid}/attempt`,"POST",{answer:v});
  if(!r.ok)return toast(r.error);
  const fb=$("sfb-"+qid);fb.style.display="block";fb.className="alert"+(r.correct?" ok":"");
  fb.textContent=(r.correct?"✅ ":"❌ ")+r.feedback;}
async function askSolution(qid,n){
  if(!confirm(`Ask your teacher for the full solution to Q${n}?`))return;
  const fd=new FormData();fd.append("body",`Please send me the solution to Q${n}. I'm stuck.`);fd.append("question_id",qid);
  const r=await api(`/sessions/${ROOM.sid}/messages`,"POST",fd,true);
  if(!r.ok)return toast(r.error);toast("Request sent. Your teacher will reply below.");pollStudent();}
function askCheck(qid,n){
  ROOM.qid=qid;$("qtag").textContent="About Q"+n;
  $("q").focus();$("q").scrollIntoView({behavior:"smooth",block:"center"});}

/* ── teacher: what this student typed ── */
async function loadAttempts(){
  const el=$("att");if(!el||!ROOM||!ROOM.student)return;
  const r=await api(`/sessions/${ROOM.sid}/attempts?student_id=${ROOM.student}`);
  el.innerHTML=r.ok&&r.attempts.length
    ?"Recent answers: "+r.attempts.map(a=>`Q${a.position}: <b>${esc(a.answer)}</b> ${a.correct?"✅":"❌"}`).join(" · ")
    :"This student has not typed any answers yet.";}