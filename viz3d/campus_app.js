(function () {
'use strict';
var $ = function (id) { return document.getElementById(id); };
function showFatal(m) { $('fatal-msg').textContent = m; $('fatal').style.display = 'flex'; }
if (typeof THREE === 'undefined') { showFatal('3D 引擎没有加载成功。'); return; }
var DATA;
try { DATA = JSON.parse($('simdata').textContent); } catch (err) { showFatal('仿真数据读取失败:' + err.message); return; }
var BOOT_KEY = Object.keys(DATA)[0];

var STATES = ['空闲', '行走中', '抓取中', '放置中', '等待货梯', '乘梯中', '充电中', '抛锚'];
var STATE_HEX = [0x9e9e9e, 0xffa726, 0xffee58, 0x26c6da, 0xb15cd6, 0x7e57c2, 0x43d17a, 0xff3b30];
var STATE_CSS = ['#9e9e9e', '#ffa726', '#ffee58', '#26c6da', '#b15cd6', '#7e57c2', '#43d17a', '#ff3b30'];
var GRID1 = DATA[BOOT_KEY].grids[Object.keys(DATA[BOOT_KEY].grids)[0]];
var ROWS = GRID1.length, COLS = GRID1[0].length, CX = (COLS - 1) / 2, CZ = (ROWS - 1) / 2;
var FNAME_DEFAULT = { 1: '1F 原材料仓', 2: '2F 半成品仓', 3: '3F 成品仓' };
function fname(fid) { return (DATA[BOOT_KEY].floor_names && DATA[BOOT_KEY].floor_names[fid]) || FNAME_DEFAULT[fid] || (fid + 'F'); }
var NF = Object.keys(DATA[BOOT_KEY].grids).length;
var TICK_RATE = 6;
var S = { key: 'stranded', T: 0, playing: true, speed: 2, follow: -1, view: 0, fh: 4.6, xray: true, loop: true, onlyKey: false, lastK: -1, cam: 0, walls: true, shadow: true, camReset: false };
function sc() { return DATA[S.key]; }
function clamp(v, a, b) { return v < a ? a : (v > b ? b : v); }

/* ---------- renderer / scene / camera ---------- */
var host = $('view');
var renderer;
try { renderer = new THREE.WebGLRenderer({ antialias: true }); }
catch (err) { showFatal('这个浏览器无法启动 WebGL,3D 场景不能显示。可以换 Chrome / Edge 再试。'); return; }
renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
renderer.outputEncoding = THREE.sRGBEncoding;
renderer.shadowMap.enabled = true; renderer.shadowMap.type = THREE.PCFSoftShadowMap;
host.appendChild(renderer.domElement);
var cv = renderer.domElement;
var scene = new THREE.Scene();
(function () {
  var gc = document.createElement('canvas'); gc.width = 2; gc.height = 256;
  var gx = gc.getContext('2d'), gr = gx.createLinearGradient(0, 0, 0, 256);
  gr.addColorStop(0, '#1b2d52'); gr.addColorStop(0.55, '#101a30'); gr.addColorStop(1, '#0a0f1a');
  gx.fillStyle = gr; gx.fillRect(0, 0, 2, 256);
  var gt = new THREE.CanvasTexture(gc); gt.encoding = THREE.sRGBEncoding; scene.background = gt;
})();
scene.fog = new THREE.Fog(0x0d1320, 80, 190);
var cam = new THREE.PerspectiveCamera(45, 1, 0.1, 500);
scene.add(new THREE.HemisphereLight(0xdfe9ff, 0x1a2233, 0.8));
var sun = new THREE.DirectionalLight(0xffffff, 1.0); sun.position.set(-18, 40, 22); sun.target.position.set(0, 5, 0);
scene.add(sun); scene.add(sun.target);
sun.castShadow = true; sun.shadow.mapSize.set(2048, 2048);
var shc = sun.shadow.camera; shc.left = -22; shc.right = 22; shc.top = 22; shc.bottom = -22; shc.near = 5; shc.far = 120;
sun.shadow.bias = -0.0004; sun.shadow.normalBias = 0.03;
var fillL = new THREE.DirectionalLight(0x88aaff, 0.28); fillL.position.set(25, 10, -20); scene.add(fillL);

function M(color, o) {
  o = o || {};
  return new THREE.MeshStandardMaterial({ color: color, roughness: o.roughness === undefined ? 0.65 : o.roughness,
    metalness: o.metalness === undefined ? 0.1 : o.metalness, transparent: !!o.transparent,
    opacity: o.opacity === undefined ? 1 : o.opacity, emissive: o.emissive || 0x000000,
    emissiveIntensity: o.emissiveIntensity === undefined ? 1 : o.emissiveIntensity });
}
var UNIT = new THREE.BoxGeometry(1, 1, 1);
var ground = new THREE.Mesh(new THREE.PlaneGeometry(400, 400), M(0x0f1626, { roughness: 1 }));
ground.rotation.x = -Math.PI / 2; ground.position.y = -0.45; ground.receiveShadow = true; scene.add(ground);
var gridH = new THREE.GridHelper(200, 100, 0x22304f, 0x172138); gridH.position.y = -0.44; scene.add(gridH);
var slabMat = M(0x33425f, { transparent: true, opacity: 0.4, roughness: 0.95 });
slabMat.depthWrite = false;
var wallMatG = new THREE.MeshStandardMaterial({ color: 0x9cc8ff, transparent: true, opacity: 0.1, roughness: 0.2, metalness: 0.1, depthWrite: false, side: THREE.DoubleSide });
var wallColM = M(0x56667f, { metalness: 0.6, roughness: 0.4 });
var stripMat = M(0xfff1c9, { emissive: 0xfff1c9, emissiveIntensity: 1.3 });
var floorMats = {};
function floorMatFor(grid) {
  var key = grid.join('|');
  if (floorMats[key]) return floorMats[key];
  var P = 64, cvs = document.createElement('canvas'); cvs.width = COLS * P; cvs.height = ROWS * P;
  var x = cvs.getContext('2d'), r, cc, i;
  var BASE = { '#': '#2f3648', X: '#1c2232', I: '#1f4f9e', O: '#9e2f2f', L: '#6a2f92', Q: '#7d5c99', C: '#2a7544' };
  for (r = 0; r < ROWS; r++) {
    for (cc = 0; cc < COLS; cc++) {
      var ch = grid[r].charAt(cc), px = cc * P, py = r * P;
      x.fillStyle = BASE[ch] || '#465068'; x.fillRect(px, py, P, P);
      if (ch === '.' && ((r + cc) & 1)) { x.fillStyle = 'rgba(255,255,255,0.03)'; x.fillRect(px, py, P, P); }
      x.strokeStyle = 'rgba(0,0,0,0.3)'; x.lineWidth = 2; x.strokeRect(px + 1, py + 1, P - 2, P - 2);
      if (ch === '#') { x.strokeStyle = 'rgba(222,178,40,0.75)'; x.lineWidth = 4; x.strokeRect(px + 6, py + 6, P - 12, P - 12); }
    }
    if (grid[r].indexOf('#') < 0 && grid[r].indexOf('X') < 0) {
      x.setLineDash([22, 16]); x.strokeStyle = 'rgba(235,195,55,0.6)'; x.lineWidth = 4;
      x.beginPath(); x.moveTo(0, r * P + P / 2); x.lineTo(COLS * P, r * P + P / 2); x.stroke(); x.setLineDash([]);
    }
  }
  for (i = 0; i < 2600; i++) { x.fillStyle = 'rgba(255,255,255,0.035)'; x.fillRect(Math.random() * cvs.width, Math.random() * cvs.height, 3, 3); }
  var tex = new THREE.CanvasTexture(cvs); tex.encoding = THREE.sRGBEncoding; tex.anisotropy = 4;
  var mat = new THREE.MeshStandardMaterial({ map: tex, roughness: 0.82, metalness: 0.05, transparent: true, opacity: 0.62, depthWrite: false });
  floorMats[key] = mat; return mat;
}
var lineMat = new THREE.LineBasicMaterial({ color: 0x5b6d92, transparent: true, opacity: 0.35 });
var postMat = M(0x8fa3c7, { metalness: 0.5, roughness: 0.4 });
var boardMat = M(0xc79a55, { roughness: 0.7 });
var wallMat = M(0x1b2233, { roughness: 0.9 });
var PADCOL = { I: 0x2f80ff, O: 0xff5252, L: 0xa24bd1, Q: 0xcda3e8, C: 0x35b85a };

function textSprite(text, color, w, h, fs) {
  var c = document.createElement('canvas'); c.width = w; c.height = h;
  var x = c.getContext('2d');
  x.font = 'bold ' + fs + 'px "Microsoft YaHei","PingFang SC",sans-serif';
  x.fillStyle = color; x.textAlign = 'center'; x.textBaseline = 'middle';
  x.fillText(text, w / 2, h / 2);
  var tex = new THREE.CanvasTexture(c);
  var sp = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, transparent: true, depthTest: false }));
  sp.scale.set(w / 100, h / 100, 1);
  sp.renderOrder = 10;
  return sp;
}
function hash(a, b, c, d) {
  var h = (Math.imul(a + 1, 73856093) ^ Math.imul(b + 7, 19349663) ^ Math.imul(c + 13, 83492791) ^ Math.imul(d + 3, 2654435761)) >>> 0;
  h = Math.imul(h ^ (h >>> 13), 1274126177) >>> 0;
  return ((h ^ (h >>> 16)) >>> 0) % 10000 / 10000;
}
var dummy = new THREE.Object3D();
function inst(list, mat, colors) {
  var m = new THREE.InstancedMesh(UNIT, mat, list.length);
  for (var i = 0; i < list.length; i++) {
    var e = list[i];
    dummy.position.set(e[0], e[1], e[2]); dummy.scale.set(e[3], e[4], e[5]); dummy.rotation.set(0, 0, 0);
    dummy.updateMatrix(); m.setMatrixAt(i, dummy.matrix);
    if (colors) m.setColorAt(i, colors[i]);
  }
  m.instanceMatrix.needsUpdate = true;
  if (colors && m.instanceColor) m.instanceColor.needsUpdate = true;
  return m;
}

