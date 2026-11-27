#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

use std::io::{self, Read};
use std::process::ExitCode;
use std::thread;
use tauri::{webview::NewWindowResponse, Url, WebviewUrl, WebviewWindowBuilder};

fn open_external(url: &Url) {
    if matches!(url.scheme(), "http" | "https") {
        let url = url.to_string();
        thread::spawn(move || {
            if let Err(error) = std::process::Command::new("xdg-open").arg(url).status() {
                eprintln!("Odkaz se nepodařilo otevřít: {error}");
            }
        });
    }
}

fn backend_url() -> Result<Url, &'static str> {
    let url = std::env::args()
        .nth(1)
        .and_then(|value| Url::parse(&value).ok())
        .ok_or("Chybí místní adresa služby NewsRS.")?;
    if url.scheme() != "http"
        || url.host_str() != Some("127.0.0.1")
        || url.port().is_none()
        || !url.username().is_empty()
        || url.password().is_some()
        || url.path() != "/"
        || url.query().is_some()
        || url.fragment().is_some()
    {
        return Err("Neplatná místní adresa služby NewsRS.");
    }
    Ok(url)
}

fn main() -> ExitCode {
    // WebKit's accelerated compositor can retain large GPU allocations in a
    // long-running desktop session. Keep the GPU available for music models.
    #[cfg(target_os = "linux")]
    if std::env::var_os("WEBKIT_DISABLE_COMPOSITING_MODE").is_none() {
        std::env::set_var("WEBKIT_DISABLE_COMPOSITING_MODE", "1");
    }

    let url = match backend_url() {
        Ok(url) => url,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::FAILURE;
        }
    };
    let result = tauri::Builder::default()
        .setup(move |app| {
            let origin = url.origin();
            WebviewWindowBuilder::new(app, "main", WebviewUrl::External(url))
                .title(format!("NewsRS {}", app.package_info().version))
                .inner_size(1280.0, 850.0)
                .on_navigation(move |next| {
                    if next.origin() == origin {
                        return true;
                    }
                    open_external(next);
                    false
                })
                .on_new_window(move |next, _features| {
                    open_external(&next);
                    NewWindowResponse::Deny
                })
                .build()?;
            // The Python launcher holds this pipe until its service stops.
            let handle = app.handle().clone();
            thread::spawn(move || {
                let _ = io::stdin().read(&mut [0]);
                handle.exit(0);
            });
            Ok(())
        })
        .run(tauri::generate_context!());
    if let Err(error) = result {
        eprintln!("Okno NewsRS se nepodařilo spustit: {error}");
        return ExitCode::FAILURE;
    }
    ExitCode::SUCCESS
}
