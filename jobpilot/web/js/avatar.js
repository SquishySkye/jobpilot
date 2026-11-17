// Avatar: lädt das VRM-Modell und bewegt es prozedural (ohne Animationsdateien).
//
// Koordinaten: Die Szene arbeitet in Metern (wichtig für die Spring-Bone-Physik von
// Haaren, Ohren und Schwanz). Die orthografische Kamera bildet genau den Bildschirm ab:
// 1 m = pxPerM Pixel, Bildschirm-y zeigt nach unten, Welt-y nach oben.
//
// Posen: Jede Pose ist eine Funktion (zeit, parameter) -> Zielwinkel je Knochen in Grad
// (Euler-Reihenfolge XYZ, relativ zur T-Pose der normalisierten VRM-Knochen) plus
// Körperdrehung und „Anker“. Die aktuellen Knochen gleiten weich zu den Zielen; so
// entstehen Übergänge zwischen Zuständen automatisch.
//
// Vorzeichen (Modell schaut zur Kamera, +Z):
//   linker Arm zeigt nach +X: z<0 senkt ihn, z>0 hebt ihn; rechter Arm umgekehrt.
//   Arme/Beine x<0 = nach vorne; Knie x>0 = beugen; Ellbogen links y<0 / rechts y>0 = beugen.
//   Wirbelsäule/Kopf x>0 = nach vorne/unten; Kopf y>0 = Blick zur eigenen linken Seite.

import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { VRMLoaderPlugin, VRMSpringBoneCollider, VRMSpringBoneColliderShapeCapsule, VRMUtils } from "@pixiv/three-vrm";

const DEG = Math.PI / 180;
const BONES = [
  "hips", "spine", "chest", "neck", "head",
  "leftShoulder", "rightShoulder",
  "leftUpperArm", "leftLowerArm", "leftHand", "rightUpperArm", "rightLowerArm", "rightHand",
  "leftUpperLeg", "leftLowerLeg", "leftFoot", "rightUpperLeg", "rightLowerLeg", "rightFoot",
];
const FINGERS = ["Index", "Middle", "Ring", "Little"];

// Gefühl -> Liste von [Ausdruck, Gewicht]. Fehlende Ausdrücke werden übersprungen,
// danach greift die Ersatzliste (zweites Element), damit auch andere Modelle passen.
// Federknochen (Haare, Schwanz): Anteil der Bildschirmbewegung, der als Schwung wirkt,
// Sprungschwelle (m pro Bild) und größter Simulationsschritt.
const SPRING_INERTIA = 0.75;   // Haare reagieren deutlich auf schnelle Bewegungen
const SPRING_JUMP_M = 0.25;
const SPRING_MAX_STEP = 1 / 30;   // längster Federschritt pro Bild (s)
// Größte Abweichung eines Federglieds von seiner Ruhelage (Grad). Darüber schwingt die
// Spitze durch die eigene Wurzel und klappt in einem Bild auf die andere Seite.
const SPRING_MAX_ANGLE = { tail: 105, default: 110 };
// Größte Drehung eines Federglieds pro Sekunde. Läuft die Spitze durch die eigene Achse
// (z. B. Schwanz unter dem Po beim Hinsetzen), springt die Federrechnung sonst in einem
// einzigen Schritt um 100–180° auf die andere Seite.
const SPRING_MAX_TURN = { tail: 1100 * DEG, default: 1800 * DEG };   // nur gegen Umklappen, nicht bremsend
const SPRING_TIP_SPEED = 3.5;   // m/s: so schnell darf ein Glied den restlichen Strang bewegen

const EMOTIONS = {
  neutral: [[], []],
  happy: [[["happy", 0.75]], []],
  excited: [[["happy", 1.0], ["surprised", 0.25]], [["happy", 1.0]]],
  shy: [[["Shyness", 1.0], ["happy", 0.25]], [["happy", 0.5]]],
  sad: [[["sad", 0.85]], []],
  angry: [[["angry", 0.85]], []],
  surprised: [[["surprised", 0.9]], []],
  sleepy: [[["Relaxation", 0.8]], [["relaxed", 0.7]]],
  smug: [[["DoyaFace", 1.0]], [["happy", 0.4], ["relaxed", 0.4]]],
  confused: [[["Confuse", 1.0]], [["surprised", 0.3], ["sad", 0.3]]],
  love: [[["happy", 0.7], ["Shyness", 0.7]], [["happy", 1.0]]],
  dizzy: [[["GuruGuruEye", 1.0]], [["surprised", 0.6]]],
  // Schmollen (beleidigt/genervt): etwas böse und etwas traurig.
  pouty: [[["angry", 0.45], ["sad", 0.3]], [["angry", 0.5]]],
  sleeping: [[["Sleep", 1.0]], [["blink", 1.0]]],
};
// Ausdrücke, bei denen die Augen schon geschlossen/verändert sind -> nicht blinzeln.
const EYES_BUSY = new Set(["happy", "sleeping", "dizzy", "love", "excited", "smug"]);
const VOWELS = ["aa", "oh", "ee", "ih", "ou"];

export class Avatar {
  constructor(scene) {
    this.scene = scene;
    this.root = new THREE.Group();      // Position/Drehung der ganzen Figur
    this.root.name = "companion-root";
    scene.add(this.root);
    this.vrm = null;
    this.height = 1.5;                  // Modellhöhe in m (nach dem Laden gemessen)
    this.bones = {};
    this.current = {};                  // aktuelle Knochen-Quaternionen
    this.anchorOffset = new THREE.Vector3();
    this.anchorError = new THREE.Vector3();   // Restversatz nach einem Ankerwechsel (_placeRoot)
    this.lookTarget = new THREE.Object3D();
    scene.add(this.lookTarget);
    this.emotion = "neutral";
    this.expressionWeights = {};
    this.blinkTimer = 2;
    this.blinkValue = 0;
    this.blinkName = null;
    this.mouth = { env: 0, vowel: "aa", switchTimer: 0 };
    this.headLook = { yaw: 0, pitch: 0 };
    // Geglättete Overlay-Stärken: Zustandswechsel schalten Overlays (Dösen, Lehnen,
    // Blick …) sonst schlagartig an/aus – das sah wie ein Glitch aus.
    this.ov = { lean: 0, doze: 0, backLean: 0, pitch: 0, raiseArms: 0, look: 1, handsDown: 0 };
    this._tmpV = new THREE.Vector3();
    this._tmpV2 = new THREE.Vector3();
    this._tmpQ = new THREE.Quaternion();
    this._euler = new THREE.Euler();
  }

  async load(url, onProgress) {
    const loader = new GLTFLoader();
    loader.register((parser) => new VRMLoaderPlugin(parser));
    const gltf = await loader.loadAsync(url, onProgress);
    const vrm = gltf.userData.vrm;
    VRMUtils.removeUnnecessaryVertices(gltf.scene);
    VRMUtils.combineSkeletons(gltf.scene);
    VRMUtils.rotateVRM0(vrm); // VRM 0.x schaut sonst nach hinten
    vrm.scene.traverse((obj) => { obj.frustumCulled = false; });
    this.root.add(vrm.scene);
    this.vrm = vrm;
    // VRM 0.x: normalisierte Knochen haben um 180° (Y) gedrehte Achsen gegenüber VRM 1.0, für das
    // die Clips gebaut sind -> Drehungen um X und Z und die Hüftverschiebung (x, z) spiegeln.
    // (Ohne das rissen VRM-0.x-Modelle wie "FURRY" die Arme nach oben.) Jobpilot-Ergänzung.
    this.isVrm0 = vrm.meta?.metaVersion === "0";
    // ?rawsprings (nur zur Fehlersuche): Federn so lassen, wie sie im Modell stehen
    if (!/[?&]rawsprings/.test(location.search)) this._tuneSpringBones();

    for (const name of BONES) {
      const node = vrm.humanoid.getNormalizedBoneNode(name);
      if (node) {
        this.bones[name] = node;
        this.current[name] = node.quaternion.clone();
      }
    }
    for (const side of ["left", "right"]) {
      for (const f of FINGERS) {
        for (const seg of ["Proximal", "Intermediate", "Distal"]) {
          const name = `${side}${f}${seg}`;
          const node = vrm.humanoid.getNormalizedBoneNode(name);
          if (node) this.bones[name] = node;
        }
      }
    }
    if (vrm.lookAt) vrm.lookAt.target = this.lookTarget;

    // Für Motion-Capture-Clips: alle vorhandenen Humanoid-Knochen und ihr jeweils
    // nächster Humanoid-Vorfahr im Modell (fehlende Knochen wie upperChest werden
    // dabei übersprungen, siehe applyClip).
    this.animBones = {};
    for (const name of Object.keys(vrm.humanoid.humanBones)) {
      const node = vrm.humanoid.getNormalizedBoneNode(name);
      if (node) this.animBones[name] = node;
    }
    const byNode = new Map(Object.entries(this.animBones).map(([n, node]) => [node, n]));
    this.animParent = {};
    for (const [name, node] of Object.entries(this.animBones)) {
      let p = node.parent;
      while (p && !byNode.has(p)) p = p.parent;
      this.animParent[name] = p ? byNode.get(p) : null;
    }
    this.hipsRest = this.animBones.hips.position.clone();

    // Höhe in T-Pose messen (inkl. Haare/Ohren) – bestimmt die Pixel-Skalierung.
    vrm.scene.updateMatrixWorld(true);
    const box = new THREE.Box3().setFromObject(vrm.scene);
    this.height = Math.max(0.5, box.max.y - box.min.y);
    // Beinlänge (Hüfte bis Fuß) bestimmt die Schrittlänge des Gangzyklus, damit die
    // Füße beim Laufen nicht über den Boden rutschen.
    const hipY = this.bones.hips?.getWorldPosition(new THREE.Vector3()).y ?? this.height * 0.5;
    const footY = this.bones.leftFoot?.getWorldPosition(new THREE.Vector3()).y ?? 0.08;
    this.legLength = Math.max(0.2, hipY - footY);
    this.footHeight = Math.max(0, footY);
    this.hasExpression = (n) => !!vrm.expressionManager?.getExpression(n);
    return vrm;
  }

