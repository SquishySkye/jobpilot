// Bühne für das VRM-Maskottchen von Jobpilot.
//
// Python entscheidet, WAS die Figur tut (gui_woelfchen.py im Programm, maskottchen.py auf dem
// Desktop) und schickt dazu laufend einen Zustand:
//   {type:"state", x, ground, facing, pose, mood, speed, lift, point:[px,py]|null, hangY}
//     x/ground: Fußpunkt in px (Mitte der Figur, Bodenlinie), facing ±1 (Blick-/Laufrichtung)
//     pose: "" (stehen) | "walk" | "sit" | "sleep" | "hang" | "yawn" | "cheer" | "wave" | "talk"
//     height (optional): Figurhöhe in px – groß = nah dran (nur der Oberkörper ist im Bild)
//     lean (optional): seitliches Hereinlehnen in Grad (beim Hereinschauen vom Rand)
//     look (optional): [px,py] Blickziel (z. B. Menüelement unter der Maus), sonst schaut sie zu dir
//     gaze (optional): "viewer" = dich anschauen (beim Reden), auch wenn sie gerade auf etwas zeigt
//     quality (optional): "high" | "low" – Renderauflösung/Bildrate (low = ruhig im Hintergrund)
//     boxEvery (optional): Umriss nur jedes n-te Bild melden (1 = jedes Bild, während eines Auftritts)
// Diese Seite macht daraus Bewegungsclips (avatar.js/animation.js aus dem Desktop-Begleiter,
// Motion-Capture), Gesichtsausdruck, Blick und Zeigen per Arm-IK. Zurück meldet sie alle
// 150 ms das Rechteck um die Figur und die Kopfposition (für Sprechblase und Mausberührung).
// Weitere Nachrichten: {type:"config", height} (Figurhöhe px), {type:"pause", on}.

import * as THREE from "three";
import { Animator, ClipLibrary } from "./animation.js";
import { Avatar } from "./avatar.js";

const post = (msg) => {
  try { window.webkit.messageHandlers.jobpilot.postMessage(msg); } catch { console.log(JSON.stringify(msg)); }
};
window.addEventListener("error", (e) => post({ type: "log", msg: `${e.message} @${e.filename}:${e.lineno}` }));

const canvas = document.getElementById("stage");
const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true, premultipliedAlpha: true });
renderer.setClearColor(0x000000, 0);
// Renderauflösung: vorn volle Auflösung, im Hintergrund (gedämpft hinter den Karten) 2/3 davon –
// die Leinwand ist fensterbreit (bei 4K ~8 Mio. Pixel mit Kantenglättung), das spart viel GPU-Arbeit.
// Python wählt per state.quality ("high"|"low"); gewechselt wird erst im nächsten Bild direkt vor
// dem Zeichnen (eine Größenänderung leert die Leinwand – außerhalb des Bildes blitzte sie sonst leer).
const QUALITY = { high: 1, low: 0.67 };
let quality = "high";
renderer.setPixelRatio(window.devicePixelRatio);
renderer.setSize(innerWidth, innerHeight, false);
function applyQuality() {
  const wanted = state.quality in QUALITY ? state.quality : "high";
  if (wanted === quality) return;
  quality = wanted;
  renderer.setPixelRatio(window.devicePixelRatio * QUALITY[quality]);
  renderer.setSize(innerWidth, innerHeight, false);
}

const scene = new THREE.Scene();
const camera = new THREE.OrthographicCamera(0, 1, 0, -1, 0.1, 100);   // Meter, aus px umgerechnet
camera.position.set(0, 0, 20);
const sun = new THREE.DirectionalLight(0xffffff, Math.PI * 0.95);
sun.position.set(0.4, 1.0, 1.2).normalize();
scene.add(sun);
scene.add(new THREE.AmbientLight(0xffffff, 0.4));

