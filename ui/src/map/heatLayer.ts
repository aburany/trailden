// The heatmap's own MapLibre layer (heatmap round 3): a place's colour says how many workouts pass there (heatScale.ts).
// MapLibre's line layers can only lay see-through lines over each other: after eight of them red is red. So this layer draws
// the lines itself, each frame, in three passes on the graphics card:
//
// 1. **The count**, into a picture the page never sees: every piece of every line adds 1/255 where it passes. **One
//    workout counts once at a pixel**, however often it passes (out and back, laps, two pieces' joint, its light line meeting
//    its detailed one): each workout has a depth of its own, nearer than the one before, and only what is *nearer* than
//    what is there is drawn; so a workout's first piece at a pixel counts and its others are refused. All lines go in one
//    call, in the order of the workouts. 8 bits: from 255 on it stays at 255 (the scale ends at 200 at most).
//    The lines are at least a little wider here than they are seen, and never narrower than some metres on the ground
//    (COUNTED_M): two runs along the same street are never on the same pixels when zoomed in (GPS), and still count
//    together. So the count is "how many workouts pass within some ten metres", not "exactly here": two paths nearer than
//    that count as one, and a small side street takes its main street's colour for its first metres.
// 2. **The lines' shape**, thin and with smooth edges, into another picture: the strongest wins, so nothing adds up.
// 3. **The map**: where a line is, the colour of the count there.
//
// Both pictures are made again only when something moved or changed. The lines themselves are on the graphics card
// (heatLines.ts, once an answer); a frame sends the map's matrix and its middle, so the lines move with the map.
//
// If the graphics card can't do it (a program that doesn't compile, a picture it can't draw into), `failed` is called
// once and nothing is drawn: the page then draws the plain lines. After a lost context MapLibre forgets the layer; added
// again, it makes everything again (`onAdd`).
import type { CustomLayerInterface, CustomRenderMethodInput, Map as MapLibreMap } from 'maplibre-gl'
import { ACROSS, DOWN, type Packed } from './heatLines'
import { COLOURS } from './heatScale'

/** How wide a line is, in CSS pixels, at some zooms: mixed between. Far out a workout is only a dot (a trip, seen from
 * home): there it is wider again, or it would not be found. */
const WIDTHS: readonly [number, number][] = [[2, 5], [6, 4], [9, 2], [10, 2], [12, 2.2], [13, 2.6], [14, 3.4], [17, 5]]
/** How far from its line a workout still counts, in metres on the ground: the light line is up to 25 m off the way the
 * workout went (engine README), the detailed one 3 m, and a GPS some metres more. */
const COUNTED_M = { light: 20, detail: 10 }
/** ... and never less than this many pixels more than the line's own half width: a line always counts where it is seen. */
const COUNTED_MORE_PX = 1
const EARTH_ROUND_M = 40_075_016.686
const TILE = 512 // MapLibre's world is 512 pixels wide at zoom 0

/** The line's width at `zoom`, in CSS pixels. */
export function widthAt(zoom: number): number {
  const next = WIDTHS.findIndex(([at]) => at >= zoom)
  if (next === 0) return WIDTHS[0][1]
  if (next === -1) return WIDTHS[WIDTHS.length - 1][1]
  const [[z0, w0], [z1, w1]] = [WIDTHS[next - 1], WIDTHS[next]]
  return w0 + ((w1 - w0) * (zoom - z0)) / (z1 - z0)
}

/** One pixel in the map's middle at `zoom`, as a part of the mercator world's width. */
export function worldPixel(zoom: number): number {
  return 1 / (TILE * 2 ** zoom)
}

/** How far from a light and from a detailed line its workout counts at `zoom` and the latitude `lat`, in CSS pixels. */
export function countedAt(zoom: number, lat: number): { light: number; detail: number } {
  const metres = (EARTH_ROUND_M * Math.cos((lat * Math.PI) / 180)) * worldPixel(zoom) // of one pixel
  const least = widthAt(zoom) / 2 + COUNTED_MORE_PX
  return { light: Math.max(least, COUNTED_M.light / metres), detail: Math.max(least, COUNTED_M.detail / metres) }
}

/** The lines' points lie in a picture of whole numbers, this many a row: every vertex reads its piece's two ends there.
 * (Instances of one small rectangle would need no such picture, but are slow: measured, ui/README.md.) */
const ACROSS_POINTS = 2048

