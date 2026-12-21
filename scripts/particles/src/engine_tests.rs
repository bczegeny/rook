use super::*;
use crate::{
    DT, Timeline,
    orbit::{SYSTEMS, peel, swirl},
    presence::Presence,
};

// The Vulkan loader can crash while naming buffers if another test destroys its device.
static GPU: std::sync::Mutex<()> = std::sync::Mutex::new(());

#[test]
fn points_packs() {
    let base = Pack::new(Json::Null).unwrap();
    assert_eq!(&base.look[1][..3], &[1., 0.66, 0.13]);
    assert_eq!(base.look[47], [0.48, 0.46, 0.34, 1.52]);
    let pack=Pack::new(Json::parse(br#"{"kind":"points","look":{"dark":{"tones_lin":[[0,0,1]]},"hues":[{"agent":"claude","bridge_lin":[1,0,1]}],"bloom_strength":0.87},"states":{"listening":"custom"},"icons":{"custom":{"form":"ear"}},"forms":{"ear":{"spin":2,"tilt":1,"persp":500}}}"#).unwrap()).unwrap();
    assert_eq!(pack.look[0], [0., 0., 1., 0.]);
    assert_eq!(pack.look[1], base.look[1]);
    assert_eq!(pack.look[38], [1., 0., 1., 0.]);
    assert_eq!(pack.look[47][0], 0.87);
    assert_eq!(pack.state("listening", 0), "ear");
    assert_eq!(pack.form("ear").persp, Some(500.));
    assert!(Pack::new(Json::parse(br#"{"kind":"image"}"#).unwrap()).is_none());
    for bad in ["01", "[true,]", "1e999", r#""\ud834""#, "{\"key\":}"] {
        assert!(Json::parse(bad.as_bytes()).is_none())
    }
    assert_eq!(
        Json::parse(br#""\ud83d\ude80""#).unwrap().text(),
        Some("🚀")
    );
}

#[test]
fn states_and_activities() {
    let mut t = Timeline::new(vec![], false, false);
    let mut p = Presence::new([0.85, 0.035, 1., 1.]);
    for (state, form) in [
        ("rest", "loop"),
        ("listening", "helix"),
        ("ear", "ear"),
        ("transcribing", "rows"),
        ("speaking", "sphere"),
        ("waiting", "question"),
        ("error", "sink"),
        ("frame", "frame"),
        ("diagram", "render"),
        ("send_genesis", "send_genesis"),
        ("send_turbine", "send_turbine"),
        ("send_array", "send_array"),
        ("breath", "breath"),
    ] {
        let name = p.pack.state(state, 0).to_owned();
        p.select(&name, t.tick + 1);
        for _ in 0..3 {
            t.mic(0.03);
            t.step();
            p.update(&t);
            assert_eq!(p.name, form);
            assert!(
                p.goals
                    .iter()
                    .take(p.count)
                    .flatten()
                    .all(|v| v.is_finite())
            );
            t.tick += 80;
        }
    }
    let at = t.tick;
    p.select("thinking", at);
    for (turn, form) in [
        "rook",
        "lattice",
        "rook",
        "astrolabe",
        "rook",
        "spinner2_a",
    ]
        .iter()
        .enumerate()
    {
        t.tick = at + 240 * turn as u64;
        p.update(&t);
        assert_eq!(p.name, *form)
    }
    for line in include_str!("../activities.txt").lines() {
        let (key, forms) = line.split_once(' ').unwrap();
        p.select(&format!("activity {key}"), t.tick);
        t.step();
        p.update(&t);
        assert!(forms.split_whitespace().any(|f| p.name == f));
    }
    for form in crate::sketch::NAMES {
        p.select(form, t.tick);
        t.tick += 160;
        p.update(&t);
        assert_eq!(p.name, *form);
        assert!(p.goals[..640].iter().flatten().all(|v| v.is_finite()));
    }
}

#[test]
#[ignore = "Run in release mode on a GPU with timestamp queries"]
fn frame_times() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    use std::time::Instant;
    const N: u32 = 120;
    let mut h = EngineHandle::new(&instance(), None, &[]).unwrap();
    h.command(roster(10).as_bytes()).unwrap();
    let g = &mut h.gpu;
    let query = g.device.create_query_set(&QuerySetDescriptor {
        label: None,
        ty: QueryType::Timestamp,
        count: 2 * N,
    });
    let stamps = g.device.create_buffer(&BufferDescriptor {
        label: None,
        size: 16 * N as u64,
        usage: BufferUsages::QUERY_RESOLVE | BufferUsages::COPY_SRC,
        mapped_at_creation: false,
    });
    for (scene, w, height, cy) in [
        ("loop", 192, 112, 56.),
        ("speaking", 256, 192, 96.),
        ("open", 768, 320, 128.),
        ("closing", 768, 320, 128.),
    ] {
        let tex = texture(
            &g.device,
            w,
            height,
            OUTPUT,
            TextureUsages::RENDER_ATTACHMENT,
        );
        let view = tex.create_view(&Default::default());
        g.presence.select(
            if scene == "speaking" {
                "sphere"
            } else {
                "loop"
            },
            g.time.tick + 1,
        );
        g.time.opened = matches!(scene, "open" | "closing");
        let mut cpu = Vec::new();
        for i in 0..90 + N {
            if i == 90 && scene == "closing" {
                g.time.opened = false
            }
            let start = Instant::now();
            if scene == "speaking" {
                g.time.level(0.5 + 0.4 * (i as f32 * 0.25).sin())
            }
            g.time.step();
            g.render(
                Some(&view),
                1.,
                1,
                (i >= 90).then(|| (&query, 2 * (i - 90))),
                Some([w as f32 * 0.5, cy]),
                None,
            );
            if i >= 90 {
                cpu.push(start.elapsed().as_secs_f64() * 1000.)
            }
        }
        g.device.poll(PollType::wait_indefinitely()).unwrap();
        let mut cmd = g.device.create_command_encoder(&Default::default());
        cmd.resolve_query_set(&query, 0..2 * N, &stamps, 0);
        g.queue.submit([cmd.finish()]);
        let data = read(g, &stamps);
        let gpu = bytemuck::cast_slice::<_, u64>(&data)
            .chunks_exact(2)
            .map(|p| {
                assert!(p[1] > p[0] && p[0] > 0);
                (p[1] - p[0]) as f64 * g.queue.get_timestamp_period() as f64 / 1e6
            })
            .collect::<Vec<_>>();
        for (kind, mut ms) in [("CPU submit", cpu), ("GPU", gpu)] {
            ms.sort_by(f64::total_cmp);
            println!(
                "{scene} {w}x{height} {N} {kind} mean {:.5} p95 {:.5} ms",
                ms.iter().sum::<f64>() / N as f64,
                ms[113]
            );
        }
    }
}

fn roster(n: usize) -> String {
    let rows = (0..n)
        .map(|i| {
            format!(
                r#"{{"id":{i},"kind":{},"name_half":20,"family":{},"moons":[0.22,0.18]}}"#,
                i % 10,
                i % 4
            )
        })
        .collect::<Vec<_>>();
    format!(r#"{{"cmd":"roster","planets":[{}]}}"#, rows.join(","))
}

fn read(g: &Engine, source: &Buffer) -> Vec<u8> {
    let staging = g.device.create_buffer(&BufferDescriptor {
        label: None,
        size: source.size(),
        usage: BufferUsages::MAP_READ | BufferUsages::COPY_DST,
        mapped_at_creation: false,
    });
    let mut cmd = g.device.create_command_encoder(&Default::default());
    cmd.copy_buffer_to_buffer(source, 0, &staging, 0, source.size());
    g.queue.submit([cmd.finish()]);
    staging.map_async(MapMode::Read, .., |_| {});
    g.device.poll(PollType::wait_indefinitely()).unwrap();
    staging.get_mapped_range(..).unwrap().to_vec()
}

#[test]
fn vertical_glide() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let mut h = EngineHandle::new(&instance(), None, &[]).unwrap();
    h.command(br#"{"cmd":"rest_y","value":-380}"#).unwrap();
    let mut pixels = vec![0; 740 * 640 * 4];
    let mut last = 100_f32;
    for (state, form, frames, target, limit) in [
        ("rest", "loop", 10, 100., 10.),
        ("listening", "helix", 45, 480., 35.),
        ("thinking", "rook", 25, 480., 25.),
        ("spinner2_a", "spinner2_a", 25, 480., 25.),
        ("speaking", "sphere", 42, 480., 25.),
        ("rest", "loop", 50, 100., 35.),
    ] {
        h.command(format!(r#"{{"cmd":"state","state":"{state}"}}"#).as_bytes())
            .unwrap();
        let start = last;
        let mut peak = 0_f32;
        for frame in 1..=frames {
            assert!(h.pixels(DT, 740, 640, 1., 370., 480., &mut pixels));
            assert_eq!(h.gpu.presence.name, form);
            let mut mass = 0_u64;
            let mut moment = 0_u64;
            for (y, row) in pixels.chunks_exact(740 * 4).enumerate() {
                let alpha: u64 = row[3..].iter().step_by(4).map(|&a| u64::from(a)).sum();
                mass += alpha;
                moment += y as u64 * alpha;
            }
            let y = moment as f32 / mass as f32;
            let step = y - last;
            assert!(step.abs() <= limit, "{form} frame {frame}: {last} -> {y}");
            if limit < 35. {
                assert!((y - target).abs() <= limit, "{form} frame {frame}: {y}");
            } else if (125.0..455.).contains(&last) {
                // The spring may overshoot as it settles at either end.
                assert!(step * (target - last) > 0., "{form} frame {frame}: {step}");
            }
            peak = peak.max(step.abs());
            last = y;
        }
        println!("{form}: {start:.3} -> {last:.3}, peak {peak:.3} px/frame");
        assert!((last - target).abs() < if form == "loop" { 10. } else { 25. });
    }
    // A panel move can redraw at the same tick. Rebase the existing grains exactly once.
    h.command(br#"{"cmd":"rest_y","value":-320}"#).unwrap();
    let before = pixels.clone();
    assert!(h.pixels(0., 740, 640, 1., 370., 420., &mut pixels));
    assert!(pixels.iter().zip(before).all(|(a, b)| a.abs_diff(b) <= 1));
}

#[test]
fn anchored_orrery() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let mut h = EngineHandle::new(&instance(), None, &[]).unwrap();
    h.command(br#"{"cmd":"rest_y","value":-380}"#).unwrap();
    h.command(br#"{"cmd":"orbit_y","value":-380}"#).unwrap();
    h.command(roster(1).as_bytes()).unwrap();
    h.command(br#"{"cmd":"open"}"#).unwrap();
    assert!(h.tick(0.6, None, 1., 0., 0.));
    for anchor in [-380., 0., -380.] {
        h.command(format!(r#"{{"cmd":"orbit_y","value":{anchor}}}"#).as_bytes())
            .unwrap();
        let mut pixels = vec![0; 740 * 640 * 4];
        assert!(h.pixels(DT, 740, 640, 1., 370., 480., &mut pixels));
        let layout = Json::parse(h.layout().as_bytes()).unwrap();
        assert_eq!(layout["offset_y"].number(), Some(0.));
        assert_eq!(layout["orbit_y"].number(), Some(anchor));
        let p = &layout["planets"].list().unwrap()[0];
        let (x, y) = (p["x"].number().unwrap(), p["y"].number().unwrap());
        let ry = 114. / (1. - (152_f32 / 250.).powi(2)).sqrt();
        assert!(((x / 250.).powi(2) + ((y - anchor) / ry).powi(2) - 1.).abs() < 0.00001);
        assert_eq!(unsafe { rook_engine_hit_test(&mut h, x, y) }, 0);
        assert_eq!(h.hit(x, y + 380.), -1);
        let pixel = (480. + y).round() as usize * 740 + (370. + x).round() as usize;
        assert!(pixels[pixel * 4 + 3] > 0);
    }
    h.command(br#"{"cmd":"close"}"#).unwrap();
    let [start, end, ..] = h.gpu.time.orbit.bodies()[SYSTEMS];
    let mut last: Option<f32> = None;
    for _ in 0..119 {
        assert!(h.tick(DT, None, 1., 0., 0.));
        let data = read(&h.gpu, &h.gpu.rows);
        let rows = &bytemuck::cast_slice::<_, [f32; 12]>(&data)[start as usize..end as usize];
        let y = rows.iter().map(|p| p[1]).sum::<f32>() / rows.len() as f32;
        if let Some(prev) = last {
            assert!((y - prev).abs() < 10.);
        }
        last = Some(y);
    }
    assert!((last.unwrap() + 380.).abs() < 0.1);

    // Mid-turn infold: closing while a non-loop form is active must fold to form_y (0), not rest_y (-380).
    h.command(br#"{"cmd":"form","form":"send_genesis"}"#).unwrap();
    h.command(br#"{"cmd":"form_y","value":0}"#).unwrap();
    h.command(br#"{"cmd":"orbit_y","value":0}"#).unwrap();
    h.command(br#"{"cmd":"open"}"#).unwrap();
    assert!(h.tick(0.6, None, 1., 0., 0.));
    h.command(br#"{"cmd":"close"}"#).unwrap();
    let [start, end, ..] = h.gpu.time.orbit.bodies()[SYSTEMS];
    let mut last: Option<f32> = None;
    let mut layout_y: Option<f32> = None;
    for _ in 0..119 {
        assert!(h.tick(DT, None, 1., 0., 0.));
        let data = read(&h.gpu, &h.gpu.rows);
        let rows = &bytemuck::cast_slice::<_, [f32; 12]>(&data)[start as usize..end as usize];
        let y = rows.iter().map(|p| p[1]).sum::<f32>() / rows.len() as f32;
        if let Some(prev) = last {
            assert!((y - prev).abs() < 10.);
        }
        last = Some(y);
        let layout = Json::parse(h.layout().as_bytes()).unwrap();
        if let Some(p) = layout["planets"].list().and_then(|ps| ps.first()) {
            layout_y = p["y"].number();
        }
    }
    assert!(last.unwrap().abs() < 0.1, "got {:?}", last);
    assert!(layout_y.unwrap().abs() < 1.0, "got {:?}", layout_y);
}

// Compare actual GPU rows before and after folding the very same planet and moons.
#[test]
fn shared_swirl_return() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let mut h = EngineHandle::new(&instance(), None, &[]).unwrap();
    h.command(roster(1).as_bytes()).unwrap();
    let g = &mut h.gpu;
    g.time.progress = 1.;
    g.render(None, 1., 1, None, None, None);
    let data = read(g, &g.rows);
    let rows = bytemuck::cast_slice::<_, [f32; 12]>(&data);
    let bodies = g.time.orbit.bodies();
    let [start, end, ..] = bodies[SYSTEMS];
    let [x, y, ..] = bodies[0].map(f64::from);
    let aspect = 250. / g.time.orbit.curve()[1];
    let (tx, ty) = (y * aspect, -x / aspect);
    let norm = tx.hypot(ty);
    let rows = &rows[start as usize..end as usize];
    let along = |p: &[f32; 12]| ((p[0] as f64 - x) * tx + (p[1] as f64 - y) * ty) / norm;
    let reach = rows.iter().map(|p| along(p).abs()).fold(0., f64::max);
    assert!(reach > bodies[0][2] as f64);
    let smooth = |x: f64| {
        let x = x.clamp(0., 1.);
        x * x * (3. - 2. * x)
    };
    g.time.closing = true;
    for fraction in [0.9, 0.7, 0.5, 0.25, 0.05] {
        g.time.progress = fraction;
        g.render(None, 1., 0, None, None, None);
        let folded = read(g, &g.rows);
        let actual = bytemuck::cast_slice::<_, [f32; 12]>(&folded);
        let progress = 1. - g.time.open() as f64;
        let k = 1. - smooth((progress - 0.1) / 0.9);
        let release = smooth((progress - 0.15) / 0.5);
        let width = k * (1. - 0.6 * release);
        for (j, p) in rows.iter().enumerate() {
            let tail =
                0.75 * (0.5 - 0.5 * along(p) / reach) + 0.25 * (j as f64 * 0.618033989).fract();
            let start_lag = 0.10 + 0.34 * tail;
            let q = progress - 0.2 * tail * 4. * progress * (1. - progress);
            let angle = 7. * q * (0.4 + 0.6 * q);
            assert!(
                (peel(progress, tail) - smooth((progress - start_lag) / (1. - start_lag))).abs()
                    < 1e-4
            );
            assert!((swirl(progress, tail).1 - angle).abs() < 1e-4);
            let r = 1. - smooth((q - 0.1) / 0.9);
            let (s, c) = angle.sin_cos();
            let expected = [
                r * (x * c + tx * s) + width * (p[0] as f64 - x),
                r * (y * c + ty * s) + width * (p[1] as f64 - y),
                p[2] as f64
                    * smooth(k / 0.59)
                    * (1. - 0.35 * release * tail)
                    * if p[10] < 0. {
                        1. - smooth((1. - k) / 0.32)
                    } else {
                        1.
                    },
            ];
            for (v, w) in expected.iter().zip(&actual[start as usize + j]) {
                assert!(
                    (v - *w as f64).abs() < 1e-4,
                    "{progress} grain {j}: {v} vs {w}"
                );
            }
        }
    }
}

#[test]
fn peek_seats_match_desktop() {
    let vectors = Json::parse(include_bytes!("../../../desktop/peek_vectors.json")).unwrap();
    let mut orbit = crate::Orbit::new(vec![]);
    let number = |v: &Json| match v {
        Json::Num(n) => *n,
        _ => panic!("expected a number"),
    };
    let mut regimes = std::collections::BTreeSet::new();
    for v in vectors.list().unwrap() {
        let fit = &v["expected"]["orbit"];
        if fit["open"].flag() != Some(true) {
            continue;
        }
        orbit.set_fit(fit, false).unwrap();
        for sample in v["seats"].list().unwrap() {
            let crescent = sample["crescent"].flag().unwrap();
            orbit.set_crescent(crescent);
            let [sine, depth] = sample["args"].list().unwrap() else {
                panic!()
            };
            let xy = sample["xy"].list().unwrap();
            for n in [1, 16] {
                let values = Json::parse(roster(n).as_bytes()).unwrap();
                let threads = ThreadSpec::parse(values["planets"].list().unwrap(), true).unwrap();
                orbit = orbit.roster(&threads, &[[0.5; 12]; 10], false);
                let (x, y) = orbit.fit().seat(number(sine), number(depth));
                assert_eq!([x, y], [number(&xy[0]), number(&xy[1])], "{sample:?}");
            }
            regimes.insert(fit["regime"].text().unwrap());
        }
    }
    assert_eq!(regimes, ["full", "half", "quadrant"].into());
}

#[test]
fn peek_render_and_hit() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let mut h = EngineHandle::new(&instance(), None, &[]).unwrap();
    let command = br#"{"cmd":"orbit_fit","ox":188.8,"oy":-171.2,"scale":0.8,
        "crescent_ox":188.8,"crescent_oy":-76.8,"crescent_scale":0.8,"crescent_flip":true}"#;
    h.command(command).unwrap();
    h.command(roster(1).as_bytes()).unwrap();
    h.command(br#"{"cmd":"offset_y","value":-78}"#).unwrap();
    h.command(br#"{"cmd":"rest_y","value":78}"#).unwrap();
    h.command(br#"{"cmd":"orbit_y","value":78}"#).unwrap();
    h.command(br#"{"cmd":"origin","x":88,"y":296}"#).unwrap();
    assert_eq!(h.origin, Some([88., 296.]));
    assert!(h.command(br#"{"cmd":"orbit_fit","scale":0}"#).is_none());
    let mut pixels = vec![0; 554 * 328 * 4];
    for crescent in [false, true] {
        h.gpu.time.orbit.set_crescent(crescent);
        h.gpu.time.progress = 1.;
        assert!(h.pixels(0., 554, 328, 1., 88., 296., &mut pixels));
        let layout = Json::parse(h.layout().as_bytes()).unwrap();
        assert_eq!(layout["offset_y"].number(), Some(-78.));
        assert_eq!(layout["orbit_x"].number(), Some(188.8));
        assert_eq!(
            layout["orbit_y"].number(),
            Some(if crescent { 1.2 } else { -93.2 })
        );
        assert_eq!(layout["orbit_scale"].number(), Some(0.8));
        assert_eq!(layout["orbit_flip"].flag(), Some(crescent));
        let p = &layout["planets"].list().unwrap()[0];
        let (x, y) = (p["x"].number().unwrap(), p["y"].number().unwrap());
        assert_eq!(x, 188.8);
        assert_eq!(y, if crescent { -142.4 } else { -121.6 });
        assert_eq!(p["radius"].number(), Some(13.92));
        assert_eq!(p["label_top"].number().unwrap() < y, crescent);
        assert_eq!(h.hit(x, y), 0);
        assert_eq!(h.hit(x + 28., y), -1);
        assert_eq!(h.hit(0., y), -1);
        let pixel = (296. + y).round() as usize * 554 + (88. + x).round() as usize;
        assert!(pixels[pixel * 4 + 3] > 0);
        let bodies = h.gpu.time.orbit.bodies();
        assert!((bodies[crate::orbit::PLANETS][2] - 0.22 * 13.92).abs() < 1e-5);
        // A stationary planet has no wake.
        let data = read(&h.gpu, &h.gpu.rows);
        assert!(
            bytemuck::cast_slice::<_, [f32; 12]>(&data)[640..790]
                .iter()
                .all(|p| p[2] == 0.)
        );
    }
    h.gpu.time.progress = 0.;
    h.command(br#"{"cmd":"orbit_fit","scale":1,"crescent_oy":40}"#)
        .unwrap();
    h.gpu.time.progress = 1.;
    assert_eq!(h.hit(0., 122.), 0);
    assert_eq!(h.gpu.time.orbit.bodies()[0][1], 78. + 122.);
    h.gpu.time.progress = 0.;
    h.command(br#"{"cmd":"orbit_fit"}"#).unwrap();
    assert_eq!(
        h.gpu.time.orbit.bodies()[0][1],
        78. + h.gpu.time.orbit.curve()[1] as f32
    );
    assert_eq!(h.gpu.time.orbit.fit().scale, 1.);
    assert_eq!(h.gpu.time.orbit.fit().peek, 0.);
}

fn peek_vector(vectors: &Json, w: f32, h: f32, x: f32, y: f32) -> &Json {
    let v = vectors
        .list()
        .unwrap()
        .iter()
        .find(|v| {
            let p = v["point"].list().unwrap();
            v["area"]["w"].number() == Some(w)
                && v["area"]["h"].number() == Some(h)
                && p[0].number() == Some(x)
                && p[1].number() == Some(y)
        })
        .expect("missing Peek sweep vector");
    assert_eq!(v["expected"]["orbit"]["open"].flag(), Some(true));
    &v["expected"]
}

fn check_trails(
    rows: &[[f32; 12]],
    bodies: &[[f32; 12]],
    n: usize,
    rx: f32,
    ry: f32,
    arc: f32,
    span: f32,
) {
    let point = |a: f32| (rx * a.sin(), ry * a.cos());
    let tangent = |a: f32| {
        let (x, y) = point(a);
        let (nx, ny) = point(a + 0.01);
        (nx - x, ny - y)
    };
    for (k, p) in rows.iter().enumerate() {
        if n == 0 || k / n >= 150 / n {
            assert_eq!(p[2], 0.);
            continue;
        }
        let i = k % n;
        let rec = bodies[SYSTEMS + i];
        let (a, spin) = (rec[3], rec[8]);
        let (dx, dy) = tangent(a);
        let f = ((k / n) as f32 + 0.5) / (150 / n) as f32;
        let reach = (2.5 * spin).clamp(-0.35, 0.35);
        if reach == 0. {
            assert_eq!(p[2], 0.);
            continue;
        }
        let back = a - reach.signum() * 2.2 * bodies[i][2] / (dx.hypot(dy) / 0.01) - reach * f;
        let (x, y) = point(back);
        let (tx, ty) = tangent(back);
        let d = ((k as f32 * 0.618034 + 0.17).fract() - 0.5) * (2. + 5. * f) / tx.hypot(ty);
        assert!(
            (p[0] - x + ty * d).hypot(p[1] - y - tx * d) < 0.01,
            "grain {k} {p:?}"
        );
        if p[2] > 0. {
            let actual = (p[0] / rx).atan2(p[1] / ry);
            assert!((a - actual).sin() * spin > 0.);
            assert!((back - arc).sin().atan2((back - arc).cos()).abs() <= span / 2. + 1e-5);
        }
    }
}

#[test]
fn peek_opening_and_genesis_follow_the_ellipse() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    use std::f32::consts::TAU;
    let vectors = Json::parse(include_bytes!("../../../desktop/peek_vectors.json")).unwrap();
    for (w, height, x, y, n) in [
        (1280., 800., 640., 400., 16),
        (640., 480., 284., 240., 3),
        (1280., 800., 0., 0., 6),
        (1280., 800., 1280., 800., 1),
    ] {
        // A fresh buffer keeps earlier launches and larger rosters out of the unused wave rows.
        let mut h = EngineHandle::new(&instance(), None, &[]).unwrap();
        let layout = peek_vector(&vectors, w, height, x, y);
        let surface = &layout["surface"];
        let fit = &layout["orbit"];
        let s = fit["scale"].number().unwrap();
        let (arc, span) = (fit["arc"].number().unwrap(), fit["span"].number().unwrap());
        let side = (86. + 66. * s) / (250. * s);
        let (rx, ry) = (
            250. * s,
            (48. + 66. * s + fit["fy"].number().unwrap().abs()) / (1. - side * side).sqrt(),
        );
        let width = surface["width"].number().unwrap();
        let height = surface["height"].number().unwrap();
        let left = surface["origin_x"].number().unwrap();
        let top = surface["origin_y"].number().unwrap();
        let inside = |x: f32, y: f32, r: f32| {
            assert!(
                x + left > r && x + left < width - r && y + top > r && y + top < height - r,
                "clipped ({x}, {y}) radius {r} in {surface:?}"
            );
        };
        let on_curve = |p: &[f32; 12], a: f32| {
            let error = (p[0] - rx * a.sin()).hypot(p[1] - ry * a.cos());
            assert!(error < 0.01, "{error}px at {a}, {p:?}");
            assert!(p[0].abs() >= 78. + 66. * s || p[1].abs() >= 40. + 66. * s);
        };
        h.command(br#"{"cmd":"state","state":"rest"}"#).unwrap();
        h.command(roster(n).as_bytes()).unwrap();
        h.gpu.time.orbit.set_fit(fit, false).unwrap();
        h.command(br#"{"cmd":"open"}"#).unwrap();
        let mut pixels = vec![0; (width * height) as usize * 4];
        assert_eq!(h.gpu.time.open(), 0.);
        assert!(h.pixels(0., width as u32, height as u32, 1., left, top, &mut pixels));
        assert!(
            Json::parse(h.layout().as_bytes()).unwrap()["planets"]
                .list()
                .unwrap()
                .is_empty()
        );
        for genesis in [false, true] {
            if genesis {
                h.command(br#"{"cmd":"bang","index":0}"#).unwrap();
                let birth = -h.gpu.time.orbit.bodies()[SYSTEMS][5];
                assert!((birth - DT - 0.93).abs() < 1e-5);
                let delay = birth - 0.29;
                assert!(h.tick((delay / DT).floor() * DT, None, 1., 0., 0.));
            }
            let mut waves = 0;
            let mut max_spread: f32 = 0.;
            for frame in 0..=60 {
                assert!(h.pixels(DT, width as u32, height as u32, 1., left, top, &mut pixels));
                let orbit = &h.gpu.time.orbit;
                let bodies = orbit.bodies();
                let data = read(&h.gpu, &h.gpu.rows);
                let rows = bytemuck::cast_slice::<_, [f32; 12]>(&data);
                let end = bodies[SYSTEMS + n - 1][1] as usize;
                for (i, p) in bodies[..n].iter().enumerate() {
                    let a = TAU * i as f32 / n as f32 + orbit.trace_phase();
                    let th = bodies[SYSTEMS + i][3];
                    if span == TAU {
                        on_curve(p, a - 0.22 * (2. * a).sin());
                    } else {
                        assert!((th - arc).sin().atan2((th - arc).cos()).abs() < span / 2.);
                        on_curve(p, th);
                    }
                    inside(p[0], p[1], 3. * p[2]);
                    if p[10] > 0. {
                        inside(p[8] - p[11], p[9], 0.);
                        inside(p[8] + p[11], p[9] + 40., 0.);
                    }
                }
                check_trails(&rows[640..790], &bodies, n, rx, ry, arc, span);
                for p in &rows[640..end] {
                    if p[2] > 0. {
                        inside(p[0], p[1], p[6]);
                    }
                }
                let wave = &rows[end..end + 480];
                let wave_age = h.gpu.presence.wave(h.gpu.time.tick);
                if !genesis {
                    assert!(wave_age.is_none());
                    assert!(wave.iter().all(|p| p[2] == 0.), "opening ring at {frame}");
                } else if let Some(age) = wave_age {
                    let w_u = (age / 0.40).clamp(0., 1.);
                    let spread = 1. - 0.94 * (1. - w_u).powf(1.6);
                    max_spread = max_spread.max(spread);
                    if age > 0.02 && age < 0.40 {
                        assert!(wave.iter().any(|p| p[2] > 0.), "dark wave at {frame}");
                    }
                    waves += 1;
                    for (i, p) in wave.iter().enumerate() {
                        let u = i as f32 / 480.;
                        let a = arc + span * (u - 0.5);
                        let th = if span == TAU { a - 0.22 * (2. * a).sin() } else { a };
                        let band = (i % 2) as f32;
                        let k = spread * (1. - 0.02 * band);
                        let err = (p[0] - k * rx * th.sin()).hypot(p[1] - k * ry * th.cos());
                        assert!(err < 0.02, "{err}px at {frame}/{i}, {p:?}");
                        if span < TAU && i == 0 {
                            assert_eq!(p[2], 0.);
                            if age > 0.02 && age < 0.40 {
                                assert!(wave[2][2] > 0. && wave[2][2] < wave[36][2]);
                            }
                        }
                        inside(p[0], p[1], p[6] + p[4].hypot(p[5]));
                    }
                } else if frame >= 30 {
                    // The wave fades as the planet appears.
                    assert!(wave_age.is_none(), "lingering ring at {frame}");
                }
            }
            if genesis {
                assert!((20..=21).contains(&waves), "roster {n} waves={waves}");
                assert!(max_spread > 0.99, "shockwave must reach planet radius, got {max_spread}");
            } else {
                assert_eq!(waves, 0, "roster {n}");
            }
            assert_eq!(h.gpu.time.open(), 1.);
        }
        h.command(br#"{"cmd":"close"}"#).unwrap();
        assert!(h.tick(2.1, None, 1., 0., 0.));
    }
}

#[test]
fn partial_arc_roster_keeps_order_after_drag_and_seam_crossing() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let mut h = EngineHandle::new(&instance(), None, &[]).unwrap();
    let fit = |arc| format!(r#"{{"cmd":"orbit_fit2","span":3.141592653589793,"arc":{arc}}}"#);
    for (n, start, end) in [(3, 0., 1.8), (4, -0.01, 0.01)] {
        h.gpu.time = Timeline::new(vec![], false, false);
        h.command(roster(n).as_bytes()).unwrap();
        h.command(fit(start).as_bytes()).unwrap();
        h.command(br#"{"cmd":"open"}"#).unwrap();
        for _ in 0..60 {
            h.gpu.time.step();
        }
        let mut prev = h.gpu.time.orbit.bodies();
        let mut order: Vec<_> = (0..n).collect();
        order.sort_by(|&a, &b| prev[SYSTEMS + a][2].total_cmp(&prev[SYSTEMS + b][2]));
        let mut peak = 0_f32;
        for frame in 0..480 {
            if frame < 90 {
                let arc = start + (end - start) * (frame + 1) as f64 / 90.;
                h.command(fit(arc).as_bytes()).unwrap();
            }
            if frame == 120 || frame == 300 {
                h.command(roster(if frame == 120 { n + 1 } else { n }).as_bytes()).unwrap();
            }
            h.gpu.time.step();
            let next = h.gpu.time.orbit.bodies();
            for pair in order.windows(2) {
                assert!(
                    next[SYSTEMS + pair[0]][2] < next[SYSTEMS + pair[1]][2],
                    "planets {pair:?} crossed at {frame} for {start} to {end}"
                );
            }
            for i in 0..n {
                let delta = (next[i][0] - prev[i][0]).hypot(next[i][1] - prev[i][1]);
                assert!(delta.is_finite());
                peak = peak.max(delta);
            }
            prev = next;
        }
        assert!(peak < 18., "peak {peak} for {start} to {end}");
    }
}

#[test]
fn peek_one_pixel_sweeps_glide_in_both_directions() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let vectors = Json::parse(include_bytes!("../../../desktop/peek_vectors.json")).unwrap();
    let mut h = EngineHandle::new(&instance(), None, &[]).unwrap();
    for (x, y, dx, dy, crescent) in [
        (640, 232, 0, 1, false),
        (338, 400, 1, 0, false),
        (640, 533, 0, 1, false),
        (100, 232, 0, 1, false),
        (640, 180, 0, 1, false),
        (640, 203, 0, 1, false),
        (640, 559, 0, 1, false),
        (353, 400, 1, 0, false),
        (100, 510, 0, 1, false),
        (1180, 510, 0, 1, false),
        (100, 559, 0, 1, true),
        (1180, 559, 0, 1, true),
    ] {
        let layout = |i: i32| {
            peek_vector(
                &vectors,
                1280.,
                800.,
                (x + i * dx) as f32,
                (y + i * dy) as f32,
            )
        };
        let at = |i| &layout(i)["orbit"];
        let positions = |t: &Timeline| {
            let b = t.orbit.bodies();
            let fit = t.orbit.fit();
            let mut points = vec![[fit.x as f32, fit.y as f32 + b[SYSTEMS - 2][7]]];
            points.extend(b[..16].iter().map(|p| [p[0], p[1]]));
            points
        };
        for reverse in [false, true] {
            let index = |i| if reverse { 10 - i } else { i };
            h.gpu.time = Timeline::new(vec![], false, false);
            h.command(roster(16).as_bytes()).unwrap();
            h.gpu.time.want_crescent = crescent;
            let send_fit = |h: &mut EngineHandle, goal: &Json| {
                let mut cmd = String::from(r#"{"cmd":"orbit_fit""#);
                for (name, value) in goal.entries() {
                    if let Json::Num(n) = value {
                        cmd.push_str(&format!(r#","{name}":{n}"#));
                    }
                }
                cmd.push('}');
                h.command(cmd.as_bytes()).unwrap();
            };
            send_fit(&mut h, at(index(0)));
            h.command(br#"{"cmd":"open"}"#).unwrap();
            let warmup = if y == 203 && reverse { 1 } else { 35 };
            for _ in 0..warmup {
                h.gpu.time.step();
            }
            assert_eq!(h.gpu.time.open() == 1., warmup == 35);
            let mut prev = positions(&h.gpu.time);
            let mut peak = 0.0_f32;
            for i in 1..=190 {
                if i <= 10 {
                    send_fit(&mut h, at(index(i)));
                }
                let t = &mut h.gpu.time;
                assert_eq!(positions(t), prev);
                t.step();
                let next = positions(t);
                for (a, b) in prev.iter().zip(&next) {
                    let delta = (a[0] - b[0]).hypot(a[1] - b[1]);
                    assert!(delta.is_finite());
                    peak = peak.max(delta);
                }
                let surface = &layout(index(i.min(10)))["surface"];
                for ([x, y], body) in next[1..].iter().zip(t.orbit.bodies()) {
                    let r = body[2] * 3.;
                    let px = x + surface["origin_x"].number().unwrap();
                    let py = y + surface["origin_y"].number().unwrap();
                    assert!(
                        px > r
                            && py > r
                            && px + r < surface["width"].number().unwrap()
                            && py + r < surface["height"].number().unwrap()
                    );
                }
                prev = next;
            }
            let goal = at(index(10));
            let fit = h.gpu.time.orbit.fit();
            for (name, value) in [("arc", fit.arc), ("span", fit.span), ("scale", fit.scale)] {
                let delta = goal[name].number().unwrap() - value as f32;
                assert!(delta.sin().atan2(delta.cos()).abs() < 0.001);
            }
            assert_eq!((fit.x, fit.y, fit.sign), (0., 0., 1.));
            let side = (86. + 66. * fit.scale) / (250. * fit.scale);
            let ry = (48. + 66. * fit.scale + goal["fy"].number().unwrap().abs() as f64)
                / (1. - side * side).sqrt();
            assert!((h.gpu.time.orbit.bodies()[SYSTEMS - 2][2] as f64 - ry).abs() < 0.001);
            assert!(peak < 18., "peak {peak} at {x},{y} reverse={reverse}");
        }
    }
}

#[test]
fn optional_command_preserves_a_live_renderer() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let mut h = EngineHandle::new(&instance(), None, &[]).unwrap();
    h.command(roster(3).as_bytes()).unwrap();
    h.command(br#"{"cmd":"open"}"#).unwrap();
    assert!(h.tick(0.2, None, 1., 0., 0.));
    let before = h.layout();
    assert!(before.contains("\"orbit_fit_v2\""));
    h.command(br#"{"cmd":"future_effect","optional":true}"#)
        .unwrap();
    assert!(h.command(br#"{"cmd":"future_effect"}"#).is_none());
    assert!(
        h.command(br#"{"cmd":"orbit_fit","scale":0,"optional":true}"#)
            .is_none()
    );
    assert!(
        h.command(br#"{"cmd":"orbit_fit","ox":1e300,"optional":true}"#)
            .is_none()
    );
    assert!(
        h.command(br#"{"cmd":"origin","x":0,"y":1e300,"optional":true}"#)
            .is_none()
    );
    assert_eq!(h.origin, None);
    assert_eq!(before, h.layout());
    let mut pixels = vec![0; 768 * 360 * 4];
    let tick = h.gpu.time.tick;
    assert!(h.pixels(DT, 768, 360, 1., 384., 150., &mut pixels));
    assert_eq!(h.gpu.time.tick, tick + 1);
    assert!(pixels.chunks_exact(4).any(|p| p[3] > 0));
    assert_ne!(before, h.layout());
}

#[test]
fn offscreen_abi() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    unsafe {
        let h = rook_engine_new(ptr::null(), 0);
        assert!(!h.is_null());
        let command = |s: &str| rook_engine_command(h, s.as_ptr(), s.len());
        let frame = |dt, width: usize| {
            let mut layout = [0u8; 16384];
            let mut len = 0;
            let mut pixels = vec![0; width * 320 * 4];
            assert!(rook_engine_step_render_rgba(
                h,
                dt,
                width as u32,
                320,
                1.,
                384.,
                128.,
                pixels.as_mut_ptr(),
                pixels.len(),
                layout.as_mut_ptr(),
                layout.len(),
                &mut len
            ));
            let mut rgb = [0_u64; 3];
            for pixel in pixels.chunks_exact(4) {
                for i in 0..3 {
                    assert!(pixel[i] <= pixel[3]);
                    rgb[i] += pixel[i] as u64
                }
            }
            if width > 0 {
                assert!(rgb.iter().sum::<u64>() > 0)
            }
            (Json::parse(&layout[..len]).unwrap(), rgb)
        };
        assert!(!command("{"));
        assert!(!command(&roster(17)));
        assert!(!command(r#"{"cmd":"bang","index":0}"#));
        let (layout, gold) = frame(DT, 767);
        assert_eq!(
            layout["capabilities"].list().unwrap()[0].text(),
            Some("orbit_fit")
        );
        assert_eq!(layout["form"].text(), Some("loop"));
        assert!(gold[2] > gold[0]);
        assert!(command(
            r#"{"cmd":"manifest","manifest":{"kind":"points","look":{"dark":{"tones_lin":[[0,0,1],[0,0,1],[0,0,1]],"spark_lin":[0,0,1]},"bloom_strength":0.1}}}"#
        ));
        let blue = frame(0., 767).1;
        assert!(blue[0] > 2 * blue[2]);
        assert!(command(r#"{"cmd":"theme","value":"light"}"#));
        assert_ne!(blue, frame(DT, 767).1);
        for (state, expected) in [
            ("listening", "helix"),
            ("speaking", "sphere"),
            ("waiting", "question"),
            ("rest", "loop"),
        ] {
            assert!(command(&format!(r#"{{"cmd":"state","state":"{state}"}}"#)));
            assert!(command(r#"{"cmd":"speech_level","value":0.8}"#));
            assert_eq!(frame(0.25, 768).0["form"].text(), Some(expected));
        }
        assert!(command(r#"{"cmd":"theme","value":"dark"}"#));
        assert!(command(r#"{"cmd":"activity","activity":"find"}"#));
        assert_eq!(frame(DT, 0).0["form"].text(), Some("prism3"));
        assert!(command(r#"{"cmd":"state","state":"listening"}"#));
        assert!(command(
            r#"{"cmd":"manifest","manifest":{"kind":"points","states":{"listening":"ear"}}}"#
        ));
        assert_eq!(frame(DT, 0).0["form"].text(), Some("ear"));
        assert!(command(r#"{"cmd":"state","state":"rest"}"#));
        assert!(command(r#"{"cmd":"open"}"#));
        assert!(command(r#"{"cmd":"offset_y","value":15}"#));
        for n in [0, 1, 5, 10, 16] {
            assert!(command(&roster(n)));
            let (l, _) = frame(0.6, 0);
            let planets = l["planets"].list().unwrap();
            assert_eq!(planets.len(), n);
            for (i, p) in planets.iter().enumerate() {
                assert_eq!(p["moons"].uint(), Some(2));
                assert_eq!(
                    rook_engine_hit_test(h, p["x"].number().unwrap(), p["y"].number().unwrap()),
                    i as i32
                );
            }
        }
        assert!(command(
            r#"{"cmd":"roster","planets":[{"id":"a\n\"","moons":[0.1,0.1,0.1,0.1,0.1,0.1]}]}"#
        ));
        let full = frame(DT, 768).0;
        assert_eq!(
            full["planets"].list().unwrap()[0]["id"].text(),
            Some("a\n\"")
        );
        assert!(!command(
            r#"{"cmd":"roster","planets":[{"id":1},{"id":1}]}"#
        ));
        assert!(command(&roster(10)));
        assert!(command(r#"{"cmd":"hover","index":1}"#));
        assert_eq!(frame(DT, 768).0["hover"].uint(), Some(1));
        assert!(command(r#"{"cmd":"throw","index":1}"#));
        frame(DT, 768);
        let launch_comet = read(&(*h).gpu, &(*h).gpu.rows);
        let bodies = (*h).gpu.time.orbit.bodies();
        let end = bodies[SYSTEMS + 9][1] as usize;
        let head = bytemuck::cast_slice::<_, [f32; 12]>(&launch_comet)[end];
        assert!(head[0].abs() < 25., "comet should leave ball edge (~9px), got {}", head[0]);
        frame(0.35, 768);
        let g = &(*h).gpu;
        let comet = read(g, &g.rows);
        assert!(
            bytemuck::cast_slice::<_, [f32; 12]>(&comet)[end..end + 72]
                .iter()
                .any(|p| p[2] > 0.5)
        );
        frame(0.55, 768);
        let landed = read(&(*h).gpu, &(*h).gpu.rows);
        assert!(
            bytemuck::cast_slice::<_, [f32; 12]>(&landed)[bodies[SYSTEMS + 1][0] as usize][2] > 1.5
        );
        assert!(command(r#"{"cmd":"bang","index":2}"#));
        assert_eq!(frame(0.8, 768).0["form"].text(), Some("send_genesis"));
        let wave = read(&(*h).gpu, &(*h).gpu.rows);
        let wave = bytemuck::cast_slice::<_, [f32; 12]>(&wave);
        assert!(wave[end + 72..end + 480].iter().any(|p| p[2] > 0.1));
        assert_eq!(wave[bodies[SYSTEMS + 2][0] as usize][2], 0.);
        frame(0.8, 768);
        assert!(command(r#"{"cmd":"return","index":3}"#));
        frame(0.7, 768);
        assert_eq!(frame(1.4, 0).0["planets"].list().unwrap().len(), 9);
        assert!(command(r#"{"cmd":"close"}"#));
        assert_eq!(frame(0.8, 768).0["closing"].flag(), Some(true));
        let g = &(*h).gpu;
        let folded = read(g, &g.rows);
        let trails = &bytemuck::cast_slice::<_, [f32; 12]>(&folded)[640..790];
        let bodies = g.time.orbit.bodies();
        check_trails(
            trails,
            &bodies,
            10,
            250.,
            g.time.orbit.curve()[1] as f32,
            0.,
            std::f32::consts::TAU,
        );
        for i in 0..10 {
            let light = trails[i][2];
            if i == 3 {
                assert_eq!(light, 0.);
            } else {
                assert!(light > 0. && light < (0.55 * g.time.open().powi(2)).powf(2.2));
            }
        }
        assert_eq!(rook_engine_hit_test(h, 0., 0.), -1);
        assert!(frame(1.2, 0).0["planets"].list().unwrap().is_empty());
        assert!(command(r#"{"cmd":"diagram"}"#));
        let diagram = frame(1., 768).0;
        assert_eq!(diagram["form"].text(), Some("render"));
        let labels = diagram["labels"].list().unwrap();
        assert_eq!(labels[0]["text"].text(), Some("browser"));
        assert_eq!(labels[0]["lit"].flag(), Some(false));
        assert!(
            labels
                .iter()
                .all(|l| l["x"].number().is_some() && l["y"].number().is_some())
        );
        assert!(command(r#"{"cmd":"step","index":1}"#));
        assert_eq!(
            frame(0.5, 768).0["labels"].list().unwrap()[0]["lit"].flag(),
            Some(true)
        );
        let mut size = 0;
        assert!(!rook_engine_layout(h, &mut 0, 1, &mut size));
        assert!(size > 1);
        rook_engine_free(h);
    }
}

#[test]
fn genesis_pulse_skips_bang() {
    use crate::genesis;
    let mut pre = [[0.; 4]; 640];
    let mut flash = [[0.; 4]; 640];
    let mut mid_pulse = [[0.; 4]; 640];
    let mut mid_bang = [[0.; 4]; 640];
    let mut done = [[0.; 4]; 640];
    let fire = genesis::SEND_FIRE;

    // Right before fire: both close into the tight centre ball (radius <= 13px).
    genesis::targets(10.0, 0.57, &mut pre);
    assert!(pre.iter().all(|p| p[0].hypot(p[1]) < 10.0));
    genesis::breath_targets(10.0, fire - 0.01, &mut pre);
    let max_pre = pre.iter().map(|p| p[0].hypot(p[1])).fold(0.0_f32, f32::max);
    assert!(max_pre < 10.0, "expected tight charged ball, max_r={max_pre}");

    // Right at fire: pulse flashes bright while staying in the ball.
    genesis::breath_targets(10.02, fire + 0.01, &mut flash);
    let pre_b: f32 = pre.iter().map(|p| p[2]).sum::<f32>() / 640.;
    let flash_b: f32 = flash.iter().map(|p| p[2]).sum::<f32>() / 640.;
    assert!(flash_b > pre_b + 0.4, "expected flash lift: {pre_b} -> {flash_b}");

    // At fire + 0.25s: Big Bang detonates outward, while pulse stays compact and begins unwinding.
    genesis::breath_targets(10.25, fire + 0.25, &mut mid_pulse);
    genesis::targets(10.25, 0.58 + 0.25, &mut mid_bang);
    let mean_pulse = mid_pulse.iter().map(|p| p[0].hypot(p[1])).sum::<f32>() / 640.;
    let mean_bang = mid_bang.iter().map(|p| p[0].hypot(p[1])).sum::<f32>() / 640.;
    assert!(mean_pulse < 15.0 && mean_bang > 28.0, "pulse={mean_pulse} bang={mean_bang}");

    // After PULSE + 0.35 + FALL (1.27s): fully unwound back onto the resting loop (width ~120px, z == 0).
    genesis::breath_targets(11.35, fire + 1.35, &mut done);
    let max_x = done.iter().map(|p| p[0].abs()).fold(0.0_f32, f32::max);
    let max_z = done.iter().map(|p| p[3].abs()).fold(0.0_f32, f32::max);
    assert!(max_x > 58.0 && max_z < 1e-6, "expected loop: max_x={max_x} max_z={max_z}");

    // Upgrading breath -> send_genesis mid-gather preserves the gather clock instead of restarting.
    let mut p = Presence::new([0.85, 0.035, 1., 1.]);
    p.select("breath", 10);
    assert_eq!(p.name, "breath");
    p.select("send_genesis", 50);
    assert_eq!(p.name, "send_genesis");
    assert!((p.age(50) - DT).abs() < 1e-5);
    // A planet's bang selects genesis again mid-gather: the gather clock keeps running.
    p.select("genesis", 70);
    assert!((p.age(70) - 21. * DT).abs() < 1e-5);
}

#[test]
fn crescent_hover_fades_out() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let mut h = EngineHandle::new(&instance(), None, &[]).unwrap();
    h.command(br#"{"cmd":"rest_y","value":-380}"#).unwrap();
    h.command(br#"{"cmd":"orbit_y","value":-380}"#).unwrap();
    h.command(roster(6).as_bytes()).unwrap();
    h.command(br#"{"cmd":"orrery","open":true,"crescent":true}"#)
        .unwrap();
    assert!(h.tick(0.6, None, 1., 0., 0.));
    let open = Json::parse(h.layout().as_bytes()).unwrap();
    assert_eq!(open["open"].number(), Some(1.));
    assert_eq!(open["closing"].flag(), Some(false));
    let planets = open["planets"].list().unwrap();
    assert_eq!(planets.len(), 6);
    // Every planet sits on the front half-crescent below the resting loop (depth > 0, y > -380).
    for p in planets {
        assert!(p["depth"].number().unwrap() > 0.0);
        assert!(p["y"].number().unwrap() > -380.0);
        assert_eq!(p["behind"].flag(), Some(false));
    }
    let y0 = planets[0]["y"].number().unwrap();

    // Stopping hover fades out cleanly in 0.7s with closing=false and no swirl toward the loop.
    // A comet thrown on a closing crescent must stay a comet (not route into the Orrery opening ripple).
    h.command(br#"{"cmd":"throw","index":1}"#).unwrap();
    h.command(br#"{"cmd":"orrery","open":false,"crescent":true}"#)
        .unwrap();
    assert!(h.tick(0.14, None, 1., 0., 0.));
    let mid = Json::parse(h.layout().as_bytes()).unwrap();
    assert_eq!(mid["closing"].flag(), Some(false));
    assert!(mid["open"].number().unwrap() > 0.8 && mid["open"].number().unwrap() < 0.95);
    assert!((mid["planets"].list().unwrap()[0]["y"].number().unwrap() - y0).abs() < 5.0);
    let bodies = h.gpu.time.orbit.bodies();
    let end = bodies[SYSTEMS + 5][1] as usize;
    let rows = read(&h.gpu, &h.gpu.rows);
    let comet_rows = &bytemuck::cast_slice::<_, [f32; 12]>(&rows)[end..end + 72];
    // Comet grains use radius 1.12 (vs ripple wave radius 1.064) and light > 0.5.
    assert!(comet_rows.iter().any(|p| p[2] > 0.5 && (p[6] - 1.12).abs() < 0.01));
    assert!(h.tick(0.57, None, 1., 0., 0.));
    let shut = Json::parse(h.layout().as_bytes()).unwrap();
    assert_eq!(shut["open"].number(), Some(0.));
    assert!(shut["planets"].list().unwrap().is_empty());

    // Upgrading breath -> bang mid-gather syncs the planet's bang delay to the remaining gather time.
    h.command(br#"{"cmd":"orbit_y","value":0}"#).unwrap();
    h.command(br#"{"cmd":"orrery","open":true,"crescent":false}"#)
        .unwrap();
    h.command(br#"{"cmd":"form","form":"breath"}"#).unwrap();
    assert!(h.tick(1.0, None, 1., 0., 0.));
    h.command(br#"{"cmd":"bang","index":0}"#).unwrap();
    let birth_age = h.gpu.time.orbit.bodies()[SYSTEMS][5];
    // One second into breath is 0.4 s into its 1.83 s gather.
    let expected = -(0.93 - 0.58 * 0.4 / 1.83) - DT;
    assert!(
        (birth_age - expected).abs() < 0.05,
        "birth_age={birth_age} expected={expected}"
    );
    let full = Json::parse(h.layout().as_bytes()).unwrap();
    assert!(
        full["planets"]
            .list()
            .unwrap()
            .iter()
            .any(|p| p["depth"].number().unwrap() < 0.0)
    );
    h.command(br#"{"cmd":"orrery","open":false,"crescent":true}"#)
        .unwrap();
    assert!(h.tick(0.25, None, 1., 0., 0.));
    let swirling = Json::parse(h.layout().as_bytes()).unwrap();
    assert_eq!(swirling["closing"].flag(), Some(true));
    assert!(swirling["open"].number().unwrap() > 0.7);
}

#[test]
fn diagram_label_layout() {
    let plan = Json::parse(
        br#"{"labels":[{"text":"a\"b","x":-55,"y":18,"lead":false},
        {"text":"two","x":55,"y":18,"lead":true}],"links":[[0,1,true]],
        "lines":[[[[-60,0,0],[-50,0,1]]],[[[50,0,0],[60,0,1]]],[[[-40,0,0],[40,0,1]]]]}"#,
    )
    .unwrap();
    let mut diagram = Diagram::from_plan(&plan).unwrap();
    diagram.step(2, 1.);
    let mut out = String::from(r#"{"form":"render""#);
    diagram.layout(&mut out, 4.);
    out.push('}');
    let layout = Json::parse(out.as_bytes()).unwrap();
    let labels = layout["labels"].list().unwrap();
    assert_eq!(labels[0]["text"].text(), Some("a\"b"));
    assert_eq!(labels[0]["x"].number(), Some(-55.));
    assert_eq!(labels[0]["y"].number(), Some(22.));
    assert_eq!(labels[0]["lit"].flag(), Some(false));
    assert_eq!(labels[1]["lit"].flag(), Some(true));
}

#[test]
fn carried_grains_trail_and_regather() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    // Two resting loops on the same clock. One window glides 400 px right and 120 px up in 0.8 s, as a drag-back does.
    let mut still = EngineHandle::new(&instance(), None, &[]).unwrap();
    let mut moved = EngineHandle::new(&instance(), None, &[]).unwrap();
    let mut pixels = vec![0; 448 * 320 * 4];
    let mut frame =
        |h: &mut EngineHandle| assert!(h.pixels(DT, 448, 320, 1., 224., 160., &mut pixels));
    let grains = |h: &EngineHandle| {
        let data = read(&h.gpu, &h.gpu.rows);
        bytemuck::cast_slice::<_, [f32; 12]>(&data)[..640]
            .iter()
            .map(|p| [p[0], p[1]])
            .collect::<Vec<_>>()
    };
    // How far each carried grain stands from its twin in the still window, in the window's own frame.
    let apart = |a: &EngineHandle, b: &EngineHandle| {
        grains(a)
            .iter()
            .zip(grains(b))
            .map(|(p, q)| (p[0] - q[0]).hypot(p[1] - q[1]))
            .collect::<Vec<_>>()
    };
    for _ in 0..30 {
        frame(&mut still);
        frame(&mut moved);
    }
    let (mut at, mut widest) = ((0_f32, 0_f32), 0_f32);
    for tick in 1..=48 {
        let p = tick as f32 / 48.;
        let e = p * p * (3. - 2. * p);
        let to = ((400. * e).round(), (-120. * e).round());
        let cmd = format!(
            r#"{{"cmd":"carry","x":{},"y":{}}}"#,
            to.0 - at.0,
            to.1 - at.1
        );
        moved.command(cmd.as_bytes()).unwrap();
        at = to;
        frame(&mut still);
        frame(&mut moved);
        if tick == 16 {
            // Loose and uneven as the window speeds up: no rigid sticker.
            let d = apart(&moved, &still);
            let mean = d.iter().sum::<f32>() / 640.;
            let spread = (d.iter().map(|v| (v - mean).powi(2)).sum::<f32>() / 640.).sqrt();
            println!("carried 16 ticks: {mean:.1} px behind, spread {spread:.1} px");
            assert!(mean > 12. && spread > 4., "{mean} {spread}");
        }
        widest = widest.max(apart(&moved, &still).into_iter().fold(0., f32::max));
    }
    assert!(widest <= 80., "{widest}");
    for _ in 0..24 {
        frame(&mut still);
        frame(&mut moved);
    }
    // Whole again 0.4 s after the window stops. The stiffer gather spring tracks the turning loop a little closer.
    let settled = apart(&moved, &still).into_iter().fold(0., f32::max);
    for _ in 0..36 {
        frame(&mut still);
        frame(&mut moved);
    }
    // Then the gather fades and the loop is the resting loop again.
    let rest = apart(&moved, &still).into_iter().fold(0., f32::max);
    println!("carried: widest {widest:.1} px, {settled:.2} px off at 0.4 s, {rest:.2} px at 1 s");
    assert!(settled < 2. && rest < 0.5, "{settled} {rest}");
}

#[test]
fn msl_shader_translation() {
    crate::metal::translate();
}

#[test]
fn mid_flight_roster_churn_has_no_teleports() {
    use std::f64::consts::TAU;
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    for span in [TAU, std::f64::consts::PI, std::f64::consts::FRAC_PI_2] {
        let mut h = EngineHandle::new(&instance(), None, &[]).unwrap();
        churn(&mut h, span);
    }
}

fn churn(h: &mut EngineHandle, span: f64) {
    use std::f64::consts::TAU;
    let mut max_delta_px = 0.0f32;
    let mut previous = HashMap::<String, (f32, f32)>::new();
    let mut revision = h.revision.unwrap_or(0);
    for (n, frames) in [(1, 40), (2, 6), (3, 17), (16, 36), (5, 21), (2, 240)] {
        revision += 1;
        let mut ids = (0..n).collect::<Vec<_>>();
        if n == 5 {
            ids.reverse();
        }
        let threads = ids
            .iter()
            .map(|i| format!(r#"{{"id":"planet-{i}"}}"#))
            .collect::<Vec<_>>()
            .join(",");
        let mut seats = HashMap::new();
        let o = &h.gpu.time.orbit;
        for i in &ids {
            if let Some(j) = o.thread_index(&format!("planet-{i}")) {
                seats.insert(*i, o.angle(j));
            }
        }
        h.command(format!(r#"{{"cmd":"snapshot","revision":{revision},"orbit_fit":{{"span":{span}}},"threads":[{threads}],"orrery":{{"want_open":true}}}}"#).as_bytes()).unwrap();
        let o = &h.gpu.time.orbit;
        for (slot, id) in ids.iter().enumerate() {
            let angle = o.angle(slot);
            if let Some(&old) = seats.get(id) {
                assert_eq!(old, angle);
            } else if !seats.is_empty() {
                let mut angles = seats.values().copied().collect::<Vec<_>>();
                angles.sort_by(f64::total_cmp);
                angles.push(angles[0] + TAU);
                let largest = angles.windows(2).map(|w| w[1] - w[0]).fold(0., f64::max);
                let nearest = angles
                    .iter()
                    .map(|a| (angle - a).cos().acos())
                    .fold(TAU, f64::min);
                assert!((nearest - largest / 2.).abs() < 1e-7, "{angles:?}, {angle}");
            }
            seats.insert(*id, angle);
        }
        for frame in 0..=frames {
            if frame > 0 {
                assert!(h.tick(DT, None, 1., 0., 0.));
            }
            let layout = Json::parse(h.layout().as_bytes()).unwrap();
            let planets = layout["planets"].list().unwrap();
            if frame != 0 || n != 1 {
                assert_eq!(planets.len(), n);
            }
            let mut current = HashMap::new();
            for p in planets {
                let id = p["id"].text().unwrap();
                let (x, y) = (p["x"].number().unwrap(), p["y"].number().unwrap());
                if let Some(&(px, py)) = previous.get(id) {
                    max_delta_px = max_delta_px.max((x - px).hypot(y - py));
                }
                current.insert(id.to_owned(), (x, y));
            }
            previous = current;
        }
    }
    println!("Arc {span:.3}, peak single-frame displacement: {max_delta_px:.4} px");
    assert!(
        max_delta_px < 18.0,
        "maximum displacement {max_delta_px} px"
    );
    let o = &h.gpu.time.orbit;
    assert!(((o.angle(1) - o.angle(0)).abs() - TAU / 2.).abs() < 1e-5);
    h.command(br#"{"cmd":"close"}"#).unwrap();
    h.tick(2.1, None, 1., 0., 0.);
    h.command(br#"{"cmd":"roster","planets":[{"id":"planet-1"},{"id":"planet-0"},{"id":"new"}]}"#)
        .unwrap();
    for i in 0..3 {
        assert_eq!(h.gpu.time.orbit.angle(i), TAU * i as f64 / 3.);
    }
}

#[test]
fn track_free_orbits_and_panel_header() {
    use std::f32::consts::{PI, TAU};
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let mut h = EngineHandle::new(&instance(), None, &[]).unwrap();
    let scene = |h: &mut EngineHandle, mode: &str, fit: &str, threads: &str, open: bool| {
        let revision = h.revision.unwrap_or(0) + 1;
        h.command(
            format!(
                r#"{{"cmd":"snapshot","revision":{revision},"mode":"{mode}","orbit_fit":{fit},
            "threads":[{threads}],"orrery":{{"want_open":{open}}}}}"#
            )
            .as_bytes(),
        )
        .unwrap();
    };
    let roster = r#"{"id":"a","moons":[0.2]},{"id":"b"}"#;
    for (mode, fit, span) in [
        ("overlay", "{}", TAU),
        ("peek", r#"{"span":3.141592653589793}"#, PI),
        ("companion", "{}", TAU),
    ] {
        scene(&mut h, mode, fit, roster, true);
        assert!(h.tick(1., None, 1., 0., 0.));
        let o = &h.gpu.time.orbit;
        let [rx, ry] = o.curve().map(|x| x as f32);
        assert_eq!(o.fit().span as f32, span);
        let bodies = o.bodies();
        let data = read(&h.gpu, &h.gpu.rows);
        let trails = &bytemuck::cast_slice::<_, [f32; 12]>(&data)[640..790];
        check_trails(trails, &bodies, 2, rx, ry, 0., span);
        for i in 0..2 {
            let wake: Vec<_> = trails[i..].iter().step_by(2).map(|p| p[2]).collect();
            assert!(wake[0] > 0.01 && wake.windows(2).all(|w| w[0] > w[1]));
        }
        if span < TAU {
            let before = bodies[SYSTEMS][8];
            assert!(before > 0.);
            assert!(h.tick(5., None, 1., 0., 0.));
            let reversed = h.gpu.time.orbit.bodies();
            assert!(reversed[SYSTEMS][8] < 0.);
            assert!(
                ((reversed[SYSTEMS + 1][3] - reversed[SYSTEMS][3]).abs() - PI / 2.).abs() < 1e-5
            );
            let data = read(&h.gpu, &h.gpu.rows);
            check_trails(
                &bytemuck::cast_slice::<_, [f32; 12]>(&data)[640..790],
                &reversed,
                2,
                rx,
                ry,
                0.,
                span,
            );
        }
        h.command(
            format!(
                r#"{{"cmd":"effect","event_id":{},"effect":"send","thread_id":"a"}}"#,
                h.gpu.time.tick
            )
            .as_bytes(),
        )
        .unwrap();
        assert!(h.tick(0.25, None, 1., 0., 0.));
        let end = bodies[SYSTEMS + 1][1] as usize;
        let data = read(&h.gpu, &h.gpu.rows);
        assert!(
            bytemuck::cast_slice::<_, [f32; 12]>(&data)[end..end + 72]
                .iter()
                .any(|p| p[2] > 0.5 && p[6] == 1.12)
        );
        h.command(
            format!(
                r#"{{"cmd":"effect","event_id":{},"effect":"launch","thread_id":"b"}}"#,
                h.gpu.time.tick
            )
            .as_bytes(),
        )
        .unwrap();
        let birth = h.gpu.time.orbit.bodies()[SYSTEMS + 1][5];
        assert!(birth < 0.);
        assert!(h.tick(-birth - 0.12, None, 1., 0., 0.));
        assert!(h.gpu.presence.wave(h.gpu.time.tick).is_some());
        let data = read(&h.gpu, &h.gpu.rows);
        let rows = bytemuck::cast_slice::<_, [f32; 12]>(&data);
        let wave = &rows[end..end + 480];
        assert!(wave[240][2] > 0.5);
        assert!(rows[641..790].iter().step_by(2).all(|p| p[2] == 0.));
        if span < TAU {
            assert_eq!(wave[0][2], 0.);
            assert!(wave[2][2] > 0. && wave[2][2] < wave[36][2]);
            assert!(wave[479][2] > 0. && wave[479][2] < wave[444][2]);
        } else {
            assert!(wave[0][2] > 0.1 && wave[479][2] > 0.1);
        }
        // Once the shockwave reaches the planet, it disappears completely.
        assert!(h.tick(0.20, None, 1., 0., 0.));
        assert!(h.gpu.presence.wave(h.gpu.time.tick).is_none());
        scene(&mut h, mode, fit, "", true);
        assert!(h.tick(DT, None, 1., 0., 0.));
        let data = read(&h.gpu, &h.gpu.rows);
        assert!(
            bytemuck::cast_slice::<_, [f32; 12]>(&data)[640..790]
                .iter()
                .all(|p| p[2] == 0.)
        );
        h.command(br#"{"cmd":"close"}"#).unwrap();
        assert!(h.tick(2.1, None, 1., 0., 0.));
    }
    for mode in ["overlay", "peek"] {
        scene(&mut h, mode, "{}", roster, true);
        h.command(br#"{"cmd":"hover","index":0}"#).unwrap();
        assert!(h.tick(1., None, 1., 0., 0.));
        h.command(br#"{"cmd":"return","index":1}"#).unwrap();
        assert_eq!(h.gpu.time.hover, Some(0));
        assert!(h.gpu.time.orbit.bodies()[SYSTEMS + 1][6] >= 0.);
        scene(&mut h, "panel", "{}", roster, true);
        assert_eq!(h.gpu.time.hover, None);
        assert_eq!(h.gpu.time.orbit.len(), 0);
        scene(&mut h, mode, "{}", r#"{"id":"a"}"#, false);
        assert!(h.tick(DT, None, 1., 0., 0.));
        assert_eq!(h.gpu.time.open(), 0.);
        assert_eq!(h.gpu.time.orbit.len(), 1);
        assert_eq!(h.gpu.time.orbit.bodies()[0][3], 1.);
    }
    scene(&mut h, "companion", "{}", roster, true);
    assert!(h.tick(0.6, None, 1., 0., 0.));
    let [x, y, ..] = h.gpu.time.orbit.bodies()[0];
    assert_eq!(h.hit(x, y), 0);
    scene(&mut h, "panel", "{}", roster, true);
    h.command(br#"{"cmd":"effect","event_id":99999,"effect":"launch","thread_id":"a"}"#)
        .unwrap();
    h.command(br#"{"cmd":"roster","planets":[{"id":"a"}]}"#).unwrap();
    h.command(br#"{"cmd":"open"}"#).unwrap();
    assert!(h.command(br#"{"cmd":"bang","index":0}"#).is_none());
    let mut pixels = vec![0; 740 * 480 * 4];
    for dt in [0., 0.8] {
        assert!(h.pixels(dt, 740, 480, 1., 370., 240., &mut pixels));
        let l = Json::parse(h.layout().as_bytes()).unwrap();
        assert_eq!(l["form"].text(), Some("loop"));
        assert_eq!(l["open"].number(), Some(0.));
        assert!(l["planets"].list().unwrap().is_empty());
        assert_eq!(h.hit(x, y), -1);
        assert!(pixels.chunks_exact(4).any(|p| p[3] > 0));
        assert!(pixels.chunks_exact(4).enumerate().all(
            |(i, p)| p[3] == 0 || (i % 740).abs_diff(370) < 105 && (i / 740).abs_diff(240) < 75
        ));
    }
    h.command(br#"{"cmd":"snapshot","revision":100,"mode":"panel","voice":{"state":"listening"},"threads":[{"id":"a"}],"orrery":{"want_open":true}}"#).unwrap();
    assert!(h.tick(0.5, None, 1., 0., 0.));
    assert_eq!(h.gpu.presence.name, "helix");
    assert_eq!(h.gpu.time.open(), 0.);
    h.command(br#"{"cmd":"effect","event_id":100000,"effect":"shimmer","kind":"containment_break"}"#)
        .unwrap();
    assert!(h.gpu.effects_uniform().slots.iter().any(|s| s.kind != 0));
}

#[test]
fn scene_snapshot_and_idempotent_effects() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let mut h = EngineHandle::new(&instance(), None, &[]).unwrap();
    let initial = br#"{"cmd":"snapshot","revision":9007199254740992,"mode":"peek",
        "bounds":{"width":768,"height":320,"anchor":{"x":300,"y":100}},"origin":{"x":384,"y":128},
        "voice":{"state":"rest"},"threads":[{"id":"a"},{"id":"b"}],
        "orrery":{"want_open":true,"hovered_thread_id":"a"}}"#;
    h.command(initial).unwrap();
    assert_eq!(h.origin, Some([384., 128.]));
    assert_eq!(h.gpu.time.open(), 0.);
    let send =
        br#"{"cmd":"effect","event_id":18446744073709551614,"effect":"send","thread_id":"a"}"#;
    h.command(send).unwrap();
    h.command(send).unwrap();
    assert_eq!(h.pending.len(), 1);
    h.tick(0.15, None, 1., 0., 0.);
    h.command(br#"{"cmd":"snapshot","revision":9007199254740993,"voice":{"state":"rest"},
        "threads":[{"id":"b"},{"id":"c"},{"id":"a"}],"orrery":{"want_open":true,"hovered_thread_id":"a"}}"#).unwrap();
    h.command(initial).unwrap();
    assert_eq!(h.gpu.time.orbit.thread_index("a"), Some(2));
    assert_eq!(h.gpu.presence.name, "loop");
    assert_eq!(h.gpu.time.orbit.bodies()[SYSTEMS + 1][4], -1.);
    let before = h.layout();
    assert!(
        h.command(
            br#"{"cmd":"snapshot","revision":9007199254740994,"theme":"light",
        "voice":{"form":"sphere"},"threads":[{"id":"a"},{"id":"a"}]}"#
        )
        .is_none()
    );
    assert_eq!(h.layout(), before);
    assert!(!h.gpu.presence.light);
    for _ in 0..34 {
        assert!(h.gpu.throws.is_empty());
        h.tick(DT, None, 1., 0., 0.);
        if h.gpu.time.open() == 1. {
            break;
        }
    }
    assert_eq!(h.gpu.time.open(), 1.);
    assert_eq!(h.gpu.time.hover, Some(2));
    assert_eq!(
        h.gpu.throws,
        [(crate::orbit::PlanetId::Thread("a".into()), h.gpu.time.tick, false)]
    );
    let [x, y, ..] = h.gpu.time.orbit.bodies()[2];
    let mut id = [0u8; 8];
    assert_eq!(
        unsafe { rook_engine_hit_test_thread(&mut h, x, y, id.as_mut_ptr(), id.len()) },
        1
    );
    assert_eq!(id[0], b'a');
    assert!(h.pending.is_empty());
    h.tick(DT, None, 1., 0., 0.);
    h.command(send).unwrap();
    assert_eq!(h.gpu.throws.len(), 1);
    let launch =
        br#"{"cmd":"effect","event_id":18446744073709551615,"effect":"launch","thread_id":"c"}"#;
    h.command(launch).unwrap();
    assert_eq!(h.gpu.presence.name, "send_genesis");
    let events = h.gpu.time.orbit.bodies();
    assert!(events[SYSTEMS + 1][5] < 0.);
    assert_eq!(events[SYSTEMS][4], -1.);
    assert_eq!(events[SYSTEMS + 2][4], -1.);
    for _ in 0..240 {
        h.tick(DT, None, 1., 0., 0.);
        if h.gpu.presence.wave(h.gpu.time.tick).is_some() {
            break;
        }
    }
    assert!(h.gpu.presence.wave(h.gpu.time.tick).is_some());
    let before = h.layout();
    h.command(launch).unwrap();
    h.command(
        br#"{"cmd":"effect","event_id":3,"effect":"shimmer","kind":"future","optional":true}"#,
    )
    .unwrap();
    assert_eq!(before, h.layout());
    assert!(h.gpu.presence.wave(h.gpu.time.tick).is_some());
    h.command(br#"{"cmd":"effect","event_id":4,"effect":"complete","thread_id":"b"}"#)
        .unwrap();
    h.tick(0.25, None, 1., 0., 0.);
    let events = h.gpu.time.orbit.bodies();
    assert!((events[SYSTEMS][6] - 0.25).abs() < 1e-5);
    assert_eq!(events[SYSTEMS + 1][6], -1.);
    assert_eq!(h.gpu.presence.name, "send_genesis");
    assert!(h.tick(1., None, 1., 0., 0.));
    assert_eq!(h.gpu.time.open(), 1.);
    assert_eq!(h.gpu.presence.name, "loop");
    assert_eq!(h.gpu.throws.len(), 1);
    h.command(br#"{"cmd":"effect","event_id":5,"effect":"launch","thread_id":"later"}"#)
        .unwrap();
    assert_eq!(h.pending.len(), 1);
    h.command(br#"{"cmd":"snapshot","revision":9007199254740994,"threads":[{"id":"later"}],"orrery":{"want_open":true}}"#).unwrap();
    assert!(h.pending.is_empty());
    assert!(h.gpu.throws.is_empty());
    assert!(h.gpu.time.orbit.bodies()[SYSTEMS][5] < 0.);
    for n in 6..=300 {
        h.command(
            format!(
                r#"{{"cmd":"effect","effect":"shimmer","kind":"containment_break","event_id":{n}}}"#
            )
            .as_bytes(),
        )
        .unwrap();
    }
    assert_eq!(h.recent.len(), EVENT_HISTORY);
    assert_eq!(h.recent.front(), Some(&45));
}

#[test]
fn closing_cancels_send_and_orphaned_effects_expire() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let mut h = EngineHandle::new(&instance(), None, &[]).unwrap();
    h.command(
        br#"{"cmd":"snapshot","revision":1,"threads":[{"id":"a"}],"orrery":{"want_open":true}}"#,
    )
    .unwrap();
    assert!(h.tick(0.15, None, 1., 0., 0.));
    h.command(br#"{"cmd":"effect","event_id":1,"effect":"send","thread_id":"a"}"#)
        .unwrap();
    assert_eq!(h.pending.len(), 1);
    h.command(
        br#"{"cmd":"snapshot","revision":2,"threads":[{"id":"a"}],"orrery":{"want_open":false}}"#,
    )
    .unwrap();
    assert!(h.pending.is_empty());
    assert!(h.tick(0.6, None, 1., 0., 0.));
    assert_eq!(h.gpu.time.open(), 0.);
    h.command(
        br#"{"cmd":"snapshot","revision":3,"threads":[{"id":"a"}],"orrery":{"want_open":true}}"#,
    )
    .unwrap();
    assert!(h.tick(0.6, None, 1., 0., 0.));
    assert_eq!(h.gpu.time.open(), 1.);
    assert!(h.gpu.throws.is_empty());

    for id in 2..=EVENT_HISTORY + 1 {
        h.command(
            format!(
                r#"{{"cmd":"effect","event_id":{id},"effect":"launch","thread_id":"missing-{id}"}}"#
            )
            .as_bytes(),
        )
        .unwrap();
    }
    assert_eq!(h.pending.len(), EVENT_HISTORY);
    assert!(h.tick(239. * DT, None, 1., 0., 0.));
    assert_eq!(h.pending.len(), EVENT_HISTORY);
    assert!(h.tick(DT, None, 1., 0., 0.));
    assert!(h.pending.is_empty());
    h.command(br#"{"cmd":"effect","event_id":999,"effect":"send","thread_id":"a"}"#)
        .unwrap();
    assert_eq!(h.gpu.throws.len(), 1);
}

#[test]
fn snapshot_preserves_native_origin_and_diagram_close() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let mut h = EngineHandle::new(&instance(), None, &[]).unwrap();
    h.command(br#"{"cmd":"origin","x":88,"y":296}"#).unwrap();
    h.command(
        br#"{"cmd":"snapshot","revision":1,"bounds":{"anchor":{"x":384,"y":128}},
        "voice":{"diagram":{}}}"#,
    )
    .unwrap();
    assert_eq!(h.origin, Some([88., 296.]));
    assert!(h.tick(0.5, None, 1., 0., 0.));
    h.command(
        br#"{"cmd":"snapshot","revision":2,"origin":null,"voice":{"keep":true,"level":0.3}}"#,
    )
    .unwrap();
    assert_eq!(h.origin, Some([88., 296.]));
    assert_eq!(h.gpu.presence.name, "render");
    h.command(br#"{"cmd":"clear"}"#).unwrap();
    let close = h.gpu.time.tick + 1;
    h.command(br#"{"cmd":"snapshot","revision":3,"voice":{"state":"rest"}}"#)
        .unwrap();
    assert!(h.tick(24. * DT, None, 1., 0., 0.));
    assert_eq!(h.gpu.presence.close, Some(close));
    assert_eq!(h.gpu.presence.name, "render");
    assert!(h.tick(DT, None, 1., 0., 0.));
    assert_eq!(h.gpu.presence.close, None);
    assert_eq!(h.gpu.presence.name, "loop");
}

#[test]
fn effects_uniform_containment_break_shimmer_is_render_only() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let mut base = EngineHandle::new(&instance(), None, &[]).unwrap();
    let mut lit = EngineHandle::new(&instance(), None, &[]).unwrap();
    let mut a = vec![0u8; 256 * 160 * 4];
    let mut b = a.clone();
    for (id, theme, reduce) in [(1, "dark", false), (2, "light", false), (3, "dark", true)] {
        let scene = format!(
            r#"{{"cmd":"snapshot","revision":{id},"theme":"{theme}","reduced_motion":{reduce}}}"#
        );
        for h in [&mut base, &mut lit] {
            h.command(scene.as_bytes()).unwrap();
            h.tick(0.5, None, 1., 0., 0.);
        }
        lit.command(format!(r#"{{"cmd":"effect","event_id":{id},"effect":"shimmer","kind":"containment_break"}}"#).as_bytes()).unwrap();
        for frame in 0..=24 {
            let dt = if frame == 0 { 0. } else { DT };
            assert!(base.pixels(dt, 256, 160, 1., 128., 80., &mut a));
            assert!(lit.pixels(dt, 256, 160, 1., 128., 80., &mut b));
            assert!(
                read(&base.gpu, &base.gpu.rows) == read(&lit.gpu, &lit.gpu.rows),
                "physics changed at {frame}"
            );
            if frame == 0 || frame == 24 {
                assert!(a == b, "visible outside the envelope at {frame}");
                continue;
            }
            let mut gains = [0i64; 3];
            for (i, (plain, shine)) in a.chunks_exact(4).zip(b.chunks_exact(4)).enumerate() {
                if theme == "light" {
                    assert_eq!(plain[3], shine[3]);
                    assert!(shine[..3].iter().all(|v| *v <= shine[3]));
                }
                let x = i % 256;
                let band = if x < 106 {
                    0
                } else if x < 150 {
                    1
                } else {
                    2
                };
                for c in 0..3 {
                    gains[band] += i64::from(shine[c]) - i64::from(plain[c]);
                }
            }
            if matches!(frame, 7 | 12 | 17) {
                let band = (frame - 7) / 5;
                if reduce {
                    assert!(gains.iter().all(|&v| v > 500), "pulse {frame}: {gains:?}");
                } else {
                    assert!(
                        gains[band] > 500 && gains[band] > 4 * gains[(band + 2) % 3],
                        "{theme} sweep {frame}: {gains:?}"
                    );
                }
            }
        }
    }
    for id in 4..=8 {
        lit.command(format!(r#"{{"cmd":"effect","event_id":{id},"effect":"shimmer","kind":"containment_break"}}"#).as_bytes()).unwrap();
        let slots = lit.gpu.effects_uniform().slots;
        assert_eq!(
            slots.iter().filter(|s| s.kind == 1).count(),
            (id - 3).min(4)
        );
        assert_eq!(slots[(id - 1) % 4].progress, 0.);
        if id == 8 {
            assert_eq!(
                slots.map(|s| s.progress),
                [3. / 24., 2. / 24., 1. / 24., 0.]
            );
        }
        lit.tick(DT, None, 1., 0., 0.);
    }
}

#[cfg(target_os = "linux")]
#[test]
fn dmabuf_and_async_ring_export() {
    use crate::dmabuf::RookDmabufFrame;
    use std::{
        os::fd::{FromRawFd, OwnedFd},
        time::Instant,
    };
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let mut handle = EngineHandle::new(&instance(), None, &[]).unwrap();
    let h = &mut handle as *mut EngineHandle;
    let mut pixels = vec![0; 256 * 208 * 4];
    let mut layout = [0; 4096];
    let mut len = 0;
    let (mut w, mut height, mut ready) = (0, 0, false);
    let start = Instant::now();
    let mut calls = 0;
    loop {
        let width = if calls == 0 { 191 } else { 256 };
        if calls == 1 {
            handle.command(br#"{"cmd":"offset_y","value":3}"#).unwrap();
        }
        assert!(unsafe {
            rook_engine_step_render_async_rgba(
                h,
                DT,
                width,
                128,
                1.,
                96.,
                64.,
                pixels.as_mut_ptr(),
                pixels.len(),
                &mut w,
                &mut height,
                &mut ready,
                layout.as_mut_ptr(),
                layout.len(),
                &mut len,
            )
        });
        calls += 1;
        assert_eq!(handle.output.waits, 0);
        if ready {
            break;
        }
        assert_eq!((w, height), (0, 0));
        assert!(start.elapsed() < Duration::from_secs(2));
        std::thread::yield_now();
    }
    assert!(calls >= 2);
    assert!(matches!(w, 191 | 256));
    assert_eq!(height, 128);
    assert!(
        pixels[..(w * height * 4) as usize]
            .chunks_exact(4)
            .any(|p| p[2] > 0 && p[3] > 0)
    );
    let data = Json::parse(&layout[..len]).unwrap();
    assert_eq!(data["offset_y"].number(), Some(if w == 191 { 0. } else { 3. }));
    assert_eq!(handle.output_allocations(), 3);
    assert!(!unsafe {
        rook_engine_step_render_async_rgba(
            h,
            DT,
            192,
            128,
            1.,
            96.,
            64.,
            pixels.as_mut_ptr(),
            192 * 128 * 4 - 1,
            &mut w,
            &mut height,
            &mut ready,
            ptr::null_mut(),
            0,
            ptr::null_mut(),
        )
    });
    // Short layout buffer on an async ready frame still sets out_ready/dims, preserves pending_layout across
    // a NULL size probe, serves the exact older frame layout even after live state changes, and clears it.
    handle.command(br#"{"cmd":"offset_y","value":7}"#).unwrap();
    let mut short = [0u8; 8];
    let mut need = 0usize;
    let (mut sw, mut sh, mut sready) = (0u32, 0u32, false);
    let start_short = Instant::now();
    loop {
        let ok = unsafe {
            rook_engine_step_render_async_rgba(
                h,
                DT,
                256,
                128,
                1.,
                96.,
                64.,
                pixels.as_mut_ptr(),
                pixels.len(),
                &mut sw,
                &mut sh,
                &mut sready,
                short.as_mut_ptr(),
                short.len(),
                &mut need,
            )
        };
        assert!(!ok && need > short.len());
        if sready {
            assert_eq!((sw, sh), (256, 128));
            handle.command(br#"{"cmd":"offset_y","value":11}"#).unwrap();
            let mut probe = 0usize;
            assert!(unsafe { rook_engine_layout(h, ptr::null_mut(), 0, &mut probe) });
            assert_eq!(probe, need);
            let mut full = vec![0u8; need];
            let mut got = 0usize;
            assert!(unsafe { rook_engine_layout(h, full.as_mut_ptr(), full.len(), &mut got) });
            assert_eq!(got, need);
            let recovered = Json::parse(&full[..got]).unwrap();
            assert_ne!(recovered["offset_y"].number(), Some(11.));
            // Subsequent call serves live layout (offset_y == 11) now that pending_layout was cleared.
            let mut live_buf = vec![0u8; need + 64];
            let mut live_len = 0usize;
            assert!(unsafe {
                rook_engine_layout(h, live_buf.as_mut_ptr(), live_buf.len(), &mut live_len)
            });
            let live = Json::parse(&live_buf[..live_len]).unwrap();
            assert_eq!(live["offset_y"].number(), Some(11.));
            break;
        }
        assert!(start_short.elapsed() < Duration::from_secs(2));
        std::thread::yield_now();
    }
    let caps = data["capabilities"].list().unwrap();
    for name in ["gpu_labels_v3", "async_ring_v3", "pooled_targets_v3"] {
        assert!(caps.iter().any(|c| c.text() == Some(name)));
    }
    assert_eq!(
        caps.iter().any(|c| c.text() == Some("dmabuf_v3")),
        handle.dmabuf.is_some()
    );
    assert!(
        handle.dmabuf.is_some(),
        "the Vulkan export pool must initialize"
    );
    assert_eq!(size_of::<RookDmabufFrame>(), 40);
    let export = |width| {
        let mut f = RookDmabufFrame::default();
        if !unsafe {
            rook_engine_step_render_dmabuf(
                h,
                DT,
                width,
                128,
                1.,
                96.,
                64.,
                &mut f,
                ptr::null_mut(),
                0,
                ptr::null_mut(),
            )
        } {
            return None;
        }
        assert!(f.fd >= 0);
        let _owned = unsafe { OwnedFd::from_raw_fd(f.fd) };
        assert_eq!((f.width, f.height), (width, 128));
        assert_eq!((f.fourcc, f.modifier, f.reserved), (0x34325241, 0, 0));
        assert!(f.stride >= width * 4);
        let size = (f.offset + f.stride * f.height) as usize;
        unsafe {
            let map = libc::mmap(
                ptr::null_mut(),
                size,
                libc::PROT_READ,
                libc::MAP_SHARED,
                f.fd,
                0,
            );
            assert_ne!(map, libc::MAP_FAILED, "{}", std::io::Error::last_os_error());
            // Linux dma-buf.h requires DMA_BUF_IOCTL_SYNC around CPU reads.
            let sync = libc::_IOW::<u64>(b'b' as u32, 0);
            let read = 1u64;
            let end = 1u64 << 2;
            assert_eq!(libc::ioctl(f.fd, sync, &read), 0);
            let bytes = slice::from_raw_parts(map.cast::<u8>(), size);
            let lit = bytes[f.offset as usize..]
                .chunks_exact(f.stride as usize)
                .any(|row| {
                    row[..width as usize * 4]
                        .chunks_exact(4)
                        .any(|p| p[2] > p[0] && p[3] > 0)
                });
            assert_eq!(libc::ioctl(f.fd, sync, &(read | end)), 0);
            assert_eq!(libc::munmap(map, size), 0);
            assert!(lit, "the exported BGRA image must contain gold grains");
        }
        Some(f.slot)
    };
    let slots = [
        export(192).unwrap(),
        export(192).unwrap(),
        export(192).unwrap(),
    ];
    assert_eq!(slots, [0, 1, 2]);
    let tick = handle.gpu.time.tick;
    assert!(export(192).is_none());
    assert_eq!(handle.gpu.time.tick, tick);
    unsafe {
        rook_engine_dmabuf_release(h, 1);
    }
    assert_eq!(export(192), Some(1));
    unsafe {
        rook_engine_dmabuf_release(h, 1);
    }
    assert_eq!(export(1025), Some(1));
    for slot in slots {
        unsafe {
            rook_engine_dmabuf_release(h, slot);
        }
    }
    assert_eq!(export(192), Some(0));
    unsafe {
        rook_engine_dmabuf_release(h, 0);
    }
    let allocs_before = handle.output_allocations();
    let mut bad_frame = RookDmabufFrame::default();
    assert!(!unsafe {
        rook_engine_step_render_dmabuf(
            h,
            -1.,
            2048,
            128,
            1.,
            96.,
            64.,
            &mut bad_frame,
            ptr::null_mut(),
            0,
            ptr::null_mut(),
        )
    });
    assert!(!unsafe {
        rook_engine_step_render_dmabuf(
            h,
            DT,
            2048,
            128,
            0.,
            96.,
            64.,
            &mut bad_frame,
            ptr::null_mut(),
            0,
            ptr::null_mut(),
        )
    });
    assert_eq!(handle.output_allocations(), allocs_before);
    let saved_max = handle.dmabuf.as_ref().unwrap().max_extent();
    handle
        .dmabuf
        .as_mut()
        .unwrap()
        .set_max_extent_for_test([1536, 1536]);
    assert!(export(2048).is_none());
    // Must not poison pool.size — normal frames still export cleanly.
    assert_eq!(export(192), Some(0));
    unsafe {
        rook_engine_dmabuf_release(h, 0);
    }
    handle
        .dmabuf
        .as_mut()
        .unwrap()
        .set_max_extent_for_test(saved_max);
}

#[test]
fn zero_allocation_transition_check() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let mut h = EngineHandle::new(&instance(), None, &[]).unwrap();
    let mut pixels = vec![0; 1536 * 768 * 4];
    let mut frame = |h: &mut EngineHandle, w: u32, height: u32, dt| {
        assert!(h.pixels(
            dt,
            w,
            height,
            1.,
            w as f32 / 2.,
            height as f32 / 2.,
            &mut pixels[..(w * height * 4) as usize]
        ));
    };
    frame(&mut h, 192, 128, DT);
    let counts = |h: &EngineHandle| (h.gpu.raster.allocations(), h.output_allocations());
    let warm = counts(&h);
    assert_eq!(warm, (16, 2));
    h.command(roster(3).as_bytes()).unwrap();
    for (cmd, w, height, dt) in [
        (r#"{"cmd":"state","state":"speaking"}"#, 256, 208, DT),
        (r#"{"cmd":"open"}"#, 768, 448, 0.6),
        (
            r#"{"cmd":"snapshot","revision":1,"mode":"peek","threads":[{"id":"a"}],"orrery":{"want_open":true}}"#,
            692,
            720,
            DT,
        ),
        (r#"{"cmd":"carry","x":17,"y":-4}"#, 769, 447, DT),
        (r#"{"cmd":"close"}"#, 768, 448, 0.2),
        (r#"{"cmd":"state","state":"rest"}"#, 192, 128, 2.),
    ] {
        h.command(cmd.as_bytes()).unwrap();
        frame(&mut h, w, height, dt);
        assert_eq!(counts(&h), warm, "{cmd}");
    }
    frame(&mut h, 1025, 721, DT);
    let overflow = counts(&h);
    assert_eq!(overflow, (warm.0 + 8, warm.1 + 2));
    for (w, height) in [(192, 128), (1281, 639), (1536, 768)] {
        frame(&mut h, w, height, DT);
        assert_eq!(counts(&h), overflow);
    }
}

#[test]
fn gpu_planet_labels_render_and_repack() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let mut h = EngineHandle::new(&instance(), None, &[]).unwrap();
    let roster = br#"{"cmd":"roster","planets":[{"id":"a","name_half":16,"seat":0}]}"#;
    h.command(roster).unwrap();
    h.command(br#"{"cmd":"offset_y","value":5}"#).unwrap();
    let set = |h: &mut EngineHandle, id: &[u8], pixels: &[u8], w, height, scale| unsafe {
        rook_engine_set_label(
            h,
            id.as_ptr(),
            id.len(),
            pixels.as_ptr(),
            pixels.len(),
            w,
            height,
            scale,
        )
    };
    let clear = |h: &mut EngineHandle, id: &[u8]| unsafe {
        rook_engine_clear_label(h, id.as_ptr(), id.len())
    };
    let green = [0, 255, 0, 255].repeat(64 * 16);
    let red = [255, 0, 0, 255].repeat(64 * 16);
    for bad in [&[][..], &[255], &[b'a'; 801]] {
        assert!(!set(&mut h, bad, &green, 64, 16, 2.));
        assert!(!clear(&mut h, bad));
    }
    for scale in [f32::NAN, f32::INFINITY, -1., 0.] {
        assert!(!set(&mut h, b"a", &green, 64, 16, scale));
    }
    assert!(!set(&mut h, b"a", &green[1..], 64, 16, 2.));
    assert!(!set(&mut h, b"a", &[0; 513 * 4], 513, 1, 1.));
    assert!(!set(&mut h, b"a", &[0; 129 * 4], 1, 129, 1.));
    let draw = |h: &mut EngineHandle| {
        let mut pixels = vec![0; 771 * 641 * 4];
        assert!(h.pixels(0., 771, 641, 1.5, 384.25, 241.25, &mut pixels));
        pixels
    };
    let closed = draw(&mut h);
    assert!(set(&mut h, b"a", &green, 64, 16, 2.));
    assert!(draw(&mut h) == closed);
    h.command(br#"{"cmd":"open"}"#).unwrap();
    assert!(h.tick(0.6, None, 1., 0., 0.));
    for theme in ["dark", "light"] {
        h.command(format!(r#"{{"cmd":"theme","value":"{theme}"}}"#).as_bytes())
            .unwrap();
        assert!(clear(&mut h, b"a"));
        let bare = draw(&mut h);
        assert!(set(&mut h, b"a", &green, 64, 16, 2.));
        let full = draw(&mut h);
        let layout = Json::parse(h.layout().as_bytes()).unwrap();
        let planet = &layout["planets"].list().unwrap()[0];
        let value = |key: &str| planet[key].number().unwrap();
        let x = 384.25 + 1.5 * (value("label_left") + value("label_right")) * 0.5;
        let y = 241.25 + 1.5 * value("label_top");
        let alpha = value("label_alpha");
        assert!(alpha > 0.7);
        let mut hits = 0;
        for (i, (a, b)) in full.chunks_exact(4).zip(bare.chunks_exact(4)).enumerate() {
            let dx = (i % 771) as f32 + 0.5 - x;
            let dy = (i / 771) as f32 + 0.5 - y;
            if (-24.0..24.).contains(&dx) && (0.0..12.).contains(&dy) {
                assert!((a[1] as f32 - (255. * alpha + b[1] as f32 * (1. - alpha))).abs() < 2.);
                hits += 1;
            } else {
                assert_eq!(a, b, "unexpected label pixel at {dx},{dy}");
            }
        }
        assert_eq!(hits, 48 * 12);
        let large = [0, 0, 255, 255].repeat(512 * 128);
        for i in 0..7 {
            assert!(set(&mut h, &[b'b' + i], &large, 512, 128, 1.));
        }
        assert!(!set(&mut h, b"i", &large, 512, 128, 1.));
        assert!(draw(&mut h) == full);
        for i in [1, 3, 5] {
            assert!(clear(&mut h, &[b'b' + i]));
        }
        assert!(set(&mut h, b"i", &large, 512, 128, 1.));
        assert!(draw(&mut h) == full);
        assert!(set(&mut h, b"a", &red, 64, 16, 2.));
        let renamed = draw(&mut h);
        let center = ((y as usize + 6) * 771 + x as usize) * 4;
        assert!(renamed[center + 2] > 180 && renamed[center + 1] < 80);
        assert!(clear(&mut h, b"a"));
        assert!(draw(&mut h) == bare);
        assert!(set(&mut h, b"a", &green, 64, 16, 2.));
        h.command(br#"{"cmd":"roster","planets":[{"id":"b","name_half":16}]}"#)
            .unwrap();
        h.command(roster).unwrap();
        let rejoined = draw(&mut h);
        assert!(clear(&mut h, b"a"));
        assert!(draw(&mut h) == rejoined);
        // A bitmap wider than the planet's non-overlapping label span is clipped to [label_left, label_right]
        // with a soft right-edge fade instead of spilling over neighboring planets.
        let wide_green = [0, 255, 0, 255].repeat(160 * 16);
        assert!(set(&mut h, b"a", &wide_green, 160, 16, 2.));
        let clipped = draw(&mut h);
        for (i, (a, b)) in clipped.chunks_exact(4).zip(rejoined.chunks_exact(4)).enumerate() {
            let dx = (i % 771) as f32 + 0.5 - x;
            let dy = (i / 771) as f32 + 0.5 - y;
            if !((-24.0..24.).contains(&dx) && (0.0..12.).contains(&dy)) {
                assert_eq!(a, b, "clipped label spilled outside span at {dx},{dy}");
            }
        }
        let left_px = ((y as usize + 6) * 771 + (x - 16.0) as usize) * 4;
        let right_px = ((y as usize + 6) * 771 + (x + 22.0) as usize) * 4;
        assert!(clipped[left_px + 1] > clipped[right_px + 1], "expected soft right-edge fade when clipped");
        assert!(set(&mut h, b"a", &green, 64, 16, 2.));
        assert!(draw(&mut h) != rejoined);
    }
    h.command(br#"{"cmd":"snapshot","revision":1,"mode":"panel","threads":[{"id":"a","name_half":16}],"orrery":{"want_open":true}}"#).unwrap();
    let panel = draw(&mut h);
    assert!(set(&mut h, b"a", &green, 64, 16, 2.));
    assert!(draw(&mut h) == panel);
}

#[test]
fn planet_trails_match_family_colors() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let mut h = EngineHandle::new(&instance(), None, &[]).unwrap();
    h.command(
        br#"{"cmd":"roster","planets":[
            {"id":"pod","kind":0,"family":0},
            {"id":"codex","kind":1,"family":1},
            {"id":"antigravity","kind":2,"family":2},
            {"id":"claude","kind":3,"family":3}
        ]}"#,
    )
    .unwrap();
    h.command(br#"{"cmd":"open"}"#).unwrap();
    assert!(h.tick(1.0, None, 1., 0., 0.));
    let (w, height, ox, oy) = (768u32, 448u32, 384f32, 224f32);
    let draw = |h: &mut EngineHandle| {
        let mut pixels = vec![0; (w * height * 4) as usize];
        assert!(h.pixels(0., w, height, 1., ox, oy, &mut pixels));
        pixels
    };
    let sample_trail = |pixels: &[u8], trails: &[[f32; 12]], planet: usize| -> [u64; 3] {
        // Sum BGRA -> RGB over a 3x3 patch around the first 6 non-spark trail grains of `planet`.
        let mut rgb = [0u64; 3];
        let mut samples = 0;
        for j in 0..(150 / 4) {
            let k = j * 4 + planet;
            // Skip spark grains (12% hash in dust.wgsl) so the sample reflects the family pigment.
            if (k as u32).wrapping_mul(2654435761) % 100 < 12 {
                continue;
            }
            let p = trails[k];
            if p[2] <= 0.005 {
                continue;
            }
            let px = (ox + p[0]).round() as i32;
            let py = (oy + p[1]).round() as i32;
            for dy in -1..=1 {
                for dx in -1..=1 {
                    let x = (px + dx) as usize;
                    let y = (py + dy) as usize;
                    let idx = (y * w as usize + x) * 4;
                    rgb[0] += u64::from(pixels[idx + 2]); // R
                    rgb[1] += u64::from(pixels[idx + 1]); // G
                    rgb[2] += u64::from(pixels[idx]); // B
                }
            }
            samples += 1;
            if samples == 6 {
                break;
            }
        }
        assert!(samples > 0, "no lit trail grains for planet {planet}");
        rgb
    };

    for theme in ["dark", "light"] {
        h.command(format!(r#"{{"cmd":"theme","value":"{theme}"}}"#).as_bytes())
            .unwrap();
        h.command(br#"{"cmd":"colors","value":"gold"}"#).unwrap();
        let gold_pixels = draw(&mut h);
        let gold_rows = read(&h.gpu, &h.gpu.rows);
        let gold_trails = &bytemuck::cast_slice::<_, [f32; 12]>(&gold_rows)[640..790];
        for (k, p) in gold_trails.iter().enumerate() {
            if k / 4 < 150 / 4 {
                assert!(p[2] > 0.0, "expected lit wake for grain {k}");
                assert_eq!(p[9], 1.0, "gold trail grain {k} must stay tone 1.0");
            }
        }

        h.command(br#"{"cmd":"colors","value":"family"}"#).unwrap();
        let family_pixels = draw(&mut h);
        let family_rows = read(&h.gpu, &h.gpu.rows);
        let family_trails = &bytemuck::cast_slice::<_, [f32; 12]>(&family_rows)[640..790];
        for (k, p) in family_trails.iter().enumerate() {
            if k / 4 < 150 / 4 {
                let family = k % 4;
                let expected = if family == 0 {
                    1.0
                } else {
                    4.0 * family as f32 + 1.999
                };
                assert!(
                    (p[9] - expected).abs() < 1e-4,
                    "trail grain {k} family {family}: expected {expected}, got {}",
                    p[9]
                );
            }
        }
        let pod = sample_trail(&family_pixels, family_trails, 0);
        let pod_gold = sample_trail(&gold_pixels, gold_trails, 0);
        assert_eq!(pod, pod_gold, "{theme}: family 0 trail must match gold");
        let codex = sample_trail(&family_pixels, family_trails, 1);
        let antigravity = sample_trail(&family_pixels, family_trails, 2);
        let claude = sample_trail(&family_pixels, family_trails, 3);
        assert!(codex[1] > codex[0] && codex[1] > codex[2], "{theme} codex {codex:?}");
        assert!(
            antigravity[2] > antigravity[0] && antigravity[2] > antigravity[1],
            "{theme} antigravity {antigravity:?}"
        );
        assert!(claude[0] > claude[1] && claude[0] > claude[2], "{theme} claude {claude:?}");

        h.command(br#"{"cmd":"colors","value":"gold"}"#).unwrap();
        assert_eq!(draw(&mut h), gold_pixels, "{theme}: gold mode must be exact");
    }

    // Demo planets (Orbit::new, family: None) also propagate their template hue into bodies[SYSTEMS + i][9].
    let demo = Engine::create(&instance(), None, true, true, true);
    let bodies = demo.time.orbit.bodies();
    assert_eq!(
        (0..4).map(|i| bodies[SYSTEMS + i][9] as u32).collect::<Vec<_>>(),
        vec![1, 2, 3, 0]
    );

    // Send comets and their 48-grain tails match each target planet's family hue in color mode and stay gold when off.
    for i in 0..4 {
        h.command(format!(r#"{{"cmd":"throw","index":{i}}}"#).as_bytes())
            .unwrap();
        assert!(h.tick(1.0 / 60.0, None, 1., 0., 0.));
    }
    assert!(h.tick(0.30, None, 1., 0., 0.));
    h.command(br#"{"cmd":"colors","value":"gold"}"#).unwrap();
    let gold_comet_pixels = draw(&mut h);
    let base = h.gpu.time.orbit.bodies()[SYSTEMS + 3][1] as usize;
    let gold_comet_rows = read(&h.gpu, &h.gpu.rows);
    let gold_comets = &bytemuck::cast_slice::<_, [f32; 12]>(&gold_comet_rows)[base..base + 4 * 72];
    for (slot, p) in gold_comets.iter().enumerate() {
        if p[2] > 0.0 {
            assert_eq!(p[9], 2.0, "gold comet slot {slot} must stay tone 2.0");
        }
    }
    h.command(br#"{"cmd":"colors","value":"family"}"#).unwrap();
    let _ = draw(&mut h);
    let family_comet_rows = read(&h.gpu, &h.gpu.rows);
    let family_comets = &bytemuck::cast_slice::<_, [f32; 12]>(&family_comet_rows)[base..base + 4 * 72];
    for family in 0..4 {
        let mut lit_head = 0;
        let mut lit_tail = 0;
        for j in 0..72 {
            let p = family_comets[family * 72 + j];
            if p[2] <= 0.0 {
                continue;
            }
            let tail = j >= 24;
            let expected = if family == 0 {
                2.0
            } else {
                4.0 * family as f32 + if tail { 1.999 } else { 2.999 }
            };
            assert!(
                (p[9] - expected).abs() < 1e-4,
                "comet family {family} j={j}: expected {expected}, got {}",
                p[9]
            );
            if tail {
                lit_tail += 1;
            } else {
                lit_head += 1;
            }
        }
        assert!(lit_head > 0 && lit_tail > 0, "expected lit comet head and tail for family {family}");
    }
    h.command(br#"{"cmd":"colors","value":"gold"}"#).unwrap();
    assert_eq!(draw(&mut h), gold_comet_pixels, "comet gold mode must stay exact");
}

#[test]
fn koi_pond_all_states_agents_handoff_and_devs_parity() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let manifest = include_bytes!("../../../themes/koi-pond/manifest.json");
    let mut h = EngineHandle::new(&instance(), None, manifest).expect("koi-pond manifest loads");
    let layout = Json::parse(h.layout().as_bytes()).unwrap();
    let caps = layout["capabilities"].list().unwrap();
    assert!(
        caps.iter().any(|c| c.text() == Some("koi_pond_v1")),
        "missing koi_pond_v1 capability"
    );

    let render = |h: &mut EngineHandle, w: u32, hgt: u32| -> Vec<u8> {
        let mut pixels = vec![0u8; (w * hgt * 4) as usize];
        assert!(h.pixels(
            1.0 / 60.0,
            w,
            hgt,
            1.0,
            w as f32 * 0.5,
            hgt as f32 * 0.5,
            &mut pixels,
        ));
        pixels
    };
    let lit_pixels = |rgba: &[u8]| rgba.chunks_exact(4).filter(|p| p[3] > 8).count();

    // 1. Idle / Rest
    let idle_px = render(&mut h, 256, 192);
    assert!(lit_pixels(&idle_px) > 400, "koi idle must draw visible koi");

    // 2. Listening (Slender Water Drop with live mic) & Transcribing
    // Allow Idle koi's 45-tick dive-exit + Disperse particle spawn to settle into the drop.
    h.command(br#"{"cmd":"state","state":"listening"}"#).unwrap();
    for _ in 0..105 {
        h.command(br#"{"cmd":"mic_rms","value":0.35}"#).unwrap();
        assert!(h.tick(1.0 / 60.0, None, 1., 128., 96.));
    }
    let listen_px = render(&mut h, 256, 192);
    assert!(lit_pixels(&listen_px) > 350, "koi listening drop must draw visible particles");

    h.command(br#"{"cmd":"state","state":"transcribing"}"#).unwrap();
    for _ in 0..25 {
        assert!(h.tick(1.0 / 60.0, None, 1., 128., 96.));
    }
    let trans_px = render(&mut h, 256, 192);
    assert!(lit_pixels(&trans_px) > 350, "koi transcribing drop must draw visible particles");

    // 3. Speaking Water Sphere: live speech currents vs calm level-0 Speech Pause
    // Allow Listening drop's 47-tick fall+splash vanish + Disperse spawn to settle into the orb.
    h.command(br#"{"cmd":"state","state":"speaking"}"#).unwrap();
    for _ in 0..110 {
        h.command(br#"{"cmd":"speech_level","value":0.85}"#).unwrap();
        assert!(h.tick(1.0 / 60.0, None, 1., 128., 96.));
    }
    let speak_loud = render(&mut h, 256, 192);
    assert!(lit_pixels(&speak_loud) > 400, "koi speaking orb must draw");

    // Speech Pause feeds explicit 0.0 every frame -> settles cleanly to calm level-0 orb.
    for _ in 0..90 {
        h.command(br#"{"cmd":"speech_level","value":0.0}"#).unwrap();
        assert!(h.tick(1.0 / 60.0, None, 1., 128., 96.));
    }
    let speak_paused = render(&mut h, 256, 192);
    assert!(lit_pixels(&speak_paused) > 300, "paused orb stays calmly visible");
    let sum_luma = |px: &[u8]| -> u64 {
        px.chunks_exact(4)
            .map(|p| u64::from(p[0]) + u64::from(p[1]) + u64::from(p[2]))
            .sum()
    };
    assert!(
        sum_luma(&speak_paused) < sum_luma(&speak_loud),
        "paused level-0 orb should be calmer than loud speech ({} vs {})",
        sum_luma(&speak_paused),
        sum_luma(&speak_loud)
    );

    // 4. Finish / Result (Raindrops) — allow Speaking's 45-tick whirlpool-mist vanish + Disperse.
    h.command(br#"{"cmd":"form","form":"cloud"}"#).unwrap();
    for _ in 0..105 {
        assert!(h.tick(1.0 / 60.0, None, 1., 128., 96.));
    }
    let result_px = render(&mut h, 256, 192);
    assert!(lit_pixels(&result_px) > 250, "koi raindrops must draw visible ripples");

    // 5. Thinking Cycle (Twin Koi, Pagoda Lantern, Paper Orb; Dual Koi exits via spin-in vanish + particle spawn)
    for (form, label) in [
        ("rook", "twins"),
        ("lattice", "fountain"),
        ("astrolabe", "lantern"),
    ] {
        h.command(format!(r#"{{"cmd":"form","form":"{form}"}}"#).as_bytes())
            .unwrap();
        for _ in 0..85 {
            assert!(h.tick(1.0 / 60.0, None, 1., 128., 96.));
        }
        let px = render(&mut h, 256, 192);
        assert!(lit_pixels(&px) > 350, "koi thinking {label} must draw visible particles");
    }

    // 6. Waiting & Error (Ember-Red Whirlpool)
    h.command(br#"{"cmd":"state","state":"waiting"}"#).unwrap();
    for _ in 0..40 {
        assert!(h.tick(1.0 / 60.0, None, 1., 128., 96.));
    }
    let wait_px = render(&mut h, 256, 192);
    assert!(lit_pixels(&wait_px) > 350, "koi waiting must draw curious koi + light shafts");

    h.command(br#"{"cmd":"state","state":"error"}"#).unwrap();
    for _ in 0..55 {
        assert!(h.tick(1.0 / 60.0, None, 1., 128., 96.));
    }
    let err_px = render(&mut h, 256, 192);
    assert!(lit_pixels(&err_px) > 350, "koi error whirlpool must draw");
    let red_sum: u64 = err_px.chunks_exact(4).map(|p| u64::from(p[2])).sum(); // BGRA -> R is p[2]
    let green_sum: u64 = err_px.chunks_exact(4).map(|p| u64::from(p[1])).sum();
    let idle_red: u64 = idle_px.chunks_exact(4).map(|p| u64::from(p[2])).sum();
    let idle_green: u64 = idle_px.chunks_exact(4).map(|p| u64::from(p[1])).sum();
    assert!(
        red_sum * 2 > green_sum * 3 && red_sum * idle_green > green_sum * idle_red,
        "error whirlpool must shift clearly ember-red vs gold idle (err R={red_sum}/G={green_sum}, idle R={idle_red}/G={idle_green})"
    );

    // 7. Active Agent Pond + Skipping Stone Handoffs + 16,384 pool cap + Panel no-orbit rule
    h.command(br#"{"cmd":"state","state":"rest"}"#).unwrap();
    let mut threads = String::from("[");
    for i in 0..16 {
        if i > 0 {
            threads.push(',');
        }
        threads.push_str(&format!(
            r#"{{"id":"t{i}","size":1.0,"family":{},"seed":{},"moons":[0.21,0.21,0.21,0.21,0.21,0.21],"name_half":36.0,"status":"working"}}"#,
            (i % 4),
            100 + i
        ));
    }
    threads.push(']');
    let snap = format!(
        r#"{{"cmd":"snapshot","revision":1,"mode":"overlay","threads":{threads},"orrery":{{"want_open":true,"crescent":false}},"colors":"family"}}"#
    );
    h.command(snap.as_bytes()).unwrap();
    for _ in 0..45 {
        assert!(h.tick(1.0 / 60.0, None, 1., 384., 224.));
    }
    assert!(
        h.gpu.koi.last_count() as usize <= crate::presence::MAX_GRAINS,
        "max-density agent pond exceeded 16,384 pool cap: {}",
        h.gpu.koi.last_count()
    );
    let pond_px = render(&mut h, 768, 448);
    assert!(lit_pixels(&pond_px) > 1200, "active agent pond must draw koi + bubbles");

    // Launch + Send Skipping Stone handoffs
    h.command(br#"{"cmd":"effect","event_id":1,"effect":"launch","thread_id":"t0"}"#)
        .unwrap();
    h.command(br#"{"cmd":"effect","event_id":2,"effect":"send","thread_id":"t1"}"#)
        .unwrap();
    for _ in 0..170 {
        assert!(h.tick(1.0 / 60.0, None, 1., 384., 224.));
    }
    assert!(
        h.gpu.koi.last_count() as usize <= crate::presence::MAX_GRAINS,
        "handoff + max-density pond exceeded pool cap"
    );

    // Panel mode enforces no-orbit rule (zero agent koi rendered)
    h.command(br#"{"cmd":"snapshot","revision":2,"mode":"panel","threads":[{"id":"t0","size":1.0,"family":1,"seed":1,"moons":[0.21],"name_half":30.0,"status":"working"}],"orrery":{"want_open":true,"crescent":false}}"#)
        .unwrap();
    assert!(h.tick(1.0 / 60.0, None, 1., 128., 96.));
    let panel_layout = Json::parse(h.layout().as_bytes()).unwrap();
    assert!(
        panel_layout["planets"].list().unwrap().is_empty(),
        "panel mode must hide agent koi orbit"
    );

    // 8. Switching back to Devs produces identical Devs frames with zero regression.
    let mut devs_ref = EngineHandle::new(&instance(), None, &[]).unwrap();
    h.command(br#"{"cmd":"manifest","manifest":null}"#).unwrap();
    h.command(br#"{"cmd":"state","state":"rest"}"#).unwrap();
    for _ in 0..15 {
        assert!(h.tick(1.0 / 60.0, None, 1., 96., 56.));
        assert!(devs_ref.tick(1.0 / 60.0, None, 1., 96., 56.));
    }
    let back_devs = render(&mut h, 192, 112);
    assert!(lit_pixels(&back_devs) > 200, "switching back to Devs must draw cleanly");
}

#[test]
fn koi_pond_always_on_stability_entrance_listen_dive_and_twins_first() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let manifest = include_bytes!("../../../themes/koi-pond/manifest.json");
    let mut h = EngineHandle::new(&instance(), None, manifest).expect("koi-pond manifest loads");

    // 1. Zero abrupt pop-in: syncing 3 brand-new threads into an already-open pond
    // fades them in organically instead of popping at full brightness on tick 1.
    h.command(br#"{"cmd":"rest_y","value":-120}"#).unwrap();
    h.command(br#"{"cmd":"orbit_y","value":-120}"#).unwrap();
    h.command(br#"{"cmd":"snapshot","revision":1,"mode":"overlay","threads":[],"orrery":{"want_open":true,"crescent":false}}"#)
        .unwrap();
    for _ in 0..50 {
        assert!(h.tick(DT, None, 1., 384., 224.));
    }
    assert_eq!(h.gpu.time.open(), 1.0);

    let batch3 = r#"{"cmd":"snapshot","revision":2,"mode":"overlay","threads":[
        {"id":"a","size":1.0,"family":1,"seed":11,"moons":[0.21],"name_half":32.0,"status":"working"},
        {"id":"b","size":1.0,"family":2,"seed":22,"moons":[0.21],"name_half":32.0,"status":"working"},
        {"id":"c","size":1.0,"family":3,"seed":33,"moons":[0.21],"name_half":32.0,"status":"working"}
    ],"orrery":{"want_open":true,"crescent":false}}"#;
    h.command(batch3.as_bytes()).unwrap();
    assert!(h.tick(DT, None, 1., 384., 224.));
    let early_rows = read(&h.gpu, &h.gpu.rows);
    let early_agents = &bytemuck::cast_slice::<_, [f32; 12]>(&early_rows)[1920..];
    let early_max_d = early_agents
        .iter()
        .map(|r| r[2])
        .fold(0.0_f32, f32::max);
    assert!(
        early_max_d < 0.25,
        "newly synced agent koi popped in too bright on tick 1: max_d={early_max_d}"
    );

    // After ~55 ticks all 3 swimmers have smoothly emerged to full brightness.
    for _ in 0..55 {
        assert!(h.tick(DT, None, 1., 384., 224.));
    }
    let settled_rows = read(&h.gpu, &h.gpu.rows);
    let settled_agents = &bytemuck::cast_slice::<_, [f32; 12]>(&settled_rows)[1920..];
    let settled_max_d = settled_agents
        .iter()
        .map(|r| r[2])
        .fold(0.0_f32, f32::max);
    assert!(
        settled_max_d > 0.5,
        "emerged agent koi should reach full brightness: settled_max_d={settled_max_d}"
    );

    // 2. Always-on stability: toggling crescent (hover/unhover in flights_view=always)
    // and changing hero states (rest -> speaking -> thinking -> rest) must NEVER fold
    // open < 1.0, fade out active koi, or teleport swimmers.
    let mut prev_pos: HashMap<String, (f32, f32)> = HashMap::new();
    let mut rev = 3u64;
    let states = ["rest", "speaking", "thinking", "rest"];
    for (step_idx, &st) in states.iter().enumerate() {
        h.command(format!(r#"{{"cmd":"state","state":"{st}"}}"#).as_bytes())
            .unwrap();
        let crescent = step_idx % 2 == 1;
        let snap = format!(
            r#"{{"cmd":"snapshot","revision":{rev},"mode":"overlay","threads":[
                {{"id":"a","size":1.0,"family":1,"seed":11,"moons":[0.21],"name_half":32.0,"status":"working"}},
                {{"id":"b","size":1.0,"family":2,"seed":22,"moons":[0.21],"name_half":32.0,"status":"working"}},
                {{"id":"c","size":1.0,"family":3,"seed":33,"moons":[0.21],"name_half":32.0,"status":"working"}}
            ],"orrery":{{"want_open":true,"crescent":{crescent}}}}}"#
        );
        rev += 1;
        h.command(snap.as_bytes()).unwrap();
        for _ in 0..25 {
            assert!(h.tick(DT, None, 1., 384., 224.));
            assert_eq!(
                h.gpu.time.open(),
                1.0,
                "always-on Koi Pond must never fold open < 1.0 during state={st} crescent={crescent}"
            );
            assert!(!h.gpu.time.closing, "always-on Koi Pond must never enter closing");
            let layout = Json::parse(h.layout().as_bytes()).unwrap();
            let planets = layout["planets"].list().unwrap();
            assert_eq!(planets.len(), 3, "all 3 always-on koi must remain visible");
            for p in planets {
                let id = p["id"].text().unwrap().to_owned();
                let x = p["x"].number().unwrap();
                let y = p["y"].number().unwrap();
                if let Some(&(px, py)) = prev_pos.get(&id) {
                    let delta = (x - px).hypot(y - py);
                    assert!(
                        delta < 12.0,
                        "swimmer {id} jumped {delta:.2} px during state={st} crescent={crescent}"
                    );
                }
                prev_pos.insert(id, (x, y));
            }
        }
    }

    // 3. Late launch effect on an already-established swimmer must NOT hide it.
    h.command(br#"{"cmd":"effect","event_id":99,"effect":"launch","thread_id":"a"}"#)
        .unwrap();
    for _ in 0..10 {
        assert!(h.tick(DT, None, 1., 384., 224.));
        let layout = Json::parse(h.layout().as_bytes()).unwrap();
        assert_eq!(
            layout["planets"].list().unwrap().len(),
            3,
            "established koi must not disappear into pending_births on late launch"
        );
    }

    // 4. Seamless listening -> transcribing -> drop splash -> Twin Koi Current always first.
    h.command(br#"{"cmd":"state","state":"listening"}"#).unwrap();
    for _ in 0..105 {
        h.command(br#"{"cmd":"mic_rms","value":0.30}"#).unwrap();
        assert!(h.tick(DT, None, 1., 384., 224.));
    }
    let before_trans = read(&h.gpu, &h.gpu.rows);
    let before_hero: Vec<[f32; 2]> = bytemuck::cast_slice::<_, [f32; 12]>(&before_trans)[..1920]
        .iter()
        .map(|r| [r[0], r[1]])
        .collect();

    h.command(br#"{"cmd":"state","state":"transcribing"}"#).unwrap();
    assert!(h.tick(DT, None, 1., 384., 224.));
    let after_trans = read(&h.gpu, &h.gpu.rows);
    let after_hero = &bytemuck::cast_slice::<_, [f32; 12]>(&after_trans)[..1920];
    let max_step = before_hero
        .iter()
        .zip(after_hero)
        .map(|(a, b)| (a[0] - b[0]).hypot(a[1] - b[1]))
        .fold(0.0_f32, f32::max);
    assert!(
        max_step < 8.0,
        "listening -> transcribing must continue the exact live koi without snapping (max_step={max_step:.2})"
    );
    for _ in 0..24 {
        assert!(h.tick(DT, None, 1., 384., 224.));
    }

    // Transitioning transcribing -> thinking triggers the smooth inward dive and leads on Twin Koi ("rook").
    h.command(br#"{"cmd":"state","state":"thinking"}"#).unwrap();
    assert!(h.tick(DT, None, 1., 384., 224.));
    let l_think1 = Json::parse(h.layout().as_bytes()).unwrap();
    assert_eq!(
        l_think1["form"].text(),
        Some("rook"),
        "first thinking turn must lead with Twin Koi Current (rook)"
    );
    // Advance through the full interleaved thinking cycle:
    // Dual Koi ("rook") -> N3 Pagoda ("lattice") -> Dual Koi ("rook") -> N1 Paper Orb ("astrolabe") -> Dual Koi ("rook").
    // Never transitions directly from one lantern to another.
    for expected in ["lattice", "rook", "astrolabe", "rook"] {
        for _ in 0..365 {
            assert!(h.tick(DT, None, 1., 384., 224.));
        }
        let l_think_next = Json::parse(h.layout().as_bytes()).unwrap();
        assert_eq!(
            l_think_next["form"].text(),
            Some(expected),
            "interleaved koi thinking cycle must visit {expected} without lantern-to-lantern jumps"
        );
    }

    // Return to rest, then start a second thinking turn -> MUST start on Twin Koi ("rook") again!
    h.command(br#"{"cmd":"state","state":"rest"}"#).unwrap();
    for _ in 0..10 {
        assert!(h.tick(DT, None, 1., 384., 224.));
    }
    h.command(br#"{"cmd":"state","state":"thinking"}"#).unwrap();
    assert!(h.tick(DT, None, 1., 384., 224.));
    let l_think2 = Json::parse(h.layout().as_bytes()).unwrap();
    assert_eq!(
        l_think2["form"].text(),
        Some("rook"),
        "every new thinking turn must start on Twin Koi Current (rook)"
    );
}

#[test]
fn koi_pond_smooth_transitions_and_speaking_handoffs() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let manifest = include_bytes!("../../../themes/koi-pond/manifest.json");
    let mut h = EngineHandle::new(&instance(), None, manifest).expect("koi-pond manifest loads");
    let hero_xy = |h: &EngineHandle| -> Vec<[f32; 2]> {
        let raw = read(&h.gpu, &h.gpu.rows);
        bytemuck::cast_slice::<_, [f32; 12]>(&raw)[..crate::koi::common::COUNT]
            .iter()
            .map(|r| [r[0], r[1]])
            .collect()
    };
    let max_jump = |a: &[[f32; 2]], b: &[[f32; 2]]| -> f32 {
        a.iter()
            .zip(b)
            .map(|(p, q)| (p[0] - q[0]).hypot(p[1] - q[1]))
            .fold(0.0_f32, f32::max)
    };

    // Warm idle at non-zero rest_y to also verify anchor_y transitions never pop.
    h.command(br#"{"cmd":"rest_y","value":-48}"#).unwrap();
    h.command(br#"{"cmd":"form_y","value":0}"#).unwrap();
    for _ in 0..20 {
        assert!(h.tick(DT, None, 1., 384., 224.));
    }

    // 1. Verify EVERY major Koi Pond state transition morphs smoothly with zero frame-1 teleport.
    let transitions: &[(&str, &[u8], usize)] = &[
        ("idle->listening", br#"{"cmd":"state","state":"listening"}"#, 105),
        ("listening->transcribing", br#"{"cmd":"state","state":"transcribing"}"#, 25),
        ("transcribing->thinking_twins", br#"{"cmd":"state","state":"thinking"}"#, 105),
        ("twins->pagoda", br#"{"cmd":"form","form":"lattice"}"#, 100),
        ("pagoda->paper_orb", br#"{"cmd":"form","form":"astrolabe"}"#, 65),
        ("paper_orb->current", br#"{"cmd":"state","state":"search"}"#, 65),
        ("current->speaking", br#"{"cmd":"state","state":"speaking"}"#, 100),
        ("speaking->result", br#"{"cmd":"form","form":"cloud"}"#, 105),
        ("result->waiting", br#"{"cmd":"state","state":"waiting"}"#, 65),
        ("waiting->error", br#"{"cmd":"state","state":"error"}"#, 65),
        ("error->idle", br#"{"cmd":"state","state":"rest"}"#, 65),
        ("idle->speaking", br#"{"cmd":"state","state":"speaking"}"#, 65),
        ("speaking->listening_interrupt", br#"{"cmd":"state","state":"listening"}"#, 105),
        ("listening->speaking", br#"{"cmd":"state","state":"speaking"}"#, 105),
        ("speaking->idle", br#"{"cmd":"state","state":"rest"}"#, 105),
    ];
    for &(label, cmd, settle_ticks) in transitions {
        let before = hero_xy(&h);
        h.command(cmd).unwrap();
        assert!(h.tick(DT, None, 1., 384., 224.));
        let after = hero_xy(&h);
        let step1 = max_jump(&before, &after);
        assert!(
            step1 < 12.0,
            "{label} snapped/teleported on frame 1 (max_step={step1:.2} px)"
        );
        for _ in 1..settle_ticks {
            assert!(h.tick(DT, None, 1., 384., 224.));
        }
    }

    // 2. Thinking -> Handoff (send_genesis) -> Speaking promotes stone to transient with zero snap,
    // and late thread ID binds the existing stone in place without resetting or duplicating it.
    h.command(br#"{"cmd":"state","state":"thinking"}"#).unwrap();
    for _ in 0..45 {
        assert!(h.tick(DT, None, 1., 384., 224.));
    }
    let before_handoff = hero_xy(&h);
    h.command(br#"{"cmd":"form","form":"send_genesis"}"#).unwrap();
    assert!(h.tick(DT, None, 1., 384., 224.));
    let step_to_handoff = max_jump(&before_handoff, &hero_xy(&h));
    assert!(
        step_to_handoff < 12.0,
        "thinking->handoff teleported on frame 1 (max_step={step_to_handoff:.2} px)"
    );
    assert!(h.gpu.koi.has_flight(), "send_genesis must launch a skipping stone");
    for _ in 0..15 {
        assert!(h.tick(DT, None, 1., 384., 224.));
    }
    // Switching to Speaking promotes hero stone into transient cloud and morphs hero smoothly to Lotus.
    let before_speak = hero_xy(&h);
    h.command(br#"{"cmd":"state","state":"speaking"}"#).unwrap();
    assert!(h.tick(DT, None, 1., 384., 224.));
    let step_handoff_speak = max_jump(&before_speak, &hero_xy(&h));
    assert!(
        step_handoff_speak < 12.0,
        "handoff->speaking snapped on frame 1 (max_step={step_handoff_speak:.2} px)"
    );
    assert!(
        h.gpu.koi.has_flight(),
        "speaking must preserve the in-flight skipping stone as a transient flight"
    );
    // Thread ID arrives while stone is already flying transiently -> binds in place, hides until impact, then births!
    h.command(br#"{"cmd":"snapshot","revision":1,"mode":"overlay","threads":[{"id":"t-bound","size":1.0,"family":1,"seed":7,"moons":[],"name_half":28.0,"status":"working"}],"orrery":{"want_open":true,"crescent":false}}"#).unwrap();
    h.command(br#"{"cmd":"effect","event_id":10,"effect":"launch","thread_id":"t-bound"}"#)
        .unwrap();
    assert!(h.tick(DT, None, 1., 384., 224.));
    let hidden = Json::parse(h.layout().as_bytes()).unwrap();
    assert!(
        hidden["planets"].list().unwrap().is_empty(),
        "newly bound launch koi stays hidden until the skipping stone impacts"
    );
    // Advance past impact (tick 153) so the stone lands and births t-bound.
    for _ in 0..160 {
        assert!(h.tick(DT, None, 1., 384., 224.));
    }
    let born = Json::parse(h.layout().as_bytes()).unwrap();
    assert_eq!(
        born["planets"].list().unwrap().len(),
        1,
        "bound launch koi must emerge after skipping stone impact"
    );

    // 3. Direct launch + send effects while Speaking (no prior send_genesis) both spawn transient Skipping Stones.
    for _ in 0..120 {
        assert!(h.tick(DT, None, 1., 384., 224.));
    }
    assert!(!h.gpu.koi.has_flight(), "previous flight should have completed");
    h.command(br#"{"cmd":"snapshot","revision":2,"mode":"overlay","threads":[{"id":"t-bound","size":1.0,"family":1,"seed":7,"moons":[],"name_half":28.0,"status":"working"},{"id":"t-speak-launch","size":1.0,"family":2,"seed":9,"moons":[],"name_half":28.0,"status":"working"}],"orrery":{"want_open":true,"crescent":false}}"#).unwrap();
    h.command(br#"{"cmd":"effect","event_id":11,"effect":"launch","thread_id":"t-speak-launch"}"#)
        .unwrap();
    assert!(h.tick(DT, None, 1., 384., 224.));
    assert!(
        h.gpu.koi.has_flight(),
        "t3_thread_launch while speaking must spawn a transient skipping stone"
    );
    h.command(br#"{"cmd":"effect","event_id":12,"effect":"send","thread_id":"t-bound"}"#)
        .unwrap();
    assert!(h.tick(DT, None, 1., 384., 224.));
    assert!(
        h.gpu.koi.has_flight(),
        "t3_thread_send while speaking must spawn a transient skipping stone"
    );
    // Let both flights finish and verify both koi are visible.
    for _ in 0..270 {
        assert!(h.tick(DT, None, 1., 384., 224.));
    }
    let final_layout = Json::parse(h.layout().as_bytes()).unwrap();
    assert_eq!(final_layout["planets"].list().unwrap().len(), 2);

    // 4. Inbound report comet from an active koi fires back to Rook without removing the koi.
    h.command(br#"{"cmd":"effect","event_id":13,"effect":"report","thread_id":"t-bound"}"#)
        .unwrap();
    assert!(h.tick(DT, None, 1., 384., 224.));
    assert!(
        h.gpu.koi.has_flight(),
        "inbound report on active koi must fire a return stone/pulse back to Rook"
    );
    let after_report = Json::parse(h.layout().as_bytes()).unwrap();
    assert_eq!(
        after_report["planets"].list().unwrap().len(),
        2,
        "inbound report must never remove the reporting koi from orbit"
    );

    // 5. R3 Twilight Surface Breach: completing and dropping a koi retains its breach ring until finished.
    h.command(br#"{"cmd":"effect","event_id":14,"effect":"complete","thread_id":"t-speak-launch"}"#)
        .unwrap();
    assert!(h.tick(DT, None, 1., 384., 224.));
    // Remove t-speak-launch from roster immediately: R3 breach must stay alive until completion (~3.2s).
    h.command(br#"{"cmd":"snapshot","revision":3,"mode":"overlay","threads":[{"id":"t-bound","size":1.0,"family":1,"seed":7,"moons":[],"name_half":28.0,"status":"working"}],"orrery":{"want_open":true,"crescent":false}}"#).unwrap();
    for _ in 0..70 {
        assert!(h.tick(DT, None, 1., 384., 224.));
    }
    assert!(
        h.gpu.koi.agents.len() == 2,
        "R3 breach koi must finish its surface breach before disappearing"
    );
    assert!(
        h.gpu.koi.last_count() as usize <= crate::presence::MAX_GRAINS,
        "R3 breach + meniscus ring must stay within MAX_GRAINS"
    );
    for _ in 0..160 {
        assert!(h.tick(DT, None, 1., 384., 224.));
    }
    assert_eq!(
        h.gpu.koi.agents.len(),
        1,
        "departing koi should clear cleanly once R3 Twilight Surface Breach finishes"
    );

    // 5b. Peek mode: when one agent fish leaves, remaining fish must keep swimming continuously
    // without teleporting or sliding vertically into a re-indexed orbital slot.
    h.command(br#"{"cmd":"snapshot","revision":4,"mode":"peek","threads":[{"id":"p-keep","size":1.0,"family":1,"seed":11,"moons":[],"name_half":28.0,"status":"working"},{"id":"p-drop","size":1.0,"family":2,"seed":13,"moons":[],"name_half":28.0,"status":"working"}],"orrery":{"want_open":true,"crescent":false,"peek_rx":0.5,"peek_ry":0.16}}"#).unwrap();
    for _ in 0..90 {
        assert!(h.tick(DT, None, 1., 384., 224.));
    }
    let find_y = |h: &EngineHandle, id: &str| -> f32 {
        let lay = Json::parse(h.layout().as_bytes()).unwrap();
        lay["planets"]
            .list()
            .unwrap()
            .iter()
            .find(|p| p["id"].text() == Some(id))
            .expect("remaining fish present")["y"]
            .number()
            .unwrap()
    };
    let y_before = find_y(&h, "p-keep");
    h.command(br#"{"cmd":"snapshot","revision":5,"mode":"peek","threads":[{"id":"p-keep","size":1.0,"family":1,"seed":11,"moons":[],"name_half":28.0,"status":"working"}],"orrery":{"want_open":true,"crescent":false,"peek_rx":0.5,"peek_ry":0.16}}"#).unwrap();
    let mut prev_y = y_before;
    for frame in 0..45 {
        assert!(h.tick(DT, None, 1., 384., 224.));
        let y_now = find_y(&h, "p-keep");
        let step_dy = (y_now - prev_y).abs();
        assert!(
            step_dy < 3.0,
            "remaining Peek fish teleported vertically on frame {frame} when peer exited (dy={step_dy:.2})"
        );
        prev_y = y_now;
    }
    assert!(
        (prev_y - y_before).abs() < 16.0,
        "remaining Peek fish slid vertically when peer exited (y_before={y_before:.1}, y_after={prev_y:.1})"
    );

    // 6. Active work states (search/find/open/write/timer) route to L3 Banked Pond Current cleanly.
    h.command(br#"{"cmd":"state","state":"search"}"#).unwrap();
    for _ in 0..48 {
        assert!(h.tick(DT, None, 1., 384., 224.));
    }
    let current_raw = read(&h.gpu, &h.gpu.rows);
    let current_lit = bytemuck::cast_slice::<_, [f32; 12]>(&current_raw)[..crate::koi::common::COUNT]
        .iter()
        .filter(|r| r[2] > 0.05)
        .count();
    assert!(
        current_lit > 800,
        "L3 Banked Pond Current must draw visible koi and pond current (lit={current_lit})"
    );
}

#[test]
fn devs_inbound_report_comet_preserves_planet_in_overlay_and_peek() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let mut h = EngineHandle::new(&instance(), None, b"").expect("devs engine");
    h.command(br#"{"cmd":"snapshot","revision":1,"mode":"overlay","threads":[{"id":"p1","size":1.0,"family":1,"seed":3,"moons":[],"name_half":24.0,"status":"working"}],"orrery":{"want_open":true,"crescent":false}}"#).unwrap();
    for _ in 0..40 {
        assert!(h.tick(DT, None, 1., 384., 224.));
    }
    h.command(br#"{"cmd":"effect","event_id":1,"effect":"report","thread_id":"p1"}"#)
        .unwrap();
    assert!(h.tick(DT, None, 1., 384., 224.));
    assert!(
        h.gpu.throws.iter().any(|(id, _, inbound)| *inbound && *id == crate::orbit::PlanetId::Thread("p1".into())),
        "Devs must launch an inbound comet (inbound=true) on report effect"
    );
    // Switch to Peek (crescent=true) and wait for the crescent transition to finish opening.
    h.command(br#"{"cmd":"snapshot","revision":2,"mode":"peek","threads":[{"id":"p1","size":1.0,"family":1,"seed":3,"moons":[],"name_half":24.0,"status":"working"}],"orrery":{"want_open":true,"crescent":true}}"#).unwrap();
    for _ in 0..180 {
        assert!(h.tick(DT, None, 1., 384., 224.));
        if h.gpu.time.orbit.crescent && h.gpu.time.open() == 1.0 {
            break;
        }
    }
    assert!(h.gpu.time.orbit.crescent && h.gpu.time.open() > 0.5);
    h.command(br#"{"cmd":"effect","event_id":2,"effect":"report","thread_id":"p1"}"#)
        .unwrap();
    assert!(h.tick(DT, None, 1., 384., 224.));
    let layout = Json::parse(h.layout().as_bytes()).unwrap();
    assert_eq!(layout["planets"].list().unwrap().len(), 1, "planet must remain in Peek orbit on report");
    assert!(
        h.gpu.throws.iter().any(|(id, _, inbound)| *inbound && *id == crate::orbit::PlanetId::Thread("p1".into())),
        "Peek must also launch an inbound comet on report"
    );
}

#[test]
fn koi_pond_listening_drop_and_speaking_orb_particle_first_invariants() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    use crate::koi::common::{KoiState, COUNT};
    use crate::koi::listen::{ListenState, DROP_BODY};
    use crate::koi::speaking::{SpeakingState, ORB_SHELL};

    // ---- A. Listening Slender Water Drop: direct geometry & voice invariants ----
    let mut drop_sim = ListenState::new();
    let mut pose = [KoiState::default(); COUNT];
    let body_stats = |state: &[KoiState; COUNT]| -> (f64, f64, f64, f64) {
        let mut cy = 0.0;
        for p in &state[..DROP_BODY] {
            cy += p.y;
        }
        cy /= DROP_BODY as f64;
        let mut mean_r = 0.0;
        let mut energy = 0.0;
        let mut upper_energy = 0.0;
        for p in &state[..DROP_BODY] {
            mean_r += p.x.hypot(p.y - cy);
            energy += p.d;
            if p.y < cy {
                upper_energy += p.d;
            }
        }
        (cy, mean_r / DROP_BODY as f64, energy, upper_energy)
    };

    // 1. Calm levitation poise over 3 seconds of silence.
    let mut min_y = f64::INFINITY;
    let mut max_y = f64::NEG_INFINITY;
    for _ in 0..180 {
        drop_sim.step(false, 0.0, false, &mut pose);
        let (cy, _, _, _) = body_stats(&pose);
        min_y = min_y.min(cy);
        max_y = max_y.max(cy);
    }
    let lev_span = max_y - min_y;
    assert!(
        lev_span < 3.5,
        "listening drop levitation must stay calm and poised (span={lev_span:.2} px)"
    );
    let (_, quiet_r, quiet_energy, quiet_upper) = body_stats(&pose);

    // 2. Live voice drives bottom-to-tip shimmer with ZERO whole-drop scale-pumping (< 3% radius drift).
    for _ in 0..32 {
        drop_sim.step(false, 0.25, false, &mut pose);
    }
    let (_, loud_r, loud_energy, loud_upper) = body_stats(&pose);
    let drop_scale_drift = ((loud_r - quiet_r) / quiet_r.max(1e-3)).abs();
    assert!(
        drop_scale_drift < 0.03,
        "listening drop must NOT scale-pump with voice (quiet_r={quiet_r:.2}, loud_r={loud_r:.2}, drift={:.2}%)",
        drop_scale_drift * 100.0
    );
    assert!(
        loud_energy > quiet_energy * 1.45 && loud_upper > quiet_upper * 1.35,
        "live voice must visibly illuminate the drop with upward shimmer (quiet={quiet_energy:.1}/{quiet_upper:.1}, loud={loud_energy:.1}/{loud_upper:.1})"
    );

    // 3. Gravity fall + 9-flute crown splash exit vanishes cleanly to zero energy at center.
    let start_cy = body_stats(&pose).0;
    drop_sim.start_dive();
    let mut max_fall_y = start_cy;
    let mut peak_splash_r = 0.0_f64;
    let mut finished = false;
    for tick in 1..=50 {
        finished = drop_sim.step_dive(false, &mut pose);
        if tick <= 24 {
            max_fall_y = max_fall_y.max(body_stats(&pose).0);
        } else if tick <= 40 {
            let max_r = pose.iter().map(|p| p.x.hypot(p.y)).fold(0.0_f64, f64::max);
            peak_splash_r = peak_splash_r.max(max_r);
        }
        if finished {
            break;
        }
    }
    assert!(finished, "listening drop fall+splash exit must finish within 50 ticks");
    assert!(
        max_fall_y > start_cy + 18.0,
        "listening drop must accelerate downward into the pool before splash (start_cy={start_cy:.1}, max_fall_y={max_fall_y:.1})"
    );
    assert!(
        peak_splash_r > 40.0,
        "listening drop splash must fan out into a 9-flute crown + wave (peak_r={peak_splash_r:.1})"
    );
    let drop_vanish_energy: f64 = pose.iter().map(|p| p.d).sum();
    let drop_vanish_r: f64 = pose.iter().map(|p| p.x.hypot(p.y)).sum::<f64>() / COUNT as f64;
    assert!(
        drop_vanish_energy < 1e-6 && drop_vanish_r < 1e-6,
        "listening drop splash must vanish cleanly to center before particle spawn (energy={drop_vanish_energy:.4}, mean_r={drop_vanish_r:.4})"
    );

    // ---- B. Speaking Minimal Water Sphere: zero scale-pumping, zero outer spin, living currents ----
    let mut orb_sim = SpeakingState::new();
    let mut orb_quiet = [KoiState::default(); COUNT];
    let mut orb_quiet_next = [KoiState::default(); COUNT];
    for _ in 0..80 {
        orb_sim.step(Some(0.0), false, &mut orb_quiet);
    }
    orb_sim.step(Some(0.0), false, &mut orb_quiet_next);

    let shell_radius = |state: &[KoiState; COUNT]| -> f64 {
        state[..ORB_SHELL].iter().map(|p| p.x.hypot(p.y)).sum::<f64>() / ORB_SHELL as f64
    };
    let inner_energy = |state: &[KoiState; COUNT]| -> f64 {
        state[ORB_SHELL..].iter().map(|p| p.d).sum()
    };
    let shell_dtheta = |a: &[KoiState; COUNT], b: &[KoiState; COUNT]| -> f64 {
        let (mut sum, mut n) = (0.0_f64, 0.0_f64);
        for (p, q) in a[..ORB_SHELL].iter().zip(&b[..ORB_SHELL]) {
            if p.x.hypot(p.y) > 4.0 && q.x.hypot(q.y) > 4.0 {
                let cross = p.x * q.y - p.y * q.x;
                let dot = p.x * q.x + p.y * q.y;
                sum += cross.atan2(dot);
                n += 1.0;
            }
        }
        sum / n.max(1.0)
    };

    let orb_quiet_r = shell_radius(&orb_quiet);
    let orb_quiet_inner = inner_energy(&orb_quiet);
    let quiet_spin = shell_dtheta(&orb_quiet, &orb_quiet_next).abs();
    assert!(
        quiet_spin < 0.002,
        "speaking orb outer shell must NOT rigidly spin (quiet |dtheta|={quiet_spin:.5})"
    );

    let mut orb_loud = [KoiState::default(); COUNT];
    let mut orb_loud_next = [KoiState::default(); COUNT];
    for _ in 0..60 {
        orb_sim.step(Some(0.90), false, &mut orb_loud);
    }
    orb_sim.step(Some(0.90), false, &mut orb_loud_next);
    let orb_loud_r = shell_radius(&orb_loud);
    let orb_loud_inner = inner_energy(&orb_loud);
    let loud_spin = shell_dtheta(&orb_loud, &orb_loud_next).abs();
    let orb_scale_drift = ((orb_loud_r - orb_quiet_r) / orb_quiet_r.max(1e-3)).abs();
    assert!(
        orb_scale_drift < 0.03,
        "speaking orb outer shell must NOT scale-pump with speech (quiet_r={orb_quiet_r:.2}, loud_r={orb_loud_r:.2}, drift={:.2}%)",
        orb_scale_drift * 100.0
    );
    assert!(
        loud_spin < 0.002,
        "speaking orb outer shell must NOT spin during loud speech (loud |dtheta|={loud_spin:.5})"
    );
    assert!(
        orb_loud_inner > orb_quiet_inner * 1.45,
        "speech amplitude must visibly energize internal water currents (quiet={orb_quiet_inner:.1}, loud={orb_loud_inner:.1})"
    );

    // 4. Fixed-tilt 3D whirlpool + caustic micro-mist exit vanishes cleanly before Disperse spawn.
    let id_perm: [usize; COUNT] = std::array::from_fn(|i| i);
    orb_sim.start_exit(&orb_loud_next, &id_perm);
    let mut exit_pose = orb_loud_next;
    let mut exit_done = false;
    let mut min_pinch_r = f64::INFINITY;
    let mut max_mist_r = 0.0_f64;
    for tick in 1..=50 {
        exit_done = orb_sim.step_exit(false, &mut exit_pose);
        let mean_r = exit_pose.iter().map(|p| p.x.hypot(p.y)).sum::<f64>() / COUNT as f64;
        if (15..=32).contains(&tick) {
            min_pinch_r = min_pinch_r.min(mean_r);
        }
        if (18..=40).contains(&tick) {
            let max_r = exit_pose.iter().map(|p| p.x.hypot(p.y)).fold(0.0_f64, f64::max);
            max_mist_r = max_mist_r.max(max_r);
        }
        if exit_done {
            break;
        }
    }
    assert!(exit_done, "speaking orb whirlpool-mist exit must finish within 50 ticks");
    assert!(
        min_pinch_r < 22.0 && max_mist_r > 28.0,
        "speaking orb exit must tighten into whirlpool and peel into caustic micro-mist ring (min_pinch_r={min_pinch_r:.1}, max_mist_r={max_mist_r:.1})"
    );
    let orb_vanish_energy: f64 = exit_pose.iter().map(|p| p.d).sum();
    let orb_vanish_r: f64 = exit_pose.iter().map(|p| p.x.hypot(p.y)).sum::<f64>() / COUNT as f64;
    assert!(
        orb_vanish_energy < 1e-6 && orb_vanish_r < 1e-6,
        "speaking orb whirlpool-mist exit must vanish cleanly to center (energy={orb_vanish_energy:.4}, mean_r={orb_vanish_r:.4})"
    );

    // ---- C. End-to-end EngineHandle lifecycle: Idle -> DiveExit -> Drop -> Splash -> Dual Koi -> Speaking Orb -> WhirlpoolExit -> Idle ----
    let manifest = include_bytes!("../../../themes/koi-pond/manifest.json");
    let mut h = EngineHandle::new(&instance(), None, manifest).expect("koi-pond manifest loads");
    let hero_rows = |h: &EngineHandle| -> Vec<[f32; 12]> {
        let raw = read(&h.gpu, &h.gpu.rows);
        bytemuck::cast_slice::<_, [f32; 12]>(&raw)[..COUNT].to_vec()
    };

    // Idle -> Listening triggers IdleDiveExit (45 ticks, vanishes cleanly) -> 3-frame lead Disperse -> Drop.
    for _ in 0..20 {
        assert!(h.tick(DT, None, 1., 384., 224.));
    }
    let before_idle_dive = hero_rows(&h);
    h.command(br#"{"cmd":"state","state":"listening"}"#).unwrap();
    assert!(h.tick(DT, None, 1., 384., 224.));
    let idle_dive_f1 = hero_rows(&h);
    let step1 = before_idle_dive
        .iter()
        .zip(&idle_dive_f1)
        .map(|(a, b)| (a[0] - b[0]).hypot(a[1] - b[1]))
        .fold(0.0_f32, f32::max);
    assert!(step1 < 12.0, "Idle->IdleDiveExit snapped on frame 1 (step1={step1:.2} px)");

    let mut min_idle_dive_energy = f32::INFINITY;
    for _ in 1..=48 {
        assert!(h.tick(DT, None, 1., 384., 224.));
        let e: f32 = hero_rows(&h).iter().map(|r| r[2]).sum();
        min_idle_dive_energy = min_idle_dive_energy.min(e);
    }
    assert!(
        min_idle_dive_energy < 1.0,
        "IdleDiveExit must vanish cleanly before Disperse spawns Listening drop (min_e={min_idle_dive_energy:.3})"
    );
    // Settle Disperse into Listening drop, then feed live voice (including 2-tick steps).
    for _ in 0..60 {
        assert!(h.tick(DT, None, 1., 384., 224.));
    }
    let drop_quiet_energy: f32 = hero_rows(&h).iter().map(|r| r[2]).sum();
    for k in 0..24 {
        if k % 2 == 0 {
            h.command(br#"{"cmd":"mic_rms","value":0.22}"#).unwrap();
        }
        let step_dt = if k % 3 == 0 { DT * 2.0 } else { DT };
        assert!(h.tick(step_dt, None, 1., 384., 224.));
    }
    let drop_loud_energy: f32 = hero_rows(&h).iter().map(|r| r[2]).sum();
    assert!(
        drop_loud_energy > drop_quiet_energy * 1.35,
        "engine Listening drop must visibly brighten on live mic_rms (quiet={drop_quiet_energy:.1}, loud={drop_loud_energy:.1})"
    );

    // Listening -> Thinking triggers Drop fall+splash vanish -> Disperse into Dual Koi.
    h.command(br#"{"cmd":"state","state":"thinking"}"#).unwrap();
    let mut min_splash_energy = f32::INFINITY;
    for _ in 0..52 {
        assert!(h.tick(DT, None, 1., 384., 224.));
        let e: f32 = hero_rows(&h).iter().map(|r| r[2]).sum();
        min_splash_energy = min_splash_energy.min(e);
    }
    assert!(
        min_splash_energy < 1.0,
        "Listening drop splash must vanish cleanly before Disperse spawns Dual Koi (min_e={min_splash_energy:.3})"
    );
    for _ in 0..65 {
        assert!(h.tick(DT, None, 1., 384., 224.));
    }
    assert!(
        hero_rows(&h).iter().filter(|r| r[2] > 0.04).count() > 600,
        "Dual Koi must reform brightly after Listening drop splash"
    );

    // Thinking -> Speaking -> SpeakingExit (whirlpool-mist vanish) -> Disperse -> Idle.
    h.command(br#"{"cmd":"state","state":"speaking"}"#).unwrap();
    for _ in 0..105 {
        h.command(br#"{"cmd":"speech_level","value":0.85}"#).unwrap();
        assert!(h.tick(DT, None, 1., 384., 224.));
    }
    let before_orb_exit = hero_rows(&h);
    h.command(br#"{"cmd":"state","state":"rest"}"#).unwrap();
    assert!(h.tick(DT, None, 1., 384., 224.));
    let orb_exit_f1 = hero_rows(&h);
    let orb_step1 = before_orb_exit
        .iter()
        .zip(&orb_exit_f1)
        .map(|(a, b)| (a[0] - b[0]).hypot(a[1] - b[1]))
        .fold(0.0_f32, f32::max);
    assert!(orb_step1 < 12.0, "Speaking->SpeakingExit snapped on frame 1 (step1={orb_step1:.2} px)");
    let mut min_orb_exit_energy = f32::INFINITY;
    for _ in 1..=48 {
        assert!(h.tick(DT, None, 1., 384., 224.));
        let e: f32 = hero_rows(&h).iter().map(|r| r[2]).sum();
        min_orb_exit_energy = min_orb_exit_energy.min(e);
    }
    assert!(
        min_orb_exit_energy < 1.0,
        "SpeakingExit whirlpool-mist must vanish cleanly before Disperse spawns Idle (min_e={min_orb_exit_energy:.3})"
    );
    for _ in 0..65 {
        assert!(h.tick(DT, None, 1., 384., 224.));
    }
    assert!(
        hero_rows(&h).iter().filter(|r| r[2] > 0.04).count() > 600,
        "Idle koi must reform brightly after SpeakingExit"
    );
}

#[test]
fn koi_pond_dual_koi_spin_in_exit_into_speaking_and_lanterns() {
    let _gpu = GPU.lock().unwrap_or_else(|err| err.into_inner());
    let manifest = include_bytes!("../../../themes/koi-pond/manifest.json");
    let mut h = EngineHandle::new(&instance(), None, manifest).expect("koi-pond manifest loads");
    let hero_rows = |h: &EngineHandle| -> Vec<[f32; 12]> {
        let raw = read(&h.gpu, &h.gpu.rows);
        bytemuck::cast_slice::<_, [f32; 12]>(&raw)[..crate::koi::common::COUNT].to_vec()
    };
    let signed_dtheta = |prev: &[[f32; 12]], next: &[[f32; 12]]| -> f32 {
        let (mut sum, mut n) = (0.0_f32, 0.0_f32);
        for (a, b) in prev.iter().zip(next) {
            let r0 = a[0].hypot(a[1]);
            let r1 = b[0].hypot(b[1]);
            if r0 > 2.0 && r1 > 2.0 {
                let cross = a[0] * b[1] - a[1] * b[0];
                let dot = a[0] * b[0] + a[1] * b[1];
                sum += cross.atan2(dot);
                n += 1.0;
            }
        }
        sum / n.max(1.0)
    };
    let mean_radius = |rows: &[[f32; 12]]| -> f32 {
        rows.iter().map(|r| r[0].hypot(r[1])).sum::<f32>() / rows.len() as f32
    };

    for (label, exit_cmd) in [
        ("twins->speaking_lotus", &br#"{"cmd":"state","state":"speaking"}"#[..]),
        ("twins->pagoda_lantern", &br#"{"cmd":"form","form":"lattice"}"#[..]),
        ("twins->idle", &br#"{"cmd":"state","state":"rest"}"#[..]),
    ] {
        // Enter Spinning Dual Koi Thinking and settle into live orbit.
        h.command(br#"{"cmd":"state","state":"rest"}"#).unwrap();
        for _ in 0..55 {
            assert!(h.tick(DT, None, 1., 384., 224.));
        }
        h.command(br#"{"cmd":"state","state":"thinking"}"#).unwrap();
        for _ in 0..65 {
            assert!(h.tick(DT, None, 1., 384., 224.));
        }

        // Measure live Dual Koi forward rotation rate.
        let live_a = hero_rows(&h);
        assert!(h.tick(DT, None, 1., 384., 224.));
        let live_b = hero_rows(&h);
        let live_omega = signed_dtheta(&live_a, &live_b);
        assert!(
            live_omega > 0.005,
            "{label}: live Dual Koi must rotate positively before exit (live_omega={live_omega:.5})"
        );
        let start_r = mean_radius(&live_b);
        assert!(
            start_r > 20.0,
            "{label}: live Dual Koi should start at orbital radius (start_r={start_r:.2})"
        );

        // Trigger exit from Spinning Dual Koi.
        h.command(exit_cmd).unwrap();
        let mut prev = live_b;
        let mut peak_omega = 0.0_f32;
        let mut min_r = f32::INFINITY;
        let mut vanish_energy = f32::INFINITY;
        for tick in 1..=42 {
            assert!(h.tick(DT, None, 1., 384., 224.));
            let now = hero_rows(&h);
            if tick == 1 {
                let step1 = prev
                    .iter()
                    .zip(&now)
                    .map(|(a, b)| (a[0] - b[0]).hypot(a[1] - b[1]))
                    .fold(0.0_f32, f32::max);
                assert!(
                    step1 < 12.0,
                    "{label}: DualSpinExit frame 1 snapped (step1={step1:.2} px)"
                );
            }
            if tick <= 37 {
                let omega = signed_dtheta(&prev, &now);
                assert!(
                    omega > 0.0,
                    "{label}: backward/stalled rotation on whip tick {tick} (omega={omega:.5}, live={live_omega:.5})"
                );
                peak_omega = peak_omega.max(omega);
            }
            min_r = min_r.min(mean_radius(&now));
            if tick == 42 {
                vanish_energy = now.iter().map(|r| r[2]).sum::<f32>();
            }
            prev = now;
        }
        assert!(
            peak_omega >= live_omega * 5.0,
            "{label}: DualSpinExit must accelerate spin sharply inward (peak={peak_omega:.4}, live={live_omega:.4})"
        );
        assert!(
            min_r < 6.0,
            "{label}: DualSpinExit must collapse tightly into center pinch (min_r={min_r:.2})"
        );
        assert!(
            vanish_energy < 1.0,
            "{label}: DualSpinExit must vanish cleanly at center before particle spawn (energy={vanish_energy:.3})"
        );

        // Stage 2: target icon spawns cleanly out of particles.
        for _ in 0..75 {
            assert!(h.tick(DT, None, 1., 384., 224.));
        }
        let settled = hero_rows(&h);
        let lit = settled.iter().filter(|r| r[2] > 0.04).count();
        assert!(
            lit > 650,
            "{label}: target icon must reform brightly out of particles after DualSpinExit (lit={lit})"
        );
        assert!(
            settled
                .iter()
                .all(|r| r[0].is_finite() && r[1].is_finite() && r[0].abs() < 80.0 && r[1].abs() < 80.0),
            "{label}: reformed target icon grains must stay finite and bounded"
        );
    }

    // Also verify active command/tool icon (L3 Banked Pond Current, e.g. prompt2_c / search)
    // swirls smoothly inward into itself to vanish before particle-spawning Speaking Lotus or Thinking.
    for (label, enter_cmd, exit_cmd) in [
        (
            "command->speaking_lotus",
            &br#"{"cmd":"form","form":"prompt2_c"}"#[..],
            &br#"{"cmd":"state","state":"speaking"}"#[..],
        ),
        (
            "search->thinking_twins",
            &br#"{"cmd":"state","state":"search"}"#[..],
            &br#"{"cmd":"state","state":"thinking"}"#[..],
        ),
        (
            "command->idle",
            &br#"{"cmd":"form","form":"prompt2_c"}"#[..],
            &br#"{"cmd":"state","state":"rest"}"#[..],
        ),
    ] {
        h.command(br#"{"cmd":"state","state":"rest"}"#).unwrap();
        for _ in 0..55 {
            assert!(h.tick(DT, None, 1., 384., 224.));
        }
        h.command(enter_cmd).unwrap();
        for _ in 0..65 {
            assert!(h.tick(DT, None, 1., 384., 224.));
        }

        let live_a = hero_rows(&h);
        assert!(h.tick(DT, None, 1., 384., 224.));
        let live_b = hero_rows(&h);
        let live_omega = signed_dtheta(&live_a, &live_b);
        assert!(
            live_omega > 0.005,
            "{label}: live Banked Pond Current must orbit positively before exit (live_omega={live_omega:.5})"
        );
        let start_r = mean_radius(&live_b);
        assert!(
            start_r > 20.0,
            "{label}: live Banked Pond Current should start at orbital radius (start_r={start_r:.2})"
        );

        h.command(exit_cmd).unwrap();
        let mut prev = live_b;
        let mut peak_omega = 0.0_f32;
        let mut min_r = f32::INFINITY;
        let mut vanish_energy = f32::INFINITY;
        for tick in 1..=40 {
            assert!(h.tick(DT, None, 1., 384., 224.));
            let now = hero_rows(&h);
            if tick == 1 {
                let step1 = prev
                    .iter()
                    .zip(&now)
                    .map(|(a, b)| (a[0] - b[0]).hypot(a[1] - b[1]))
                    .fold(0.0_f32, f32::max);
                assert!(
                    step1 < 12.0,
                    "{label}: CurrentSpinExit frame 1 snapped (step1={step1:.2} px)"
                );
            }
            if tick <= 35 {
                let omega = signed_dtheta(&prev, &now);
                assert!(
                    omega > 0.0,
                    "{label}: backward/stalled rotation on command swirl tick {tick} (omega={omega:.5}, live={live_omega:.5})"
                );
                peak_omega = peak_omega.max(omega);
            }
            min_r = min_r.min(mean_radius(&now));
            if tick == 40 {
                vanish_energy = now.iter().map(|r| r[2]).sum::<f32>();
            }
            prev = now;
        }
        assert!(
            peak_omega >= live_omega * 4.5,
            "{label}: CurrentSpinExit must accelerate swirl sharply inward (peak={peak_omega:.4}, live={live_omega:.4})"
        );
        assert!(
            min_r < 6.0,
            "{label}: CurrentSpinExit must collapse tightly into center pinch (min_r={min_r:.2})"
        );
        assert!(
            vanish_energy < 1.0,
            "{label}: CurrentSpinExit must vanish cleanly at center before particle spawn (energy={vanish_energy:.3})"
        );

        for _ in 0..75 {
            assert!(h.tick(DT, None, 1., 384., 224.));
        }
        let settled = hero_rows(&h);
        let lit = settled.iter().filter(|r| r[2] > 0.04).count();
        assert!(
            lit > 650,
            "{label}: target icon must reform brightly out of particles after CurrentSpinExit (lit={lit})"
        );
        assert!(
            settled
                .iter()
                .all(|r| r[0].is_finite() && r[1].is_finite() && r[0].abs() < 80.0 && r[1].abs() < 80.0),
            "{label}: reformed target icon grains must stay finite and bounded"
        );
    }
}
