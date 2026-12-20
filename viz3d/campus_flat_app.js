(function () {
'use strict';
var $ = function (id) { return document.getElementById(id); };
function showFatal(m) { $('fatal-msg').textContent = m; $('fatal').style.display = 'flex'; }
if (typeof THREE === 'undefined') { showFatal('3D 引擎没有加载成功。'); return; }
var DATA;
try { DATA = JSON.parse($('simdata').textContent); } catch (err) { showFatal('仿真数据读取失败:' + err.message); return; }

var ORDER = DATA.__order__;              // 五栋生产/仓储楼从左到右的顺序(建筑 key 列表,不含办公楼)
var BUILDINGS = DATA.__buildings__;      // {key: {theme, data:{...}}}
var GAP = DATA.__gap__;                  // 楼间距(世界坐标单位)
var OFFICE = DATA.__office__;            // {title} 办公楼,不参与仿真,纯视觉建筑
var ORDERS = DATA.__orders__ || null;    // 订单全流程追踪数据(可选,旧版导出没有这个字段)

var STATES = ['空闲', '行走中', '抓取中', '放置中', '等待货梯', '乘梯中', '充电中', '抛锚'];
var STATE_HEX = [0x9e9e9e, 0xffa726, 0xffee58, 0x26c6da, 0xb15cd6, 0x7e57c2, 0x43d17a, 0xff3b30];
var STATE_CSS = ['#9e9e9e', '#ffa726', '#ffee58', '#26c6da', '#b15cd6', '#7e57c2', '#43d17a', '#ff3b30'];
var TICK_RATE = 6;
var S = { T: 0, playing: true, speed: 2, followKey: null, followIdx: -1, xray: true, loop: true, lastK: -1, cam: 0, walls: true, shadow: true, onlyKey: false, camReset: false, queueVis: true };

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
  gr.addColorStop(0, '#16233f'); gr.addColorStop(0.55, '#0d1526'); gr.addColorStop(1, '#070b15');
  gx.fillStyle = gr; gx.fillRect(0, 0, 2, 256);
  var gt = new THREE.CanvasTexture(gc); gt.encoding = THREE.sRGBEncoding; scene.background = gt;
})();
var N_BUILD = ORDER.length + 1;  // 算上办公楼
var totalWidth = N_BUILD * GAP + 20;
scene.fog = new THREE.Fog(0x0d1320, Math.max(100, totalWidth * 0.55), Math.max(240, totalWidth * 1.5));
var cam = new THREE.PerspectiveCamera(45, 1, 0.1, 1000);
scene.add(new THREE.HemisphereLight(0xdfe9ff, 0x1a2233, 0.9));
var sun = new THREE.DirectionalLight(0xffffff, 1.05); sun.position.set(-34, 60, 36); sun.target.position.set(0, 5, 0);
scene.add(sun); scene.add(sun.target);
sun.castShadow = true; sun.shadow.mapSize.set(2048, 2048);
var shc = sun.shadow.camera; shc.left = -totalWidth * 0.6; shc.right = totalWidth * 0.6; shc.top = 30; shc.bottom = -30; shc.near = 5; shc.far = 240;
sun.shadow.bias = -0.0004; sun.shadow.normalBias = 0.03;
var fillL = new THREE.DirectionalLight(0x88aaff, 0.3); fillL.position.set(44, 16, -30); scene.add(fillL);

function M(color, o) {
  o = o || {};
  return new THREE.MeshStandardMaterial({ color: color, roughness: o.roughness === undefined ? 0.65 : o.roughness,
    metalness: o.metalness === undefined ? 0.1 : o.metalness, transparent: !!o.transparent,
    opacity: o.opacity === undefined ? 1 : o.opacity, emissive: o.emissive || 0x000000,
    emissiveIntensity: o.emissiveIntensity === undefined ? 1 : o.emissiveIntensity, map: o.map || null,
    side: o.side || THREE.FrontSide });
}
var UNIT = new THREE.BoxGeometry(1, 1, 1);
var CYL = new THREE.CylinderGeometry(0.5, 0.5, 1, 16);
var ground = new THREE.Mesh(new THREE.PlaneGeometry(Math.max(520, totalWidth * 2.4), 320), M(0x111a2c, { roughness: 1 }));
ground.rotation.x = -Math.PI / 2; ground.position.y = -0.45; ground.receiveShadow = true; scene.add(ground);
var gridH = new THREE.GridHelper(Math.max(320, totalWidth * 2), 130, 0x24345a, 0x18223c); gridH.position.y = -0.44; scene.add(gridH);

// 园区道路(两排厂房中间的主干道,纯视觉,不代表仿真里的物流路径)
(function () {
  var road = new THREE.Mesh(new THREE.PlaneGeometry(totalWidth + 16, 5.4), M(0x1a2234, { roughness: 1 }));
  road.rotation.x = -Math.PI / 2; road.position.set(0, -0.42, 0); scene.add(road);
  var stripe = new THREE.Mesh(new THREE.PlaneGeometry(totalWidth + 12, 0.18), M(0xffd36b, { emissive: 0xffd36b, emissiveIntensity: 0.3 }));
  stripe.rotation.x = -Math.PI / 2; stripe.position.set(0, -0.415, 0); scene.add(stripe);
})();

var slabMat = M(0x33425f, { transparent: true, opacity: 0.4, roughness: 0.95 });
slabMat.depthWrite = false;
var roofCapMat = M(0x3a4760, { roughness: 0.75, metalness: 0.2, transparent: true, opacity: 0.4 });
roofCapMat.depthWrite = false;
var floorMats = {};
function floorMatFor(grid, tint, rows, cols) {
  var key = grid.join('|') + '|' + tint;
  if (floorMats[key]) return floorMats[key];
  var P = 64, cvs = document.createElement('canvas'); cvs.width = cols * P; cvs.height = rows * P;
  var x = cvs.getContext('2d'), r, cc, i;
  var BASE = { '#': tint, X: '#1c2232', I: '#1f4f9e', O: '#9e2f2f', L: '#6a2f92', Q: '#7d5c99', C: '#2a7544' };
  for (r = 0; r < rows; r++) {
    for (cc = 0; cc < cols; cc++) {
      var ch = grid[r].charAt(cc), px = cc * P, py = r * P;
      x.fillStyle = BASE[ch] || '#465068'; x.fillRect(px, py, P, P);
      if (ch === '.' && ((r + cc) & 1)) { x.fillStyle = 'rgba(255,255,255,0.03)'; x.fillRect(px, py, P, P); }
      x.strokeStyle = 'rgba(0,0,0,0.3)'; x.lineWidth = 2; x.strokeRect(px + 1, py + 1, P - 2, P - 2);
      if (ch === '#') { x.strokeStyle = 'rgba(222,178,40,0.5)'; x.lineWidth = 4; x.strokeRect(px + 6, py + 6, P - 12, P - 12); }
    }
    if (grid[r].indexOf('#') < 0 && grid[r].indexOf('X') < 0) {
      x.setLineDash([22, 16]); x.strokeStyle = 'rgba(235,195,55,0.6)'; x.lineWidth = 4;
      x.beginPath(); x.moveTo(0, r * P + P / 2); x.lineTo(cols * P, r * P + P / 2); x.stroke(); x.setLineDash([]);
    }
  }
  for (i = 0; i < 2600; i++) { x.fillStyle = 'rgba(255,255,255,0.035)'; x.fillRect(Math.random() * cvs.width, Math.random() * cvs.height, 3, 3); }
  var tex = new THREE.CanvasTexture(cvs); tex.encoding = THREE.sRGBEncoding; tex.anisotropy = 4;
  var mat = new THREE.MeshStandardMaterial({ map: tex, roughness: 0.82, metalness: 0.05, transparent: true, opacity: 0.68, depthWrite: false });
  floorMats[key] = mat; return mat;
}
var lineMat = new THREE.LineBasicMaterial({ color: 0x5b6d92, transparent: true, opacity: 0.35 });
var postMat = M(0x8fa3c7, { metalness: 0.5, roughness: 0.4 });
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
function inst(list, geo, mat, colors) {
  var m = new THREE.InstancedMesh(geo, mat, list.length);
  for (var i = 0; i < list.length; i++) {
    var e = list[i];
    dummy.position.set(e[0], e[1], e[2]); dummy.scale.set(e[3], e[4], e[5]); dummy.rotation.set(e[6] || 0, 0, 0);
    dummy.updateMatrix(); m.setMatrixAt(i, dummy.matrix);
    if (colors) m.setColorAt(i, colors[i]);
  }
  m.instanceMatrix.needsUpdate = true;
  if (colors && m.instanceColor) m.instanceColor.needsUpdate = true;
  return m;
}

