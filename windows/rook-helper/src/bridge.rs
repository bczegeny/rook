use serde_json::{Value, json};

// main.rs only includes the native panel on Windows. Run its geometry tests on other hosts too.
#[cfg(all(test, not(windows)))]
#[path = "panel.rs"]
mod panel;

#[derive(Debug, PartialEq)]
pub struct PanelCommand {
    pub revision: u64,
    pub open: bool,
    pub width: Option<i32>,
    pub demo: String,
}

impl PanelCommand {
    pub fn parse(body: &Value) -> Option<Self> {
        if body["event"] != "panel" {
            return None;
        }
        Some(Self {
            revision: body["revision"].as_u64()?,
            open: body["open"].as_bool()?,
            width: match &body["width"] {
                Value::Null => None,
                width => Some(i32::try_from(width.as_i64()?).ok()?),
            },
            demo: body["demo"].as_str()?.to_owned(),
        })
    }

    pub fn applied(&self, width: i32, monitor: &str) -> Value {
        json!({"event":"panel_applied","revision":self.revision,"open":self.open,
               "width":width,"monitor":monitor,"demo":self.demo})
    }
}

pub fn origin(url: &str) -> Option<&str> {
    let (authority, path) = url.strip_prefix("http://127.0.0.1:")?.split_once('/')?;
    let port = authority.parse::<u16>().ok()?;
    if port == 0
        || port.to_string() != authority
        || path.split(['?', '#']).next()? != "presence"
        || url.chars().any(char::is_control)
    {
        return None;
    }
    Some(&url[..url.len() - path.len() - 1])
}

fn web_url(url: &str) -> bool {
    let Some((scheme, rest)) = url.split_once("://") else {
        return false;
    };
    matches!(scheme.to_ascii_lowercase().as_str(), "http" | "https")
        && !rest.starts_with(['/', '?', '#'])
        && !rest.is_empty()
        && !url
            .chars()
            .any(|c| c.is_control() || c.is_whitespace() || c == '\\')
}

#[derive(Debug, PartialEq)]
pub enum Message {
    Panel(Value),
    Drag(f64, f64),
    DragEnd,
    Url(String),
    Copy(String),
    Emit(Value),
    Engine(u64, Value),
    #[cfg(windows)]
    Loaded(bool),
}

fn decode(expected: &str, source: &str, mut msg: Value) -> Option<Message> {
    if origin(source)? != expected {
        return None;
    }
    let body = msg.get_mut("body")?.take();
    if !body.is_object() {
        return None;
    }
    match msg["channel"].as_str()? {
        "rookMetalEngine" => return Some(Message::Engine(msg["id"].as_u64()?, body)),
        "rookPanel" => (),
        _ => return None,
    }
    let action = body["action"].as_str()?;
    Some(match action {
        "panel_state" if body.get("docked").is_none_or(Value::is_boolean) => Message::Panel(body),
        "drag" if body.as_object()?.len() == 3 => {
            Message::Drag(body["dx"].as_f64()?, body["dy"].as_f64()?)
        }
        "drag_end" if body.as_object()?.len() == 1 => Message::DragEnd,
        "open_url" => {
            let url = body["url"].as_str()?;
            if !web_url(url) {
                return None;
            }
            Message::Url(url.into())
        }
        "copy_text" => Message::Copy(body["text"].as_str()?.to_owned()),
        "typed" => {
            let text = body["text"].as_str().unwrap_or_default();
            let images = body["images"]
                .as_array()
                .map(Vec::as_slice)
                .unwrap_or_default();
            if text.is_empty() && images.is_empty() {
                return None;
            }
            Message::Emit(json!({"type":"typed","text":text,"images":images}))
        }
        _ => return panel_event(action, &body).map(Message::Emit),
    })
}

