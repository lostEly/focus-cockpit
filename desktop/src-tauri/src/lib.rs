#[cfg(target_os = "macos")]
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use tauri::{
    menu::{MenuBuilder, MenuItemBuilder, PredefinedMenuItem},
    tray::TrayIconBuilder,
    AppHandle, Emitter, LogicalPosition, LogicalSize, Manager, PhysicalPosition,
};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

const SIDEBAR_EXPANDED_WIDTH: f64 = 280.0;
const SIDEBAR_COLLAPSED_WIDTH: f64 = 36.0;
const SIDEBAR_LABEL: &str = "sidebar";
const RADAR_LABEL: &str = "radar";
const HUD_UNPINNED_ALPHA: f64 = 0.45;
const HUD_PINNED_ALPHA: f64 = 1.0;

struct HudState {
    pinned: AtomicBool,
}

#[cfg(target_os = "macos")]
fn set_macos_window_alpha(window: &tauri::WebviewWindow, alpha: f64) -> Result<(), String> {
    let win_clone = window.clone();
    window
        .run_on_main_thread(move || {
            if let Ok(ns_ptr) = win_clone.ns_window() {
                if !ns_ptr.is_null() {
                    // SAFETY: `ns_window()` returns a valid `NSWindow*` on the main thread
                    // while `win_clone` keeps the window alive for this closure.
                    unsafe {
                        let ns_window: &objc2_app_kit::NSWindow =
                            &*(ns_ptr as *const objc2_app_kit::NSWindow);
                        ns_window.setAlphaValue(alpha);
                    }
                }
            }
        })
        .map_err(|e| format!("Failed to schedule window alpha update: {e}"))
}

#[cfg(not(target_os = "macos"))]
fn set_macos_window_alpha(_window: &tauri::WebviewWindow, _alpha: f64) -> Result<(), String> {
    Ok(())
}

fn apply_hud_pinned(app: &AppHandle, pinned: bool) -> Result<bool, String> {
    if let Some(state) = app.try_state::<HudState>() {
        state.pinned.store(pinned, Ordering::SeqCst);
    }

    let window = app
        .get_webview_window(SIDEBAR_LABEL)
        .ok_or_else(|| "Sidebar window not found".to_string())?;

    // Sidebar stays always-on-top in both modes; pinned controls interactivity & opacity.
    window
        .set_always_on_top(true)
        .map_err(|e| format!("Failed to keep sidebar always-on-top: {e}"))?;

    // On macOS we pair click-through with NSWindow alpha dimming. On other OSes
    // alpha dimming is a no-op, so avoid turning on invisible click-through lockouts.
    #[cfg(target_os = "macos")]
    {
        window
            .set_ignore_cursor_events(!pinned)
            .map_err(|e| format!("Failed to set sidebar cursor passthrough: {e}"))?;
        let alpha = if pinned {
            HUD_PINNED_ALPHA
        } else {
            HUD_UNPINNED_ALPHA
        };
        set_macos_window_alpha(&window, alpha)?;
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = window.set_ignore_cursor_events(false);
        let _ = set_macos_window_alpha(&window, HUD_PINNED_ALPHA);
    }

    if pinned {
        let _ = window.show();
        let _ = window.set_focus();
    }

    let _ = app.emit("hud-pinned-changed", pinned);
    Ok(pinned)
}

#[tauri::command]
fn get_hud_pinned(state: tauri::State<'_, HudState>) -> bool {
    state.pinned.load(Ordering::SeqCst)
}

#[tauri::command]
fn set_hud_pinned(app: AppHandle, pinned: bool) -> Result<bool, String> {
    apply_hud_pinned(&app, pinned)
}

#[tauri::command]
fn toggle_hud_pinned(app: AppHandle) -> Result<bool, String> {
    let currently_pinned = app
        .try_state::<HudState>()
        .map(|s| s.pinned.load(Ordering::SeqCst))
        .unwrap_or(false);
    apply_hud_pinned(&app, !currently_pinned)
}

#[tauri::command]
fn start_sidebar_drag(app: AppHandle) -> Result<(), String> {
    let window = app
        .get_webview_window(SIDEBAR_LABEL)
        .ok_or_else(|| "Sidebar window not found".to_string())?;

    window
        .start_dragging()
        .map_err(|e| format!("Failed to start sidebar drag: {e}"))
}