/* ---------- 玻璃幕墙贴图(高端厂房/办公楼外立面,夜晚亮灯窗口效果) ---------- */
var facadeTexCache = {};
function facadeTex(width, height, kind, seed) {
  var key = kind + '|' + Math.round(width * 4) + '|' + Math.round(height * 4) + '|' + seed;
  if (facadeTexCache[key]) return facadeTexCache[key];
  var res = 26;
  var cw = Math.max(64, Math.round(width * res)), ch = Math.max(64, Math.round(height * res));
  var c = document.createElement('canvas'); c.width = cw; c.height = ch;
  var x = c.getContext('2d');
  var grad = x.createLinearGradient(0, 0, 0, ch);
  if (kind === 'office') { grad.addColorStop(0, '#30567f'); grad.addColorStop(1, '#152538'); }
  else { grad.addColorStop(0, '#263650'); grad.addColorStop(1, '#141c2c'); }
  x.fillStyle = grad; x.fillRect(0, 0, cw, ch);
  var cols = Math.max(3, Math.round(width / (kind === 'office' ? 1.1 : 1.7)));
  var rows = Math.max(2, Math.round(height / (kind === 'office' ? 1.3 : 1.5)));
  var pw = cw / cols, ph = ch / rows, r, cc;
  for (r = 0; r < rows; r++) {
    for (cc = 0; cc < cols; cc++) {
      var lit = hash(r, cc, seed, 7) < (kind === 'office' ? 0.26 : 0.1);
      x.fillStyle = lit ? 'rgba(255,224,160,0.92)' : (kind === 'office' ? 'rgba(130,185,230,0.38)' : 'rgba(120,170,220,0.22)');
      x.fillRect(cc * pw + pw * 0.07, r * ph + ph * 0.08, pw * 0.86, ph * 0.84);
    }
  }
  x.strokeStyle = 'rgba(8,12,20,0.92)'; x.lineWidth = Math.max(1.4, res * 0.1);
  for (r = 0; r <= rows; r++) { x.beginPath(); x.moveTo(0, r * ph); x.lineTo(cw, r * ph); x.stroke(); }
  for (cc = 0; cc <= cols; cc++) { x.beginPath(); x.moveTo(cc * pw, 0); x.lineTo(cc * pw, ch); x.stroke(); }
  var tex = new THREE.CanvasTexture(c); tex.encoding = THREE.sRGBEncoding; tex.anisotropy = 4;
  facadeTexCache[key] = tex; return tex;
}
function addGlassFacade(g, xa, xb, za, zb, wallH, kind, seed) {
  var faces = [
    { w: xb - xa, cx: (xa + xb) / 2, cz: za, rot: 0 },
    { w: xb - xa, cx: (xa + xb) / 2, cz: zb, rot: 0 },
    { w: zb - za, cx: xa, cz: (za + zb) / 2, rot: Math.PI / 2 },
    { w: zb - za, cx: xb, cz: (za + zb) / 2, rot: Math.PI / 2 },
  ];
  faces.forEach(function (f, i) {
    var tex = facadeTex(f.w, wallH, kind, seed * 4 + i);
    var mat = new THREE.MeshStandardMaterial({ map: tex, roughness: 0.22, metalness: 0.35, transparent: true, opacity: 0.94,
      emissive: 0xffcf8f, emissiveIntensity: 0.1, emissiveMap: tex, side: THREE.DoubleSide });
    var mesh = new THREE.Mesh(new THREE.PlaneGeometry(f.w, wallH), mat);
    mesh.position.set(f.cx, wallH / 2, f.cz); mesh.rotation.y = f.rot;
    mesh.castShadow = false; mesh.receiveShadow = false;
    g.add(mesh);
  });
  // 四角结构立柱(钢结构感)
  var cornerMat = M(0x7d8fa8, { metalness: 0.7, roughness: 0.3 });
  [[xa, za], [xb, za], [xa, zb], [xb, zb]].forEach(function (p) {
    var m = new THREE.Mesh(UNIT, cornerMat); m.scale.set(0.26, wallH, 0.26); m.position.set(p[0], wallH / 2, p[1]);
    m.castShadow = true; g.add(m);
  });
}
function addRoofDetails(g, cx, cz, cols, rows, wallH, seed) {
  var parapetMat = M(0x4a5873, { metalness: 0.5, roughness: 0.5 });
  var y = wallH + 0.12;
  // 实心屋顶盖板(之前漏掉了,只做了屋顶边缘的女儿墙,俯视能看到楼是"开口"的——
  // 这块覆盖整个屋顶面积的盖板才是真正的"封顶"。复用 roofCapMat,跟"透明楼板"
  // 开关联动,否则俯视视角就再也看不到里面的机器人了)
  var roofCap = new THREE.Mesh(UNIT, roofCapMat);
  roofCap.scale.set(cols + 0.6, 0.16, rows + 0.6); roofCap.position.set(0, wallH, 0);
  roofCap.castShadow = true; roofCap.receiveShadow = true; g.add(roofCap);
  function seg(x0, x1, z0, z1) {
    var m = new THREE.Mesh(UNIT, parapetMat);
    m.scale.set(Math.max(Math.abs(x1 - x0), 0.3), 0.3, Math.max(Math.abs(z1 - z0), 0.3)); m.position.set((x0 + x1) / 2, y, (z0 + z1) / 2);
    m.castShadow = true; g.add(m);
  }
  var xa = -cols / 2 - 0.3, xb = cols / 2 + 0.3, za = -rows / 2 - 0.3, zb = rows / 2 + 0.3;
  seg(xa, xb, za, za); seg(xa, xb, zb, zb); seg(xa, xa, za, zb); seg(xb, xb, za, zb);
  // 屋顶设备(空调机组、通风箱)
  var hvacMat = M(0xc9d2de, { metalness: 0.4, roughness: 0.6 });
  var n = 2 + Math.floor(hash(seed, 1, 2, 3) * 2);
  for (var i = 0; i < n; i++) {
    var hx = (hash(seed, i, 5, 1) - 0.5) * cols * 0.6, hz = (hash(seed, i, 9, 2) - 0.5) * rows * 0.5;
    var hw = 1.1 + hash(seed, i, 3, 7) * 0.6;
    var box = new THREE.Mesh(UNIT, hvacMat); box.scale.set(hw, 0.55, hw * 0.75); box.position.set(hx, wallH + 0.4, hz);
    box.castShadow = true; g.add(box);
    var fan = new THREE.Mesh(new THREE.CylinderGeometry(hw * 0.32, hw * 0.32, 0.06, 16), M(0x33465f));
    fan.position.set(hx, wallH + 0.7, hz); g.add(fan);
  }
  // 航空警示灯(红色闪烁,后面动画循环里会用到)
  var beacon = new THREE.Mesh(new THREE.SphereGeometry(0.13, 10, 8), M(0xff3b30, { emissive: 0xff3b30, emissiveIntensity: 1.4 }));
  beacon.position.set(xa + 0.6, wallH + 0.5, za + 0.6); g.add(beacon);
  return beacon;
}

/* ---------- 每栋楼的装潢主题(不同建筑外观不一样,不是同一个仓库换名字) ---------- */
var THEME_TINT = { rack: '#2f3648', machine: '#262430', bench: '#243226', inspect: '#1f2c38', pallet: '#2c2419' };
var THEME_LABEL = { rack: '高位货架仓储 · AS/RS', machine: '重型机台产线 · 自动化冲压注塑', bench: '智能装配工作台产线', inspect: '机器视觉检测工位', pallet: '码垛成品仓储 · 立体库' };

