import { useEffect, useRef, useState } from "react";

/** True when the browser can create a WebGL context (false in tests / old devices). */
export function canUseWebGL(): boolean {
  try {
    const c = document.createElement("canvas");
    return !!(c.getContext("webgl2") || c.getContext("webgl"));
  } catch {
    return false;
  }
}

const prefersReducedMotion = () =>
  typeof window !== "undefined" &&
  window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

const VERTEX = /* glsl */ `
  uniform float uTime;
  uniform float uAmp;
  varying float vDisp;
  varying vec3 vNormal;
  varying vec3 vView;
  void main() {
    vec3 p = position;
    float t = uTime;
    float d = sin(p.x * 3.1 + t * 1.7) * sin(p.y * 3.7 + t * 1.3) * sin(p.z * 2.9 + t * 0.9);
    d += 0.5 * sin(p.y * 7.0 - t * 2.3) * sin(p.x * 6.0 + t * 1.1);
    d *= uAmp;
    vDisp = d;
    vec3 displaced = p + normal * d;
    vec4 mv = modelViewMatrix * vec4(displaced, 1.0);
    vNormal = normalize(normalMatrix * normal);
    vView = normalize(-mv.xyz);
    gl_Position = projectionMatrix * mv;
  }
`;

const FRAGMENT = /* glsl */ `
  uniform vec3 uColorA;
  uniform vec3 uColorB;
  uniform vec3 uColorC;
  varying float vDisp;
  varying vec3 vNormal;
  varying vec3 vView;
  void main() {
    float fresnel = pow(1.0 - max(dot(vNormal, vView), 0.0), 2.2);
    vec3 base = mix(uColorA, uColorB, smoothstep(-0.15, 0.25, vDisp));
    vec3 col = mix(base * 0.55, uColorC, fresnel * 0.85);
    gl_FragColor = vec4(col + fresnel * 0.35, 0.92);
  }
`;

