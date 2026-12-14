use crate::Result;
use std::{
    env,
    fs::{self, OpenOptions},
    os::windows::{
        io::AsRawHandle,
        process::{ChildExt, CommandExt},
    },
    path::{Path, PathBuf},
    process::{Command, Stdio},
    thread,
    time::Duration,
};
use windows::{
    Win32::{
        Foundation::*,
        System::{JobObjects::*, Threading::*},
        UI::{Shell::*, WindowsAndMessaging::*},
    },
    core::w,
};

fn generation(exe: &Path, args: &[String], state: &Path) -> Result<Option<i32>> {
    let log = |name: &str| {
        OpenOptions::new()
            .create(true)
            .append(true)
            .open(state.join(format!("rook.{name}.log")))
    };
    unsafe {
        let job = windows_core::Owned::new(CreateJobObjectW(None, None)?);
        let mut limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
        limits.BasicLimitInformation.LimitFlags =
            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_BREAKAWAY_OK;
        SetInformationJobObject(
            *job,
            JobObjectExtendedLimitInformation,
            (&raw const limits).cast(),
            size_of_val(&limits) as u32,
        )?;
        let mut child = Command::new(&args[0])
            .args(&args[1..])
            .env("ROOK_HELPER", exe)
            .stdin(Stdio::null())
            .stdout(log("out")?)
            .stderr(log("err")?)
            .creation_flags((CREATE_NO_WINDOW | CREATE_SUSPENDED).0)
            .spawn()?;
        // Python cannot create descendants before it belongs to this generation's job.
        if let Err(e) = AssignProcessToJobObject(*job, HANDLE(child.as_raw_handle())) {
            let _ = child.kill();
            return Err(e.into());
        }
        if ResumeThread(HANDLE(child.main_thread_handle().as_raw_handle())) == u32::MAX {
            return Err(windows_core::Error::from_thread().into());
        }
        Ok(child.wait()?.code())
    }
}

pub fn launch(args: &[String]) -> Result {
    if args.is_empty() {
        return Err("Supply the Python executable.".into());
    }
    let exe = env::current_exe()?;
    let state = match env::var_os("XDG_STATE_HOME").filter(|v| !v.is_empty()) {
        Some(dir) => PathBuf::from(dir).join("rook"),
        None => PathBuf::from(env::var_os("USERPROFILE").ok_or("Missing user profile.")?)
            .join(".local/state/rook"),
    };
    fs::create_dir_all(&state)?;
    let old = exe.with_extension("exe.old");
    let mut restoring = false;
    loop {
        if restoring {
            match fs::rename(&old, &exe) {
                Ok(()) => restoring = false,
                Err(e) => eprintln!("Cannot restore the previous helper. Using it in place. {e}"),
            }
        }
        match generation(if restoring { &old } else { &exe }, args, &state) {
            Err(e) => {
                eprintln!("Cannot start Rook. Retrying in five seconds. {e}");
                thread::sleep(Duration::from_secs(5));
            }
            Ok(Some(0)) => return Ok(()),
            Ok(Some(75)) => {
                let staged = exe.with_extension("exe.new");
                if restoring || !staged.is_file() {
                    continue;
                }
                if let Err(e) = fs::rename(&exe, &old) {
                    eprintln!("Cannot stage the current helper. {e}");
                    continue;
                }
                if let Err(e) = fs::rename(&staged, &exe) {
                    eprintln!("Cannot install the staged helper. {e}");
                } else {
                    match Command::new(&exe)
                        .arg("--launch")
                        .args(args)
                        .creation_flags(CREATE_NO_WINDOW.0)
                        .spawn()
                    {
                        Ok(_) => return Ok(()),
                        Err(e) => eprintln!("Cannot launch the new helper. {e}"),
                    }
                    if let Err(e) = fs::rename(&exe, &staged) {
                        eprintln!("Cannot set the new helper aside. {e}");
                    }
                }
                restoring = true;
            }
            _ => thread::sleep(Duration::from_secs(5)),
        }
    }
}

pub fn notify(title: &str, body: &str) -> Result {
    fn copy(dst: &mut [u16], text: &str) {
        let capacity = dst.len() - 1;
        for (slot, c) in dst[..capacity].iter_mut().zip(text.encode_utf16()) {
            *slot = c;
        }
    }
    unsafe {
        let hwnd = CreateWindowExW(
            WS_EX_TOOLWINDOW,
            w!("STATIC"),
            w!("Rook"),
            WS_POPUP,
            0,
            0,
            0,
            0,
            None,
            None,
            None,
            None,
        )?;
        let mut icon = NOTIFYICONDATAW {
            cbSize: size_of::<NOTIFYICONDATAW>() as u32,
            hWnd: hwnd,
            uID: 1,
            uFlags: NIF_ICON,
            hIcon: LoadIconW(None, IDI_INFORMATION)?,
            dwInfoFlags: NIIF_INFO,
            ..Default::default()
        };
        copy(&mut icon.szInfoTitle, title);
        copy(&mut icon.szInfo, body);
        Shell_NotifyIconW(NIM_ADD, &icon).ok()?;
        icon.uFlags = NIF_INFO;
        Shell_NotifyIconW(NIM_MODIFY, &icon).ok()?;
        thread::sleep(Duration::from_secs(5));
        Shell_NotifyIconW(NIM_DELETE, &icon).ok()?;
        DestroyWindow(hwnd)?;
    }
    Ok(())
}
