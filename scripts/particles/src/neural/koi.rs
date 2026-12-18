//! Koi Pond sculptures. Gold grains build koi, minnows, ripples, lily pads, reeds and stones.
//! The form names route here exactly as they do for Neural Synapse. Only the geometry differs.
//! Most forms sit on a pond seen from above: x is right, y comes toward the viewer and z leaves the water.
use super::*;

const UP: V = V(0., 0., 1.);
/// Seconds each thinking form shows. It must match `states.thinking.turn` in the Koi Pond manifest.
const TURN: f32 = 8.;

/// A curve resampled by arc length, so a koi keeps its length on any path.
struct Track {
    pts: Vec<V>,
    len: f32,
    closed: bool,
}

impl Track {
    fn new(closed: bool, f: impl Fn(f32) -> V) -> Self {
        Self::sampled(closed, 144, f)
    }
    /// The same curve kept as this many even steps.
    fn sampled(closed: bool, steps: usize, f: impl Fn(f32) -> V) -> Self {
        const RAW: usize = 360;
        let raw: Vec<V> = (0..=RAW).map(|i| f(i as f32 / RAW as f32)).collect();
        let mut acc = vec![0.; RAW + 1];
        for i in 1..=RAW {
            let d = raw[i] - raw[i - 1];
            acc[i] = acc[i - 1] + d.dot(d).sqrt();
        }
        let len = acc[RAW].max(1e-3);
        let mut pts = Vec::with_capacity(steps + 1);
        let mut j = 0;
        for k in 0..=steps {
            let goal = len * k as f32 / steps as f32;
            while j < RAW - 1 && acc[j + 1] < goal {
                j += 1;
            }
            let w = ((goal - acc[j]) / (acc[j + 1] - acc[j]).max(1e-6)).clamp(0., 1.);
            pts.push(raw[j] + (raw[j + 1] - raw[j]) * w);
        }
        Self { pts, len, closed }
    }
    /// A closed track wraps. An open one runs straight on past either end.
    fn at(&self, d: f32) -> V {
        let n = self.pts.len() - 1;
        let step = self.len / n as f32;
        let d = if self.closed { d.rem_euclid(self.len) } else { d };
        if d <= 0. {
            return self.pts[0] + (self.pts[1] - self.pts[0]) * (d / step);
        }
        if d >= self.len {
            return self.pts[n] + (self.pts[n] - self.pts[n - 1]) * ((d - self.len) / step);
        }
        let x = d / step;
        let i = (x as usize).min(n - 1);
        self.pts[i] + (self.pts[i + 1] - self.pts[i]) * (x - i as f32)
    }
}

/// A closed Catmull-Rom loop through the given points in the water plane.
fn spline(p: &[(f32, f32)], z: f32) -> impl Fn(f32) -> V + '_ {
    move |s| {
        let n = p.len();
        let x = s.rem_euclid(1.) * n as f32;
        let i = x as usize % n;
        let u = x.fract();
        let at = |k: usize| p[(i + k + n - 1) % n];
        let (a, b, c, d) = (at(0), at(1), at(2), at(3));
        let cr = |a: f32, b: f32, c: f32, d: f32| {
            0.5 * (2. * b + (c - a) * u + (2. * a - 5. * b + 4. * c - d) * u * u + (3. * b - a - 3. * c + d) * u * u * u)
        };
        V(cr(a.0, b.0, c.0, d.0), cr(a.1, b.1, c.1, d.1), z)
    }
}

#[derive(Clone, Copy)]
struct Fish {
    len: f32,
    girth: f32,
    /// Tail beats in radians per second. It must stay fixed for a form, or the wave would jump.
    beat: f32,
    phase: f32,
    glow: f32,
    /// Scales the body wave, for a dart or a pause.
    flex: f32,
    fins: bool,
    up: V,
    /// Above zero, the fish dims as it sinks this far under the surface, so it weaves in and out of the water.
    sink: f32,
    /// Turns the body about its length, in radians, to bank it or to show its flank.
    roll: f32,
}

impl Fish {
    fn koi(len: f32, phase: f32) -> Self {
        Self { len, girth: len * 0.12, beat: 4.4, phase, glow: 1., flex: 1., fins: true, up: UP, sink: 0., roll: 0. }
    }
    fn minnow(len: f32, phase: f32) -> Self {
        Self { len, girth: len * 0.15, beat: 8.2, phase, glow: 1., flex: 1.1, fins: false, up: UP, sink: 0., roll: 0. }
    }
}

/// Gathers samples onto `n` evenly spaced lines across 0..1 with no jumps, so a surface reads as crisp line work.
fn pinch(x: f32, n: f32, c: f32) -> f32 {
    x - c * (TAU * n * x).sin() / (TAU * n)
}