const avatar = new Avatar(scene);
window.__stage = { avatar, get animator() { return animator; }, get pxPerM() { return pxPerM; }, get state() { return state; } };                      // Fehlersuche (Messungen aus Python per evaluate_javascript)
const clips = new ClipLibrary();
const animator = new Animator(clips);
const SIT = { hold: 0.95, end: 2.45 };            // Zeiten im Clip "floor_sit" (wie im Begleiter)
let heightPx = 200, pxPerM = 200, paused = false;
let state = { x: innerWidth / 2, ground: innerHeight - 10, facing: -1, pose: "", mood: "happy", speed: 0,
              lift: 0, point: null, hangY: 8 };
let pose = "", poseTime = 0, standUp = 0, resetPending = false;
let boxCountdown = 0;                             // Bilder bis zur nächsten Umriss-Meldung (state.boxEvery)         // standUp > 0: steht gerade vom Boden auf

const toWorld = (x, y, z = 0) => new THREE.Vector3(x / pxPerM, -y / pxPerM, z);
const toScreen = (v) => ({ x: v.x * pxPerM, y: -v.y * pxPerM });
function updateCamera() {
  pxPerM = heightPx / avatar.height;
  camera.left = 0; camera.right = innerWidth / pxPerM;
  camera.top = 0; camera.bottom = -innerHeight / pxPerM;
  camera.updateProjectionMatrix();
}
window.addEventListener("resize", () => { renderer.setSize(innerWidth, innerHeight, false); updateCamera(); });

window.jobpilot = {
  receive(msg) {
    if (msg.type === "state") {
      if (msg.pose !== state.pose && (state.pose === "sit" || state.pose === "sleep")
          && msg.pose !== "sit" && msg.pose !== "sleep") standUp = SIT.end - SIT.hold;   // erst aufstehen
      state = { ...state, ...msg };
      if (msg.height && Math.abs(msg.height - heightPx) > 0.5 && avatar.vrm) {
        heightPx = msg.height;                     // Größe wechselt (nur während sie unsichtbar ist)
        updateCamera();
      }
      if (msg.reset && avatar.vrm) resetPending = true;   // neuer Auftritt: Haare in Ruhe starten
    } else if (msg.type === "config") {
      heightPx = msg.height || heightPx;
      if (avatar.vrm) updateCamera();
    } else if (msg.type === "pause") paused = !!msg.on;
    else if (msg.type === "jitter") {            // Messung: wie unruhig sind die Haarspitzen?
      jitter = msg.on ? { frames: 0, sum: 0, max: 0, worst: "", prev: new Map(), dts: [] } : null;
      if (!msg.on) post({ type: "jitter", ...lastJitter });
    } else if (msg.type === "capture") {         // Fehlersuche: aufeinanderfolgende Bilder als Streifen
      capture = { left: msg.frames || 24, n: msg.frames || 24, rect: msg.rect, i: 0, strip: null };
    } else if (msg.type === "debug") {                 // Fehlersuche: Federglieder unter dem Boden?
      const floor = avatar._springFloorY;
      const below = [];
      for (const j of avatar.vrm?.springBoneManager?.joints ?? []) {
        const tip = j._initialLocalChildPosition.clone().applyMatrix4(j.bone.matrixWorld);
        if (floor != null && tip.y < floor) below.push(`${j.bone.name}:${(floor - tip.y).toFixed(3)}`);
      }
      post({ type: "debug", floor, below: below.slice(0, 20), count: below.length });
    }
  },
};

// --- Zustand -> Clip --------------------------------------------------------------------------
// Gesicht: im Normalfall neutral (offene Augen, Blinzeln). "happy" kneift bei VRoid-Modellen die
// Augen zu ^^ zusammen und schaltet das Blinzeln ab – nur kurz beim Streicheln/Jubeln.
const EMOTION = { happy: "neutral", remind: "neutral", pet: "happy", celebrate: "excited", comfort: "sad",
                  cheer: "excited", yawn: "sleeping", sleep: "sleeping" };

