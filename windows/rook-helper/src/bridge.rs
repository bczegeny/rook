use serde_json::{Value, json};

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
    let mut body = msg.get_mut("body")?.take();
    if !body.is_object() {
        return None;
    }
    match msg["channel"].as_str()? {
        "rookMetalEngine" => return Some(Message::Engine(msg["id"].as_u64()?, body)),
        "rookPanel" => (),
        _ => return None,
    }
    let action = body.as_object_mut()?.remove("action")?;
    Some(match action.as_str()? {
        "panel_state" => Message::Panel(body),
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
        "permission" | "interrupt" | "debug_replay" | "loop_click" | "answer_closed" => {
            body["type"] = action;
            Message::Emit(body)
        }
        _ => return None,
    })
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
        for action in [
            "permission",
            "interrupt",
            "debug_replay",
            "loop_click",
            "answer_closed",
        ] {
            assert_eq!(
                panel(json!({"action":action,"type":"talk_key","id":17})),
                Some(Message::Emit(json!({"type":action,"id":17})))
            );
        }
        assert!(panel(json!({"action":"talk_key"})).is_none());
        for url in ["file:///tmp/a", "javascript:alert(1)", "https://"] {
            assert!(panel(json!({"action":"open_url","url":url})).is_none());
        }
        assert!(web_url("https://example.org/hello"));
    }

    #[test]
    fn engine_reply_ids() {
        let body = json!({"cmd":"hit_test","x":32});
        let mut msg = json!({"channel":"rookMetalEngine","body":body});
        assert!(decode(EXPECTED, URL, msg.clone()).is_none());
        msg["id"] = json!(12);
        assert_eq!(decode(EXPECTED, URL, msg), Some(Message::Engine(12, body)));
        assert!(shim(EXPECTED).contains("pending.get(data.id)"));
    }
}