  setBlinkExpression(setting) {
    if (!this.vrm) return;
    if (setting && setting !== "auto") this.blinkName = this.hasExpression(setting) ? setting : null;
    else this.blinkName = ["blink", "Blink", "Sleep"].find((n) => this.hasExpression(n)) || null;
  }

  setEmotion(name) {
    this.emotion = EMOTIONS[name] ? name : "neutral";
  }

  // Lautstärke-Hüllkurve (0..1) für die Mundbewegung, jedes Bild aufgerufen.
  setMouth(env) {
    this.mouth.env = env;
  }

  // ---------------------------------------------------------------- Pose anwenden
  // pose: { bones: {name: [x,y,z] in Grad}, rot: [x,y,z] Körperdrehung in Grad,
  //         anchor: "root"|"hips"|"hands"|"neck", lift: Meter, speed: Gleitrate }
  // contact: THREE.Vector3 in Weltkoordinaten (m), an den der Anker gesetzt wird.
  applyPose(pose, contact, dt) {
    if (!this.vrm) return;
    this._dt = dt;
    const k = 1 - Math.exp(-dt * (pose.speed ?? 10));
    for (const name of BONES) {
      const node = this.bones[name];
      if (!node) continue;
      const deg = pose.bones[name] || [0, 0, 0];
      this._euler.set(deg[0] * DEG, deg[1] * DEG, deg[2] * DEG, "XYZ");
      this._tmpQ.setFromEuler(this._euler);
      this.current[name].slerp(this._tmpQ, k);
      node.quaternion.copy(this.current[name]);
    }
    this._applyFingers(pose.fist ?? 0.25);
    this._applyHeadLook(pose);
    this._placeRoot(pose, contact, dt);
  }

  // ---------------------------------------------------------------- Clip anwenden
  // sample: {bones: Map(Name -> Welt-Delta zur T-Pose), hips: Vector3 in Beinlängen}
  //         (siehe animation.js). Lokale Rotation = Delta(Elternteil)⁻¹ · Delta(Knochen).
  // spec:   Körperdrehung/Anker wie bei applyPose, dazu prozedurale Overlays:
  //         lean (Grad, seitlich lehnen), wave (Winken rechts), raiseArms (0..1, Strecken),
  //         breathe (Stärke), fist (Fingerkrümmung, falls der Clip keine Finger hat).
  applyClip(sample, spec, contact, dt) {
    if (!this.vrm) return;
    this._dt = dt;
    // Bodenhöhe merken – Haare und Schwanz dürfen nicht hineinsinken (_clampJoint).
    // Nur am Boden: Beim Klettern/Hängen liegt der Kontaktpunkt an der Wand bzw. Kante.
    this._springFloorY = spec.anchor === "ground" ? contact.y : null;
    const identity = new THREE.Quaternion();
    const deltaOf = (name) => {
      for (let n = name; n; n = this.animParent[n]) {
        const q = sample.bones.get(n);
        if (q) return q;
      }
      return identity;
    };
    for (const [name, node] of Object.entries(this.animBones)) {
      const parent = this.animParent[name];
      const local = parent ? deltaOf(parent).clone().invert().multiply(deltaOf(name)) : deltaOf(name).clone();
      if (this.isVrm0) local.set(-local.x, local.y, -local.z, local.w);
      node.quaternion.copy(local);
      if (this.current[name]) this.current[name].copy(local);  // für weichen Wechsel zu applyPose
    }
    // Hüfte: Position aus dem Clip (Beinlängen -> Meter dieses Modells).
    const L = this.legLength;
    const mirror = this.isVrm0 ? -1 : 1;
    this.animBones.hips.position.set(this.hipsRest.x + mirror * sample.hips.x * L,
                                     sample.hips.y * L + this.footHeight,
                                     this.hipsRest.z + mirror * sample.hips.z * L);
    if (!sample.bones.has("leftIndexProximal")) this._applyFingers(spec.fist ?? 0.3);
    if (spec.floorSeat) this._lowerToFloor(sample.hips.y, spec.floorSeat, spec.legsOut ?? 0, spec);
    this._applyOverlays(spec);
    this._applyHeadLook(spec);
    this._placeRoot(spec, contact, dt);
    // Hände beim Sitzen hinter der Hüfte auf den Boden stützen (weich eingeblendet).
    this.ov.handsDown += ((spec.handsOnFloor || 0) - this.ov.handsDown) * (1 - Math.exp(-dt * 3));
    if (this.ov.handsDown > 0.01) this._handsOnFloor(contact.y, this.ov.handsDown);
    // IK zuletzt: braucht die endgültige Körperposition. Ziele in Weltkoordinaten (m).
    if (spec.ik) {
      for (const side of ["left", "right"]) {
        const target = spec.ik[side];
        if (!target) continue;
        let pole = spec.ik.pole;
        // elbowsOut: Ellbogen zeigen zur jeweiligen Körperseite (Hängen mit Armen über dem
        // Kopf). Ein gemeinsamer Pol läge dort fast auf der Armlinie -> Ellbogen kippen.
        if (spec.ik.elbowsOut) {
          const yaw = this.root.rotation.y;
          const out = new THREE.Vector3(Math.cos(yaw), 0, -Math.sin(yaw)).multiplyScalar(side === "left" ? 0.6 : -0.6);
          pole = this.bones[`${side}UpperArm`].getWorldPosition(new THREE.Vector3()).add(out)
            .add(new THREE.Vector3(Math.sin(yaw), 0, Math.cos(yaw)).multiplyScalar(0.15));
        }
        this.solveArmIK(side, target, pole, spec.ik.weight ?? 1);
      }
      if (spec.ik.point) this._pointHand(spec.ik.point.side, spec.ik.point.target, spec.ik.weight ?? 1);
      // Füße an eine senkrechte Wand setzen (Klettern): Höhe aus dem Clip behalten,
      // nur den Abstand zur Wand korrigieren. Knie zeigen zur Wand und nach oben.
      if (spec.ik.feetWallX !== undefined) {
        for (const side of ["left", "right"]) {
          const foot = this.bones[`${side}Foot`];
          if (!foot) continue;
          const p = foot.getWorldPosition(new THREE.Vector3());
          const target = new THREE.Vector3(spec.ik.feetWallX, p.y, p.z);
          const hip = this.bones[`${side}UpperLeg`].getWorldPosition(new THREE.Vector3());
          const pole = hip.clone().add(new THREE.Vector3(spec.ik.wallDir * 0.6, 0.3, 0));
          this.solveLimbIK(this.bones[`${side}UpperLeg`], this.bones[`${side}LowerLeg`], foot,
                           target, pole, spec.ik.feetWeight ?? spec.ik.weight ?? 1);
        }
      }
    }
  }

  // Zwei-Knochen-IK für einen Arm: dreht Ober- und Unterarm so, dass die Hand das
  // Ziel erreicht (oder so weit wie möglich darauf zeigt). Der Ellbogen knickt in
  // Richtung pole (Weltpunkt, z. B. hinter/unter dem Körper). Ablauf wie üblich:
  // Ellbogenposition per Kosinussatz bestimmen, dann jeden Knochen mit der kleinsten
  // Drehung auf seine neue Richtung ausrichten.
  solveArmIK(side, target, pole, weight = 1) {
    this.solveLimbIK(this.bones[`${side}UpperArm`], this.bones[`${side}LowerArm`], this.bones[`${side}Hand`],
                     target, pole, weight);
  }