// One piece of a line: a rectangle round it, its round ends in it. Its corners are worked out on the screen, so a turned
// or tilted map is as smooth; on a tilted one the far lines are thinner, as MapLibre's own.
const PIECE = `#version 300 es
precision highp float;
precision highp int;
uniform highp usampler2D u_points;
uniform uvec2 u_middle;
uniform mat4 u_matrix;
uniform vec2 u_size;
uniform vec2 u_reach;
uniform float u_copy;
uniform float u_workouts;
uniform float u_edge;
flat out vec4 v_piece;
flat out vec2 v_reach;
uvec3 point(int i) { return texelFetch(u_points, ivec2(i % ${ACROSS_POINTS}, i / ${ACROSS_POINTS}), 0).xyz; }
void main() {
  gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
  int piece = gl_VertexID / 6;
  int corner = gl_VertexID % 6; // two triangles: 0 1 2, 2 1 3
  corner = corner < 3 ? corner : corner == 3 ? 2 : corner == 4 ? 1 : 3;
  uvec3 end = point(piece + 1);
  if ((end.z & 1u) == 1u) return;
  uvec3 start = point(piece);
  ivec2 from = ivec2(start.xy - u_middle);
  ivec2 step = ivec2(end.xy - start.xy);
  vec2 unit = vec2(${1 / ACROSS}, ${1 / DOWN});
  vec2 p = vec2(from) * unit + vec2(u_copy, 0.0);
  vec4 a = u_matrix * vec4(p, 0.0, 1.0);
  vec4 b = u_matrix * vec4(p + vec2(step) * unit, 0.0, 1.0);
  float middle = u_matrix[3].w;
  float least = 0.05 * middle;
  if (a.w < least && b.w < least) return;
  if (a.w < least) a = mix(a, b, (least - a.w) / (b.w - a.w));
  else if (b.w < least) b = mix(b, a, (least - b.w) / (a.w - b.w));
  vec2 s = (a.xy / a.w * 0.5 + 0.5) * u_size;
  vec2 e = (b.xy / b.w * 0.5 + 0.5) * u_size;
  float reach = (end.z & 2u) == 2u ? u_reach.y : u_reach.x;
  vec2 reaches = max(vec2(0.5), reach * middle / vec2(a.w, b.w));
  float far = max(reaches.x, reaches.y) + u_edge;
  if (any(lessThan(max(s, e), vec2(-far))) || any(greaterThan(min(s, e), u_size + far))) return;
  vec2 along = e - s;
  float size = length(along);
  along = size > 0.001 ? along / size : vec2(1.0, 0.0);
  vec2 side = vec2(-along.y, along.x);
  vec2 at = ((corner & 1) == 0 ? s - along * far : e + along * far) + side * ((corner & 2) == 0 ? -far : far);
  float depth = 1.0 - 2.0 * (float(end.z >> 2) + 1.0) / (u_workouts + 1.0);
  gl_Position = vec4(at / u_size * 2.0 - 1.0, depth, 1.0);
  v_piece = vec4(s, e);
  v_reach = reaches;
}`
const OFF = `#version 300 es
precision highp float;
flat in vec4 v_piece;
flat in vec2 v_reach;
out vec4 colour;
float inside() {
  vec2 along = v_piece.zw - v_piece.xy;
  vec2 to = gl_FragCoord.xy - v_piece.xy;
  float t = clamp(dot(to, along) / max(dot(along, along), 0.000001), 0.0, 1.0);
  return mix(v_reach.x, v_reach.y, t) - length(to - t * along);
}
`
const COUNT = `${OFF}void main() {
  if (inside() < 0.0) discard;
  colour = vec4(1.0 / 255.0, 0.0, 0.0, 1.0);
}`
const SHAPE = `${OFF}void main() {
  float cover = clamp(inside() + 0.5, 0.0, 1.0);
  if (cover == 0.0) discard;
  colour = vec4(cover, 0.0, 0.0, 1.0);
}`
const SCREEN = `#version 300 es
out vec2 v_at;
void main() {
  v_at = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
  gl_Position = vec4(v_at * 2.0 - 1.0, 0.0, 1.0);
}`
const PAINT = `#version 300 es
precision highp float;
in vec2 v_at;
uniform sampler2D u_count;
uniform sampler2D u_shape;
uniform float u_top;
uniform vec4 u_colours[${COLOURS.length}];
uniform float u_stops[${COLOURS.length}];
out vec4 colour;
void main() {
  float cover = texture(u_shape, v_at).r;
  if (cover == 0.0) discard;
  float share = min(1.0, log(max(1.0, texture(u_count, v_at).r * 255.0)) / log(u_top));
  vec4 found = u_colours[0];
  for (int i = 1; i < ${COLOURS.length}; i++) {
    found = mix(found, u_colours[i], clamp((share - u_stops[i - 1]) / (u_stops[i] - u_stops[i - 1]), 0.0, 1.0));
  }
  colour = vec4(found.rgb, 1.0) * found.a * cover;
}`

