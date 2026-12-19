#[cfg(windows)]
use crate::{
    Result,
    bridge::{Message, PanelCommand, native},
    emit, option,
    talk_key::hook,
};
#[cfg(windows)]
use rook_particles::VisualEngine;
use serde_json::{Value, json};
#[cfg(windows)]
use std::{
    cell::Cell,
    env, io,
    path::PathBuf,
    sync::mpsc,
    thread,
    time::{Duration, Instant},
};
#[cfg(windows)]
use webview2_com::{
    CreateCoreWebView2CompositionControllerCompletedHandler,
    CreateCoreWebView2ControllerCompletedHandler, CreateCoreWebView2EnvironmentCompletedHandler,
    CursorChangedEventHandler, ExecuteScriptCompletedHandler, Microsoft::Web::WebView2::Win32::*,
    wait_with_pump,
};
#[cfg(windows)]
use windows::{
    Win32::{
        Foundation::*,
        Graphics::{DirectComposition::*, Gdi::*},
        System::LibraryLoader::GetModuleHandleW,
        UI::{Accessibility::*, HiDpi::*, Input::KeyboardAndMouse::*, WindowsAndMessaging::*},
    },
    core::{HSTRING, Interface, w},
};

#[cfg(windows)]
thread_local! {
    static RESIZE: Cell<bool> = const { Cell::new(false) };
    static FOLLOW: Cell<bool> = const { Cell::new(false) };
    static CURSOR: Cell<HCURSOR> = Cell::default();
    static ANSWER: std::cell::RefCell<Vec<[f64; 4]>> = const { std::cell::RefCell::new(Vec::new()) };
    static OUTSIDE_DOWN: Cell<Option<(i32, i32)>> = const { Cell::new(None) };
    static DISMISS: Cell<bool> = const { Cell::new(false) };
}

#[cfg(windows)]
unsafe extern "system" fn outside_click(code: i32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    unsafe {
        if code == HC_ACTION as i32 {
            let msg = wp.0 as u32;
            if msg == WM_LBUTTONDOWN || msg == WM_LBUTTONUP {
                let pt = (*(lp.0 as *const MSLLHOOKSTRUCT)).pt;
                let outside = ANSWER.with(|cell| {
                    cell.try_borrow().is_ok_and(|rects| {
                        !rects.is_empty() && !rects.iter().any(|&rect| contains(rect, pt.x, pt.y))
                    })
                });
                if msg == WM_LBUTTONDOWN {
                    OUTSIDE_DOWN.set(if outside { Some((pt.x, pt.y)) } else { None });
                } else if let Some((x0, y0)) = OUTSIDE_DOWN.replace(None)
                    && outside
                    && f64::from(pt.x - x0).hypot(f64::from(pt.y - y0)) < 8.0
                {
                    DISMISS.set(true);
                }
            }
        }
        CallNextHookEx(None, code, wp, lp)
    }
}

fn contains([left, top, right, bottom]: [f64; 4], x: i32, y: i32) -> bool {
    let (x, y) = (f64::from(x), f64::from(y));
    x >= left && x < right && y >= top && y < bottom
}

fn dock_geometry(
    [left, top, right, bottom]: [i32; 4],
    dpi: u32,
    requested: Option<i32>,
) -> (i32, [i32; 4]) {
    let logical = i64::from(right - left) * 96 / i64::from(dpi);
    let cap = (logical * 30 / 100).max(1) as i32;
    let width = requested.unwrap_or(360).clamp(280, 480).min(cap);
    let pixels = ((width * dpi as i32 + 48) / 96).clamp(1, (right - left).max(1));
    (width, [right - pixels, top, pixels, bottom - top])
}

// Exclude every interactive hit rect (loop, stop button, planets and answer card) from outside dismissal.
fn hit_rects(state: &Value, x: i32, y: i32, dpi: f64) -> Vec<[f64; 4]> {
    if state["open"] != true || state["docked"] == true || state["viewer"] == true {
        return Vec::new();
    }
    let Some(hits) = state["hits"].as_array() else {
        return Vec::new();
    };
    hits.iter()
        .filter_map(|entry| {
            let [left, top, w, h] = entry.as_array()?.as_slice() else {
                return None;
            };
            let left = f64::from(x) + left.as_f64()? * dpi;
            let top = f64::from(y) + top.as_f64()? * dpi;
            Some([left, top, left + w.as_f64()? * dpi, top + h.as_f64()? * dpi])
        })
        .collect()
}

#[cfg(windows)]
unsafe extern "system" fn foreground(
    _: HWINEVENTHOOK,
    _: u32,
    _: HWND,
    _: i32,
    _: i32,
    _: u32,
    _: u32,
) {
    FOLLOW.set(true);
}

#[cfg(windows)]
unsafe extern "system" fn procedure(h: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    unsafe {
        match msg {
            WM_DPICHANGED | WM_DISPLAYCHANGE => RESIZE.set(true),
            WM_NCHITTEST
                if GetWindowLongPtrW(h, GWL_EXSTYLE) & WS_EX_TRANSPARENT.0 as isize != 0 =>
            {
                return LRESULT(HTTRANSPARENT as isize);
            }
            WM_SETCURSOR if !CURSOR.get().is_invalid() => {
                SetCursor(Some(CURSOR.get()));
                return LRESULT(1);
            }
            WM_CLOSE => PostQuitMessage(0),
            _ => return DefWindowProcW(h, msg, wp, lp),
        }
        LRESULT(0)
    }
}