#[tauri::command]
fn set_sidebar_collapsed(app: AppHandle, collapsed: bool) -> Result<(), String> {
    let window = app
        .get_webview_window(SIDEBAR_LABEL)
        .ok_or_else(|| "Sidebar window not found".to_string())?;

    let scale = window.scale_factor().unwrap_or(1.0);
    let current_size = window
        .inner_size()
        .map_err(|e| format!("Failed to read sidebar size: {e}"))?;
    let current_pos = window
        .outer_position()
        .map_err(|e| format!("Failed to read sidebar position: {e}"))?;

    let target_width_logical = if collapsed {
        SIDEBAR_COLLAPSED_WIDTH
    } else {
        SIDEBAR_EXPANDED_WIDTH
    };
    let current_height_logical = current_size.height as f64 / scale;
    let old_width_logical = current_size.width as f64 / scale;
    let width_delta_px = ((old_width_logical - target_width_logical) * scale).round() as i32;

    // Preserve whichever monitor edge the sidebar is docked closer to.
    let anchor_right = window
        .current_monitor()
        .ok()
        .flatten()
        .map(|monitor| {
            let mon_pos = monitor.position();
            let mon_size = monitor.size();
            let dist_left = (current_pos.x - mon_pos.x).abs();
            let dist_right =
                ((mon_pos.x + mon_size.width as i32) - (current_pos.x + current_size.width as i32))
                    .abs();
            dist_right < dist_left
        })
        .unwrap_or(false);

    window
        .set_size(LogicalSize::new(
            target_width_logical,
            current_height_logical,
        ))
        .map_err(|e| format!("Failed to resize sidebar: {e}"))?;

    if anchor_right {
        window
            .set_position(PhysicalPosition::new(
                current_pos.x + width_delta_px,
                current_pos.y,
            ))
            .map_err(|e| format!("Failed to reposition sidebar: {e}"))?;
    }

    Ok(())
}

#[tauri::command]
fn set_always_on_top(app: AppHandle, enabled: bool) -> Result<(), String> {
    let window = app
        .get_webview_window(SIDEBAR_LABEL)
        .ok_or_else(|| "Sidebar window not found".to_string())?;

    window
        .set_always_on_top(enabled)
        .map_err(|e| format!("Failed to set always-on-top: {e}"))
}

#[tauri::command]
fn open_radar_window(app: AppHandle) -> Result<(), String> {
    let window = app
        .get_webview_window(RADAR_LABEL)
        .ok_or_else(|| "Radar window not found".to_string())?;

    window
        .show()
        .map_err(|e| format!("Failed to show radar window: {e}"))?;
    window
        .set_focus()
        .map_err(|e| format!("Failed to focus radar window: {e}"))
}

#[tauri::command]
fn dock_sidebar_edge(app: AppHandle, edge: String) -> Result<(), String> {
    let window = app
        .get_webview_window(SIDEBAR_LABEL)
        .ok_or_else(|| "Sidebar window not found".to_string())?;

    let monitor = window
        .primary_monitor()
        .map_err(|e| format!("Failed to query primary monitor: {e}"))?
        .ok_or_else(|| "Primary monitor unavailable".to_string())?;

    let scale = monitor.scale_factor();
    let mon_pos = monitor.position();
    let mon_size = monitor.size();
    let win_size = window
        .outer_size()
        .map_err(|e| format!("Failed to read sidebar outer size: {e}"))?;

    let x_px = match edge.to_lowercase().as_str() {
        "right" => mon_pos.x + mon_size.width as i32 - win_size.width as i32,
        "left" => mon_pos.x,
        other => {
            return Err(format!(
                "Unsupported dock edge '{other}' (expected 'left' or 'right')"
            ))
        }
    };

    let top_inset_px = (28.0 * scale).round() as i32;
    let y_px = mon_pos.y + top_inset_px;

    window
        .set_position(LogicalPosition::new(
            x_px as f64 / scale,
            y_px as f64 / scale,
        ))
        .map_err(|e| format!("Failed to dock sidebar: {e}"))
}

#[cfg(target_os = "macos")]
fn escape_applescript(input: &str) -> String {
    input.replace('\\', "\\\\").replace('"', "\\\"")
}

#[tauri::command(rename_all = "snake_case")]
fn focus_terminal(terminal_target: Option<String>, cwd: Option<String>) -> Result<(), String> {
    #[cfg(target_os = "macos")]
    {
        let hint = terminal_target
            .as_deref()
            .unwrap_or("")
            .trim()
            .to_lowercase();

        let preferred_app = if hint.contains("iterm") {
            Some("iTerm")
        } else if hint.contains("warp") {
            Some("Warp")
        } else if hint.contains("ghostty") {
            Some("Ghostty")
        } else if hint.contains("alacritty") {
            Some("Alacritty")
        } else if hint.contains("kitty") {
            Some("kitty")
        } else if hint.contains("cursor") {
            Some("Cursor")
        } else if hint.contains("vscode") || hint.contains("visual studio code") {
            Some("Visual Studio Code")
        } else if hint.contains("terminal") {
            Some("Terminal")
        } else {
            None
        };

        if let Some(app_name) = preferred_app {
            let script = format!("tell application \"{}\" to activate", escape_applescript(app_name));
            let status = Command::new("osascript")
                .args(["-e", &script])
                .status()
                .map_err(|e| format!("Failed to launch osascript: {e}"))?;
            if status.success() {
                return Ok(());
            }
        }

        if let Some(dir) = cwd.as_deref().map(str::trim).filter(|s| !s.is_empty()) {
            if std::path::Path::new(dir).is_dir() {
                let status = Command::new("open")
                    .args(["-a", "Terminal", "--", dir])
                    .status()
                    .map_err(|e| format!("Failed to open Terminal at cwd: {e}"))?;
                if status.success() {
                    return Ok(());
                }
            }
        }

        let status = Command::new("open")
            .args(["-a", "Terminal"])
            .status()
            .map_err(|e| format!("Failed to activate Terminal: {e}"))?;
        if status.success() {
            Ok(())
        } else {
            Err("Unable to focus terminal application".to_string())
        }
    }

    #[cfg(not(target_os = "macos"))]
    {
        let _ = (terminal_target, cwd);
        Err("Terminal focus command is currently implemented for macOS only".to_string())
    }
}

