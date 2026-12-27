// Agent network graph — manager at center, crew on a ring, live edges
import { esc } from "./api.js";

const NS = "http://www.w3.org/2000/svg";
let nodeEls = {};
let edgeEls = {};

export function renderGraph(container, agents, onNodeClick) {
  container.innerHTML = "";
  nodeEls = {};
  edgeEls = {};

  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 800 500");
  svg.setAttribute("preserveAspectRatio", "none");

  const defs = document.createElementNS(NS, "defs");
  defs.innerHTML = `
    <linearGradient id="edgeGrad" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#22d3ee"/><stop offset="1" stop-color="#f472b6"/>
    </linearGradient>`;
  svg.appendChild(defs);
  container.appendChild(svg);

  const W = 800, H = 500;
  const manager = agents.find((a) => a.key === "manager") || agents[0];
  const others = agents.filter((a) => a.key !== manager?.key);

  const pos = {};
  if (manager) pos[manager.key] = { x: W / 2, y: H / 2 };

  const n = others.length || 1;
  others.forEach((a, i) => {
    const angle = -Math.PI / 2 + (i * 2 * Math.PI) / n;
    pos[a.key] = {
      x: W / 2 + Math.cos(angle) * 300,
      y: H / 2 + Math.sin(angle) * 175,
    };
  });

  // edges first (under nodes)
  agents.filter((a) => a.key !== manager?.key).forEach((a) => {
    const p = pos[manager.key], q = pos[a.key];
    // curve slightly
    const mx = (p.x + q.x) / 2 + (q.y - p.y) * 0.08;
    const my = (p.y + q.y) / 2 - (q.x - p.x) * 0.08;
    const line = document.createElementNS(NS, "path");
    line.setAttribute("d", `M ${p.x} ${p.y} Q ${mx} ${my} ${q.x} ${q.y}`);
    line.setAttribute("class", "edge");
    line.dataset.agent = a.key;
    svg.appendChild(line);
    edgeEls[a.key] = line;
  });

  // nodes
  agents.forEach((a) => {
    const p = pos[a.key] || { x: W / 2, y: H / 2 };
    const node = document.createElement("div");
    node.className = `a-node${a.key === "manager" ? " manager" : ""}${a.enabled ? "" : " disabled"}`;
    node.dataset.key = a.key;
    node.style.left = `${(p.x / W) * 100}%`;
    node.style.top = `${(p.y / H) * 100}%`;
    node.innerHTML = `
      <div class="a-avatar">${a.emoji || "🤖"}</div>
      <div class="a-name">${esc(a.name.replace(" (Manager)", ""))}</div>
      <div class="a-status" data-role="${esc(a.role || "")}">${a.enabled ? "idle" : "off"}</div>`;
    node.addEventListener("click", () => onNodeClick && onNodeClick(a.key));
    container.appendChild(node);
    nodeEls[a.key] = node;
  });
}

export function setBusy(key, busy, label) {
  const node = nodeEls[key];
  if (node) {
    node.classList.toggle("busy", !!busy);
    const st = node.querySelector(".a-status");
    if (st) {
      st.textContent = busy ? (label || "working…") : "idle";
      st.title = busy ? (label || "working…") : (st.dataset.role || "");
    }
  }
  const edge = edgeEls[key];
  if (edge && key !== "manager") edge.classList.toggle("active", !!busy);
}

export function pulse(key) {
  const node = nodeEls[key];
  if (!node) return;
  const av = node.querySelector(".a-avatar");
  av.style.transform = "scale(1.25)";
  setTimeout(() => { av.style.transform = ""; }, 220);
}

export function getNode(key) {
  return nodeEls[key];
}