#[cfg(windows)]
fn window(owner: Option<HWND>) -> Result<HWND> {
    unsafe {
        Ok(CreateWindowExW(
            WS_EX_TOPMOST
                | WS_EX_TOOLWINDOW
                | WS_EX_NOACTIVATE
                | WS_EX_NOREDIRECTIONBITMAP
                | WS_EX_TRANSPARENT,
            w!("RookPanel"),
            w!("Rook"),
            WS_POPUP,
            0,
            0,
            1,
            1,
            owner,
            None,
            Some(GetModuleHandleW(None)?.into()),
            None,
        )?)
    }
}

#[cfg(windows)]
fn environment() -> Result<ICoreWebView2Environment> {
    let path = PathBuf::from(env::var_os("LOCALAPPDATA").ok_or("Missing LocalAppData.")?)
        .join("Rook/WebView2");
    let (tx, rx) = mpsc::channel();
    let handler =
        CreateCoreWebView2EnvironmentCompletedHandler::create(Box::new(move |hr, env| {
            let _ = tx.send(hr.map(|_| env));
            Ok(())
        }));
    unsafe {
        CreateCoreWebView2EnvironmentWithOptions(
            None,
            &HSTRING::from(path.as_os_str()),
            None,
            &handler,
        )?;
    }
    wait_with_pump(rx)??.ok_or_else(|| "WebView2 did not start.".into())
}

#[cfg(windows)]
struct Host {
    base: HWND,
    input: HWND,
    device: IDCompositionDevice,
    _target: IDCompositionTarget,
    particles: IDCompositionVisual,
    controller: ICoreWebView2Controller,
    composition: Option<ICoreWebView2CompositionController>,
    web: ICoreWebView2,
}

#[cfg(windows)]
impl Host {
    fn composition(
        env: &ICoreWebView2Environment,
        hwnd: HWND,
    ) -> Result<ICoreWebView2CompositionController> {
        let (tx, rx) = mpsc::channel();
        let handler = CreateCoreWebView2CompositionControllerCompletedHandler::create(Box::new(
            move |hr, c| {
                let _ = tx.send(hr.map(|_| c));
                Ok(())
            },
        ));
        unsafe {
            env.cast::<ICoreWebView2Environment3>()?
                .CreateCoreWebView2CompositionController(hwnd, &handler)?;
        }
        wait_with_pump(rx)??.ok_or_else(|| "WebView2 composition failed.".into())
    }

    fn stacked(
        env: &ICoreWebView2Environment,
        base: HWND,
    ) -> Result<(HWND, ICoreWebView2Controller)> {
        let input = window(Some(base))?;
        let (tx, rx) = mpsc::channel();
        let handler =
            CreateCoreWebView2ControllerCompletedHandler::create(Box::new(move |hr, c| {
                let _ = tx.send(hr.map(|_| c));
                Ok(())
            }));
        unsafe {
            env.CreateCoreWebView2Controller(input, &handler)?;
        }
        Ok((
            input,
            wait_with_pump(rx)??.ok_or("WebView2 window creation failed.")?,
        ))
    }

    fn new(env: &ICoreWebView2Environment) -> Result<Self> {
        unsafe {
            let class = WNDCLASSW {
                lpszClassName: w!("RookPanel"),
                lpfnWndProc: Some(procedure),
                hInstance: GetModuleHandleW(None)?.into(),
                style: CS_DBLCLKS,
                ..Default::default()
            };
            if RegisterClassW(&class) == 0 {
                return Err(windows_core::Error::from_thread().into());
            }
            let base = window(None)?;
            let device: IDCompositionDevice = DCompositionCreateDevice2(None)?;
            let target = device.CreateTargetForHwnd(base, true)?;
            let root = device.CreateVisual()?;
            let particles = device.CreateVisual()?;
            root.AddVisual(&particles, false, None)?;
            target.SetRoot(&root)?;
            let composition = if env::var("ROOK_WINDOWS_STACKED").as_deref() == Ok("1") {
                None
            } else {
                Self::composition(env, base)
                    .map_err(|e| eprintln!("WebView2 composition failed. {e}"))
                    .ok()
            };
            let (input, controller) = if let Some(c) = &composition {
                let page = device.CreateVisual()?;
                root.AddVisual(&page, true, &particles)?;
                c.SetRootVisualTarget(&page)?;
                let mut token = 0;
                c.add_CursorChanged(
                    &CursorChangedEventHandler::create(Box::new(|sender, _| {
                        if let Some(c) = sender {
                            let mut cursor = HCURSOR::default();
                            c.Cursor(&mut cursor)?;
                            CURSOR.set(cursor);
                            SetCursor(Some(cursor));
                        }
                        Ok(())
                    })),
                    &mut token,
                )?;
                (base, c.cast()?)
            } else {
                Self::stacked(env, base)?
            };
            device.Commit()?;
            controller
                .cast::<ICoreWebView2Controller2>()?
                .SetDefaultBackgroundColor(COREWEBVIEW2_COLOR::default())?;
            let web = controller.CoreWebView2()?;
            let settings = web.Settings()?;
            settings.SetAreDevToolsEnabled(false)?;
            settings.SetAreDefaultContextMenusEnabled(false)?;
            settings.SetIsZoomControlEnabled(false)?;
            Ok(Self {
                base,
                input,
                device,
                _target: target,
                particles,
                controller,
                composition,
                web,
            })
        }
    }