/* ---------- 楼层 ---------- */
var floorGroups = {}, floorWalls = {}, ceilGs = {};
var slabMeshes = [];
function buildFloor(fid, grid) {
  var g = new THREE.Group();
  var slab = new THREE.Mesh(UNIT, slabMat);
  slab.scale.set(COLS + 1, 0.3, ROWS + 1); slab.position.y = -0.15; g.add(slab); slabMeshes.push(slab);
  var fp = new THREE.Mesh(new THREE.PlaneGeometry(COLS, ROWS), floorMatFor(grid)); fp.rotation.x = -Math.PI / 2; fp.position.y = 0.006; g.add(fp);
  var pts = [], c, r;
  for (c = 0; c <= COLS; c++) pts.push(c - 0.5 - CX, 0.01, -0.5 - CZ, c - 0.5 - CX, 0.01, ROWS - 0.5 - CZ);
  for (r = 0; r <= ROWS; r++) pts.push(-0.5 - CX, 0.01, r - 0.5 - CZ, COLS - 0.5 - CX, 0.01, r - 0.5 - CZ);
  var lg = new THREE.BufferGeometry(); lg.setAttribute('position', new THREE.Float32BufferAttribute(pts, 3));
  g.add(new THREE.LineSegments(lg, lineMat));

  var posts = [], boards = [], cartons = [], cartonCols = [], pads = [], walls = [], chargers = [];
  for (r = 0; r < ROWS; r++) {
    for (c = 0; c < COLS; c++) {
      var ch = grid[r].charAt(c), x = c - CX, z = r - CZ;
      if (ch === '#') {
        var sx, sz, lv, k;
        for (sx = -1; sx <= 1; sx += 2) for (sz = -1; sz <= 1; sz += 2) posts.push([x + sx * 0.44, 0.9, z + sz * 0.44, 0.07, 1.8, 0.07]);
        var ys = [0.05, 0.62, 1.2, 1.78];
        for (lv = 0; lv < 4; lv++) boards.push([x, ys[lv], z, 0.96, 0.05, 0.96]);
        for (lv = 0; lv < 3; lv++) {
          for (k = 0; k < 2; k++) {
            if (hash(r, c, fid * 10 + lv, k) < 0.62) {
              var s = 0.22 + 0.14 * hash(r, c, fid + lv, k + 5);
              cartons.push([x + (k ? 0.2 : -0.2) + (hash(r, c, lv, k + 9) - 0.5) * 0.12,
                ys[lv] + 0.025 + s / 2, z + (hash(r, c, lv + 4, k + 2) - 0.5) * 0.5, s, s * 0.85, s]);
              cartonCols.push(new THREE.Color().setHSL(0.08 + 0.03 * hash(r, c, lv, k + 21), 0.45, 0.42 + 0.14 * hash(r, c, lv + 8, k)));
            }
          }
        }
      } else if (ch === 'I' || ch === 'O' || ch === 'L' || ch === 'Q' || ch === 'C') {
        pads.push([x, 0.03, z, 0.94, 0.06, 0.94, ch]);
      } else if (ch === 'X') {
        walls.push([x, 0.45, z, 1, 0.9, 1]);
      }
    }
  }
  g.add(inst(posts, postMat));
  g.add(inst(boards, boardMat));
  if (cartons.length) g.add(inst(cartons, M(0xffffff, { roughness: 0.8 }), cartonCols));
  g.add(inst(walls, wallMat));
  pads.forEach(function (p) {
    var m = new THREE.Mesh(UNIT, M(PADCOL[p[6]], { emissive: PADCOL[p[6]], emissiveIntensity: 0.55, roughness: 0.5 }));
    m.scale.set(p[3], p[4], p[5]); m.position.set(p[0], p[1], p[2]); g.add(m);
    if (p[6] === 'C') {
      var post = new THREE.Mesh(UNIT, M(0x2c3a52)); post.scale.set(0.14, 0.55, 0.14); post.position.set(p[0], 0.33, p[2] + 0.34); g.add(post);
      var lamp = new THREE.Mesh(UNIT, M(0x66ff99, { emissive: 0x66ff99, emissiveIntensity: 1.2 })); lamp.scale.set(0.1, 0.1, 0.1); lamp.position.set(p[0], 0.66, p[2] + 0.34); g.add(lamp);
    }
    var label = { I: '入库', O: '出库', L: '货梯' }[p[6]];
    if (label) {
      var sp = textSprite(label, '#ffffff', 160, 70, 40); sp.position.set(p[0], 1.1, p[2]); g.add(sp);
    }
  });
  var firstC = pads.filter(function (p) { return p[6] === 'C'; })[0];
  if (firstC) { var cs = textSprite('充电位', '#7dffb0', 200, 70, 38); cs.position.set(firstC[0] + 1.5, 1.2, firstC[2]); g.add(cs); }
  var fl = textSprite(fname(fid), '#ffd479', 360, 90, 52); fl.position.set(-CX - 3.4, 0.9, -CZ - 0.5); g.add(fl);
  var land = new THREE.Mesh(UNIT, M(0x46526e)); land.scale.set(4.6, 0.2, 2.4); land.position.set(0.5, -0.1, CZ + 1.9 + 0.4); g.add(land);
  g.traverse(function (o) { if (o.isMesh) { o.castShadow = (o !== slab && o !== fp); o.receiveShadow = true; } });
  var wg = new THREE.Group(), xa = -CX - 0.5, xb = CX + 0.5, za = -CZ - 0.5, zb = CZ + 0.5;
  function wseg(x0, x1, z0, z1) {
    var m = new THREE.Mesh(UNIT, wallMatG);
    m.scale.set(Math.max(Math.abs(x1 - x0), 0.06), 1, Math.max(Math.abs(z1 - z0), 0.06)); m.position.set((x0 + x1) / 2, 0.5, (z0 + z1) / 2); wg.add(m);
  }
  function wcol(x, z) { var m = new THREE.Mesh(UNIT, wallColM); m.scale.set(0.18, 1, 0.18); m.position.set(x, 0.5, z); wg.add(m); }
  wseg(xa, xb, za, za); wseg(xa, xa, za, zb); wseg(xb, xb, za, zb); wseg(xa, -2, zb, zb); wseg(3, xb, zb, zb);
  [xa, -4, 0, 4, xb].forEach(function (x) { wcol(x, za); });
  [xa, -4, -2, 3, xb].forEach(function (x) { wcol(x, zb); });
  [-3, 0, 3].forEach(function (z) { wcol(xa, z); wcol(xb, z); });
  g.add(wg); floorWalls[fid] = wg;
  var cg = new THREE.Group(), rr;
  for (rr = 0; rr < ROWS; rr++) {
    if (grid[rr].indexOf('#') < 0 && grid[rr].indexOf('X') < 0) {
      var strip = new THREE.Mesh(UNIT, stripMat); strip.scale.set(COLS - 3, 0.04, 0.16); strip.position.set(0, -0.1, rr - CZ); cg.add(strip);
    }
  }
  if (fid === NF) { var rf = new THREE.Mesh(UNIT, wallMatG); rf.scale.set(COLS + 1, 0.05, ROWS + 1); cg.add(rf); }
  g.add(cg); ceilGs[fid] = cg;
  floorGroups[fid] = g; scene.add(g);
}
for (var fi = 1; fi <= NF; fi++) buildFloor(fi, DATA[BOOT_KEY].grids[fi]);

