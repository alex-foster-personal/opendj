//! Loopback smartlist reads against the running packaged engine.

use serde::{Deserialize, Serialize};

use super::engine::{loopback_get, EngineOrigin};

const SMARTLISTS_PATH: &str = "/api/v1/smartlists";

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct SmartlistSummaryOut {
    pub id: String,
    pub name: String,
    pub rule_summary: String,
    pub order_by: String,
}

/// The subset of the engine's hydrated `TrackRowOut` the launcher renders.
/// Unknown engine fields are ignored on purpose.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct SmartlistTrackRowOut {
    pub stable_id: String,
    pub file_path: Option<String>,
    pub title: Option<String>,
    pub artist: Option<String>,
    pub album: Option<String>,
    pub genre: Option<String>,
    pub key: Option<String>,
    pub bpm: Option<f64>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct SmartlistTracksOut {
    pub smartlist_id: String,
    pub name: String,
    pub rule_summary: String,
    pub order_by: String,
    pub items: Vec<String>,
    pub tracks: Vec<SmartlistTrackRowOut>,
    pub total: u64,
}

fn smartlists_error(status: u16, body: &str) -> String {
    if let Ok(value) = serde_json::from_str::<serde_json::Value>(body) {
        if let Some(code) = value
            .get("detail")
            .and_then(|d| d.get("code"))
            .and_then(|c| c.as_str())
        {
            let message = value
                .get("detail")
                .and_then(|d| d.get("message"))
                .and_then(|m| m.as_str())
                .unwrap_or("smartlists request failed");
            return format!("{code}: {message}");
        }
    }
    format!("GET {SMARTLISTS_PATH} returned status {status}: {body}")
}

/// Hydrated rows must be the evaluated members, in order; anything else is a
/// broken payload, never a partial list.
fn parse_member_tracks(
    doc: &serde_json::Value,
    items: &[String],
) -> Result<Vec<SmartlistTrackRowOut>, String> {
    let raw = doc
        .get("tracks")
        .filter(|v| v.is_array())
        .ok_or_else(|| "smartlist tracks payload has no tracks array".to_string())?;
    let tracks: Vec<SmartlistTrackRowOut> = serde_json::from_value(raw.clone())
        .map_err(|e| format!("smartlist tracks payload has a bad track row: {e}"))?;
    let ids: Vec<&str> = tracks.iter().map(|t| t.stable_id.as_str()).collect();
    if ids != items.iter().map(String::as_str).collect::<Vec<_>>() {
        return Err(format!(
            "smartlist tracks payload rows {ids:?} do not match items {items:?}"
        ));
    }
    Ok(tracks)
}

pub fn list_smartlists_impl(origin: &EngineOrigin) -> Result<Vec<SmartlistSummaryOut>, String> {
    let (status, body) = loopback_get(&origin.host, origin.port, SMARTLISTS_PATH)?;
    if status != 200 {
        return Err(smartlists_error(status, &body));
    }
    let rows: Vec<serde_json::Value> =
        serde_json::from_str(&body).map_err(|e| format!("smartlists list is not JSON: {e}"))?;
    let mut out = Vec::with_capacity(rows.len());
    for row in rows {
        let id = row
            .get("id")
            .and_then(|v| v.as_str())
            .ok_or_else(|| "smartlists list row missing id".to_string())?
            .to_string();
        let name = row
            .get("name")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        let rule_summary = row
            .get("rule_summary")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        let order_by = row
            .get("order_by")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        out.push(SmartlistSummaryOut {
            id,
            name,
            rule_summary,
            order_by,
        });
    }
    Ok(out)
}

pub fn smartlist_tracks_impl(
    origin: &EngineOrigin,
    smartlist_id: &str,
) -> Result<SmartlistTracksOut, String> {
    let path = format!("{SMARTLISTS_PATH}/{smartlist_id}/tracks");
    let (status, body) = loopback_get(&origin.host, origin.port, &path)?;
    if status != 200 {
        return Err(smartlists_error(status, &body));
    }
    let doc: serde_json::Value =
        serde_json::from_str(&body).map_err(|e| format!("smartlist tracks is not JSON: {e}"))?;
    let items: Vec<String> = doc
        .get("items")
        .and_then(|v| v.as_array())
        .ok_or_else(|| "smartlist tracks payload has no items array".to_string())?
        .iter()
        .map(|v| {
            v.as_str()
                .map(str::to_string)
                .ok_or_else(|| "smartlist tracks payload has a non-string item".to_string())
        })
        .collect::<Result<_, _>>()?;
    let total = doc
        .get("total")
        .and_then(|v| v.as_u64())
        .ok_or_else(|| "smartlist tracks payload has no total".to_string())?;
    Ok(SmartlistTracksOut {
        smartlist_id: doc
            .get("smartlist_id")
            .and_then(|v| v.as_str())
            .unwrap_or(smartlist_id)
            .to_string(),
        name: doc
            .get("name")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string(),
        rule_summary: doc
            .get("rule_summary")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string(),
        order_by: doc
            .get("order_by")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string(),
        tracks: parse_member_tracks(&doc, &items)?,
        items,
        total,
    })
}

#[tauri::command]
pub fn list_engine_smartlists() -> Result<Vec<SmartlistSummaryOut>, String> {
    let origin = super::engine::resolve_engine_origin()?;
    list_smartlists_impl(&origin)
}

#[tauri::command]
pub fn fetch_smartlist_tracks(smartlist_id: String) -> Result<SmartlistTracksOut, String> {
    let origin = super::engine::resolve_engine_origin()?;
    smartlist_tracks_impl(&origin, &smartlist_id)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn row(sid: &str) -> serde_json::Value {
        serde_json::json!({"stable_id": sid, "file_path": null, "title": "T", "artist": null,
            "album": null, "genre": null, "key": null, "bpm": 124.0, "extra": 1})
    }

    #[test]
    fn member_tracks_follow_items() {
        let doc = serde_json::json!({"tracks": [row("a"), row("b")]});
        let tracks = parse_member_tracks(&doc, &["a".into(), "b".into()]).expect("tracks");
        assert_eq!(tracks.len(), 2);
        assert_eq!(tracks[1].stable_id, "b");
    }

    #[test]
    fn missing_tracks_array_fails() {
        let err = parse_member_tracks(&serde_json::json!({}), &["a".into()]).unwrap_err();
        assert!(err.contains("no tracks array"));
    }

    #[test]
    fn tracks_out_of_line_with_items_fail() {
        let doc = serde_json::json!({"tracks": [row("b")]});
        let err = parse_member_tracks(&doc, &["a".into()]).unwrap_err();
        assert!(err.contains("do not match items"));
    }

    #[test]
    fn not_found_code_is_decoded() {
        let body =
            r#"{"detail":{"code":"SMARTLIST_NOT_FOUND","message":"smartlist not found: x"}}"#;
        assert_eq!(
            smartlists_error(404, body),
            "SMARTLIST_NOT_FOUND: smartlist not found: x"
        );
    }
}
