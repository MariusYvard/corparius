// Perspective projection of a force layout in three-dimensional space.
export const colors = {
  company: "#f5cb78", agent: "#91baff", task: "#f1a4c4", memory: "#b7a3ff",
  workflow: "#79dec1", step: "#97c9b3", run: "#f2ae82", document: "#90ddec",
};

function relationKey(source, relation, target) {
  return JSON.stringify([source, relation, target]);
}

function layout(nodes, links) {
  const points = nodes.map((node, i) => {
    const z = 1 - 2 * (i + .5) / nodes.length;
    const angle = i * Math.PI * (3 - Math.sqrt(5));
    const r = Math.sqrt(1 - z * z);
    return { ...node, x: 95 * r * Math.cos(angle), y: 95 * r * Math.sin(angle), z: z * 95 };
  });
  const positions = new Map(points.map(n => [n.id, n]));
  const edges = links.flatMap(link => {
    const a = positions.get(link.source), b = positions.get(link.target);
    return a && b ? [{ a, b, relation: link.relation, key: relationKey(link.source, link.relation, link.target) }] : [];
  });
  for (let iteration = 0; iteration < 35; iteration++) {
    const cooling = 1 - iteration / 40;
    for (let i = 0; i < points.length; i++) {
      const a = points[i];
      for (let j = i + 1; j < points.length; j++) {
        const b = points[j];
        const x = a.x - b.x, y = a.y - b.y, z = a.z - b.z;
        const force = cooling * 45 / Math.max(50, x * x + y * y + z * z);
        a.x += x * force; a.y += y * force; a.z += z * force;
        b.x -= x * force; b.y -= y * force; b.z -= z * force;
      }
    }
    for (const { a, b, relation } of edges) {
      const x = a.x - b.x, y = a.y - b.y, z = a.z - b.z;
      const distance = Math.hypot(x, y, z) || 1;
      const hub = relation === "contains";
      const force = cooling * (hub ? .018 : .055) * (distance - (hub ? 125 : 64)) / distance;
      a.x -= x * force; a.y -= y * force; a.z -= z * force;
      b.x += x * force; b.y += y * force; b.z += z * force;
    }
    for (const point of points) {
      point.x *= .985; point.y *= .985; point.z *= .985;
    }
  }
  return { points, edges };
}

