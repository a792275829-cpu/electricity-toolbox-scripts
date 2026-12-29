//! Scoped streaming inspection and sparse XML patching for market-table workbooks.
use crate::frame::write_excel_number;
use quick_xml::{escape::resolve_xml_entity, events::Event, Reader};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, HashMap, HashSet},
    fs::File,
    io::{BufReader, BufWriter, Read, Write},
};
use zip::{write::SimpleFileOptions, CompressionMethod, ZipArchive, ZipWriter};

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

fn parse_range(ref_text: &str) -> Result<[u32; 4], Error> {
    if let Some((start, end)) = ref_text.split_once(':') {
        let (top, left) = parse_coord_bytes(start.as_bytes())?;
        let (bottom, right) = parse_coord_bytes(end.as_bytes())?;
        Ok([left, top, right, bottom])
    } else {
        let (row, col) = parse_coord_bytes(ref_text.as_bytes())?;
        Ok([col, row, col, row])
    }
}

fn col_to_letters(mut col: u32) -> String {
    let mut out = Vec::new();
    while col > 0 {
        col -= 1;
        out.push(b'A' + (col % 26) as u8);
        col /= 26;
    }
    out.reverse();
    String::from_utf8(out).unwrap()
}

fn coord_string(row: u32, col: u32) -> String {
    format!("{}{}", col_to_letters(col), row)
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
                    strings.push(std::mem::take(&mut current));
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
            Event::CData(e) if in_t => current.push_str(&e.decode()?),
            Event::Eof => break,
            _ => (),
        }
        buf.clear();
    }
    Ok(strings)
}

struct StyleMeta {
    format_ids: Vec<u32>,
    custom_formats: BTreeMap<String, String>,
}

#[inline]
fn attr_str(attr: &quick_xml::events::attributes::Attribute<'_>, decoder: quick_xml::Decoder) -> Result<String, Error> {
    Ok(attr
        .decoded_and_normalized_value(quick_xml::XmlVersion::Implicit1_0, decoder)?
        .into_owned())
}

fn read_styles_meta(zip: &mut ZipArchive<File>) -> Result<StyleMeta, Error> {
    let text = match read_zip_string(zip, "xl/styles.xml") {
        Ok(s) => s,
        Err(_) => {
            return Ok(StyleMeta {
                format_ids: vec![0],
                custom_formats: BTreeMap::new(),
            });
        }
    };
    let mut reader = Reader::from_str(&text);
    reader.config_mut().expand_empty_elements = true;
    let mut format_ids = Vec::new();
    let mut custom_formats = BTreeMap::new();
    let mut in_cell_xfs = false;
    loop {
        match reader.read_event()? {
            Event::Start(e) => match e.local_name().as_ref() {
                b"numFmt" => {
                    let mut id = None;
                    let mut code = None;
                    for attr in e.attributes() {
                        let attr = attr?;
                        match attr.key.local_name().as_ref() {
                            b"numFmtId" => id = Some(attr_str(&attr, reader.decoder())?),
                            b"formatCode" => code = Some(attr_str(&attr, reader.decoder())?),
                            _ => (),
                        }
                    }
                    if let (Some(id), Some(code)) = (id, code) {
                        custom_formats.insert(id, code);
                    }
                }
                b"cellXfs" => in_cell_xfs = true,
                b"xf" if in_cell_xfs => {
                    let mut num_fmt_id = 0_u32;
                    for attr in e.attributes() {
                        let attr = attr?;
                        if attr.key.local_name().as_ref() == b"numFmtId" {
                            num_fmt_id = attr_str(&attr, reader.decoder())?.parse::<u32>()?;
                        }
                    }
                    format_ids.push(num_fmt_id);
                }
                _ => (),
            },
            Event::End(e) if e.local_name().as_ref() == b"cellXfs" => in_cell_xfs = false,
            Event::Eof => break,
            _ => (),
        }
    }
    if format_ids.is_empty() {
        format_ids.push(0);
    }
    Ok(StyleMeta {
        format_ids,
        custom_formats,
    })
}

struct WorkbookMeta {
    epoch1904: bool,
    sheets: Vec<(String, String)>, // (name, zip_path)
}

fn read_workbook_meta(zip: &mut ZipArchive<File>) -> Result<WorkbookMeta, Error> {
    let rels_xml = read_zip_string(zip, "xl/_rels/workbook.xml.rels")?;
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
                            b"Id" => id = Some(attr_str(&attr, reader.decoder())?),
                            b"Target" => target = Some(attr_str(&attr, reader.decoder())?),
                            b"Type" => rel_type = attr_str(&attr, reader.decoder())?,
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

    let wb_xml = read_zip_string(zip, "xl/workbook.xml")?;
    let mut epoch1904 = false;
    let mut sheets = Vec::new();
    {
        let mut reader = Reader::from_str(&wb_xml);
        loop {
            match reader.read_event()? {
                Event::Start(e) | Event::Empty(e) => match e.local_name().as_ref() {
                    b"workbookPr" => {
                        for attr in e.attributes() {
                            let attr = attr?;
                            if attr.key.local_name().as_ref() == b"date1904" {
                                let v = attr_str(&attr, reader.decoder())?;
                                epoch1904 = v == "1" || v.eq_ignore_ascii_case("true");
                            }
                        }
                    }
                    b"sheet" => {
                        let mut name = None;
                        let mut r_id = None;
                        for attr in e.attributes() {
                            let attr = attr?;
                            match attr.key.local_name().as_ref() {
                                b"name" => name = Some(attr_str(&attr, reader.decoder())?),
                                b"id" => r_id = Some(attr_str(&attr, reader.decoder())?),
                                _ => (),
                            }
                        }
                        if let (Some(name), Some(id)) = (name, r_id) {
                            if let Some((part, rel_type)) = rels.get(&id) {
                                if !rel_type.contains("chartsheet") {
                                    sheets.push((name, part.clone()));
                                }
                            }
                        }
                    }
                    _ => (),
                },
                Event::Eof => break,
                _ => (),
            }
        }
    }
    Ok(WorkbookMeta { epoch1904, sheets })
}