/* ---------- 货梯井 ---------- */
var NL = DATA[BOOT_KEY].lifts[0].length / 4;
var ZL = CZ + 1.9 + 1.0 + 0.3;
function liftX(i) { return 0.5 + (i - (NL - 1) / 2) * 2.3; }
var lifts = [], shaftPosts = [], doorFrames = [];
(function () {
  var edgesGeo = new THREE.EdgesGeometry(new THREE.BoxGeometry(1.2, 2.3, 1.2));
  for (var i = 0; i < NL; i++) {
    var car = new THREE.Group();
    var body = new THREE.Mesh(new THREE.BoxGeometry(1.2, 2.3, 1.2), M(0x58d6ff, { transparent: true, opacity: 0.22, roughness: 0.2 }));
    body.position.y = 1.15; car.add(body);
    var edges = new THREE.LineSegments(edgesGeo, new THREE.LineBasicMaterial({ color: 0x8fe8ff })); edges.position.y = 1.15; car.add(edges);
    var fl = new THREE.Mesh(UNIT, M(0x9fb2d6)); fl.scale.set(1.2, 0.08, 1.2); fl.position.y = 0.04; car.add(fl);
    car.position.set(liftX(i), 0, ZL); scene.add(car);
    var lbl = textSprite(String.fromCharCode(65 + i), '#bfefff', 80, 70, 44); lbl.position.set(liftX(i), 0, ZL + 0.9); scene.add(lbl);
    lifts.push({ car: car, label: lbl, edges: edges, mv: false });
    for (var dfid = 1; dfid <= NF; dfid++) {
      var fg = new THREE.Group(); fg.position.set(liftX(i), 0, ZL - 0.7);
      var fm = M(0x7d8fb0, { metalness: 0.6, roughness: 0.4 });
      [-0.68, 0.68].forEach(function (dx) { var pp = new THREE.Mesh(UNIT, fm); pp.scale.set(0.08, 2.45, 0.1); pp.position.set(dx, 1.22, 0); fg.add(pp); });
      var hd = new THREE.Mesh(UNIT, fm); hd.scale.set(1.44, 0.1, 0.1); hd.position.set(0, 2.45, 0); fg.add(hd);
      var lm = M(0x331111, { emissive: 0x331111, emissiveIntensity: 1 });
      var lp = new THREE.Mesh(UNIT, lm); lp.scale.set(0.3, 0.07, 0.07); lp.position.set(0, 2.58, 0); fg.add(lp);
      var dpm = new THREE.MeshStandardMaterial({ color: 0x8fa3c7, metalness: 0.6, roughness: 0.35, transparent: true, opacity: 0.6 });
      var dpl = new THREE.Mesh(UNIT, dpm); dpl.scale.set(0.62, 2.4, 0.05); dpl.position.set(-0.33, 1.2, 0.02); fg.add(dpl);
      var dpr = new THREE.Mesh(UNIT, dpm); dpr.scale.set(0.62, 2.4, 0.05); dpr.position.set(0.33, 1.2, 0.02); fg.add(dpr);
      scene.add(fg); doorFrames.push({ grp: fg, fid: dfid, li: i, mat: lm, on: false, dl: dpl, dr: dpr, open: 0 });
    }
    for (var sx = -1; sx <= 1; sx += 2) for (var sz = -1; sz <= 1; sz += 2) {
      var p = new THREE.Mesh(UNIT, postMat); p.scale.set(0.08, 1, 0.08); p.position.set(liftX(i) + sx * 0.64, 0, ZL + sz * 0.64);
      scene.add(p); shaftPosts.push(p);
    }
  }
})();

/* ---------- 机器人 ---------- */
var robots = [], robotRoots = [];
function buildRobot(idx) {
  var root = new THREE.Group(), body = new THREE.Group(); root.add(body);
  var white = M(0xeef1f6, { roughness: 0.4, metalness: 0.3 });
  var accent = M(0xff8a3d, { roughness: 0.5, metalness: 0.2 });
  var dark = M(0x262b36, { roughness: 0.55, metalness: 0.35 });
  var light = M(0x9e9e9e, { emissive: 0x9e9e9e, emissiveIntensity: 1.0 });
  var visor = M(0x0b1a2a, { emissive: 0x38d6ff, emissiveIntensity: 1.1, roughness: 0.2 });
  var batMat = M(0x46c47d, { emissive: 0x46c47d, emissiveIntensity: 0.9 });
  function box(w, h, d, mat, x, y, z, parent) { var m = new THREE.Mesh(UNIT, mat); m.scale.set(w, h, d); m.position.set(x, y, z); (parent || body).add(m); return m; }
  function ball(r, mat, x, y, z, parent, sx, sy, sz) {
    var m = new THREE.Mesh(new THREE.SphereGeometry(r, 14, 10), mat); m.position.set(x, y, z);
    if (sx) m.scale.set(sx, sy, sz); (parent || body).add(m); return m;
  }
  box(0.42, 0.36, 0.25, white, 0, 1.04, 0);
  box(0.44, 0.05, 0.27, accent, 0, 1.2, 0);
  box(0.3, 0.12, 0.2, dark, 0, 0.82, 0);
  box(0.34, 0.14, 0.22, white, 0, 0.7, 0);
  box(0.22, 0.14, 0.03, light, 0, 1.06, 0.14);
  box(0.3, 0.34, 0.1, dark, 0, 1.02, -0.18);
  var batG = new THREE.Group(); batG.position.set(0, 0.88, -0.235); body.add(batG);
  box(0.12, 1, 0.02, batMat, 0, 0.5, 0, batG); batG.scale.y = 0.28;
  box(0.08, 0.07, 0.08, dark, 0, 1.25, 0);
  ball(0.14, white, 0, 1.38, 0, body, 1, 0.95, 0.92);
  box(0.2, 0.075, 0.04, visor, 0, 1.4, 0.115);
  ball(0.035, accent, -0.14, 1.38, 0); ball(0.035, accent, 0.14, 1.38, 0);
  var legs = [], arms = [], sgn;
  for (sgn = -1; sgn <= 1; sgn += 2) {
    var hip = new THREE.Group(); hip.position.set(sgn * 0.1, 0.66, 0); body.add(hip);
    box(0.12, 0.3, 0.13, white, 0, -0.15, 0, hip);
    var knee = new THREE.Group(); knee.position.set(0, -0.3, 0); hip.add(knee);
    ball(0.06, dark, 0, 0, 0, knee);
    box(0.1, 0.3, 0.11, white, 0, -0.15, 0, knee);
    box(0.12, 0.06, 0.22, dark, 0, -0.33, 0.04, knee);
    legs.push({ h: hip, k: knee });
    var sh = new THREE.Group(); sh.position.set(sgn * 0.27, 1.17, 0); body.add(sh);
    ball(0.07, dark, 0, 0, 0, sh);
    box(0.08, 0.24, 0.09, white, 0, -0.12, 0, sh);
    var el = new THREE.Group(); el.position.set(0, -0.24, 0); sh.add(el);
    ball(0.05, dark, 0, 0, 0, el);
    box(0.07, 0.2, 0.08, white, 0, -0.1, 0, el);
    ball(0.055, accent, 0, -0.23, 0, el);
    arms.push({ s: sh, e: el });
  }
  var carton = box(0.34, 0.28, 0.34, M(0xb98a4b), 0, 1.02, 0.34);
  var beacon = new THREE.Mesh(new THREE.SphereGeometry(0.09, 10, 8), M(0xff2d2d, { emissive: 0xff2d2d, emissiveIntensity: 1.6 }));
  beacon.position.set(0.55, 0.3, -0.5); root.add(beacon);
  var ringMat = new THREE.MeshBasicMaterial({ color: 0x9e9e9e, transparent: true, opacity: 0.6, depthWrite: false, side: THREE.DoubleSide });
  var ring = new THREE.Mesh(new THREE.RingGeometry(0.3, 0.42, 28), ringMat); ring.rotation.x = -Math.PI / 2; ring.position.y = 0.025; root.add(ring);
  root.traverse(function (o) { if (o.isMesh && o !== ring) { o.castShadow = true; o.receiveShadow = false; } });
  root.scale.setScalar(1.2);
  root.userData.ri = idx;
  scene.add(root);
  return { root: root, body: body, white: white, light: light, visor: visor, batMat: batMat, batG: batG, ringMat: ringMat, legs: legs, arms: arms,
    carton: carton, beacon: beacon, yaw: 0, phase: Math.random() * 6, amp: 0, lastSt: -1, lastBat: -1, lastKey: '', pos: new THREE.Vector3(), lab: null };
}

