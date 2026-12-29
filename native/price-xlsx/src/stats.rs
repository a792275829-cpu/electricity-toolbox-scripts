//! Fast worksheet count and dimension-based row total without reading sharedStrings.
use quick_xml::{events::Event, Reader};
use serde_json::{json, Value};
use std::{
    collections::HashMap,
    fs::File,
    io::{BufReader, Read},
};
use zip::ZipArchive;

type Error = Box<dyn std::error::Error>;

fn resolve_sheet_path(target: &str) -> Result<String, Error> {
    let full = if let Some(absolute) = target.strip_prefix('/') {
        absolute.to_string()
    } else {
        format!("xl/{target}")
    };
    let mut parts = Vec::new();
    for part in full.split('/') {
        match part {
            "" | "." => (),
            ".." => {
                parts.pop().ok_or("invalid worksheet relationship")?;
            }
            other => parts.push(other),
        }
    }
    Ok(parts.join("/"))
}

fn parse_coord_row(text: &str) -> Result<u32, Error> {
    let mut seen_col = false;
    let mut row = 0_u32;
    let mut seen_digit = false;
    for b in text.bytes() {
        if b == b'$' {
            continue;
        }
        if b.is_ascii_uppercase() && !seen_digit {
            seen_col = true;
        } else if b.is_ascii_digit() {
            seen_digit = true;
            row = row
                .checked_mul(10)
                .and_then(|v| v.checked_add((b - b'0') as u32))
                .ok_or("row overflow")?;
        } else {
            return Err("invalid dimension coordinate".into());
        }
    }
    if !seen_col || !seen_digit || row == 0 || row > 1_048_576 {
        return Err("invalid dimension coordinate".into());
    }
    Ok(row)
}

fn parse_dimension_max_row(reference: &str) -> Result<u32, Error> {
    let end = reference
        .split_once(':')
        .map_or(reference, |(_, right)| right);
    parse_coord_row(end)
}

fn read_sheet_max_row(source: impl std::io::BufRead) -> Result<u32, Error> {
    let mut reader = Reader::from_reader(source);
    let mut buf = Vec::new();
    loop {
        match reader.read_event_into(&mut buf)? {
            Event::Start(e) | Event::Empty(e) => match e.local_name().as_ref() {
                b"dimension" => {
                    let attr = e
                        .try_get_attribute("ref")?
                        .ok_or("missing dimension ref")?;
                    let reference = std::str::from_utf8(&attr.value)?;
                    return parse_dimension_max_row(reference);
                }
                b"sheetData" => return Err("missing worksheet dimension".into()),
                _ => (),
            },
            Event::Eof => return Err("missing worksheet dimension".into()),
            _ => (),
        }
        buf.clear();
    }
}

pub fn read(path: &str) -> Result<Value, Error> {
    let mut zip = ZipArchive::new(File::open(path)?)?;
    let mut rels_xml = String::new();
    zip.by_name("xl/_rels/workbook.xml.rels")?
        .read_to_string(&mut rels_xml)?;
    let mut rels: HashMap<String, (String, String)> = HashMap::new();
    {
        let mut reader = Reader::from_str(&rels_xml);
        loop {
            match reader.read_event()? {
                Event::Start(e) | Event::Empty(e) if e.local_name().as_ref() == b"Relationship" => {
                    let mut id = None;
                    let mut target = None;
                    let mut rel_type = String::new();
                    for attr in e.attributes() {
                        let attr = attr?;
                        match attr.key.local_name().as_ref() {
                            b"Id" => {
                                id = Some(
                                    attr.decoded_and_normalized_value(
                                        quick_xml::XmlVersion::Implicit1_0,
                                        reader.decoder(),
                                    )?
                                    .into_owned(),
                                )
                            }
                            b"Target" => {
                                target = Some(
                                    attr.decoded_and_normalized_value(
                                        quick_xml::XmlVersion::Implicit1_0,
                                        reader.decoder(),
                                    )?
                                    .into_owned(),
                                )
                            }
                            b"Type" => {
                                rel_type = attr
                                    .decoded_and_normalized_value(
                                        quick_xml::XmlVersion::Implicit1_0,
                                        reader.decoder(),
                                    )?
                                    .into_owned()
                            }
                            _ => (),
                        }
                    }
                    if let (Some(id), Some(target)) = (id, target) {
                        rels.insert(id, (resolve_sheet_path(&target)?, rel_type));
                    }
                }
                Event::Eof => break,
                _ => (),
            }
        }
    }

    let mut wb_xml = String::new();
    zip.by_name("xl/workbook.xml")?.read_to_string(&mut wb_xml)?;
    let mut parts = Vec::new();
    {
        let mut reader = Reader::from_str(&wb_xml);
        loop {
            match reader.read_event()? {
                Event::Start(e) | Event::Empty(e) if e.local_name().as_ref() == b"sheet" => {
                    let mut r_id = None;
                    for attr in e.attributes() {
                        let attr = attr?;
                        if attr.key.local_name().as_ref() == b"id" {
                            r_id = Some(
                                attr.decoded_and_normalized_value(
                                    quick_xml::XmlVersion::Implicit1_0,
                                    reader.decoder(),
                                )?
                                .into_owned(),
                            );
                        }
                    }
                    if let Some(id) = r_id {
                        if let Some((part, rel_type)) = rels.get(&id) {
                            if !rel_type.contains("chartsheet") {
                                parts.push(part.clone());
                            }
                        }
                    }
                }
                Event::Eof => break,
                _ => (),
            }
        }
    }

    let mut total_rows: u64 = 0;
    for part in &parts {
        let entry = zip.by_name(part)?;
        let max_row = read_sheet_max_row(BufReader::with_capacity(8 * 1024, entry))?;
        total_rows += u64::from(max_row.saturating_sub(1));
    }

    Ok(json!({
        "protocol": 1,
        "rows": total_rows,
        "sheets": parts.len()
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_dimension_range_and_single_cell() {
        let xml_range = br#"<?xml version="1.0"?><worksheet><dimension ref="A1:CV251"/><sheetData/></worksheet>"#;
        assert_eq!(read_sheet_max_row(&xml_range[..]).unwrap(), 251);

        let xml_single = br#"<worksheet><dimension ref="A1"/><sheetData/></worksheet>"#;
        assert_eq!(read_sheet_max_row(&xml_single[..]).unwrap(), 1);
    }

    #[test]
    fn errors_when_dimension_is_missing() {
        let xml = br#"<worksheet><sheetData><row r="1"/></sheetData></worksheet>"#;
        assert!(read_sheet_max_row(&xml[..]).is_err());
    }
}
