/** The glass capsule's shader.
 *
 * Ported from the classic panel unchanged, because the maths is the part that
 * already worked: a rounded-rect distance field gives the surface normal, and the
 * normal drives a convex-lens UV displacement with per-channel dispersion. The
 * "content" it refracts is drawn analytically in the fragment shader (track,
 * liquid, rulings, meniscus), so the numbers stay in the DOM where they belong
 * and are crisp.
 *
 * Two deliberate changes:
 *   * colours are read from the tokens on every draw, so a theme switch repaints
 *     correctly (the classic panel did the same — keep it);
 *   * prefers-reduced-transparency zeroes the displacement instead of drawing a
 *     different thing, so the geometry never jumps.
 */

import { useEffect, useRef } from "react"
import { cssVar } from "../theme"

const VS = `#version 300 es
in vec2 a_pos;
void main(){ gl_Position = vec4(a_pos, 0.0, 1.0); }`

const FS = `#version 300 es
precision highp float;
out vec4 fragColor;

uniform vec2  u_res;
uniform float u_pct;
uniform vec3  u_track;
uniform vec3  u_rim;
uniform float u_lens;
uniform float u_ticks;
uniform vec3  u_spec;
uniform vec3  u_r0;
uniform vec3  u_r1;
uniform vec3  u_r2;
uniform vec3  u_r3;
uniform vec3  u_r4;

float sdPill(vec2 p, vec2 b, float r){
  vec2 q = abs(p) - b + r;
  return min(max(q.x, q.y), 0.0) + length(max(q, 0.0)) - r;
}

float hash11(float n){
  return fract(sin(n * 127.1) * 43758.5453);
}

/* One scale for every quota bar: teal = plenty left, amber = halfway, orange =
   close, red = nearly spent. Both bars share it, so a full bar and an empty one
   are obviously the same instrument. */
vec3 ramp(float t){
  t = clamp(t, 0.0, 1.0);
  if (t < 0.38) return mix(u_r0, u_r1, t / 0.38);
  if (t < 0.62) return mix(u_r1, u_r2, (t - 0.38) / 0.24);
  if (t < 0.82) return mix(u_r2, u_r3, (t - 0.62) / 0.20);
  return mix(u_r3, u_r4, (t - 0.82) / 0.18);
}

vec3 under(vec2 px){
  vec2 uv = px / u_res;
  float x = clamp(uv.x, 0.0, 1.0);

  /* dark inner well, slightly lighter toward the top like a lit tube */
  vec3 c = mix(u_track * 0.62, u_track * 1.35, smoothstep(0.0, 1.0, uv.y));

  float inside = smoothstep(u_pct + 0.0015, u_pct - 0.0015, x);

  /* Both bars index the shared ramp by POSITION, so the same x is the same colour
     on both. A bar 2% full shows only the teal end; one at 88% is orange going red
     exactly where it runs out. */
  vec3 hot = ramp(x);
  vec3 hotTop = ramp(x) * 1.22;

  vec3 liquid = mix(hot * 0.80, hotTop, smoothstep(0.0, 1.0, uv.y));
  liquid = mix(liquid, hotTop, smoothstep(0.75, 1.0, uv.y) * 0.30);
  c = mix(c, liquid, inside);

  /* dense engraved rulings: the thing the magnifier bends */
  float fine   = fract(x * 690.0);
  float ticksF = 1.0 - smoothstep(0.0, 0.42, fine);
  float major  = fract(x * 46.0);
  float ticksM = 1.0 - smoothstep(0.0, 0.16, major);
  c = mix(c, c + 0.085, ticksF * 0.55 * u_ticks);
  c = mix(c, c + 0.16,  ticksM * 0.8 * u_ticks);

  float seg = x * 5.0;
  float slab = 1.0 - abs(fract(seg) - 0.5) * 2.0;
  float inBand = smoothstep(0.62, 0.86, uv.y) * (1.0 - smoothstep(0.86, 0.97, uv.y));
  c = mix(c, c + 0.10, smoothstep(0.55, 0.95, slab) * inBand * 0.45);

  /* the meniscus: real edge, dark below, bright above */
  float hx = (x - u_pct);
  float edgeW = 2.2 / u_res.x;
  float men = exp(-pow(hx / (edgeW * 2.5), 2.0)) * inside;
  c = mix(c, hotTop * 1.15, men * 0.65);
  c = mix(c, c * 0.55, exp(-pow((hx - edgeW * 2.0) / (edgeW * 3.0), 2.0)) * inside * 0.5);

  float mark = 1.0 - smoothstep(0.0, 1.4 / u_res.x * 46.0, abs(hx));
  c = mix(c, hot, mark * 0.9);

  float grain = hash11(floor(px.x * 0.5) + floor(px.y * 0.5) * 57.0);
  c += (grain - 0.5) * 0.022;

  return c;
}

void main(){
  vec2 px = gl_FragCoord.xy;
  vec2 hres = u_res * 0.5;
  vec2 b = hres - 1.5;
  float r = hres.y - 1.0;

  vec2 p = px - hres;
  float d = sdPill(p, b, r);
  float cover = 1.0 - smoothstep(-1.2, 1.2, d);
  if (cover < 0.004){ fragColor = vec4(0.0); return; }

  float e = 1.5;
  vec2 n = normalize(vec2(
    sdPill(p + vec2(e, 0.0), b, r) - sdPill(p - vec2(e, 0.0), b, r),
    sdPill(p + vec2(0.0, e), b, r) - sdPill(p - vec2(0.0, e), b, r)
  ) + vec2(1e-6));

  float thick = smoothstep(-b.y * 0.92, 0.0, d);
  thick = pow(clamp(thick, 0.0, 1.0), 1.9);

  /* the capsule is wide and shallow, so the horizontal pull is much stronger
     than the vertical one — symmetric displacement made the glass invisible */
  vec2 pulled = vec2(n.x * 2.4, n.y * 0.45);
  vec2 disp = normalize(pulled + vec2(1e-6)) * thick * u_lens * 26.0;

  vec3 col;
  col.r = under(px + disp * 1.12).r;
  col.g = under(px + disp * 1.00).g;
  col.b = under(px + disp * 0.88).b;

  float topArc = smoothstep(0.55, 0.93, p.y / hres.y);
  float botArc = smoothstep(0.62, 0.94, -p.y / hres.y);
  col += u_spec * topArc * 0.40;
  col += u_spec * botArc * 0.13;

  float fres = pow(thick, 2.6);
  float rimL = smoothstep(0.30, 1.0, -(n.x * 0.5 + 0.5)) * fres;
  float rimR = smoothstep(0.30, 1.0,  (n.x * 0.5 + 0.5)) * fres;
  col += u_rim * (rimL + rimR) * 0.85;
  col += u_rim * fres * 0.22;

  col *= mix(0.62, 1.0, smoothstep(0.0, 0.30, 1.0 - p.y / hres.y * 0.5));

  col.r += rimL * 0.055;
  col.b += rimR * 0.045;

  fragColor = vec4(col, cover);
}`