fn panel_event(action: &str, body: &Value) -> Option<Value> {
    let mut event = json!({"event":action});
    let media = match (body.get("media_id"), body.get("path")) {
        (Some(id), None) => id.as_str().is_some_and(|id| {
            id.len() == 24
                && id
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_'))
        }),
        (None, Some(path)) => path.as_str().is_some_and(|path| !path.is_empty()),
        _ => false,
    };
    let fields: &[&str] = match action {
        "permission"
            if !body["card"].as_str()?.is_empty()
                && body["allow"].is_boolean()
                && body["answers"].as_object()?.values().all(Value::is_string) =>
        {
            &["card", "allow", "answers"]
        }
        "interrupt" | "panel_close" => &[],
        "debug_replay" if body.get("shift").is_none_or(|v| v == true) => {
            event["shift"] = json!(true);
            &["shift"]
        }
        "loop_click" if body["shift"].is_boolean() => &["shift"],
        "answer_closed" if body["answer"].is_string() && body["newest"].is_boolean() => {
            &["answer", "newest"]
        }
        "shown"
            if media
                && matches!(body["kind"].as_str()?, "image" | "animation" | "video")
                && (1..=u32::MAX as u64).contains(&body["width"].as_u64()?)
                && (1..=u32::MAX as u64).contains(&body["height"].as_u64()?) =>
        {
            &["media_id", "path", "kind", "width", "height"]
        }
        "closed" if media && body["why"].is_string() => &["media_id", "path", "why"],
        "show_error" if media && body["error"].is_string() => &["media_id", "path", "error"],
        "open_media" if media => &["media_id", "path"],
        "rendered"
            if !body["id"].as_str()?.is_empty()
                && body["ok"].is_boolean()
                && body.get("said").is_none_or(Value::is_string)
                && body.get("error").is_none_or(Value::is_string)
                && body.get("errors").is_none_or(|v| {
                    v.as_array().is_some_and(|a| a.iter().all(Value::is_string))
                }) =>
        {
            &["id", "ok", "said", "error", "errors"]
        }
        _ => return None,
    };
    for (key, value) in body.as_object()? {
        if key != "action" {
            if !fields.contains(&key.as_str()) {
                return None;
            }
            event[key] = value.clone();
        }
    }
    Some(event)
}

fn shim(expected: &str) -> String {
    r#"(() => {
        if (window !== top || location.origin !== ORIGIN || location.pathname !== "/presence") return;
        const web = window.chrome.webview, pending = new Map();
        let next = 0;
        web.addEventListener("message", ({data}) => {
            if (data.id !== undefined) {
                pending.get(data.id)?.(data.result);
                pending.delete(data.id);
            } else if (data.layout) window.RookPresence?._onMetalLayout(data.layout);
            else if (data.failed) window.RookPresence?._metalFailed();
            else if (data.closeAnswer) window.rookPresenceHost?.closeAnswer();
            else if (data.clearHover) window.rookPresenceHost?.clearHover();
            else if (data.event === "panel_applied") window.rookPresenceHost?.setPanelDock(data);
            else if (data.event) window.rookPresenceHost?.apply(data.event, data.body);
        });
        window.webkit = {messageHandlers: {
            rookPanel: {postMessage: body => web.postMessage({channel:"rookPanel",body})},
            rookMetalEngine: {postMessage: body => new Promise(resolve => {
                const id = ++next;
                pending.set(id,resolve);
                web.postMessage({channel:"rookMetalEngine",id,body});
            })}
        }};
    })();"#.replace("ORIGIN",&json!(expected).to_string())
}
#[cfg(windows)]
pub mod native {
    use super::*;
    use crate::{Result, emit};
    use std::sync::mpsc::Sender;
    use webview2_com::{Microsoft::Web::WebView2::Win32::*, *};
    use windows::{
        Win32::{
            Foundation::*,
            System::{DataExchange::*, Memory::*, Ole::CF_UNICODETEXT},
            UI::{Shell::ShellExecuteW, WindowsAndMessaging::SW_SHOWNORMAL},
        },
        core::{HSTRING, Interface, PWSTR, w},
    };