#[derive(Deserialize)]
struct InspectPayload {
    #[serde(default)]
    sheets: Vec<String>,
}

fn inspect_sheet(
    zip: &mut ZipArchive<File>,
    part: &str,
    shared_strings: &[String],
) -> Result<Value, Error> {
    let entry = zip.by_name(part)?;
    let mut reader = Reader::from_reader(BufReader::with_capacity(64 * 1024, entry));
    reader.config_mut().expand_empty_elements = true;
    let mut buf = Vec::new();

    let mut max_row = 0_u32;
    let mut max_col = 0_u32;
    let mut max_non_empty_row = 0_u32;
    let mut merges: Vec<[u32; 4]> = Vec::new();
    let mut formula_ranges: Vec<[u32; 4]> = Vec::new();
    let mut row_heights: BTreeMap<String, f64> = BTreeMap::new();
    let mut rows_map: BTreeMap<String, Vec<Value>> = BTreeMap::new();

    let mut cur_row = 0_u32;
    let mut cur_row_cells: Vec<Value> = Vec::new();
    let mut in_cell = false;
    let mut cell_row = 0_u32;
    let mut cell_col = 0_u32;
    let mut cell_style = 0_usize;
    let mut cell_type = String::new();
    let mut in_v = false;
    let mut in_f = false;
    let mut in_is = false;
    let mut in_t = false;
    let mut phonetic_depth = 0_u32;
    let mut has_f = false;
    let mut has_v = false;
    let mut v_text = String::new();
    let mut f_text = String::new();
    let mut is_text = String::new();

    loop {
        match reader.read_event_into(&mut buf)? {
            Event::Start(e) => match e.local_name().as_ref() {
                b"dimension" => {
                    if let Some(attr) = e.try_get_attribute("ref")? {
                        let r = parse_range(std::str::from_utf8(&attr.value)?)?;
                        max_col = max_col.max(r[2]);
                        max_row = max_row.max(r[3]);
                    }
                }
                b"mergeCell" => {
                    if let Some(attr) = e.try_get_attribute("ref")? {
                        let r = parse_range(std::str::from_utf8(&attr.value)?)?;
                        max_col = max_col.max(r[2]);
                        max_row = max_row.max(r[3]);
                        merges.push(r);
                    }
                }
                b"row" => {
                    cur_row = 0;
                    cur_row_cells.clear();
                    let mut ht: Option<f64> = None;
                    for attr in e.attributes() {
                        let attr = attr?;
                        match attr.key.local_name().as_ref() {
                            b"r" => cur_row = std::str::from_utf8(&attr.value)?.parse()?,
                            b"ht" => {
                                if let Ok(v) = std::str::from_utf8(&attr.value)?.parse::<f64>() {
                                    ht = Some(v);
                                }
                            }
                            _ => (),
                        }
                    }
                    if cur_row > 0 {
                        max_row = max_row.max(cur_row);
                        if let Some(h) = ht {
                            row_heights.insert(cur_row.to_string(), h);
                        }
                    }
                }
                b"c" => {
                    in_cell = true;
                    cell_row = cur_row;
                    cell_col = 0;
                    cell_style = 0;
                    cell_type.clear();
                    has_f = false;
                    has_v = false;
                    v_text.clear();
                    f_text.clear();
                    is_text.clear();
                    for attr in e.attributes() {
                        let attr = attr?;
                        match attr.key.local_name().as_ref() {
                            b"r" => {
                                let (r, c) = parse_coord_bytes(&attr.value)?;
                                cell_row = r;
                                cell_col = c;
                            }
                            b"s" => {
                                cell_style = std::str::from_utf8(&attr.value)?.parse()?;
                            }
                            b"t" => {
                                cell_type = std::str::from_utf8(&attr.value)?.to_string();
                            }
                            _ => (),
                        }
                    }
                    if cell_row > 0 && cell_col > 0 {
                        max_row = max_row.max(cell_row);
                        max_col = max_col.max(cell_col);
                    }
                }
                b"f" if in_cell => {
                    has_f = true;
                    in_f = true;
                    for attr in e.attributes() {
                        let attr = attr?;
                        if attr.key.local_name().as_ref() == b"ref" {
                            let r = parse_range(std::str::from_utf8(&attr.value)?)?;
                            formula_ranges.push(r);
                        }
                    }
                }
                b"v" if in_cell => {
                    has_v = true;
                    in_v = true;
                }
                b"is" if in_cell => in_is = true,
                b"rPh" if in_is => phonetic_depth += 1,
                b"t" if in_is && phonetic_depth == 0 => in_t = true,
                _ => (),
            },
            Event::End(e) => match e.local_name().as_ref() {
                b"f" if in_cell => in_f = false,
                b"v" if in_cell => in_v = false,
                b"is" if in_cell => in_is = false,
                b"rPh" if in_is => phonetic_depth = phonetic_depth.saturating_sub(1),
                b"t" if in_is && phonetic_depth == 0 => in_t = false,
                b"c" if in_cell => {
                    in_cell = false;
                    if cell_row == 0 || cell_col == 0 {
                        continue;
                    }
                    let (kind, val, non_empty) = if has_f {
                        let formula = if f_text.starts_with('=') {
                            f_text.clone()
                        } else {
                            format!("={f_text}")
                        };
                        ("f", Value::String(formula), true)
                    } else if cell_type == "inlineStr" {
                        let ne = !is_text.is_empty();
                        ("s", Value::String(is_text.clone()), ne)
                    } else if !has_v {
                        ("empty", Value::Null, false)
                    } else {
                        match cell_type.as_str() {
                            "s" => {
                                let idx: usize = v_text.trim().parse()?;
                                let s = shared_strings
                                    .get(idx)
                                    .ok_or("sharedString index out of range")?;
                                let ne = !s.is_empty();
                                ("s", Value::String(s.clone()), ne)
                            }
                            "str" => {
                                let ne = !v_text.is_empty();
                                ("s", Value::String(v_text.clone()), ne)
                            }
                            "b" => ("b", Value::Bool(v_text.trim() == "1"), true),
                            "e" => ("e", Value::String(v_text.clone()), !v_text.is_empty()),
                            "d" => ("d", Value::String(v_text.clone()), !v_text.is_empty()),
                            _ => {
                                let trimmed = v_text.trim();
                                if trimmed.is_empty() {
                                    ("empty", Value::Null, false)
                                } else if let Ok(iv) = trimmed.parse::<i64>() {
                                    ("n", json!(iv), true)
                                } else if let Ok(fv) = trimmed.parse::<f64>() {
                                    if fv.is_finite() {
                                        ("n", json!(fv), true)
                                    } else {
                                        ("s", Value::String(trimmed.to_string()), true)
                                    }
                                } else {
                                    ("s", Value::String(trimmed.to_string()), true)
                                }
                            }
                        }
                    };
                    if non_empty {
                        max_non_empty_row = max_non_empty_row.max(cell_row);
                    }
                    if kind != "empty" || cell_style != 0 {
                        cur_row_cells.push(json!([cell_col, cell_style, kind, val]));
                    }
                }
                b"row" => {
                    if cur_row > 0 && !cur_row_cells.is_empty() {
                        rows_map.insert(cur_row.to_string(), std::mem::take(&mut cur_row_cells));
                    }
                    cur_row = 0;
                }
                _ => (),
            },
            Event::Text(e) => {
                if in_f {
                    f_text.push_str(&e.decode()?);
                } else if in_v {
                    v_text.push_str(&e.decode()?);
                } else if in_t {
                    is_text.push_str(&e.decode()?);
                }
            }
            Event::GeneralRef(e) => {
                let resolved = if let Some(ch) = e.resolve_char_ref()? {
                    ch.to_string()
                } else {
                    let name = e.decode()?;
                    resolve_xml_entity(&name)
                        .ok_or("unknown XML entity in worksheet")?
                        .to_string()
                };
                if in_f {
                    f_text.push_str(&resolved);
                } else if in_v {
                    v_text.push_str(&resolved);
                } else if in_t {
                    is_text.push_str(&resolved);
                }
            }
            Event::CData(e) => {
                let s = e.decode()?;
                if in_f {
                    f_text.push_str(&s);
                } else if in_v {
                    v_text.push_str(&s);
                } else if in_t {
                    is_text.push_str(&s);
                }
            }
            Event::Eof => break,
            _ => (),
        }
        buf.clear();
    }

    Ok(json!({
        "part": part,
        "max_row": max_row.max(1),
        "max_col": max_col.max(1),
        "max_non_empty_row": max_non_empty_row,
        "merges": merges,
        "formula_ranges": formula_ranges,
        "row_heights": row_heights,
        "rows": rows_map,
    }))
}

