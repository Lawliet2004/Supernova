import { useEffect, useRef, useState } from "react";
import { canUseWebGL } from "./Hero3D";

const reducedMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

const SHIELD_R = 1.75;
const OUTER_R = 5.2;
const THREATS = 9;
const KINDS = ["Phishing email", "Look-alike domain", "Invoice fraud", "Spoofed sender", "Malicious link"];

/**
 * Threats arc in from the internet (an outer point cloud) toward your company at the centre
 * and break on a shield dome. Each impact sends out a ripple, flashes the shield and bumps a
 * counter. Purely illustrative.
 */
export function ThreatShield3D() {
  const mountRef = useRef<HTMLDivElement>(null);
  const countRef = useRef<HTMLSpanElement>(null);
  const kindRef = useRef<HTMLSpanElement>(null);
  const [mode, setMode] = useState<"idle" | "webgl" | "fallback">("idle");

  useEffect(() => {
    const mount = mountRef.current;
    if (!mount) return;
    if (!canUseWebGL()) {
      setMode("fallback");
      return;
    }
    let disposed = false;
    let cleanup = () => {};
    const gate = new IntersectionObserver(
      ([entry]) => {
        if (!entry.isIntersecting) return;
        gate.disconnect();
        void import("three").then((THREE) => {
          if (disposed) return;
          let renderer: InstanceType<typeof THREE.WebGLRenderer>;
          try {
            renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: "low-power" });
          } catch {
            setMode("fallback");
            return;
          }
          renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
          mount.appendChild(renderer.domElement);
          renderer.domElement.setAttribute("aria-hidden", "true");
          const scene = new THREE.Scene();
          const camera = new THREE.PerspectiveCamera(42, 1, 0.1, 100);
          camera.position.set(0, 1.2, 9.6);
          const world = new THREE.Group();
          scene.add(world);
          const disposables: { dispose(): void }[] = [];
          const track = <T extends { dispose(): void }>(x: T) => (disposables.push(x), x);

          // Company core
          const core = new THREE.Mesh(
            track(new THREE.OctahedronGeometry(0.42, 0)),
            track(new THREE.MeshBasicMaterial({ color: "#9fc8ff", wireframe: true })),
          );
          world.add(core);
          const coreGlow = new THREE.Mesh(
            track(new THREE.SphereGeometry(0.3, 24, 24)),
            track(new THREE.MeshBasicMaterial({ color: "#3987e5", transparent: true, opacity: 0.8 })),
          );
          world.add(coreGlow);

          // Shield: wireframe dome + translucent skin that flashes on impact
          const shieldWire = new THREE.LineSegments(
            track(new THREE.WireframeGeometry(new THREE.IcosahedronGeometry(SHIELD_R, 3))),
            track(new THREE.LineBasicMaterial({ color: "#1baf7a", transparent: true, opacity: 0.22 })),
          );
          world.add(shieldWire);
          const skinMat = track(new THREE.MeshBasicMaterial({ color: "#1baf7a", transparent: true, opacity: 0.05, depthWrite: false, side: THREE.DoubleSide }));
          const skin = new THREE.Mesh(track(new THREE.SphereGeometry(SHIELD_R * 0.995, 48, 48)), skinMat);
          world.add(skin);

          // The internet: faint point cloud on an outer sphere
          const cloudN = 700;
          const cloudArr = new Float32Array(cloudN * 3);
          const golden = Math.PI * (3 - Math.sqrt(5));
          for (let i = 0; i < cloudN; i++) {
            const y = 1 - (i / (cloudN - 1)) * 2;
            const r = Math.sqrt(1 - y * y);
            cloudArr.set([Math.cos(golden * i) * r * OUTER_R, y * OUTER_R, Math.sin(golden * i) * r * OUTER_R], i * 3);
          }
          const cloudGeo = track(new THREE.BufferGeometry());
          cloudGeo.setAttribute("position", new THREE.BufferAttribute(cloudArr, 3));
          world.add(new THREE.Points(cloudGeo, track(new THREE.PointsMaterial({ color: "#6da7ec", size: 0.035, transparent: true, opacity: 0.5 }))));

          // Threat pool
          const SEG = 48;
          const headGeo = track(new THREE.SphereGeometry(0.07, 12, 12));
          const headMat = track(new THREE.MeshBasicMaterial({ color: "#ff7a45" }));
          const trailMat = track(new THREE.LineBasicMaterial({ color: "#eb6834", transparent: true, opacity: 0.75 }));
          const ringGeo = track(new THREE.RingGeometry(0.08, 0.12, 40));
          type Threat = {
            curve: InstanceType<typeof THREE.QuadraticBezierCurve3>;
            head: InstanceType<typeof THREE.Mesh>;
            trail: InstanceType<typeof THREE.Line>;
            trailArr: Float32Array;
            ring: InstanceType<typeof THREE.Mesh>;
            ringMat: InstanceType<typeof THREE.MeshBasicMaterial>;
            start: number;
            dur: number;
            hitAt: number;
          };
          let seed = 7;
          const rand = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
          const threats: Threat[] = [];
          const spawn = (th: Threat, now: number) => {
            const u = rand() * 2 - 1;
            const phi = rand() * Math.PI * 2;
            const r = Math.sqrt(1 - u * u);
            const from = new THREE.Vector3(Math.cos(phi) * r, u, Math.sin(phi) * r).multiplyScalar(OUTER_R);
            const to = from.clone().normalize().applyAxisAngle(new THREE.Vector3(0, 1, 0), (rand() - 0.5) * 0.8).multiplyScalar(SHIELD_R);
            const mid = from.clone().add(to).multiplyScalar(0.5).normalize().multiplyScalar(OUTER_R * 0.95);
            th.curve = new THREE.QuadraticBezierCurve3(from, mid, to);
            const pts = th.curve.getPoints(SEG);
            pts.forEach((p, i) => th.trailArr.set([p.x, p.y, p.z], i * 3));
            th.trail.geometry.attributes.position.needsUpdate = true;
            th.trail.geometry.setDrawRange(0, 0);
            th.ring.position.copy(to);
            th.ring.lookAt(to.clone().multiplyScalar(2));
            th.ringMat.opacity = 0;
            th.start = now;
            th.dur = 1.6 + rand() * 1.4;
            th.hitAt = -1;
            th.head.visible = true;
          };
          for (let i = 0; i < THREATS; i++) {
            const trailArr = new Float32Array((SEG + 1) * 3);
            const tg = track(new THREE.BufferGeometry());
            tg.setAttribute("position", new THREE.BufferAttribute(trailArr, 3));
            const trail = new THREE.Line(tg, trailMat);
            const head = new THREE.Mesh(headGeo, headMat);
            const ringMat = track(new THREE.MeshBasicMaterial({ color: "#7ff0c4", transparent: true, opacity: 0, side: THREE.DoubleSide, depthWrite: false }));
            const ring = new THREE.Mesh(ringGeo, ringMat);
            world.add(trail, head, ring);
            const th: Threat = {
              trail,
              trailArr,
              head,
              ring,
              ringMat,
              curve: new THREE.QuadraticBezierCurve3(),
              start: 0,
              dur: 1,
              hitAt: -1,
            };
            spawn(th, -i * 0.45);
            threats.push(th);
          }

          const resize = () => {
            const w = mount.clientWidth || 1;
            const h = mount.clientHeight || 1;
            renderer.setSize(w, h, false);
            camera.aspect = w / h;
            camera.updateProjectionMatrix();
          };
          resize();
          const ro = new ResizeObserver(resize);
          ro.observe(mount);
          const pointer = { x: 0, y: 0 };
          const onPointer = (e: PointerEvent) => {
            const r = mount.getBoundingClientRect();
            pointer.x = ((e.clientX - r.left) / r.width - 0.5) * 2;
            pointer.y = ((e.clientY - r.top) / r.height - 0.5) * 2;
          };
          mount.addEventListener("pointermove", onPointer);

          let blocked = 1280;
          let flash = 0;
          const clock = new THREE.Clock();
          const reduced = reducedMotion();
          let raf = 0;
          const frame = () => {
            const dt = Math.min(clock.getDelta(), 0.05);
            const t = clock.elapsedTime;
            world.rotation.y += reduced ? 0 : dt * 0.08;
            world.rotation.x += (pointer.y * 0.25 - world.rotation.x) * 0.05;
            camera.position.x += (pointer.x * 1.5 - camera.position.x) * 0.04;
            camera.lookAt(0, 0, 0);
            core.rotation.y = t * 0.8;
            core.rotation.x = t * 0.4;
            coreGlow.scale.setScalar(1 + Math.sin(t * 3) * 0.08);
            for (const th of threats) {
              const p = (t - th.start) / th.dur;
              if (p < 0) {
                th.head.visible = false;
                continue;
              }
              if (th.hitAt < 0) {
                const q = Math.min(p, 1);
                th.head.visible = true;
                th.head.position.copy(th.curve.getPoint(q));
                const n = Math.floor(q * SEG) + 1;
                const tail = Math.max(0, n - 14);
                th.trail.geometry.setDrawRange(tail, n - tail);
                if (p >= 1) {
                  th.hitAt = t;
                  th.head.visible = false;
                  flash = 1;
                  blocked += 1;
                  if (countRef.current) countRef.current.textContent = blocked.toLocaleString();
                  if (kindRef.current) kindRef.current.textContent = KINDS[blocked % KINDS.length];
                }
              } else {
                const a = (t - th.hitAt) / 0.9;
                th.ring.scale.setScalar(1 + a * 5);
                th.ringMat.opacity = Math.max(0, 0.9 * (1 - a));
                const fade = Math.max(0, 1 - a * 2);
                th.trail.geometry.setDrawRange(SEG - Math.round(14 * fade), Math.round(14 * fade));
                if (a >= 1) spawn(th, t + rand() * 0.8);
              }
            }
            flash *= 0.92;
            skinMat.opacity = 0.05 + flash * 0.18;
            (shieldWire.material as InstanceType<typeof THREE.LineBasicMaterial>).opacity = 0.22 + flash * 0.4;
            renderer.render(scene, camera);
          };
          const loop = () => {
            frame();
            raf = requestAnimationFrame(loop);
          };
          const start = () => {
            if (!raf && !reduced && !document.hidden) {
              clock.getDelta();
              raf = requestAnimationFrame(loop);
            }
          };
          const stop = () => {
            cancelAnimationFrame(raf);
            raf = 0;
          };
          const vis = new IntersectionObserver(([en]) => (en.isIntersecting ? start() : stop()));
          vis.observe(mount);
          const onVis = () => (document.hidden ? stop() : start());
          document.addEventListener("visibilitychange", onVis);
          frame();
          start();
          setMode("webgl");

          cleanup = () => {
            stop();
            vis.disconnect();
            ro.disconnect();
            document.removeEventListener("visibilitychange", onVis);
            mount.removeEventListener("pointermove", onPointer);
            disposables.forEach((d) => d.dispose());
            renderer.dispose();
            renderer.domElement.remove();
          };
        });
      },
      { rootMargin: "300px" },
    );
    gate.observe(mount);
    return () => {
      disposed = true;
      gate.disconnect();
      cleanup();
    };
  }, []);

  return (
    <div className={`shield3d ${mode}`} ref={mountRef}>
      {mode === "webgl" && (
        <div className="shield-hud" aria-hidden="true">
          <span className="hud-label">Threats stopped (illustrative)</span>
          <span className="hud-count" ref={countRef}>
            1,280
          </span>
          <span className="hud-kind" ref={kindRef}>
            Phishing email
          </span>
        </div>
      )}
      {mode === "fallback" && (
        <div className="shield-fallback" aria-hidden="true">
          <span className="dome" />
          <span className="core" />
          {[0, 1, 2, 3, 4].map((i) => (
            <i key={i} style={{ transform: `rotate(${i * 72}deg)`, animationDelay: `${i * 0.5}s` }} />
          ))}
        </div>
      )}
    </div>
  );
}