    fn post(&self, value: Value) -> Result {
        unsafe {
            self.web
                .PostWebMessageAsJson(&HSTRING::from(value.to_string()))?;
        }
        Ok(())
    }

    fn mouse(&self, msg: &MSG) -> Result {
        let Some(c) = &self.composition else {
            return Ok(());
        };
        let kind = msg.message;
        let keys = (msg.wParam.0 & 0xffff) as i32;
        let mut point = POINT {
            x: msg.lParam.0 as i16 as i32,
            y: (msg.lParam.0 >> 16) as i16 as i32,
        };
        unsafe {
            let mut data = 0;
            match kind {
                WM_MOUSEWHEEL | WM_MOUSEHWHEEL => {
                    ScreenToClient(self.input, &mut point).ok()?;
                    data = (msg.wParam.0 >> 16) as i16 as i32 as u32;
                }
                WM_MOUSEMOVE => {
                    let mut track = TRACKMOUSEEVENT {
                        cbSize: size_of::<TRACKMOUSEEVENT>() as u32,
                        dwFlags: TME_LEAVE,
                        hwndTrack: self.input,
                        ..Default::default()
                    };
                    let _ = TrackMouseEvent(&mut track);
                }
                WM_LBUTTONDOWN | WM_RBUTTONDOWN | WM_MBUTTONDOWN | WM_XBUTTONDOWN
                | WM_LBUTTONDBLCLK | WM_RBUTTONDBLCLK | WM_MBUTTONDBLCLK | WM_XBUTTONDBLCLK => {
                    SetCapture(self.input);
                }
                WM_LBUTTONUP | WM_RBUTTONUP | WM_MBUTTONUP | WM_XBUTTONUP if keys & 0x73 == 0 => {
                    let _ = ReleaseCapture();
                }
                _ => (),
            }
            if matches!(kind, WM_XBUTTONDOWN | WM_XBUTTONUP | WM_XBUTTONDBLCLK) {
                data = (msg.wParam.0 >> 16) as u32;
            }
            c.SendMouseInput(
                COREWEBVIEW2_MOUSE_EVENT_KIND(kind as i32),
                COREWEBVIEW2_MOUSE_EVENT_VIRTUAL_KEYS(keys),
                data,
                point,
            )?;
        }
        Ok(())
    }
}

#[cfg(windows)]
impl Drop for Host {
    fn drop(&mut self) {
        unsafe {
            let _ = self.controller.Close();
            let _ = DestroyWindow(self.base);
        }
    }
}

#[cfg(windows)]
#[derive(Default)]
struct Dust {
    engine: Option<VisualEngine>,
    width: u32,
    height: u32,
    scale: f32,
    top: f32,
    stage: Option<(f32, f32, f32)>,
    last_tick: Option<Instant>,
    last_push: Option<Instant>,
    sent: Vec<u8>,
    frames: u64,
}

#[cfg(windows)]
impl Dust {
    fn position(&self, host: &Host, width: i32, dpi: f32) -> Result {
        unsafe {
            let visual = &host.particles;
            if self.last_tick.is_some() {
                let (dx, dy, zoom) = self.stage.unwrap_or((0., 0., 1.));
                let ratio = dpi * zoom / self.scale;
                let transform = host.device.CreateScaleTransform()?;
                transform.SetScaleX2(ratio)?;
                transform.SetScaleY2(ratio)?;
                visual.SetTransform(&transform)?;
                visual.SetOffsetX2(
                    ((width as f32 - self.width as f32 * ratio) * 0.5 + dx * dpi).round(),
                )?;
                visual.SetOffsetY2(((110. + dy) * dpi - self.top * ratio).round())?;
            } else {
                visual.SetOffsetY2(-65536.)?;
            }
            host.device.Commit()?;
        }
        Ok(())
    }

    fn stop(&mut self, host: &Host) -> Result {
        *self = Self::default();
        unsafe {
            host.particles.SetContent(None)?;
            host.device.Commit()?;
        }
        Ok(())
    }

    fn configure(&mut self, host: &Host, config: &Value, width: i32, dpi: f32) -> Result<bool> {
        let number = |name: &str| config[name].as_f64().unwrap_or(-1.) as f32;
        let (w, h, scale, top) = (
            number("width"),
            number("height"),
            number("scale"),
            number("top"),
        );
        let (px, py) = ((w * scale).round() as u32, (h * scale).round() as u32);
        if w > 8192.
            || h > 8192.
            || scale <= 0.
            || scale > 4.
            || top < 0.
            || top > h
            || !(1..=8192).contains(&px)
            || !(1..=8192).contains(&py)
        {
            return Ok(false);
        }
        if self.engine.is_none() {
            let mut manifest = Vec::new();
            if !config["manifest"].is_null() {
                manifest = serde_json::to_vec(&config["manifest"])?;
            }
            self.engine = unsafe { VisualEngine::new(host.particles.as_raw(), &manifest) };
            if self.engine.is_none() {
                return Ok(false);
            }
        }
        self.width = px;
        self.height = py;
        self.scale = scale;
        self.top = top * scale;
        self.last_tick = (config["visible"] == true).then(Instant::now);
        self.position(host, width, dpi)?;
        Ok(true)
    }