type Program = { program: WebGLProgram; at: (name: string) => WebGLUniformLocation | null }
type Picture = { texture: WebGLTexture; frame: WebGLFramebuffer; depth: WebGLRenderbuffer | null }
type Made = {
  points: WebGLTexture | null
  count: Program
  shape: Program
  paint: Program
  empty: WebGLVertexArrayObject // no attributes: the vertices are worked out from their number
  pictures: { width: number; height: number; count: Picture; shape: Picture; countWidth: number; countHeight: number } | null
}

function program(gl: WebGL2RenderingContext, vertex: string, fragment: string): Program {
  const made = gl.createProgram()
  for (const [type, source] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]] as const) {
    const shader = gl.createShader(type)
    if (shader === null) throw new Error('no shader')
    gl.shaderSource(shader, source)
    gl.compileShader(shader)
    gl.attachShader(made, shader)
    gl.deleteShader(shader) // gone with the program
  }
  gl.linkProgram(made)
  if (gl.getProgramParameter(made, gl.LINK_STATUS) !== true) {
    gl.deleteProgram(made)
    throw new Error('the heatmap\'s program doesn\'t link')
  }
  const found = new Map<string, WebGLUniformLocation | null>()
  return {
    program: made,
    at: (name) => {
      if (!found.has(name)) found.set(name, gl.getUniformLocation(made, name))
      return found.get(name) ?? null
    },
  }
}

/** A picture of one 8-bit number a pixel to draw into, with a depth for the count. */
function picture(gl: WebGL2RenderingContext, width: number, height: number, deep: boolean): Picture {
  const texture = gl.createTexture()
  gl.bindTexture(gl.TEXTURE_2D, texture)
  gl.texStorage2D(gl.TEXTURE_2D, 1, gl.R8, width, height)
  for (const [name, value] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR],
    [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, name, value)
  const frame = gl.createFramebuffer()
  gl.bindFramebuffer(gl.FRAMEBUFFER, frame)
  gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0)
  let depth: WebGLRenderbuffer | null = null
  if (deep) {
    depth = gl.createRenderbuffer()
    gl.bindRenderbuffer(gl.RENDERBUFFER, depth)
    gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT24, width, height)
    gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, depth)
  }
  const made = { texture, frame, depth }
  if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) {
    away(gl, made)
    throw new Error('the heatmap\'s picture can\'t be drawn into')
  }
  return made
}

function away(gl: WebGL2RenderingContext, { texture, frame, depth }: Picture): void {
  gl.deleteFramebuffer(frame)
  gl.deleteTexture(texture)
  gl.deleteRenderbuffer(depth)
}

export class HeatLayer implements CustomLayerInterface {
  readonly type = 'custom' as const
  readonly renderingMode = '2d' as const
  private map: MapLibreMap | null = null
  private gl: WebGL2RenderingContext | null = null
  private made: Made | null = null
  private held: (() => void)[] = [] // how to give back what was made on the graphics card, the pictures aside
  private broken = false
  private packed: Packed = { points: new Uint32Array(0), count: 0, ids: [], parts: [] }
  private top = 5
  private sent = false // whether the graphics card has `packed`
  private drawn = '' // what the pictures show: the view and the lines

  constructor(readonly id: string, private readonly failed: () => void) {}

  /** The lines to draw from now on, and the scale's dark end. */
  setLines(packed: Packed, top: number): void {
    this.packed = packed
    this.top = top
    this.sent = false
    this.map?.triggerRepaint()
  }

  onAdd(map: MapLibreMap, gl: WebGL2RenderingContext): void {
    this.map = map
    this.gl = gl
    this.made = null
    this.sent = false
    this.drawn = ''
    this.attempt(() => this.make(gl))
  }

  onRemove(): void {
    this.free()
    this.map = null
    this.gl = null
  }

  /** Gives back everything held on the graphics card. */
  free(): void {
    if (this.gl !== null && this.made !== null) {
      this.freePictures(this.gl, this.made)
      this.gl.deleteTexture(this.made.points)
    }
    this.made = null
    for (const back of this.held.splice(0)) back()
  }

