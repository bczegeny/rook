use crate::{Result, emit};
use serde_json::{Value, json};
use std::io;

const MODIFIERS: [u32; 8] = [0xa0, 0xa1, 0xa2, 0xa3, 0xa4, 0xa5, 0x5b, 0x5c];

fn code(name: &str) -> Option<u32> {
    Some(match name {
        "RightCtrl" => 0xa3,
        "RightAlt" => 0xa5,
        "RightShift" => 0xa1,
        "RightMeta" => 0x5c,
        _ => 0x7c + (13..=24).position(|n| name == format!("F{n}"))? as u32,
    })
}

#[derive(Clone, Copy, PartialEq)]
enum State {
    Idle,
    Pending,
    Talking,
    Chord,
}

#[derive(Clone)]
struct TalkKeyMachine {
    key: String,
    vk: u32,
    state: State,
    start: f64,
    missing_since: Option<f64>,
}

impl TalkKeyMachine {
    fn new(key: &str) -> Option<Self> {
        Some(Self {
            key: key.into(),
            vk: code(key)?,
            state: State::Idle,
            start: 0.,
            missing_since: None,
        })
    }

    fn down(&self) -> Value {
        json!({"type":"talk_key","action":"down","key":self.key,"ts":self.start})
    }

    fn cancel(&mut self, ts: f64, out: &mut Vec<Value>) {
        if self.state == State::Talking {
            out.push(json!({"type":"talk_key","action":"chord_cancel","key":self.key,"ts":ts}));
        }
        if self.state != State::Idle {
            self.state = State::Chord;
        }
    }

    fn input(&mut self, vk: u32, down: bool, other_mod: bool, ts: f64, out: &mut Vec<Value>) {
        if vk != self.vk {
            if down || MODIFIERS.contains(&vk) {
                self.cancel(ts, out);
            }
        } else if down {
            if self.state != State::Idle {
                return;
            }
            self.start = ts;
            self.state = if other_mod {
                State::Chord
            } else if MODIFIERS.contains(&vk) {
                State::Pending
            } else {
                out.push(self.down());
                State::Talking
            };
        } else {
            if self.state == State::Pending {
                out.push(self.down());
            }
            if matches!(self.state, State::Talking | State::Pending) {
                out.push(json!({"type":"talk_key","action":"up","key":self.key,
                    "ts":ts,"held":(ts-self.start).max(0.)}));
            }
            self.state = State::Idle;
        }
    }
}

struct Keys(Vec<TalkKeyMachine>);

impl Keys {
    fn new(csv: Option<&str>) -> Self {
        let mut keys = Self(vec![TalkKeyMachine::new("RightCtrl").unwrap()]);
        if let Some(csv) = csv {
            let names = csv
                .split(',')
                .map(str::trim)
                .filter(|s| !s.is_empty())
                .collect::<Vec<_>>();
            keys.arm(&json!(names), 0.).into_iter().for_each(emit);
        }
        keys
    }

    fn names(&self) -> Vec<&str> {
        self.0.iter().map(|m| m.key.as_str()).collect()
    }

    fn arm(&mut self, keys: &Value, ts: f64) -> Vec<Value> {
        for m in &mut self.0 {
            m.missing_since = None;
        }
        let mut next = Vec::new();
        let valid = keys.as_array().is_some_and(|items| {
            !items.is_empty()
                && items.iter().all(|key| {
                    let Some(m) = key.as_str().and_then(TalkKeyMachine::new) else {
                        return false;
                    };
                    if !next.iter().any(|k: &TalkKeyMachine| k.vk == m.vk) {
                        next.push(self.0.iter().find(|k| k.vk == m.vk).cloned().unwrap_or(m));
                    }
                    true
                })
        });
        if !valid {
            return vec![json!({"type":"talk_keys_refused","keys":self.names(),
                "reason":"Choose at least one right modifier or a function key from F13 through F24."})];
        }
        let mut out = Vec::new();
        for m in &mut self.0 {
            if !next.iter().any(|k| k.vk == m.vk) {
                m.cancel(ts, &mut out);
            }
        }
        self.0 = next;
        out.push(json!({"type":"talk_keys_armed","keys":self.names()}));
        out
    }

    fn input(&mut self, vk: u32, down: bool, other_mod: bool, ts: f64) -> Vec<Value> {
        let mut out = Vec::new();
        for m in &mut self.0 {
            m.missing_since = None;
            m.input(vk, down, other_mod, ts, &mut out);
        }
        out
    }

    fn resync(&mut self, ts: f64, held: impl Fn(u32) -> bool) -> Vec<Value> {
        let mut out = Vec::new();
        for m in &mut self.0 {
            if m.state == State::Idle || held(m.vk) {
                m.missing_since = None;
            } else if ts >= *m.missing_since.get_or_insert(ts) + 0.250 {
                m.cancel(ts, &mut out);
                m.state = State::Idle;
                m.missing_since = None;
            }
        }
        out
    }

