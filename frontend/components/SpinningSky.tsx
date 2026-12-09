"use client";

import { useEffect, useRef } from "react";
import base from "@/app/sky/base.webp";
import gain from "@/app/sky/gain.webp";
import hit1 from "@/app/sky/hit1.webp";
import hit2 from "@/app/sky/hit2.webp";
import streaks from "@/app/sky/streaks.webp";

const WIDTH = 1440, HEIGHT = 900; // the size the maps were baked at
const FRAME_MS = 1000 / 30;

const VERTEX = `attribute vec2 p; varying vec2 uv;
void main() { uv = vec2(p.x, -p.y) * 0.5 + 0.5; gl_Position = vec4(p, 0.0, 1.0); }`;

// The light paths were traced offline (scripts/render_spin.py). Here the streaks only slide around the disk.
const FRAGMENT = `precision highp float;
varying vec2 uv;
uniform sampler2D base, hit1, hit2, gain, streaks;
uniform float inner, outer; // turns made by the inner and outer disk
vec4 meet(vec3 m, float g) {
  g = g * g * 5.0;
  float r = m.z * 13.0;
  float a = atan(m.y * 2.0 - 1.0, m.x * 2.0 - 1.0) / 6.2831853;
  float v = (r - 2.7) / 10.3;
  float tex = 2.0 * mix(texture2D(streaks, vec2(a - inner, v)).r, texture2D(streaks, vec2(a - outer, v)).r, smoothstep(4.0, 9.0, r));
  float edge = smoothstep(2.7, 3.3, r) * (1.0 - smoothstep(7.0, 13.0, r));
  float heat = clamp(pow(3.0 / max(r, 0.1), 1.35), 0.0, 1.0);
  vec3 c = heat > 0.5 ? mix(vec3(1.0, 0.46, 0.10), vec3(1.0, 0.88, 0.66), heat * 2.0 - 1.0)
                      : mix(vec3(0.50, 0.10, 0.03), vec3(1.0, 0.46, 0.10), heat * 2.0);
  float opacity = clamp(edge * (0.25 + 0.75 * tex), 0.0, 0.93) * min(g * 6.0, 1.0);
  return vec4(c * (tex * edge * g * (heat * 2.2 + 0.12)), opacity);
}
void main() {
  vec3 g = texture2D(gain, uv).rgb;
  vec4 a = meet(texture2D(hit1, uv).rgb, g.r);
  vec4 b = meet(texture2D(hit2, uv).rgb, g.g);
  vec3 disk = pow(1.0 - exp(-(a.rgb + b.rgb * (1.0 - a.a)) * 1.45), vec3(0.8));
  vec3 sky = texture2D(base, uv).rgb * (1.0 - a.a) * (1.0 - b.a);
  gl_FragColor = vec4(disk + sky * (1.0 - disk), 1.0);
}`;

const url = (asset: string | { src: string }) => (typeof asset === "string" ? asset : asset.src);

function load(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = reject;
    image.src = src;
  });
}

/**
 * The black hole with its disk turning, drawn over the still picture. Whenever it cannot or should not
 * run (less motion asked for, data saver, no fast WebGL, a file missing) the still picture is what shows.
 */
export function SpinningSky() {
  const host = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = host.current;
    const saveData = (navigator as { connection?: { saveData?: boolean } }).connection?.saveData;
    if (!el || saveData || !window.matchMedia || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const canvas = document.createElement("canvas");
    canvas.width = WIDTH;
    canvas.height = HEIGHT;
    const gl = canvas.getContext("webgl", { alpha: false, antialias: false, depth: false, powerPreference: "low-power", failIfMajorPerformanceCaveat: true });
    if (!gl) return;
    el.appendChild(canvas);

    let frame = 0, last = -Infinity, gone = false;
    let draw: ((seconds: number) => void) | null = null;
    const tick = (now: number) => {
      frame = requestAnimationFrame(tick);
      if (now - last < FRAME_MS - 1) return; // 1ms of slack for uneven frame times
      last = now;
      draw!(now / 1000);
      el.dataset.live = "true";
    };
    const stop = () => { cancelAnimationFrame(frame); frame = 0; };
    const start = () => { if (draw && !frame && !document.hidden && !gone) frame = requestAnimationFrame(tick); };
    const onVisibility = () => (document.hidden ? stop() : start());
    const onLost = () => { gone = true; stop(); delete el.dataset.live; };
    document.addEventListener("visibilitychange", onVisibility);
    canvas.addEventListener("webglcontextlost", onLost);

    Promise.all([base, hit1, hit2, gain, streaks].map((a) => load(url(a)))).then((images) => {
      if (gone) return;
      const program = gl.createProgram()!;
      for (const [type, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]] as const) {
        const shader = gl.createShader(type)!;
        gl.shaderSource(shader, source);
        gl.compileShader(shader);
        gl.attachShader(program, shader);
      }
      gl.linkProgram(program);
      if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return;
      gl.useProgram(program);
      gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
      const p = gl.getAttribLocation(program, "p");
      gl.enableVertexAttribArray(p);
      gl.vertexAttribPointer(p, 2, gl.FLOAT, false, 0, 0);
      gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL, gl.NONE); // the maps are numbers, not colours
      ["base", "hit1", "hit2", "gain", "streaks"].forEach((name, unit) => {
        gl.activeTexture(gl.TEXTURE0 + unit);
        gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
        const wrap = name === "streaks" ? gl.REPEAT : gl.CLAMP_TO_EDGE;
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, wrap);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, images[unit]);
        gl.uniform1i(gl.getUniformLocation(program, name), unit);
      });
      const inner = gl.getUniformLocation(program, "inner"), outer = gl.getUniformLocation(program, "outer");
      draw = (seconds) => {
        gl.uniform1f(inner, (seconds / 40) % 1); // one turn in 40s near the hole,
        gl.uniform1f(outer, (seconds / 70) % 1); // 70s at the rim
        gl.drawArrays(gl.TRIANGLES, 0, 3);
      };
      start();
    }).catch(() => {}); // a missing file leaves the still picture

    return () => {
      gone = true;
      stop();
      document.removeEventListener("visibilitychange", onVisibility);
      canvas.removeEventListener("webglcontextlost", onLost);
      gl.getExtension("WEBGL_lose_context")?.loseContext();
      canvas.remove();
      delete el.dataset.live;
    };
  }, []);

  return <div ref={host} className="sky-live" aria-hidden="true" />;
}
