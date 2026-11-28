//! Drag-drop command -- Phase 17 shell + Phase 18 dispatcher wiring.
//!
//! The inbound `#[tauri::command]` (`start_track_drag`) constructs a
//! `TauriHostBridge` that implements `launcher_drag_core::HostBridge`, then
//! hands a minimal `Track` payload off to
//! `Dispatcher::default_set().dispatch(&host, &track, override_vendor)`.
//! The dispatcher routes to the right per-vendor `DragAdapter` based on
//! which DJ app is currently running (via NSWorkspace.runningApplications).
//!
//! `validate_drag_path` remains exported as a pure helper so the Phase 17
//! unit tests continue to exercise the path-hygiene logic without depending
//! on the Tauri runtime.

use std::path::{Path, PathBuf};

use launcher_drag_core::{
    DjayAdapter, Dispatcher, DragError, DragEvent, DragOutcome, HostBridge,
    RekordboxAdapter, SeratoAdapter, Track, TraktorAdapter, Vendor,
};

use serde::Deserialize;
use tauri::{AppHandle, Emitter, Manager, WebviewWindow};
use tauri_plugin_clipboard_manager::ClipboardExt;

// -------------------------------------------------------------- path helper

/// Pure helper: validate a drag-input path. Extracted so unit tests do not
/// need the Tauri runtime.
///
/// Returns `Err(msg)` for empty strings or non-existent files.
pub fn validate_drag_path(path: &str) -> Result<PathBuf, String> {
    if path.trim().is_empty() {
        return Err("path is empty".into());
    }
    let p = PathBuf::from(path);
    if !p.exists() {
        return Err(format!("path does not exist: {path}"));
    }
    Ok(p)
}

// ---------------------------------------------------------- TauriHostBridge

/// Production `HostBridge` used by the launcher binary. Wraps:
///
///  * `drag::start_drag` (the public backend behind `tauri-plugin-drag`) for
///    the Finder-style startDrag session.
///  * `tauri-plugin-clipboard-manager` for the CLIPBOARD fallback branch.
///  * `NSWorkspace.sharedWorkspace.runningApplications` (via objc2) for
///    vendor-detection on macOS. Non-macOS builds return an empty list.
///  * `app_handle.emit(name, payload)` for drag-lifecycle UI events.
pub struct TauriHostBridge {
    pub window: WebviewWindow,
    pub app: AppHandle,
}

impl TauriHostBridge {
    pub fn new(window: WebviewWindow) -> Self {
        let app = window.app_handle().clone();
        Self { window, app }
    }
}

// ------------------------------------------------------- drag platform seam

/// Platform seam over `drag::start_drag` (GB-6863 / F04).
///
/// `drag` 2.1.1 is generic over its first argument on macOS and Windows
/// (`W: HasWindowHandle`, which `tauri::WebviewWindow` implements) but **not**
/// on Linux: its GTK backend takes a concrete `&gtk::ApplicationWindow`
/// (`drag-2.1.1/src/platform_impl/gtk/mod.rs:21`), because it drives the drag
/// through GTK's own drag-source API rather than a raw window handle. Handing
/// the Tauri window to that backend is what failed to compile:
///
/// ```text
/// error[E0308]: mismatched types
///   --> src/commands/drag.rs:71:13
///    |   expected `&ApplicationWindow`, found `&WebviewWindow`
/// ```
///
/// The seam keeps the real native window on every platform: on Linux it asks
/// Tauri for the GTK window that backs the webview, elsewhere it passes the
/// webview window itself. It does not disable or bypass the drag path, and it
/// changes no dependency policy — the resolved `drag 2.1.1` signature stays as
/// the crate ships it.
///
/// A failure to obtain the GTK window means the webview has no native window
/// to drag from, which `drag::Error::UnsupportedWindowHandle` already models;
/// `drag::Error` carries no string variant, so the underlying `tauri::Error`
/// cannot be forwarded through this type and is reported as that variant.
#[cfg(target_os = "linux")]
fn start_platform_drag<F>(
    window: &WebviewWindow,
    item: drag::DragItem,
    image: drag::Image,
    on_drop: F,
    options: drag::Options,
) -> drag::Result<()>
where
    F: Fn(drag::DragResult, drag::CursorPosition) + Send + 'static,
{
    let gtk_window = window
        .gtk_window()
        .map_err(|_native_window| drag::Error::UnsupportedWindowHandle)?;
    drag::start_drag(&gtk_window, item, image, on_drop, options)
}