  // Allgemeine Zwei-Knochen-IK (Arm: Oberarm/Unterarm/Hand, Bein: Oberschenkel/Unterschenkel/Fuß).
  solveLimbIK(upper, lower, hand, target, pole, weight = 1) {
    if (!upper || !lower || !hand || weight <= 0.001) return;
    // Ausgangsrotationen merken: Das IK-Ergebnis wird am Ende mit `weight` eingeblendet.
    // Sonst springt das Gelenk schon bei kleinem Gewicht komplett in die IK-Ebene.
    const upper0 = upper.quaternion.clone();
    const lower0 = lower.quaternion.clone();
    // Nur die Gliedmaße (samt Vorfahren) aktualisieren, NICHT das ganze Modell: Ein vollständiges
    // root.updateMatrixWorld(true) mitten im Bild brachte die Haarfedern durcheinander – beim
    // ersten Zeigen schnellten die Haare einmal hoch (gemessen ~430 statt ~2). Jobpilot-Fix.
    upper.updateWorldMatrix(true, true);
    const a = upper.getWorldPosition(new THREE.Vector3());
    const b = lower.getWorldPosition(new THREE.Vector3());
    const c = hand.getWorldPosition(new THREE.Vector3());
    const l1 = a.distanceTo(b), l2 = b.distanceTo(c);
    const t = target.clone();
    const toT = t.clone().sub(a);
    const d = THREE.MathUtils.clamp(toT.length(), Math.abs(l1 - l2) + 1e-4, l1 + l2 - 1e-4);
    const u = toT.normalize();
    // Senkrechte zur Ziellinie in Richtung des Pols -> dorthin knickt der Ellbogen.
    const poleDir = (pole ? pole.clone() : b.clone()).sub(a);
    let n = poleDir.sub(u.clone().multiplyScalar(poleDir.dot(u)));
    // Liegt der Pol fast auf der Ziellinie (Arm/Bein fast gestreckt), ist die Beugerichtung
    // unbestimmt und das Gelenk würde hin und her klappen: dann die letzte Richtung nehmen.
    if (n.lengthSq() < 1e-6 && upper.userData.ikNormal) n = upper.userData.ikNormal.clone();
    n.normalize();
    if (Number.isFinite(n.x)) upper.userData.ikNormal = n.clone();
    const cosA = (l1 * l1 + d * d - l2 * l2) / (2 * l1 * d);
    const elbow = a.clone().addScaledVector(u, l1 * cosA).addScaledVector(n, l1 * Math.sqrt(Math.max(0, 1 - cosA * cosA)));
    this._aimBone(upper, b.clone().sub(a), elbow.clone().sub(a));
    lower.updateMatrixWorld(true);
    const b2 = lower.getWorldPosition(new THREE.Vector3());
    const c2 = hand.getWorldPosition(new THREE.Vector3());
    this._aimBone(lower, c2.sub(b2), a.clone().addScaledVector(u, d).sub(elbow));
    // Ungültiges Ergebnis (NaN) verwerfen – sonst verschwindet/verdreht sich die Figur.
    const bad = [upper.quaternion, lower.quaternion].some((q) => !Number.isFinite(q.x + q.y + q.z + q.w));
    if (bad) {
      upper.quaternion.copy(upper0);
      lower.quaternion.copy(lower0);
      upper.updateMatrixWorld(true);
      return;
    }
    // Zeitliche Glättung: Die IK kann zwischen zwei Lösungen umspringen (Ellbogen links/
    // rechts herum). Das Ergebnis folgt der neuen Lösung daher innerhalb von ~0,08 s statt
    // in einem Bild. Nach einer Pause (>0,2 s ohne IK) beginnt die Glättung neu.
    const now = performance.now();
    const k = 1 - Math.exp(-(this._dt || 1 / 60) * 14);
    for (const [bone, q] of [[upper, upper.quaternion], [lower, lower.quaternion]]) {
      const prev = bone.userData.ikPrev;
      if (prev && now - bone.userData.ikTime < 200) q.copy(prev.slerp(q, k));
      bone.userData.ikPrev = q.clone();
      bone.userData.ikTime = now;
    }
    if (weight < 0.999) {
      upper.quaternion.copy(upper0.slerp(upper.quaternion, weight));
      lower.quaternion.copy(lower0.slerp(lower.quaternion, weight));
    }
    upper.updateMatrixWorld(true);
  }

  // Zeigehand (Jobpilot): nach der Arm-IK die Hand so drehen, dass der Zeigefinger genau auf das
  // Ziel (Welt) zeigt – der Unterarm allein zeigt wegen des gebeugten Ellbogens etwas daneben.
  // Zeigefinger gestreckt, die übrigen Finger und der Daumen eingerollt. weight blendet ein/aus.
  _pointHand(side, target, weight = 1) {
    const hand = this.bones[`${side}Hand`];
    const index = this.bones[`${side}IndexProximal`], tip = this.bones[`${side}IndexIntermediate`];
    if (!hand || weight <= 0.001) return;
    const sign = (side === "left" ? -1 : 1) * (this.isVrm0 ? -1 : 1);   // VRM 0.x: Achsen gespiegelt
    const curl = (node, angle) => {
      if (!node) return;
      const bend = new THREE.Quaternion().setFromAxisAngle(Z_AXIS, sign * angle * DEG);
      node.quaternion.slerp(bend, weight);
    };
    for (const f of ["Middle", "Ring", "Little"]) {                       // Faust ohne Zeigefinger
      ["Proximal", "Intermediate", "Distal"].forEach((seg, i) => curl(this.bones[`${side}${f}${seg}`], i ? 95 : 80));
    }
    ["Proximal", "Intermediate", "Distal"].forEach((seg) => curl(this.bones[`${side}Index${seg}`], 3));
    hand.updateMatrixWorld(true);
    // Fingerrichtung: Handgelenk -> Zeigefinger-Mittelglied (oder Grundglied)
    const from = hand.getWorldPosition(new THREE.Vector3());
    const finger = (tip || index)?.getWorldPosition(new THREE.Vector3());
    if (!finger) return;
    const before = hand.quaternion.clone();
    this._aimBone(hand, finger.sub(from), target.clone().sub(from));
    // Handgelenk nicht unnatürlich abknicken: höchstens 60° gegenüber der Armhaltung
    const angle = 2 * Math.acos(Math.min(1, Math.abs(before.dot(hand.quaternion))));
    const limit = 60 * DEG;
    const amount = (angle > limit ? limit / angle : 1) * weight;
    hand.quaternion.copy(before.slerp(hand.quaternion.clone(), amount));
    hand.updateMatrixWorld(true);
  }

  // Dreht einen Knochen (in Weltkoordinaten) so, dass Richtung `from` zu `to` wird.
  _aimBone(node, from, to) {
    const delta = new THREE.Quaternion().setFromUnitVectors(from.normalize(), to.normalize());
    const world = node.getWorldQuaternion(new THREE.Quaternion());
    const parentInv = node.parent.getWorldQuaternion(new THREE.Quaternion()).invert();
    node.quaternion.copy(parentInv.multiply(delta.multiply(world)));
    node.updateMatrixWorld(true);
  }

  // Passt eine Sitzbewegung auf einen Hocker (Aufnahme) an Sitzen auf dem Boden an:
  // Je tiefer die Hüfte im Clip ist (1 = stehen, ~0,34 Beinlängen = sitzen), desto
  // weiter wird sie bis auf Bodenhöhe (0,18 Beinlängen, Hüftgelenk über dem Po)
  // abgesenkt. Die Füße bleiben per Bein-IK am Boden und rutschen etwas nach vorne –
  // die Knie winkeln sich an, wie beim echten Hinsetzen auf den Boden.
  _lowerToFloor(hipsLL, weight, legsOut = 0, spec = {}) {
    const s = THREE.MathUtils.clamp((1 - hipsLL) / (1 - 0.34), 0, 1) * weight;
    if (s <= 0) return;
    const L = this.legLength;
    const target = hipsLL + (0.18 - hipsLL) * s;
    this.root.updateMatrixWorld(true);
    const feet = ["left", "right"].map((side) => this.bones[`${side}Foot`].getWorldPosition(new THREE.Vector3()));
    this.animBones.hips.position.y -= (hipsLL - target) * L;
    this.root.updateMatrixWorld(true);
    const yaw = this.root.rotation.y;
    const fwd = new THREE.Vector3(Math.sin(yaw), 0, Math.cos(yaw));
    ["left", "right"].forEach((side, i) => {
      // legsOut (0..1): Füße weiter nach vorne, bis die Beine fast gestreckt am Boden liegen.
      const reach = s * (0.3 + 0.62 * legsOut) * L;
      const goal = feet[i].clone().addScaledVector(fwd, reach);
      // Ausgestreckt liegen die Beine entspannt etwas auseinander (nicht eng parallel).
      const left = new THREE.Vector3(Math.cos(yaw), 0, -Math.sin(yaw));
      goal.addScaledVector(left, (side === "left" ? 1 : -1) * 0.06 * legsOut * s);
      goal.y -= legsOut * s * 0.03;   // Fersen sicher auf den Boden (ausgestreckt liegt der Knöchel tiefer)
      const hip = this.bones[`${side}UpperLeg`].getWorldPosition(new THREE.Vector3());
      const pole = hip.clone().addScaledVector(fwd, 0.6).add(new THREE.Vector3(0, 0.4, 0));
      this.solveLimbIK(this.bones[`${side}UpperLeg`], this.bones[`${side}LowerLeg`], this.bones[`${side}Foot`], goal, pole, s);
    });
    if (legsOut > 0.01) this._relaxSeatedFeet(legsOut * s, yaw, spec);
  }

