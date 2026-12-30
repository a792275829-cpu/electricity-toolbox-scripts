//! Selective worksheet reader with style indices, merges, and row/column dimensions.
use quick_xml::{escape::resolve_xml_entity, events::Event, Reader};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, HashSet},
    fs::File,
    io::{BufReader, Read},
};
use zip::ZipArchive;

type Error = Box<dyn std::error::Error>;

fn read_zip_string(zip: &mut ZipArchive<File>, path: &str) -> Result<String, Error> {
    let mut text = String::new();
    zip.by_name(path)?.read_to_string(&mut text)?;
    Ok(text)
}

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

fn decode_openpyxl_escapes(text: &str) -> String {
    let bytes = text.as_bytes();
    if bytes.len() < 7 || !text.contains("_x") {
        return text.to_string();
    }
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < bytes.len() {
        if i + 7 <= bytes.len()
            && bytes[i] == b'_'
            && bytes[i + 1] == b'x'
            && bytes[i + 6] == b'_'
            && bytes[i + 2..i + 6].iter().all(|b| b.is_ascii_hexdigit())
        {
            if let Ok(code) = u32::from_str_radix(&text[i + 2..i + 6], 16) {
                if let Some(ch) = char::from_u32(code) {
                    out.push(ch);
                    i += 7;
                    continue;
                }
            }
        }
        let ch = text[i..].chars().next().unwrap();
        out.push(ch);
        i += ch.len_utf8();
    }
    out
}

fn parse_coord_bytes(bytes: &[u8]) -> Result<(u32, u32), Error> {
    let mut col = 0_u32;
    let mut row = 0_u32;
    let mut seen_digit = false;
    for &b in bytes {
        if b == b'$' {
            continue;
        }
        if b.is_ascii_uppercase() && !seen_digit {
            col = col
                .checked_mul(26)
                .and_then(|n| n.checked_add((b - b'A' + 1) as u32))
                .ok_or("column overflow")?;
        } else if b.is_ascii_digit() {
            seen_digit = true;
            row = row
                .checked_mul(10)
                .and_then(|n| n.checked_add((b - b'0') as u32))
                .ok_or("row overflow")?;
        } else {
            return Err("unsupported cell coordinate".into());
        }
    }
    if row == 0 || col == 0 || row > 1_048_576 || col > 16_384 {
        return Err("invalid cell coordinate".into());
    }
    Ok((row, col))
}

fn parse_range_bounds(ref_text: &str) -> Result<(u32, u32, u32, u32), Error> {
    if let Some((start, end)) = ref_text.split_once(':') {
        let (top, left) = parse_coord_bytes(start.as_bytes())?;
        let (bottom, right) = parse_coord_bytes(end.as_bytes())?;
        Ok((left, top, right, bottom))
    } else {
        let (row, col) = parse_coord_bytes(ref_text.as_bytes())?;
        Ok((col, row, col, row))
    }
}

fn read_shared_strings(zip: &mut ZipArchive<File>) -> Result<Vec<String>, Error> {
    let file = match zip.by_name("xl/sharedStrings.xml") {
        Ok(f) => f,
        Err(_) => return Ok(Vec::new()),
    };
    let mut reader = Reader::from_reader(BufReader::with_capacity(64 * 1024, file));
    reader.config_mut().expand_empty_elements = true;
    let mut buf = Vec::new();
    let mut strings = Vec::new();
    let mut in_si = false;
    let mut in_t = false;
    let mut phonetic_depth = 0_u32;
    let mut current = String::new();
    loop {
        match reader.read_event_into(&mut buf)? {
            Event::Start(e) => match e.local_name().as_ref() {
                b"si" => {
                    in_si = true;
                    current.clear();
                }
                b"rPh" if in_si => phonetic_depth += 1,
                b"t" if in_si && phonetic_depth == 0 => in_t = true,
                _ => (),
            },
            Event::End(e) => match e.local_name().as_ref() {
                b"si" => {
                    in_si = false;
                    strings.push(decode_openpyxl_escapes(&current));
                    current.clear();
                }
                b"rPh" if in_si => phonetic_depth = phonetic_depth.saturating_sub(1),
                b"t" if in_si && phonetic_depth == 0 => in_t = false,
                _ => (),
            },
            Event::Text(e) if in_t => current.push_str(&e.decode()?),
            Event::GeneralRef(e) if in_t => {
                if let Some(ch) = e.resolve_char_ref()? {
                    current.push(ch);
                } else {
                    let name = e.decode()?;
                    let resolved =
                        resolve_xml_entity(&name).ok_or("unknown XML entity in sharedStrings")?;
                    current.push_str(resolved);
                }
            }
            Event::CData(e) if in_t => current.push_str(&String::from_utf8_lossy(e.as_ref())),
            Event::Eof => break,
            _ => (),
        }
        buf.clear();
    }
    Ok(strings)
}