/// macOS/Windows arm of the seam: `drag` takes any `HasWindowHandle`, and
/// `tauri::WebviewWindow` is one. Behaviour here is byte-for-byte the call
/// `TauriHostBridge::start_finder_drag` made before the seam existed.
#[cfg(not(target_os = "linux"))]
fn start_platform_drag<F>(
    window: &WebviewWindow,
    item: drag::DragItem,
    image: drag::Image,
    on_drop: F,
    options: drag::Options,
) -> drag::Result<()>
where
    F: Fn(drag::DragResult, drag::CursorPosition) + Send + 'static,
{
    drag::start_drag(window, item, image, on_drop, options)
}

impl HostBridge for TauriHostBridge {
    fn start_finder_drag(&self, file_path: &Path) -> Result<(), DragError> {
        // Tiny grey placeholder icon so start_drag has a non-empty Image.
        // Real branded thumbnail is a Phase 17 open question (see README).
        let icon_bytes = include_bytes!("../../icons/128x128.png");

        start_platform_drag(
            &self.window,
            drag::DragItem::Files(vec![file_path.to_path_buf()]),
            drag::Image::Raw(icon_bytes.to_vec()),
            |_result, _pos| {
                // Drop-target callback. The drag-core dispatcher already
                // emitted the "drag-started"/fallback events; the webview
                // listens for those. Per-drop confirmation is Phase 18
                // follow-up (needs HostBridge widening).
            },
            drag::Options::default(),
        )
        .map_err(|e| DragError::HostBridge(e.to_string()))
    }

    fn copy_to_clipboard(&self, text: &str) -> Result<(), DragError> {
        self.app
            .clipboard()
            .write_text(text.to_string())
            .map_err(|e| DragError::HostBridge(e.to_string()))
    }

    fn running_app_bundle_ids(&self) -> Vec<String> {
        running_app_bundle_ids_impl()
    }

    fn emit_event(&self, event: DragEvent) {
        let payload = serde_json::json!({
            "vendor": event.vendor.label(),
            "outcome": event.outcome,
            "detail": event.detail,
        });
        let _ = self.app.emit(event.name, payload);
    }
}

// --------------------------------------------- NSWorkspace bundle-id probe

#[cfg(target_os = "macos")]
fn running_app_bundle_ids_impl() -> Vec<String> {
    use objc2_app_kit::NSWorkspace;

    // SAFETY: NSWorkspace.sharedWorkspace returns a singleton owned by AppKit;
    // we only read bundle identifiers out of NSRunningApplication objects,
    // each of which the runtime retains for us.
    unsafe {
        let workspace = NSWorkspace::sharedWorkspace();
        let apps = workspace.runningApplications();
        let mut out: Vec<String> = Vec::with_capacity(apps.len());
        for i in 0..apps.len() {
            let app = apps.objectAtIndex(i);
            if let Some(bundle) = app.bundleIdentifier() {
                out.push(bundle.to_string());
            }
        }
        out
    }
}

#[cfg(not(target_os = "macos"))]
fn running_app_bundle_ids_impl() -> Vec<String> {
    // Launcher is a macOS-only product; on other hosts we return an empty
    // list so the dispatcher reports "no DJ app running". This keeps
    // `cargo test` green on Linux CI.
    Vec::new()
}

// ---------------------------------------------- launcher data-dir resolver

/// Resolve the absolute launcher data directory under the repo root
/// (`<repo>/data/launcher`). Mirrors `state::repo_root()` so backups,
/// reversal scripts, and the audit log land in a fixed location regardless
/// of the Tauri process's current working directory at drag time. This
/// closes Phase 18 REVIEW [I2] (adapter defaults were CWD-relative).
fn launcher_data_dir() -> PathBuf {
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let repo = manifest
        .parent()
        .and_then(|p| p.parent())
        .and_then(|p| p.parent())
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."));
    repo.join("data").join("launcher")
}