/* ---------- 特效:烟、火花、电弧、救援光环 ---------- */
var FX = { on: true, fresh: false, prevT: 0, cursor: 0 };
var puffTex = (function () {
  var c = document.createElement('canvas'); c.width = 64; c.height = 64;
  var x = c.getContext('2d'), g = x.createRadialGradient(32, 32, 2, 32, 32, 30);
  g.addColorStop(0, 'rgba(255,255,255,1)'); g.addColorStop(0.5, 'rgba(255,255,255,0.45)'); g.addColorStop(1, 'rgba(255,255,255,0)');
  x.fillStyle = g; x.fillRect(0, 0, 64, 64);
  return new THREE.CanvasTexture(c);
})();
var parts = [], rings = [];
(function () {
  var i;
  for (i = 0; i < 280; i++) {
    var m = new THREE.SpriteMaterial({ map: puffTex, transparent: true, depthWrite: false, opacity: 0 });
    var sp = new THREE.Sprite(m); sp.visible = false; sp.renderOrder = 8; scene.add(sp);
    parts.push({ sp: sp, m: m, active: false, life: 0, max: 1, vx: 0, vy: 0, vz: 0, s0: 0.3, s1: 1, a0: 0.5, grav: 0 });
  }
  for (i = 0; i < 8; i++) {
    var rm = new THREE.MeshBasicMaterial({ color: 0x55ff99, transparent: true, opacity: 0, depthWrite: false, side: THREE.DoubleSide, blending: THREE.AdditiveBlending });
    var rg = new THREE.Mesh(new THREE.RingGeometry(0.42, 0.5, 40), rm); rg.rotation.x = -Math.PI / 2; rg.visible = false; rg.renderOrder = 8; scene.add(rg);
    rings.push({ mesh: rg, m: rm, active: false, life: 0, max: 1 });
  }
})();
function spawn(x, y, z, vx, vy, vz, life, s0, s1, a0, hex, add, grav) {
  var p = null, i, c;
  for (i = 0; i < parts.length; i++) { c = (FX.cursor + i) % parts.length; if (!parts[c].active) { p = parts[c]; FX.cursor = (c + 1) % parts.length; break; } }
  if (!p) { p = parts[FX.cursor]; FX.cursor = (FX.cursor + 1) % parts.length; }
  p.active = true; p.life = life; p.max = life; p.vx = vx; p.vy = vy; p.vz = vz; p.s0 = s0; p.s1 = s1; p.a0 = a0; p.grav = grav || 0;
  p.m.color.setHex(hex); p.m.blending = add ? THREE.AdditiveBlending : THREE.NormalBlending; p.m.opacity = 0;
  p.sp.position.set(x, y, z); p.sp.scale.set(s0, s0, 1); p.sp.visible = true;
}
function fxRing(pos, hex) {
  for (var i = 0; i < rings.length; i++) {
    var r = rings[i];
    if (!r.active) { r.active = true; r.life = 1.0; r.max = 1.0; r.m.color.setHex(hex); r.mesh.position.set(pos.x, pos.y + 0.05, pos.z); r.mesh.scale.set(1, 1, 1); r.mesh.visible = true; return; }
  }
}
function rnd() { return Math.random(); }
function fxStrand(rb) {
  var q = rb.root.position, i;
  for (i = 0; i < 14; i++) spawn(q.x + (rnd() - 0.5) * 0.4, q.y + 0.4, q.z + (rnd() - 0.5) * 0.4, (rnd() - 0.5) * 0.8, 0.6 + rnd() * 0.9, (rnd() - 0.5) * 0.8, 1.8 + rnd(), 0.3, 1.2 + rnd() * 0.6, 0.6, 0x4a4f58, false, 0);
  for (i = 0; i < 10; i++) spawn(q.x, q.y + 0.5, q.z, (rnd() - 0.5) * 4.4, 1.5 + rnd() * 2, (rnd() - 0.5) * 4.4, 0.5 + rnd() * 0.4, 0.12, 0.04, 1, 0xffb347, true, -5);
  spawn(q.x, q.y + 0.9, q.z, 0, 0, 0, 0.35, 0.6, 3.2, 0.9, 0xff8844, true, 0);
  fxRing(q, 0xff5544);
}
function fxRescue(rb) {
  var q = rb.root.position, i;
  fxRing(q, 0x55ff99);
  for (i = 0; i < 18; i++) spawn(q.x + (rnd() - 0.5) * 0.3, q.y + 0.2, q.z + (rnd() - 0.5) * 0.3, (rnd() - 0.5) * 1.2, 2 + rnd() * 2, (rnd() - 0.5) * 1.2, 1.1, 0.16, 0.05, 0.9, 0x66ff99, true, -1.5);
  spawn(q.x, q.y + 1.0, q.z, 0, 0.5, 0, 0.5, 0.8, 2.8, 0.7, 0x88ffbb, true, 0);
}
function ensureArc(rb) {
  if (rb.arc) return rb.arc;
  var g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(8 * 3), 3));
  var ln = new THREE.Line(g, new THREE.LineBasicMaterial({ color: 0x9ff3ff, transparent: true, opacity: 0.95, depthWrite: false }));
  ln.frustumCulled = false; ln.renderOrder = 9; ln.visible = false; scene.add(ln); rb.arc = ln; rb.arcT = 0;
  return ln;
}
function clearFX() {
  var i;
  for (i = 0; i < parts.length; i++) { parts[i].active = false; parts[i].sp.visible = false; }
  for (i = 0; i < rings.length; i++) { rings[i].active = false; rings[i].mesh.visible = false; }
  for (i = 0; i < robots.length; i++) if (robots[i].arc) robots[i].arc.visible = false;
}
function updateFX(dt) {
  var i, p, q, rb, j;
  for (i = 0; i < parts.length; i++) {
    p = parts[i]; if (!p.active) continue;
    p.life -= dt;
    if (p.life <= 0) { p.active = false; p.sp.visible = false; continue; }
    var u = 1 - p.life / p.max;
    p.vy += p.grav * dt;
    p.sp.position.x += p.vx * dt; p.sp.position.y += p.vy * dt; p.sp.position.z += p.vz * dt;
    var sz = p.s0 + (p.s1 - p.s0) * u; p.sp.scale.set(sz, sz, 1);
    p.m.opacity = p.a0 * (1 - u) * Math.min(1, u * 8);
  }
  for (i = 0; i < rings.length; i++) {
    var r = rings[i]; if (!r.active) continue;
    r.life -= dt;
    if (r.life <= 0) { r.active = false; r.mesh.visible = false; continue; }
    var ur = 1 - r.life / r.max; r.mesh.scale.set(1 + ur * 4.5, 1 + ur * 4.5, 1); r.m.opacity = 0.85 * (1 - ur);
  }
  for (i = 0; i < robots.length; i++) {
    rb = robots[i];
    var vis = FX.on && rb.root.visible, st = rb.lastSt; q = rb.root.position;
    if (vis && st === 7) {
      rb.fxAcc = (rb.fxAcc || 0) + dt * 9;
      while (rb.fxAcc >= 1) {
        rb.fxAcc -= 1;
        spawn(q.x + (rnd() - 0.5) * 0.3, q.y + 0.55, q.z + (rnd() - 0.5) * 0.3, (rnd() - 0.5) * 0.25 + 0.12, 0.55 + rnd() * 0.5, (rnd() - 0.5) * 0.25, 2.4, 0.25, 1.15, 0.5, 0x5a5f69, false, 0.05);
      }
      if (rnd() < dt * 1.6) spawn(q.x + (rnd() - 0.5) * 0.3, q.y + 0.45, q.z + (rnd() - 0.5) * 0.3, (rnd() - 0.5) * 1.6, 1.2 + rnd(), (rnd() - 0.5) * 1.6, 0.45, 0.1, 0.03, 1, 0xffb347, true, -4);
    } else if (vis && st === 6) {
      rb.fxAcc = (rb.fxAcc || 0) + dt * 6;
      while (rb.fxAcc >= 1) {
        rb.fxAcc -= 1;
        spawn(q.x + (rnd() - 0.5) * 0.4, q.y + 0.9 + rnd() * 0.8, q.z + (rnd() - 0.5) * 0.4, (rnd() - 0.5) * 0.5, 0.5 + rnd() * 0.5, (rnd() - 0.5) * 0.5, 0.5, 0.09, 0.03, 0.9, 0x8ff0ff, true, 0);
      }
    }
    if (vis && st === 6) {
      var ln = ensureArc(rb);
      rb.arcT -= dt;
      if (rb.arcT <= 0) {
        rb.arcT = 0.04 + rnd() * 0.05;
        var arr = ln.geometry.attributes.position.array, ax = q.x, ay = q.y + 0.66, az = q.z + 0.34, bx = q.x, by = q.y + 1.25, bz = q.z + 0.1;
        for (j = 0; j < 8; j++) {
          var tt = j / 7, jt = (j === 0 || j === 7) ? 0 : 0.09;
          arr[j * 3] = ax + (bx - ax) * tt + (rnd() - 0.5) * jt * 2;
          arr[j * 3 + 1] = ay + (by - ay) * tt + (rnd() - 0.5) * jt;
          arr[j * 3 + 2] = az + (bz - az) * tt + (rnd() - 0.5) * jt * 2;
        }
        ln.geometry.attributes.position.needsUpdate = true;
        ln.visible = rnd() > 0.3;
      }
    } else if (rb.arc && rb.arc.visible) rb.arc.visible = false;
  }
}