  // Füße im Sitzen mit ausgestreckten Beinen: Ohne das blieben sie im Steh-Winkel (90° zum
  // Schienbein) – die Schuhspitzen zeigten steif senkrecht nach oben. Entspannt fallen
  // die Fußspitzen etwas nach vorne und außen. Dazu wackelt sie ab und zu verspielt mit
  // den Füßen (scheibenwischerartig nach innen/außen); läuft Musik, im Takt.
  _relaxSeatedFeet(k, yaw, spec) {
    const t = performance.now() / 1000;
    const left = new THREE.Vector3(Math.cos(yaw), 0, -Math.sin(yaw));
    const fwd = new THREE.Vector3(Math.sin(yaw), 0, Math.cos(yaw));
    // Wackeln: mit Musik auf den Schlag, sonst in Phasen (ein paar Sekunden wackeln, Pause).
    let wiggle;
    // Wackeln weich ein-/ausblenden; im Schlaf (oder beim Einnicken) liegen die Füße still.
    const awake = spec.sleeping ? 0 : 1;
    this._wiggleOn = (this._wiggleOn ?? 1) + (awake - (this._wiggleOn ?? 1)) * 0.03;
    if (spec.beatPhase != null) {
      wiggle = Math.sin(spec.beatPhase * 2 * Math.PI) * 0.9;
    } else {
      // Etwa die Hälfte der Zeit wackeln, in unregelmäßigen Abständen.
      const active = THREE.MathUtils.smoothstep(Math.sin(t * 0.45) + Math.sin(t * 0.17 + 1.3), -0.2, 0.5);
      wiggle = Math.sin(t * 2 * Math.PI * 1.6) * active;
    }
    wiggle *= this._wiggleOn;
    for (const [side, sign] of [["left", 1], ["right", -1]]) {
      const foot = this.bones[`${side}Foot`];
      if (!foot) continue;
      // Spitze nach vorne strecken (um die Querachse) …
      this._rotateBoneWorld(foot, left, (40 + 8 * Math.abs(wiggle)) * DEG * k);
      // … und nach außen kippen, plus Wackeln: beide Füße gegengleich (zusammen/auseinander).
      this._rotateBoneWorld(foot, fwd, -sign * (15 + 22 * wiggle) * DEG * k);
    }
  }

  // Knochen um eine Weltachse drehen (unabhängig von seinen lokalen Achsen).
  _rotateBoneWorld(bone, axis, angle) {
    const parentQ = bone.parent.getWorldQuaternion(new THREE.Quaternion());
    const worldQ = bone.getWorldQuaternion(new THREE.Quaternion());
    const turned = new THREE.Quaternion().setFromAxisAngle(axis, angle).multiply(worldQ);
    bone.quaternion.copy(parentQ.invert().multiply(turned));
    bone.updateMatrixWorld(true);
  }

  // Beide Hände seitlich hinter der Hüfte flach auf den Boden (floorY in Weltmetern),
  // Ellbogen zeigen nach hinten-außen. Wird per Gewicht mit der Clip-Pose gemischt.
  _handsOnFloor(floorY, weight) {
    this.root.updateMatrixWorld(true);
    const yaw = this.root.rotation.y;
    const left = new THREE.Vector3(Math.cos(yaw), 0, -Math.sin(yaw));   // eigene linke Seite
    const fwd = new THREE.Vector3(Math.sin(yaw), 0, Math.cos(yaw));
    const hips = this.bones.hips.getWorldPosition(new THREE.Vector3());
    for (const [side, sign] of [["left", 1], ["right", -1]]) {
      const target = hips.clone().addScaledVector(left, sign * 0.2).addScaledVector(fwd, -0.16);
      target.y = floorY + 0.04;                                          // Handballen auf dem Boden
      const shoulder = this.bones[`${side}UpperArm`].getWorldPosition(new THREE.Vector3());
      const pole = shoulder.clone().addScaledVector(fwd, -0.5).addScaledVector(left, sign * 0.3);
      this.solveLimbIK(this.bones[`${side}UpperArm`], this.bones[`${side}LowerArm`], this.bones[`${side}Hand`],
                       target, pole, weight);
      // Handgelenk abknicken, damit die Handfläche flach aufliegt (Finger zeigen nach hinten-außen).
      const hand = this.bones[`${side}Hand`];
      this._euler.set(0, 0, sign * 55 * weight * DEG, "XYZ");
      hand.quaternion.multiply(this._tmpQ.setFromEuler(this._euler));
    }
  }

  // Zusätzliche Bewegungen über dem Clip (lokal, in T-Pose-Achsen, siehe Kopfkommentar).
  _applyOverlays(spec) {
    const t = performance.now() / 1000;
    const k = 1 - Math.exp(-(this._dt || 1 / 60) * 4);   // ~0,25 s Überblendung
    const ov = this.ov;
    for (const key of ["lean", "doze", "backLean", "pitch", "raiseArms", "slump", "bob", "pet"]) {
      ov[key] = (ov[key] || 0) + ((spec[key] || 0) - (ov[key] || 0)) * k;
    }
    ov.look += ((spec.noLook ? 0 : (spec.lookWeight ?? 1)) - ov.look) * k;
    const add = (name, x, y, z) => {
      const node = this.bones[name];
      if (!node) return;
      this._euler.set(x * DEG, y * DEG, z * DEG, "XYZ");
      node.quaternion.multiply(this._tmpQ.setFromEuler(this._euler));
    };
    const set = (name, x, y, z) => {
      const node = this.bones[name];
      if (!node) return;
      this._euler.set(x * DEG, y * DEG, z * DEG, "XYZ");
      node.quaternion.setFromEuler(this._euler);
    };
    // Atmen: Brust hebt sich leicht (Clips sind oft zu „still“ dafür).
    const br = Math.sin(t * 2 * Math.PI / 3.8) * (spec.breathe ?? 1);
    add("chest", -br * 0.8, 0, 0);
    // Seitlich lehnen (Hereinspähen): z<0 kippt zur eigenen linken Seite (+x).
    if (Math.abs(ov.lean) > 0.01) {
      add("spine", 0, 0, -ov.lean * 0.4);
      add("chest", 0, 0, -ov.lean * 0.35);
      add("neck", 0, 0, -ov.lean * 0.25);
    }
    // Winken mit dem rechten Arm (Unterarm senkrecht, Hand schwingt).
    if (spec.wave) {
      set("rightUpperArm", -10, 0, -12);
      set("rightLowerArm", 0, 0, -78 + Math.sin(t * 9) * 22);
      set("rightHand", 0, 0, Math.sin(t * 9 + 0.6) * 10);
    }
    // Dösen/Schlafen im Sitzen: Kopf sinkt nach vorne, Oberkörper sackt etwas zusammen.
    if (ov.doze > 0.001) {
      const k = ov.doze;
      const nod = Math.sin(t * 0.7) * 2;
      add("spine", 8 * k, 0, 0);
      add("chest", 6 * k, 0, 0);
      add("neck", (18 + nod) * k, 0, 6 * k);
      add("head", (14 + nod) * k, 0, 8 * k);
    }
    // Traurig: Kopf hängt, Schultern fallen nach vorne, Oberkörper sackt etwas zusammen.
    if (ov.slump > 0.01) {
      const k = ov.slump;
      add("spine", 4 * k, 0, 0);
      add("chest", 6 * k, 0, 0);
      add("neck", 10 * k, 0, 0);
      add("head", 12 * k, 0, 0);
      add("leftShoulder", 0, 0, 5 * k);
      add("rightShoulder", 0, 0, -5 * k);
    }
    // Gestreichelt: Kopf hebt sich leicht in die Hand und neigt sich zu ihr hin (die
    // Richtung folgt der Maus, weich nachgeführt), wie eine Katze, die sich anschmiegt.
    if (ov.pet > 0.01) {
      const k = ov.pet;
      this._petDir = (this._petDir ?? 0) + ((spec.petDir ?? 0) - (this._petDir ?? 0)) * k * 0.15;
      add("neck", -4 * k, 0, -this._petDir * 5 * k);
      add("head", -9 * k, 0, -this._petDir * 12 * k);
      add("chest", -2 * k, 0, 0);
    }
    // Mitwippen im Takt: kurzes Nicken auf jeden Schlag (schnell runter, weich zurück),
    // dazu ein leichtes Wiegen des Oberkörpers über zwei Schläge.
    if (ov.bob > 0.01 && spec.beatPhase != null) {
      const k = ov.bob;
      const ph = spec.beatPhase;
      const nod = Math.exp(-ph * 6) - 0.15;            // Spitze direkt auf dem Schlag
      add("neck", 7 * k * nod, 0, 0);
      add("head", 5 * k * nod, 0, 0);
      this._swayPhase = ((this._swayPhase ?? 0) + (ph < (this._lastBeatPh ?? 0) ? 1 : 0)) % 2;
      this._lastBeatPh = ph;
      const sway = Math.sin((this._swayPhase + ph) * Math.PI);
      add("chest", 0, 0, 3 * k * sway);
      add("head", 0, 0, -2 * k * sway);
    }
    // Beim Klettern Hüfte und Oberkörper näher an die Wand (nach vorne kippen).
    if (Math.abs(ov.pitch) > 0.01) add("hips", ov.pitch, 0, 0);
    // Oberkörper leicht zurücklehnen (beim Klettern: Hüfte nah an der Wand, Kopf weg davon).
    if (Math.abs(ov.backLean) > 0.01) {
      add("spine", -ov.backLean * 0.6, 0, 0);
      add("chest", -ov.backLean * 0.4, 0, 0);
    }
    // Arme strecken (nach dem Aufwachen).
    if (ov.raiseArms > 0.001) {
      const k = ov.raiseArms;
      set("leftUpperArm", -8 * k, 0, -70 + 160 * k);
      set("rightUpperArm", -8 * k, 0, 70 - 160 * k);
      set("leftLowerArm", 0, -10, 0);
      set("rightLowerArm", 0, 10, 0);
      add("spine", -8 * k, 0, 0);
    }
  }