function addThemedProp(theme, g, x, z, fid, r, c, pools) {
  if (theme === 'rack') {
    var sx, sz, lv, k;
    for (sx = -1; sx <= 1; sx += 2) for (sz = -1; sz <= 1; sz += 2) pools.posts.push([x + sx * 0.44, 0.9, z + sz * 0.44, 0.07, 1.8, 0.07]);
    var ys = [0.05, 0.62, 1.2, 1.78];
    for (lv = 0; lv < 4; lv++) pools.boxes.push([x, ys[lv], z, 0.96, 0.05, 0.96]), pools.boxCols.push(new THREE.Color(0x8fa3b8));
    for (lv = 0; lv < 3; lv++) {
      for (k = 0; k < 2; k++) {
        if (hash(r, c, fid * 10 + lv, k) < 0.6) {
          var s = 0.22 + 0.13 * hash(r, c, fid + lv, k + 5);
          pools.drums.push([x + (k ? 0.2 : -0.2) + (hash(r, c, lv, k + 9) - 0.5) * 0.1,
            ys[lv] + 0.025 + s * 0.55, z + (hash(r, c, lv + 4, k + 2) - 0.5) * 0.5, s * 0.8, s * 1.1, s * 0.8]);
          pools.drumCols.push(new THREE.Color().setHSL(0.56 + 0.05 * hash(r, c, lv, k + 21), 0.3, 0.45 + 0.1 * hash(r, c, lv + 8, k)));
        }
      }
    }
  } else if (theme === 'machine') {
    pools.boxes.push([x, 0.6, z - 0.1, 0.9, 1.2, 0.8]); pools.boxCols.push(new THREE.Color(0x3d4350));
    pools.boxes.push([x, 1.14, z - 0.1, 0.94, 0.1, 0.84]); pools.boxCols.push(new THREE.Color(0xff8a3d));
    pools.boxes.push([x + 0.34, 0.78, z + 0.32, 0.24, 0.52, 0.2]); pools.boxCols.push(new THREE.Color(0x1c2a3a));
    pools.boxes.push([x + 0.34, 1.08, z + 0.32, 0.26, 0.1, 0.22]); pools.boxCols.push(new THREE.Color(0x0e1824));
    pools.drums.push([x + 0.34, 1.1, z + 0.22, 0.09, 0.09, 0.02]);
    pools.drumCols.push(hash(r, c, fid, 1) > 0.5 ? new THREE.Color(0x46c47d) : new THREE.Color(0xff5a4d));
  } else if (theme === 'bench') {
    pools.boxes.push([x, 0.42, z, 0.9, 0.82, 0.62]); pools.boxCols.push(new THREE.Color(0xd7dde6));
    pools.boxes.push([x, 0.84, z, 0.92, 0.04, 0.64]); pools.boxCols.push(new THREE.Color(0x4ad3ff));
    for (k = 0; k < 3; k++) {
      if (hash(r, c, fid, k + 30) < 0.65) {
        pools.drums.push([x + (k - 1) * 0.26, 0.9, z + (hash(r, c, k, 3) - 0.5) * 0.2, 0.14, 0.12, 0.14]);
        pools.drumCols.push(new THREE.Color().setHSL(0.33 + 0.1 * hash(r, c, k, 9), 0.5, 0.48));
      }
    }
  } else if (theme === 'inspect') {
    pools.boxes.push([x, 0.4, z, 0.88, 0.78, 0.6]); pools.boxCols.push(new THREE.Color(0xe3e8ee));
    pools.boxes.push([x, 0.82, z, 0.9, 0.04, 0.62]); pools.boxCols.push(new THREE.Color(0xf4f8fc));
    pools.boxes.push([x, 1.14, z - 0.22, 0.52, 0.38, 0.04]); pools.boxCols.push(new THREE.Color(0x0e1a26));
    pools.drums.push([x, 1.14, z - 0.2, 0.44, 0.3, 0.01]);
    pools.drumCols.push(new THREE.Color(0x4ad3ff));
  } else if (theme === 'pallet') {
    pools.boxes.push([x, 0.08, z, 0.92, 0.1, 0.92]); pools.boxCols.push(new THREE.Color(0x6b5338));
    var yy = [0.22, 0.46, 0.7];
    for (lv = 0; lv < 3; lv++) {
      for (k = 0; k < 2; k++) {
        var bs = 0.38;
        pools.drums.push([x + (k ? 0.21 : -0.21), yy[lv], z + (hash(r, c, lv, k) - 0.5) * 0.06, bs, 0.2, bs]);
        pools.drumCols.push(new THREE.Color().setHSL(0.09 + 0.02 * hash(r, c, lv, k + 4), 0.45, 0.46 + 0.08 * hash(r, c, lv, k + 8)));
      }
    }
  }
}