let TURN = 2.6;                                     // Drehtempo im Stand (1/s), siehe ground()
function spec(dt) {
  const s = state;
  // Drehen beim Stehen langsam (turnSpeed): Nach dem Laufen dreht sie sich von der Seite (±75°)
  // zurück nach vorn – schnell schleuderte das die Haare einmal nach oben.
  const ground = (facing, extra = {}) => ({ anchor: "ground", rot: [0, facing, 0], turnSpeed: TURN, ...extra });
  // leicht in Blickrichtung gedreht, sonst zu uns; schaut sie auf ein Menüelement, etwas mehr
  const towardViewer = s.facing * (s.look ? 16 : 8);
  if (standUp > 0) {                               // Sitz-Clip vom Halten bis zum Stehen weiterspielen
    standUp -= dt * 1.15;
    const time = SIT.end - Math.max(0, standUp);
    return { clip: "floor_sit", time, fade: 0.25, floorSeat: 1, legsOut: 0, handsOnFloor: 0,
             ...ground(towardViewer, { hipClear: 0.12, turnSpeed: 0.5 }) };
  }
  switch (s.pose) {
    case "walk":
      // Abspielrate an die Laufgeschwindigkeit koppeln (Füße rutschen sonst)
      return { clip: "walk", rate: Math.max(0.5, Math.min(1.6, s.speed / (heightPx * 0.55))), fade: 0.3,
               ...ground(s.facing * 70, { turnSpeed: 4 }) };
    case "sit": case "sleep": {
      const time = Math.min(poseTime, SIT.hold);
      const k = (a, b) => Math.min(1, Math.max(0, (poseTime - a) / b));
      const legsOut = k(1.0, 1.4), handsOnFloor = k(0.7, 0.8);
      const result = { clip: "floor_sit", time, fade: 0.3, floorSeat: 1, legsOut, handsOnFloor,
                       backLean: 12 * handsOnFloor, hipClear: 0.12, turnSpeed: 0.5, breathe: 1.5,
                       ...ground(towardViewer) };
      if (s.pose === "sleep") Object.assign(result, { doze: k(1.0, 2.5), noLook: poseTime > 2, breathe: 2.2,
                                                      sleeping: true });
      return result;
    }
    case "hang": {
      const reach = heightPx * 0.17;               // Hände etwas auseinander an der Kante
      const hand = (dx) => toWorld(s.x + dx, s.hangY);
      return { clip: "hang", rate: 0.7, fade: 0.5, anchor: "hands", lift: -0.04, anchorRate: 5, rot: [0, 0, 0],
               turnSpeed: 2.5, ik: { left: hand(reach * 0.5), right: hand(-reach * 0.5), elbowsOut: true,
                                     weight: 1, pole: toWorld(s.x, s.hangY + heightPx, 0.3) } };
    }
    case "yawn": return { clip: "stretch", fade: 0.4, ...ground(0), noLook: true };
    case "cheer": return { clip: "gen_claps_her_hands_excitedly_42884", fade: 0.25, ...ground(0) };
    case "wave": return { clip: "greeting", fade: 0.3, ...ground(towardViewer), lean: leanOf(s) };
    case "talk": return { clip: "idle_talk", fade: 0.4, ...ground(towardViewer), lean: leanOf(s) };
    default: {
      if (s.lift > 2) return { clip: "jump_air", fade: 0.15, ...ground(towardViewer) };   // Sprung/Fall
      const result = { clip: "idle", fade: 0.4, ...ground(s.point ? s.facing * 18 : towardViewer),
                       lean: leanOf(s) };
      return result;
    }
  }
}

// Neigung: bei VRM 0.x wirken die Zusatzdrehungen gespiegelt (Achsen um 180° gedreht)
const leanOf = (s) => (s.lean || 0) * (avatar.isVrm0 ? -1 : 1);