  // Körperdrehung und Ankerpunkt setzen (gemeinsam für applyPose und applyClip).
  _placeRoot(pose, contact, dt) {
    // Körperdrehung weich nachführen (kürzester Weg um den Kreis).
    const rot = pose.rot || [0, 0, 0];
    const r = this.root.rotation;
    const turn = 1 - Math.exp(-dt * (pose.turnSpeed ?? 7));
    r.x += (rot[0] * DEG - r.x) * turn;
    const dy = wrapAngle(rot[1] * DEG - r.y);
    r.y = wrapAngle(r.y + dy * turn);   // immer im Bereich ±180° halten
    this.turnRate = (dy * turn) / Math.max(dt, 1e-3);   // rad/s, für Tippelschritte beim Drehen
    r.z += (rot[2] * DEG - r.z) * turn;

    // Anker: welcher Körperpunkt sitzt am Kontaktpunkt (Füße, Po, Hände, Nacken)?
    // Ankerwechsel (z. B. Füße -> Hände): Versatz so setzen, dass der Körper in diesem
    // Bild exakt stehen bleibt; danach gleitet er mit anchorRate in die neue Lage.
    // Vorher sprang er, weil der neue Kontaktpunkt sofort galt (Teleport).
    let keep = null;   // Versatz, bei dem der Körper im Wechselbild genau stehen bleibt
    if (pose.anchor !== this.lastAnchor) {
      if (this.lastAnchor !== undefined) keep = contact.clone().sub(this.root.position);
      this.lastAnchor = pose.anchor;
    }
    this.root.position.set(0, 0, 0);
    this.root.updateMatrixWorld(true);
    const target = this._anchorLocal(pose.anchor || "root", pose);
    // lift > 0 hebt den Ankerpunkt über den Kontaktpunkt (Root wandert entsprechend mit).
    target.y -= pose.lift || 0;
    // Nur der Ankerwechsel wird geglättet, nicht das Folgen des Ankers selbst: Früher lief
    // anchorOffset dem Ziel per lerp hinterher. Senkte ein Clip die Hüfte (Knie beugen,
    // Nicken, Begrüßung), hing der Root kurz zu tief -> die Füße rutschten unter die
    // Bodenlinie (aus dem Bild) und wanderten dann wieder hoch. Jetzt sitzt der Anker
    // exakt am Kontaktpunkt; nur der Sprung beim Wechsel (anchorError) klingt weich ab.
    if (Number.isFinite(target.x + target.y + target.z)) {
      if (keep) this.anchorError.copy(keep).sub(target);
      const decay = pose.anchorSnap ? 0 : Math.exp(-dt * (pose.anchorRate ?? 12));
      this.anchorError.multiplyScalar(decay);
      this.anchorOffset.copy(target).add(this.anchorError);
    }
    this.root.position.copy(contact).sub(this.anchorOffset);
  }

  // Liefert den Körperpunkt (relativ zum Root), der am Kontaktpunkt sitzen soll.
  // "ground": der tiefste Punkt des Körpers – Fußsohlen oder Po (Hüfte minus
  // pose.hipClear). So steht immer das tragende Bein auf dem Boden und beim
  // Hinsetzen/Aufstehen sinkt bzw. hebt sich der Körper genau so, wie die Beine
  // einknicken. Horizontal bleibt der Root maßgeblich.
  _anchorLocal(anchor, pose = {}) {
    const v = new THREE.Vector3();
    const world = (name) => {
      const n = this.bones[name];
      return n ? n.getWorldPosition(this._tmpV2).clone() : new THREE.Vector3();
    };
    if (anchor === "hips") v.copy(world("hips"));
    else if (anchor === "neck") v.copy(world("neck"));
    else if (anchor === "hands") v.copy(world("leftHand")).add(world("rightHand")).multiplyScalar(0.5);
    else if (anchor === "ground") {
      const sole = (name) => (this.bones[name] ? world(name).y - this.footHeight : Infinity);
      const seat = this.bones.hips ? world("hips").y - (pose.hipClear ?? 0.1) : Infinity;
      const low = Math.min(sole("leftFoot"), sole("rightFoot"), seat);
      v.set(0, Number.isFinite(low) ? low : 0, 0);
    } else v.set(0, 0, 0);
    return v; // root steht gerade im Ursprung -> Weltposition = Versatz
  }

  _applyFingers(curl) {
    // Lockere, leicht gekrümmte Finger wirken viel natürlicher als die steife T-Pose.
    for (const side of ["left", "right"]) {
      const sign = side === "left" ? -1 : 1;
      for (const f of FINGERS) {
        ["Proximal", "Intermediate", "Distal"].forEach((seg, i) => {
          const node = this.bones[`${side}${f}${seg}`];
          if (!node) return;
          const angle = sign * curl * (i === 0 ? 50 : 70) * DEG;
          node.quaternion.setFromAxisAngle(Z_AXIS, angle);
        });
      }
    }
  }

  // Kopf und Hals drehen sich zum Blickziel (begrenzt), die Augen macht three-vrm.
  _applyHeadLook(pose) {
    const head = this.bones.head;
    const neck = this.bones.neck;
    if (!head || !neck) return;
    const lookWeight = this.ov ? this.ov.look : 1;   // weich ein-/ausgeblendet (statt noLook-Sprung)
    this.root.updateMatrixWorld(true);
    const headPos = head.getWorldPosition(this._tmpV);
    const dir = this.lookTarget.position.clone().sub(headPos);
    // In Körperkoordinaten umrechnen, damit die Drehung relativ zur Blickrichtung ist.
    const inv = this.root.getWorldQuaternion(new THREE.Quaternion()).invert();
    dir.applyQuaternion(inv);
    let yaw = Math.atan2(dir.x, Math.max(0.05, dir.z)) / DEG;
    let pitch = Math.atan2(-dir.y, Math.hypot(dir.x, dir.z)) / DEG;
    yaw = clamp(yaw, -55, 55) * (pose.lookWeight ?? 1);
    pitch = clamp(pitch, -25, 30) * (pose.lookWeight ?? 1);
    // Zeitbasiert und eher langsam nachführen: Kopfdrehungen dauern ~0,4 s statt zu springen.
    const k = 1 - Math.exp(-(this._dt || 1 / 60) * 3.5);
    this.headLook.yaw += (yaw - this.headLook.yaw) * k;
    this.headLook.pitch += (pitch - this.headLook.pitch) * k;
    const add = (node, share) => {
      this._euler.set(this.headLook.pitch * share * lookWeight * DEG, this.headLook.yaw * share * lookWeight * DEG, 0, "YXZ");
      node.quaternion.multiply(this._tmpQ.setFromEuler(this._euler));
    };
    add(neck, 0.4);
    add(head, 0.6);
  }

  lookAt(worldPos) {
    this.lookTarget.position.copy(worldPos);
  }