    fn tick_settle(&mut self, ts: f64) -> Vec<Value> {
        let mut out = Vec::new();
        for m in &mut self.0 {
            if m.state == State::Pending && ts >= m.start + 0.150 {
                m.state = State::Talking;
                out.push(m.down());
            }
        }
        out
    }
}

pub fn test_keys(csv: Option<&str>) -> Result {
    let mut keys = Keys::new(csv);
    let mut modifiers = Vec::new();
    for line in io::stdin().lines() {
        let Ok(v) = serde_json::from_str::<Value>(&line?) else {
            continue;
        };
        let ts = v["ts"].as_f64().unwrap_or_default();
        let vk = v["keyCode"].as_u64().unwrap_or_default() as u32;
        let event = v["event"].as_str().unwrap_or_default();
        let out = match event {
            "talk_keys" | "reenabled" => {
                let held = |k: u32| {
                    v["keysDown"]
                        .as_array()
                        .is_some_and(|a| a.contains(&json!(k)))
                };
                if event == "reenabled" || v["keysDown"].is_array() {
                    modifiers = MODIFIERS.into_iter().filter(|&k| held(k)).collect();
                }
                if event == "talk_keys" {
                    keys.arm(&v["keys"], ts)
                } else {
                    keys.resync(ts, held)
                }
            }
            "tick" => keys.tick_settle(ts),
            "keyDown" | "keyUp" | "flags" if v["autorepeat"] != true => {
                let down = event == "keyDown" || event == "flags" && !modifiers.contains(&vk);
                modifiers.retain(|&k| k != vk);
                let other = !modifiers.is_empty()
                    || v["down"].as_array().is_some_and(|list| {
                        list.iter().any(|s| {
                            !matches!(
                                (vk, s.as_str()),
                                (0xa3, Some("Control"))
                                    | (0xa5, Some("Option"))
                                    | (0xa1, Some("Shift"))
                                    | (0x5c, Some("Command"))
                            )
                        })
                    });
                if down && MODIFIERS.contains(&vk) {
                    modifiers.push(vk);
                }
                keys.input(vk, down, other, ts)
            }
            _ => continue,
        };
        out.into_iter().for_each(emit);
    }
    Ok(())
}

#[cfg(windows)]
pub mod hook {
    use super::*;
    use std::{cell::OnceCell, sync::mpsc, thread, time::Duration};
    use windows::Win32::{
        Foundation::*,
        System::{LibraryLoader::GetModuleHandleW, SystemInformation::GetTickCount64},
        UI::{Input::KeyboardAndMouse::GetAsyncKeyState, WindowsAndMessaging::*},
    };

    pub enum Event {
        Arm(Value),
        Key(u32, bool, bool, f64),
    }
    thread_local! { static TX: OnceCell<mpsc::Sender<Event>> = const { OnceCell::new() }; }
    fn now() -> f64 {
        unsafe { GetTickCount64() as f64 / 1000. }
    }
    fn held(vk: u32) -> bool {
        unsafe { GetAsyncKeyState(vk as i32) < 0 }
    }

    unsafe extern "system" fn callback(n: i32, w: WPARAM, l: LPARAM) -> LRESULT {
        unsafe {
            if n == HC_ACTION as i32 {
                let vk = (*(l.0 as *const KBDLLHOOKSTRUCT)).vkCode;
                let down = matches!(w.0 as u32, WM_KEYDOWN | WM_SYSKEYDOWN);
                let other = down && MODIFIERS.iter().any(|&k| k != vk && held(k));
                TX.with(|tx| {
                    if let Some(tx) = tx.get() {
                        let _ = tx.send(Event::Key(vk, down, other, now()));
                    }
                });
            }
            CallNextHookEx(None, n, w, l)
        }
    }

