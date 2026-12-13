use crate::{Result, emit};
use serde_json::json;
use std::{
    collections::{HashMap, HashSet},
    path::Path,
    sync::mpsc,
};
use windows::Win32::{
    Foundation::CloseHandle,
    Media::Audio::*,
    System::{Com::*, Threading::*},
};
use windows_core::{
    AgileReference, BOOL, GUID, Interface, PCWSTR, PWSTR, Ref, Result as ComResult, implement,
};

pub fn executable(pid: u32) -> String {
    unsafe {
        let Ok(process) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) else {
            return String::new();
        };
        let mut path = vec![0u16; 32768];
        let mut len = path.len() as u32;
        let result = QueryFullProcessImageNameW(
            process,
            PROCESS_NAME_WIN32,
            PWSTR(path.as_mut_ptr()),
            &mut len,
        );
        let _ = CloseHandle(process);
        if result.is_err() {
            return String::new();
        }
        Path::new(&String::from_utf16_lossy(&path[..len as usize]))
            .file_name()
            .unwrap_or_default()
            .to_string_lossy()
            .into_owned()
    }
}

fn identity(session: &IAudioSessionControl2) -> ComResult<(String, u64)> {
    unsafe {
        let raw = session.GetSessionInstanceIdentifier()?;
        let name = raw.to_string();
        CoTaskMemFree(Some(raw.0.cast()));
        let name = name?;
        // FNV-1a stays stable across helper invocations.
        let index = name.bytes().fold(0xcbf29ce484222325u64, |h, b| {
            (h ^ b as u64).wrapping_mul(0x100000001b3)
        });
        Ok((name, index))
    }
}

fn sessions(manager: &IAudioSessionManager2) -> ComResult<Vec<IAudioSessionControl2>> {
    unsafe {
        let list = manager.GetSessionEnumerator()?;
        Ok((0..list.GetCount()?)
            .filter_map(|i| list.GetSession(i).and_then(|s| s.cast()).ok())
            .collect())
    }
}

pub fn run(args: &[String]) -> Result {
    let capture = args == ["capture-sessions"];
    unsafe {
        let devices: IMMDeviceEnumerator = CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)?;
        let mut available = Vec::new();
        if capture {
            let mut queried = false;
            for role in [eMultimedia, eCommunications] {
                if let Ok(endpoint) = devices.GetDefaultAudioEndpoint(eCapture, role)
                    && let Ok(manager) =
                        endpoint.Activate::<IAudioSessionManager2>(CLSCTX_ALL, None)
                    && let Ok(list) = sessions(&manager)
                {
                    queried = true;
                    available.extend(list);
                }
            }
            if !queried {
                return Err("No capture audio endpoint available.".into());
            }
        } else {
            let endpoint = devices.GetDefaultAudioEndpoint(eRender, eMultimedia)?;
            let manager: IAudioSessionManager2 = endpoint.Activate(CLSCTX_ALL, None)?;
            if args == ["watch"] {
                return watch(manager);
            }
            available = sessions(&manager)?;
        }
        let change = match args {
            [action, index, level] if action == "set-volume" => {
                let level: u32 = level.parse()?;
                if level > 65536 {
                    return Err("Volume exceeds 65536.".into());
                }
                Some((index.parse::<u64>()?, level as f32 / 65536.))
            }
            _ if capture || args == ["sessions"] => None,
            _ => return Err("Unknown audio command.".into()),
        };
        let mut rows = Vec::new();
        let mut seen = HashSet::new();
        for session in available {
            let Ok(state) = session.GetState() else {
                continue;
            };
            if state == AudioSessionStateExpired || capture && state != AudioSessionStateActive {
                continue;
            }
            let Ok((session_id, index)) = identity(&session) else {
                continue;
            };
            if capture && !seen.insert(session_id.clone()) {
                continue;
            }
            if let Some((wanted, level)) = change {
                if wanted == index {
                    session
                        .cast::<ISimpleAudioVolume>()?
                        .SetMasterVolume(level, std::ptr::null())?;
                    return Ok(());
                }
                continue;
            }
            let Ok(pid) = session.GetProcessId() else {
                continue;
            };
            let binary = executable(pid);
            let app = Path::new(&binary)
                .file_stem()
                .unwrap_or_default()
                .to_string_lossy();
            let mut row = json!({"session_id":session_id,"index":index,"pid":pid,"binary":binary,"app":app,
                "corked":state != AudioSessionStateActive});
            if capture {
                let caller = match app.to_ascii_lowercase().as_str() {
                    "ms-teams" => "Teams",
                    "msedge" => "Edge",
                    _ => &app,
                };
                row["properties"] = json!({"application.process.id":pid.to_string(),
                    "application.name":caller,"application.process.binary":binary});
            } else {
                let volume: ISimpleAudioVolume = session.cast()?;
                row["mute"] = json!(volume.GetMute()?.as_bool());
                row["volumes"] = json!([(volume.GetMasterVolume()? * 65536.).round() as u32]);
                row["media"] = json!("");
                row["title"] = json!("");
                row["node"] = json!(session_id);
                row["passive"] = json!(false);
                row["virtual"] = json!(false);
            }
            rows.push(row);
        }
        if change.is_some() {
            return Err("The audio session ended.".into());
        }
        emit(rows.into());
    }
    Ok(())
}

