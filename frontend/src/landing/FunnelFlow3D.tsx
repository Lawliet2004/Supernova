import { useEffect, useRef, useState } from "react";
import { canUseWebGL } from "./Hero3D";

const reducedMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

// Stage positions down the funnel (0 = top) and the share of leads that continue past each.
export const FUNNEL_STAGES = [
  { label: "Leads", at: 0.0, pass: 1 },
  { label: "Qualified", at: 0.3, pass: 0.6 },
  { label: "Opportunity", at: 0.58, pass: 0.5 },
  { label: "Won", at: 0.86, pass: 0.55 },
];
const TOP_Y = 3.2;
const BOTTOM_Y = -2.2;
const TOP_R = 3.3;
const BOTTOM_R = 0.75;
const N = 420;

/** Deterministic pseudo-random in [0, 1). */
const rnd = (i: number, salt: number) => {
  const x = Math.sin(i * 12.9898 + salt * 78.233) * 43758.5453;
  return x - Math.floor(x);
};

/** Stage index (1..3) at which particle i drops out, or 0 if it converts. */
function dropStage(i: number) {
  let alive = 1;
  for (let s = 1; s < FUNNEL_STAGES.length; s++) {
    alive = FUNNEL_STAGES[s].pass;
    if (rnd(i, s) > alive) return s;
  }
  return 0;
}

const radiusAt = (p: number) => TOP_R + (BOTTOM_R - TOP_R) * Math.pow(p, 0.85);
const yAt = (p: number) => TOP_Y + (BOTTOM_Y - TOP_Y) * p;

/**
 * A 3D sales funnel: leads spiral down through glowing stage rings. Leads that drop out at a
 * stage are flung outward in orange and fade; leads that close turn green and pool at the bottom.
 */
