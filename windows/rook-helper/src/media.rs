use crate::{Result, emit};
use serde_json::json;
use windows::Media::Control::{
    GlobalSystemMediaTransportControlsSessionManager as Manager,
    GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status,
};

pub fn run(args: &[String]) -> Result {
    let mut rows = Vec::new();
    let sessions = Manager::RequestAsync()?.join()?.GetSessions()?;
    for session in sessions {
        let app = session.SourceAppUserModelId()?.to_string();
        let bus = format!("org.mpris.MediaPlayer2.{app}");
        match args {
            [action, id] if id == &bus || id == &app => {
                let ok = match action.as_str() {
                    "pause" => session.TryPauseAsync()?.join()?,
                    "play" => session.TryPlayAsync()?.join()?,
                    _ => return Err("Unknown media action.".into()),
                };
                if !ok {
                    return Err("The player refused the command.".into());
                }
                return Ok(());
            }
            [list] if list == "list" => {
                let status = match session.GetPlaybackInfo()?.PlaybackStatus()? {
                    Status::Playing => "Playing",
                    Status::Paused => "Paused",
                    _ => "Stopped",
                };
                let info = session
                    .TryGetMediaPropertiesAsync()
                    .and_then(|op| op.join())
                    .ok();
                rows.push(json!({"bus":bus,"app":app,"status":status,
                    "title":info.as_ref().and_then(|i| i.Title().ok()).unwrap_or_default().to_string(),
                    "artist":info.as_ref().and_then(|i| i.Artist().ok()).unwrap_or_default().to_string(),
                    "album":info.as_ref().and_then(|i| i.AlbumTitle().ok()).unwrap_or_default().to_string()}));
            }
            _ => (),
        }
    }
    if args != ["list"] {
        return Err("No matching player.".into());
    }
    emit(rows.into());
    Ok(())
}