fn handle_shortcut(app: &AppHandle, shortcut: &Shortcut) {
    let toggle_pin = Shortcut::new(Some(Modifiers::ALT), Code::KeyP);
    if shortcut == &toggle_pin {
        let _ = toggle_hud_pinned(app.clone());
        return;
    }

    let quick_dump = Shortcut::new(Some(Modifiers::ALT), Code::Space);
    if shortcut == &quick_dump {
        // Auto-pin when capturing so the user can type immediately from ghost mode.
        let _ = apply_hud_pinned(app, true);
        let _ = app.emit("focus-quick-dump", ());
        return;
    }

    let slot_codes = [
        (Code::Digit1, 1u8),
        (Code::Digit2, 2u8),
        (Code::Digit3, 3u8),
        (Code::Digit4, 4u8),
        (Code::Digit5, 5u8),
    ];

    for (code, slot) in slot_codes {
        let candidate = Shortcut::new(Some(Modifiers::ALT), code);
        if shortcut == &candidate {
            let _ = app.emit("deep-jump-slot", slot);
            return;
        }
    }
}

fn setup_tray(app: &AppHandle) -> Result<(), Box<dyn std::error::Error>> {
    let toggle_pin = MenuItemBuilder::with_id("toggle_pin", "Pin / Unpin HUD (⌥P)").build(app)?;
    let open_radar = MenuItemBuilder::with_id("open_radar", "Open Radar Dashboard").build(app)?;
    let dock_left = MenuItemBuilder::with_id("dock_left", "Dock Sidebar Left").build(app)?;
    let dock_right = MenuItemBuilder::with_id("dock_right", "Dock Sidebar Right").build(app)?;
    let sep1 = PredefinedMenuItem::separator(app)?;
    let sep2 = PredefinedMenuItem::separator(app)?;
    let quit = MenuItemBuilder::with_id("quit", "Quit Focus Cockpit").build(app)?;

    let menu = MenuBuilder::new(app)
        .items(&[&toggle_pin, &open_radar, &sep1, &dock_left, &dock_right, &sep2, &quit])
        .build()?;

    let mut tray_builder = TrayIconBuilder::with_id("main-tray")
        .menu(&menu)
        .tooltip("Focus Cockpit — ⌥P to pin/unpin HUD")
        .show_menu_on_left_click(true)
        .on_menu_event(|app, event| match event.id().as_ref() {
            "toggle_pin" => {
                let _ = toggle_hud_pinned(app.clone());
            }
            "open_radar" => {
                let _ = open_radar_window(app.clone());
            }
            "dock_left" => {
                let _ = dock_sidebar_edge(app.clone(), "left".to_string());
            }
            "dock_right" => {
                let _ = dock_sidebar_edge(app.clone(), "right".to_string());
            }
            "quit" => {
                app.exit(0);
            }
            _ => {}
        });

    if let Some(icon) = app.default_window_icon().cloned() {
        tray_builder = tray_builder.icon(icon);
    }

    tray_builder.build(app)?;
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .manage(HudState {
            pinned: AtomicBool::new(false),
        })
        .plugin(tauri_plugin_opener::init())
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, shortcut, event| {
                    if event.state() == ShortcutState::Pressed {
                        handle_shortcut(app, shortcut);
                    }
                })
                .build(),
        )
        .setup(|app| {
            let handle = app.handle();

            // Dock initially to the right edge and start unpinned (semi-transparent + click-through).
            let _ = dock_sidebar_edge(handle.clone(), "right".to_string());
            let _ = apply_hud_pinned(handle, false);

            let _ = setup_tray(handle);

            let shortcuts = [
                Shortcut::new(Some(Modifiers::ALT), Code::KeyP),
                Shortcut::new(Some(Modifiers::ALT), Code::Space),
                Shortcut::new(Some(Modifiers::ALT), Code::Digit1),
                Shortcut::new(Some(Modifiers::ALT), Code::Digit2),
                Shortcut::new(Some(Modifiers::ALT), Code::Digit3),
                Shortcut::new(Some(Modifiers::ALT), Code::Digit4),
                Shortcut::new(Some(Modifiers::ALT), Code::Digit5),
            ];

            for shortcut in shortcuts {
                // Best-effort registration so an OS-claimed hotkey never crashes startup.
                let _ = app.global_shortcut().register(shortcut);
            }

            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_hud_pinned,
            set_hud_pinned,
            toggle_hud_pinned,
            start_sidebar_drag,
            set_sidebar_collapsed,
            set_always_on_top,
            open_radar_window,
            dock_sidebar_edge,
            focus_terminal
        ])
        .run(tauri::generate_context!())
        .expect("error while running Focus Cockpit");
}