/* ---------- 建一栋生产/仓储楼(含装潢主题、玻璃幕墙、屋顶设备、安灯塔灯) ---------- */
var floorGroups = {}, beacons = [], andonTowers = [];  // andonTowers: [{key, stationId, bulbs:[mesh,mesh,mesh]}]
var qcRings = [];  // 出库质检工站的专属标记(0.24节): [{key, stationId, ring, mat}]
function buildBuilding(key, offsetX, offsetZ, seedIdx, flip) {
  var info = BUILDINGS[key], grid = info.data.grids['1'];
  var rows = grid.length, cols = grid[0].length, cx = (cols - 1) / 2, cz = (rows - 1) / 2;
  info.rows = rows; info.cols = cols; info.cx = cx; info.cz = cz;
  var theme = info.theme;
  var g = new THREE.Group(); g.position.set(offsetX, 0, offsetZ);

  var slab = new THREE.Mesh(UNIT, slabMat);
  slab.scale.set(cols + 1, 0.3, rows + 1); slab.position.y = -0.15; g.add(slab);
  var fp = new THREE.Mesh(new THREE.PlaneGeometry(cols, rows), floorMatFor(grid, THEME_TINT[theme], rows, cols));
  fp.rotation.x = -Math.PI / 2; fp.position.y = 0.006; g.add(fp);

  var pts = [], c, r;
  for (c = 0; c <= cols; c++) pts.push(c - 0.5 - cx, 0.01, -0.5 - cz, c - 0.5 - cx, 0.01, rows - 0.5 - cz);
  for (r = 0; r <= rows; r++) pts.push(-0.5 - cx, 0.01, r - 0.5 - cz, cols - 0.5 - cx, 0.01, r - 0.5 - cz);
  var lg = new THREE.BufferGeometry(); lg.setAttribute('position', new THREE.Float32BufferAttribute(pts, 3));
  g.add(new THREE.LineSegments(lg, lineMat));

  var pools = { posts: [], boxes: [], boxCols: [], drums: [], drumCols: [] };
  var pads = [], walls = [];
  for (r = 0; r < rows; r++) {
    for (c = 0; c < cols; c++) {
      var ch = grid[r].charAt(c), x = c - cx, z = r - cz;
      if (ch === '#') {
        addThemedProp(theme, g, x, z, 1, r, c, pools);
      } else if (ch === 'I' || ch === 'O' || ch === 'L' || ch === 'Q' || ch === 'C') {
        pads.push([x, 0.03, z, 0.94, 0.06, 0.94, ch]);
      } else if (ch === 'X') {
        walls.push([x, 0.45, z, 1, 0.9, 1]);
      }
    }
  }
  if (pools.posts.length) g.add(inst(pools.posts, UNIT, postMat));
  if (pools.boxes.length) g.add(inst(pools.boxes, UNIT, M(0xffffff, { roughness: 0.8 }), pools.boxCols));
  if (pools.drums.length) g.add(inst(pools.drums, theme === 'rack' ? CYL : UNIT, M(0xffffff, { roughness: 0.75, emissive: 0x111111, emissiveIntensity: 0.15 }), pools.drumCols));
  g.add(inst(walls, UNIT, wallMat));
  pads.forEach(function (p) {
    var m = new THREE.Mesh(UNIT, M(PADCOL[p[6]], { emissive: PADCOL[p[6]], emissiveIntensity: 0.55, roughness: 0.5 }));
    m.scale.set(p[3], p[4], p[5]); m.position.set(p[0], p[1], p[2]); g.add(m);
    if (p[6] === 'C') {
      var post = new THREE.Mesh(UNIT, M(0x2c3a52)); post.scale.set(0.14, 0.55, 0.14); post.position.set(p[0], 0.33, p[2] + 0.34); g.add(post);
      var lamp = new THREE.Mesh(UNIT, M(0x66ff99, { emissive: 0x66ff99, emissiveIntensity: 1.2 })); lamp.scale.set(0.1, 0.1, 0.1); lamp.position.set(p[0], 0.66, p[2] + 0.34); g.add(lamp);
    }
    var label = { I: '入库', O: '出库', L: '货梯' }[p[6]];
    if (label) { var sp = textSprite(label, '#ffffff', 160, 70, 40); sp.position.set(p[0], 1.1, p[2]); g.add(sp); }
  });

  // 玻璃幕墙外立面 + 钢结构立柱(高端厂房外观,替代之前的实心墙)
  var wallH = 2.1;
  var xa = -cx - 0.5, xb = cx + 0.5, za = -cz - 0.5, zb = cz + 0.5;
  addGlassFacade(g, xa, xb, za, zb, wallH, 'factory', seedIdx);
  var beacon = addRoofDetails(g, 0, 0, cols, rows, wallH, seedIdx);
  beacons.push(beacon);
  g.visible = true;
  floorGroups[key] = g;

  // 入口雨棚(朝向园区道路一侧——flip 为 true 时,这栋楼在"北排",道路在它
  // 的 -Z 一侧,雨棚/标签要相应翻到另一侧,否则入口会对着厂区外面而不是路)
  var fz = flip ? -1 : 1;
  var canopy = new THREE.Mesh(UNIT, M(0x3f5f8a, { metalness: 0.5, roughness: 0.4, emissive: 0x2a4a73, emissiveIntensity: 0.25 }));
  canopy.scale.set(3.2, 0.12, 1.6); canopy.position.set(0, 1.7, fz > 0 ? zb + 0.6 : za - 0.6); g.add(canopy);
  [-1.4, 1.4].forEach(function (dx) {
    var leg = new THREE.Mesh(UNIT, M(0x7d8fa8, { metalness: 0.6, roughness: 0.35 })); leg.scale.set(0.1, 1.7, 0.1); leg.position.set(dx, 0.85, fz > 0 ? zb + 1.2 : za - 1.2); g.add(leg);
  });

  // 屋顶编号 + 楼名 + 主题标签
  var roofLabel = textSprite(info.data.title, '#ffd479', 440, 104, 52); roofLabel.position.set(0, wallH + 1.35, fz > 0 ? -cz - 0.4 : cz + 0.4); g.add(roofLabel);
  var themeLabel = textSprite(THEME_LABEL[theme], '#9fe8ff', 380, 72, 30); themeLabel.position.set(0, wallH + 0.95, fz > 0 ? -cz - 0.4 : cz + 0.4); g.add(themeLabel);

  if (info.nextKey) {
    var arrowLabel = textSprite('→ 发往 ' + BUILDINGS[info.nextKey].data.title, '#ffb347', 420, 60, 28);
    arrowLabel.position.set(cx + 1.6, 0.5, fz > 0 ? zb + 1.3 : za - 1.3); g.add(arrowLabel);
  }

  g.traverse(function (o) { if (o.isMesh) { o.castShadow = true; o.receiveShadow = true; } });
  scene.add(g);

  // 工站标记 + 安灯塔灯(真实反映该工站当前是否在加工,不是装饰性假数据)
  var sg = new THREE.Group(); g.add(sg);
  (info.data.stations || []).forEach(function (st) {
    var sx2 = st.pos[1] - cx, sz2 = st.pos[0] - cz;
    var color = st.color || 0xd4a017;
    var box = new THREE.Mesh(UNIT, M(color, { roughness: 0.5, metalness: 0.2, emissive: color, emissiveIntensity: 0.3 }));
    box.scale.set(0.9, 1.2, 0.9); box.position.set(sx2, 0.64, sz2); box.castShadow = true; box.receiveShadow = true;
    sg.add(box);
    var sp2 = textSprite(st.label, '#fff6d8', 240, 72, 34); sp2.position.set(sx2, 1.58, sz2); sg.add(sp2);

    if (st.id && info.data.station_running && info.data.station_running[st.id]) {
      var poleX = sx2 + 0.75, poleZ = sz2 - 0.1;
      var pole = new THREE.Mesh(UNIT, M(0x5a6579, { metalness: 0.5, roughness: 0.5 })); pole.scale.set(0.06, 1.3, 0.06); pole.position.set(poleX, 0.65, poleZ); sg.add(pole);
      var cols2 = [0xff4d4d, 0xffd24d, 0x46c47d];
      var bulbs = [];
      for (var bi = 0; bi < 3; bi++) {
        var bulb = new THREE.Mesh(new THREE.SphereGeometry(0.1, 10, 8), M(cols2[bi], { emissive: cols2[bi], emissiveIntensity: 0.15, roughness: 0.4 }));
        bulb.position.set(poleX, 1.0 + (2 - bi) * 0.22, poleZ); sg.add(bulb); bulbs.push(bulb);
      }
      andonTowers.push({ key: key, stationId: st.id, bulbs: bulbs, baseCols: cols2 });
    }
    if (st.kind === 'qc') {
      var ringMat = M(0x29e0c8, { emissive: 0x29e0c8, emissiveIntensity: 0.5, transparent: true, opacity: 0.6, side: THREE.DoubleSide });
      var ring = new THREE.Mesh(new THREE.RingGeometry(0.55, 0.78, 36), ringMat);
      ring.rotation.x = -Math.PI / 2; ring.position.set(sx2, 0.04, sz2); sg.add(ring);
      var qcTag = textSprite('QC 质检', '#29e0c8', 220, 64, 32); qcTag.position.set(sx2, 2.0, sz2); sg.add(qcTag);
      qcRings.push({ key: key, stationId: st.id, ring: ring, mat: ringMat });
    }
  });
}

/* ---------- 办公楼(纯视觉,不参与仿真,无机器人) ---------- */
function buildOfficeBuilding(offsetX, offsetZ) {
  var g = new THREE.Group(); g.position.set(offsetX, 0, offsetZ);
  var footW = 11, footD = 9, floors = 3, floorH = 1.55;
  var totalH = floors * floorH;

  var podium = new THREE.Mesh(UNIT, M(0x3a4760, { roughness: 0.6 }));
  podium.scale.set(footW + 1.2, 0.22, footD + 1.2); podium.position.y = -0.1; g.add(podium);

  // 分层玻璃幕墙(每层之间加一道楼板装饰带)
  for (var fl = 0; fl < floors; fl++) {
    var y0 = fl * floorH;
    var slabBand = new THREE.Mesh(UNIT, M(0x27374f, { metalness: 0.5, roughness: 0.5 }));
    slabBand.scale.set(footW + 0.3, 0.14, footD + 0.3); slabBand.position.set(0, y0, 0); g.add(slabBand);
    var fg = new THREE.Group(); fg.position.y = y0 + 0.14;
    addGlassFacade(fg, -footW / 2, footW / 2, -footD / 2, footD / 2, floorH - 0.14, 'office', fl + 11);
    g.add(fg);
  }
  var roofBand = new THREE.Mesh(UNIT, M(0x27374f, { metalness: 0.5, roughness: 0.5 }));
  roofBand.scale.set(footW + 0.3, 0.14, footD + 0.3); roofBand.position.set(0, totalH, 0); g.add(roofBand);
  var beacon = addRoofDetails(g, 0, 0, footW, footD, totalH, 99);
  beacons.push(beacon);

  // 入口大厅(玻璃门廊 + 雨棚)+ 门前绿化
  var lobby = new THREE.Mesh(UNIT, M(0x1c2638, { transparent: true, opacity: 0.75, roughness: 0.2, metalness: 0.3 }));
  lobby.scale.set(4.2, 1.5, 0.3); lobby.position.set(0, 0.75, footD / 2 + 0.3); g.add(lobby);
  var canopy = new THREE.Mesh(UNIT, M(0x4a6a96, { metalness: 0.5, roughness: 0.35, emissive: 0x2a4a73, emissiveIntensity: 0.25 }));
  canopy.scale.set(5, 0.14, 2.2); canopy.position.set(0, 1.9, footD / 2 + 1.3); g.add(canopy);
  [-2, 2].forEach(function (dx) {
    var leg = new THREE.Mesh(UNIT, M(0x7d8fa8, { metalness: 0.6, roughness: 0.3 })); leg.scale.set(0.12, 1.9, 0.12); leg.position.set(dx, 0.95, footD / 2 + 2.2); g.add(leg);
  });
  // 简易绿化(树:圆球+圆柱)
  var treeTrunk = M(0x5a4328), treeLeaf = M(0x3f7a4a, { roughness: 0.8 });
  [[-footW / 2 - 1.4, footD / 2 + 2.6], [footW / 2 + 1.4, footD / 2 + 2.6], [-footW / 2 - 1.4, -footD / 2 - 1.2], [footW / 2 + 1.4, -footD / 2 - 1.2]].forEach(function (p) {
    var trunk = new THREE.Mesh(CYL, treeTrunk); trunk.scale.set(0.14, 0.9, 0.14); trunk.position.set(p[0], 0.45, p[1]); g.add(trunk);
    var leaf = new THREE.Mesh(new THREE.SphereGeometry(0.55, 10, 8), treeLeaf); leaf.position.set(p[0], 1.1, p[1]); g.add(leaf);
  });

  var roofLabel = textSprite(OFFICE.title, '#ffd479', 460, 110, 54); roofLabel.position.set(0, totalH + 1.4, -footD / 2 - 0.4); g.add(roofLabel);
  var subLabel = textSprite('总部 · 管理与研发', '#9fe8ff', 360, 68, 28); subLabel.position.set(0, totalH + 1.0, -footD / 2 - 0.4); g.add(subLabel);

  g.traverse(function (o) { if (o.isMesh) { o.castShadow = true; o.receiveShadow = true; } });
  scene.add(g);
  floorGroups['__office__'] = g;
}