#[derive(Deserialize, Default)]
struct StyledPayload {
    #[serde(default)]
    prefixes: Vec<String>,
    #[serde(default)]
    eager_limit: usize,
}

fn read_workbook_sheets(
    zip: &mut ZipArchive<File>,
) -> Result<(bool, Vec<(String, String)>), Error> {
    let wb_xml = read_zip_string(zip, "xl/workbook.xml")?;
    let mut epoch1904 = false;
    let mut raw_sheets = Vec::new();
    {
        let mut reader = Reader::from_str(&wb_xml);
        reader.config_mut().expand_empty_elements = true;
        loop {
            match reader.read_event()? {
                Event::Start(e) => match e.local_name().as_ref() {
                    b"workbookPr" => {
                        for attr in e.attributes() {
                            let attr = attr?;
                            if attr.key.as_ref() == b"date1904" {
                                let v = attr.decoded_and_normalized_value(
                                    quick_xml::XmlVersion::Implicit1_0,
                                    reader.decoder(),
                                )?;
                                epoch1904 = matches!(v.as_ref(), "1" | "true");
                            }
                        }
                    }
                    b"sheet" => {
                        let mut name = None;
                        let mut rid = None;
                        for attr in e.attributes() {
                            let attr = attr?;
                            let key = attr.key.as_ref();
                            if key == b"name" {
                                name = Some(
                                    attr.decoded_and_normalized_value(
                                        quick_xml::XmlVersion::Implicit1_0,
                                        reader.decoder(),
                                    )?
                                    .into_owned(),
                                );
                            } else if key.ends_with(b":id") {
                                rid = Some(
                                    attr.decoded_and_normalized_value(
                                        quick_xml::XmlVersion::Implicit1_0,
                                        reader.decoder(),
                                    )?
                                    .into_owned(),
                                );
                            }
                        }
                        raw_sheets.push((
                            name.ok_or("missing sheet name")?,
                            rid.ok_or("missing sheet relationship")?,
                        ));
                    }
                    _ => (),
                },
                Event::Eof => break,
                _ => (),
            }
        }
    }

    let rels_xml = read_zip_string(zip, "xl/_rels/workbook.xml.rels")?;
    let mut rels: BTreeMap<String, (String, String)> = BTreeMap::new();
    {
        let mut reader = Reader::from_str(&rels_xml);
        reader.config_mut().expand_empty_elements = true;
        loop {
            match reader.read_event()? {
                Event::Start(e) if e.local_name().as_ref() == b"Relationship" => {
                    let mut id = None;
                    let mut target = None;
                    let mut rel_type = String::new();
                    for attr in e.attributes() {
                        let attr = attr?;
                        match attr.key.as_ref() {
                            b"Id" => {
                                id = Some(
                                    attr.decoded_and_normalized_value(
                                        quick_xml::XmlVersion::Implicit1_0,
                                        reader.decoder(),
                                    )?
                                    .into_owned(),
                                );
                            }
                            b"Target" => {
                                target = Some(
                                    attr.decoded_and_normalized_value(
                                        quick_xml::XmlVersion::Implicit1_0,
                                        reader.decoder(),
                                    )?
                                    .into_owned(),
                                );
                            }
                            b"Type" => {
                                rel_type = attr
                                    .decoded_and_normalized_value(
                                        quick_xml::XmlVersion::Implicit1_0,
                                        reader.decoder(),
                                    )?
                                    .into_owned();
                            }
                            _ => (),
                        }
                    }
                    if let (Some(i), Some(t)) = (id, target) {
                        rels.insert(i, (t, rel_type));
                    }
                }
                Event::Eof => break,
                _ => (),
            }
        }
    }

    let mut sheets = Vec::new();
    for (name, rid) in raw_sheets {
        if let Some((target, rel_type)) = rels.get(&rid) {
            if rel_type.contains("chartsheet") {
                continue;
            }
            sheets.push((name, resolve_sheet_path(target)?));
        }
    }
    Ok((epoch1904, sheets))
}

