//! Project large node exports before crossing the process boundary. Date,
//! market, duplicate and price checks are shared with the Python reader.
use calamine::{open_workbook, Data, Reader, Xlsx};
use serde_json::{json, Value};
use std::collections::HashMap;

fn text(value: &Data) -> &str {
    match value {
        Data::String(s) => s.trim(),
        _ => "",
    }
}

fn price(value: &Data) -> Value {
    match value {
        Data::Int(n) => json!(n),
        Data::Float(n) if n.is_finite() => json!(n),
        Data::String(s) => json!(s),
        // All other cell types fail the same slot-specific validation.
        _ => Value::Null,
    }
}

pub fn project(path: &str, slots: &[String]) -> Result<Value, Box<dyn std::error::Error>> {
    if slots.len() != 96 {
        return Err("expected 96 quarter-hours".into());
    }
    let mut book: Xlsx<_> = open_workbook(path)?;
    let mut sheets = Vec::new();
    for title in book.sheet_names().to_vec() {
        let range = book.worksheet_range(&title)?;
        if !matches!(range.start(), Some((0, _))) {
            continue;
        }
        let mut rows = range.rows();
        let Some(header) = rows.next() else { continue };
        let labels: Vec<_> = header.iter().map(text).collect();
        let Some(node) = labels.iter().position(|&s| s == "节点名称") else {
            continue;
        };
        let Some(item) = labels.iter().position(|&s| s == "数据项") else {
            continue;
        };
        let mut positions = HashMap::new();
        for (i, label) in labels.into_iter().enumerate() {
            positions
                .entry(label)
                .and_modify(|v| *v = None)
                .or_insert(Some(i));
        }
        let mut columns = Vec::new();
        let mut invalid = None;
        for slot in slots {
            match positions.get(slot.as_str()) {
                Some(Some(i)) => columns.push(*i),
                _ => {
                    invalid = Some(slot);
                    break;
                }
            }
        }
        let mut selected = Vec::new();
        if invalid.is_none() {
            for row in rows {
                let name = text(&row[node]);
                let province = name == "全省" && title.contains("全省");
                if province || name.contains("海风") || name.contains("升压站") {
                    let values = columns.iter().map(|&i| price(&row[i])).collect::<Vec<_>>();
                    selected.push((name, text(&row[item]), values));
                }
            }
        }
        sheets.push(json!({"title":title,"invalid":invalid,"rows":selected}));
    }
    Ok(json!({"protocol":1,"sheets":sheets}))
}