export function Hero3D() {
  const mountRef = useRef<HTMLDivElement>(null);
  const [mode, setMode] = useState<"loading" | "webgl" | "fallback">("loading");

  useEffect(() => {
    const mount = mountRef.current;
    if (!mount) return;
    if (!canUseWebGL()) {
      setMode("fallback");
      return;
    }
    let disposed = false;
    let cleanup = () => {};

    void import("three").then((THREE) => {
      if (disposed || !mountRef.current) return;
      const reduced = prefersReducedMotion();
      let renderer: InstanceType<typeof THREE.WebGLRenderer>;
      try {
        renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: "low-power" });
      } catch {
        setMode("fallback");
        return;
      }
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
      renderer.setClearColor(0x000000, 0);
      mount.appendChild(renderer.domElement);
      renderer.domElement.setAttribute("aria-hidden", "true");

      const scene = new THREE.Scene();
      const camera = new THREE.PerspectiveCamera(42, 1, 0.1, 100);
      camera.position.set(0, 0, 7.2);

      // Core voice orb
      const orbGeo = new THREE.IcosahedronGeometry(1.35, 48);
      const orbMat = new THREE.ShaderMaterial({
        vertexShader: VERTEX,
        fragmentShader: FRAGMENT,
        transparent: true,
        uniforms: {
          uTime: { value: 0 },
          uAmp: { value: 0.12 },
          uColorA: { value: new THREE.Color("#2a78d6") },
          uColorB: { value: new THREE.Color("#1baf7a") },
          uColorC: { value: new THREE.Color("#9fc8ff") },
        },
      });
      const orb = new THREE.Mesh(orbGeo, orbMat);
      scene.add(orb);

      // Wireframe shell
      const shellGeo = new THREE.WireframeGeometry(new THREE.IcosahedronGeometry(1.95, 2));
      const shellMat = new THREE.LineBasicMaterial({ color: "#6da7ec", transparent: true, opacity: 0.18 });
      const shell = new THREE.LineSegments(shellGeo, shellMat);
      scene.add(shell);

      // Orbit rings
      const rings = new THREE.Group();
      const ringMat = new THREE.MeshBasicMaterial({ color: "#86b6ef", transparent: true, opacity: 0.45 });
      const ringGeos: InstanceType<typeof THREE.TorusGeometry>[] = [];
      [2.35, 2.7, 3.05].forEach((r, i) => {
        const g = new THREE.TorusGeometry(r, 0.008, 8, 220);
        ringGeos.push(g);
        const m = new THREE.Mesh(g, ringMat);
        m.rotation.x = Math.PI / 2 + (i - 1) * 0.45;
        m.rotation.y = i * 0.6;
        rings.add(m);
      });
      scene.add(rings);

      // Particle field
      const count = 1400;
      const positions = new Float32Array(count * 3);
      for (let i = 0; i < count; i++) {
        const r = 2.6 + Math.random() * 2.4;
        const theta = Math.random() * Math.PI * 2;
        const phi = Math.acos(2 * Math.random() - 1);
        positions[i * 3] = r * Math.sin(phi) * Math.cos(theta);
        positions[i * 3 + 1] = r * Math.sin(phi) * Math.sin(theta);
        positions[i * 3 + 2] = r * Math.cos(phi);
      }
      const dotsGeo = new THREE.BufferGeometry();
      dotsGeo.setAttribute("position", new THREE.BufferAttribute(positions, 3));
      const dotsMat = new THREE.PointsMaterial({
        color: "#9ec5f4",
        size: 0.022,
        transparent: true,
        opacity: 0.75,
        depthWrite: false,
        blending: THREE.AdditiveBlending,
      });
      const dots = new THREE.Points(dotsGeo, dotsMat);
      scene.add(dots);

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
        const rect = mount.getBoundingClientRect();
        pointer.x = ((e.clientX - rect.left) / rect.width - 0.5) * 2;
        pointer.y = ((e.clientY - rect.top) / rect.height - 0.5) * 2;
      };
      window.addEventListener("pointermove", onPointer, { passive: true });

      const clock = new THREE.Clock();
      let raf = 0;
      let visible = true;
      const frame = () => {
        const t = clock.getElapsedTime();
        // Speech-like envelope: syllables riding on slower phrases.
        const speech = 0.5 + 0.5 * Math.sin(t * 0.9);
        const syllables = Math.abs(Math.sin(t * 5.3) * Math.sin(t * 3.1 + 1.2));
        orbMat.uniforms.uTime.value = t;
        orbMat.uniforms.uAmp.value = 0.07 + 0.16 * speech * syllables;
        orb.rotation.y = t * 0.12;
        shell.rotation.y = -t * 0.06;
        shell.rotation.x = t * 0.03;
        rings.rotation.z = t * 0.08;
        rings.rotation.y = Math.sin(t * 0.2) * 0.3;
        dots.rotation.y = t * 0.025;
        camera.position.x += (pointer.x * 0.6 - camera.position.x) * 0.04;
        camera.position.y += (-pointer.y * 0.4 - camera.position.y) * 0.04;
        camera.lookAt(0, 0, 0);
        renderer.render(scene, camera);
      };
      const loop = () => {
        frame();
        raf = requestAnimationFrame(loop);
      };
      const start = () => {
        if (!raf && visible && !document.hidden && !reduced) raf = requestAnimationFrame(loop);
      };
      const stop = () => {
        cancelAnimationFrame(raf);
        raf = 0;
      };
      const io = new IntersectionObserver(([entry]) => {
        visible = entry.isIntersecting;
        if (visible) start();
        else stop();
      });
      io.observe(mount);
      const onVisibility = () => (document.hidden ? stop() : start());
      document.addEventListener("visibilitychange", onVisibility);

      frame(); // always draw one frame (the only one under reduced motion)
      start();
      setMode("webgl");

      cleanup = () => {
        stop();
        io.disconnect();
        ro.disconnect();
        window.removeEventListener("pointermove", onPointer);
        document.removeEventListener("visibilitychange", onVisibility);
        [orbGeo, shellGeo, dotsGeo, ...ringGeos].forEach((g) => g.dispose());
        [orbMat, shellMat, ringMat, dotsMat].forEach((m) => m.dispose());
        renderer.dispose();
        renderer.domElement.remove();
      };
    });

    return () => {
      disposed = true;
      cleanup();
    };
  }, []);

  return (
    <div className={`hero3d ${mode}`} ref={mountRef}>
      {mode !== "webgl" && (
        <div className="orb-fallback" aria-hidden="true">
          <span />
          <span />
          <span />
        </div>
      )}
    </div>
  );
}