  // ---------------------------------------------------------------- Gesicht
  updateFace(dt) {
    const em = this.vrm?.expressionManager;
    if (!em) return;
    // Zielgewichte des aktuellen Gefühls bestimmen (mit Ersatzliste).
    const [primary, fallback] = EMOTIONS[this.emotion];
    let list = primary.filter(([n]) => this.hasExpression(n));
    if (list.length < primary.length) list = list.concat(fallback.filter(([n]) => this.hasExpression(n)));
    const targets = {};
    for (const [name, w] of list) targets[name] = Math.max(targets[name] || 0, w);

    // Blinzeln: alle 2–6 s, gelegentlich doppelt.
    this.blinkTimer -= dt;
    if (this.blinkTimer <= 0) {
      this.blinkValue = 1;
      this.blinkTimer = Math.random() < 0.15 ? 0.25 : 2 + Math.random() * 4;
    }
    this.blinkValue = Math.max(0, this.blinkValue - dt * 9);
    if (this.blinkName && !EYES_BUSY.has(this.emotion)) {
      const b = Math.sin(Math.min(1, this.blinkValue) * Math.PI);
      targets[this.blinkName] = Math.max(targets[this.blinkName] || 0, b);
    }

    // Lippensync: wechselnde Vokale, Öffnung nach Lautstärke.
    const m = this.mouth;
    m.switchTimer -= dt;
    if (m.switchTimer <= 0) {
      m.vowel = Math.random() < 0.45 ? "aa" : VOWELS[(Math.random() * VOWELS.length) | 0];
      m.switchTimer = 0.07 + Math.random() * 0.09;
    }
    if (m.env > 0.02) targets[m.vowel] = Math.max(targets[m.vowel] || 0, Math.min(1, m.env * 1.1));

    // Alle bekannten Ausdrücke weich zum Ziel führen (Blinzeln/Mund schnell).
    const names = new Set([...Object.keys(this.expressionWeights), ...Object.keys(targets)]);
    for (const name of names) {
      const cur = this.expressionWeights[name] || 0;
      const goal = targets[name] || 0;
      const fast = name === this.blinkName || VOWELS.includes(name);
      const next = cur + (goal - cur) * (1 - Math.exp(-dt * (fast ? 30 : 6)));
      this.expressionWeights[name] = next < 0.001 ? 0 : next;
      em.setValue(name, this.expressionWeights[name]);
    }
  }

  update(dt) {
    if (!this.vrm) return;
    this.updateFace(dt);
    this._carrySpringBones();
    this._wagTail();
    // Genau EIN Schritt pro Bild (Jobpilot-Fix): Früher wurde ein großer Zeitschritt in mehrere
    // kleine aufgeteilt. Gemessen zuckten die Haarspitzen dadurch ~160-mal stärker (Zickzack von
    // Teilschritt zu Teilschritt, sichtbar als Glitchen von Zöpfen und Rock) – auch mit den
    // Originalwerten des Modells. Gegen Überschwingen bei Rucklern wird der Schritt nur begrenzt.
    this.vrm.update(Math.min(dt, SPRING_MAX_STEP));
  }

  // Federn an das Modell anpassen (einmal nach dem Laden).
  // Im Modell haben alle Federn Schwerkraft 0 (Haare hängen nicht) und es gibt kaum
  // Kollision (nur Brust, Arme, Oberschenkel) – lange Haare und Schwanz rutschten durch
  // Hüfte, Po und Beine. Darum:
  //  1) eigene Kollisionskapseln für den ganzen Körper (_buildBodyColliders),
  //  2) natürliche Schwerkraft, Steifigkeit und Dämpfung je Federart,
  //  3) Winkel-/Drehgrenzen und Boden nur als Sicherheitsnetz (_clampJoint).
  _tuneSpringBones() {
    const manager = this.vrm.springBoneManager;
    if (!manager) return;
    const bodyGroup = this._buildBodyColliders();
    // Jobpilot-Ergänzung: Die Namensregeln unten passen nur zu Lobo-Chan. Für andere Modelle
    // (z. B. "FURRY": Strähnen "Back", "Side.L", Rock "Skirt_…", Schwerkraft 0, keine Kollision)
    // wird nach der Lage im Skelett eingeordnet: Kette am Kopf = Haar, an Hüfte/Beinen = Rock/Saum.
    const humanByNode = new Map();
    for (const name of Object.keys(this.vrm.humanoid.humanBones)) {
      const node = this.vrm.humanoid.getRawBoneNode(name);
      if (node) humanByNode.set(node, name);
    }
    const humanParent = (bone) => {
      for (let p = bone.parent; p; p = p.parent) if (humanByNode.has(p)) return humanByNode.get(p);
      return null;
    };
    // Kollisionskörper an Armen/Händen (bringen VRoid-Modelle selbst mit) aus allen Federn nehmen:
    // Beim Zeigen fährt die Hand durch die langen Haare, die Kugel stieß sie schlagartig weg –
    // gemessen ein Ausschlag von ~400 (sonst ~1), sichtbar als "Haare schnellen einmal hoch".
    const armNodes = new Set(["UpperArm", "LowerArm", "Hand", "Shoulder"].flatMap((part) => ["left", "right"]
      .map((side) => this.vrm.humanoid.getRawBoneNode(side + part)).filter(Boolean)));
    const onArm = (collider) => {
      for (let node = collider.parent; node; node = node.parent) if (armNodes.has(node)) return true;
      return false;
    };
    for (const joint of manager.joints) {
      joint.colliderGroups = joint.colliderGroups
        .map((group) => ({ ...group, colliders: group.colliders.filter((c) => !onArm(c)) }))
        .filter((group) => group.colliders.length);
    }
    const jointList = [...manager.joints];               // Set -> Array
    const jointByBone = new Map(jointList.map((j) => [j.bone, j]));
    const isRoot = (joint) => !jointByBone.has(joint.bone.parent);
    for (const joint of manager.joints) {
      const name = joint.bone.name;
      // Endglied: Am letzten Knochen hängt meist noch ein langes Stück Haar über den virtuellen
      // Endpunkt hinaus – für die Bodenprüfung mit der Länge des vorigen Glieds rechnen.
      const prev = jointByBone.get(joint.bone.parent);
      const own = joint._initialLocalChildPosition?.length() ?? 0;
      const hasChild = joint.child || jointList.some((j) => j.bone.parent === joint.bone);
      joint._floorReach = !hasChild && prev ? Math.max(own, prev.bone.position.length()) : own;
      const anchor = humanParent(joint.bone);
      const generic = !this._namedSprings;               // Lobo-Chan-Regeln greifen nicht
      const isTail = /^tail/i.test(name) || (generic && /tail|shippo|しっぽ/i.test(name));
      const onHead = anchor === "head" || anchor === "neck";
      const longHair = /^Hair_(Back|Side|FrontSide)/i.test(name)
        || (generic && onHead && !isTail && this._distalLength(joint, manager.joints) > 0.12 * this._scale);
      const hem = /^Jacket_Hem/i.test(name)
        || (generic && ["hips", "spine", "leftUpperLeg", "rightUpperLeg"].includes(anchor) && !isTail);
      if (generic && (longHair || hem || isTail)) {
        // Schwerkraft fehlt oft (0) -> Haare schweben "wie unter Wasser"; etwas Dämpfung und Steifigkeit
        const base = isTail ? { stiffness: 1.4, dragForce: 0.42, gravityPower: 0.25 }
          : longHair ? { stiffness: [0.6, 1.2], dragForce: 0.4, gravityPower: 0.4 }
          : { stiffness: [0.5, 2.0], dragForce: 0.4, gravityPower: 0.12 };
        const st = joint.settings;
        st.stiffness = Array.isArray(base.stiffness)
          ? Math.min(base.stiffness[1], Math.max(base.stiffness[0], st.stiffness)) : base.stiffness;
        st.dragForce = Math.max(st.dragForce, base.dragForce);
        st.gravityPower = Math.max(st.gravityPower, base.gravityPower);
        st.hitRadius = Math.max(st.hitRadius, 0.02 * this._scale);
        if (hem && !isRoot(joint)) st.gravityPower = Math.max(st.gravityPower, 0.15);
        joint.settings.gravityDir.set(0, -1, 0);
        const groups = hem ? [this._legGroup, this._pelvisGroup] : [bodyGroup];
        // Nur Kollisionskörper, in denen das Glied in Ruhe NICHT schon steckt – sonst würde es
        // jedes Bild herausgeschoben (Zucken, abstehende Strähnen)
        const origin = joint.bone.getWorldPosition(new THREE.Vector3());
        const clear = (group) => group && {
          ...group, colliders: group.colliders.filter((c) => !this._insideCollider(c, origin, st.hitRadius * 1.5)) };
        joint.colliderGroups = [...joint.colliderGroups, ...groups.map(clear).filter((g) => g?.colliders.length)];
        this._wrapJoint(joint, manager, isTail);
        continue;
      }
      if (isTail) {
        Object.assign(joint.settings, { stiffness: 1.4, dragForce: 0.42, gravityPower: 0.25 });
        // Im Modell bis 13 cm – so dick lag der Schwanz schon in Ruhe in der Hüftkapsel und
        // wurde jedes Bild herausgeschubst (Zucken). Für die Kollision schlanker rechnen.
        joint.settings.hitRadius = Math.min(Math.max(joint.settings.hitRadius, 0.03), 0.05);
      } else if (longHair) {
        Object.assign(joint.settings, { stiffness: 0.9, dragForce: 0.38, gravityPower: 0.45 });
        joint.settings.hitRadius = Math.max(joint.settings.hitRadius, 0.025);
      } else if (hem) {
        Object.assign(joint.settings, { gravityPower: 0.2 });
      }
      joint.settings.gravityDir.set(0, -1, 0);
      // Körperkollision für alles, was am Rumpf/an den Beinen entlang hängt.
      // Die ersten Schwanzglieder sitzen am Steiß, also im Becken: nur die Beine als Kollision,
      // sonst schöbe die Hüftkapsel sie dauernd hinaus.
      const tailRoot = isTail && /^tail_0[1-3]$/i.test(name);
      const group = tailRoot ? this._legGroup : bodyGroup;
      if (group && (isTail || longHair || hem)) joint.colliderGroups = [...joint.colliderGroups, group];
      this._wrapJoint(joint, manager, isTail);
    }
  }