pub fn inspect(path: &str, payload: Value) -> Result<Value, Error> {
    let req: InspectPayload = serde_json::from_value(payload)?;
    let mut zip = ZipArchive::new(File::open(path)?)?;
    let wb = read_workbook_meta(&mut zip)?;
    let styles = read_styles_meta(&mut zip)?;
    let shared_strings = read_shared_strings(&mut zip)?;

    let wanted: HashSet<&str> = req.sheets.iter().map(|s| s.as_str()).collect();
    let sheetnames: Vec<String> = wb.sheets.iter().map(|(n, _)| n.clone()).collect();
    let mut inspected = serde_json::Map::new();
    for (name, part) in &wb.sheets {
        if !wanted.is_empty() && !wanted.contains(name.as_str()) {
            continue;
        }
        inspected.insert(name.clone(), inspect_sheet(&mut zip, part, &shared_strings)?);
    }

    Ok(json!({
        "protocol": 1,
        "epoch1904": wb.epoch1904,
        "sheetnames": sheetnames,
        "format_ids": styles.format_ids,
        "custom_formats": styles.custom_formats,
        "sheets": Value::Object(inspected),
    }))
}

// ---------------------------------------------------------------------------
// Sparse XML patching (`patch_market`)
// ---------------------------------------------------------------------------

#[derive(Deserialize)]
struct NewStyleSpec {
    base_style: usize,
    num_fmt_id: Option<u32>,
    custom_format_code: Option<String>,
}

#[derive(Deserialize)]
struct ExtendRowSpec {
    row: u32,
    date_serial: f64,
    date_style: usize,
}

#[derive(Deserialize)]
struct ExtendSpec {
    template_row: u32,
    #[serde(default)]
    template_styles: Vec<[u32; 2]>,
    rows: Vec<ExtendRowSpec>,
}

#[derive(Deserialize)]
struct CellWriteSpec {
    row: u32,
    col: u32,
    kind: String, // "n" | "s" | "b" | "null"
    #[serde(default)]
    value: Value,
    style: Option<usize>,
}