fn parse_sheet(
    zip: &mut ZipArchive<File>,
    ws_path: &str,
    name: &str,
    shared_strings: &[String],
) -> Result<Value, Error> {
    let ws_file = zip.by_name(ws_path)?;
    let mut reader = Reader::from_reader(BufReader::with_capacity(128 * 1024, ws_file));
    reader.config_mut().expand_empty_elements = true;

    let mut buf = Vec::with_capacity(2048);
    let mut in_sheet_data = false;
    let mut current_row = 0_u32;
    let mut current_col = 0_u32;
    let mut max_row = 0_u32;
    let mut max_col = 0_u32;

    let mut in_cell = false;
    let mut cell_row = 0_u32;
    let mut cell_col = 0_u32;
    let mut cell_kind = "n";
    let mut cell_style: Option<usize> = None;
    let mut in_v = false;
    let mut has_v = false;
    let mut v_buf = String::new();
    let mut in_is = false;
    let mut in_t = false;
    let mut is_rph_depth = 0_u32;

    let mut merges: Vec<String> = Vec::new();
    let mut row_dims: Vec<Value> = Vec::new();
    let mut col_dims: Vec<Value> = Vec::new();
    // Each cell: [row, col, style_opt, kind_code, value]
    // kind_code: 0=blank, 1=number(f64/i64), 2=string, 3=bool, 4=error, 5=iso_date, 6=raw_number_str
    let mut cells: Vec<Value> = Vec::new();

    loop {
        match reader.read_event_into(&mut buf)? {
            Event::Start(e) => match e.local_name().as_ref() {
                b"sheetData" => in_sheet_data = true,
                b"col" => {
                    let mut min_col = None;
                    let mut max_col = None;
                    let mut width = None;
                    let mut hidden = false;
                    for attr in e.attributes() {
                        let attr = attr?;
                        match attr.key.as_ref() {
                            b"min" => {
                                min_col = Some(std::str::from_utf8(&attr.value)?.parse::<u32>()?);
                            }
                            b"max" => {
                                max_col = Some(std::str::from_utf8(&attr.value)?.parse::<u32>()?);
                            }
                            b"hidden" => {
                                hidden = matches!(attr.value.as_ref(), b"1" | b"true" | b"TRUE");
                            }
                            b"width" => {
                                width = std::str::from_utf8(&attr.value)?.parse::<f64>().ok();
                            }
                            _ => (),
                        }
                    }
                    if let Some(min_c) = min_col {
                        col_dims.push(json!([min_c, width, max_col.unwrap_or(min_c), hidden]));
                    }
                }
                b"mergeCell" => {
                    for attr in e.attributes() {
                        let attr = attr?;
                        if attr.key.as_ref() == b"ref" {
                            let ref_str = std::str::from_utf8(&attr.value)?;
                            let (_, _, right, bottom) = parse_range_bounds(ref_str)?;
                            max_row = max_row.max(bottom);
                            max_col = max_col.max(right);
                            merges.push(ref_str.to_string());
                        }
                    }
                }
                b"row" if in_sheet_data => {
                    let mut explicit_row = None;
                    let mut hidden = false;
                    let mut height: Option<f64> = None;
                    for attr in e.attributes() {
                        let attr = attr?;
                        match attr.key.as_ref() {
                            b"r" => {
                                explicit_row =
                                    Some(std::str::from_utf8(&attr.value)?.parse::<u32>()?);
                            }
                            b"hidden" => {
                                hidden = matches!(attr.value.as_ref(), b"1" | b"true" | b"TRUE");
                            }
                            b"ht" => {
                                height = std::str::from_utf8(&attr.value)?.parse::<f64>().ok();
                            }
                            _ => (),
                        }
                    }
                    current_row = explicit_row.unwrap_or(current_row + 1);
                    current_col = 0;
                    if hidden || height.is_some() {
                        row_dims.push(json!([current_row, hidden, height]));
                    }
                }
                b"c" if in_sheet_data => {
                    let mut explicit_coord = None;
                    let mut kind = "n";
                    let mut style = None;
                    for attr in e.attributes() {
                        let attr = attr?;
                        match attr.key.as_ref() {
                            b"r" => explicit_coord = Some(parse_coord_bytes(&attr.value)?),
                            b"t" => {
                                kind = match attr.value.as_ref() {
                                    b"n" => "n",
                                    b"s" => "s",
                                    b"inlineStr" => "inlineStr",
                                    b"str" => "str",
                                    b"b" => "b",
                                    b"e" => "e",
                                    b"d" => "d",
                                    _ => "other",
                                };
                            }
                            b"s" => {
                                style = Some(std::str::from_utf8(&attr.value)?.parse::<usize>()?);
                            }
                            _ => (),
                        }
                    }
                    let (r, c) = explicit_coord.unwrap_or((current_row, current_col + 1));
                    current_col = c;
                    in_cell = true;
                    cell_row = r;
                    cell_col = c;
                    cell_kind = kind;
                    cell_style = style;
                    in_v = false;
                    has_v = false;
                    v_buf.clear();
                    in_is = false;
                    in_t = false;
                    is_rph_depth = 0;
                }
                b"v" if in_cell => in_v = true,
                b"is" if in_cell => in_is = true,
                b"rPh" if in_is => is_rph_depth += 1,
                b"t" if in_is && is_rph_depth == 0 => in_t = true,
                _ => (),
            },
            Event::End(e) => match e.local_name().as_ref() {
                b"sheetData" => in_sheet_data = false,
                b"v" if in_cell => in_v = false,
                b"is" if in_cell => {
                    in_is = false;
                    is_rph_depth = 0;
                }
                b"rPh" if in_is => is_rph_depth = is_rph_depth.saturating_sub(1),
                b"t" if in_is && is_rph_depth == 0 => in_t = false,
                b"c" if in_cell => {
                    in_cell = false;
                    max_row = max_row.max(cell_row);
                    max_col = max_col.max(cell_col);
                    let (kind_code, val) = if !has_v {
                        (0_u8, Value::Null)
                    } else {
                        match cell_kind {
                            "s" => {
                                let idx: usize = v_buf.trim().parse()?;
                                let s = shared_strings
                                    .get(idx)
                                    .ok_or("shared string out of bounds")?;
                                (2_u8, Value::String(s.clone()))
                            }
                            "inlineStr" | "str" => {
                                (2_u8, Value::String(decode_openpyxl_escapes(&v_buf)))
                            }
                            "b" => (
                                3_u8,
                                Value::Bool(matches!(v_buf.trim(), "1" | "true" | "TRUE")),
                            ),
                            "e" => (4_u8, Value::String(v_buf.clone())),
                            "d" => (5_u8, Value::String(v_buf.clone())),
                            _ => {
                                let trimmed = v_buf.trim();
                                if trimmed.is_empty() {
                                    (0_u8, Value::Null)
                                } else if !trimmed.contains(['.', 'e', 'E']) {
                                    if let Ok(iv) = trimmed.parse::<i64>() {
                                        if iv.unsigned_abs() <= (1_u64 << 53) {
                                            (1_u8, Value::from(iv))
                                        } else {
                                            (6_u8, Value::String(trimmed.to_string()))
                                        }
                                    } else {
                                        (6_u8, Value::String(trimmed.to_string()))
                                    }
                                } else if let Ok(fv) = trimmed.parse::<f64>() {
                                    if fv.is_finite() {
                                        (1_u8, Value::from(fv))
                                    } else {
                                        (6_u8, Value::String(trimmed.to_string()))
                                    }
                                } else {
                                    (6_u8, Value::String(trimmed.to_string()))
                                }
                            }
                        }
                    };
                    if kind_code != 0 || cell_style.is_some() {
                        cells.push(json!([cell_row, cell_col, cell_style, kind_code, val]));
                    }
                }
                _ => (),
            },
            Event::Text(e) if in_cell && (in_v || in_t) => {
                has_v = true;
                v_buf.push_str(&e.decode()?);
            }
            Event::GeneralRef(e) if in_cell && (in_v || in_t) => {
                has_v = true;
                if let Some(ch) = e.resolve_char_ref()? {
                    v_buf.push(ch);
                } else {
                    let name = e.decode()?;
                    let resolved =
                        resolve_xml_entity(&name).ok_or("unknown XML entity in worksheet")?;
                    v_buf.push_str(resolved);
                }
            }
            Event::CData(e) if in_cell && (in_v || in_t) => {
                has_v = true;
                v_buf.push_str(&String::from_utf8_lossy(e.as_ref()));
            }
            Event::Eof => break,
            _ => (),
        }
        buf.clear();
    }

    Ok(json!({
        "name": name,
        "max_row": max_row.max(1),
        "max_column": max_col.max(1),
        "merges": merges,
        "rows": row_dims,
        "cols": col_dims,
        "cells": cells,
    }))
}