  // Liegt der Punkt (Welt, Ruhepose) in der Kapsel des Kollisionskörpers (plus Rand)?
  _insideCollider(collider, point, margin = 0) {
    const shape = collider.shape;
    if (!shape) return false;
    collider.updateWorldMatrix(true, false);
    const a = shape.offset.clone().applyMatrix4(collider.matrixWorld);
    const b = (shape.tail ?? shape.offset).clone().applyMatrix4(collider.matrixWorld);
    const ab = b.clone().sub(a);
    const k = ab.lengthSq() > 1e-9 ? Math.max(0, Math.min(1, point.clone().sub(a).dot(ab) / ab.lengthSq())) : 0;
    return a.add(ab.multiplyScalar(k)).distanceTo(point) < shape.radius + margin;
  }

  // Federn auf Ruhelage zurücksetzen (nach einem Sprung der ganzen Figur, z. B. neuer Auftritt)
  resetSprings() {
    this.vrm?.springBoneManager?.reset();
    this._lastSpringRoot = null;
  }

  // Nach jedem Federschritt begrenzen (Boden, Winkel, Kollision, Drehtempo – siehe _clampJoint).
  _wrapJoint(joint, manager, isTail) {
    const limit = (isTail ? SPRING_MAX_ANGLE.tail : SPRING_MAX_ANGLE.default) * DEG;
    // Drehgrenze nach Hebel: Ein Glied nahe der Wurzel bewegt den ganzen Rest der Kette.
    // Begrenzt wird so, dass der Rest-Strang dadurch höchstens SPRING_TIP_SPEED (m/s)
    // erreicht – sonst peitschten sieben Glieder gleichzeitig die Spitze weg.
    const distal = this._distalLength(joint, manager.joints);
    const maxTurn = Math.min(isTail ? SPRING_MAX_TURN.tail : SPRING_MAX_TURN.default,
                             SPRING_TIP_SPEED * this._scale / Math.max(0.05, distal * 2.5));
    const update = joint.update.bind(joint);
    const before = new THREE.Quaternion();
    joint.update = (delta) => {
      before.copy(joint.bone.quaternion);
      update(delta);
      this._clampJoint(joint, limit, before, delta, maxTurn);
    };
  }

  // Länge der Kette von diesem Glied bis zur Spitze (Ruhepose, Meter).
  _distalLength(joint, joints) {
    const byBone = new Map([...joints].map((j) => [j.bone, j]));
    let length = 0;
    for (let j = joint; j; j = j.child ? byBone.get(j.child) : null) {
      const a = j.bone.getWorldPosition(new THREE.Vector3());
      const b = j.child ? j.child.getWorldPosition(new THREE.Vector3())
        : j._initialLocalChildPosition.clone().applyMatrix4(j.bone.matrixWorld);
      length += a.distanceTo(b);
      if (!j.child) break;
    }
    return length;
  }

  // Kollisionskapseln für Hüfte/Po, Rumpf und Beine. Jede Kapsel liegt entlang eines
  // Knochens (bis zum nächsten Gelenk) – so passen sie unabhängig von den Knochenachsen
  // des Modells. Die Hüftkapsel liegt quer und etwas nach hinten versetzt (Po).
  // Gerechnet in der Ruhepose direkt nach dem Laden (Figur schaut nach +z).
  _buildBodyColliders() {
    const raw = (n) => this.vrm.humanoid.getRawBoneNode(n);
    this.vrm.scene.updateMatrixWorld(true);
    const colliders = [];
    // Kapsel zwischen zwei Weltpunkten (Ruhepose), befestigt an bone.
    const capsule = (boneName, startW, endW, radius) => {
      const bone = raw(boneName);
      if (!bone) return;
      const inv = bone.matrixWorld.clone().invert();
      const shape = new VRMSpringBoneColliderShapeCapsule({
        offset: startW.clone().applyMatrix4(inv), tail: endW.clone().applyMatrix4(inv), radius,
      });
      const collider = new VRMSpringBoneCollider(shape);
      bone.add(collider);
      colliders.push(collider);
    };
    const pos = (n) => raw(n)?.getWorldPosition(new THREE.Vector3());
    const hips = pos("hips"), spine = pos("spine"), chest = pos("chest"), neck = pos("neck");
    if (!hips || !spine) return null;
    // Jobpilot-Ergänzung: Maße wurden für Lobo-Chan (Hüfthöhe 0,83 m, Hüftbreite 0,11 m) gewählt –
    // für größere/breitere Modelle mitskalieren (Länge: Hüfthöhe, Dicke: Hüftbreite).
    const lUp = pos("leftUpperLeg"), rUp = pos("rightUpperLeg");
    const footY = pos("leftFoot")?.y ?? 0;
    const k = Math.max(0.6, Math.min(2, (hips.y - footY) / 0.75));
    const g = lUp && rUp ? Math.max(0.6, Math.min(2, lUp.distanceTo(rUp) / 0.109)) : k;
    this._scale = k;
    this._namedSprings = [...this.vrm.springBoneManager.joints].some((j) => /^(Hair_|tail|Jacket_Hem)/i.test(j.bone.name));
    const V = (x, y, z) => new THREE.Vector3(x * g, y * k, z * g);
    // Becken/Po: quer, leicht unter der Hüfte und nach hinten.
    capsule("hips", hips.clone().add(V(-0.075, -0.04, -0.035)), hips.clone().add(V(0.075, -0.04, -0.035)), 0.105 * g);
    capsule("spine", spine, chest ?? spine.clone().add(new THREE.Vector3(0, 0.12 * k, 0)), 0.1 * g);
    if (chest && neck) capsule("chest", chest, neck.clone().add(new THREE.Vector3(0, -0.04 * k, 0)), 0.105 * g);
    const pelvisCount = colliders.length;
    for (const side of ["left", "right"]) {
      const upper = pos(`${side}UpperLeg`), lower = pos(`${side}LowerLeg`), foot = pos(`${side}Foot`);
      if (upper && lower) capsule(`${side}UpperLeg`, upper, lower, 0.075 * g);
      if (lower && foot) capsule(`${side}LowerLeg`, lower, foot, 0.055 * g);
    }
    // (Keine Arm-Kollision: Bei hängenden Armen lagen die Armkapseln genau in den seitlichen
    // Strähnen und stießen sie jedes Bild nach außen – die Haare zuckten wild.)
    this._pelvisGroup = { colliders: colliders.slice(0, 1), name: "pelvis" };
    void pelvisCount;
    this._bodyColliders = colliders;
    // Nur die Beinkapseln (für Glieder, die im Becken ansetzen).
    this._legGroup = { colliders: colliders.filter((c) => /Leg/i.test(c.parent?.name ?? "")), name: "legs" };
    return { colliders, name: "body" };
  }