#[derive(Deserialize)]
struct SheetPatchSpec {
    part: String,
    #[serde(default)]
    extend: Option<ExtendSpec>,
    #[serde(default)]
    writes: Vec<CellWriteSpec>,
}

#[derive(Deserialize)]
struct PatchPayload {
    output: String,
    #[serde(default)]
    new_styles: Vec<NewStyleSpec>,
    sheets: Vec<SheetPatchSpec>,
}

fn xml_escape(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for ch in text.chars() {
        match ch {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            _ => out.push(ch),
        }
    }
    out
}

fn format_cell_xml(write: &CellWriteSpec, scratch: &mut String) -> Result<String, Error> {
    let coord = coord_string(write.row, write.col);
    let style_attr = match write.style {
        Some(s) if s > 0 => format!(r#" s="{s}""#),
        _ => String::new(),
    };
    match write.kind.as_str() {
        "null" => {
            if style_attr.is_empty() {
                Ok(format!(r#"<c r="{coord}"/>"#))
            } else {
                Ok(format!(r#"<c r="{coord}"{style_attr}/>"#))
            }
        }
        "n" => {
            let num = write.value.as_f64().ok_or("expected numeric value")?;
            let mut num_buf = Vec::with_capacity(32);
            write_excel_number(&mut num_buf, num, scratch)?;
            let num_str = std::str::from_utf8(&num_buf)?;
            Ok(format!(r#"<c r="{coord}"{style_attr}><v>{num_str}</v></c>"#))
        }
        "b" => {
            let b = write.value.as_bool().ok_or("expected boolean value")?;
            let bit = if b { "1" } else { "0" };
            Ok(format!(
                r#"<c r="{coord}"{style_attr} t="b"><v>{bit}</v></c>"#
            ))
        }
        "s" => {
            let s = write.value.as_str().ok_or("expected string value")?;
            let escaped = xml_escape(s);
            let preserve = if s.starts_with(char::is_whitespace)
                || s.ends_with(char::is_whitespace)
                || s.contains('\n')
                || s.contains('\r')
            {
                r#" xml:space="preserve""#
            } else {
                ""
            };
            Ok(format!(
                r#"<c r="{coord}"{style_attr} t="inlineStr"><is><t{preserve}>{escaped}</t></is></c>"#
            ))
        }
        "f" => {
            let s = write.value.as_str().ok_or("expected formula string")?;
            let body = s.strip_prefix('=').unwrap_or(s);
            Ok(format!(
                r#"<c r="{coord}"{style_attr}><f>{}</f></c>"#,
                xml_escape(body)
            ))
        }
        other => Err(format!("unsupported write kind: {other}").into()),
    }
}

/// Patch `xl/styles.xml` by appending cloned `<xf>` entries inside `<cellXfs>`
/// (and optional custom `<numFmt>` entries inside `<numFmts>`).
fn patch_styles_xml(styles_xml: &str, specs: &[NewStyleSpec]) -> Result<String, Error> {
    if specs.is_empty() {
        return Ok(styles_xml.to_string());
    }
    let mut xml = styles_xml.to_string();

    // Parse existing custom numFmts to find max custom id >= 164 and existing codes.
    let mut code_to_id: HashMap<String, u32> = HashMap::new();
    let mut max_custom_id = 163_u32;
    {
        let mut reader = Reader::from_str(&xml);
        loop {
            match reader.read_event()? {
                Event::Start(e) | Event::Empty(e) if e.local_name().as_ref() == b"numFmt" => {
                    let mut id = None;
                    let mut code = None;
                    for attr in e.attributes() {
                        let attr = attr?;
                        match attr.key.local_name().as_ref() {
                            b"numFmtId" => id = attr_str(&attr, reader.decoder())?.parse::<u32>().ok(),
                            b"formatCode" => code = Some(attr_str(&attr, reader.decoder())?),
                            _ => (),
                        }
                    }
                    if let (Some(id), Some(code)) = (id, code) {
                        max_custom_id = max_custom_id.max(id);
                        code_to_id.entry(code).or_insert(id);
                    }
                }
                Event::Eof => break,
                _ => (),
            }
        }
    }

    // Resolve each spec's target numFmtId, adding custom numFmts if needed.
    let mut added_num_fmts: Vec<(u32, String)> = Vec::new();
    let mut resolved_ids: Vec<u32> = Vec::with_capacity(specs.len());
    for spec in specs {
        if let Some(id) = spec.num_fmt_id {
            resolved_ids.push(id);
        } else if let Some(code) = &spec.custom_format_code {
            if let Some(&existing_id) = code_to_id.get(code) {
                resolved_ids.push(existing_id);
            } else {
                max_custom_id += 1;
                let id = max_custom_id;
                code_to_id.insert(code.clone(), id);
                added_num_fmts.push((id, code.clone()));
                resolved_ids.push(id);
            }
        } else {
            resolved_ids.push(0);
        }
    }

    if !added_num_fmts.is_empty() {
        let mut snippet = String::new();
        for (id, code) in &added_num_fmts {
            snippet.push_str(&format!(
                r#"<numFmt numFmtId="{id}" formatCode="{}"/>"#,
                xml_escape(code)
            ));
        }
        if let Some(end_pos) = xml.find("</numFmts>") {
            xml.insert_str(end_pos, &snippet);
            if let Some(open_pos) = xml[..end_pos].rfind("<numFmts") {
                if let Some(tag_end) = xml[open_pos..].find('>') {
                    let abs_end = open_pos + tag_end;
                    let old_tag = xml[open_pos..=abs_end].to_string();
                    let new_count = update_count_attr(&old_tag, added_num_fmts.len())?;
                    xml.replace_range(open_pos..=abs_end, &new_count);
                }
            }
        } else if let Some(open_pos) = xml.find("<numFmts") {
            let tag_end = open_pos + xml[open_pos..].find('>').ok_or("malformed <numFmts>")?;
            let block = format!(
                r#"<numFmts count="{}">{}</numFmts>"#,
                added_num_fmts.len(),
                snippet
            );
            xml.replace_range(open_pos..=tag_end, &block);
        } else if let Some(fonts_pos) = xml.find("<fonts") {
            let block = format!(
                r#"<numFmts count="{}">{}</numFmts>"#,
                added_num_fmts.len(),
                snippet
            );
            xml.insert_str(fonts_pos, &block);
        } else {
            return Err("cannot locate <fonts> or <numFmts> in styles.xml".into());
        }
    }

    // Extract raw `<xf ...>` elements from `<cellXfs>...</cellXfs>`.
    let cell_xfs_open = xml
        .find("<cellXfs")
        .ok_or("missing <cellXfs> in styles.xml")?;
    let cell_xfs_open_end = cell_xfs_open
        + xml[cell_xfs_open..]
            .find('>')
            .ok_or("malformed <cellXfs>")?;
    let cell_xfs_close = xml[cell_xfs_open_end..]
        .find("</cellXfs>")
        .ok_or("missing </cellXfs>")?
        + cell_xfs_open_end;
    let xfs_body = &xml[cell_xfs_open_end + 1..cell_xfs_close];
    let existing_xfs = split_top_level_elements(xfs_body, "xf")?;

    let mut new_xf_xml = String::new();
    for (spec, &target_num_fmt) in specs.iter().zip(resolved_ids.iter()) {
        let base = existing_xfs
            .get(spec.base_style)
            .ok_or("base_style out of range in styles.xml")?;
        new_xf_xml.push_str(&rewrite_xf_num_fmt(base, target_num_fmt)?);
    }

    xml.insert_str(cell_xfs_close, &new_xf_xml);
    let old_open = xml[cell_xfs_open..=cell_xfs_open_end].to_string();
    let new_open = set_count_attr(&old_open, existing_xfs.len() + specs.len());
    xml.replace_range(cell_xfs_open..=cell_xfs_open_end, &new_open);
    Ok(xml)
}

fn update_count_attr(tag: &str, delta: usize) -> Result<String, Error> {
    if let Some(pos) = tag.find(r#"count=""#) {
        let val_start = pos + 7;
        let val_end = val_start + tag[val_start..].find('"').ok_or("malformed count")?;
        let cur: usize = tag[val_start..val_end].parse()?;
        let mut out = tag.to_string();
        out.replace_range(val_start..val_end, &(cur + delta).to_string());
        Ok(out)
    } else {
        Ok(tag.to_string())
    }
}

fn set_count_attr(tag: &str, count: usize) -> String {
    if let Some(pos) = tag.find(r#"count=""#) {
        let val_start = pos + 7;
        if let Some(off) = tag[val_start..].find('"') {
            let mut out = tag.to_string();
            out.replace_range(val_start..val_start + off, &count.to_string());
            return out;
        }
    }
    if let Some(gt) = tag.rfind('>') {
        let mut out = tag.to_string();
        out.insert_str(gt, &format!(r#" count="{count}""#));
        return out;
    }
    tag.to_string()
}

fn split_top_level_elements(body: &str, tag: &str) -> Result<Vec<String>, Error> {
    let bytes = body.as_bytes();
    let open_pat = format!("<{tag}");
    let close_pat = format!("</{tag}>");
    let mut elements = Vec::new();
    let mut pos = 0;
    while let Some(rel) = body[pos..].find(&open_pat) {
        let start = pos + rel;
        let after_name = start + open_pat.len();
        if after_name < bytes.len()
            && !matches!(bytes[after_name], b' ' | b'\t' | b'\r' | b'\n' | b'/' | b'>')
        {
            pos = after_name;
            continue;
        }
        let gt = body[after_name..]
            .find('>')
            .ok_or("unterminated element")?
            + after_name;
        if bytes[gt - 1] == b'/' {
            elements.push(body[start..=gt].to_string());
            pos = gt + 1;
        } else {
            let close = body[gt + 1..]
                .find(&close_pat)
                .ok_or("unclosed element")?
                + gt
                + 1;
            let end = close + close_pat.len();
            elements.push(body[start..end].to_string());
            pos = end;
        }
    }
    Ok(elements)
}

fn rewrite_xf_num_fmt(xf: &str, num_fmt_id: u32) -> Result<String, Error> {
    let gt = xf.find('>').ok_or("malformed <xf>")?;
    let self_closing = xf.as_bytes()[gt - 1] == b'/';
    let head_end = if self_closing { gt - 1 } else { gt };
    let mut head = xf[..head_end].to_string();
    let tail = &xf[head_end..];

    head = replace_or_insert_attr(&head, "numFmtId", &num_fmt_id.to_string());
    head = replace_or_insert_attr(&head, "applyNumberFormat", "1");
    Ok(format!("{head}{tail}"))
}

fn replace_or_insert_attr(tag_head: &str, attr: &str, value: &str) -> String {
    let needle = format!(r#"{attr}=""#);
    if let Some(pos) = tag_head.find(&needle) {
        let val_start = pos + needle.len();
        if let Some(off) = tag_head[val_start..].find('"') {
            let mut out = tag_head.to_string();
            out.replace_range(val_start..val_start + off, value);
            return out;
        }
    }
    format!(r#"{tag_head} {attr}="{value}""#)
}

/// Extract the `<c ...>` cells and row-tag attributes from a single `<row ...>...</row>` string.
fn parse_row_cells(row_xml: &str) -> Result<(String, BTreeMap<u32, String>), Error> {
    let gt = row_xml.find('>').ok_or("malformed <row>")?;
    let self_closing = row_xml.as_bytes()[gt - 1] == b'/';
    let open_tag = if self_closing {
        format!("{}>", &row_xml[..gt - 1])
    } else {
        row_xml[..=gt].to_string()
    };
    let mut cells = BTreeMap::new();
    if self_closing {
        return Ok((open_tag, cells));
    }
    let close_pos = row_xml.rfind("</row>").ok_or("missing </row>")?;
    let inner = &row_xml[gt + 1..close_pos];
    let bytes = inner.as_bytes();
    let mut pos = 0;
    while pos < bytes.len() {
        let Some(rel) = inner[pos..].find("<c") else {
            break;
        };
        let start = pos + rel;
        let after = start + 2;
        if after < bytes.len() && !matches!(bytes[after], b' ' | b'\t' | b'\r' | b'\n' | b'/' | b'>')
        {
            pos = after;
            continue;
        }
        let c_gt = inner[after..].find('>').ok_or("unterminated <c>")? + after;
        let end = if bytes[c_gt - 1] == b'/' {
            c_gt + 1
        } else {
            inner[c_gt + 1..]
                .find("</c>")
                .ok_or("missing </c>")?
                + c_gt
                + 1
                + 4
        };
        let cell_xml = &inner[start..end];
        let coord = extract_attr(cell_xml, "r").ok_or("cell missing r attribute")?;
        let (_, col) = parse_coord_bytes(coord.as_bytes())?;
        cells.insert(col, cell_xml.to_string());
        pos = end;
    }
    Ok((open_tag, cells))
}

fn extract_attr<'a>(tag: &'a str, name: &str) -> Option<&'a str> {
    let gt = tag.find('>')?;
    let head = &tag[..gt];
    let bytes = head.as_bytes();
    let needle = name.as_bytes();
    let mut i = 0;
    while i + needle.len() + 2 <= bytes.len() {
        if &bytes[i..i + needle.len()] == needle
            && i > 0
            && matches!(bytes[i - 1], b' ' | b'\t' | b'\r' | b'\n')
            && bytes[i + needle.len()] == b'='
        {
            let quote = bytes[i + needle.len() + 1];
            if quote == b'"' || quote == b'\'' {
                let start = i + needle.len() + 2;
                let end = head[start..].find(quote as char)? + start;
                return Some(&head[start..end]);
            }
        }
        i += 1;
    }
    None
}

fn extract_template_styles(row_xml: &str) -> Result<(String, BTreeMap<u32, usize>), Error> {
    let (open_tag, cells) = parse_row_cells(row_xml)?;
    let mut styles = BTreeMap::new();
    for (col, cell_xml) in cells {
        if let Some(s) = extract_attr(&cell_xml, "s") {
            if let Ok(sid) = s.parse::<usize>() {
                if sid > 0 {
                    styles.insert(col, sid);
                }
            }
        }
    }
    Ok((open_tag, styles))
}

fn renumber_row_open_tag(open_tag: &str, new_row: u32) -> String {
    let head = open_tag.trim_end_matches('>');
    let updated = replace_or_insert_attr(head, "r", &new_row.to_string());
    format!("{updated}>")
}

fn patch_sheet_xml(sheet_xml: &str, spec: &SheetPatchSpec) -> Result<String, Error> {
    let mut writes_by_row: BTreeMap<u32, Vec<&CellWriteSpec>> = BTreeMap::new();
    let mut max_written_row = 0_u32;
    let mut max_written_col = 0_u32;
    for w in &spec.writes {
        max_written_row = max_written_row.max(w.row);
        max_written_col = max_written_col.max(w.col);
        writes_by_row.entry(w.row).or_default().push(w);
    }

    let mut extend_by_row: BTreeMap<u32, &ExtendRowSpec> = BTreeMap::new();
    if let Some(ext) = &spec.extend {
        for r in &ext.rows {
            max_written_row = max_written_row.max(r.row);
            max_written_col = max_written_col.max(1);
            extend_by_row.insert(r.row, r);
        }
    }

    // Locate <sheetData>...</sheetData> or <sheetData/>.
    let sd_start = sheet_xml
        .find("<sheetData")
        .ok_or("missing <sheetData> in worksheet")?;
    let sd_gt = sheet_xml[sd_start..]
        .find('>')
        .ok_or("malformed <sheetData>")?
        + sd_start;
    let sd_self_closing = sheet_xml.as_bytes()[sd_gt - 1] == b'/';
    let (sd_open_tag, body, after_sd) = if sd_self_closing {
        (
            format!("{}>", &sheet_xml[sd_start..sd_gt - 1]),
            "",
            &sheet_xml[sd_gt + 1..],
        )
    } else {
        let sd_close = sheet_xml[sd_gt + 1..]
            .find("</sheetData>")
            .ok_or("missing </sheetData>")?
            + sd_gt
            + 1;
        (
            sheet_xml[sd_start..=sd_gt].to_string(),
            &sheet_xml[sd_gt + 1..sd_close],
            &sheet_xml[sd_close + "</sheetData>".len()..],
        )
    };

    // Parse existing rows from <sheetData> into ordered (row_num, raw_slice) vec.
    let mut existing_rows: Vec<(u32, &str)> = Vec::new();
    let mut pos = 0;
    let body_bytes = body.as_bytes();
    while let Some(rel) = body[pos..].find("<row") {
        let start = pos + rel;
        let after = start + 4;
        if after < body_bytes.len()
            && !matches!(body_bytes[after], b' ' | b'\t' | b'\r' | b'\n' | b'/' | b'>')
        {
            pos = after;
            continue;
        }
        let gt = body[after..].find('>').ok_or("unterminated <row>")? + after;
        let end = if body_bytes[gt - 1] == b'/' {
            gt + 1
        } else {
            body[gt + 1..].find("</row>").ok_or("missing </row>")? + gt + 1 + 6
        };
        let slice = &body[start..end];
        let r_num: u32 = extract_attr(slice, "r")
            .ok_or("row missing r attribute")?
            .parse()?;
        existing_rows.push((r_num, slice));
        pos = end;
    }

    let template_info = if let Some(ext) = &spec.extend {
        let t_row = ext.template_row;
        let raw = existing_rows
            .iter()
            .find(|(r, _)| *r == t_row)
            .map(|(_, s)| *s)
            .ok_or("template_row not found in worksheet")?;
        let (open_tag, mut styles) = extract_template_styles(raw)?;
        for &[col, sid] in &ext.template_styles {
            if sid > 0 {
                styles.insert(col, sid as usize);
            } else {
                styles.remove(&col);
            }
        }
        if let Some(&max_c) = styles.keys().next_back() {
            max_written_col = max_written_col.max(max_c);
        }
        Some((open_tag, styles))
    } else {
        None
    };

    // Collect all row numbers that must appear in the patched sheet.
    let mut all_new_rows: Vec<u32> = writes_by_row
        .keys()
        .chain(extend_by_row.keys())
        .copied()
        .collect();
    all_new_rows.sort_unstable();
    all_new_rows.dedup();

    let mut out_body = String::with_capacity(body.len() + 4096);
    let mut scratch = String::new();
    let mut existing_idx = 0;
    let mut new_idx = 0;

    while existing_idx < existing_rows.len() || new_idx < all_new_rows.len() {
        let ex_row = existing_rows.get(existing_idx).map(|(r, _)| *r);
        let nw_row = all_new_rows.get(new_idx).copied();

        match (ex_row, nw_row) {
            (Some(er), Some(nr)) if er < nr => {
                out_body.push_str(existing_rows[existing_idx].1);
                existing_idx += 1;
            }
            (Some(er), None) => {
                let _ = er;
                out_body.push_str(existing_rows[existing_idx].1);
                existing_idx += 1;
            }
            (Some(er), Some(nr)) if er == nr => {
                let raw = existing_rows[existing_idx].1;
                let (open_tag, mut cells) = parse_row_cells(raw)?;
                if let Some(ext) = extend_by_row.get(&nr) {
                    if let Some((_, tpl_styles)) = &template_info {
                        for (&col, &sid) in tpl_styles {
                            cells
                                .entry(col)
                                .or_insert_with(|| format!(r#"<c r="{}" s="{sid}"/>"#, coord_string(nr, col)));
                        }
                    }
                    let date_write = CellWriteSpec {
                        row: nr,
                        col: 1,
                        kind: "n".to_string(),
                        value: json!(ext.date_serial),
                        style: Some(ext.date_style),
                    };
                    cells.insert(1, format_cell_xml(&date_write, &mut scratch)?);
                }
                if let Some(writes) = writes_by_row.get(&nr) {
                    for w in writes {
                        cells.insert(w.col, format_cell_xml(w, &mut scratch)?);
                    }
                }
                let final_open = if extend_by_row.contains_key(&nr) {
                    if let Some((tpl_open, _)) = &template_info {
                        renumber_row_open_tag(tpl_open, nr)
                    } else {
                        open_tag
                    }
                } else {
                    open_tag
                };
                out_body.push_str(&final_open);
                for cell_xml in cells.values() {
                    out_body.push_str(cell_xml);
                }
                out_body.push_str("</row>");
                existing_idx += 1;
                new_idx += 1;
            }
            (_, Some(nr)) => {
                let mut cells: BTreeMap<u32, String> = BTreeMap::new();
                let open_tag = if let Some(ext) = extend_by_row.get(&nr) {
                    if let Some((tpl_open, tpl_styles)) = &template_info {
                        for (&col, &sid) in tpl_styles {
                            cells.insert(
                                col,
                                format!(r#"<c r="{}" s="{sid}"/>"#, coord_string(nr, col)),
                            );
                        }
                        let date_write = CellWriteSpec {
                            row: nr,
                            col: 1,
                            kind: "n".to_string(),
                            value: json!(ext.date_serial),
                            style: Some(ext.date_style),
                        };
                        cells.insert(1, format_cell_xml(&date_write, &mut scratch)?);
                        renumber_row_open_tag(tpl_open, nr)
                    } else {
                        format!(r#"<row r="{nr}">"#)
                    }
                } else {
                    format!(r#"<row r="{nr}">"#)
                };
                if let Some(writes) = writes_by_row.get(&nr) {
                    for w in writes {
                        cells.insert(w.col, format_cell_xml(w, &mut scratch)?);
                    }
                }
                out_body.push_str(&open_tag);
                for cell_xml in cells.values() {
                    out_body.push_str(cell_xml);
                }
                out_body.push_str("</row>");
                new_idx += 1;
            }
            (None, None) => break,
        }
    }

    // Update <dimension ref="..."/> in prefix if present and expanded.
    let mut prefix = sheet_xml[..sd_start].to_string();
    if max_written_row > 0 {
        if let Some(dim_pos) = prefix.find("<dimension") {
            if let Some(dim_gt) = prefix[dim_pos..].find('>') {
                let abs_gt = dim_pos + dim_gt;
                let dim_tag = &prefix[dim_pos..=abs_gt];
                if let Some(old_ref) = extract_attr(dim_tag, "ref") {
                    if let Ok([min_c, min_r, max_c, max_r]) = parse_range(old_ref) {
                        let new_max_r = max_r.max(max_written_row);
                        let new_max_c = max_c.max(max_written_col);
                        if new_max_r != max_r || new_max_c != max_c {
                            let new_ref = format!(
                                "{}:{}",
                                coord_string(min_r, min_c),
                                coord_string(new_max_r, new_max_c)
                            );
                            let new_dim = dim_tag.replace(old_ref, &new_ref);
                            prefix.replace_range(dim_pos..=abs_gt, &new_dim);
                        }
                    }
                }
            }
        }
    }

    let mut result = String::with_capacity(prefix.len() + sd_open_tag.len() + out_body.len() + 16 + after_sd.len());
    result.push_str(&prefix);
    result.push_str(&sd_open_tag);
    result.push_str(&out_body);
    result.push_str("</sheetData>");
    result.push_str(after_sd);
    Ok(result)
}

pub fn patch(path: &str, payload: Value) -> Result<Value, Error> {
    let req: PatchPayload = serde_json::from_value(payload)?;
    let mut source = ZipArchive::new(File::open(path)?)?;
    let mut sheet_specs: HashMap<&str, &SheetPatchSpec> = HashMap::new();
    for s in &req.sheets {
        sheet_specs.insert(s.part.as_str(), s);
    }

    let patched_styles = if !req.new_styles.is_empty() {
        let orig = read_zip_string(&mut source, "xl/styles.xml")?;
        Some(patch_styles_xml(&orig, &req.new_styles)?)
    } else {
        None
    };

    let mut patched_sheets: HashMap<String, String> = HashMap::new();
    for (&part, &spec) in &sheet_specs {
        let orig = read_zip_string(&mut source, part)?;
        patched_sheets.insert(part.to_string(), patch_sheet_xml(&orig, spec)?);
    }

    let out_file = File::create(&req.output)?;
    let mut writer = ZipWriter::new(BufWriter::with_capacity(64 * 1024, out_file));
    let opts = SimpleFileOptions::default().compression_method(CompressionMethod::Deflated);

    for i in 0..source.len() {
        let entry = source.by_index_raw(i)?;
        let name = entry.name().to_string();
        if let Some(new_xml) = patched_sheets.get(&name) {
            drop(entry);
            writer.start_file(&name, opts)?;
            writer.write_all(new_xml.as_bytes())?;
        } else if name == "xl/styles.xml" && patched_styles.is_some() {
            drop(entry);
            writer.start_file(&name, opts)?;
            writer.write_all(patched_styles.as_ref().unwrap().as_bytes())?;
        } else {
            writer.raw_copy_file(entry)?;
        }
    }
    writer.finish()?;

    Ok(json!({"protocol": 1, "written": true}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn patch_sheet_updates_cells_extends_rows_and_expands_dimension() {
        let xml = r#"<worksheet><dimension ref="A1:C2"/><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c></row><row r="2" ht="18" customHeight="1"><c r="A2" s="3"><v>46303</v></c><c r="B2" s="4"><v>10</v></c></row></sheetData></worksheet>"#;
        let spec = SheetPatchSpec {
            part: "xl/worksheets/sheet1.xml".into(),
            extend: Some(ExtendSpec {
                template_row: 2,
                template_styles: vec![],
                rows: vec![ExtendRowSpec {
                    row: 3,
                    date_serial: 46304.0,
                    date_style: 3,
                }],
            }),
            writes: vec![
                CellWriteSpec {
                    row: 2,
                    col: 3,
                    kind: "n".into(),
                    value: json!(99.5),
                    style: Some(4),
                },
                CellWriteSpec {
                    row: 3,
                    col: 2,
                    kind: "s".into(),
                    value: json!("运行"),
                    style: Some(4),
                },
            ],
        };
        let patched = patch_sheet_xml(xml, &spec).unwrap();
        assert!(patched.contains(r#"<dimension ref="A1:C3"/>"#));
        assert!(patched.contains(r#"<c r="C2" s="4"><v>99.5</v></c>"#));
        assert!(patched.contains(r#"<row r="3" ht="18" customHeight="1">"#));
        assert!(patched.contains(r#"<c r="A3" s="3"><v>46304</v></c>"#));
        assert!(patched.contains(r#"<c r="B3" s="4" t="inlineStr"><is><t>运行</t></is></c>"#));
    }

    #[test]
    fn patch_styles_clones_xf_and_adds_custom_numfmt() {
        let styles = r#"<styleSheet><fonts count="1"><font/></fonts><cellXfs count="2"><xf numFmtId="0" fontId="0"/><xf numFmtId="14" fontId="0" applyNumberFormat="1"/></cellXfs></styleSheet>"#;
        let specs = vec![
            NewStyleSpec {
                base_style: 1,
                num_fmt_id: Some(0),
                custom_format_code: None,
            },
            NewStyleSpec {
                base_style: 0,
                num_fmt_id: None,
                custom_format_code: Some("yyyy-mm-dd".into()),
            },
        ];
        let out = patch_styles_xml(styles, &specs).unwrap();
        assert!(out.contains(r#"<numFmts count="1"><numFmt numFmtId="164" formatCode="yyyy-mm-dd"/></numFmts>"#));
        assert!(out.contains(r#"<cellXfs count="4">"#));
        assert!(out.contains(r#"numFmtId="164""#));
    }
}
