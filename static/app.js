const el = id => document.getElementById(id);
const stageNames = ["Proposal A", "Proposal B", "Cross-examination", "Decision brief"];
let active = null;
let current = null;
let version = 0;
function node(tag, text) {
  const element = document.createElement(tag);
  element.textContent = text;
  return element;
}
async function api(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw Error(data.error || "Request failed.");
  return data;
}
function choose(id) {
  active = id; current = null; version++;
  el("error").textContent = "";
  el("compose").hidden = Boolean(id);
  el("detail").hidden = true;
  refresh();
}
function render(run) {
  current = run;
  el("detail").hidden = false;
  el("status").textContent = run.status.toUpperCase() + (run.status === "running" ? " / " + stageNames[run.stage] : "");
  el("title").textContent = run.goal;
  el("assumption").textContent = run.assumption ? "Changed assumption — " + run.assumption : "";
  el("engine").textContent = run.model + " · " + new Date(run.created).toLocaleString();
  el("cards").replaceChildren(...Object.entries(run.evidence).map(([id,text]) => {
    const card = node("div",""); card.className = "card";
    card.append(node("b",id),document.createTextNode("  " + text)); return card;
  }));
  el("trail").replaceChildren(...run.steps.map(step => {
    const article = node("article",""); article.append(node("h3",step.stage),node("p",step.text)); return article;
  }));
  el("comparison").replaceChildren();
  if (run.parent) {
    const parent = node("button","Open original run"); parent.onclick = () => choose(run.parent);
    el("comparison").append(parent);
    if (run.status === "complete") el("comparison").append(node("h3","Decision changes"),node("pre",run.diff.join("\n") || "Decision text is identical."));
  }
  el("error").textContent = run.error || "";
  el("fork").hidden = run.status !== "complete";
}
async function refresh() {
  const epoch = ++version;
  try {
    const [index,run] = await Promise.all([api("/api/runs"),active ? api("/api/runs/"+active) : null]);
    if (epoch !== version) return;
    el("library").replaceChildren(...index.runs.map(item => {
      const button = node("button",item.goal); button.append(node("span",(item.parent ? "Fork · " : "")+item.status));
      button.setAttribute("aria-current",String(item.id === active)); button.onclick = () => choose(item.id); return button;
    }));
    if (run) render(run);
  } catch (err) { if (epoch === version) el("error").textContent = err.message; }
}
async function launch(form, body) {
  const button = form.querySelector("button"); button.disabled = true;
  try {
    const run = await api("/api/runs",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
    el("change").value = ""; choose(run.id);
  } catch(err) { el("error").textContent = err.message; }
  finally { button.disabled = false; }
}
el("new").onclick = () => choose(null);
el("example").onclick = () => {
  el("goal").value = "Which first experiment should a neighborhood tool library run?";
  el("evidence").value = "Twenty residents offered to lend a tool.\nTwo volunteers can cover Saturdays.\nThe pilot budget is $300.";
};
el("compose").onsubmit = event => { event.preventDefault(); launch(event.target,{goal:el("goal").value,evidence:el("evidence").value}); };
el("fork").onsubmit = event => { event.preventDefault(); launch(event.target,{parent:active,assumption:el("change").value}); };
el("export").onclick = () => {
  if (!current) return;
  const run = current;
  const sections = ["# "+run.goal,"Model: "+run.model,"## Evidence",...Object.entries(run.evidence).map(([k,v])=>"- "+k+" "+v)];
  if(run.parent) sections.push("Original run: "+run.parent,"Changed assumption: "+run.assumption);
  for(const step of run.steps) sections.push("## "+step.stage,step.text);
  if(run.diff.length) sections.push("## Decision changes",run.diff.join("\n"));
  const url = URL.createObjectURL(new Blob([sections.join("\n\n")],{type:"text/markdown"}));
  const link = document.createElement("a"); link.href = url; link.download = "parallax-"+run.id+".md"; link.click(); setTimeout(()=>URL.revokeObjectURL(url),1000);
};
refresh();
setInterval(()=>{if(active && (!current || ["queued","running"].includes(current.status))) refresh();},1600);