/* ---------- 机器人 ---------- */
function buildRobot() {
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
  var beacon2 = new THREE.Mesh(new THREE.SphereGeometry(0.09, 10, 8), M(0xff2d2d, { emissive: 0xff2d2d, emissiveIntensity: 1.6 }));
  beacon2.position.set(0.55, 0.3, -0.5); root.add(beacon2);
  var ringMat = new THREE.MeshBasicMaterial({ color: 0x9e9e9e, transparent: true, opacity: 0.6, depthWrite: false, side: THREE.DoubleSide });
  var ring = new THREE.Mesh(new THREE.RingGeometry(0.3, 0.42, 28), ringMat); ring.rotation.x = -Math.PI / 2; ring.position.y = 0.025; root.add(ring);
  root.traverse(function (o) { if (o.isMesh && o !== ring) { o.castShadow = true; o.receiveShadow = false; } });
  root.scale.setScalar(1.2);
  scene.add(root);
  return { root: root, body: body, white: white, light: light, visor: visor, batMat: batMat, batG: batG, ringMat: ringMat, legs: legs, arms: arms,
    carton: carton, beacon: beacon2, yaw: 0, phase: Math.random() * 6, amp: 0, lastSt: -1, lastBat: -1, lastKey: '', pos: new THREE.Vector3(), lab: null };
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
function clearFX() {
  var i;
  for (i = 0; i < parts.length; i++) { parts[i].active = false; parts[i].sp.visible = false; }
  for (i = 0; i < rings.length; i++) { rings[i].active = false; rings[i].mesh.visible = false; }
}
function updateFX(dt) {
  var i, p;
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
  for (i = 0; i < allRobots.length; i++) {
    var rb = allRobots[i].rb;
    var vis = FX.on && rb.root.visible, st = rb.lastSt, q = rb.root.position;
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
  }
}

/* ---------- 组装所有建筑 + 所有机器人(扁平化,一个时间轴驱动) ---------- */
var labelsEl, listEl, evEl, infoEl;
labelsEl = document.getElementById('labels'); listEl = document.getElementById('rlist');
evEl = document.getElementById('evlist'); infoEl = document.getElementById('info');
var allRobots = [];      // [{key, idx, rb}]
var buildingKeysSorted = ORDER.slice();
(function () {
  // 真正的厂区总平面布局(不再一字排开):两排厂房分列主干道两侧,办公楼单独
  // 放在最左边、路边(像真实工厂的大门/行政楼和生产车间分开布置)。
  // 北排(+Z,离主干道远的一侧,入口朝南翻转朝向路):原材料仓库楼、冲压注塑
  // 车间楼、总装车间楼;南排(-Z,离主干道近的一侧,入口默认朝北朝向路):
  // 检测包装楼、成品仓库楼。生产流程箭头标签依然按原来的链路顺序标注,
  // 不受排布影响,只是空间上不再是一条直线。
  var rowHalf = 9.5;
  var layout = {
    raw_wh: { row: 'A', slot: 0 }, stamp_inject: { row: 'A', slot: 1 }, assembly: { row: 'A', slot: 2 },
    inspect_pack: { row: 'B', slot: 0 }, finished_wh: { row: 'B', slot: 1 },
  };
  var officeOffsetX = -2.2 * GAP;
  buildOfficeBuilding(officeOffsetX, 0);
  BUILDINGS.__office__ = { offsetX: officeOffsetX, offsetZ: 0 };

  buildingKeysSorted.forEach(function (key, i) {
    var L = layout[key];
    var offsetX = L.row === 'A' ? (L.slot - 1) * GAP : (L.slot - 0.5) * GAP;
    var offsetZ = L.row === 'A' ? rowHalf : -rowHalf;
    var flip = L.row === 'A';   // A 排在 +Z 一侧,入口要翻转朝向 -Z(主干道)
    BUILDINGS[key].nextKey = buildingKeysSorted[i + 1] || null;
    buildBuilding(key, offsetX, offsetZ, i + 1, flip);
    BUILDINGS[key].offsetX = offsetX; BUILDINGS[key].offsetZ = offsetZ;
  });
  buildingKeysSorted.forEach(function (key) {
    var info = BUILDINGS[key], ids = info.data.ids;
    info.robots = [];
    for (var i = 0; i < ids.length; i++) {
      var rb = buildRobot();
      var d = document.createElement('div'); d.className = 'rlab'; d.textContent = ids[i]; labelsEl.appendChild(d); rb.lab = d;
      info.robots.push(rb);
      allRobots.push({ key: key, idx: i, rb: rb });
    }
  });
})();
var N_TICKS = BUILDINGS[ORDER[0]].data.n;

/* ---------- 订单全流程追踪(可选,DATA.__orders__ 存在时才启用,见设计文档 0.22/0.23 节) ---------- */
var S_ORD = { track: -1, shipFired: -1 };
var orderDockWorld = null, officeLabelEl = null;
if (ORDERS) {
  var dkInfo = BUILDINGS[ORDERS.dock.key];
  orderDockWorld = new THREE.Vector3(dkInfo.offsetX + (ORDERS.dock.col - dkInfo.cx), 0.3, dkInfo.offsetZ + (ORDERS.dock.row - dkInfo.cz));

  officeLabelEl = document.createElement('div'); officeLabelEl.className = 'oblab';
  officeLabelEl.textContent = '订单看板'; officeLabelEl._hasData = false; labelsEl.appendChild(officeLabelEl);

  var pickEl = document.getElementById('orderpick');
  ORDERS.orders.forEach(function (o, idx) {
    var b = document.createElement('button'); b.dataset.idx = idx;
    b.textContent = (o.priority === 'rush' ? '⚡ ' : '') + o.id;
    if (o.priority === 'rush') b.classList.add('rush');
    b.onclick = function () {
      S_ORD.track = (S_ORD.track === idx ? -1 : idx); syncOrderPick();
      updateOrderInfo(clamp(Math.floor(S.T), 0, N_TICKS - 1));
    };
    pickEl.appendChild(b);
  });
}
function syncOrderPick() {
  if (!ORDERS) return;
  var btns = document.getElementById('orderpick').children;
  for (var i = 0; i < btns.length; i++) btns[i].classList.toggle('on', i === S_ORD.track);
}
function orderStageAt(o, k) {
  if (k < o.created_tick) return null;
  var evs = o.stage_events, cur = evs[0];
  for (var i = 0; i < evs.length; i++) { if (evs[i][0] <= k) cur = evs[i]; else break; }
  return { stage: cur[1], since: cur[0] };
}
function updateOrderInfo(k) {
  if (!ORDERS) return;
  var box = document.getElementById('orderinfo');
  var active = S_ORD.track >= 0 ? ORDERS.orders[S_ORD.track] : null;
  if (!active) {
    // 没手动选中时,看板默认显示"最新已下达、还没发完货"的订单
    for (var i = ORDERS.orders.length - 1; i >= 0; i--) {
      var st0 = orderStageAt(ORDERS.orders[i], k);
      if (st0 && st0.stage !== 'shipped') { active = ORDERS.orders[i]; break; }
    }
    if (!active && ORDERS.orders.length) active = ORDERS.orders[ORDERS.orders.length - 1];
  }
  if (!active) { box.innerHTML = '<div class="muted">还没有订单下达。</div>'; if (officeLabelEl) officeLabelEl._hasData = false; return; }
  var info = orderStageAt(active, k);
  var html, boardText;
  if (!info) {
    html = '<div class="muted">' + active.id + ' 还没下达(第 ' + active.created_tick + ' 步下达)。</div>';
    boardText = active.id + ' · 尚未下达';
  } else {
    var label = ORDERS.stage_labels[info.stage] || info.stage, elapsed = k - info.since;
    var rushTag = active.priority === 'rush' ? '<span class="rushtag">⚡ 加急</span>' : '';
    html = '<div><b>' + active.id + '</b> · 数量 ' + active.qty + rushTag + '</div>' +
      '<div class="stage">' + label + '</div><div class="muted">本阶段已耗时 ' + elapsed + ' 步</div>';
    if (info.stage === 'production' && active.fifo_start !== null) {
      var recv = ORDERS.cum_received_hist[k] || 0, got = clamp(recv - active.fifo_start, 0, active.qty);
      var pct = Math.round(got / active.qty * 100);
      html += '<div class="bar"><u style="width:' + pct + '%"></u></div><div class="muted">已入库 ' + got + ' / ' + active.qty + '(跨厂区流转,近似进度)</div>';
      if (got < active.qty) {
        var ahead = 0;
        for (var ai = 0; ai < ORDERS.orders.length; ai++) {
          var ao = ORDERS.orders[ai];
          if (ao !== active && ao.fifo_start !== null && ao.fifo_start < active.fifo_start) {
            var aInfo = orderStageAt(ao, k);
            if (aInfo && (aInfo.stage === 'production')) ahead++;
          }
        }
        html += '<div class="muted">前面还有 ' + ahead + ' 张订单的占位还没满足(生产排队中)</div>';
      }
    } else if (info.stage === 'shipped' || active.shipped_qty > 0) {
      html += '<div class="muted">已发货 ' + active.shipped_qty + ' / ' + active.qty + '</div>';
    }
    boardText = active.id + ' · ' + label + ' · 已耗时' + elapsed + '步';
  }
  html += '<div class="muted" style="margin-top:6px;font-size:11px">' + ORDERS.note + '</div>';
  box.innerHTML = html;
  if (officeLabelEl) { officeLabelEl._hasData = true; officeLabelEl.textContent = '📋 ' + boardText; }
}
function checkShipFlash(k) {
  if (!ORDERS || !orderDockWorld) return;
  if (k < S_ORD.shipFired) S_ORD.shipFired = k - 1;
  var evs = ORDERS.ship_events;
  for (var i = 0; i < evs.length; i++) { var t = evs[i][0]; if (t > S_ORD.shipFired && t <= k) fxRing(orderDockWorld, 0x46c47d); }
  S_ORD.shipFired = k;
}

/* ---------- 每帧更新 ---------- */
var tmpA = new THREE.Vector3(), tmpB = new THREE.Vector3();
function robotTarget(info, i, k, out) {
  var fr = info.data.frames[k], o = i * 6, r = fr[o + 1], c = fr[o + 2];
  out.set(info.offsetX + (c - info.cx), 0, info.offsetZ + (r - info.cz));
  return out;
}
function updateAndon(k) {
  for (var i = 0; i < andonTowers.length; i++) {
    var at = andonTowers[i], arr = BUILDINGS[at.key].data.station_running[at.stationId];
    var running = arr && arr[k] === 1;
    for (var bi = 0; bi < 3; bi++) {
      var on = running ? bi === 2 : bi === 0;   // 运行中亮绿灯,否则亮红灯(空闲/缺料等待)
      at.bulbs[bi].material.emissiveIntensity = on ? 1.3 : 0.12;
    }
  }
}
function updateQcRings(k, clock) {
  for (var i = 0; i < qcRings.length; i++) {
    var q = qcRings[i], arr = BUILDINGS[q.key].data.station_running[q.stationId];
    var running = arr && arr[k] === 1;
    var sc = running ? (1 + 0.15 * Math.sin(clock * 6)) : 1;
    q.ring.scale.set(sc, sc, 1); q.ring.rotation.z = clock * 0.6;
    q.mat.opacity = running ? 0.85 : 0.3;
    q.mat.emissiveIntensity = running ? 1.1 : 0.25;
  }
}
function updateScene(T, dt, clock) {
  var k = clamp(Math.floor(T), 0, N_TICKS - 1), k2 = Math.min(k + 1, N_TICKS - 1), f = k2 === k ? 0 : T - k;
  for (var bi2 = 0; bi2 < beacons.length; bi2++) {
    beacons[bi2].material.emissiveIntensity = 0.5 + 0.9 * Math.max(0, Math.sin(clock * 2.4 + bi2));
  }
  for (var bidx = 0; bidx < buildingKeysSorted.length; bidx++) {
    var key = buildingKeysSorted[bidx], info = BUILDINGS[key];
    for (var i = 0; i < info.robots.length; i++) {
      var rb = info.robots[i], fr = info.data.frames[k], fr2 = info.data.frames[k2], o = i * 6;
      var st = fr[o + 3], st2 = fr2[o + 3], flags = fr[o + 4];
      robotTarget(info, i, k, tmpA); robotTarget(info, i, k2, tmpB);
      var dx = tmpB.x - tmpA.x, dz = tmpB.z - tmpA.z, dxz = Math.sqrt(dx * dx + dz * dz);
      var jump = dxz > 2.6;
      if (jump) rb.pos.copy(f < 0.5 ? tmpA : tmpB); else rb.pos.lerpVectors(tmpA, tmpB, f);
      rb.root.position.copy(rb.pos);
      var moving = !jump && dxz > 0.02 && st2 === 1 && S.playing;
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
      rb.root.visible = !(S.cam === 2 && S.followKey === key && S.followIdx === i);
    }
  }
  updateAndon(k);
  updateQcRings(k, clock);
}

/* ---------- 相机 ---------- */
var orb = { theta: 0.72, phi: 1.12, r: Math.max(66, totalWidth * 0.58), target: new THREE.Vector3(0, 3.6, 0) };
var tgtGoal = new THREE.Vector3(0, 3.6, 0);
function applyCam() {
  var sp = Math.sin(orb.phi);
  cam.position.set(orb.target.x + orb.r * sp * Math.sin(orb.theta), orb.target.y + orb.r * Math.cos(orb.phi), orb.target.z + orb.r * sp * Math.cos(orb.theta));
  cam.lookAt(orb.target);
}
function resize() {
  var w = host.clientWidth || window.innerWidth || 800, h = host.clientHeight || window.innerHeight || 600;
  renderer.setSize(w, h); cam.aspect = w / h; cam.updateProjectionMatrix();
}
function pan(dx, dy) {
  var sc2 = orb.r * 0.0016;
  orb.target.x += -Math.cos(orb.theta) * dx * sc2 + (-Math.sin(orb.theta)) * dy * sc2;
  orb.target.z += Math.sin(orb.theta) * dx * sc2 + (-Math.cos(orb.theta)) * dy * sc2;
  tgtGoal.copy(orb.target); setFollow(null, -1);
}
function flyTo(key) {
  if (key === '__office__') {
    var o = BUILDINGS.__office__;
    tgtGoal.set(o.offsetX, 3.2, o.offsetZ + 2); orb.r = 20;
    return;
  }
  var info = BUILDINGS[key];
  tgtGoal.set(info.offsetX, 2.6, info.offsetZ + 1.5);
  orb.r = Math.max(info.cols, info.rows) * 1.5 + 8;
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
cv.addEventListener('wheel', function (e) { e.preventDefault(); orb.r = clamp(orb.r * Math.exp(e.deltaY * 0.0012), 6, Math.max(170, totalWidth * 2)); }, { passive: false });
var ray = new THREE.Raycaster(), mouse = new THREE.Vector2();
function pick(e) {
  var rect = cv.getBoundingClientRect();
  mouse.x = ((e.clientX - rect.left) / rect.width) * 2 - 1; mouse.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
  ray.setFromCamera(mouse, cam);
  var roots = allRobots.filter(function (e2) { return e2.rb.root.visible; }).map(function (e2) { return e2.rb.root; });
  var hits = ray.intersectObjects(roots, true);
  if (hits.length) {
    var o = hits[0].object;
    while (o && !o.userData.ai) o = o.parent;
    if (o) { setFollow(o.userData.key, o.userData.idx); return; }
  }
  setFollow(null, -1);
}
allRobots.forEach(function (e) { e.rb.root.userData = { ai: true, key: e.key, idx: e.idx }; });

/* ---------- 界面 ---------- */
function syncCam() {
  var bs = document.querySelectorAll('#cams button');
  for (var i = 0; i < bs.length; i++) bs[i].classList.toggle('on', +bs[i].getAttribute('data-c') === S.cam);
}
function curFollowRobot() {
  if (!S.followKey || S.followIdx < 0) return null;
  var info = BUILDINGS[S.followKey]; return info.robots[S.followIdx];
}
function setCamMode(m) {
  if (m > 0 && !S.followKey) {
    var k = clamp(Math.floor(S.T), 0, N_TICKS - 1), pickE = allRobots[0];
    for (var i = 0; i < allRobots.length; i++) {
      var e = allRobots[i], fr = BUILDINGS[e.key].data.frames[k], st = fr[e.idx * 6 + 3];
      if (st === 1) { pickE = e; break; }
    }
    if (pickE) setFollow(pickE.key, pickE.idx);
  }
  if (m === 0 && S.cam !== 0) {
    orb.target.copy(camLookCur); tgtGoal.copy(camLookCur);
    var dx = cam.position.x - orb.target.x, dy = cam.position.y - orb.target.y, dz = cam.position.z - orb.target.z;
    var rl = Math.sqrt(dx * dx + dy * dy + dz * dz) || 10;
    orb.theta = Math.atan2(dx, dz); orb.phi = clamp(Math.acos(clamp(dy / rl, -1, 1)), 0.12, 1.52); orb.r = clamp(rl * 3.5, 12, 60);
  }
  S.cam = m; S.camReset = true;
  var fov = m === 2 ? 72 : 45;
  if (cam.fov !== fov) { cam.fov = fov; cam.updateProjectionMatrix(); }
  syncCam();
}
function setFollow(key, idx) {
  S.followKey = key; S.followIdx = idx;
  if (!key) { if (S.cam !== 0) setCamMode(0); tgtGoal.set(0, 3.6, 0); }
  else if (S.cam !== 0) S.camReset = true;
  syncInfo(); S.lastK = -1;
}
function robotText(key, i, k) {
  var fr = BUILDINGS[key].data.frames[k], o = i * 6;
  return { st: fr[o + 3], flags: fr[o + 4], bat: fr[o + 5] };
}
function syncInfo() {
  if (!S.followKey) { infoEl.innerHTML = '<span class="muted">点击场景里的机器人或右侧列表,可以跟随查看</span>'; return; }
  var d = robotText(S.followKey, S.followIdx, clamp(Math.floor(S.T), 0, N_TICKS - 1));
  var title = BUILDINGS[S.followKey].data.title, rid = BUILDINGS[S.followKey].data.ids[S.followIdx];
  infoEl.innerHTML = '<b>' + rid + '</b> · ' + title + ' · <span style="color:' + STATE_CSS[d.st] + '">' + STATES[d.st] + '</span> · 电量 ' + d.bat + '%' +
    (d.flags & 1 ? ' · 携货' : '') + (d.flags & 2 ? ' · 再平衡中' : '') + (d.flags & 4 ? ' · 前往充电' : '') +
    ' <a href="#" id="unf">取消跟随</a>';
  var u = $('unf'); if (u) u.onclick = function (e) { e.preventDefault(); setFollow(null, -1); };
}
function refreshTick(k) {
  var html = '', nStr = 0, done = 0, pend = 0;
  buildingKeysSorted.forEach(function (key) {
    var info = BUILDINGS[key], ids = info.data.ids, m = info.data.meta[k];
    done += m[0]; pend += m[1];
    for (var i = 0; i < ids.length; i++) {
      var d = robotText(key, i, k);
      if (d.st === 7) nStr++;
      html += '<div class="rrow' + (key === S.followKey && i === S.followIdx ? ' sel' : '') + '" data-k="' + key + '" data-i="' + i + '"><i style="background:' + STATE_CSS[d.st] + '"></i><b>' + ids[i] + '</b><span class="bldg">' + info.data.title.slice(0, 2) + '</span><span class="st" style="color:' + STATE_CSS[d.st] + '">' + STATES[d.st] + '</span>' +
        '<em class="bat"><u style="width:' + d.bat + '%;background:' + (d.bat < 25 ? '#ff5a4d' : '#46c47d') + '"></u></em><small>' + d.bat + '%</small></div>';
    }
  });
  listEl.innerHTML = html;
  $('h-done').textContent = done; $('h-pend').textContent = pend;
  $('h-str').textContent = nStr; $('chip-str').className = 'chip' + (nStr ? ' alert' : '');
  var evs = evEl.children;
  for (var i2 = 0; i2 < evs.length; i2++) evs[i2].classList.toggle('past', +evs[i2].getAttribute('data-t') <= k);
  syncInfo();
  if (ORDERS) { $('h-queue').textContent = ORDERS.queue_depth_hist[k] || 0; }
  else { var cq = $('chip-queue'); if (cq) cq.style.display = 'none'; }
  updateOrderInfo(k);
  checkShipFlash(k);
}
function buildEvents() {
  var html = '', names = { strand: '抛锚', rescue: '救援', charge: '去充电' }, all = [];
  buildingKeysSorted.forEach(function (key) {
    (BUILDINGS[key].data.events || []).forEach(function (e) { all.push({ key: key, e: e }); });
  });
  all.sort(function (a, b) { return a.e.t - b.e.t; });
  all.forEach(function (item) {
    var e = item.e;
    if (S.onlyKey && e.type !== 'strand' && e.type !== 'rescue') return;
    html += '<div class="ev ' + e.type + '" data-t="' + e.t + '" data-k="' + item.key + '" data-r="' + e.robot + '"><b>' + names[e.type] + '</b><span class="tk">' + BUILDINGS[item.key].data.title.slice(0, 2) + ' · 第' + (e.t + 1) + '步</span><div>' + e.text + '</div></div>';
  });
  evEl.innerHTML = html || '<div class="muted" style="padding:8px">这段时间里没有抛锚/救援/充电事件</div>';
}
function applyXray() {
  slabMat.opacity = S.xray ? 0.4 : 0.97; slabMat.depthWrite = !S.xray; slabMat.needsUpdate = true;
  roofCapMat.opacity = S.xray ? 0.4 : 0.97; roofCapMat.needsUpdate = true;
  Object.keys(floorMats).forEach(function (kx) {
    var fm2 = floorMats[kx]; fm2.opacity = S.xray ? 0.68 : 1; fm2.transparent = S.xray; fm2.depthWrite = !S.xray; fm2.needsUpdate = true;
  });
}
function syncPlay() { $('play').textContent = S.playing ? '❚❚ 暂停' : '▶ 播放'; }

$('play').onclick = function () { if (!S.playing && S.T >= N_TICKS - 1) S.T = 0; S.playing = !S.playing; syncPlay(); };
$('slider').oninput = function () { S.T = +this.value; S.lastK = -1; };
$('speed').onchange = function () { S.speed = +this.value; };
$('xray').onchange = function () { S.xray = this.checked; applyXray(); };
$('loop').onchange = function () { S.loop = this.checked; };
$('shadow').onchange = function () { S.shadow = this.checked; sun.castShadow = S.shadow; };
$('fx').onchange = function () { FX.on = this.checked; if (!FX.on) clearFX(); };
$('cams').onclick = function (e) { var b = e.target.closest ? e.target.closest('button') : null; if (b) setCamMode(+b.getAttribute('data-c')); };
$('onlykey').onchange = function () { S.onlyKey = this.checked; buildEvents(); S.lastK = -1; };
$('bldgs').onclick = function (e) { var b = e.target.closest ? e.target.closest('button') : null; if (b) flyTo(b.getAttribute('data-k')); };
$('presets').onclick = function (e) {
  var b = e.target.closest ? e.target.closest('button') : null; if (!b) return;
  var p = b.getAttribute('data-p');
  if (p === 'iso') { orb.theta = 0.72; orb.phi = 1.12; orb.r = Math.max(66, totalWidth * 0.58); tgtGoal.set(0, 3.6, 0); }
  if (p === 'top') { orb.theta = 0.0; orb.phi = 0.14; orb.r = Math.max(74, totalWidth * 0.64); tgtGoal.set(0, 2, 0); }
  if (p === 'front') { orb.theta = 0.0; orb.phi = 1.4; orb.r = Math.max(70, totalWidth * 0.62); tgtGoal.set(0, 2.8, 0); }
  if (p === 'close') { orb.theta = 0.6; orb.phi = 1.1; orb.r = 14; }
  setFollow(null, -1); orb.target.copy(tgtGoal);
};
listEl.onclick = function (e) { var r = e.target.closest ? e.target.closest('.rrow') : null; if (r) setFollow(r.getAttribute('data-k'), +r.getAttribute('data-i')); };
evEl.onclick = function (e) {
  var r = e.target.closest ? e.target.closest('.ev') : null; if (!r) return;
  S.T = Math.max(0, +r.getAttribute('data-t') - 8); S.playing = true; syncPlay(); setFollow(r.getAttribute('data-k'), +r.getAttribute('data-r'));
};
window.addEventListener('resize', resize);
window.addEventListener('keydown', function (e) {
  if (e.target && (e.target.tagName === 'INPUT' || e.target.tagName === 'SELECT')) return;
  if (e.code === 'Space') { e.preventDefault(); $('play').onclick(); }
  else if (e.code === 'ArrowRight') { S.T = clamp(S.T + (e.shiftKey ? 10 : 1), 0, N_TICKS - 1); S.lastK = -1; }
  else if (e.code === 'ArrowLeft') { S.T = clamp(S.T - (e.shiftKey ? 10 : 1), 0, N_TICKS - 1); S.lastK = -1; }
  else if (e.code === 'Escape') setFollow(null, -1);
  else if (e.code === 'KeyV') setCamMode((S.cam + 1) % 3);
});

/* ---------- 主循环 ---------- */
var pv = new THREE.Vector3(), last = (typeof performance !== 'undefined' ? performance.now() : 0);
function updateLabels() {
  var w = host.clientWidth || 800, h = host.clientHeight || 600;
  for (var i = 0; i < allRobots.length; i++) {
    var e = allRobots[i], rb = e.rb, lab = rb.lab; if (!lab) continue;
    pv.copy(rb.root.position); pv.y += 2.1; pv.project(cam);
    var vis = rb.root.visible && pv.z < 1 && pv.z > -1;
    lab.style.display = vis ? 'block' : 'none';
    if (vis) {
      lab.style.transform = 'translate(' + Math.round((pv.x * 0.5 + 0.5) * w) + 'px,' + Math.round((-pv.y * 0.5 + 0.5) * h) + 'px) translate(-50%,-100%)';
      var k = clamp(Math.floor(S.T), 0, N_TICKS - 1), d = robotText(e.key, e.idx, k), key2 = d.st + ':' + d.bat + ':' + (e.key === S.followKey && e.idx === S.followIdx ? 1 : 0);
      if (rb.lastKey !== key2) {
        rb.lastKey = key2;
        lab.textContent = BUILDINGS[e.key].data.ids[e.idx] + ' ' + d.bat + '%' + (d.st === 7 ? ' 抛锚' : '');
        lab.style.borderColor = STATE_CSS[d.st]; lab.style.background = d.st === 7 ? 'rgba(160,30,30,.85)' : (e.key === S.followKey && e.idx === S.followIdx ? 'rgba(40,90,160,.9)' : 'rgba(14,20,32,.72)');
      }
    }
  }
  if (officeLabelEl) {
    var off = BUILDINGS.__office__;
    pv.set(off.offsetX, 3.6, off.offsetZ); pv.project(cam);
    var ovis = officeLabelEl._hasData && pv.z < 1 && pv.z > -1;
    officeLabelEl.style.display = ovis ? 'block' : 'none';
    if (ovis) {
      officeLabelEl.style.transform = 'translate(' + Math.round((pv.x * 0.5 + 0.5) * w) + 'px,' + Math.round((-pv.y * 0.5 + 0.5) * h) + 'px) translate(-50%,-140%)';
    }
  }
}
function frame(now) {
  var dt = Math.min(0.1, Math.max(0, (now - last) / 1000)); last = now;
  if (S.playing) {
    S.T += dt * TICK_RATE * S.speed;
    if (S.T >= N_TICKS - 1) { if (S.loop) S.T = 0; else { S.T = N_TICKS - 1; S.playing = false; syncPlay(); } }
  }
  var clock = now / 1000;
  FX.fresh = S.playing && Math.abs(S.T - FX.prevT) < 3; FX.prevT = S.T;
  updateScene(S.T, dt, clock);
  updateFX(dt);
  var followRb = curFollowRobot();
  if (followRb) { var p = followRb.root.position; tgtGoal.set(p.x, p.y + 0.9, p.z); }
  if (S.cam > 0 && followRb) {
    var rp = followRb.root.position;
    fwdV.set(Math.sin(followRb.yaw), 0, Math.cos(followRb.yaw));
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
  var k = clamp(Math.floor(S.T), 0, N_TICKS - 1);
  if (k !== S.lastK) { S.lastK = k; refreshTick(k); $('slider').value = k; $('tl').textContent = '第 ' + (k + 1) + ' / ' + N_TICKS + ' 步'; }
  renderer.render(scene, cam);
  updateLabels();
  requestAnimationFrame(frame);
}

/* ---------- 启动 ---------- */
$('slider').max = N_TICKS - 1; $('slider').value = 0;
var totalRobots = allRobots.length;
$('sumline').textContent = '六栋楼(含办公楼)共 ' + totalRobots + ' 台机器人 · ' + N_TICKS + ' 步 · 同一时间轴同步运行';
buildEvents();
resize(); applyXray();
$('xray').checked = S.xray; $('loop').checked = S.loop; $('shadow').checked = S.shadow; $('fx').checked = FX.on;
orb.target.copy(tgtGoal); applyCam();
updateScene(0, 0.016, 0); refreshTick(0); syncPlay();
window.__sceneDebug = { S: S, DATA: DATA, BUILDINGS: BUILDINGS, allRobots: allRobots, scene: scene, cam: cam, orb: orb, flyTo: flyTo, setFollow: setFollow, setCamMode: setCamMode, andonTowers: andonTowers };
requestAnimationFrame(frame);
/* ---------- 面板按需调出：默认全部收起，点顶部按钮切换 ---------- */
(function () {
  var BTN = ['tg-head', 'tg-side', 'tg-bar', 'tg-help', 'tg-orders'];
  var CLS = { 'tg-head': 'nohead', 'tg-side': 'noside2', 'tg-bar': 'nobar', 'tg-help': 'nohelp', 'tg-orders': 'noorders' };
  if (!ORDERS) {
    var ob = document.getElementById('tg-orders');
    if (ob) ob.style.display = 'none';
    document.body.classList.add('noorders');
    BTN = BTN.filter(function (id) { return id !== 'tg-orders'; });
  }
  function sync(id) {
    var b = document.getElementById(id);
    var shown = !document.body.classList.contains(CLS[id]);
    b.classList.toggle('on', shown);
  }
  BTN.forEach(function (id) {
    // 默认全部收起
    document.body.classList.add(CLS[id]);
    var b = document.getElementById(id);
    b.onclick = function () {
      document.body.classList.toggle(CLS[id]);
      sync(id);
      setTimeout(resize, 50);
    };
    sync(id);
  });
})();
})();
