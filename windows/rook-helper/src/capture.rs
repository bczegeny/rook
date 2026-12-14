use crate::{Result, audio::executable, emit};
use base64::{Engine, engine::general_purpose::STANDARD};
use serde_json::json;
use std::{
    ptr, thread,
    time::{Duration, Instant},
};
use windows::{
    Graphics::{
        Capture::*,
        DirectX::{Direct3D11::IDirect3DDevice, DirectXPixelFormat},
    },
    Win32::{
        Foundation::*,
        Graphics::{
            Direct3D::D3D_DRIVER_TYPE_HARDWARE, Direct3D11::*, Dxgi::IDXGIDevice, Gdi::*,
            Imaging::*,
        },
        Storage::Xps::{PRINT_WINDOW_FLAGS, PrintWindow},
        System::{
            Com::*,
            WinRT::{Direct3D11::*, Graphics::Capture::IGraphicsCaptureItemInterop},
        },
        UI::{HiDpi::*, Shell::SHCreateMemStream, WindowsAndMessaging::*},
    },
    core::{Interface, factory, w},
};

fn class(hwnd: HWND) -> String {
    let mut text = [0; 256];
    let n = unsafe { GetClassNameW(hwnd, &mut text) };
    String::from_utf16_lossy(&text[..n as usize])
}

pub fn focused(max_width: u32) -> Result {
    if max_width == 0 {
        return Err("The maximum width must be positive.".into());
    }
    unsafe {
        let _ = SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        let mut hwnd = GetForegroundWindow();
        if class(hwnd) == "RookPanel" {
            hwnd = HWND(GetPropW(hwnd, w!("RookPreviousWindow")).0);
        }
        if !IsWindow(Some(hwnd)).as_bool()
            || !IsWindowVisible(hwnd).as_bool()
            || IsIconic(hwnd).as_bool()
            || hwnd == GetDesktopWindow()
            || hwnd == GetShellWindow()
            || matches!(
                class(hwnd).as_str(),
                "Progman" | "WorkerW" | "Shell_TrayWnd" | "RookPanel"
            )
        {
            return Err("No focused application window.".into());
        }
        let mut pid = 0;
        GetWindowThreadProcessId(hwnd, Some(&mut pid));
        let mut title = vec![0; GetWindowTextLengthW(hwnd) as usize + 1];
        let len = GetWindowTextW(hwnd, &mut title);
        let title = String::from_utf16_lossy(&title[..len as usize]);
        let factory: IWICImagingFactory =
            CoCreateInstance(&CLSID_WICImagingFactory, None, CLSCTX_INPROC_SERVER)?;
        let image = graphics_capture(hwnd, &factory).or_else(|_| print_window(hwnd, &factory))?;
        let data = jpeg(&factory, &image, max_width)?;
        emit(json!({"app":executable(pid),"title":title,"jpeg":STANDARD.encode(data)}));
    }
    Ok(())
}

fn graphics_capture(hwnd: HWND, wic: &IWICImagingFactory) -> Result<IWICBitmap> {
    unsafe {
        let interop = factory::<GraphicsCaptureItem, IGraphicsCaptureItemInterop>()?;
        let item: GraphicsCaptureItem = interop.CreateForWindow(hwnd)?;
        let (mut device, mut context) = (None, None);
        D3D11CreateDevice(
            None,
            D3D_DRIVER_TYPE_HARDWARE,
            HMODULE::default(),
            D3D11_CREATE_DEVICE_BGRA_SUPPORT,
            None,
            D3D11_SDK_VERSION,
            Some(&mut device),
            None,
            Some(&mut context),
        )?;
        let device = device.ok_or("Missing D3D device.")?;
        let context = context.ok_or("Missing D3D context.")?;
        let dxgi = device.cast::<IDXGIDevice>()?;
        let runtime: IDirect3DDevice = CreateDirect3D11DeviceFromDXGIDevice(&dxgi)?.cast()?;
        let pool = Direct3D11CaptureFramePool::CreateFreeThreaded(
            &runtime,
            DirectXPixelFormat::B8G8R8A8UIntNormalized,
            1,
            item.Size()?,
        )?;
        let session = pool.CreateCaptureSession(&item)?;
        session.SetIsCursorCaptureEnabled(false)?;
        let _ = session.SetIsBorderRequired(false);
        session.StartCapture()?;
        let start = Instant::now();
        let frame = loop {
            match pool.TryGetNextFrame() {
                Ok(frame) => break frame,
                Err(_) if start.elapsed() < Duration::from_millis(750) => {
                    thread::sleep(Duration::from_millis(8))
                }
                Err(e) => {
                    let _ = session.Close();
                    let _ = pool.Close();
                    return Err(e.into());
                }
            }
        };
        let texture: ID3D11Texture2D = frame
            .Surface()?
            .cast::<IDirect3DDxgiInterfaceAccess>()?
            .GetInterface()?;
        let mut desc = D3D11_TEXTURE2D_DESC::default();
        texture.GetDesc(&mut desc);
        desc.Usage = D3D11_USAGE_STAGING;
        desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ.0 as u32;
        desc.BindFlags = 0;
        desc.MiscFlags = 0;
        let mut staging = None;
        device.CreateTexture2D(&desc, None, Some(&mut staging))?;
        let staging = staging.ok_or("Missing staging texture.")?;
        context.CopyResource(&staging, &texture);
        frame.Close()?;
        session.Close()?;
        pool.Close()?;
        let mut map = D3D11_MAPPED_SUBRESOURCE::default();
        context.Map(&staging, 0, D3D11_MAP_READ, 0, Some(&mut map))?;
        let pixels = std::slice::from_raw_parts(
            map.pData.cast::<u8>(),
            map.RowPitch as usize * desc.Height as usize,
        );
        let bitmap = wic.CreateBitmapFromMemory(
            desc.Width,
            desc.Height,
            &GUID_WICPixelFormat32bppBGR,
            map.RowPitch,
            pixels,
        );
        context.Unmap(&staging, 0);
        Ok(bitmap?)
    }
}