/// Resolve `$HOME` from the environment. Returned as `Option` so non-macOS
/// builds (or stripped CI environments) gracefully degrade to no fallback-1.
fn home_dir() -> Option<PathBuf> {
    std::env::var_os("HOME").map(PathBuf::from)
}

/// F18-01: Discover the standard Rekordbox export-XML path
/// (`~/Music/rekordbox/rekordbox.xml`). Returns `None` when the file does
/// not exist on disk so the dispatcher correctly skips fallback-1 instead
/// of attempting to write to a phantom path.
fn discover_rekordbox_xml() -> Option<PathBuf> {
    let p = home_dir()?.join("Music").join("rekordbox").join("rekordbox.xml");
    p.exists().then_some(p)
}

/// F18-01: Discover the newest Traktor `collection.nml` under
/// `~/Documents/Native Instruments/Traktor <version>/collection.nml`. Picks
/// the version directory whose name sorts last (Traktor uses semantic version
/// suffixes like ``Traktor 3.11.1``). Returns `None` if no such directory or
/// `collection.nml` is found.
fn discover_traktor_nml() -> Option<PathBuf> {
    let root = home_dir()?
        .join("Documents")
        .join("Native Instruments");
    let entries = std::fs::read_dir(&root).ok()?;

    let mut candidates: Vec<(String, PathBuf)> = entries
        .filter_map(|e| e.ok())
        .filter_map(|e| {
            let name = e.file_name().to_string_lossy().to_string();
            if !name.starts_with("Traktor ") {
                return None;
            }
            let nml = e.path().join("collection.nml");
            nml.exists().then_some((name, nml))
        })
        .collect();

    // Lexicographic sort approximates semver for ``X.Y.Z`` triples up to 9.
    // Good enough for picking the newest install; users with multiple major
    // versions installed are vanishingly rare and can override via config.
    candidates.sort_by(|a, b| a.0.cmp(&b.0));
    candidates.pop().map(|(_, p)| p)
}

/// Build the `Dispatcher` used by `start_track_drag`, with the Rekordbox and
/// Traktor adapters configured to write backups/reversals/audit under the
/// absolute `<repo>/data/launcher/` tree instead of inheriting the drag-core
/// CWD-relative defaults. `xml_path` / `nml_path` are now resolved via the
/// `discover_*` helpers below (F18-01); when neither file exists the
/// dispatcher cleanly drops to the clipboard fallback as before.
fn build_dispatcher_with_absolute_paths() -> Dispatcher {
    let data = launcher_data_dir();
    let backup_dir = data.join("backups");
    let reversal_dir = data.join("reversals");
    let audit_log = Some(data.join("audit.jsonl"));

    let rekordbox = match discover_rekordbox_xml() {
        Some(xml) => RekordboxAdapter::with_paths(
            xml,
            backup_dir.clone(),
            reversal_dir.clone(),
            audit_log.clone(),
        ),
        None => RekordboxAdapter::default().with_sidecar_dirs(
            backup_dir.clone(),
            reversal_dir.clone(),
            audit_log.clone(),
        ),
    };
    let traktor = match discover_traktor_nml() {
        Some(nml) => TraktorAdapter::with_paths(
            nml,
            backup_dir,
            reversal_dir,
            audit_log,
        ),
        None => TraktorAdapter::default().with_sidecar_dirs(
            backup_dir,
            reversal_dir,
            audit_log,
        ),
    };

    Dispatcher::new(vec![
        Box::new(DjayAdapter::new()),
        Box::new(rekordbox),
        Box::new(SeratoAdapter::new()),
        Box::new(traktor),
    ])
}

// -------------------------------------------------------- tauri command

#[derive(Debug, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum VendorOverride {
    Djay,
    Rekordbox,
    Serato,
    Traktor,
}