/// One fish along `spine`, which maps distance from the nose to a point. Every koi in the pond is this model: a
/// champagne head, an outline and a spine in line work, three dark marking patches, glinting scales, two short
/// sculling pectoral fins, a dorsal ridge, a forked tail fan and two eyes.
fn swim(m: &mut Model, w: usize, f: Fish, spine: &dyn Fn(f32) -> V) {
    let t = m.t;
    let l = f.len;
    let first = m.dots.len();
    // The stroke surges and eases at its own slow pace, so the fish kicks and glides and never ticks like a clock.
    let surge = 0.8 + 0.28 * (0.29 * f.beat * t + 2.3 * f.phase).sin();
    // Each grain reads the spine nine times, so the fish keeps it as a table of even steps.
    const STEPS: usize = 96;
    let step = (l + 2.) / STEPS as f32;
    let mut table = [O; STEPS + 1];
    for (i, p) in table.iter_mut().enumerate() {
        *p = spine(i as f32 * step - 1.);
    }
    let spine = |d: f32| {
        let x = ((d + 1.) / step).clamp(0., STEPS as f32 - 0.001);
        let i = x as usize;
        table[i] + (table[i + 1] - table[i]) * (x - i as f32)
    };
    let (rs, rc) = f.roll.sin_cos();
    let frame = |u: f32| {
        let d = u * l;
        let fwd = (spine(d - 0.8) - spine(d + 0.8)).unit();
        let flat = f.up.cross(fwd).unit();
        let top = fwd.cross(flat);
        let (side, up) = (flat * rc + top * rs, top * rc - flat * rs);
        let sway = surge * f.flex * l * 0.07 * (0.2 + 1.4 * u * u) * (TAU * 0.8 * u - f.beat * t + f.phase).sin();
        (spine(d) + side * sway, fwd, side, up)
    };
    let girth = |u: f32| {
        let nose = (u / 0.2).clamp(0., 1.);
        f.girth * (1. - (1. - nose) * (1. - nose)).sqrt() * (1. - 0.8 * ease((u - 0.3) / 0.7))
    };
    let (body, fin, tail) = if f.fins { (51, 6, 13) } else { (70, 0, 15) };
    // Line work: four meridians run nose to tail. From above they read as the outline and the spine. A large koi
    // keeps more grains between the lines, so its markings show.
    let lines = if l > 50. { 0.62 } else { 0.9 };
    let flank = if (3. * f.phase).sin() > 0. { 1. } else { -1. };
    let edge = w * body / 100 / 3;
    m.skin(w * body / 100 - edge, 0.1, Current::Flute, |u, v| {
        let v = pinch(v, 4., lines);
        let (c, _, side, up) = frame(u);
        let r = girth(u);
        let (s, co) = (TAU * v).sin_cos();
        let p = c + side * (r * co) + up * (r * s * if s > 0. { 0.92 } else { 0.62 });
        let head = 1. - ease((u - 0.07) / 0.17);
        // Three deep patches: a saddle behind the head, one down a flank and a band before the tail.
        let band = |a: f32, b: f32| ease((u - a) / 0.05) * ease((b - u) / 0.05);
        let saddle = band(0.27, 0.43) * ease((s + 0.1) / 0.5);
        let mark = (saddle + band(0.5, 0.67) * ease((0.35 - co * flank) / 0.5) + band(0.76, 0.92)).min(1.);
        let scale = (0.5 + 0.5 * (u * 58. - 2.2 * t + 4. * co).cos()).powi(10);
        (p, f.glow * (0.78 + 0.22 * s) * (0.85 + 0.85 * head - 0.62 * mark + 0.5 * scale))
    });
    // The outline and the spine again as clean, tight lines, so a small or distant koi still reads as a koi.
    m.skin(edge, 0.06, Current::Flute, |u, v| {
        let u = 0.02 + 0.98 * u;
        let (c, _, side, up) = frame(u);
        let r = girth(u);
        let (s, co) = (TAU * pinch(v, 4., 0.985)).sin_cos();
        let p = c + side * (r * co) + up * (r * s * if s > 0. { 0.92 } else { 0.62 });
        (p, f.glow * (0.8 + 0.5 * s))
    });
    if f.fins {
        for k in [-1., 1.] {
            m.skin(w * fin / 100, 0.14, Current::Patch, |a, b| {
                let b = pinch(b, 5., 0.9);
                let (c, fwd, side, up) = frame(0.2);
                let r = girth(0.2);
                let root = c + side * (k * r * 0.7) - up * (r * 0.3) - fwd * (b * l * 0.05);
                // The fins scull: they sweep back and forward, out of step with each other.
                let ang = 0.55 + 0.7 * b + 0.24 * (0.5 * f.beat * t + f.phase + 1.3 * k).sin();
                let dir = side * (k * ang.cos()) - fwd * ang.sin();
                let reach = l * 0.22 * a.sqrt() * (0.72 + 0.28 * (PI * b).sin());
                let flap = (0.5 * f.beat * t + f.phase + 1.3 * k - 2.2 * a + b).sin();
                let p = root + dir * reach + up * (reach * (0.38 * a * flap - 0.1));
                (p, f.glow * 0.78 * (0.6 + 0.5 * (b * 6. * PI).cos().powi(2)) * (1. - 0.35 * a))
            });
        }
        m.skin(w * 5 / 100, 0.12, Current::Patch, |a, b| {
            let a = pinch(a, 7., 0.9);
            let u = 0.24 + 0.42 * a;
            let (c, _, side, up) = frame(u);
            let h = l * 0.14 * (PI * a).sin().max(0.).powf(0.6) * (1. - 0.3 * a);
            let lean = (TAU * a - 2.6 * t + f.phase).sin();
            let p = c + up * (girth(u) * 0.85 + b * h) + side * (b * b * h * 0.4 * lean);
            (p, f.glow * 0.58 * (0.65 + 0.5 * (a * 11. * PI).cos().powi(2)))
        });
    }
    for k in [-1., 1.] {
        m.skin(w * tail / 100, 0.14, Current::Patch, |a, b| {
            let b = pinch(b, 6., 0.9);
            let (c, fwd, side, up) = frame(0.97);
            let ang = k * (0.06 + 0.44 * b);
            let reach = l * if f.fins { 0.42 } else { 0.3 } * a.sqrt() * (0.45 + 0.55 * b.powf(0.6));
            // The fin follows the tail root late, and its tips later still, so each beat rolls out through the veil.
            let swing = surge * f.flex * (TAU * 0.8 - f.beat * t + f.phase - 2.9 * a - 0.5 * b).sin();
            let dir = fwd * (-ang.cos()) + side * ang.sin();
            let billow = (2.1 * t + 2.6 * b + 3. * a + f.phase).sin();
            let p = c + dir * reach + side * (swing * l * 0.15 * a * a.sqrt().sqrt()) + up * (l * 0.07 * a * a * billow);
            (p, f.glow * 0.88 * (0.6 + 0.5 * (b * 7. * PI).cos().powi(2)) * (1. - 0.4 * a * a))
        });
    }
    if f.fins {
        for k in [-1., 1.] {
            let (c, _, side, up) = frame(0.07);
            let r = girth(0.07);
            let size = 0.8 + 0.013 * l;
            // The eyes go dark with a hidden fish.
            m.ball(c + side * (k * r * 0.78) + up * (r * 0.42), V(size, size, size), w * 3 / 200, 1.9 * ease(f.glow / 0.3));
        }
    }
    if f.sink > 0. {
        for d in &mut m.dots[first..] {
            d.power *= 0.3 + 0.7 * ease((d.p.2 + f.sink) / f.sink);
        }
    }
}

/// A fish circling the centre at radius r with its nose at angle q. Positive dir swims toward rising angles.
fn circle(m: &mut Model, w: usize, f: Fish, r: f32, q: f32, z: f32, dir: f32) {
    swim(m, w, f, &|d| polar(r, q - dir * d / r, z))
}

/// A fish holding still in the current, nose at `head`, body trailing along `back`.
fn hold(m: &mut Model, w: usize, f: Fish, head: V, back: V) {
    let back = back.unit();
    swim(m, w, f, &|d| head + back * d)
}

/// A ripple crest: a low, round ridge on the water around c.
fn ripple(m: &mut Model, c: V, r: f32, crest: f32, w: usize, power: f32) {
    wave(m, c, r, crest, w, power, 1.)
}

/// A ripple with `chop` times the calm swell. Two slow swells run round the crest in opposite ways, so it lifts,
/// leans and glints in passing arcs like water, and never reads as a drawn circle. Sound raises the chop.
fn wave(m: &mut Model, c: V, r: f32, crest: f32, w: usize, power: f32, chop: f32) {
    let t = m.t;
    // The sine and cosine of each swell's phase. A grain then needs one sine pair for all three.
    let (three, five) = ((0.9 * t + 0.3 * c.0).sin_cos(), (0.3 * c.1 - 1.3 * t).sin_cos());
    let two = (0.11 * r - 0.7 * t).sin_cos();
    m.skin(w, 0.24, Current::Circuit, |u, v| {
        let (s, co) = (TAU * v).sin_cos();
        let (s1, c1) = (TAU * u).sin_cos();
        let (s2, c2) = (2. * s1 * c1, c1 * c1 - s1 * s1);
        let (s3, c3) = (s1 * (3. - 4. * s1 * s1), c1 * (4. * c1 * c1 - 3.));
        let (s5, c5) = (s3 * c2 + c3 * s2, c3 * c2 - s3 * s2);
        let swell = 0.55 * (s3 * three.1 + c3 * three.0) + 0.45 * (s5 * five.1 + c5 * five.0);
        let rr = r + (0.3 + 0.014 * r) * chop * swell + crest * co;
        let glint = 1. + 0.4 * (s2 * two.1 + c2 * two.0);
        let p = c + V(rr * c1, rr * s1, 0.6 * crest * s + 0.45 * chop * swell);
        (p, power * glint * (0.7 + 0.5 * s.max(0.)))
    })
}

/// The water of the voice forms: three thin crests. In listening they run in from the rim to the koi, and in
/// speaking they run out from it. Sound births them sooner and raises them. In silence one slow ring is left.
fn sound(m: &mut Model, voice: &Voice, inward: bool) {
    let awake = ease(drawn(voice, 0.) / 0.2);
    for k in 0..3 {
        let (f, dip, seen) = swell(voice.tide() + k as f32 / 3.);
        // The newest sound is where the ring is born. It reaches the far end half a second later.
        let loud = voice.inward(1. - f);
        // The rings stay clear of the koi's body, so it never reads as a fish inside a hoop.
        let r = if inward { 62. - 36. * f } else { 26. + 36. * f };
        let edge = ease(f / 0.12) * ease((1. - f) / 0.3);
        let power = seen * edge * if k == 0 { 1. } else { awake } * (0.24 + 0.45 * loud);
        wave(m, V(0., 0., dip + 1.2 * loud), r, 0.35 + 0.55 * loud, 800, power, 1. + 1.4 * loud);
    }
}