const RAMP_FALLBACK = ["#4f9d9a", "#8d9c4e", "#cf9a3c", "#d1703a", "#e5484d"]

function hexToRgb(h: string): [number, number, number] {
  let s = h.trim().replace("#", "")
  if (s.length === 3)
    s = s
      .split("")
      .map((c) => c + c)
      .join("")
  return [
    parseInt(s.slice(0, 2), 16) / 255,
    parseInt(s.slice(2, 4), 16) / 255,
    parseInt(s.slice(4, 6), 16) / 255,
  ]
}

function compile(gl: WebGL2RenderingContext, type: number, src: string) {
  const s = gl.createShader(type)
  if (!s) throw new Error("createShader failed")
  gl.shaderSource(s, src)
  gl.compileShader(s)
  if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
    const log = gl.getShaderInfoLog(s)
    gl.deleteShader(s)
    throw new Error(log || "shader compile failed")
  }
  return s
}

type LensHandle = {
  set: (pct: number) => void
  redraw: () => void
  ok: boolean
}

/**
 * Attach the lens to a canvas. Returns a ref you pass to <canvas ref={...}>.
 * When WebGL2 is unavailable the canvas stays transparent and the CSS capsule
 * underneath is the fallback, so the reading is still correct.
 */
export function useLens(pct: number) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const handle = useRef<LensHandle | null>(null)
  const pctRef = useRef(pct)

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const gl = canvas.getContext("webgl2", {
      alpha: true,
      antialias: true,
      premultipliedAlpha: false,
      depth: false,
      stencil: false,
    })
    if (!gl) {
      handle.current = null
      return
    }
    const ctx = gl

    let prog: WebGLProgram
    const u: Record<string, WebGLUniformLocation | null> = {}
    try {
      const vs = compile(gl, gl.VERTEX_SHADER, VS)
      const fs = compile(gl, gl.FRAGMENT_SHADER, FS)
      const p = gl.createProgram()
      if (!p) throw new Error("createProgram failed")
      prog = p
      gl.attachShader(prog, vs)
      gl.attachShader(prog, fs)
      gl.linkProgram(prog)
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
        throw new Error(gl.getProgramInfoLog(prog) || "link failed")
      }
      gl.useProgram(prog)

      const buf = gl.createBuffer()
      gl.bindBuffer(gl.ARRAY_BUFFER, buf)
      gl.bufferData(
        gl.ARRAY_BUFFER,
        new Float32Array([-1, -1, 1, -1, -1, 1, -1, 1, 1, -1, 1, 1]),
        gl.STATIC_DRAW,
      )
      const loc = ctx.getAttribLocation(prog, "a_pos")
      gl.enableVertexAttribArray(loc)
      gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0)

      for (const name of [
        "u_res",
        "u_pct",
        "u_track",
        "u_rim",
        "u_lens",
        "u_ticks",
        "u_spec",
        "u_r0",
        "u_r1",
        "u_r2",
        "u_r3",
        "u_r4",
      ]) {
        u[name] = gl.getUniformLocation(prog, name)
      }
    } catch (err) {
      console.warn("[lens]", (err as Error).message)
      return
    }

    gl.enable(gl.BLEND)
    gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA)

    const rt = window.matchMedia("(prefers-reduced-transparency: reduce)")

    function resize() {
      const dpr = Math.min(window.devicePixelRatio || 1, 2)
      const w = Math.max(1, Math.round((canvas as HTMLCanvasElement).clientWidth * dpr))
      const h = Math.max(1, Math.round((canvas as HTMLCanvasElement).clientHeight * dpr))
      if ((canvas as HTMLCanvasElement).width !== w || (canvas as HTMLCanvasElement).height !== h) {
        ;(canvas as HTMLCanvasElement).width = w
        ;(canvas as HTMLCanvasElement).height = h
        ctx.viewport(0, 0, w, h)
      }
    }

    function draw() {
      resize()
      const strength = rt.matches ? 0 : 1
      ctx.clearColor(0, 0, 0, 0)
      ctx.clear(ctx.COLOR_BUFFER_BIT)
      ctx.useProgram(prog)
      ctx.uniform2f(u.u_res, canvas!.width, canvas!.height)
      ctx.uniform1f(u.u_pct, Math.min(1, Math.max(0, pctRef.current / 100)))
      ctx.uniform3fv(u.u_track, hexToRgb(cssVar("--surface-2", "#2b2b2e")))
      ctx.uniform3fv(u.u_rim, hexToRgb(cssVar("--ramp-2", "#cf9a3c")))
      ctx.uniform1f(u.u_lens, strength)
      ctx.uniform1f(u.u_ticks, 1)
      const spec =
        document.documentElement.dataset.theme === "light" ? "#ffffff" : "#f3f0e6"
      ctx.uniform3fv(u.u_spec, hexToRgb(spec))
      for (let i = 0; i < 5; i++) {
        ctx.uniform3fv(u[`u_r${i}`], hexToRgb(cssVar(`--ramp-${i}`, RAMP_FALLBACK[i])))
      }
      ctx.drawArrays(ctx.TRIANGLES, 0, 6)
    }

    handle.current = {
      ok: true,
      set(p: number) {
        pctRef.current = p
        draw()
      },
      redraw: draw,
    }
    canvas.classList.add("live")
    canvas.parentElement?.classList.add("gl")

    draw()
    const onResize = () => draw()
    window.addEventListener("resize", onResize, { passive: true })
    rt.addEventListener?.("change", draw)

    // A theme switch changes the CSS custom properties this shader reads, but it
    // does not touch the canvas — so without this the bar keeps the previous
    // theme's colours (the dark track stayed black on the light page). Watching
    // the attribute is what the classic panel achieved with an explicit
    // lenses.x.redraw() in its theme handler; here it cannot be forgotten.
    const themeObserver = new MutationObserver(() => draw())
    themeObserver.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme"],
    })

    return () => {
      window.removeEventListener("resize", onResize)
      rt.removeEventListener?.("change", draw)
      themeObserver.disconnect()
      canvas.parentElement?.classList.remove("gl")
      handle.current = null
    }
  }, [])

  useEffect(() => {
    pctRef.current = pct
    handle.current?.set(pct)
  }, [pct])

  return { canvasRef, handle }
}

export function redrawLens(handle: LensHandle | null) {
  handle?.redraw()
}