/* ---------- 取数 ---------- */
function carY(li, k) {
  var s = sc(), b = s.lifts[k], o = li * 4, cur = b[o], tgt = b[o + 1], tm = b[o + 2];
  if (tgt > 0) { var p = clamp((s.travel - tm) / s.travel, 0, 1); return ((cur - 1) + (tgt - cur) * p) * S.fh; }
  return (cur - 1) * S.fh;
}
function robotTarget(k, i, out) {
  var s = sc(), fr = s.frames[k], o = i * 6, f = fr[o], r = fr[o + 1], c = fr[o + 2], st = fr[o + 3];
  if (st === 5) {
    var L = s.lifts[k];
    for (var li = 0; li < NL; li++) {
      if ((L[li * 4 + 3] >> i) & 1) { out.set(liftX(li), carY(li, k) + 0.06, ZL); return out; }
    }
  }
  out.set(c - CX, (f - 1) * S.fh, r - CZ);
  return out;
}

/* ---------- 每帧更新 ---------- */
var tmpA = new THREE.Vector3(), tmpB = new THREE.Vector3();
function updateScene(T, dt, clock) {
  var s = sc(), n = s.n, k = clamp(Math.floor(T), 0, n - 1), k2 = Math.min(k + 1, n - 1), f = k2 === k ? 0 : T - k, i, li;
  for (li = 0; li < NL; li++) lifts[li].car.position.y = carY(li, k) * (1 - f) + carY(li, k2) * f;
  for (li = 0; li < NL; li++) {
    var mvNow = s.lifts[k][li * 4 + 1] > 0;
    if (mvNow !== lifts[li].mv) { lifts[li].mv = mvNow; lifts[li].edges.material.color.setHex(mvNow ? 0xffc857 : 0x8fe8ff); }
  }
  doorFrames.forEach(function (d) {
    var near = Math.abs(lifts[d.li].car.position.y - (d.fid - 1) * S.fh) < 0.25;
    if (near !== d.on) { d.on = near; d.mat.color.setHex(near ? 0x44ff88 : 0x331111); d.mat.emissive.setHex(near ? 0x44ff88 : 0x331111); }
    d.open += ((near ? 1 : 0) - d.open) * Math.min(1, dt * 5);
    d.dl.position.x = -0.33 - 0.6 * d.open; d.dr.position.x = 0.33 + 0.6 * d.open;
  });
  for (i = 0; i < robots.length; i++) {
    var rb = robots[i], fr = s.frames[k], fr2 = s.frames[k2], o = i * 6;
    var st = fr[o + 3], st2 = fr2[o + 3], flags = fr[o + 4], floorNow = fr[o];
    robotTarget(k, i, tmpA); robotTarget(k2, i, tmpB);
    var dx = tmpB.x - tmpA.x, dz = tmpB.z - tmpA.z, dxz = Math.sqrt(dx * dx + dz * dz), dy = Math.abs(tmpB.y - tmpA.y);
    var jump = dxz > 2.6 && st !== 5 && st2 !== 5;
    if (jump) rb.pos.copy(f < 0.5 ? tmpA : tmpB); else rb.pos.lerpVectors(tmpA, tmpB, f);
    rb.root.position.copy(rb.pos);
    var moving = !jump && dxz > 0.02 && dy < 0.5 && st2 === 1 && S.playing;
    if (!jump && dxz > 0.05) {
      var want = Math.atan2(dx, dz), d = want - rb.yaw;
      while (d > Math.PI) d -= 2 * Math.PI; while (d < -Math.PI) d += 2 * Math.PI;
      rb.yaw += d * Math.min(1, dt * 10);
    }
    rb.root.rotation.y = rb.yaw;
    rb.amp += ((moving ? 1 : 0) - rb.amp) * Math.min(1, dt * 12);
    rb.phase += dt * 9 * Math.min(S.speed, 3) * rb.amp;
    var sw = Math.sin(rb.phase) * 0.65 * rb.amp, cw = Math.cos(rb.phase) * rb.amp;
    var down = st === 7, work = (st === 2 || st === 3) && !down, hold = !!(flags & 1) && !down;
    var a0 = rb.arms[0], a1 = rb.arms[1];
    rb.legs[0].h.rotation.x = sw; rb.legs[1].h.rotation.x = -sw;
    rb.legs[0].k.rotation.x = Math.max(0, -cw) * 0.95; rb.legs[1].k.rotation.x = Math.max(0, cw) * 0.95;
    if (down) {
      a0.s.rotation.x = 0.35; a1.s.rotation.x = 0.35; a0.e.rotation.x = -0.1; a1.e.rotation.x = -0.1; a0.s.rotation.z = 0.12; a1.s.rotation.z = -0.12;
    } else if (work) {
      var wv = -2.2 + 0.28 * Math.sin(clock * 6);
      a0.s.rotation.x = wv; a1.s.rotation.x = wv; a0.e.rotation.x = -0.25; a1.e.rotation.x = -0.25; a0.s.rotation.z = 0.08; a1.s.rotation.z = -0.08;
    } else if (hold) {
      a0.s.rotation.x = -1.15; a1.s.rotation.x = -1.15; a0.e.rotation.x = -0.5; a1.e.rotation.x = -0.5; a0.s.rotation.z = 0.15; a1.s.rotation.z = -0.15;
    } else {
      a0.s.rotation.x = -sw * 1.1; a1.s.rotation.x = sw * 1.1;
      a0.e.rotation.x = -0.25 - Math.max(0, -cw) * 0.3; a1.e.rotation.x = -0.25 - Math.max(0, cw) * 0.3; a0.s.rotation.z = 0.04; a1.s.rotation.z = -0.04;
    }
    rb.carton.visible = hold;
    if (work) rb.carton.position.set(0, 1.85, 0.4); else rb.carton.position.set(0, 1.02, 0.34);
    rb.body.rotation.x = down ? -1.45 : 0;
    rb.body.position.y = down ? 0.13 : Math.abs(Math.sin(rb.phase)) * 0.03 * rb.amp;
    rb.beacon.visible = down && (Math.floor(clock * 3) % 2 === 0);
    if (rb.lastSt !== st) {
      if (FX.on && FX.fresh && rb.lastSt >= 0) { if (st === 7) fxStrand(rb); else if (rb.lastSt === 7) fxRescue(rb); }
      rb.lastSt = st;
      rb.light.color.setHex(STATE_HEX[st]); rb.light.emissive.setHex(STATE_HEX[st]); rb.ringMat.color.setHex(STATE_HEX[st]);
      rb.white.color.setHex(down ? 0x8a3a3a : 0xeef1f6); rb.visor.emissiveIntensity = down ? 0.05 : 1.1;
    }
    rb.light.emissiveIntensity = st === 6 ? 0.7 + 0.5 * Math.sin(clock * 5) : 1.0;
    rb.ringMat.opacity = down ? 0.45 + 0.4 * Math.abs(Math.sin(clock * 5)) : (st === 6 ? 0.5 + 0.3 * Math.sin(clock * 4) : (st === 0 ? 0.35 : 0.7));
    var bat = fr[o + 5];
    if (bat !== rb.lastBat) {
      rb.lastBat = bat; rb.batG.scale.y = Math.max(0.02, bat / 100) * 0.28;
      var bc = bat > 50 ? 0x46c47d : (bat > 25 ? 0xf0b33a : 0xff4d3f); rb.batMat.color.setHex(bc); rb.batMat.emissive.setHex(bc);
    }
    rb.root.visible = (S.view === 0 || floorNow === S.view) && !(S.cam === 2 && i === S.follow);
  }
}

