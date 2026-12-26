//! Project a saved worksheet to its requested rows. Decoding cells, styles,
//! cached results and shared formulas stays with the independent openpyxl reader.
use quick_xml::{events::Event, Reader, Writer};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    fs::File,
    io::{BufRead, BufReader},
};
use zip::ZipArchive;

type Error = Box<dyn std::error::Error>;

#[derive(Deserialize)]
struct Selection {
    part: String,
    rows: Vec<u32>,
}

fn project(source: impl BufRead, rows: &[u32]) -> Result<String, Error> {
    if rows.is_empty()
        || rows[0] == 0
        || rows.last().unwrap() > &1_048_576
        || rows.windows(2).any(|r| r[0] >= r[1])
    {
        return Err("invalid snapshot rows".into());
    }
    let mut reader = Reader::from_reader(source);
    reader.config_mut().expand_empty_elements = true;
    let mut writer = Writer::new(Vec::new());
    let mut buffer = Vec::new();
    let mut depth = 0;
    let mut data = false;
    let mut found = false;
    let mut last = 0;
    let mut row_start = 0;
    let mut keep = false;
    loop {
        let event = reader.read_event_into(&mut buffer)?;
        match &event {
            Event::Eof => break,
            Event::Start(tag) => {
                depth += 1;
                let name = tag.local_name();
                match depth {
                    1 if name.as_ref() != b"worksheet" => return Err("expected worksheet".into()),
                    2 if name.as_ref() == b"sheetData" => {
                        if found {
                            return Err("duplicate sheetData".into());
                        }
                        data = true;
                        found = true;
                    }
                    3 if data => {
                        if name.as_ref() != b"row" {
                            return Err("unexpected sheetData child".into());
                        }
                        let attr = tag
                            .try_get_attribute("r")?
                            .ok_or("missing snapshot row number")?;
                        let row = std::str::from_utf8(&attr.value)?.parse::<u32>()?;
                        if row <= last || row > 1_048_576 {
                            return Err("invalid worksheet row order".into());
                        }
                        last = row;
                        row_start = writer.get_ref().len();
                        keep = rows.binary_search(&row).is_ok();
                    }
                    // A shared master can precede all selected rows. Keep it so
                    // openpyxl can translate its references at the destination.
                    5 if data && !keep && name.as_ref() == b"f" => {
                        keep = tag
                            .try_get_attribute("t")?
                            .is_some_and(|a| a.value.as_ref() == b"shared");
                    }
                    _ => (),
                }
            }
            _ => (),
        }
        let end = matches!(event, Event::End(_));
        writer.write_event(event)?;
        if end {
            if depth == 3 && data && !keep {
                writer.get_mut().truncate(row_start);
            }
            if depth == 2 {
                data = false;
            }
            depth -= 1;
        }
        buffer.clear();
    }
    if !found || depth != 0 {
        return Err("incomplete snapshot worksheet".into());
    }
    Ok(String::from_utf8(writer.into_inner())?)
}

pub fn read(path: &str, payload: Value) -> Result<Value, Error> {
    let selections: Vec<Selection> = serde_json::from_value(payload)?;
    let mut zip = ZipArchive::new(File::open(path)?)?;
    let mut sheets = Vec::new();
    for selection in selections {
        let source = BufReader::new(zip.by_name(&selection.part)?);
        sheets.push((selection.part, project(source, &selection.rows)?));
    }
    Ok(json!({"protocol":1, "sheets":sheets}))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn skips_unrequested_rows_but_preserves_shared_masters_and_entities() {
        let xml = r#"<worksheet><sheetData><row r="1"><c><f t="shared" si="0">B1</f></c></row><row r="3"><c><v>999</v></c></row><row r="9"><c><v>&amp;&#65;</v></c></row></sheetData></worksheet>"#;
        let result = project(xml.as_bytes(), &[2, 9]).unwrap();
        assert_eq!(
            result,
            xml.replace(r#"<row r="3"><c><v>999</v></c></row>"#, "")
        );
    }

    #[test]
    fn rejects_bad_order_and_truncated_input() {
        for xml in [
            r#"<worksheet><sheetData><row r="2"/><row r="1"/></sheetData></worksheet>"#,
            r#"<worksheet><sheetData><row r="1">"#,
            r#"<worksheet><sheetData><row/></sheetData></worksheet>"#,
        ] {
            assert!(project(xml.as_bytes(), &[1]).is_err());
        }
    }
}