  private freePictures(gl: WebGL2RenderingContext, made: Made): void {
    if (made.pictures === null) return
    away(gl, made.pictures.count)
    away(gl, made.pictures.shape)
    made.pictures = null
  }

  /** Runs `action`; when the graphics card refuses, says so once and draws nothing more. A context just lost refuses
   * everything: that is not this layer's failure (MapLibre says when it is back). */
  private attempt(action: () => void): void {
    try {
      action()
    } catch {
      const lost = this.gl?.isContextLost() !== false
      this.free()
      if (lost || this.broken) return
      this.broken = true
      this.failed()
    }
  }

  private make(gl: WebGL2RenderingContext): void {
    const hold = <T>(made: T, back: (made: T) => void): T => {
      this.held.push(() => back(made))
      return made
    }
    const linked = (vertex: string, fragment: string) =>
      hold(program(gl, vertex, fragment), ({ program: one }) => gl.deleteProgram(one))
    const made: Made = {
      count: linked(PIECE, COUNT), shape: linked(PIECE, SHAPE), paint: linked(SCREEN, PAINT),
      empty: hold(gl.createVertexArray(), (one) => gl.deleteVertexArray(one)),
      points: null, pictures: null,
    }
    this.made = made
    this.size(gl, made, 1, 1, 1) // whether it can draw into its pictures is known at once
  }

  /** The two pictures at the canvas's size: the shape at every pixel of the screen, the count at every CSS pixel (it changes
   * slowly: a sharp screen's four times as many pixels would cost four times as much and show nothing more). */
  private size(gl: WebGL2RenderingContext, made: Made, width: number, height: number, ratio: number): void {
    if (made.pictures !== null && made.pictures.width === width && made.pictures.height === height) return
    this.freePictures(gl, made)
    const share = 1 / Math.max(1, ratio)
    const [countWidth, countHeight] = [Math.max(1, Math.round(width * share)), Math.max(1, Math.round(height * share))]
    const count = picture(gl, countWidth, countHeight, true)
    try {
      made.pictures = { width, height, countWidth, countHeight, count, shape: picture(gl, width, height, false) }
    } catch (error) {
      away(gl, count)
      throw error
    }
  }