/* ---------- 相机 ---------- */
var orb = { theta: 0.85, phi: 1.0, r: 36, target: new THREE.Vector3(0, 4.6, 0) };
var tgtGoal = new THREE.Vector3(0, 4.6, 0);
function applyCam() {
  var sp = Math.sin(orb.phi);
  cam.position.set(orb.target.x + orb.r * sp * Math.sin(orb.theta), orb.target.y + orb.r * Math.cos(orb.phi), orb.target.z + orb.r * sp * Math.cos(orb.theta));
  cam.lookAt(orb.target);
}
function resize() {
  var w = host.clientWidth || window.innerWidth || 800, h = host.clientHeight || window.innerHeight || 600;
  renderer.setSize(w, h); cam.aspect = w / h; cam.updateProjectionMatrix();
}
function centerGoal() {
  var mid = S.view === 0 ? (NF - 1) * S.fh / 2 + 0.6 : (S.view - 1) * S.fh + 1.0;
  tgtGoal.set(0, mid, 0);
}
function pan(dx, dy) {
  var sc2 = orb.r * 0.0016;
  orb.target.x += -Math.cos(orb.theta) * dx * sc2 + (-Math.sin(orb.theta)) * dy * sc2;
  orb.target.z += Math.sin(orb.theta) * dx * sc2 + (-Math.cos(orb.theta)) * dy * sc2;
  tgtGoal.copy(orb.target); S.follow = -1; syncInfo();
}
var camLookCur = new THREE.Vector3(), camGoalPos = new THREE.Vector3(), camLook = new THREE.Vector3(), fwdV = new THREE.Vector3();
var dragging = false, btn = 0, lx = 0, ly = 0, moved = 0;
cv.addEventListener('contextmenu', function (e) { e.preventDefault(); });
cv.addEventListener('pointerdown', function (e) {
  dragging = true; btn = e.button; lx = e.clientX; ly = e.clientY; moved = 0;
  if (cv.setPointerCapture) { try { cv.setPointerCapture(e.pointerId); } catch (x) { } }
});
cv.addEventListener('pointermove', function (e) {
  if (!dragging) return;
  var dx = e.clientX - lx, dy = e.clientY - ly; lx = e.clientX; ly = e.clientY; moved += Math.abs(dx) + Math.abs(dy);
  if (S.cam !== 0) setCamMode(0);
  if (btn === 0 && !e.shiftKey) { orb.theta -= dx * 0.006; orb.phi = clamp(orb.phi - dy * 0.006, 0.12, 1.52); }
  else pan(dx, dy);
});
cv.addEventListener('pointerup', function (e) { var was = dragging; dragging = false; if (was && moved < 5 && e.button === 0) pick(e); });
cv.addEventListener('wheel', function (e) { e.preventDefault(); orb.r = clamp(orb.r * Math.exp(e.deltaY * 0.0012), 6, 110); }, { passive: false });
var ray = new THREE.Raycaster(), mouse = new THREE.Vector2();
function pick(e) {
  var rect = cv.getBoundingClientRect();
  mouse.x = ((e.clientX - rect.left) / rect.width) * 2 - 1; mouse.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
  ray.setFromCamera(mouse, cam);
  var hits = ray.intersectObjects(robotRoots.filter(function (r) { return r.visible; }), true);
  if (hits.length) {
    var o = hits[0].object;
    while (o && o.userData.ri === undefined) o = o.parent;
    if (o) { setFollow(o.userData.ri); return; }
  }
  setFollow(-1);
}