export function FunnelFlow3D() {
  const mountRef = useRef<HTMLDivElement>(null);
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
          const camera = new THREE.PerspectiveCamera(40, 1, 0.1, 100);
          const disposables: { dispose(): void }[] = [];
          const track = <T extends { dispose(): void }>(x: T) => (disposables.push(x), x);
          const world = new THREE.Group();
          scene.add(world);
          // Additive colour, but alpha untouched: on the transparent canvas a faded (black) particle
          // then disappears instead of leaving a dark speck over the page background.
          const glow = {
            blending: THREE.CustomBlending,
            blendEquation: THREE.AddEquation,
            blendSrc: THREE.SrcAlphaFactor,
            blendDst: THREE.OneFactor,
            blendSrcAlpha: THREE.ZeroFactor,
            blendDstAlpha: THREE.OneFactor,
          } as const;

          // Funnel shell: a translucent lathe surface plus vertical "rib" lines.
          const profile: InstanceType<typeof THREE.Vector2>[] = [];
          for (let k = 0; k <= 24; k++) {
            const p = k / 24;
            profile.push(new THREE.Vector2(radiusAt(p), yAt(p)));
          }
          const shell = new THREE.Mesh(
            track(new THREE.LatheGeometry(profile, 64)),
            track(new THREE.MeshBasicMaterial({ color: "#3987e5", transparent: true, opacity: 0.07, side: THREE.DoubleSide, depthWrite: false })),
          );
          world.add(shell);
          const ribPts: number[] = [];
          for (let r = 0; r < 16; r++) {
            const a = (r / 16) * Math.PI * 2;
            for (let k = 0; k < 24; k++) {
              const p0 = k / 24;
              const p1 = (k + 1) / 24;
              ribPts.push(Math.cos(a) * radiusAt(p0), yAt(p0), Math.sin(a) * radiusAt(p0));
              ribPts.push(Math.cos(a) * radiusAt(p1), yAt(p1), Math.sin(a) * radiusAt(p1));
            }
          }
          const ribGeo = track(new THREE.BufferGeometry());
          ribGeo.setAttribute("position", new THREE.Float32BufferAttribute(ribPts, 3));
          world.add(new THREE.LineSegments(ribGeo, track(new THREE.LineBasicMaterial({ color: "#3987e5", transparent: true, opacity: 0.16 }))));

          // Stage rings
          const ringMats: InstanceType<typeof THREE.MeshBasicMaterial>[] = [];
          FUNNEL_STAGES.forEach((s, i) => {
            const mat = track(new THREE.MeshBasicMaterial({ color: i === FUNNEL_STAGES.length - 1 ? "#1baf7a" : "#9fc8ff", transparent: true, opacity: 0.55 }));
            ringMats.push(mat);
            const ring = new THREE.Mesh(track(new THREE.TorusGeometry(radiusAt(s.at), 0.03, 8, 96)), mat);
            ring.rotation.x = Math.PI / 2;
            ring.position.y = yAt(s.at);
            world.add(ring);
          });

          // Won pool: glowing disc under the funnel.
          const poolMat = track(new THREE.MeshBasicMaterial({ color: "#1baf7a", transparent: true, opacity: 0.25, depthWrite: false, ...glow }));
          const pool = new THREE.Mesh(track(new THREE.CircleGeometry(1.6, 48)), poolMat);
          pool.rotation.x = -Math.PI / 2;
          pool.position.y = BOTTOM_Y - 0.9;
          world.add(pool);

          // Particles
          const pos = new Float32Array(N * 3);
          const col = new Float32Array(N * 3);
          const geo = track(new THREE.BufferGeometry());
          geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
          geo.setAttribute("color", new THREE.BufferAttribute(col, 3));
          const pts = new THREE.Points(
            geo,
            track(new THREE.PointsMaterial({ size: 0.11, vertexColors: true, transparent: true, opacity: 0.95, depthWrite: false, ...glow })),
          );
          world.add(pts);
          const seeds = Array.from({ length: N }, (_, i) => ({
            phase: rnd(i, 9) * Math.PI * 2,
            speed: 0.07 + rnd(i, 7) * 0.035,
            offset: rnd(i, 5),
            jitter: 0.82 + rnd(i, 3) * 0.16,
            drop: dropStage(i),
          }));
          const blue = new THREE.Color("#6da7ec");
          const white = new THREE.Color("#dbe9ff");
          const orange = new THREE.Color("#ff7a45");
          const green = new THREE.Color("#3ee0a1");
          const c = new THREE.Color();
          const bg = new THREE.Color(0, 0, 0);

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

          const clock = new THREE.Clock();
          const reduced = reducedMotion();
          let raf = 0;
          const frame = () => {
            const t = reduced ? 14 : clock.getElapsedTime();
            for (let i = 0; i < N; i++) {
              const s = seeds[i];
              const life = (t * s.speed + s.offset) % 1.25; // 0..1 in the funnel, 1..1.25 in the pool
              const dropAt = s.drop ? FUNNEL_STAGES[s.drop].at : 2;
              let x: number;
              let y: number;
              let z: number;
              if (life < dropAt && life <= 1) {
                // Spiralling down inside the funnel.
                const p = life;
                const a = s.phase + p * 7 + t * 0.25;
                const r = radiusAt(p) * s.jitter;
                x = Math.cos(a) * r;
                z = Math.sin(a) * r;
                y = yAt(p);
                c.copy(blue).lerp(white, Math.max(0, 1 - p * 3));
                if (s.drop === 0 && p > FUNNEL_STAGES[3].at) c.copy(blue).lerp(green, (p - FUNNEL_STAGES[3].at) / (1 - FUNNEL_STAGES[3].at));
              } else if (s.drop) {
                // Dropped out: flung outward and down, fading.
                const k = Math.min(1, (life - dropAt) / 0.22);
                const a = s.phase + dropAt * 7 + t * 0.25;
                const r = radiusAt(dropAt) * s.jitter + k * 2.4;
                x = Math.cos(a) * r;
                z = Math.sin(a) * r;
                y = yAt(dropAt) - k * k * 2.2;
                c.copy(orange).lerp(bg, k);
              } else {
                // Won: settle into the pool and glow.
                const k = Math.min(1, (life - 1) / 0.25);
                const a = s.phase + 7 + t * 0.25 + k * 2;
                const r = BOTTOM_R * s.jitter * (1 + k * 0.9);
                x = Math.cos(a) * r;
                z = Math.sin(a) * r;
                y = BOTTOM_Y - k * 0.85;
                c.copy(green).lerp(bg, Math.max(0, k - 0.6) * 2.5);
              }
              pos[i * 3] = x;
              pos[i * 3 + 1] = y;
              pos[i * 3 + 2] = z;
              col[i * 3] = c.r;
              col[i * 3 + 1] = c.g;
              col[i * 3 + 2] = c.b;
            }
            geo.attributes.position.needsUpdate = true;
            geo.attributes.color.needsUpdate = true;
            ringMats.forEach((m, i) => (m.opacity = 0.35 + 0.3 * (0.5 + 0.5 * Math.sin(t * 2 - i * 0.9))));
            poolMat.opacity = 0.18 + 0.1 * (0.5 + 0.5 * Math.sin(t * 1.6));
            world.rotation.y = reduced ? 0.4 : t * 0.08;
            const back = camera.aspect < 1.2 ? 13.5 : 11.5;
            camera.position.set(pointer.x * 1.4, 4.2 - pointer.y * 1.2, back);
            camera.lookAt(0, camera.aspect < 1.2 ? 0.9 : 0.6, 0);
            renderer.render(scene, camera);
          };
          const loop = () => {
            frame();
            raf = requestAnimationFrame(loop);
          };
          const start = () => {
            if (!raf && !reduced && !document.hidden) raf = requestAnimationFrame(loop);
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

  // Cumulative share of leads reaching each stage, for the legend and the 2D fallback.
  let share = 1;
  const reach = FUNNEL_STAGES.map((s) => (share *= s.pass));
  return (
    <div className={`funnel3d ${mode}`} ref={mountRef}>
      <ol className="funnel-legend" aria-hidden="true">
        {FUNNEL_STAGES.map((s, i) => (
          <li key={s.label} className={i === FUNNEL_STAGES.length - 1 ? "won" : ""}>
            <b>{s.label}</b> {Math.round(reach[i] * 100)}%
          </li>
        ))}
        <li className="lost">Dropped out</li>
      </ol>
      {mode === "fallback" && (
        <div className="funnel-fallback" aria-hidden="true">
          {FUNNEL_STAGES.map((s, i) => (
            <span key={s.label} className={i === FUNNEL_STAGES.length - 1 ? "won" : ""} style={{ width: `${30 + reach[i] * 70}%`, animationDelay: `${i * 120}ms` }}>
              {s.label}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