// Zeigen wie ein Mensch: Arm in Richtung des Ziels, Ellbogen leicht gebeugt (nicht durchgedrückt)
// und nach außen-unten; die Hand richtet danach den Zeigefinger genau aufs Ziel (avatar._pointHand).
// Ziel in der Bildebene (z wie die Schulter) – die Kamera ist orthografisch, so trifft die
// Fingerlinie auf dem Bildschirm genau die Stelle.
let armLength = 0.5;
function pointIK([px, py]) {
  const left = px > state.x;                       // Ziel rechts -> linke Hand (Figur schaut zu uns)
  const side = left ? "left" : "right";
  const shoulder = avatar.bonePosition(`${side}UpperArm`);
  if (!shoulder) return null;
  const goal = toWorld(px, py, shoulder.z);
  const dist = goal.distanceTo(shoulder);
  const dir = goal.clone().sub(shoulder).normalize();
  // Hand nicht aufs Ziel legen (wirkte wie Antippen): bei nahen Zielen davor stehen bleiben.
  // Ein Stück nach vorn (zu dir) – sonst läge der Arm genau in der Körperebene und wirkte steif.
  const reach = Math.min(armLength * 0.86, dist * 0.7);
  const hand = shoulder.clone().add(dir.multiplyScalar(reach)).add(new THREE.Vector3(0, 0, armLength * 0.18));
  const out = left ? 1 : -1;
  // Ellbogen knickt vor allem nach hinten (in die Tiefe): auf dem Bildschirm bleibt der Arm so
  // fast eine Linie zum Ziel, wirkt aber nicht durchgedrückt
  const pole = shoulder.clone().add(new THREE.Vector3(out * 0.12, -0.15, -0.5));
  return { [side]: hand, pole, weight: 1, point: { side, target: goal } };
}

