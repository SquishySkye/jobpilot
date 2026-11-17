// Abspielen von Motion-Capture-Clips (erzeugt von tools/convert-animations.mjs).
//
// Ein Clip speichert je VRM-Knochen die Welt-Rotation relativ zur T-Pose ("Delta")
// und Hüft-/Fuß-/Handpositionen in Beinlängen. Der Animator überblendet mehrere
// Clips weich (Crossfade) und liefert pro Bild die gemischten Deltas; avatar.js
// rechnet daraus die lokalen Knochenrotationen für das konkrete Modell.

import * as THREE from "three";

const tmpA = new THREE.Quaternion();
const tmpB = new THREE.Quaternion();

export class Clip {
  constructor(data) {
    this.name = data.name;
    this.fps = data.fps;
    this.frames = data.frames;
    this.loop = !!data.loop;
    this.bones = {};
    for (const [name, arr] of Object.entries(data.bones)) this.bones[name] = Float32Array.from(arr);
    if (this.loop) this.smoothLoopSeam(8);
    this.hips = Float32Array.from(data.hips);
    this.feet = Float32Array.from(data.feet);
    this.hands = Float32Array.from(data.hands);
    this.duration = (this.frames - 1) / this.fps;
    // Schleifen: Versatz der Hüfte zwischen Anfang und Ende (z. B. Höhengewinn beim
    // Klettern). Er wird beim Abspielen herausgerechnet; der Körper bewegt sich
    // stattdessen selbst mit drift/duration weiter.
    const n = (this.frames - 1) * 3;
    this.drift = this.loop
      ? new THREE.Vector3(this.hips[n] - this.hips[0], this.hips[n + 1] - this.hips[1], this.hips[n + 2] - this.hips[2])
      : new THREE.Vector3();
    this.groundSpeed = this.measureGroundSpeed();
  }

  // Schleifen-Naht glätten: Letztes und erstes Bild einer Aufnahme passen selten exakt
  // zusammen, beim Übergang ruckt dann ein Gelenk (z. B. alle 2,17 s beim Hängen).
  // Der Unterschied an der Naht wird über die letzten `count` Bilder verteilt, sodass
  // das letzte Bild genau dem ersten entspricht.
  smoothLoopSeam(count) {
    const last = this.frames - 1;
    const k = Math.min(count, last - 1);
    if (k < 2) return;
    const first = new THREE.Quaternion(), end = new THREE.Quaternion();
    const seam = new THREE.Quaternion(), part = new THREE.Quaternion(), q = new THREE.Quaternion();
    for (const arr of Object.values(this.bones)) {
      first.fromArray(arr, 0);
      end.fromArray(arr, last * 4);
      if (first.dot(end) < 0) first.set(-first.x, -first.y, -first.z, -first.w);   // kürzester Weg
      seam.copy(first).multiply(end.clone().invert());                              // Ende -> Anfang
      for (let j = 1; j <= k; j++) {
        const i = last - k + j;
        part.identity().slerp(seam, j / k);
        q.fromArray(arr, i * 4).premultiply(part).toArray(arr, i * 4);
      }
    }
  }

  // Bildindex + Mischanteil für Zeit t (Schleifen laufen endlos, sonst wird geklemmt).
  frameAt(t) {
    const last = this.frames - 1;
    let u = t * this.fps;
    u = this.loop ? ((u % last) + last) % last : Math.min(Math.max(u, 0), last);
    const i0 = Math.floor(u);
    return [i0, Math.min(i0 + 1, last), u - i0, u / last];
  }

  boneQuat(name, t, out) {
    const arr = this.bones[name];
    if (!arr) return null;
    const [i0, i1, a] = this.frameAt(t);
    tmpA.fromArray(arr, i0 * 4);
    tmpB.fromArray(arr, i1 * 4);
    return out.slerpQuaternions(tmpA, tmpB, a);
  }

  hipsPos(t, out) {
    const [i0, i1, a, frac] = this.frameAt(t);
    out.set(
      this.hips[i0 * 3] + (this.hips[i1 * 3] - this.hips[i0 * 3]) * a,
      this.hips[i0 * 3 + 1] + (this.hips[i1 * 3 + 1] - this.hips[i0 * 3 + 1]) * a,
      this.hips[i0 * 3 + 2] + (this.hips[i1 * 3 + 2] - this.hips[i0 * 3 + 2]) * a,
    );
    if (this.loop) out.addScaledVector(this.drift, -frac);
    return out;
  }

  // Geschwindigkeit des Bodens unter dem Standfuß in Beinlängen/s. Solange ein Fuß
  // relativ zur Hüfte nach hinten wandert, steht er auf dem Boden (Standphase); seine
  // Rückwärtsstrecke geteilt durch diese Zeit ist das Tempo, mit dem sich der Körper
  // vorwärts bewegen muss, damit nichts rutscht. (Robuster als „Fuß am tiefsten
  // Punkt“: beim Rennen berühren die Füße den Boden nur sehr kurz.)
  measureGroundSpeed() {
    let back = 0, frames = 0;
    for (const side of [0, 3]) {
      for (let i = 0; i < this.frames - 1; i++) {
        const dz = (this.feet[(i + 1) * 6 + side + 2] - this.hips[(i + 1) * 3 + 2])
                 - (this.feet[i * 6 + side + 2] - this.hips[i * 3 + 2]);
        if (dz < 0) { back -= dz; frames++; }
      }
    }
    return frames ? back / (frames / this.fps) : 0;
  }