  // Nach jedem Federschritt (Reihenfolge wichtig):
  // 1) Boden und Winkelgrenze – wie ein Aufprall, dort geht der Schwung verloren.
  // 2) Aus den Kollisionskörpern herausschieben.
  // 3) Zuletzt die Drehung gegenüber dem vorigen Schritt begrenzen. So können auch 1) und 2)
  //    das Glied nicht schlagartig versetzen (vorher: Schwanzspitze sprang bis 150 px pro
  //    Bild). Der Schwung bleibt dabei erhalten (sonst wirkt alles steif).
  _clampJoint(joint, limit, before, delta, turnRate) {
    if (joint.center) return;
    const bone = joint.bone;
    let changed = false;
    let impact = false;
    const origin = (this._clampOrigin ??= new THREE.Vector3()).setFromMatrixPosition(bone.matrixWorld);
    const tail = (this._clampTail ??= new THREE.Vector3())
      .copy(joint._initialLocalChildPosition).applyMatrix4(bone.matrixWorld);
    // Endglieder: Spitze auf die geschätzte Haarlänge verlängern (siehe _floorReach)
    const reach = joint._floorReach ?? 0;
    const tipLen = tail.distanceTo(origin);
    if (reach > tipLen + 1e-4) tail.sub(origin).multiplyScalar(reach / Math.max(tipLen, 1e-6)).add(origin);
    const floor = this._springFloorY;
    const lift = (joint.settings.hitRadius || 0) * 0.5;
    if (floor != null && tail.y < floor + lift && origin.y > floor + lift) {
      const len = tail.distanceTo(origin);
      const dir = tail.clone().sub(origin);
      const dy = floor + lift - origin.y;                       // < 0: nach unten zum Boden
      const horiz = Math.hypot(dir.x, dir.z) || 1e-6;
      const h = Math.sqrt(Math.max(0, len * len - dy * dy));
      tail.set(origin.x + dir.x / horiz * h, floor + lift, origin.z + dir.z / horiz * h);
      this._pointBoneAt(joint, tail);
      changed = impact = true;
    }
    const rest = joint._initialLocalRotation;
    const q = bone.quaternion;
    const angle = 2 * Math.acos(Math.min(1, Math.abs(rest.dot(q))));
    if (angle > limit) {
      // Weich: pro Schritt ein Stück zurück zur Grenze statt hart darauf festzusetzen. Hart
      // „klebte“ das Glied dort (von der Schwerkraft angedrückt) und schnellte beim Lösen weg.
      const current = (this._clampQ ??= new THREE.Quaternion()).copy(q);
      const atLimit = this._limitQ ??= new THREE.Quaternion();
      atLimit.copy(rest).slerp(current, limit / angle);
      q.slerp(atLimit, 0.35);
      bone.updateMatrix();
      bone.matrixWorld.multiplyMatrices(joint._parentMatrixWorld, bone.matrix);
      changed = true;
    }
    if (changed) {
      tail.copy(joint._initialLocalChildPosition).applyMatrix4(bone.matrixWorld);
      if (this._pushOutOfColliders(joint, origin, tail)) this._pointBoneAt(joint, tail);
    }
    const maxTurn = turnRate * delta;
    const turned = 2 * Math.acos(Math.min(1, Math.abs(before.dot(q))));
    if (turned > maxTurn) {
      const target = (this._clampQ ??= new THREE.Quaternion()).copy(q);
      q.copy(before).slerp(target, maxTurn / turned);
      changed = true;
    }
    if (!changed) return;
    bone.updateMatrix();
    bone.matrixWorld.multiplyMatrices(joint._parentMatrixWorld, bone.matrix);
    tail.copy(joint._initialLocalChildPosition).applyMatrix4(bone.matrixWorld);
    joint._currentTail.copy(tail);
    if (impact) joint._prevTail.copy(tail);   // nur bei Aufprall Schwung abbauen
  }

  // Spitze aus allen Kollisionskörpern des Glieds herausschieben (Länge bleibt gleich).
  _pushOutOfColliders(joint, origin, tail) {
    let moved = false;
    const dir = this._collDir ??= new THREE.Vector3();
    const len = tail.distanceTo(origin);
    for (const group of joint.colliderGroups) {
      for (const collider of group.colliders) {
        const dist = collider.shape.calculateCollision(collider.colliderMatrix, tail, joint.settings.hitRadius, dir);
        if (dist < 0) {
          tail.addScaledVector(dir, -dist);
          tail.sub(origin).setLength(len).add(origin);
          moved = true;
        }
      }
    }
    return moved;
  }

  // Federglied so drehen, dass seine Spitze auf `target` (Welt) zeigt – wie three-vrm.
  _pointBoneAt(joint, target) {
    const bone = joint.bone;
    const inv = (this._clampM ??= new THREE.Matrix4())
      .multiplyMatrices(joint._parentMatrixWorld, joint._initialLocalMatrix).invert();
    const local = (this._clampV ??= new THREE.Vector3()).copy(target).applyMatrix4(inv).normalize();
    bone.quaternion.setFromUnitVectors(joint._boneAxis, local).premultiply(joint._initialLocalRotation);
    bone.updateMatrix();
    bone.matrixWorld.multiplyMatrices(joint._parentMatrixWorld, bone.matrix);
  }

  // Schwanzwedeln (this.tailWag 0..1, vom Verhalten gesetzt): Die Schwerkraft der
  // Schwanzglieder pendelt seitlich hin und her – so bleibt die Federphysik erhalten und
  // das Wedeln wirkt weich statt mechanisch. Ohne Wedeln die Werte aus dem Modell.
  _wagTail() {
    const wag = this.tailWag || 0;
    const t = performance.now() / 1000;
    const yaw = this.root.rotation.y;
    const side = this._wagSide ??= new THREE.Vector3();
    side.set(Math.cos(yaw), 0, -Math.sin(yaw));
    for (const joint of this.vrm.springBoneManager?.joints ?? []) {
      if (!/^tail/i.test(joint.bone.name)) continue;
      joint._wagBase ??= { power: joint.settings.gravityPower };
      if (wag < 0.02) {
        // Ruhig: nach hinten-unten hängen (wie ein Wolfsschwanz). Gerade nach unten hing er
        // zwischen den Beinen und wurde beim Gehen von ihnen hin- und hergeschubst (Zittern).
        joint.settings.gravityDir.set(-Math.sin(yaw), 0, -Math.cos(yaw)).multiplyScalar(0.5)
          .add(new THREE.Vector3(0, -0.85, 0)).normalize();
        joint.settings.gravityPower = joint._wagBase.power + 0.15;
        continue;
      }
      joint.settings.gravityDir.copy(side).multiplyScalar(Math.sin(t * 2 * Math.PI * 2.2))
        .add(new THREE.Vector3(0, -0.35, 0)).normalize();
      joint.settings.gravityPower = joint._wagBase.power + 2.2 * wag;
    }
  }

  // Haare/Schwanz werden im Weltraum simuliert. Die Figur wird aber über den ganzen
  // Bildschirm geschoben, gezogen und manchmal neu platziert – dann blieben die
  // Haarspitzen am alten Ort und schlugen durch den Körper („Glitschen“). Darum die
  // Federn um den größten Teil der Bewegung der Hüfte mitverschieben: Nur
  // SPRING_INERTIA davon wirkt als Schwung; bei Sprüngen (Teleport) nichts.
  // Bezug ist die Hüfte, nicht die Wurzel: Die Wurzel springt bei Ankerwechseln, während
  // der Körper an seinem Platz bleibt.
  _carrySpringBones() {
    if (!this.bones.hips) return;
    const pos = this.bones.hips.getWorldPosition(this._springRootPos ??= new THREE.Vector3());
    if (this._lastSpringRoot) {
      const delta = this._springDelta ??= new THREE.Vector3();
      delta.subVectors(pos, this._lastSpringRoot);
      const jump = delta.length() > SPRING_JUMP_M;
      delta.multiplyScalar(jump ? 1 : 1 - SPRING_INERTIA);
      if (delta.lengthSq() > 1e-12) {
        for (const joint of this.vrm.springBoneManager?.joints ?? []) {
          if (joint.center) continue;   // Federn mit eigenem Bezugsknochen bewegen sich schon mit
          joint._currentTail?.add(delta);
          joint._prevTail?.add(delta);
        }
      }
    }
    (this._lastSpringRoot ??= new THREE.Vector3()).copy(pos);
  }

  // Bildschirmrechteck (px) um die Figur, aus Knochenpositionen geschätzt.
  screenBox(toScreen) {
    const pts = ["head", "leftHand", "rightHand", "leftFoot", "rightFoot", "hips", "leftLowerLeg", "rightLowerLeg"]
      .map((n) => this.bones[n]).filter(Boolean)
      .map((n) => toScreen(n.getWorldPosition(new THREE.Vector3())));
    if (!pts.length) return null;
    const head = this.bones.head ? toScreen(this.bones.head.getWorldPosition(new THREE.Vector3())) : pts[0];
    let x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity;
    for (const p of pts) { x1 = Math.min(x1, p.x); y1 = Math.min(y1, p.y); x2 = Math.max(x2, p.x); y2 = Math.max(y2, p.y); }
    return { x1, y1, x2, y2, head };
  }

  bonePosition(name) {
    const n = this.bones[name];
    return n ? n.getWorldPosition(new THREE.Vector3()) : null;
  }
}

const Z_AXIS = new THREE.Vector3(0, 0, 1);

export function clamp(v, a, b) { return Math.min(b, Math.max(a, v)); }

export function wrapAngle(a) {
  while (a > Math.PI) a -= 2 * Math.PI;
  while (a < -Math.PI) a += 2 * Math.PI;
  return a;
}