    pub fn install(
        web: &ICoreWebView2,
        env: &ICoreWebView2Environment,
        url: &str,
        tx: Sender<Message>,
    ) -> Result {
        let expected = origin(url)
            .ok_or("Rook requires a loopback presence URL.")?
            .to_owned();
        let token = std::env::var("ROOK_PRESENCE_TOKEN").unwrap_or_default();
        if token.chars().any(char::is_control) {
            return Err("Invalid presence token.".into());
        }

        let headers = if token.is_empty() {
            String::new()
        } else {
            format!("X-Rook-Presence-Token: {token}")
        };
        let script = shim(&expected);
        let target = web.clone();
        AddScriptToExecuteOnDocumentCreatedCompletedHandler::wait_for_async_operation(
            Box::new(move |handler| unsafe {
                target
                    .AddScriptToExecuteOnDocumentCreated(&HSTRING::from(script), &handler)
                    .map_err(Into::into)
            }),
            Box::new(|result, _| result),
        )?;
        unsafe {
            let mut cookie = 0;
            let allowed = expected.clone();
            web.add_NavigationStarting(
                &NavigationStartingEventHandler::create(Box::new(move |_, args| {
                    if let Some(args) = args {
                        let mut ptr = PWSTR::null();
                        args.Uri(&mut ptr)?;
                        let uri = CoTaskMemPWSTR::from(ptr).to_string();
                        if origin(&uri) != Some(&allowed) {
                            args.SetCancel(true)?;
                            emit(json!({"type":"blocked_navigation","url":uri}));
                        }
                    }
                    Ok(())
                })),
                &mut cookie,
            )?;
            web.add_NewWindowRequested(
                &NewWindowRequestedEventHandler::create(Box::new(|_, args| {
                    if let Some(args) = args {
                        args.SetHandled(true)?;
                    }
                    Ok(())
                })),
                &mut cookie,
            )?;
            let messages = tx.clone();
            web.add_WebMessageReceived(
                &WebMessageReceivedEventHandler::create(Box::new(move |_, args| {
                    if let Some(args) = args {
                        let mut ptr = PWSTR::null();
                        args.Source(&mut ptr)?;
                        let source = CoTaskMemPWSTR::from(ptr).to_string();
                        args.WebMessageAsJson(&mut ptr)?;
                        let data = CoTaskMemPWSTR::from(ptr).to_string();
                        if let Ok(msg) = serde_json::from_str(&data)
                            && let Some(event) = decode(&expected, &source, msg)
                        {
                            let _ = messages.send(event);
                        }
                    }
                    Ok(())
                })),
                &mut cookie,
            )?;
            web.add_NavigationCompleted(
                &NavigationCompletedEventHandler::create(Box::new(move |_, args| {
                    let mut ok = windows_core::BOOL::default();
                    if let Some(args) = args {
                        args.IsSuccess(&mut ok)?;
                    }
                    let _ = tx.send(Message::Loaded(ok.as_bool()));
                    Ok(())
                })),
                &mut cookie,
            )?;
            let request = env
                .cast::<ICoreWebView2Environment2>()?
                .CreateWebResourceRequest(
                    &HSTRING::from(url),
                    w!("GET"),
                    None,
                    &HSTRING::from(headers),
                )?;
            web.cast::<ICoreWebView2_2>()?
                .NavigateWithWebResourceRequest(&request)?;
        }
        Ok(())
    }

    pub fn open(url: &str) {
        unsafe {
            ShellExecuteW(
                None,
                w!("open"),
                &HSTRING::from(url),
                None,
                None,
                SW_SHOWNORMAL,
            );
        }
    }