impl From<VendorOverride> for Vendor {
    fn from(value: VendorOverride) -> Self {
        match value {
            VendorOverride::Djay => Vendor::Djay,
            VendorOverride::Rekordbox => Vendor::Rekordbox,
            VendorOverride::Serato => Vendor::Serato,
            VendorOverride::Traktor => Vendor::Traktor,
        }
    }
}

/// Start a drag for the track at `path`. `override_vendor`, when present,
/// forces the dispatcher to use that vendor's adapter (used by the React
/// target-picker when multiple DJ apps are running).
///
/// Returns a short outcome string ("started" / "fallback1:..." / "fallback2"
/// / "unsupported:...") for the webview to toast.
#[tauri::command]
pub async fn start_track_drag(
    window: WebviewWindow,
    path: String,
    #[allow(unused)] stable_id: Option<String>,
    override_vendor: Option<VendorOverride>,
) -> Result<String, String> {
    let validated = validate_drag_path(&path)?;
    let title = validated
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_string();
    let track = Track::minimal(validated, &title, "");
    let host = TauriHostBridge::new(window);
    let override_v: Option<Vendor> = override_vendor.map(Into::into);

    match build_dispatcher_with_absolute_paths().dispatch(&host, &track, override_v) {
        Ok(DragOutcome::Started) => Ok("started".into()),
        Ok(DragOutcome::Fallback1Taken { detail }) => Ok(format!("fallback1:{detail}")),
        Ok(DragOutcome::Fallback2Taken) => Ok("fallback2".into()),
        Ok(DragOutcome::Unsupported(reason)) => Ok(format!("unsupported:{reason}")),
        Err(e) => Err(e.to_string()),
    }
}

// ---------------------------------------------------------------- unit tests

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    #[test]
    fn drag_rejects_empty_path() {
        assert!(validate_drag_path("").is_err());
        assert!(validate_drag_path("   ").is_err());
    }

    #[test]
    fn drag_rejects_nonexistent_path() {
        let r = validate_drag_path("/tmp/definitely-does-not-exist-hyper-k-xyz.mp3");
        assert!(r.is_err());
        assert!(r.unwrap_err().contains("does not exist"));
    }

    #[test]
    fn drag_accepts_existing_tempfile() {
        let dir = std::env::temp_dir();
        let fp = dir.join("hyper-k-launcher-test.txt");
        fs::write(&fp, b"x").unwrap();
        let r = validate_drag_path(fp.to_str().unwrap());
        let _ = fs::remove_file(&fp);
        assert!(r.is_ok());
        assert_eq!(r.unwrap(), fp);
    }

    #[test]
    fn vendor_override_maps_to_drag_core_vendor() {
        assert_eq!(Vendor::from(VendorOverride::Djay), Vendor::Djay);
        assert_eq!(Vendor::from(VendorOverride::Rekordbox), Vendor::Rekordbox);
        assert_eq!(Vendor::from(VendorOverride::Serato), Vendor::Serato);
        assert_eq!(Vendor::from(VendorOverride::Traktor), Vendor::Traktor);
    }

    #[test]
    fn vendor_override_lowercase_deserialises() {
        let v: VendorOverride = serde_json::from_str("\"serato\"").unwrap();
        assert_eq!(Vendor::from(v), Vendor::Serato);
    }

    #[cfg(not(target_os = "macos"))]
    #[test]
    fn running_app_bundle_ids_is_empty_off_macos() {
        assert!(running_app_bundle_ids_impl().is_empty());
    }

    #[test]
    fn launcher_data_dir_is_absolute_and_under_data() {
        // Guard against regressing REVIEW [I2]: sidecar paths must resolve to
        // an absolute path under `<repo>/data/launcher`, never a CWD-relative
        // `private-path-redacted`.
        let d = launcher_data_dir();
        assert!(d.is_absolute(), "expected absolute path, got {d:?}");
        let s = d.to_string_lossy();
        assert!(
            s.ends_with("private-path-redacted") || s.ends_with("data\\launcher"),
            "unexpected data dir tail: {s}"
        );
    }
}