  /** The lines' points to the graphics card. */
  private send(gl: WebGL2RenderingContext, made: Made): void {
    gl.deleteTexture(made.points)
    made.points = gl.createTexture()
    const { points, count } = this.packed
    const rows = Math.max(1, Math.ceil(count / ACROSS_POINTS))
    const full = Math.floor(count / ACROSS_POINTS)
    gl.activeTexture(gl.TEXTURE0)
    gl.bindTexture(gl.TEXTURE_2D, made.points)
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false)
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false)
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 4)
    gl.texStorage2D(gl.TEXTURE_2D, 1, gl.RGB32UI, ACROSS_POINTS, rows)
    const put = (row: number, wide: number, high: number) => gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, row, wide, high,
      gl.RGB_INTEGER, gl.UNSIGNED_INT, points, row * ACROSS_POINTS * 3)
    if (full > 0) put(0, ACROSS_POINTS, full)
    if (count > full * ACROSS_POINTS) put(full, count - full * ACROSS_POINTS, 1)
    for (const name of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(gl.TEXTURE_2D, name, gl.NEAREST)
  }

  prerender(gl: WebGL2RenderingContext, input: CustomRenderMethodInput): void {
    const { map, made } = this
    if (map === null || made === null || gl.isContextLost()) return
    this.attempt(() => {
      const { width, height, clientWidth } = map.getCanvas()
      const matrix = input.defaultProjectionData.mainMatrix
      const view = `${width}x${height}:${Array.from(matrix).join()}`
      if (this.sent && this.drawn === view) return
      this.size(gl, made, width, height, width / Math.max(1, clientWidth))
      if (!this.sent) {
        this.send(gl, made)
        this.sent = true
      }
      this.pictures(gl, made, map, matrix)
      this.drawn = view
    })
  }

  private pictures(gl: WebGL2RenderingContext, made: Made, map: MapLibreMap, matrix: ArrayLike<number>): void {
    if (made.pictures === null) return
    const { lng, lat } = map.getCenter()
    const zoom = map.getZoom()
    // The map's middle in whole numbers, and the matrix from there: the large numbers are worked out here, in 64 bits.
    const across = Math.round(((lng + 180) / 360) * ACROSS)
    const down = Math.round((0.5 - Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360)) / (2 * Math.PI)) * DOWN)
    const [x, y] = [across / ACROSS, down / DOWN]
    const from = new Float32Array(16)
    for (let i = 0; i < 16; i += 1) from[i] = matrix[i]
    for (let i = 0; i < 4; i += 1) from[12 + i] = matrix[i] * x + matrix[4 + i] * y + matrix[12 + i]
    // Far out, the world is on the map more than once: each line is drawn in every one in view.
    const { clientWidth, clientHeight } = map.getCanvas()
    const copies = Math.max(0, Math.ceil(Math.hypot(clientWidth, clientHeight) / 2 / (TILE * 2 ** zoom) - 0.5))
    const pieces = Math.max(0, this.packed.count - 1)
    const counted = countedAt(zoom, lat)
    const { count, shape, width, height, countWidth, countHeight } = made.pictures

    gl.disable(gl.SCISSOR_TEST)
    gl.disable(gl.STENCIL_TEST)
    gl.disable(gl.CULL_FACE)
    gl.colorMask(true, true, true, true)
    gl.enable(gl.BLEND)
    gl.blendFunc(gl.ONE, gl.ONE)
    gl.bindVertexArray(made.empty)
    gl.activeTexture(gl.TEXTURE0)
    gl.bindTexture(gl.TEXTURE_2D, made.points)
    const pass = (one: Program, target: Picture, w: number, h: number, reach: [number, number], edge: number) => {
      gl.bindFramebuffer(gl.FRAMEBUFFER, target.frame)
      gl.viewport(0, 0, w, h)
      gl.clearBufferfv(gl.COLOR, 0, [0, 0, 0, 0])
      if (target.depth !== null) gl.clearBufferfv(gl.DEPTH, 0, [1])
      if (pieces === 0) return
      gl.useProgram(one.program)
      gl.uniform1i(one.at('u_points'), 0)
      gl.uniform2ui(one.at('u_middle'), across >>> 0, down >>> 0)
      gl.uniformMatrix4fv(one.at('u_matrix'), false, from)
      gl.uniform2f(one.at('u_size'), w, h)
      gl.uniform2f(one.at('u_reach'), reach[0], reach[1])
      gl.uniform1f(one.at('u_edge'), edge)
      gl.uniform1f(one.at('u_workouts'), this.packed.ids.length)
      for (let copy = -copies; copy <= copies; copy += 1) {
        gl.uniform1f(one.at('u_copy'), copy)
        gl.drawArrays(gl.TRIANGLES, 0, 6 * pieces)
      }
    }
    gl.enable(gl.DEPTH_TEST)
    gl.depthRange(0, 1)
    gl.depthMask(true)
    gl.depthFunc(gl.LESS)
    gl.blendEquation(gl.FUNC_ADD)
    const counts = countWidth / Math.max(1, clientWidth)
    pass(made.count, count, countWidth, countHeight, [counted.light * counts, counted.detail * counts], 0)
    gl.disable(gl.DEPTH_TEST)
    gl.blendEquation(gl.MAX)
    const half = ((widthAt(zoom) / 2) * width) / Math.max(1, clientWidth)
    pass(made.shape, shape, width, height, [half, half], 1)
    gl.blendEquation(gl.FUNC_ADD)
    gl.bindVertexArray(null)
  }

  render(gl: WebGL2RenderingContext): void {
    const made = this.made
    if (made === null || made.pictures === null || this.drawn === '' || this.packed.count === 0) return
    gl.useProgram(made.paint.program)
    gl.bindVertexArray(made.empty)
    for (const [unit, name, { texture }] of [[0, 'u_count', made.pictures.count], [1, 'u_shape', made.pictures.shape]] as const) {
      gl.activeTexture(gl.TEXTURE0 + unit)
      gl.bindTexture(gl.TEXTURE_2D, texture)
      gl.uniform1i(made.paint.at(name), unit)
    }
    gl.uniform1f(made.paint.at('u_top'), this.top)
    gl.uniform1fv(made.paint.at('u_stops'), COLOURS.map((stop) => stop.at))
    gl.uniform4fv(made.paint.at('u_colours'), COLOURS.flatMap(({ rgba: [r, g, b, a] }) => [r / 255, g / 255, b / 255, a]))
    gl.enable(gl.BLEND)
    gl.blendEquation(gl.FUNC_ADD)
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA)
    gl.disable(gl.DEPTH_TEST)
    gl.drawArrays(gl.TRIANGLES, 0, 3)
    gl.bindVertexArray(null)
  }
}