/// The koi of the voice forms holds the middle of the pond, facing `dir` along x. Sound makes it porpoise: a wave
/// runs down its spine and lifts it through the surface, over in an arc and back under. It is bright above the
/// water and dim below. In quiet it glides just under the surface.
fn porpoise(m: &mut Model, voice: &Voice, dir: f32) {
    let t = m.t;
    let lift = (0.75 * drawn(voice, 0.) + 0.25 * voice.inward(1.)).min(1.);
    let turn = 2. * TAU * voice.tide();
    let mut f = Fish::koi(50., 0.4);
    f.beat = 3.6;
    f.flex = 0.7 + 0.5 * lift;
    f.sink = 3.6;
    let nose = 35. + 3. * lift * turn.sin();
    let lean = 0.1 * (0.31 * t).sin();
    swim(m, 2900, f, &|d| {
        // The wave is longer than the koi, so its body is one arc and never an S.
        let z = -2.6 + 0.5 * (0.8 * t - 0.06 * d).sin() + lift * (1.6 + 6.5 * (turn - 0.075 * d).sin());
        V(dir * (nose - d), -1. + lean * (d - 30.), z)
    });
}

/// A ripple crest broken into arcs, for the error.
fn broken(m: &mut Model, c: V, r: f32, crest: f32, w: usize, power: f32, gaps: f32) {
    m.skin(w, 0.3, Current::Circuit, |u, v| {
        let (s, co) = (TAU * v).sin_cos();
        let a = TAU * u;
        let open = ease(((gaps * a).sin() + 0.2) / 0.5);
        (c + polar(r + crest * co, a, 0.6 * crest * s), power * open * (0.7 + 0.5 * s.max(0.)))
    })
}

/// The water itself: a dim disc with slow caustics. `swell` lifts it by radius and angle.
fn water(m: &mut Model, c: V, r: f32, w: usize, power: f32, swell: &dyn Fn(f32, f32) -> f32) {
    let t = m.t;
    m.skin(w, 0.7, Current::Flute, |u, v| {
        let rr = r * (0.06 + 0.94 * u.sqrt());
        let a = TAU * v;
        let p = c + polar(rr, a, swell(rr, a));
        let wave = (p.0 * 0.19 + t * 0.9).sin() + (p.1 * 0.23 - t * 0.7 + (p.0 * 0.1).sin()).sin();
        let caustic = (0.5 + 0.25 * wave).powi(6);
        (p, power * (0.4 + 2. * caustic) * (1. - 0.55 * u * u))
    })
}

/// A lily pad with its notch at `turn`, gently cupped.
fn lily(m: &mut Model, c: V, r: f32, turn: f32, w: usize, power: f32) {
    m.skin(w, 0.28, Current::Patch, |u, v| {
        let rr = r * (0.12 + 0.88 * u.sqrt());
        let a = turn + 0.22 + (TAU - 0.44) * v;
        let vein = (a * 7.).cos().powi(8);
        (c + polar(rr, a, 0.1 * rr * rr / r), power * (0.55 + 0.35 * vein + 0.55 * u.powi(8)))
    })
}

/// A reed rising out of the water with a slight lean.
fn reed(m: &mut Model, c: V, h: f32, r: f32, lean: f32, w: usize, power: f32) {
    m.pipe(w, r, TAU, power, Current::Tube, V(1., 0., 0.), |u| {
        c + V(lean * u * u, 0.3 * lean * u * u, h * u)
    })
}

/// A curved brush stroke: a tube that swells and thins along `path` and fades toward its start.
fn stroke(m: &mut Model, w: usize, width: f32, power: f32, path: &dyn Fn(f32) -> V) {
    m.skin(w, 0.3, Current::Tube, |u, v| {
        let p = path(u);
        let fwd = (path(u + 0.004) - path(u - 0.004)).unit();
        let side = UP.cross(fwd).unit();
        let up = fwd.cross(side);
        let (s, co) = (TAU * v).sin_cos();
        let r = width * (0.25 + 0.75 * (PI * u).sin().max(0.).powf(0.7));
        (p + side * (r * co) + up * (0.45 * r * s), power * (0.25 + 0.75 * u * u))
    })
}

/// The voice reaching a fish: the mic level over the last half second, later for fish further from the mouth.
/// The long window lets the fish drift in while the owner talks and ease back in a pause, never lurch.
fn drawn(voice: &Voice, lag: f32) -> f32 {
    let sum: f32 = (0..16).map(|i| voice.inward(1. - (lag + 0.033 * i as f32).min(1.))).sum();
    ease(sum / 16. * 2.2)
}

/// A looping motion that never jumps: out over most of the cycle, then back under the water unseen.
/// Returns how far out it is (0 to 1), its dip below the surface and whether it shows.
fn swell(f: f32) -> (f32, f32, f32) {
    burst(f, 0.8)
}

/// The same loop with the first `out` of each cycle spent going out, for a quick splash inside a long cycle.
fn burst(f: f32, out: f32) -> (f32, f32, f32) {
    let f = f.rem_euclid(1.);
    if f < out {
        (f / out, 0., 1.)
    } else {
        let g = (f - out) / (1. - out);
        (1. - ease(g), -10. * (PI * g).sin(), 0.)
    }
}

/// A gentle bump that rises and settles over each unit of x.
fn bump(x: f32) -> f32 {
    let f = x.rem_euclid(1.);
    (PI * f).sin().powi(2)
}