  // Horizontaler Versatz der Hüfte (Beinlängen, Clip-Koordinaten) zur Zeit t gegenüber
  // dem Clipanfang – die „Root Motion“ einer Einmal-Animation (z. B. beim Hinsetzen
  // rutscht die Hüfte nach hinten). Wird beim Wechsel in den Körper übernommen.
  rootOffset(t) {
    const a = this.hipsPos(0, new THREE.Vector3());
    const b = this.hipsPos(t, new THREE.Vector3());
    return new THREE.Vector3(b.x - a.x, 0, b.z - a.z);
  }
}

export class ClipLibrary {
  constructor() { this.clips = {}; }

  async load(base) {
    const index = await (await fetch(`${base}/index.json`)).json();
    // Dynamische Clips (KI-erzeugt, BONES-SEED) werden erst bei Bedarf geladen (loadOne) –
    // es können Hunderte werden.
    const startup = index.filter((entry) => !entry.tags?.includes("dynamic"));
    await Promise.all(startup.map(async (entry) => {
      const data = await (await fetch(`${base}/${entry.name}.json`)).json();
      this.clips[entry.name] = new Clip(data);
    }));
    return this;
  }

  // Einen einzelnen Clip nachladen (z. B. eine gerade erzeugte Bewegung). Der Name wird
  // vorher geprüft, weil er aus einer Nachricht stammt und Teil eines Pfads wird.
  async loadOne(base, name) {
    if (this.clips[name]) return this.clips[name];
    if (!/^[a-z0-9_]+$/.test(name)) throw new Error(`ungültiger Clipname ${name}`);
    const data = await (await fetch(`${base}/${name}.json`, { cache: "no-store" })).json();
    this.clips[name] = new Clip(data);
    return this.clips[name];
  }

  get(name) { return this.clips[name]; }
}

// Spielt Clips mit Überblendung ab. Jede Ebene: {clip, t, w}. Die oberste Ebene
// blendet ein, alle anderen gleichzeitig aus.
export class Animator {
  constructor(library) {
    this.lib = library;
    this.layers = [];
    this.fade = 0.25;
  }

  get current() { return this.layers[this.layers.length - 1]; }

  // spec: {clip, time?, rate?, fade?, restart?}
  //   time   – feste Zeit im Clip (z. B. zum Zurückspulen oder Einfrieren)
  //   rate   – Abspielgeschwindigkeit (1 = normal), wenn time fehlt
  //   restart– Clip neu starten, auch wenn er schon läuft (Einmal-Clips)
  update(spec, dt) {
    const clip = this.lib.get(spec.clip);
    if (!clip) return;
    let top = this.current;
    if (!top || top.clip !== clip || spec.restart) {
      top = { clip, t: spec.time ?? 0, w: this.layers.length ? 0 : 1 };
      this.layers.push(top);
      this.fade = spec.fade ?? 0.25;
    }
    // Zeiten fortschreiben (auch ausblendende Ebenen laufen weiter -> kein Einfrieren).
    for (const layer of this.layers) {
      if (layer === top && spec.time !== undefined && spec.time !== null) layer.t = spec.time;
      else layer.t += dt * (layer === top ? (spec.rate ?? 1) : 1);
    }
    // Gewichte: oberste Ebene blendet ein, Rest proportional aus.
    const step = this.fade > 0 ? dt / this.fade : 1;
    top.w = Math.min(1, top.w + step);
    const rest = 1 - top.w;
    const others = this.layers.filter((l) => l !== top);
    const sum = others.reduce((s, l) => s + l.w, 0) || 1;
    for (const l of others) l.w = (l.w / sum) * rest;
    this.layers = this.layers.filter((l) => l === top || l.w > 0.001);
  }

  // Liefert gemischte Deltas: {bones: Map(name -> Quaternion), hips: Vector3}.
  sample(boneNames) {
    const bones = new Map();
    const hips = new THREE.Vector3();
    let acc = 0;
    const q = new THREE.Quaternion();
    const p = new THREE.Vector3();
    for (const layer of this.layers) {
      if (layer.w <= 0) continue;
      acc += layer.w;
      const k = layer.w / acc;   // schrittweises gewichtetes Mittel
      for (const name of boneNames) {
        if (!layer.clip.boneQuat(name, layer.t, q)) continue;
        const cur = bones.get(name);
        if (!cur) bones.set(name, q.clone());
        else cur.slerp(q, k);
      }
      layer.clip.hipsPos(layer.t, p);
      if (layer.shift) p.sub(layer.shift);
      hips.lerp(p, k);
    }
    return { bones, hips };
  }

  // Root Motion übernommen: alle laufenden Ebenen um diesen Versatz (Beinlängen)
  // zurückschieben, damit der Körper an derselben Stelle bleibt.
  shiftAll(offset) {
    for (const layer of this.layers) layer.shift = (layer.shift || new THREE.Vector3()).add(offset);
  }

  // Wie weit ist der aktuelle (oberste) Clip? 0..1 bei Einmal-Clips.
  progress() {
    const top = this.current;
    return top ? Math.min(1, top.t / top.clip.duration) : 1;
  }
}
