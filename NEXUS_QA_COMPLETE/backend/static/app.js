let current=null, snapshot=null;
const $=id=>document.getElementById(id);
async function api(path,method="GET",body){const r=await fetch(path,{method,headers:{"Content-Type":"application/json"},body:body?JSON.stringify(body):undefined});const t=await r.text();let d;try{d=JSON.parse(t)}catch{d=t}if(!r.ok)throw new Error(d.detail||t);return d}
function out(x){$("output").textContent=typeof x==="string"?x:JSON.stringify(x,null,2)}
async function loadList(){let xs=await api("/api/workflows");$("workflows").innerHTML=xs.map(x=>`<option value="${x.id}">${x.id.slice(0,8)} · ${x.stage} · ${x.status}</option>`).join("");if(current&&xs.some(x=>x.id===current))$("workflows").value=current;else current=xs[0]?.id||null;if(current)await loadOne()}
async function loadOne(){if(!current)return; snapshot=await api(`/api/workflows/${current}`);$("details").innerHTML=`<p><b>Stage:</b> ${snapshot.stage} &nbsp; <b>Status:</b> ${snapshot.status} &nbsp; <b>Repair attempts:</b> ${snapshot.attempts}/3</p><p><b>Source:</b> ${snapshot.source}</p><p><b>Workspace:</b> ${snapshot.workspace}</p><p><b>Events:</b> ${snapshot.events.length}</p>`}
$("create").onsubmit=async e=>{e.preventDefault();try{let d=await api("/api/workflows","POST",{source_type:$("type").value,source:$("source").value,branch:$("branch").value});current=d.id;await loadList();out(d)}catch(e){out(e.message)}};
$("refresh").onclick=()=>loadList().catch(e=>out(e.message));
$("workflows").onchange=async e=>{current=e.target.value;await loadOne()};
document.querySelectorAll("[data-action]").forEach(b=>b.onclick=async()=>{
 if(!current)return out("Select a workflow first.");
 const a=b.dataset.action;
 try{
 let d;
 if(a==="run-qa")d=await api(`/api/workflows/${current}/run-qa`,"POST",{});
 else if(a==="approve-fix"){if(!confirm("Approve the proposed fix? This records approval but does not automatically apply code."))return;d=await api(`/api/workflows/${current}/approve-fix`,"POST",{approved:true})}
 else if(a==="apply-fix")d=await api(`/api/workflows/${current}/apply-fix`,"POST",{});
 else if(a==="run-build"){const raw=prompt("Enter approved build command as JSON array", '["python","-m","compileall","."]');if(!raw)return;d=await api(`/api/workflows/${current}/run-build`,"POST",{command:JSON.parse(raw)})}
 else if(a==="generate-tests")d=await api(`/api/workflows/${current}/generate-tests`,"POST",{});
 else if(a==="approve-tests"){if(!confirm("Approve generated tests?"))return;d=await api(`/api/workflows/${current}/approve-tests`,"POST",{approved:true})}
 else if(a==="run-tests"){const raw=prompt("Enter approved test command as JSON array",'["python","-m","pytest"]');if(!raw)return;d=await api(`/api/workflows/${current}/run-tests`,"POST",{command:JSON.parse(raw)})}
 else if(a==="retry-fix"){if(!confirm("Authorize one repair attempt? Maximum three."))return;d=await api(`/api/workflows/${current}/retry-fix`,"POST",{approved:true})}
 else if(a==="run-security")d=await api(`/api/workflows/${current}/run-security`,"POST",{});
 else d=await api(`/api/workflows/${current}/report`);
 out(d);await loadOne();await loadList();
 }catch(e){out(e.message)}
});
(async()=>{try{$("health").textContent=JSON.stringify(await api("/api/health"));await loadList()}catch(e){$("health").textContent="Backend unavailable";out(e.message)}})();