/* ---------- 界面 ---------- */
var labelsEl = $('labels'), listEl = $('rlist'), evEl = $('evlist'), infoEl = $('info');
function syncCam() {
  var bs = document.querySelectorAll('#cams button');
  for (var i = 0; i < bs.length; i++) bs[i].classList.toggle('on', +bs[i].getAttribute('data-c') === S.cam);
}
function setCamMode(m) {
  if (m > 0 && S.follow < 0) {
    var k = clamp(Math.floor(S.T), 0, sc().n - 1), pick = 0;
    for (var i = 0; i < robots.length; i++) { if (robotText(i, k).st === 1) { pick = i; break; } }
    S.follow = pick; syncInfo(); S.lastK = -1;
  }
  if (m === 0 && S.cam !== 0) {
    orb.target.copy(camLookCur); tgtGoal.copy(camLookCur);
    var dx = cam.position.x - orb.target.x, dy = cam.position.y - orb.target.y, dz = cam.position.z - orb.target.z;
    var rl = Math.sqrt(dx * dx + dy * dy + dz * dz) || 10;
    orb.theta = Math.atan2(dx, dz); orb.phi = clamp(Math.acos(clamp(dy / rl, -1, 1)), 0.12, 1.52); orb.r = clamp(rl * 3.5, 12, 40);
  }
  S.cam = m; S.camReset = true;
  var fov = m === 2 ? 72 : 45;
  if (cam.fov !== fov) { cam.fov = fov; cam.updateProjectionMatrix(); }
  syncCam();
}
function setFollow(i) {
  var was = S.follow; S.follow = i;
  if (i < 0) { if (S.cam !== 0) setCamMode(0); centerGoal(); } else if (S.cam !== 0 && i !== was) S.camReset = true;
  syncInfo(); S.lastK = -1;
}
function robotText(i, k) {
  var fr = sc().frames[k], o = i * 6;
  return { f: fr[o], st: fr[o + 3], flags: fr[o + 4], bat: fr[o + 5] };
}
function syncInfo() {
  if (S.follow < 0) { infoEl.innerHTML = '<span class="muted">点击场景里的机器人或右侧列表,可以跟随查看</span>'; return; }
  var d = robotText(S.follow, clamp(Math.floor(S.T), 0, sc().n - 1));
  infoEl.innerHTML = '<b>' + sc().ids[S.follow] + '</b> · ' + d.f + 'F · <span style="color:' + STATE_CSS[d.st] + '">' + STATES[d.st] + '</span> · 电量 ' + d.bat + '%' +
    (d.flags & 1 ? ' · 携货' : '') + (d.flags & 2 ? ' · 再平衡中' : '') + (d.flags & 4 ? ' · 前往充电' : '') +
    ' <a href="#" id="unf">取消跟随</a>';
  var u = $('unf'); if (u) u.onclick = function (e) { e.preventDefault(); setFollow(-1); };
}
function refreshTick(k) {
  var s = sc(), i, html = '', nStr = 0;
  for (i = 0; i < robots.length; i++) {
    var d = robotText(i, k);
    if (d.st === 7) nStr++;
    html += '<div class="rrow' + (i === S.follow ? ' sel' : '') + '" data-i="' + i + '"><i style="background:' + STATE_CSS[d.st] + '"></i><b>' + s.ids[i] + '</b><span>' + d.f + 'F</span><span class="st" style="color:' + STATE_CSS[d.st] + '">' + STATES[d.st] + '</span>' +
      '<em class="bat"><u style="width:' + d.bat + '%;background:' + (d.bat < 25 ? '#ff5a4d' : '#46c47d') + '"></u></em><small>' + d.bat + '%</small></div>';
  }
  listEl.innerHTML = html;
  var m = s.meta[k];
  $('h-done').textContent = m[0]; $('h-pend').textContent = m[1];
  $('h-str').textContent = nStr; $('chip-str').className = 'chip' + (nStr ? ' alert' : '');
  var lt = [];
  for (var li = 0; li < NL; li++) {
    var b = s.lifts[k], o = li * 4, cnt = 0, mask = b[o + 3];
    while (mask) { cnt += mask & 1; mask >>>= 1; }
    lt.push('货梯' + String.fromCharCode(65 + li) + ' ' + (b[o + 1] > 0 ? b[o] + 'F→' + b[o + 1] + 'F' : '停' + b[o] + 'F') + (cnt ? '·载' + cnt : ''));
  }
  $('h-lift').textContent = lt.join('   ');
  var evs = evEl.children;
  for (i = 0; i < evs.length; i++) evs[i].classList.toggle('past', +evs[i].getAttribute('data-t') <= k);
  syncInfo();
}
function buildEvents() {
  var s = sc(), html = '', names = { strand: '抛锚', rescue: '救援', reloc: '再平衡', charge: '去充电' };
  s.events.forEach(function (e, idx) {
    if (S.onlyKey && e.type !== 'strand' && e.type !== 'rescue') return;
    html += '<div class="ev ' + e.type + '" data-t="' + e.t + '" data-r="' + e.robot + '"><b>' + names[e.type] + '</b><span class="tk">第' + (e.t + 1) + '步</span><div>' + e.text + '</div></div>';
  });
  evEl.innerHTML = html || '<div class="muted" style="padding:8px">这个场景里没有对应的事件</div>';
}
function buildRobots() {
  robots.forEach(function (r) { scene.remove(r.root); if (r.arc) scene.remove(r.arc); if (r.lab && r.lab.parentNode) r.lab.parentNode.removeChild(r.lab); });
  robots = []; robotRoots = [];
  var s = sc();
  for (var i = 0; i < s.ids.length; i++) {
    var rb = buildRobot(i);
    var d = document.createElement('div'); d.className = 'rlab'; d.textContent = s.ids[i]; labelsEl.appendChild(d); rb.lab = d;
    robots.push(rb); robotRoots.push(rb.root);
  }
}

/* ---------- 工站(多建筑园区新增) ---------- */
var stationGroup = new THREE.Group(); scene.add(stationGroup);
function buildStations() {
  while (stationGroup.children.length) stationGroup.remove(stationGroup.children[0]);
  var list = sc().stations || [];
  list.forEach(function (st) {
    var fid = st.floor || 1, row = st.pos[0], col = st.pos[1];
    var x = col - CX, z = row - CZ, y = (fid - 1) * S.fh;
    var color = st.color || 0xd4a017;
    var box = new THREE.Mesh(UNIT, M(color, { roughness: 0.5, metalness: 0.2, emissive: color, emissiveIntensity: 0.28 }));
    box.scale.set(0.84, 1.15, 0.84); box.position.set(x, y + 0.62, z); box.castShadow = true; box.receiveShadow = true;
    stationGroup.add(box);
    var sp = textSprite(st.label, '#fff6d8', 240, 72, 34); sp.position.set(x, y + 1.55, z); stationGroup.add(sp);
  });
}
function applyFH() {
  var total = (NF - 1) * S.fh + 3.2, fid;
  var wh = S.fh - 0.3;
  for (fid = 1; fid <= NF; fid++) {
    floorGroups[fid].position.y = (fid - 1) * S.fh; floorGroups[fid].visible = S.view === 0 || S.view === fid;
    floorWalls[fid].scale.y = wh; floorWalls[fid].visible = S.walls; ceilGs[fid].position.y = wh; ceilGs[fid].visible = S.walls;
  }
  doorFrames.forEach(function (d) { d.grp.position.y = (d.fid - 1) * S.fh; });
  shaftPosts.forEach(function (p) { p.scale.y = total; p.position.y = total / 2 - 0.2; });
  lifts.forEach(function (l) { l.label.position.y = total + 0.2; });
  centerGoal();
}
function applyXray() {
  slabMat.opacity = S.xray ? 0.4 : 0.97; slabMat.depthWrite = !S.xray; slabMat.needsUpdate = true;
  Object.keys(floorMats).forEach(function (kx) {
    var fm2 = floorMats[kx]; fm2.opacity = S.xray ? 0.62 : 1; fm2.transparent = S.xray; fm2.depthWrite = !S.xray; fm2.needsUpdate = true;
  });
}
function loadScenario(key) {
  S.key = key; S.T = 0; S.follow = -1; S.lastK = -1;
  var s = sc();
  $('scn').value = key; $('desc').textContent = s.desc;
  $('slider').max = s.n - 1; $('slider').value = 0;
  var sm = s.summary;
  $('sumline').textContent = '完成 ' + sm.tasks_completed + ' 个任务 · 乘梯 ' + sm.total_lift_rides + ' 次 · 抛锚 ' + sm.stranded_events + ' 次 · 救援 ' + sm.rescues;
  buildRobots(); buildStations(); buildEvents(); applyFH(); syncPlay();
  S.speed = 2; $('speed').value = '2';
  updateScene(0, 0.016, 0); refreshTick(0);
}
function syncPlay() { $('play').textContent = S.playing ? '❚❚ 暂停' : '▶ 播放'; }
function syncView() {
  var bs = document.querySelectorAll('#views button');
  for (var i = 0; i < bs.length; i++) bs[i].classList.toggle('on', +bs[i].getAttribute('data-v') === S.view);
}
function setView(v) {
  S.view = v; applyFH(); syncView();
  if (S.follow < 0) { orb.target.copy(tgtGoal); }
  if (v !== 0) S.follow = S.follow >= 0 && sc().frames[clamp(Math.floor(S.T), 0, sc().n - 1)][S.follow * 6] === v ? S.follow : -1;
  S.lastK = -1; syncInfo();
}