// --- Hauptschleife ----------------------------------------------------------------------------
let last = performance.now();
// Weiche Übergänge gegen Zucken: Zeigearm blendet ein/aus (statt in einem Bild hochzuschnellen),
// der Blick (Augen + Kopf) gleitet zum neuen Ziel (die Augen sprangen sonst bei jedem Zielwechsel).
let pointW = 0, lastPoint = null;
// Messung des Haarzuckens (nur auf Anfrage): zweite Ableitung der Spitzenpositionen relativ zum
// Kopf/Körper – ruhiges Pendeln ergibt kleine Werte, Springen von Bild zu Bild große.
let jitter = null, lastJitter = {}, capture = null;
const DEG2 = Math.PI / 180;
function captureFrame() {
  if (!capture) return;
  const [x, y, w, h] = capture.rect, ratio = renderer.getPixelRatio();
  if (!capture.strip) {
    capture.strip = document.createElement("canvas");
    capture.strip.width = w * capture.n; capture.strip.height = h;
  }
  capture.strip.getContext("2d").drawImage(canvas, x * ratio, y * ratio, w * ratio, h * ratio, capture.i * w, 0, w, h);
  capture.i++;
  if (--capture.left <= 0) {
    post({ type: "capture", url: capture.strip.toDataURL("image/png") });
    capture = null;
  }
}
const lastQ = {};
function boneSpeed(name) {                         // Drehung des ECHTEN Knochens seit dem letzten Bild (Grad)
  const node = avatar.vrm.humanoid.getRawBoneNode(name);
  if (!node) return 0;
  const q = node.getWorldQuaternion(new THREE.Quaternion());
  const d = lastQ[name] ? 2 * Math.acos(Math.min(1, Math.abs(lastQ[name].dot(q)))) / DEG2 : 0;
  lastQ[name] = q;
  return d;
}
const headSpeed = () => `${boneSpeed("head").toFixed(1)}/${boneSpeed("upperChest").toFixed(1)}/${boneSpeed("neck").toFixed(1)}`;
function measureJitter(dt) {
  const hips = avatar.bones.hips;
  if (!jitter || !hips) return;
  avatar.vrm.scene.updateMatrixWorld(true);      // so messen, wie gleich gezeichnet wird
  const inv = hips.matrixWorld.clone().invert();
  let sum = 0, n = 0;
  for (const j of avatar.vrm.springBoneManager.joints) {
    const tip = j._initialLocalChildPosition.clone().applyMatrix4(j.bone.matrixWorld).applyMatrix4(inv);
    const hist = jitter.prev.get(j) || [];
    if (hist.length === 2) {
      const a = tip.clone().addScaledVector(hist[1], -2).add(hist[0]).length() * 1000;   // mm
      sum += a; n++;
      jitter.per ??= new Map();
      jitter.per.set(j.bone.name, (jitter.per.get(j.bone.name) || 0) + a);
      if (a > jitter.max) { jitter.max = a; jitter.worst = j.bone.name; }
    }
    jitter.prev.set(j, [hist[1] || tip, tip]);
  }
  // Körper selbst: Kopf/Brust relativ zur Hüfte und die Hüfte in der Welt (zweite Ableitung, mm)
  for (const [key, node, space] of [["head", avatar.bones.head, inv], ["chest", avatar.bones.chest || avatar.bones.spine, inv],
                                    ["hipsWorld", hips, null]]) {
    if (!node) continue;
    const p = node.getWorldPosition(new THREE.Vector3());
    if (space) p.applyMatrix4(space);
    const hist = jitter.prev.get(key) || [];
    if (hist.length === 2) jitter[key] = (jitter[key] || 0) + p.clone().addScaledVector(hist[1], -2).add(hist[0]).length() * 1000;
    jitter.prev.set(key, [hist[1] || p, p]);
  }
  // Drehung von Kopf/Hals/Brust: Winkelbeschleunigung (Grad pro Bild²) – ruckt der Kopf?
  for (const name of ["head", "neck", "chest", "spine", "hips"]) {
    const node = avatar.bones[name];
    if (!node) continue;
    const q = node.getWorldQuaternion(new THREE.Quaternion());
    const key = "rot_" + name, hist = jitter.prev.get(key) || [];
    if (hist.length === 2) {
      const w1 = hist[0].clone().invert().multiply(hist[1]), w2 = hist[1].clone().invert().multiply(q);
      const d = 2 * Math.acos(Math.min(1, Math.abs(w1.clone().invert().multiply(w2).w))) / DEG2;
      jitter[key] = (jitter[key] || 0) + d;
    }
    jitter.prev.set(key, [hist[1] || q, q]);
  }
  jitter.frames++;
  jitter.sum += n ? sum / n : 0;
  const hp = hips.getWorldPosition(new THREE.Vector3());
  (jitter.series ??= []).push(`${(n ? sum / n : 0).toFixed(1)}${state.pose ? state.pose[0] : "-"}${state.point ? "p" : ""}` +
    `@${(hp.x * 100).toFixed(0)},${(hp.y * 100).toFixed(0)},${(hp.z * 100).toFixed(0)}` +
    `r${(avatar.root.rotation.y / DEG2).toFixed(0)}h${headSpeed()}`);
  jitter.dts.push(dt);
  lastJitter = { frames: jitter.frames, mean: jitter.sum / Math.max(1, jitter.frames), max: jitter.max,
                 worst: jitter.worst, dtMean: jitter.dts.reduce((a, b) => a + b, 0) / jitter.dts.length,
                 dtMax: Math.max(...jitter.dts),
                 rot: ["head", "neck", "chest", "spine", "hips"].map((k) => `${k}:${((jitter["rot_" + k] || 0) / jitter.frames).toFixed(3)}`),
                 body: ["head", "chest", "hipsWorld"].map((k) => `${k}:${((jitter[k] || 0) / jitter.frames).toFixed(2)}`),
                 series: (jitter.series || []).join(" "),
                 top: [...(jitter.per || new Map())].sort((x, y) => y[1] - x[1]).slice(0, 10)
                   .map(([name, total]) => `${name}:${(total / jitter.frames).toFixed(1)}`) };
}
const lookDir = new THREE.Vector3(0, 0, 1);
function frame(now) {
  requestAnimationFrame(frame);
  if (paused || !avatar.vrm) { last = now; return; }
  // 60 Bilder/s (auch auf 120/144-Hz-Bildschirmen nicht mehr – schont die Grafikkarte); steht sie
  // ruhig im Hintergrund, reichen 30 (Atmen und Blick bleiben flüssig genug, halbe Last)
  const fps = state.quality === "low" && state.pose !== "walk" ? 30 : 60;
  if (now - last < 1000 / fps - 2) return;
  const dt = Math.min(0.05, (now - last) / 1000);
  last = now;
  if (state.pose !== pose) { pose = state.pose; poseTime = 0; }
  poseTime += dt;
  const sp = spec(dt);
  if (state.point) lastPoint = state.point;
  pointW += ((state.point ? 1 : 0) - pointW) * (1 - Math.exp(-dt * 5));
  if (pointW > 0.02 && lastPoint && !sp.ik) {      // Zeigen über jede Pose legen, weich gewichtet
    const ik = pointIK(lastPoint);
    if (ik) sp.ik = { ...ik, weight: pointW };
  }
  avatar.setEmotion(EMOTION[state.pose] || EMOTION[state.mood] || "neutral");
  const contact = state.pose === "hang" ? toWorld(state.x, state.hangY) : toWorld(state.x, state.ground - (state.lift || 0));
  animator.update(sp, dt);
  avatar.applyClip(animator.sample(Object.keys(avatar.animBones)), sp, contact, dt);
  if (resetPending) {                              // erst nach dem Setzen der neuen Pose zurücksetzen
    resetPending = false;
    avatar.vrm.scene.updateMatrixWorld(true);
    avatar.resetSprings();
  }
  const head = avatar.bonePosition("head");
  let goal;
  if (state.gaze === "viewer") goal = new THREE.Vector3(head.x, head.y, 30);     // redet mit dir
  else if (state.point) goal = toWorld(state.point[0], state.point[1], 0.5);     // aufs Zeigeziel
  else if (state.look) goal = toWorld(state.look[0], state.look[1], 0.6);        // aufs Menüelement
  else goal = new THREE.Vector3(head.x, head.y, 30);                              // zu dir schauen
  lookDir.lerp(goal.sub(head).normalize(), 1 - Math.exp(-dt * 4)).normalize();
  avatar.lookAt(head.clone().add(lookDir.clone().multiplyScalar(5)));
  avatar.update(dt);
  measureJitter(dt);
  applyQuality();
  renderer.render(scene, camera);
  captureFrame();
  // Umriss melden: während eines Auftritts jedes Bild (Dialogfeld und Herzchen folgen ihr damit
  // flüssig), im Hintergrund nur ab und zu (state.boxEvery) – jede Meldung ist ein Aufruf nach Python
  if (--boxCountdown <= 0) {
    boxCountdown = state.boxEvery || 1;
    const box = avatar.screenBox(toScreen);
    if (box) post({ type: "box", x1: box.x1, y1: box.y1, x2: box.x2, y2: box.y2, head: [box.head.x, box.head.y] });
  }
}

(async () => {
  try {
    await Promise.all([avatar.load("./model.vrm"), clips.load("./animations")]);
    avatar.setBlinkExpression("auto");
    const a = avatar.bonePosition("leftUpperArm"), b = avatar.bonePosition("leftLowerArm"),
          c = avatar.bonePosition("leftHand");
    if (a && b && c) armLength = a.distanceTo(b) + b.distanceTo(c);
    updateCamera();
    post({ type: "ready", height: avatar.height });
    requestAnimationFrame(frame);
  } catch (err) {
    post({ type: "error", msg: String(err && err.stack || err) });
  }
})();
