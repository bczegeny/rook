#![cfg_attr(all(windows, not(test)), windows_subsystem = "windows")]

use serde_json::{Value, json};
use std::{
    env,
    io::{self, Write},
};

#[cfg(windows)]
mod audio;
#[cfg(any(windows, test))]
mod bridge;
#[cfg(windows)]
mod capture;
#[cfg(windows)]
mod launcher;
#[cfg(windows)]
mod media;
#[cfg(windows)]
mod panel;
mod talk_key;

type Result<T = ()> = std::result::Result<T, Box<dyn std::error::Error>>;

fn emit(value: Value) {
    let mut out = io::stdout().lock();
    let _ = writeln!(out, "{value}");
    let _ = out.flush();
}

fn option<'a>(args: &'a [String], name: &str) -> Option<&'a str> {
    args.windows(2)
        .find(|p| p[0] == name)
        .map(|p| p[1].as_str())
}

fn main() {
    #[cfg(windows)]
    unsafe {
        use windows::Win32::System::Console::*;
        // Preserve the pipes that Python passes to the GUI executable.
        if GetStdHandle(STD_OUTPUT_HANDLE).is_err() && GetStdHandle(STD_ERROR_HANDLE).is_err() {
            let _ = AttachConsole(ATTACH_PARENT_PROCESS);
        }
    }
    if let Err(e) = run() {
        emit(json!({"type":"error","error":e.to_string()}));
        eprintln!("{e}");
        std::process::exit(1);
    }
}

fn run() -> Result {
    let args: Vec<_> = env::args().skip(1).collect();
    let mode = args.first().map(String::as_str);
    if mode.is_some_and(|s| s.starts_with("--") && s != "--launch")
        && args.iter().any(|s| s == "--test-keys")
    {
        return talk_key::test_keys(option(&args, "--talk-keys"));
    }
    #[cfg(not(windows))]
    return Err("Only --test-keys runs outside Windows.".into());
    #[cfg(windows)]
    {
        use windows::Win32::System::WinRT::*;
        if mode == Some("--launch") {
            return launcher::launch(&args[1..]);
        }
        let apartment = match mode {
            Some("audio" | "media" | "--capture-focused") => RO_INIT_MULTITHREADED,
            _ => RO_INIT_SINGLETHREADED,
        };
        unsafe { RoInitialize(apartment)? };
        match mode {
            Some("audio") => audio::run(&args[1..]),
            Some("media") => media::run(&args[1..]),
            Some("notify") => launcher::notify(
                option(&args, "--title").unwrap_or("Rook"),
                option(&args, "--body").unwrap_or(""),
            ),
            Some("--capture-focused") => {
                capture::focused(option(&args, "--max-width").unwrap_or("1600").parse()?)
            }
            Some(
                "--url" | "--width" | "--height" | "--enable-keys" | "--talk-keys"
                | "--smoke-seconds",
            )
            | None => panel::run(&args),
            _ => Err("Unknown Rook helper command.".into()),
        }
    }
}