export function graph3d(canvas, onSelect) {
  const ctx = canvas.getContext("2d");
  let scene = { points: [], edges: [] };
  let selected = "", highlighted = new Set(), traced = new Set(), dots = [];
  let yaw = -.3, pitch = .18, zoom = 1, drag;

  function draw() {
    if (!ctx) return;
    const { width, height } = canvas.getBoundingClientRect();
    if (!width || !height) return;
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = width * ratio; canvas.height = height * ratio;
    ctx.scale(ratio, ratio);
    const cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
    const spread = Math.max(80, ...scene.points.map(p => Math.hypot(p.x, p.y, p.z)));
    const scale = Math.min(width, height) * zoom / (spread * 2.45);
    dots = scene.points.map(point => {
      const x = point.x * cy - point.z * sy;
      const z = point.x * sy + point.z * cy;
      const y = point.y * cp - z * sp;
      const depth = point.y * sp + z * cp;
      const projection = 3 * spread / (3 * spread - depth);
      return {
        point, x: width / 2 + x * scale * projection, y: height / 2 + y * scale * projection,
        depth, radius: (point.kind === "company" ? 9 : 5) * projection,
      };
    }).sort((a, b) => a.depth - b.depth);
    const lookup = new Map(dots.map(dot => [dot.point.id, dot]));
    for (const { a, b, key } of scene.edges) {
      const from = lookup.get(a.id), to = lookup.get(b.id);
      const active = traced.has(key);
      const neighbor = selected === a.id || selected === b.id;
      ctx.strokeStyle = active ? "#77decb" : neighbor ? "#6c88b6b3" : "#6c88b647";
      ctx.lineWidth = active ? 2 : 1;
      ctx.beginPath(); ctx.moveTo(from.x, from.y); ctx.lineTo(to.x, to.y); ctx.stroke();
    }
    const occupied = [];
    for (const { point, x, y, radius } of dots) {
      const active = point.id === selected || highlighted.has(point.id);
      ctx.fillStyle = colors[point.kind] || "#dedaf0";
      ctx.beginPath(); ctx.arc(x, y, radius, 0, Math.PI * 2); ctx.fill();
      if (active) {
        ctx.strokeStyle = ctx.fillStyle;
        ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.arc(x, y, radius + 4, 0, Math.PI * 2); ctx.stroke();
      }
    }
    ctx.font = "12px system-ui";
    for (const { point, x, y, radius } of [...dots].reverse()) {
      const active = point.id === selected || highlighted.has(point.id);
      if (!active && !["company", "agent", "workflow", "document"].includes(point.kind)) continue;
      const label = point.title.length > 35 ? point.title.slice(0, 34) + "…" : point.title;
      const left = x + radius + 6, right = left + ctx.measureText(label).width;
      if (right > width - 4 || y < 14 || y > height - 4) continue;
      if (!active && occupied.some(box => Math.abs(box.y - y) < 15 && box.left < right && box.right > left)) continue;
      occupied.push({ left, right, y });
      ctx.fillStyle = active ? "#ffffff" : "#c2cee6";
      ctx.fillText(label, left, y + 4);
    }
  }

  function pointerDown(event) {
    canvas.focus({ preventScroll: true });
    drag = { startX: event.clientX, startY: event.clientY, yaw, pitch };
    canvas.setPointerCapture(event.pointerId);
  }
  function pointerMove(event) {
    if (!drag) return;
    yaw = drag.yaw + (event.clientX - drag.startX) * .009;
    pitch = drag.pitch + (event.clientY - drag.startY) * .009;
    draw();
  }
  function pointerUp(event) {
    if (drag && Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) < 5) {
      const rect = canvas.getBoundingClientRect();
      const dot = [...dots].reverse().find(item =>
        Math.hypot(item.x - event.clientX + rect.left, item.y - event.clientY + rect.top) < item.radius + 6
      );
      if (dot) onSelect(dot.point.id);
    }
    drag = undefined;
  }
  function wheel(event) {
    if (document.activeElement !== canvas) return;
    event.preventDefault();
    zoomBy(Math.exp(-event.deltaY * .0015));
  }
  function zoomBy(factor) {
    zoom = Math.min(3, Math.max(.45, zoom * factor));
    draw();
  }
  function keyboard(event) {
    if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "+", "-", "0"].includes(event.key)) return;
    event.preventDefault();
    if (event.key === "ArrowLeft") yaw -= .14;
    if (event.key === "ArrowRight") yaw += .14;
    if (event.key === "ArrowUp") pitch -= .14;
    if (event.key === "ArrowDown") pitch += .14;
    if (event.key === "+") zoom = Math.min(3, zoom * 1.15);
    if (event.key === "-") zoom = Math.max(.45, zoom / 1.15);
    if (event.key === "0") { yaw = -.3; pitch = .18; zoom = 1; }
    draw();
  }
  const events = { pointerdown: pointerDown, pointermove: pointerMove, pointerup: pointerUp, pointercancel: () => { drag = undefined; }, wheel, keydown: keyboard };
  Object.entries(events).forEach(([name, handler]) => canvas.addEventListener(name, handler));
  const resize = new ResizeObserver(draw);
  resize.observe(canvas);
  return {
    setGraph(nodes, links) { scene = layout(nodes, links); draw(); },
    focus(id, ids, links) {
      selected = id;
      highlighted = new Set(ids);
      traced = new Set(links.map(link => relationKey(link.source, link.relation, link.target)));
      draw();
    },
    zoomBy,
    reset() { yaw = -.3; pitch = .18; zoom = 1; draw(); },
    destroy() {
      resize.disconnect();
      Object.entries(events).forEach(([name, handler]) => canvas.removeEventListener(name, handler));
    },
  };
}