pub(super) fn sculpt(m: &mut Model, name: &str, age: f32, voice: &Voice) {
    let t = m.t;
    let sides = [-1., 1.];
    // Pond forms look down at the water. Upright forms look across it.
    let pitch: f32;
    let (mut yaw, roll) = (0., 0.);
    match name {
        "loop" | "breath" => {
            // Rook's loop at rest: the infinity is a crisp line of water, and one slim koi lies along it and glides.
            // Its fins are tucked, so nothing leaves the line. Its tail flicks now and then.
            pitch = 0.46;
            let lane = Track::new(true, |s| {
                let a = TAU * s;
                let d = 1. + 0.55 * a.sin().powi(2);
                V(52. * a.cos() / d, 30. * (2. * a).sin() / d, 2.5 * a.sin())
            });
            m.skin(4300, 0.1, Current::Circuit, |u, v| {
                let p = lane.at(lane.len * u);
                let fwd = (lane.at(lane.len * u + 0.6) - lane.at(lane.len * u - 0.6)).unit();
                let side = UP.cross(fwd).unit();
                let shimmer = (0.5 + 0.5 * (TAU * 4. * u - 0.9 * t).cos()).powi(4);
                let (sn, co) = (TAU * v).sin_cos();
                (p + side * (0.7 * co) + UP * (0.35 * sn), 0.55 + 0.9 * shimmer)
            });
            let head = 7. * t + 0.12 * lane.len;
            let mut f = Fish::minnow(26., 0.);
            f.girth = 2.3;
            f.beat = 3.;
            f.flex = 0.25 + 0.9 * (0.5 + 0.5 * (0.7 * t).sin()).powi(6);
            swim(m, 1500, f, &|d| lane.at(head - d) + UP * 0.5);
        }
        "helix" => {
            // Listening: the owner's voice arrives as rings that run in to the koi, and the koi porpoises with it.
            pitch = 0.78;
            sound(m, voice, true);
            porpoise(m, voice, -1.);
        }
        "ear" => {
            // The pond's rim holds twelve minnows facing in. Speech draws them toward the centre.
            pitch = 0.98;
            ripple(m, O, 48., 1.7, 800, 0.85);
            let now = voice.inward(1.);
            m.seed(O, 3.5 + 3.5 * now);
            for k in 0..3 {
                let wave = voice.inward(1. - 0.28 * k as f32);
                ripple(m, O, 7. + 9. * k as f32 + 3. * wave, 1.1, 300, 0.3 + 1.4 * wave);
            }
            for k in 0..12 {
                let pull = drawn(voice, 0.03 * (k % 4) as f32 + 0.06 * hash(k + 31));
                let q = TAU * k as f32 / 12. + 0.06 * t + 0.1 * (0.7 * t + k as f32).sin();
                let r = 41. - 20. * pull;
                let turn = 0.35 * (1. - pull) * (0.9 * t + 1.3 * k as f32).sin();
                let head = polar(r, q, 0.);
                hold(m, 520, Fish::minnow(15., 0.9 * k as f32), head, polar(1., q + turn, 0.));
            }
        }
        "rows" => {
            // Three lanes of minnows swim across in single file. The raised lane is the one being written.
            pitch = 0.72;
            let bank = 1. + (age * 0.9).sin();
            for lane in 0..3 {
                let y = -18. + 18. * lane as f32;
                let lift = (-((lane as f32 - bank) * 1.4).powi(2)).exp();
                for k in 0..5 {
                    let (x, dip, seen) = swell(t / 5.5 + k as f32 / 5. + 0.13 * lane as f32);
                    let mut f = Fish::minnow(12., k as f32 + lane as f32);
                    f.glow = seen * (PI * x).sin().max(0.).powf(0.8) * (0.7 + 0.8 * lift);
                    hold(m, 330, f, V(-52. + 104. * x, y, 6. * lift + dip), V(-1., 0., 0.));
                }
                ripple_line(m, y + 6., 180, 0.25 + 0.4 * lift, t);
            }
        }
        "rook" => {
            // Thinking: one large koi hangs in the water, its tail rippling. As its turn ends it kicks and swims
            // clean out of the frame to the right. While the next thinking form shows, it circles deep and unseen.
            // On its next turn it rises in from the bottom edge, curves round and settles. `age` here is the age of
            // the whole think.
            pitch = 0.62;
            yaw = -0.25;
            let cr = |p: &[V], s: f32| {
                let n = p.len();
                let x = s.rem_euclid(1.) * n as f32;
                let i = x as usize % n;
                let u = x.fract();
                let at = |k: usize| p[(i + k + n - 1) % n];
                let (a, b, c, d) = (at(0), at(1), at(2), at(3));
                (b * 2. + (c - a) * u + (a * 2. - b * 5. + c * 4. - d) * (u * u) + (b * 3. - a - c * 3. + d) * (u * u * u)) * 0.5
            };
            // The round out of sight is a wide oval, so the koi never turns a tight corner.
            let pts = [
                V(-6., 0., 0.), V(10., 1., 0.), V(24., 1., 0.), V(70., -3., 1.), V(130., -9., 0.), V(190., -20., -5.),
                V(238., -44., -16.), V(262., -84., -30.), V(250., -128., -44.), V(200., -160., -56.),
                V(110., -182., -64.), V(0., -196., -68.), V(-80., -190., -60.), V(-118., -168., -44.),
                V(-112., -138., -22.), V(-98., -108., -7.), V(-84., -80., -1.), V(-68., -52., 0.), V(-51., -29., 0.),
                V(-34., -12., 0.), V(-19., -3., 0.),
            ];
            // The round is long, so it takes finer steps to keep the fins from ticking over at each corner.
            let lane = Track::sampled(true, 288, |s| cr(&pts, s));
            // A turn of hanging and leaving, then a turn away. The glide in opens every turn after the first.
            let (into, out) = (2.6, 2.7);
            let (reach, leave) = (270., 204.);
            let c = age.rem_euclid(2. * TURN);
            let (swum, kick) = if c < into && age >= 2. * TURN {
                let x = 1. - c / into;
                (-reach * x * x, 0.6 * x)
            } else if c < TURN - out {
                (0., 0.)
            } else if c < TURN {
                let x = (c - (TURN - out)) / out;
                (leave * x * x * (1.4 - 0.4 * x), (PI * (x / 0.5).min(1.)).sin().max(0.) + 0.6 * x)
            } else {
                (leave + (lane.len - reach - leave) * (c - TURN) / TURN, 0.6)
            };
            // The head leads the track. The koi hangs across the middle of the box and drifts a little.
            let head = 66. + swum + 2.4 * (0.47 * t).sin();
            let mid = lane.at(head - 60.);
            // It stays bright until its tail has left the frame, and it is dark while it is deep.
            let seen = ease((196. - mid.0.abs()) / 26.) * ease((mid.2 + 16.) / 10.);
            let mut f = Fish::koi(92., 0.3);
            f.beat = 3.1;
            f.flex = 1.25 + 0.9 * kick;
            f.glow = seen;
            // A slow roll shows its back and then its flank.
            f.roll = 0.34 * (0.37 * t).sin();
            swim(m, 5200, f, &|x| lane.at(head - x) + UP * (0.8 * (0.7 * t).sin()));
            // The water it hangs in: two slow rings, brighter while the koi is away.
            for k in 0..2 {
                let (g, dip, shown) = swell(0.09 * t + 0.5 * k as f32);
                let power = shown * ease(g / 0.15) * (1. - g) * (0.3 + 0.9 * (1. - seen));
                ripple(m, V(4., 0., dip - 3.), 18. + 44. * g, 0.9, 600, power);
            }
        }
        "send_genesis" => {
            // An enso: one koi circles, and its wake is the brushstroke that never closes.
            pitch = 0.85;
            let q = 0.7 * t;
            let f = Fish::koi(40., 0.4);
            circle(m, 4600, f, 31., q, 0., 1.);
            stroke(m, 1500, 3.1, 0.95, &|u| polar(31., q - f.len / 31. - 0.2 - 4.4 * (1. - u), 0.));
            m.seed(O, 4.5 + 0.6 * (1.3 * t).sin());
        }
        "lattice" => {
            // Thinking: a koi leaps in a wide arc, seen from the side with its body curved to the arc. It is bright in
            // the air and dim under the water. Where it breaks out and where it dives back in, a ring spreads and a
            // few drops fly up and fall back.
            pitch = 1.22;
            let lane = Track::new(true, |s| {
                let (sn, co) = (TAU * s).sin_cos();
                V(-40. * co, 0., if sn > 0. { 25. * sn } else { 13. * sn } - 2.)
            });
            // The koi rushes up through the surface, hangs at the top of its arc and falls back in.
            let lap = t / 4.6;
            let head = lane.len * (lap - 0.09 * (TAU * (lap - 0.33)).sin());
            let mut f = Fish::koi(30., 0.8);
            f.up = V(0., -1., 0.);
            f.beat = 4.2;
            f.sink = 4.;
            swim(m, 3600, f, &|x| lane.at(head - x));
            let pass = (head / lane.len).rem_euclid(1.);
            for (k, at, x) in [(0, 0.03, -40.), (1, 0.53, 40.)] {
                let (g, dip, shown) = swell(pass - at - 0.03);
                ripple(m, V(x, 0., dip), 3. + 20. * g, 1.1, 560, shown * 1.6 * (1. - g).powf(1.3) * ease(g / 0.06));
                for j in 0..4 {
                    let (g, dip, shown) = burst(pass - at, 0.17);
                    let way = 4.5 * (j as f32 - 1.5) + if k == 0 { 5. } else { -3. };
                    let top = 10. + 6. * hash(7 * j + k + 3);
                    let drop = V(x + way * g, 0., 4. * top * g * (1. - g) + dip);
                    m.ball(drop, V(0.8, 0.8, 1.3), 55, shown * 2. * ease(g / 0.1) * ease((1. - g) / 0.15));
                }
            }
            ripple(m, O, 46., 0.7, 700, 0.3);
        }
        "astrolabe" => {
            // A school mills in a ring that breathes and tilts, every minnow with its own lane.
            pitch = 0.55;
            for k in 0..16 {
                let j = k as f32;
                let q = TAU * j / 16. + 0.85 * t + 0.25 * (0.4 * t + j).sin();
                let r = 29. + 6. * (3. * q - 0.6 * t).sin() + 4. * hash(k + 9);
                let z = 8. * (2. * q + 0.5 * t + j).sin();
                circle(m, 360, Fish::minnow(13., j), r, q, z, 1.);
            }
            m.seed(O, 5.);
        }
        "spinner2_a" => {
            // Thinking: rain on the pond. Two drops fall in turn, each at its own pace and each in a new place. Every
            // drop blooms into one clean ring, while a koi holds below the surface.
            pitch = 0.82;
            yaw = 0.2 * (0.23 * t).sin();
            for k in 0..2 {
                let lap = t / (3.4 + 0.9 * k as f32) - 0.45 * k as f32;
                // The place moves on while the drop is out of sight.
                let spot = |n: usize| polar(8. + 20. * hash(4 * n + k + 61), TAU * hash(4 * n + k + 977), 0.);
                let n = lap.floor() as usize % 512;
                let at = spot(n) + (spot(n + 1) - spot(n)) * ease((lap.fract() - 0.8) / 0.2);
                let (g, dip, shown) = swell(lap);
                let fall = (1. - g / 0.3).max(0.);
                let drop = at + V(0., 0., 38. * fall * fall + dip);
                m.ball(drop, V(0.7, 0.7, 2.6), 150, shown * 2.2 * ease(fall / 0.1));
                let ring = ((g - 0.3) / 0.7).max(0.);
                let bloom = shown * 1.5 * (1. - ring).powf(1.2) * ease(ring / 0.05);
                ripple(m, at + V(0., 0., dip), 1. + 22. * ring, 0.8, 620, bloom);
            }
            ripple(m, O, 44., 0.7, 700, 0.3);
            let mut f = Fish::koi(36., 1.);
            f.glow = 0.55;
            f.beat = 3.2;
            f.flex = 0.8;
            let lean = 0.12 * (0.4 * t).sin();
            hold(m, 2600, f, V(26. + 4. * (0.3 * t).sin(), -4. + 3. * (0.23 * t).sin(), -5.), V(-1., lean, 0.));
        }
        "send_turbine" => {
            // Ripples: a drop keeps falling at the centre and its rings travel out and fade.
            pitch = 0.95;
            for k in 0..4 {
                let (f, dip, seen) = swell(t / 3.2 + k as f32 / 4.);
                let power = seen * 1.5 * (1. - f).powf(1.4) * ease(f / 0.08);
                ripple(m, V(0., 0., dip), 5. + 44. * f, 2.2 - 1.4 * f, 620, power);
            }
            let mut f = Fish::koi(26., 1.);
            f.glow = 0.55;
            circle(m, 2000, f, 15., 0.7 * t, -7., 1.);
            m.seed(V(0., 0., 5. + 4. * (TAU * t / 3.2).cos().max(0.)), 3.);
        }
        "tesseract" | "send_array" => {
            // A lotus opens and closes on its pad. Each ring of petals turns at its own pace.
            pitch = 0.78;
            lily(m, O, 40., 0.5 * (0.2 * t).sin(), 1500, 0.6);
            let open = 0.5 + 0.5 * (0.55 * t).sin();
            for layer in 0..3 {
                let j = layer as f32;
                for k in 0..8 {
                    let a = TAU * k as f32 / 8. + 0.39 * j + 0.08 * t * (1. - 0.6 * j);
                    m.skin(240 - layer * 40, 0.3, Current::Petal, |u, v| {
                        let w = (PI * u.powf(0.8)).sin() * (1. - 0.45 * u);
                        let across = 2. * v - 1.;
                        let lean = (1.15 - 0.55 * open) * (1. - 0.25 * j);
                        let p = V(
                            3. + (21. - 5. * j) * u * (1. - 0.25 * lean),
                            (7. - 1.4 * j) * w * across,
                            2. + 3. * j + u * u * (17. - 4. * j) * lean - 2.2 * across * across,
                        )
                        .z(a);
                        (p, 0.7 + 0.6 * u + 0.4 * (1. - across.abs()))
                    });
                }
            }
            m.seed(V(0., 0., 7.), 4.);
        }
        "question" => {
            // Waiting: a koi rises to the surface and holds, bubbles climbing from its mouth, a ring beating.
            pitch = 0.42;
            let beat = |x: f32| {
                let f = x.rem_euclid(2.4);
                (-(f / 0.12).powi(2)).exp() + 0.6 * (-((f - 0.26) / 0.12).powi(2)).exp()
            };
            let pulse = beat(t);
            let mut f = Fish::koi(34., 0.3);
            f.flex = 0.6;
            hold(m, 4200, f, V(0., 0., 4.), V(0.15, 0.5, -1.));
            ripple(m, V(0., 0., 4.), 11. + 3. * pulse, 1.4, 600, 0.7 + 1.5 * pulse);
            ripple(m, V(0., 0., 4.), 24. + 4. * pulse, 1.1, 600, 0.4 + 0.9 * pulse);
            for k in 0..6 {
                let (f, dip, seen) = swell(t * 0.45 + k as f32 / 6.);
                let x = 2. * (TAU * f + k as f32).sin();
                let size = V(1., 1., 1.) * (1.2 + 1.6 * f);
                m.ball(V(x, -2. * f, 6. + 38. * f + 2.5 * dip), size, 120, seen * 1.4 * (1. - f * f));
            }
        }
        "sink" => {
            // Error: the koi darts away from where the surface broke. The ring stays broken.
            let dart = ease(age / 0.5);
            let lane = Track::new(false, |s| polar(8. + 40. * s, -0.4 + 1.6 * s * s, 0.));
            let mut f = Fish::koi(32., 0.);
            f.flex = 1. + 2.4 * (1. - dart) * ease(age / 0.08);
            let head = 10. + 46. * dart + 2. * age;
            swim(m, 3800, f, &|d| lane.at(head - d));
            for k in 0..3 {
                let r = 6. + (12. + 11. * k as f32) * ease(age / (0.7 + 0.3 * k as f32));
                broken(m, V(-8., 4., 0.), r, 1.5, 520, 1.2 - 0.25 * k as f32, 3. + k as f32);
            }
            pitch = 0.85;
        }
        "sphere" => {
            // Speaking: Rook's voice leaves the koi as rings that run out to the rim, and the koi porpoises with it.
            pitch = 0.78;
            sound(m, voice, false);
            porpoise(m, voice, 1.);
        }
        "prism" | "prism3" | "chest2_a" | "figure2_a" | "pickaxe3_e" | "coins2_a" | "coins2_c" | "exclaim2_a"
        | "sword3_a" => {
            // Finding: a koi circles what it found. A seeking ring keeps leaving its nose.
            pitch = 0.82;
            let lane = Track::new(true, |s| V(38. * (TAU * s).cos(), 20. * (TAU * s).sin(), 0.));
            let head = 20. * t;
            swim(m, 3400, Fish::koi(28., 0.), &|d| lane.at(head - d));
            let nose = lane.at(head + 3.);
            for k in 0..2 {
                let (f, dip, seen) = swell(1.2 * t + 0.5 * k as f32);
                ripple(m, nose + V(0., 0., dip), 3. + 14. * f, 0.9, 260, seen * 1.4 * (1. - f).powi(2));
            }
            let glint = 0.5 + 0.5 * (2.4 * t).sin();
            m.ball(O, V(5., 5., 3.5), 500, 1.6 + 1.2 * glint);
            ripple(m, O, 9. + 1.5 * glint, 1., 360, 0.5 + 0.8 * glint);
        }
        "hourglass" => {
            // Timer: the koi is the hand. Twelve stones light as it passes and dim as the lap begins again.
            pitch = 0.9;
            let sweep = (t / 12.).rem_euclid(1.);
            circle(m, 2600, Fish::koi(24., 0.), 24., TAU * sweep - PI / 2., 0., 1.);
            for k in 0..12 {
                let f = k as f32 / 12.;
                let lit = ease((sweep - f) / 0.03) * (1. - ease((sweep - 0.96) / 0.04));
                m.ball(polar(40., TAU * f - PI / 2., 0.), V(3.2, 3.2, 2.), 150, 0.6 + 1.8 * lit);
            }
            m.seed(O, 4.);
        }
        "aperture" => {
            // Opening: the water turns into a whirlpool and a koi rides it down.
            pitch = 0.88;
            for k in 0..5 {
                let a0 = TAU * k as f32 / 5. + 0.9 * t;
                m.pipe(620, 1.5, TAU, 1., Current::Tube, UP, |u| {
                    polar(4. + 42. * (1. - u).powf(0.85), a0 + 2.7 * u, -12. * u * u)
                });
            }
            circle(m, 2400, Fish::koi(24., 0.), 21., 1.4 * t, -5., 1.);
            m.seed(V(0., 0., -12.), 3.5);
        }
        "globe" => {
            // Searching: a bubble of water with a koi swimming round inside it.
            pitch = -0.25;
            m.ball(O, V(36., 36., 36.), 1800, 0.5);
            let tilt = 0.45;
            let n = V(0., -1., 0.).x(tilt);
            let mut f = Fish::koi(26., 0.);
            f.up = n;
            swim(m, 3000, f, &|d| {
                let a = 0.9 * t - d / 22.;
                V(22. * a.cos(), 0., 22. * a.sin()).x(tilt)
            });
            m.seed(V(-11., -13., 22.), 2.6);
        }
        "prompt2_c" => {
            // A command: two koi make the chevron and a ripple line blinks as the cursor.
            pitch = 0.35;
            for k in sides {
                let mut f = Fish::koi(30., k);
                f.flex = 0.7;
                let bob = 1.5 * (1.6 * t + k).sin();
                hold(m, 2700, f, V(14. + bob, 0., 0.), V(-0.78, k * 0.62, 0.));
            }
            let on = 0.5 + 0.5 * (TAU * t / 1.1).sin().clamp(-0.5, 0.5) * 2.;
            m.pipe(900, 1.8, TAU, 0.3 + 1.6 * on, Current::Tube, UP, |u| V(22. + 22. * u, 22., 0.));
        }
        "message2_c" => {
            // A message: a koi carries a pearl, a thread of bubbles behind it.
            pitch = 0.82;
            let q = 0.9 * t;
            // The circle breathes and the bubbles wander, so the scene never turns as one rigid piece.
            let r = 22. + 3. * (1.1 * t).sin();
            circle(m, 3400, Fish::koi(30., 0.), r, q, 0., 1.);
            m.seed(polar(r, q + 0.2, 1.5), 3.8);
            for k in 0..7 {
                let a = q - 2. - 0.42 * k as f32;
                let drift = 2. * (1.7 * t + 1.3 * k as f32).sin();
                let size = V(1., 1., 1.) * (1.4 - 0.12 * k as f32);
                m.ball(polar(22. + drift, a, 1. + 0.42 * k as f32 + drift), size, 80, 1. - 0.1 * k as f32);
            }
        }
        "message3_a" => {
            // A reply: two koi pass a pearl back and forth.
            pitch = 0.6;
            for k in sides {
                let mut f = Fish::koi(28., k);
                f.flex = 0.75;
                hold(m, 2700, f, V(k * 16., 1.5 * (1.4 * t + k).sin(), 0.), V(k, 0.05, 0.));
            }
            let tri = (t / 2.4).rem_euclid(2.);
            let e = ease(tri.min(2. - tri));
            m.seed(V(-10. + 20. * e, 0., 3. + 10. * (PI * e).sin()), 3.6);
            ripple(m, O, 30., 1.2, 600, 0.5);
        }
        "book2_a" => {
            // Memory: three pads stacked in a deep pool and a koi swimming down through the layers.
            pitch = 0.62;
            for k in 0..3 {
                let z = -16. + 16. * k as f32;
                lily(m, V(0., 0., z), 22. - 2. * k as f32, 1.3 * k as f32 + 0.1 * (0.3 * t + k as f32).sin(), 900, 0.55 + 0.2 * k as f32);
            }
            swim(m, 3000, Fish::koi(28., 0.), &|d| {
                let a = 0.75 * t - d / 32.;
                V(32. * a.cos(), 32. * a.sin(), 18. * (a + 0.4).sin())
            });
        }
        "globe3_a" => {
            // The web: three rings of minnows on tilted great circles round a pearl.
            pitch = -0.2;
            for ring in 0..3 {
                let tilt = PI / 3. * ring as f32;
                let n = V(0., 0., 1.).x(1.1).z(tilt);
                for k in 0..4 {
                    let q = TAU * k as f32 / 4. + (0.8 + 0.15 * ring as f32) * t;
                    let mut f = Fish::minnow(15., k as f32 + ring as f32);
                    f.up = n;
                    swim(m, 420, f, &|d| polar(32., q - d / 32., 0.).x(1.1).z(tilt));
                }
                let s = m.dots.len();
                m.ring(O, 32., 0.7, 0., 180);
                m.turn(s, 1.1, 0., tilt, O);
            }
            m.seed(O, 6.);
        }
        "globe3_c" => {
            // Results: four little schools circle their own spots round a hub.
            pitch = 0.88;
            ripple(m, O, 10., 1.4, 500, 1.);
            m.seed(O, 4.);
            for k in 0..4 {
                let c = polar(31., TAU * k as f32 / 4. + 0.2 * t, 0.);
                for j in 0..3 {
                    let q = TAU * j as f32 / 3. + 1.6 * t * if k % 2 == 0 { 1. } else { -1. };
                    let mut f = Fish::minnow(11., (k * 3 + j) as f32);
                    f.glow = 0.9;
                    let dir = if k % 2 == 0 { 1. } else { -1. };
                    swim(m, 300, f, &|d| c + polar(9., q - dir * d / 9., 0.));
                }
                ripple(m, c, 13., 0.8, 160, 0.35);
            }
        }
        "overlook3_b" => {
            // Threads: three koi braid round the pond, passing over and under each other.
            pitch = 0.78;
            for k in 0..3 {
                let off = TAU * k as f32 / 3.;
                let lane = Track::new(true, |s| {
                    let a = TAU * s;
                    polar(30. + 7. * (3. * a + off).sin(), a, 7. * (3. * a + off).cos())
                });
                let head = 15. * t + lane.len * k as f32 / 3.;
                swim(m, 2400, Fish::koi(24., k as f32), &|d| lane.at(head - d));
                stroke(m, 260, 0.9, 0.5, &|u| lane.at(head - 26. - 30. * (1. - u)));
            }
        }
        "overlook3_d" => {
            // Projects: three lanes, one koi each, each lane at its own pace and tilt.
            pitch = 0.78;
            for k in 0..3 {
                let r = 16. + 13. * k as f32;
                let tilt = 0.12 * (k as f32 - 1.);
                let q = (1.3 - 0.3 * k as f32) * t + 2. * k as f32;
                let mut f = Fish::koi(18. + 4. * k as f32, k as f32);
                f.up = UP.x(tilt);
                swim(m, 1500 + 400 * k, f, &|d| polar(r, q - d / r, 0.).x(tilt));
                m.ring(O, r, 0.6, tilt, 260);
            }
            m.seed(O, 3.5);
        }
        "writing2_a" => {
            // Writing: a koi draws a long gold stroke behind it, thick where it pressed and thin where it lifted.
            pitch = 0.6;
            let lane = Track::new(true, |s| {
                let a = TAU * s;
                V(42. * a.sin(), 15. * (2. * a).sin() + 7. * (3. * a).cos(), 0.)
            });
            let head = 22. * t;
            swim(m, 3000, Fish::koi(26., 0.), &|d| lane.at(head - d));
            stroke(m, 1700, 2.8, 1.05, &|u| lane.at(head - 28. - 150. * (1. - u)));
        }
        "writing2_b" => {
            // Editing: a row of stepping stones. A koi passes under and one stone lifts and turns.
            pitch = 0.62;
            let cycle = t / 1.4;
            for k in 0..7 {
                let x = -42. + 14. * k as f32;
                let near = ((cycle.rem_euclid(7.)) - k as f32).abs();
                let lift = if near < 1. { (PI * (cycle.rem_euclid(1.))).sin().powi(2) } else { 0. };
                let s = m.dots.len();
                m.ball(O, V(5.6, 4., 1.8), 360, 0.9 + 1.4 * lift);
                m.turn(s, 0.6 * lift, 0., 0.4 * lift, V(x, 6., 8. * lift));
            }
            swim(m, 2400, Fish::koi(24., 0.), &|d| {
                let a = 0.9 * t - d / 30.;
                V(48. * a.cos(), 6. + 20. * a.sin(), -5.)
            });
        }
        "read7_a" => {
            // Reading: a koi swims the lines in turn, lighting each line as it reads.
            pitch = 0.6;
            let pts = [
                (-40., -16.), (40., -16.), (48., -8.), (40., 0.), (-40., 0.), (-48., 8.), (-40., 16.), (40., 16.),
                (52., 26.), (-52., 28.), (-56., -6.),
            ];
            let path = spline(&pts, 0.);
            let lane = Track::new(true, path);
            let head = 24. * t;
            let nose = lane.at(head);
            swim(m, 2600, Fish::koi(22., 0.), &|d| lane.at(head - d));
            for k in 0..3 {
                let y = -16. + 16. * k as f32;
                let s = m.dots.len();
                m.pipe(620, 0.9, TAU, 1., Current::Tube, UP, |u| V(-40. + 80. * u, y + 5., 0.));
                for d in &mut m.dots[s..] {
                    let near = ((d.p.0 - nose.0).powi(2) + (d.p.1 - nose.1 - 5.).powi(2)).sqrt();
                    let tick = (d.p.0 * 0.6).cos().powi(16);
                    d.power *= 0.35 + 0.5 * tick + 1.5 * (-near / 16.).exp();
                }
            }
        }
        "read7_b" => {
            // Reviewing: two pads lie open like pages and a third turns over between them.
            pitch = 0.66;
            for k in sides {
                lily(m, V(k * 21., 0., 0.), 19., if k > 0. { PI } else { 0. }, 1100, 0.7);
            }
            // The page turns over, rests, and turns back, so it never jumps.
            let tri = (t / 2.6).rem_euclid(2.);
            let flip = PI * ease(tri.min(2. - tri) * 1.4 - 0.2);
            let s = m.dots.len();
            lily(m, V(19., 0., 0.), 18., PI, 1100, 1.1);
            m.turn(s, 0., -flip, 0., V(0., 0., 1.));
            let mut f = Fish::koi(26., 0.);
            f.glow = 0.75;
            circle(m, 2200, f, 32., 0.7 * t, -7., 1.);
        }
        "git4_d" => {
            // Version control: two koi swim together, part at a fork and meet again at the merge.
            pitch = 0.75;
            let lanes = [0., 1.].map(|k| {
                Track::new(true, move |s| {
                    let a = TAU * s;
                    let fork = if a.sin() > 0. { a.sin().powi(2) } else { 0. };
                    V(44. * a.cos(), 18. * a.sin() + k * 16. * fork, 4. * k * fork)
                })
            });
            let speed = 0.55 * t;
            for (k, lane) in lanes.iter().enumerate() {
                let head = lane.len * speed / TAU;
                swim(m, 2300, Fish::koi(22., k as f32 * 2.), &|d| lane.at(head - d));
                stroke(m, 520, 1., 0.45, &|u| lane.at(head - 24. - 70. * (1. - u)));
            }
            for x in [-44., 44.] {
                m.seed(V(x, 0., 0.), 2.8);
            }
            m.seed(V(0., 34., 4.), 3.4);
        }
        "eye2_c" => {
            // A screenshot: four reed brackets frame a koi. The shutter flashes as a ring of light.
            pitch = 0.62;
            let flash = (-((t.rem_euclid(2.6) - 0.15) / 0.12).powi(2)).exp();
            for (sx, sy) in [(-1., -1.), (1., -1.), (1., 1.), (-1., 1.)] {
                let c = V(sx * (40. - 3. * flash), sy * (28. - 2. * flash), 0.);
                m.pipe(330, 1.6, TAU, 1. + flash, Current::Tube, UP, |u| c + V(-sx * 14. * u, 0., 0.));
                m.pipe(260, 1.6, TAU, 1. + flash, Current::Tube, UP, |u| c + V(0., -sy * 10. * u, 0.));
            }
            circle(m, 2900, Fish::koi(26., 0.), 14., 0.9 * t, 0., 1.);
            ripple(m, O, 22. + 10. * flash, 1.2, 500, 0.3 + 2.4 * flash);
        }
        "cog2_a" => {
            // A skill: six koi turn a slow carousel round a lotus bud, lighting one after another.
            pitch = 0.82;
            for k in 0..6 {
                let q = TAU * k as f32 / 6. + 0.5 * t;
                let mut f = Fish::koi(19., k as f32);
                f.glow = 0.75 + 0.6 * bump(t / 3. - k as f32 / 6.);
                // Each koi drifts in and out and rises a little, so the ring never turns as one piece.
                let sway = (1.3 * t + 2.1 * k as f32).sin();
                circle(m, 1050, f, 27. + 3.5 * sway, q, 2.5 * (0.9 * t + 1.7 * k as f32).cos(), 1.);
            }
            for k in 0..6 {
                let a = TAU * k as f32 / 6. + 0.3 * t;
                m.skin(140, 0.3, Current::Petal, |u, v| {
                    let w = (PI * u).sin() * (1. - 0.5 * u);
                    let across = 2. * v - 1.;
                    (V(2. + 9. * u, 3.6 * w * across, 1. + 9. * u * u - across * across).z(a), 0.9 + 0.5 * u)
                });
            }
            m.seed(V(0., 0., 4.), 3.);
        }
        "tiles2_a" => {
            // Windows: four lily pads in a square bob on the water and a koi weaves between them.
            pitch = 0.78;
            for (k, (x, y)) in [(-17., -13.), (17., -13.), (-17., 13.), (17., 13.)].into_iter().enumerate() {
                let bob = 1.5 * (1.1 * t + k as f32 * 1.7).sin();
                lily(m, V(x, y, bob), 13., 0.9 * k as f32, 700, 0.85);
            }
            let lane = Track::new(true, |s| {
                let a = TAU * s;
                V(40. * a.sin(), 22. * (2. * a).sin(), -4.)
            });
            let head = 18. * t;
            swim(m, 2400, Fish::koi(24., 0.), &|d| lane.at(head - d));
        }
        "tiles2_c" => {
            // Workspaces: pads fan out in depth like cards, and fold back.
            pitch = 0.5;
            let fan = 0.5 + 0.5 * (0.8 * t).sin();
            for k in 0..4 {
                let j = k as f32 - 1.5;
                let s = m.dots.len();
                lily(m, O, 17., 0.4 * j, 800, 0.7 + 0.15 * k as f32);
                m.turn(s, 0.15 * j * fan, 0.35 * j * fan, 0., V(j * 16. * fan, 0., j * 8.));
            }
            let mut f = Fish::koi(22., 0.);
            f.glow = 0.8;
            circle(m, 2000, f, 36., 0.6 * t, -8., 1.);
        }
        "film2_b" => {
            // Media: a koi swims a rounded triangle that reads as play.
            pitch = 0.32;
            // A smooth rounded triangle with one point to the right, so the fish never turns a hard corner.
            let lane = Track::new(true, |s| {
                let a = TAU * s;
                polar(25. * (1. + 0.2 * (3. * a).cos()), a, 0.) + V(2., 0., 0.)
            });
            let head = 20. * t;
            swim(m, 2600, Fish::koi(24., 0.), &|d| lane.at(head - d));
            stroke(m, 1300, 1.6, 0.8, &|u| lane.at(head - 26. - (lane.len - 40.) * (1. - u)));
            m.seed(V(2., 0., 0.), 3.6);
        }
        "film3_c" => {
            // Playback: two whirlpool reels turn, joined by a band of water, and a koi rides the band.
            pitch = 0.6;
            for k in sides {
                let c = V(k * 24., 0., 0.);
                for arm in 0..3 {
                    let a0 = TAU * arm as f32 / 3. + 1.6 * t;
                    m.pipe(360, 1.2, TAU, 1., Current::Tube, UP, |u| c + polar(2. + 15. * (1. - u), a0 + 2.4 * u, -3. * u))
                }
                ripple(m, c, 17., 1., 320, 0.7);
            }
            let lane = Track::new(true, |s| V(44. * (TAU * s).cos(), 21. * (TAU * s).sin(), 0.));
            m.pipe(700, 0.8, TAU, 0.5, Current::Circuit, UP, |u| lane.at(lane.len * u));
            let head = 24. * t;
            swim(m, 2200, Fish::koi(22., 0.), &|d| lane.at(head - d));
        }
        "spinner2_b" => {
            // A long job: one koi glides deep under a calm surface. Slow rings come and go above it.
            pitch = 0.9;
            let mut f = Fish::koi(34., 0.);
            f.glow = 0.6;
            circle(m, 3600, f, 24., 0.4 * t, -14., 1.);
            for k in 0..2 {
                let (f, dip, seen) = swell(t / 6. + 0.5 * k as f32);
                let power = seen * 0.7 * (1. - f) * ease(f / 0.1);
                ripple(m, polar(10., 2. * k as f32, dip), 6. + 34. * f, 1.2, 500, power);
            }
            water(m, O, 46., 900, 0.3, &|_, _| 0.);
        }
        "spinner2_c" => {
            // Waiting on work: a koi circles beneath a wide lily pad.
            pitch = 0.82;
            lily(m, V(0., 0., 3.), 22., 0.25 * t, 1500, 0.75);
            let mut f = Fish::koi(28., 0.);
            f.glow = 0.8;
            circle(m, 3000, f, 32., 0.85 * t, -6., 1.);
        }
        "spinner" => {
            // Three koi in a slow ring, each swinging out as it passes the front.
            pitch = 0.85;
            for k in 0..3 {
                let q = TAU * k as f32 / 3. + 0.7 * t;
                circle(m, 2300, Fish::koi(24., k as f32), 24. + 4. * (q + 1.).sin(), q, 0., 1.);
            }
            m.seed(O, 4.);
        }
        "power" => {
            // Interrupt: two reeds stand up out of the water as a pause. The koi stops short and holds.
            pitch = 0.36;
            for k in sides {
                reed(m, V(k * 8., -6., -6.), 46., 2.6, 1.5 * k, 900, 1.2);
                ripple(m, V(k * 8., -6., 0.), 6. + 1.2 * (2. * t + k).sin(), 0.9, 260, 0.7);
            }
            let mut f = Fish::koi(28., 0.);
            f.flex = 0.45;
            let back = 2. * (1.2 * t).sin();
            hold(m, 3000, f, V(0., 6. + back, -3.), V(0.2, 1., 0.));
        }
        "power2_a" => {
            // A service: a water wheel turns, paddles dipping and shedding drops, as a koi swims past.
            pitch = 0.3;
            yaw = 0.5;
            let spin = 0.9 * t;
            for k in 0..10 {
                let s = m.dots.len();
                m.block(V(0., 19., 0.), V(1.6, 6., 6.), 300, O);
                m.turn(s, 0., 0., TAU * k as f32 / 10. + spin, O);
            }
            for side in sides {
                m.pipe(500, 1.1, TAU, 1., Current::Circuit, UP, |u| V(0., 0., side * 6.) + polar(21., TAU * u, 0.));
            }
            m.pipe(300, 2., TAU, 1.3, Current::Tube, V(1., 0., 0.), |u| V(0., 0., -9. + 18. * u));
            for k in 0..5 {
                let (f, dip, seen) = swell(t * 0.9 + k as f32 / 5.);
                let drop = V(22. + 2. * f - 0.3 * dip, 6. + 26. * f * f, 3. * (k as f32 - 2.));
                m.ball(drop, V(1., 1.3, 1.), 70, seen * 1.3 * (1. - f));
            }
            let mut f = Fish::koi(22., 0.);
            f.up = V(0., -1., 0.);
            f.glow = 0.8;
            swim(m, 1800, f, &|d| {
                let a = 0.8 * t - d / 34.;
                V(34. * a.cos(), 34., 34. * a.sin() - 4.)
            });
        }
        "cloud" => {
            // Result: the surface stills. The last rings flatten and spread, and a koi glides off.
            pitch = 0.92;
            let calm = (-1.3 * age).exp();
            for k in 0..3 {
                let j = k as f32;
                ripple(m, O, 10. + 12. * j + 8. * (1. - calm), 0.4 + 2. * calm, 560, 0.35 + 1.1 * calm);
            }
            water(m, O, 46., 1600, 0.42, &|r, a| 1.8 * calm * (0.5 * r - 3. * age).sin() * (1. + 0.1 * a.sin()));
            let mut f = Fish::koi(26., 0.);
            f.glow = 0.85;
            circle(m, 2400, f, 30., 0.5 * t, -3., 1.);
        }
        _ => unreachable!("Unknown sculpture {name}"),
    }
    // The pond is seen at a tilt, which flattens it. A larger scale matches the height of the Devs forms.
    for d in m.dots.iter_mut() {
        d.p = d.p * 1.22;
    }
    m.turn(0, pitch + 0.025 * (0.81 * t).sin(), yaw + 0.03 * (0.66 * t).sin(), roll, O);
}

/// A thin line of standing ripples across the pond, for the transcription lanes.
fn ripple_line(m: &mut Model, y: f32, w: usize, power: f32, t: f32) {
    m.pipe(w, 0.7, TAU, power, Current::Tube, UP, |u| V(-50. + 100. * u, y, 0.4 * (u * 30. - 2. * t).sin()));
}

#[cfg(test)]
mod tests {
    #[test]
    fn thinking_koi_keeps_the_turn_of_the_manifest() {
        let pack = crate::json::Json::parse(include_bytes!("../../../../themes/koi-pond/manifest.json")).unwrap();
        assert_eq!(pack["states"]["thinking"]["turn"].number(), Some(super::TURN));
    }
}