    fn command(&mut self, host: &Host, body: &Value, width: i32, dpi: f32) -> Result<Value> {
        let cmd = body["cmd"].as_str().unwrap_or("");
        let ok = match cmd {
            "configure" => self.configure(host, body, width, dpi)?,
            "stop" => {
                self.stop(host)?;
                true
            }
            _ => {
                let Some(engine) = &mut self.engine else {
                    return Ok(json!(false));
                };
                match cmd {
                    "hit_test" => {
                        return Ok(json!(engine.hit_test(
                            body["x"].as_f64().unwrap_or_default() as f32,
                            body["y"].as_f64().unwrap_or_default() as f32
                        )));
                    }
                    "batch" => body["commands"].as_array().is_some_and(|commands| {
                        commands.len() <= 64
                            && commands
                                .iter()
                                .all(|item| engine.command(item.to_string().as_bytes()))
                    }),
                    _ => engine.command(body.to_string().as_bytes()),
                }
            }
        };
        if !ok && !matches!(cmd, "throw" | "comet" | "effect" | "shimmer") {
            self.stop(host)?;
        }
        Ok(json!(ok))
    }

    fn tick(&mut self, host: &Host) -> Result {
        let (Some(engine), Some(last)) = (&mut self.engine, self.last_tick) else {
            return Ok(());
        };
        let now = Instant::now();
        let dt = (now - last).as_secs_f32().min(0.1);
        self.last_tick = Some(now);
        let mut layout = Vec::new();
        if !engine.tick(
            dt,
            self.width,
            self.height,
            self.scale,
            self.top,
            &mut layout,
        ) {
            self.stop(host)?;
            return host.post(json!({"failed":true}));
        }
        self.frames += 1;
        if self.sent != layout
            && self
                .last_push
                .is_none_or(|t| (now - t).as_secs_f32() >= 1. / 30.)
        {
            // VisualEngine writes the complete JSON object. Keep it intact across the WebView boundary.
            let raw = std::str::from_utf8(&layout)?;
            unsafe {
                host.web
                    .PostWebMessageAsJson(&HSTRING::from(format!(r#"{{"layout":{raw}}}"#)))?;
            }
            self.sent = layout;
            self.last_push = Some(now);
        }
        Ok(())
    }
}

#[cfg(windows)]
fn monitor_named(name: &str) -> Option<HMONITOR> {
    unsafe extern "system" fn visit(
        monitor: HMONITOR,
        _: HDC,
        _: *mut RECT,
        data: LPARAM,
    ) -> windows_core::BOOL {
        unsafe {
            let (name, found) = &mut *(data.0 as *mut (&str, Option<HMONITOR>));
            let mut info = MONITORINFOEXW::default();
            info.monitorInfo.cbSize = size_of::<MONITORINFOEXW>() as u32;
            if GetMonitorInfoW(monitor, &mut info.monitorInfo).as_bool() {
                let device = String::from_utf16_lossy(&info.szDevice);
                let device = device.trim_end_matches(char::from(0));
                let short = device.trim_start_matches(r"\\.\");
                if name.eq_ignore_ascii_case(device)
                    || name.eq_ignore_ascii_case(short)
                    || short.strip_prefix("DISPLAY") == Some(*name)
                    || name.eq_ignore_ascii_case("primary")
                        && info.monitorInfo.dwFlags & MONITORINFOF_PRIMARY != 0
                {
                    *found = Some(monitor);
                    return false.into();
                }
            }
            true.into()
        }
    }
    let mut data: (&str, Option<HMONITOR>) = (name.trim(), None);
    unsafe {
        let _ = EnumDisplayMonitors(None, None, Some(visit), LPARAM((&raw mut data) as isize));
    }
    data.1
}

#[cfg(windows)]
struct Panel {
    answer_hook: Option<windows_core::Owned<HHOOK>>,
    dust: Dust,
    host: Host,
    base_size: (f32, f32),
    screen: HMONITOR,
    monitor: String,
    dock: Option<PanelCommand>,
    drag: Option<(f64, f64)>,
    return_home: Option<(Instant, (f64, f64))>,
    companion: Option<String>,
    pending: Option<(HMONITOR, Instant)>,
    at_rest: bool,
    width: i32,
    dpi: f32,
    state: Value,
    keys: bool,
    previous: HWND,
    interactive: bool,
    smoke: bool,
}

#[cfg(windows)]
impl Panel {
    fn watch_answer(&mut self) -> Result {
        unsafe {
            let mut origin = POINT::default();
            let rects = if self.dock.is_none() && self.state["open"] == true {
                ClientToScreen(self.host.input, &mut origin).ok()?;
                hit_rects(&self.state, origin.x, origin.y, self.dpi.into())
            } else {
                Vec::new()
            };
            let watching = !rects.is_empty();
            ANSWER.replace(rects);
            if !watching {
                // Owned<HHOOK> calls UnhookWindowsHookEx here and on every shutdown path.
                self.answer_hook = None;
                OUTSIDE_DOWN.set(None);
                DISMISS.set(false);
            } else if self.answer_hook.is_none() {
                let module = GetModuleHandleW(None)?.into();
                self.answer_hook = Some(windows_core::Owned::new(SetWindowsHookExW(
                    WH_MOUSE_LL,
                    Some(outside_click),
                    Some(module),
                    0,
                )?));
            }
        }
        Ok(())
    }

    fn apply_dock(&mut self, command: PanelCommand) -> Result {
        self.pending = None;
        self.drag = None;
        self.return_home = None;
        self.dock = Some(command);
        self.place()
    }

    fn resize(&mut self) -> Result {
        if self.dock.is_some()
            && let Some(screen) = monitor_named(&self.monitor)
        {
            self.screen = screen;
        } else {
            self.screen = unsafe { MonitorFromWindow(self.host.input, MONITOR_DEFAULTTONEAREST) };
            if let Some(command) = &mut self.dock {
                command.open = false;
                command.demo = "live".into();
            }
        }
        self.place()
    }

    fn place(&mut self) -> Result {
        unsafe {
            let docked = self.dock.as_ref().is_some_and(|d| d.open);
            if !docked && let Some(screen) = self.companion.as_deref().and_then(monitor_named) {
                self.screen = screen;
            }
            let mut info = MONITORINFOEXW::default();
            info.monitorInfo.cbSize = size_of::<MONITORINFOEXW>() as u32;
            GetMonitorInfoW(self.screen, &mut info.monitorInfo).ok()?;
            self.monitor = String::from_utf16_lossy(&info.szDevice)
                .trim_end_matches('\0')
                .to_owned();
            let (mut dx, mut dy) = (96, 96);
            GetDpiForMonitor(self.screen, MDT_EFFECTIVE_DPI, &mut dx, &mut dy)?;
            let dpi = dx as f32 / 96.;
            let area = info.monitorInfo.rcWork;
            let max_w = (area.right - area.left) as f32 / dpi;
            let max_h = (area.bottom - area.top) as f32 / dpi;
            let (mut w, mut h) = self.base_size;
            let staged = self.companion.is_some();
            let margin = if staged { 0. } else { 24. };
            if staged {
                (w, h) = (max_w, max_h);
            } else if self.state["viewer"] == true {
                w = 1280.;
                h = 860.;
            } else if self.state["open"] == true {
                w = w.max(932.);
                h = h.max(244. + (0.7 * max_h).min(max_h - 32.));
            }
            w = w
                .max(self.state["minWidth"].as_f64().unwrap_or_default() as f32)
                .min(max_w);
            h = h
                .max(self.state["minHeight"].as_f64().unwrap_or_default() as f32)
                .min(max_h - margin);
            let width = ((w * dpi).round() as i32).max(1);
            let height = ((h * dpi).round() as i32).max(1);
            let mut x = area.left + (area.right - area.left - width) / 2;
            let mut y = (area.top + (margin * dpi).round() as i32).min(area.bottom - height);
            if let Some(current) = self.drag {
                let (t, (ox, oy)) = self.return_home.map_or((0., current), |(at, start)| {
                    ((at.elapsed().as_secs_f64() / 0.7).clamp(0., 1.), start)
                });
                let factor = 1. - t * t * (3. - 2. * t);
                let offset = |value: f64| (value * factor * dpi as f64).round() as i32;
                let nx = x
                    .saturating_add(offset(ox))
                    .clamp(area.left, area.right - width);
                let ny = y
                    .saturating_add(offset(oy))
                    .clamp(area.top, area.bottom - height);
                if t < 1. {
                    self.drag = Some(((nx - x) as f64 / dpi as f64, (ny - y) as f64 / dpi as f64));
                } else {
                    self.drag = None;
                    self.return_home = None;
                }
                (x, y) = (nx, ny);
            }
            let (logical, frame) = dock_geometry(
                [area.left, area.top, area.right, area.bottom],
                dx,
                self.dock.as_ref().and_then(|d| d.width),
            );
            let [x, y, width, height] = if docked { frame } else { [x, y, width, height] };
            let flags = SWP_NOACTIVATE | SWP_SHOWWINDOW;
            SetWindowPos(
                self.host.base,
                Some(HWND_TOPMOST),
                x,
                y,
                width,
                height,
                flags,
            )?;
            if self.host.input != self.host.base {
                SetWindowPos(
                    self.host.input,
                    Some(HWND_TOPMOST),
                    x,
                    y,
                    width,
                    height,
                    flags,
                )?;
            }
            let control = &self.host.controller;
            if let Ok(c) = control.cast::<ICoreWebView2Controller3>() {
                c.SetShouldDetectMonitorScaleChanges(false)?;
                c.SetRasterizationScale(dpi.into())?;
            }
            control.SetBounds(RECT {
                left: 0,
                top: 0,
                right: width,
                bottom: height,
            })?;
            control.NotifyParentWindowPositionChanged()?;
            control.SetIsVisible(true)?;
            self.width = width;
            self.dpi = dpi;
            self.dust.position(&self.host, width, dpi)?;
            if let Some(command) = &self.dock {
                let applied = command.applied(logical, &self.monitor);
                self.host.post(applied.clone())?;
                emit(applied);
                if !docked {
                    self.dock = None;
                }
            }
            self.watch_answer()?;
        }
        Ok(())
    }

    fn focus(&mut self, keys: bool) -> Result {
        if self.keys == keys {
            return Ok(());
        }
        self.keys = keys;
        unsafe {
            let h = self.host.input;
            let style = GetWindowLongPtrW(h, GWL_EXSTYLE);
            if keys {
                let prev = GetForegroundWindow();
                if prev != h && prev != self.host.base && !prev.is_invalid() {
                    self.previous = prev;
                    SetPropW(h, w!("RookPreviousWindow"), Some(HANDLE(prev.0)))?;
                }
                SetWindowLongPtrW(h, GWL_EXSTYLE, style & !(WS_EX_NOACTIVATE.0 as isize));
                let _ = SetForegroundWindow(h);
                self.host
                    .controller
                    .MoveFocus(COREWEBVIEW2_MOVE_FOCUS_REASON_PROGRAMMATIC)?;
            } else {
                SetWindowLongPtrW(h, GWL_EXSTYLE, style | WS_EX_NOACTIVATE.0 as isize);
                if GetForegroundWindow() == h && IsWindow(Some(self.previous)).as_bool() {
                    let _ = SetForegroundWindow(self.previous);
                }
                let _ = RemovePropW(h, w!("RookPreviousWindow"));
            }
        }
        Ok(())
    }

    fn pointer(&mut self) {
        unsafe {
            let h = self.host.input;
            let mut pt = POINT::default();
            if GetCursorPos(&mut pt).is_err() || !ScreenToClient(h, &mut pt).as_bool() {
                return;
            }
            let (x, y) = (pt.x as f64 / self.dpi as f64, pt.y as f64 / self.dpi as f64);
            let hit = self.state["hits"].as_array().is_some_and(|hits| {
                hits.iter().any(|r| {
                    let Some([l, t, w, h]) = r.as_array().map(Vec::as_slice) else {
                        return false;
                    };
                    let (Some(l), Some(t), Some(w), Some(h)) =
                        (l.as_f64(), t.as_f64(), w.as_f64(), h.as_f64())
                    else {
                        return false;
                    };
                    x >= l && x < l + w && y >= t && y < t + h
                })
            });
            let held = self.interactive
                && [VK_LBUTTON, VK_RBUTTON, VK_MBUTTON, VK_XBUTTON1, VK_XBUTTON2]
                    .iter()
                    .any(|key| GetAsyncKeyState(key.0 as i32) < 0);
            let take = !self.smoke && (hit || held);
            if take != self.interactive {
                self.interactive = take;
                let style = GetWindowLongPtrW(h, GWL_EXSTYLE);
                let flag = WS_EX_TRANSPARENT.0 as isize;
                SetWindowLongPtrW(
                    h,
                    GWL_EXSTYLE,
                    if take { style & !flag } else { style | flag },
                );
                if !take {
                    if let Some(c) = &self.host.composition {
                        let _ = c.SendMouseInput(
                            COREWEBVIEW2_MOUSE_EVENT_KIND_LEAVE,
                            COREWEBVIEW2_MOUSE_EVENT_VIRTUAL_KEYS(0),
                            0,
                            POINT::default(),
                        );
                    }
                    // Clear JS hover state in both composition and stacked modes once WS_EX_TRANSPARENT re-engages.
                    let _ = self.host.post(json!({"clearHover": true}));
                }
            }
        }
    }

    fn follow(&mut self) -> Result {
        if self.companion.is_some() || self.dock.is_some() || self.drag.is_some() {
            return Ok(());
        }
        unsafe {
            let front = GetForegroundWindow();
            if front.is_invalid() || front == self.host.input || front == self.host.base {
                self.pending = None;
                return Ok(());
            }
            let target = MonitorFromWindow(front, MONITOR_DEFAULTTONEAREST);
            if self.screen == target {
                self.pending = None;
            } else if let Some((screen, since)) = self.pending
                && screen == target
            {
                let settle = if self.at_rest { 2.5 } else { 0.6 };
                if since.elapsed().as_secs_f64() >= settle {
                    self.screen = target;
                    self.pending = None;
                    self.place()?;
                }
            } else {
                self.pending = Some((target, Instant::now()));
            }
        }
        Ok(())
    }
}

#[cfg(windows)]
fn stdin(smoke: bool) -> mpsc::Receiver<Value> {
    let (tx, rx) = mpsc::channel();
    thread::spawn(move || {
        for line in io::stdin().lines().map_while(std::result::Result::ok) {
            if let Ok(value @ Value::Object(_)) = serde_json::from_str(&line)
                && tx.send(value).is_err()
            {
                break;
            }
        }
        if !smoke {
            let _ = tx.send(json!({"quit":true}));
        }
    });
    rx
}

#[cfg(windows)]
fn smoke_report(panel: &Panel, loaded: bool) -> Result {
    let (tx, rx) = mpsc::channel();
    let callback = ExecuteScriptCompletedHandler::create(Box::new(move |hr, value| {
        let _ = tx.send(hr.map(|_| value));
        Ok(())
    }));
    unsafe {
        panel
            .host
            .web
            .ExecuteScript(w!("window.rookPresenceHost?.info() ?? {}"), &callback)?;
        let mut host: Value = serde_json::from_str(&wait_with_pump(rx)??)?;
        if host.is_object() {
            host["frames"] = json!(panel.dust.frames);
        }
        emit(
            json!({"type":"smoke","loaded":loaded,"active":GetForegroundWindow()==panel.host.input,
            "ignoresMouseEvents":!panel.interactive,"isOpaque":false,"host":host,
            "stacked":panel.host.composition.is_none()}),
        );
    }
    Ok(())
}

#[cfg(windows)]
pub fn run(args: &[String]) -> Result {
    let url = option(args, "--url").unwrap_or("http://127.0.0.1:47326/presence");
    let smoke = option(args, "--smoke-seconds")
        .map(str::parse::<f64>)
        .transpose()?
        .map(Duration::try_from_secs_f64)
        .transpose()?;
    let width = option(args, "--width").unwrap_or("220").parse::<f32>()?;
    let height = option(args, "--height").unwrap_or("220").parse::<f32>()?;
    if !(1.0..=10000.).contains(&width) || !(1.0..=10000.).contains(&height) {
        return Err("Invalid panel size.".into());
    }
    unsafe {
        SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)?;
        let env = environment()?;
        let host = Host::new(&env)?;
        let (tx, rx) = mpsc::channel();
        let mut panel = Panel {
            answer_hook: None,
            dust: Dust::default(),
            host,
            base_size: (width, height),
            companion: None,
            screen: MonitorFromWindow(GetForegroundWindow(), MONITOR_DEFAULTTOPRIMARY),
            monitor: String::new(),
            dock: None,
            drag: None,
            return_home: None,
            pending: None,
            at_rest: true,
            width: 0,
            dpi: 1.,
            state: Value::Null,
            keys: false,
            previous: HWND::default(),
            interactive: false,
            smoke: smoke.is_some(),
        };
        panel.place()?;
        native::install(&panel.host.web, &env, url, tx)?;
        let key_tx = args
            .iter()
            .any(|s| s == "--enable-keys")
            .then(|| hook::start(option(args, "--talk-keys")));
        let input = stdin(panel.smoke);
        let mut backlog = Vec::new();
        let mut loaded = false;
        let listener = SetWinEventHook(
            EVENT_SYSTEM_FOREGROUND,
            EVENT_SYSTEM_FOREGROUND,
            None,
            Some(foreground),
            0,
            0,
            WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS,
        );
        let hwnd = panel.host.input;
        if SetTimer(Some(hwnd), 1, 16, None) == 0 || SetTimer(Some(hwnd), 2, 1000, None) == 0 {
            return Err(windows_core::Error::from_thread().into());
        }
        let start = Instant::now();
        let mut msg = MSG::default();
        'pump: loop {
            match GetMessageW(&mut msg, None, 0, 0).0 {
                -1 => return Err(windows_core::Error::from_thread().into()),
                0 => break,
                _ => (),
            }
            if msg.hwnd == hwnd
                && panel.host.composition.is_some()
                && ((WM_MOUSEFIRST..=WM_MOUSELAST).contains(&msg.message)
                    || msg.message == COREWEBVIEW2_MOUSE_EVENT_KIND_LEAVE.0 as u32)
            {
                if msg.message == WM_LBUTTONDOWN && panel.keys && GetForegroundWindow() != hwnd {
                    let _ = SetForegroundWindow(hwnd);
                    let _ = panel
                        .host
                        .controller
                        .MoveFocus(COREWEBVIEW2_MOVE_FOCUS_REASON_PROGRAMMATIC);
                }
                panel.host.mouse(&msg)?;
                continue;
            }
            let _ = TranslateMessage(&msg);
            DispatchMessageW(&msg);
            if msg.hwnd != hwnd || msg.message != WM_TIMER {
                continue;
            }
            if RESIZE.replace(false) {
                panel.resize()?;
            } else if panel
                .return_home
                .is_some_and(|(at, _)| Instant::now() >= at)
            {
                panel.place()?;
            }
            if msg.wParam.0 == 2 || FOLLOW.replace(false) || panel.pending.is_some() {
                panel.follow()?;
            }
            for event in rx.try_iter() {
                match event {
                    Message::Loaded(ok) => {
                        loaded = ok;
                        if ok {
                            emit(
                                json!({"type":"ready","url":url,"active":GetForegroundWindow()==hwnd,
                                "ignoresMouseEvents":!panel.interactive,"isOpaque":false}),
                            );
                        } else {
                            return Err("The presence page failed to load.".into());
                        }
                    }
                    Message::Panel(state) => {
                        let resize = ["open", "viewer", "minWidth", "minHeight"]
                            .iter()
                            .any(|&k| state[k] != panel.state[k]);
                        panel.focus(state["keys"].as_bool().unwrap_or(state["open"] == true))?;
                        let reposition = state["stage"] != panel.state["stage"];
                        panel.dust.stage = state["stage"].as_array().and_then(|values| {
                            let [x, y, scale] = values.as_slice() else {
                                return None;
                            };
                            Some((
                                x.as_f64()?.clamp(-10000., 10000.) as f32,
                                y.as_f64()?.clamp(-10000., 10000.) as f32,
                                scale.as_f64()?.clamp(0.1, 4.) as f32,
                            ))
                        });
                        panel.state = state;
                        if resize && panel.dock.is_none() {
                            panel.place()?;
                        } else {
                            panel.watch_answer()?;
                            if reposition {
                                panel.dust.position(&panel.host, panel.width, panel.dpi)?;
                            }
                        }
                    }
                    Message::Drag(dx, dy) => {
                        if panel.dock.is_none() {
                            let (x, y) = panel.drag.unwrap_or_default();
                            panel.drag = Some((x + dx, y + dy));
                            panel.return_home = None;
                            panel.pending = None;
                            panel.place()?;
                        }
                    }
                    Message::DragEnd => {
                        if let Some(start) = panel.drag {
                            panel.return_home =
                                Some((Instant::now() + Duration::from_secs(4), start));
                        }
                    }
                    Message::Url(url) => native::open(&url),
                    Message::Copy(text) => {
                        if let Err(e) = native::copy(hwnd, &text) {
                            eprintln!("Clipboard error. {e}");
                        }
                    }
                    Message::Emit(row) => emit(row),
                    Message::Engine(id, body) => {
                        let result =
                            panel
                                .dust
                                .command(&panel.host, &body, panel.width, panel.dpi)?;
                        panel.host.post(json!({"id":id,"result":result}))?;
                    }
                }
            }
            for body in input.try_iter() {
                if body["quit"] == true {
                    break 'pump;
                }
                let kind = body["event"].as_str().unwrap_or("state");
                if kind == "talk_keys" {
                    if let Some(tx) = &key_tx {
                        let _ = tx.send(hook::Event::Arm(body["keys"].clone()));
                    }
                    continue;
                }
                if kind == "panel" {
                    if let Some(command) = PanelCommand::parse(&body) {
                        panel.apply_dock(command)?;
                    }
                    continue;
                }
                let overlay = body.get("overlay").unwrap_or(&body);
                if let Some(screen) = overlay.get("companion_screen") {
                    panel.companion = screen
                        .as_str()
                        .filter(|s| !s.is_empty() && *s != "off")
                        .map(str::to_owned);
                    panel.pending = None;
                    if panel.dock.is_none() {
                        panel.follow()?;
                        panel.place()?;
                    }
                }
                if kind == "overlay"
                    && let Some(state) = body["overlay"]["state"].as_str()
                {
                    panel.at_rest = matches!(state, "ready" | "hidden" | "result" | "error")
                        || state == "thinking" && body["overlay"]["quiet"] == true;
                }
                backlog.push(json!({"event":kind,"body":body}));
            }
            if loaded {
                if DISMISS.replace(false) {
                    panel.host.post(json!({"closeAnswer":true}))?;
                }
                for value in backlog.drain(..) {
                    panel.host.post(value)?;
                }
            }
            panel.pointer();
            if msg.wParam.0 == 1 {
                panel.dust.tick(&panel.host)?;
            }
            if smoke.is_some_and(|limit| start.elapsed() >= limit) {
                smoke_report(&panel, loaded)?;
                break;
            }
        }
        panel.focus(false)?;
        if !listener.is_invalid() {
            let _ = UnhookWinEvent(listener);
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn panel_width_and_work_area() {
        let work = [-2400, -200, 0, 1100];
        assert_eq!(dock_geometry(work, 96, Some(0)).0, 280);
        assert_eq!(dock_geometry(work, 96, Some(999)).0, 480);
        assert_eq!(
            dock_geometry(work, 144, None),
            (360, [-540, -200, 540, 1300])
        );
        assert_eq!(
            dock_geometry([-1850, -500, -350, 500], 144, Some(480)),
            (300, [-800, -500, 450, 1000])
        );
        assert_eq!(dock_geometry([0, 0, 800, 600], 96, Some(0)).0, 240);
        assert_eq!(dock_geometry([0, 0, 2, 1], 96, None).0, 1);
    }

    #[test]
    fn outside_click_excludes_all_scaled_hits() {
        let mut state =
            json!({"open":true,"hits":[[90,76,148,68],[250,90,64,28],[16,228,900,400]]});
        let rects = hit_rects(&state, -1800, -500, 1.5);
        let inside = |x, y| rects.iter().any(|&rect| contains(rect, x, y));
        // Inside the floating answer card.
        assert!(inside(-1776, -158));
        // Inside #swarm-hit and #stop: must not trigger outside dismissal mid-click.
        assert!(inside(-1600, -370));
        assert!(inside(-1400, -350));
        // Truly outside all interactive hit regions.
        assert!(!inside(-1777, -158));
        assert!(!inside(-426, -158));
        assert!(!inside(-1790, -490));
        state["docked"] = json!(true);
        assert!(hit_rects(&state, 0, 0, 1.).is_empty());
        state["docked"] = json!(false);
        state["open"] = json!(false);
        assert!(hit_rects(&state, 0, 0, 1.).is_empty());
    }
}