#[implement(IAudioSessionEvents, IAudioSessionNotification)]
struct Changes(mpsc::Sender<Option<AgileReference<IAudioSessionControl>>>);

impl IAudioSessionNotification_Impl for Changes_Impl {
    fn OnSessionCreated(&self, session: Ref<IAudioSessionControl>) -> ComResult<()> {
        // A new session can precede its entry in the endpoint enumerator.
        let _ = self.0.send(Some(AgileReference::new(session.ok()?)?));
        Ok(())
    }
}

impl IAudioSessionEvents_Impl for Changes_Impl {
    fn OnSimpleVolumeChanged(&self, _: f32, _: BOOL, _: *const GUID) -> ComResult<()> {
        let _ = self.0.send(None);
        Ok(())
    }
    fn OnStateChanged(&self, _: AudioSessionState) -> ComResult<()> {
        let _ = self.0.send(None);
        Ok(())
    }
    fn OnSessionDisconnected(&self, _: AudioSessionDisconnectReason) -> ComResult<()> {
        let _ = self.0.send(None);
        Ok(())
    }
    fn OnChannelVolumeChanged(
        &self,
        _: u32,
        _: *const f32,
        _: u32,
        _: *const GUID,
    ) -> ComResult<()> {
        let _ = self.0.send(None);
        Ok(())
    }
    fn OnDisplayNameChanged(&self, _: &PCWSTR, _: *const GUID) -> ComResult<()> {
        Ok(())
    }
    fn OnIconPathChanged(&self, _: &PCWSTR, _: *const GUID) -> ComResult<()> {
        Ok(())
    }
    fn OnGroupingParamChanged(&self, _: *const GUID, _: *const GUID) -> ComResult<()> {
        Ok(())
    }
}

fn watch(manager: IAudioSessionManager2) -> Result {
    let (tx, rx) = mpsc::channel();
    let created: IAudioSessionNotification = Changes(tx).into();
    let changes: IAudioSessionEvents = created.cast()?;
    let mut subscribed: HashMap<String, IAudioSessionControl2> = HashMap::new();
    unsafe {
        manager.RegisterSessionNotification(&created)?;
        let mut pending = sessions(&manager)?;
        loop {
            for session in pending.drain(..) {
                if session
                    .GetState()
                    .is_ok_and(|s| s != AudioSessionStateExpired)
                    && let Ok((id, _)) = identity(&session)
                    && let std::collections::hash_map::Entry::Vacant(entry) = subscribed.entry(id)
                    && session.RegisterAudioSessionNotification(&changes).is_ok()
                {
                    entry.insert(session);
                }
            }
            let kind = if let Some(session) = rx.recv()? {
                let Ok(session) = session.resolve().and_then(|s| s.cast()) else {
                    continue;
                };
                pending.push(session);
                "new"
            } else {
                subscribed.retain(|_, session| {
                    let keep = session
                        .GetState()
                        .is_ok_and(|s| s != AudioSessionStateExpired);
                    if !keep {
                        let _ = session.UnregisterAudioSessionNotification(&changes);
                    }
                    keep
                });
                "change"
            };
            // The desktop watcher also recognizes pactl's event text.
            emit(
                json!({"type":"sink-input","action":kind,"event":format!("Event '{kind}' on sink-input")}),
            );
        }
    }
}