$('play').onclick = function () { if (!S.playing && S.T >= sc().n - 1) S.T = 0; S.playing = !S.playing; syncPlay(); };
$('slider').oninput = function () { S.T = +this.value; S.lastK = -1; };
$('speed').onchange = function () { S.speed = +this.value; };
$('scn').onchange = function () { loadScenario(this.value); };
$('fh').oninput = function () { S.fh = +this.value; applyFH(); };
$('xray').onchange = function () { S.xray = this.checked; applyXray(); };
$('loop').onchange = function () { S.loop = this.checked; };
$('walls').onchange = function () { S.walls = this.checked; applyFH(); };
$('shadow').onchange = function () { S.shadow = this.checked; sun.castShadow = S.shadow; };
$('fx').onchange = function () { FX.on = this.checked; if (!FX.on) clearFX(); };
$('cams').onclick = function (e) { var b = e.target.closest ? e.target.closest('button') : null; if (b) setCamMode(+b.getAttribute('data-c')); };
$('onlykey').onchange = function () { S.onlyKey = this.checked; buildEvents(); S.lastK = -1; };
$('views').onclick = function (e) { var b = e.target.closest ? e.target.closest('button') : null; if (b) setView(+b.getAttribute('data-v')); };
$('presets').onclick = function (e) {
  var b = e.target.closest ? e.target.closest('button') : null; if (!b) return;
  var p = b.getAttribute('data-p');
  if (p === 'iso') { orb.theta = 0.85; orb.phi = 1.0; orb.r = 36; }
  if (p === 'top') { orb.theta = 0.0; orb.phi = 0.16; orb.r = 40; }
  if (p === 'front') { orb.theta = 0.0; orb.phi = 1.38; orb.r = 34; }
  if (p === 'close') { orb.theta = 0.6; orb.phi = 1.1; orb.r = 14; }
  S.follow = -1; centerGoal(); orb.target.copy(tgtGoal); syncInfo();
};
listEl.onclick = function (e) { var r = e.target.closest ? e.target.closest('.rrow') : null; if (r) setFollow(+r.getAttribute('data-i')); };
evEl.onclick = function (e) {
  var r = e.target.closest ? e.target.closest('.ev') : null; if (!r) return;
  S.T = Math.max(0, +r.getAttribute('data-t') - 8); S.playing = true; syncPlay(); setFollow(+r.getAttribute('data-r'));
  var d = robotText(S.follow, clamp(Math.floor(S.T) + 8, 0, sc().n - 1)); if (S.view !== 0 && d.f !== S.view) setView(0);
};
$('sidebtn').onclick = function () { document.body.classList.toggle('noside'); setTimeout(resize, 50); };
window.addEventListener('resize', resize);
window.addEventListener('keydown', function (e) {
  if (e.target && (e.target.tagName === 'INPUT' || e.target.tagName === 'SELECT')) return;
  if (e.code === 'Space') { e.preventDefault(); $('play').onclick(); }
  else if (e.code === 'ArrowRight') { S.T = clamp(S.T + (e.shiftKey ? 10 : 1), 0, sc().n - 1); S.lastK = -1; }
  else if (e.code === 'ArrowLeft') { S.T = clamp(S.T - (e.shiftKey ? 10 : 1), 0, sc().n - 1); S.lastK = -1; }
  else if (e.code === 'Escape') setFollow(-1);
  else if (e.code === 'KeyV') setCamMode((S.cam + 1) % 3);
});

/* ---------- 主循环 ---------- */
var pv = new THREE.Vector3(), last = (typeof performance !== 'undefined' ? performance.now() : 0);
function updateLabels() {
  var w = host.clientWidth || 800, h = host.clientHeight || 600;
  for (var i = 0; i < robots.length; i++) {
    var rb = robots[i], lab = rb.lab; if (!lab) continue;
    pv.copy(rb.root.position); pv.y += 2.1; pv.project(cam);
    var vis = rb.root.visible && pv.z < 1 && pv.z > -1;
    lab.style.display = vis ? 'block' : 'none';
    if (vis) {
      lab.style.transform = 'translate(' + Math.round((pv.x * 0.5 + 0.5) * w) + 'px,' + Math.round((-pv.y * 0.5 + 0.5) * h) + 'px) translate(-50%,-100%)';
      var k = clamp(Math.floor(S.T), 0, sc().n - 1), d = robotText(i, k), key = d.st + ':' + d.bat + ':' + (i === S.follow ? 1 : 0);
      if (rb.lastKey !== key) {
        rb.lastKey = key;
        lab.textContent = sc().ids[i] + ' ' + d.bat + '%' + (d.st === 7 ? ' 抛锚' : '');
        lab.style.borderColor = STATE_CSS[d.st]; lab.style.background = d.st === 7 ? 'rgba(160,30,30,.85)' : (i === S.follow ? 'rgba(40,90,160,.9)' : 'rgba(14,20,32,.72)');
      }
    }
  }
}
function frame(now) {
  var dt = Math.min(0.1, Math.max(0, (now - last) / 1000)); last = now;
  var s = sc();
  if (S.playing) {
    S.T += dt * TICK_RATE * S.speed;
    if (S.T >= s.n - 1) { if (S.loop) S.T = 0; else { S.T = s.n - 1; S.playing = false; syncPlay(); } }
  }
  var clock = now / 1000;
  FX.fresh = S.playing && Math.abs(S.T - FX.prevT) < 3; FX.prevT = S.T;
  updateScene(S.T, dt, clock);
  updateFX(dt);
  if (S.follow >= 0 && robots[S.follow]) {
    var p = robots[S.follow].root.position; tgtGoal.set(p.x, p.y + 0.9, p.z);
  }
  if (S.cam > 0 && S.follow >= 0 && robots[S.follow]) {
    var rr2 = robots[S.follow], rp = rr2.root.position;
    fwdV.set(Math.sin(rr2.yaw), 0, Math.cos(rr2.yaw));
    if (S.cam === 1) {
      camGoalPos.set(rp.x - fwdV.x * 3.0, rp.y + 2.3, rp.z - fwdV.z * 3.0); camLook.set(rp.x + fwdV.x * 1.8, rp.y + 0.9, rp.z + fwdV.z * 1.8);
    } else {
      camGoalPos.set(rp.x + fwdV.x * 0.2, rp.y + 1.74, rp.z + fwdV.z * 0.2); camLook.set(rp.x + fwdV.x * 4, rp.y + 1.35, rp.z + fwdV.z * 4);
    }
    if (S.camReset) { cam.position.copy(camGoalPos); camLookCur.copy(camLook); S.camReset = false; }
    else { var kk = Math.min(1, dt * (S.cam === 2 ? 12 : 5)); cam.position.lerp(camGoalPos, kk); camLookCur.lerp(camLook, kk); }
    cam.lookAt(camLookCur);
  } else {
    orb.target.lerp(tgtGoal, Math.min(1, dt * 5));
    applyCam();
  }
  var k = clamp(Math.floor(S.T), 0, s.n - 1);
  if (k !== S.lastK) { S.lastK = k; refreshTick(k); $('slider').value = k; $('tl').textContent = '第 ' + (k + 1) + ' / ' + s.n + ' 步'; }
  renderer.render(scene, cam);
  updateLabels();
  requestAnimationFrame(frame);
}
resize(); applyXray(); syncView();
$('xray').checked = S.xray; $('loop').checked = S.loop; $('fh').value = S.fh; $('walls').checked = S.walls; $('shadow').checked = S.shadow; $('fx').checked = FX.on;
loadScenario(BOOT_KEY);
orb.target.copy(tgtGoal); applyCam();
window.__sceneDebug = { S: S, DATA: DATA, robots: function () { return robots; }, frame: frame, updateScene: updateScene, loadScenario: loadScenario, setView: setView, scene: scene, cam: cam, orb: orb, tgtGoal: tgtGoal, applyCam: applyCam, setFollow: setFollow, setCamMode: setCamMode, doors: doorFrames, FX: FX, parts: parts, rings: rings, lifts: lifts };
requestAnimationFrame(frame);
})();