pub fn read(path: &str, selected: &[String], payload: Value) -> Result<Value, Error> {
    let spec: StyledPayload = if payload.is_null() {
        StyledPayload::default()
    } else {
        serde_json::from_value(payload)?
    };
    let mut zip = ZipArchive::new(File::open(path)?)?;
    let (epoch1904, all_sheets) = read_workbook_sheets(&mut zip)?;
    let sheetnames: Vec<String> = all_sheets.iter().map(|(n, _)| n.clone()).collect();

    let parse_all = (selected.is_empty() && spec.prefixes.is_empty())
        || (spec.eager_limit > 0 && all_sheets.len() <= spec.eager_limit);
    let selected_set: HashSet<&str> = selected.iter().map(String::as_str).collect();

    let targets: Vec<&(String, String)> = all_sheets
        .iter()
        .filter(|(name, _)| {
            if parse_all {
                return true;
            }
            if selected_set.contains(name.as_str()) {
                return true;
            }
            let trimmed = name.trim_start();
            spec.prefixes.iter().any(|p| trimmed.starts_with(p.as_str()))
        })
        .collect();

    let shared_strings = if targets.is_empty() {
        Vec::new()
    } else {
        read_shared_strings(&mut zip)?
    };

    let mut sheets = Vec::with_capacity(targets.len());
    for (name, ws_path) in targets {
        sheets.push(parse_sheet(&mut zip, ws_path, name, &shared_strings)?);
    }

    Ok(json!({
        "protocol": 1,
        "epoch1904": epoch1904,
        "sheetnames": sheetnames,
        "sheets": sheets,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn decodes_openpyxl_hex_escapes() {
        assert_eq!(decode_openpyxl_escapes("甲_x000D_\n乙"), "甲\r\n乙");
        assert_eq!(decode_openpyxl_escapes("普通文本"), "普通文本");
        assert_eq!(decode_openpyxl_escapes("keep_x123_literal"), "keep_x123_literal");
    }
}