    pub fn copy(hwnd: HWND, text: &str) -> Result {
        if text.is_empty() {
            return Ok(());
        }
        let utf16: Vec<_> = text.encode_utf16().chain([0]).collect();
        unsafe {
            let memory = windows_core::Owned::new(GlobalAlloc(GMEM_MOVEABLE, utf16.len() * 2)?);
            let dest = GlobalLock(*memory).cast::<u16>();
            if dest.is_null() {
                return Err(windows_core::Error::from_thread().into());
            }
            dest.copy_from_nonoverlapping(utf16.as_ptr(), utf16.len());
            let _ = GlobalUnlock(*memory);
            OpenClipboard(Some(hwnd))?;
            let result = EmptyClipboard()
                .and_then(|_| SetClipboardData(CF_UNICODETEXT.0 as u32, Some(HANDLE(memory.0))));
            let _ = CloseClipboard();
            result?;
            std::mem::forget(memory);
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    const URL: &str = "http://127.0.0.1:4321/presence";
    const EXPECTED: &str = "http://127.0.0.1:4321";
    #[test]
    fn only_the_presence_page_on_the_exact_port_can_send() {
        assert_eq!(origin(URL), Some(EXPECTED));
        assert_eq!(origin(&format!("{URL}?pack=forge")), Some(EXPECTED));
        for url in [
            "http://localhost:4321/presence",
            "https://127.0.0.1:4321/presence",
            "http://127.0.0.1:4321@evil.org/presence",
            "http://127.0.0.1:4321/other",
            "http://127.0.0.1:43210/presence",
            "http://127.0.0.1:0/presence",
        ] {
            assert_eq!(
                decode(
                    EXPECTED,
                    url,
                    json!({"channel":"rookPanel","body":{"action":"interrupt"}})
                ),
                None
            );
        }
    }

    #[test]
    fn panel_actions() {
        let panel = |body: Value| decode(EXPECTED, URL, json!({"channel":"rookPanel","body":body}));
        assert_eq!(
            panel(json!({"action":"typed","text":"hi"})),
            Some(Message::Emit(
                json!({"type":"typed","text":"hi","images":[]})
            ))
        );
        assert!(panel(json!({"action":"typed"})).is_none());
        for (action, fields) in [
            (
                "permission",
                json!({"card":"A","allow":true,"answers":{"a":"b"}}),
            ),
            ("interrupt", json!({})),
            ("panel_close", json!({})),
            ("debug_replay", json!({"shift":true})),
            ("loop_click", json!({"shift":false})),
            ("answer_closed", json!({"answer":"a","newest":true})),
            (
                "shown",
                json!({"path":"a","kind":"image","width":1,"height":2}),
            ),
            ("closed", json!({"path":"a","why":"click"})),
            ("show_error", json!({"path":"a","error":"Failed."})),
            ("open_media", json!({"media_id":"012345678901234567890123"})),
            (
                "rendered",
                json!({"id":"1","ok":false,"errors":["Failed."]}),
            ),
        ] {
            let mut body = fields.clone();
            body["action"] = json!(action);
            let mut expected = fields;
            expected["event"] = json!(action);
            assert_eq!(panel(body.clone()), Some(Message::Emit(expected)));
            for extra in ["type", "event", "injected"] {
                let mut bad = body.clone();
                bad[extra] = json!("talk_key");
                assert!(panel(bad).is_none());
            }
            for field in body.as_object().unwrap().keys() {
                let mut bad = body.clone();
                bad[field] = Value::Null;
                assert!(panel(bad).is_none());
            }
        }
        assert_eq!(
            panel(json!({"action":"debug_replay"})),
            Some(Message::Emit(json!({"event":"debug_replay","shift":true})))
        );
        for bad in [
            json!({"action":"permission","card":"","allow":true,"answers":{}}),
            json!({"action":"permission","card":"a","allow":1,"answers":{}}),
            json!({"action":"permission","card":"a","allow":false,"answers":{"k":1}}),
            json!({"action":"debug_replay","shift":false}),
            json!({"action":"loop_click","shift":"false"}),
            json!({"action":"answer_closed","answer":"a"}),
            json!({"action":"rendered","id":"1","ok":true,"errors":[1]}),
        ] {
            assert!(panel(bad).is_none());
        }
        assert!(panel(json!({"action":"talk_key"})).is_none());
        for url in ["file:///tmp/a", "javascript:alert(1)", "https://"] {
            assert!(panel(json!({"action":"open_url","url":url})).is_none());
        }
        assert!(web_url("https://example.org/hello"));
    }

    #[test]
    fn panel_drag_and_dock_actions() {
        let panel = |body: Value| decode(EXPECTED, URL, json!({"channel":"rookPanel","body":body}));
        assert_eq!(
            panel(json!({"action":"drag","dx":-5,"dy":1.5})),
            Some(Message::Drag(-5., 1.5))
        );
        assert_eq!(panel(json!({"action":"drag_end"})), Some(Message::DragEnd));
        let state = json!({"action":"panel_state","open":false,"docked":true});
        assert_eq!(panel(state.clone()), Some(Message::Panel(state)));
        for bad in [
            json!({"action":"drag","dx":1}),
            json!({"action":"drag","dx":"1","dy":2}),
            json!({"action":"drag","dx":1,"dy":2,"event":"interrupt"}),
            json!({"action":"drag_end","dx":1}),
            json!({"action":"panel_state","docked":1}),
            json!({"action":"panel_applied"}),
        ] {
            assert!(panel(bad).is_none());
        }
    }

    #[test]
    fn panel_command_and_acknowledgement() {
        let mut body = json!({"event":"panel","revision":7,"open":true,"demo":"rest"});
        assert_eq!(PanelCommand::parse(&body).unwrap().width, None);
        body["width"] = json!(999);
        let command = PanelCommand::parse(&body).unwrap();
        assert_eq!(command.width, Some(999));
        assert_eq!(
            command.applied(480, "DISPLAY2"),
            json!({"event":"panel_applied",
            "revision":7,"open":true,"width":480,"monitor":"DISPLAY2","demo":"rest"})
        );
        for (key, value) in [
            ("event", json!("panel_close")),
            ("revision", json!(-1)),
            ("open", json!(1)),
            ("width", json!(i64::MAX)),
            ("demo", Value::Null),
        ] {
            let mut bad = body.clone();
            bad[key] = value;
            assert!(PanelCommand::parse(&bad).is_none());
        }
    }

    #[test]
    fn engine_reply_ids() {
        let body = json!({"cmd":"hit_test","x":32});
        let mut msg = json!({"channel":"rookMetalEngine","body":body});
        assert!(decode(EXPECTED, URL, msg.clone()).is_none());
        msg["id"] = json!(12);
        assert_eq!(decode(EXPECTED, URL, msg), Some(Message::Engine(12, body)));
        assert!(shim(EXPECTED).contains("pending.get(data.id)"));
        assert!(shim(EXPECTED).contains("data.clearHover"));
    }
}
