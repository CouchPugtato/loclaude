use crate::{App, pickers::PickerHost as _, servers::runtime};
use opencode_ui::{
    palette::Pal,
    popup::{self, Item, Menu},
};
use rune::{El, PopupAnchor, Tx, icon, row, text};
use rune_theme_opencode::icons as ic;
use std::{collections::HashMap, path::PathBuf};

const KEY: &str = "loclaude-permissions";
fn folder() -> Option<PathBuf> {
    Some(PathBuf::from(std::env::var_os("LOCALAPPDATA")?).join("Loclaude/permissions"))
}
fn valid(id: &str) -> bool {
    id.starts_with("ses_")
        && id
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
}
pub fn load() -> HashMap<String, String> {
    let Some(entries) = folder().and_then(|p| std::fs::read_dir(p).ok()) else {
        return HashMap::new();
    };
    entries
        .flatten()
        .filter_map(|entry| {
            let id = entry.file_name().into_string().ok()?;
            if !valid(&id) {
                return None;
            }
            let mode = std::fs::read_to_string(entry.path()).ok()?;
            matches!(mode.as_str(), "Safe" | "Full").then_some((id, mode))
        })
        .collect()
}
impl App {
    pub fn local_permissions(&self) -> bool {
        cfg!(windows) && runtime::is_local_sidecar(runtime::active(self))
    }
    pub fn permission_mode(&self) -> Option<&str> {
        self.local_permissions().then(|| {
            self.permission_modes
                .get(&self.picker_scope())
                .map(String::as_str)
                .unwrap_or("Ask")
        })
    }
    pub fn promote_permissions(&mut self, draft: &str, id: &str) {
        if !draft.starts_with("ses_") && self.local_permissions()
            && let Some(mode) = self.permission_modes.remove(draft)
        {
            self.set_permission_mode(id.to_owned(), &mode);
        }
    }
    fn set_permission_mode(&mut self, id: String, mode: &str) {
        if id.starts_with("ses_") {
            let Some(dir) = folder().filter(|_| valid(&id)) else {
                return;
            };
            if let Err(e) =
                std::fs::create_dir_all(&dir).and_then(|_| std::fs::write(dir.join(&id), mode))
            {
                crate::status_toast::fail(self, "Could not save permissions", &e.to_string());
                return;
            }
        }
        if mode == "Ask" {
            self.permission_modes.remove(&id);
        } else {
            self.permission_modes.insert(id, mode.to_owned());
        }
    }
}

pub fn button(mode: &str, p: &Pal) -> El {
    row()
        .key(KEY)
        .role("button")
        .label(format!("Permissions, {mode}"))
        .center_y()
        .h(26.0)
        .px(6.0)
        .gap(4.0)
        .radius(5.0)
        .hover(p.hover)
        .press(p.pressed)
        .on_press(|s: &mut App, tx: &mut Tx| {
            let id = s.picker_scope();
            let menu = Menu::new("Permissions")
                .min_width(244.0)
                .item(Item::new("Ask", "Ask · Use configured rules"))
                .item(Item::new("Safe", "Safe · Approve routine tools"))
                .item(Item::new("Full", "Full · Approve all prompts"));
            tx.instant();
            popup::open(
                s,
                menu,
                PopupAnchor::Key(KEY.to_owned()),
                tx,
                move |s: &mut App, picked, tx| {
                    if let Some(mode) = picked {
                        tx.instant();
                        s.set_permission_mode(id.clone(), mode);
                    }
                },
            );
        })
        .child(text("Permissions /").font(session_view::style::UI).color(p.icon_muted))
        .child(text(mode.to_owned()).font(session_view::style::UI).color(p.muted))
        .child(icon(&ic::CHEVRON_DOWN, 12.0).color(p.icon_muted))
}