fn print_window(hwnd: HWND, wic: &IWICImagingFactory) -> Result<IWICBitmap> {
    unsafe {
        let mut rect = RECT::default();
        GetWindowRect(hwnd, &mut rect)?;
        let dc = GetWindowDC(Some(hwnd));
        if dc.is_invalid() {
            return Err("No window DC.".into());
        }
        let memory = CreateCompatibleDC(Some(dc));
        let bitmap = CreateCompatibleBitmap(dc, rect.right - rect.left, rect.bottom - rect.top);
        ReleaseDC(Some(hwnd), dc);
        let old = SelectObject(memory, bitmap.into());
        let printed = !old.is_invalid()
            && PrintWindow(hwnd, memory, PRINT_WINDOW_FLAGS(PW_RENDERFULLCONTENT)).as_bool();
        SelectObject(memory, old);
        let _ = DeleteDC(memory);
        let image = if printed {
            wic.CreateBitmapFromHBITMAP(bitmap, HPALETTE::default(), WICBitmapIgnoreAlpha)
        } else {
            Err(E_FAIL.into())
        };
        let _ = DeleteObject(bitmap.into());
        Ok(image?)
    }
}

fn jpeg(wic: &IWICImagingFactory, image: &IWICBitmap, max_width: u32) -> Result<Vec<u8>> {
    unsafe {
        let (mut width, mut height) = (0, 0);
        image.GetSize(&mut width, &mut height)?;
        let mut source: IWICBitmapSource = image.cast()?;
        if width > max_width {
            height = ((height as u64 * max_width as u64 / width as u64) as u32).max(1);
            width = max_width;
            let scaler = wic.CreateBitmapScaler()?;
            scaler.Initialize(&source, width, height, WICBitmapInterpolationModeFant)?;
            source = scaler.cast()?;
        }
        let stream = SHCreateMemStream(None).ok_or("Missing JPEG stream.")?;
        let encoder = wic.CreateEncoder(&GUID_ContainerFormatJpeg, ptr::null())?;
        encoder.Initialize(&stream, WICBitmapEncoderNoCache)?;
        let mut frame = None;
        encoder.CreateNewFrame(&mut frame, ptr::null_mut())?;
        let frame = frame.ok_or("Missing JPEG frame.")?;
        frame.Initialize(None)?;
        frame.SetSize(width, height)?;
        let mut format = GUID_WICPixelFormat24bppBGR;
        frame.SetPixelFormat(&mut format)?;
        let converted = WICConvertBitmapSource(&format, &source)?;
        frame.WriteSource(&converted, ptr::null())?;
        frame.Commit()?;
        encoder.Commit()?;
        let mut size = 0;
        stream.Seek(0, STREAM_SEEK_END, Some(&mut size))?;
        stream.Seek(0, STREAM_SEEK_SET, None)?;
        let mut data = vec![0; size as usize];
        let mut read = 0;
        stream
            .Read(data.as_mut_ptr().cast(), size.try_into()?, Some(&mut read))
            .ok()?;
        if read as u64 != size {
            return Err("Incomplete JPEG.".into());
        }
        Ok(data)
    }
}