    pub fn start(csv: Option<&str>) -> mpsc::Sender<Event> {
        let mut keys = Keys::new(csv);
        let names = json!(keys.names());
        let (tx, rx) = mpsc::channel();
        let sender = tx.clone();
        thread::spawn(move || unsafe {
            TX.with(|slot| {
                let _ = slot.set(sender);
            });
            let module = GetModuleHandleW(None).ok().map(Into::into);
            match SetWindowsHookExW(WH_KEYBOARD_LL, Some(callback), module, 0) {
                Ok(hook) => {
                    emit(json!({"type":"keys_ready","keys":names}));
                    let mut msg = MSG::default();
                    while GetMessageW(&mut msg, None, 0, 0).0 > 0 {
                        DispatchMessageW(&msg);
                    }
                    let _ = UnhookWindowsHookEx(hook);
                }
                Err(e) => emit(json!({"type":"keys_unavailable","reason":e.to_string()})),
            }
        });
        thread::spawn(move || {
            let mut next_poll = now() + 0.250;
            loop {
                let first = match rx.recv_timeout(Duration::from_millis(10)) {
                    Ok(event) => Some(event),
                    Err(mpsc::RecvTimeoutError::Timeout) => None,
                    Err(_) => break,
                };
                for event in first.into_iter().chain(rx.try_iter()) {
                    let out = match event {
                        Event::Key(vk, down, other, ts) => keys.input(vk, down, other, ts),
                        Event::Arm(list) => keys.arm(&list, now()),
                    };
                    out.into_iter().for_each(emit);
                    keys.tick_settle(now()).into_iter().for_each(emit);
                }
                let ts = now();
                keys.tick_settle(ts).into_iter().for_each(emit);
                if ts >= next_poll {
                    next_poll = ts + 0.250;
                    keys.resync(ts, held).into_iter().for_each(emit);
                }
            }
        });
        tx
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn hold_and_tap() {
        let mut k = Keys::new(None);
        assert!(k.input(0xa3, true, false, 1.).is_empty());
        assert!(k.tick_settle(1.149).is_empty());
        assert_eq!(k.tick_settle(1.15)[0]["ts"], 1.);
        assert_eq!(k.input(0xa3, false, false, 2.)[0]["held"], 1.);
        k.input(0xa3, true, false, 3.);
        let tap = k.input(0xa3, false, false, 3.05);
        assert_eq!(tap[0]["action"], "down");
        assert_eq!(tap[1]["action"], "up");
    }
    #[test]
    fn chord_before_and_after_settle() {
        let mut k = Keys::new(None);
        k.input(0xa3, true, false, 0.);
        assert!(k.input(65, true, true, 0.1).is_empty());
        assert!(k.input(0xa3, false, false, 0.2).is_empty());
        k.input(0xa3, true, false, 1.);
        k.tick_settle(1.2);
        assert_eq!(k.input(0xa2, true, true, 1.3)[0]["action"], "chord_cancel");
        assert!(k.input(0xa3, false, false, 1.4).is_empty());
        assert!(k.input(0xa3, true, true, 2.).is_empty());
        assert!(k.input(0xa3, false, false, 2.1).is_empty());
    }
    #[test]
    fn settle_during_continuous_input() {
        let mut k = Keys::new(None);
        k.input(0xa3, true, false, 0.);
        for i in 1..=32 {
            let ts = i as f64 / 200.;
            assert!(k.input(65, false, false, ts).is_empty());
            let out = k.tick_settle(ts);
            if i == 30 {
                assert_eq!(out[0]["action"], "down");
            } else {
                assert!(out.is_empty());
            }
        }
    }

    #[test]
    fn clean_release_beats_a_transient_poll() {
        let mut k = Keys::new(None);
        k.input(0xa3, true, false, 0.);
        k.tick_settle(0.15);
        assert!(k.resync(0.25, |_| false).is_empty());
        assert_eq!(k.input(0xa3, false, false, 0.26)[0]["action"], "up");
        assert!(k.resync(0.5, |_| false).is_empty());
    }

    #[test]
    fn stuck_key_needs_an_uninterrupted_grace_period() {
        let mut k = Keys::new(None);
        k.input(0xa3, true, false, 0.);
        k.tick_settle(0.15);
        assert!(k.resync(0.25, |_| false).is_empty());
        k.input(65, false, false, 0.3);
        assert!(k.resync(0.5, |_| false).is_empty());
        assert!(k.resync(0.74, |_| false).is_empty());
        assert_eq!(k.resync(0.75, |_| false)[0]["action"], "chord_cancel");
        assert!(k.resync(1., |_| false).is_empty());
        assert!(k.input(0xa3, false, false, 1.1).is_empty());
    }

    #[test]
    fn resync_and_rearm() {
        let mut k = Keys::new(None);
        k.input(0xa3, true, false, 0.);
        assert!(k.resync(0.2, |_| false).is_empty());
        k.arm(&json!(["F13", "F13", "F24"]), 1.);
        assert_eq!(k.input(0x7c, true, false, 1.)[0]["action"], "down");
        assert!(k.input(0x7c, true, false, 1.1).is_empty());
        for invalid in [
            json!([]),
            json!(["F12"]),
            json!(["RightAlt", null]),
            json!(["F25"]),
        ] {
            assert_eq!(k.arm(&invalid, 1.1)[0]["type"], "talk_keys_refused");
        }
        assert_eq!(k.names(), ["F13", "F24"]);
        assert!(k.resync(1.2, |_| false).is_empty());
        assert_eq!(k.resync(1.45, |_| false)[0]["action"], "chord_cancel");
        assert!(k.input(0x7c, false, false, 1.5).is_empty());
        k.input(0x87, true, false, 2.);
        assert_eq!(
            k.arm(&json!(["RightAlt", "RightShift", "RightMeta"]), 2.1)[0]["action"],
            "chord_cancel"
        );
    }
}
