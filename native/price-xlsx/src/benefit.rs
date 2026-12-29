//! Scoped streaming inspection and sparse XML patching for power-benefit workbooks.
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

fn parse_range(ref_text: &str) -> Result<(u32, u32, u32, u32), Error> {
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
            Event::CData(e) if in_t => {
                current.push_str(&String::from_utf8_lossy(e.as_ref()));
            }
            Event::Eof => break,
            _ => (),
        }
        buf.clear();
    }
    Ok(strings)
}

fn read_workbook_meta(
    zip: &mut ZipArchive<File>,
) -> Result<(bool, Vec<(String, String)>, BTreeMap<String, String>, Vec<u32>, BTreeMap<String, String>), Error> {
    let wb_xml = read_zip_string(zip, "xl/workbook.xml")?;
    let mut epoch1904 = false;
    let mut sheets = Vec::new();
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
                        sheets.push((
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
    let mut rels = BTreeMap::new();
    {
        let mut reader = Reader::from_str(&rels_xml);
        reader.config_mut().expand_empty_elements = true;
        loop {
            match reader.read_event()? {
                Event::Start(e) if e.local_name().as_ref() == b"Relationship" => {
                    let mut id = None;
                    let mut target = None;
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
                            _ => (),
                        }
                    }
                    if let (Some(i), Some(t)) = (id, target) {
                        rels.insert(i, t);
                    }
                }
                Event::Eof => break,
                _ => (),
            }
        }
    }

    let mut format_ids = Vec::new();
    let mut custom_formats = BTreeMap::new();
    if let Ok(styles_xml) = read_zip_string(zip, "xl/styles.xml") {
        let mut reader = Reader::from_str(&styles_xml);
        reader.config_mut().expand_empty_elements = true;
        let mut in_cell_xfs = false;
        loop {
            match reader.read_event()? {
                Event::Start(e) => match e.local_name().as_ref() {
                    b"numFmt" => {
                        let mut id = None;
                        let mut code = None;
                        for attr in e.attributes() {
                            let attr = attr?;
                            match attr.key.as_ref() {
                                b"numFmtId" => {
                                    id = Some(
                                        attr.decoded_and_normalized_value(
                                            quick_xml::XmlVersion::Implicit1_0,
                                            reader.decoder(),
                                        )?
                                        .into_owned(),
                                    );
                                }
                                b"formatCode" => {
                                    code = Some(
                                        attr.decoded_and_normalized_value(
                                            quick_xml::XmlVersion::Implicit1_0,
                                            reader.decoder(),
                                        )?
                                        .into_owned(),
                                    );
                                }
                                _ => (),
                            }
                        }
                        if let (Some(i), Some(c)) = (id, code) {
                            custom_formats.insert(i, c);
                        }
                    }
                    b"cellXfs" => in_cell_xfs = true,
                    b"xf" if in_cell_xfs => {
                        let mut fid = 0_u32;
                        for attr in e.attributes() {
                            let attr = attr?;
                            if attr.key.as_ref() == b"numFmtId" {
                                fid = std::str::from_utf8(&attr.value)?.parse::<u32>()?;
                            }
                        }
                        format_ids.push(fid);
                    }
                    _ => (),
                },
                Event::End(e) if e.local_name().as_ref() == b"cellXfs" => in_cell_xfs = false,
                Event::Eof => break,
                _ => (),
            }
        }
    }
    if format_ids.is_empty() {
        format_ids.push(0);
    }

    Ok((epoch1904, sheets, rels, format_ids, custom_formats))
}

fn parse_month_sheet(name: &str) -> Option<u32> {
    let trimmed = name.strip_suffix("月份").or_else(|| name.strip_suffix('月'))?;
    if trimmed.is_empty() || trimmed.len() > 2 || !trimmed.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let m: u32 = trimmed.parse().ok()?;
    (1..=12).contains(&m).then_some(m)
}

#[derive(Deserialize)]
struct InspectPayload {
    target_columns: Vec<u32>,
    #[serde(default)]
    requested_months: Option<Vec<u32>>,
    #[serde(default = "default_header_max_row")]
    header_max_row: u32,
}

fn default_header_max_row() -> u32 {
    20
}

fn decode_scalar_value(kind: &str, text: &str, shared_strings: &[String]) -> Result<Value, Error> {
    match kind {
        "s" => {
            let idx: usize = text.trim().parse()?;
            let s = shared_strings
                .get(idx)
                .ok_or("shared string out of bounds")?;
            Ok(Value::String(s.clone()))
        }
        "inlineStr" | "str" | "e" => Ok(Value::String(text.to_string())),
        "b" => Ok(Value::Bool(matches!(text.trim(), "1" | "true" | "TRUE"))),
        "d" => Ok(json!({"iso_date": text})),
        _ => {
            let trimmed = text.trim();
            if trimmed.is_empty() {
                Ok(Value::Null)
            } else if let Ok(v) = trimmed.parse::<i64>() {
                Ok(Value::from(v))
            } else if let Ok(v) = trimmed.parse::<f64>() {
                if v.is_finite() {
                    Ok(Value::from(v))
                } else {
                    Ok(Value::Null)
                }
            } else {
                Ok(Value::String(text.to_string()))
            }
        }
    }
}

pub fn inspect(path: &str, payload: Value) -> Result<Value, Error> {
    let spec: InspectPayload = serde_json::from_value(payload)?;
    let target_set: HashSet<u32> = spec.target_columns.iter().copied().collect();
    let requested_months: Option<HashSet<u32>> = spec
        .requested_months
        .map(|months| months.into_iter().collect());

    let mut zip = ZipArchive::new(File::open(path)?)?;
    let (epoch1904, sheets, rels, format_ids, custom_formats) = read_workbook_meta(&mut zip)?;
    if format_ids
        .iter()
        .any(|fid| *fid >= 164 && !custom_formats.contains_key(&fid.to_string()))
    {
        return Err("missing custom Excel number format".into());
    }
    let shared_strings = read_shared_strings(&mut zip)?;

    let mut inspected_sheets = Vec::new();
    for (name, rid) in sheets {
        let Some(month) = parse_month_sheet(&name) else {
            continue;
        };
        if let Some(ref wanted) = requested_months {
            if !wanted.contains(&month) {
                continue;
            }
        }
        let target = rels.get(&rid).ok_or("missing worksheet relationship")?;
        let ws_path = resolve_sheet_path(target)?;
        let ws_file = zip.by_name(&ws_path)?;
        let mut reader = Reader::from_reader(BufReader::with_capacity(128 * 1024, ws_file));
        reader.config_mut().expand_empty_elements = true;

        let mut buf = Vec::with_capacity(2048);
        let mut in_sheet_data = false;
        let mut current_row = 0_u32;
        let mut current_col = 0_u32;
        let mut max_row = 0_u32;

        let mut in_cell = false;
        let mut interested = false;
        let mut cell_row = 0_u32;
        let mut cell_col = 0_u32;
        let mut cell_kind = "n";
        let mut cell_style: Option<usize> = None;

        let mut in_f = false;
        let mut has_f = false;
        let mut f_is_shared_follower = false;
        let mut f_buf = String::new();
        let mut in_v = false;
        let mut v_buf = String::new();
        let mut has_v = false;
        let mut in_is = false;
        let mut in_t = false;
        let mut is_rph_depth = 0_u32;

        // Captured sparse data for this sheet:
        let mut col_a: BTreeMap<u32, (Option<String>, Value, Option<usize>)> = BTreeMap::new();
        let mut col_b: BTreeMap<u32, (Value, Option<usize>)> = BTreeMap::new();
        let mut headers: BTreeMap<(u32, u32), Value> = BTreeMap::new();
        // (row, col) -> (kind: 0=blank, 1=value, 2=formula, style_opt)
        let mut targets: BTreeMap<(u32, u32), (u8, Option<usize>)> = BTreeMap::new();
        let mut merges: Vec<(u32, u32, u32, u32)> = Vec::new();

        loop {
            match reader.read_event_into(&mut buf)? {
                Event::Start(e) => match e.local_name().as_ref() {
                    b"sheetData" => in_sheet_data = true,
                    b"mergeCell" => {
                        for attr in e.attributes() {
                            let attr = attr?;
                            if attr.key.as_ref() == b"ref" {
                                let ref_str = std::str::from_utf8(&attr.value)?;
                                merges.push(parse_range(ref_str)?);
                            }
                        }
                    }
                    b"row" if in_sheet_data => {
                        let mut explicit_row = None;
                        for attr in e.attributes() {
                            let attr = attr?;
                            if attr.key.as_ref() == b"r" {
                                explicit_row =
                                    Some(std::str::from_utf8(&attr.value)?.parse::<u32>()?);
                            }
                        }
                        current_row = explicit_row.unwrap_or(current_row + 1);
                        current_col = 0;
                        max_row = max_row.max(current_row);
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
                                    let s = std::str::from_utf8(&attr.value)?.parse::<usize>()?;
                                    if s >= format_ids.len() {
                                        return Err("invalid Excel style index".into());
                                    }
                                    style = Some(s);
                                }
                                _ => (),
                            }
                        }
                        let (r, c) = explicit_coord.unwrap_or((current_row, current_col + 1));
                        current_col = c;
                        max_row = max_row.max(r);
                        in_cell = true;
                        cell_row = r;
                        cell_col = c;
                        cell_kind = kind;
                        cell_style = style;
                        interested = c == 1 || c == 2 || target_set.contains(&c);
                        has_f = false;
                        f_is_shared_follower = false;
                        f_buf.clear();
                        has_v = false;
                        v_buf.clear();
                        in_f = false;
                        in_v = false;
                        in_is = false;
                        in_t = false;
                        is_rph_depth = 0;
                    }
                    b"f" if in_cell && interested => {
                        has_f = true;
                        in_f = true;
                        for attr in e.attributes() {
                            let attr = attr?;
                            if attr.key.as_ref() == b"t" && attr.value.as_ref() == b"shared" {
                                f_is_shared_follower = true;
                            }
                        }
                    }
                    b"v" if in_cell && interested => in_v = true,
                    b"is" if in_cell && interested => in_is = true,
                    b"rPh" if in_is => is_rph_depth += 1,
                    b"t" if in_is && is_rph_depth == 0 => in_t = true,
                    _ => (),
                },
                Event::End(e) => match e.local_name().as_ref() {
                    b"sheetData" => in_sheet_data = false,
                    b"f" if in_cell && interested => in_f = false,
                    b"v" if in_cell && interested => in_v = false,
                    b"is" if in_cell && interested => {
                        in_is = false;
                        is_rph_depth = 0;
                    }
                    b"rPh" if in_is => is_rph_depth = is_rph_depth.saturating_sub(1),
                    b"t" if in_is && is_rph_depth == 0 => in_t = false,
                    b"c" if in_cell => {
                        in_cell = false;
                        if !interested {
                            continue;
                        }
                        if cell_col == 1 {
                            if has_f && f_is_shared_follower && f_buf.is_empty() {
                                return Ok(json!({
                                    "protocol": 1,
                                    "unsupported": "A列共享公式从属单元格需完整工作簿解析",
                                }));
                            }
                            let formula = if has_f {
                                Some(format!("={f_buf}"))
                            } else {
                                None
                            };
                            let cached = if has_v {
                                decode_scalar_value(cell_kind, &v_buf, &shared_strings)?
                            } else {
                                Value::Null
                            };
                            if formula.is_some() || !cached.is_null() {
                                col_a.insert(cell_row, (formula, cached, cell_style));
                            }
                        } else if cell_col == 2 {
                            let val = if has_f {
                                Value::String(format!("={f_buf}"))
                            } else if has_v {
                                decode_scalar_value(cell_kind, &v_buf, &shared_strings)?
                            } else {
                                Value::Null
                            };
                            if !val.is_null() {
                                col_b.insert(cell_row, (val, cell_style));
                            }
                        }
                        if target_set.contains(&cell_col) {
                            if cell_row <= spec.header_max_row && !has_f && has_v {
                                let val =
                                    decode_scalar_value(cell_kind, &v_buf, &shared_strings)?;
                                if !val.is_null() {
                                    headers.insert((cell_row, cell_col), val);
                                }
                            }
                            let kind_code = if has_f {
                                2_u8
                            } else if has_v {
                                let val =
                                    decode_scalar_value(cell_kind, &v_buf, &shared_strings)?;
                                match &val {
                                    Value::Null => 0_u8,
                                    Value::String(s) if s.is_empty() => 0_u8,
                                    _ => 1_u8,
                                }
                            } else {
                                0_u8
                            };
                            if kind_code != 0 || cell_style.is_some() {
                                targets.insert((cell_row, cell_col), (kind_code, cell_style));
                            }
                        }
                    }
                    _ => (),
                },
                Event::Text(e) if in_cell && interested && (in_f || in_v || in_t) => {
                    let s = e.decode()?;
                    if in_f {
                        f_buf.push_str(&s);
                    } else {
                        has_v = true;
                        v_buf.push_str(&s);
                    }
                }
                Event::GeneralRef(e) if in_cell && interested && (in_f || in_v || in_t) => {
                    let target_buf = if in_f {
                        &mut f_buf
                    } else {
                        has_v = true;
                        &mut v_buf
                    };
                    if let Some(ch) = e.resolve_char_ref()? {
                        target_buf.push(ch);
                    } else {
                        let name = e.decode()?;
                        let resolved = resolve_xml_entity(&name)
                            .ok_or("unknown XML entity in worksheet")?;
                        target_buf.push_str(resolved);
                    }
                }
                Event::CData(e) if in_cell && interested && (in_f || in_v || in_t) => {
                    let s = String::from_utf8_lossy(e.as_ref());
                    if in_f {
                        f_buf.push_str(&s);
                    } else {
                        has_v = true;
                        v_buf.push_str(&s);
                    }
                }
                Event::Eof => break,
                _ => (),
            }
            buf.clear();
        }

        // Validate merges on target columns and discard non-anchor values inside merges.
        for &(left, top, right, bottom) in &merges {
            max_row = max_row.max(bottom);
            if bottom > 2
                && (left != right || top != bottom)
                && spec.target_columns.iter().any(|&c| left <= c && c <= right)
            {
                return Ok(json!({
                    "protocol": 1,
                    "unsupported": "数据区合并单元格需要原样式处理",
                }));
            }
            for r in top..=bottom {
                for c in left..=right {
                    if (r, c) == (top, left) {
                        continue;
                    }
                    if c == 1 {
                        col_a.remove(&r);
                    } else if c == 2 {
                        col_b.remove(&r);
                    }
                    if target_set.contains(&c) {
                        headers.remove(&(r, c));
                        targets.remove(&(r, c));
                    }
                }
            }
        }

        let col_a_out: Vec<Value> = col_a
            .into_iter()
            .map(|(r, (f, v, s))| json!([r, f, v, s]))
            .collect();
        let col_b_out: Vec<Value> = col_b
            .into_iter()
            .map(|(r, (v, s))| json!([r, v, s]))
            .collect();
        let headers_out: Vec<Value> = headers
            .into_iter()
            .map(|((r, c), v)| json!([r, c, v]))
            .collect();
        let targets_out: Vec<Value> = targets
            .into_iter()
            .map(|((r, c), (k, s))| json!([r, c, k, s]))
            .collect();

        inspected_sheets.push(json!({
            "name": name,
            "month": month,
            "max_row": max_row.max(1),
            "col_a": col_a_out,
            "col_b": col_b_out,
            "headers": headers_out,
            "targets": targets_out,
        }));
    }

    Ok(json!({
        "protocol": 1,
        "epoch1904": epoch1904,
        "format_ids": format_ids,
        "custom_formats": custom_formats,
        "sheets": inspected_sheets,
    }))
}

#[derive(Deserialize)]
struct PatchPayload {
    output_path: String,
    part_changes: BTreeMap<String, BTreeMap<String, String>>,
    #[serde(default)]
    recalculate: bool,
}

fn extract_attr<'a>(tag: &'a str, attr_name: &str) -> Option<&'a str> {
    let bytes = tag.as_bytes();
    let needle = attr_name.as_bytes();
    let mut i = 0;
    while i + needle.len() + 2 < bytes.len() {
        let prev_ok = i == 0 || bytes[i - 1].is_ascii_whitespace();
        if prev_ok
            && &bytes[i..i + needle.len()] == needle
            && bytes[i + needle.len()] == b'='
            && bytes[i + needle.len() + 1] == b'"'
        {
            let start = i + needle.len() + 2;
            if let Some(end_rel) = bytes[start..].iter().position(|&b| b == b'"') {
                return Some(&tag[start..start + end_rel]);
            }
        }
        i += 1;
    }
    None
}

fn format_numeric_cell(coord: &str, value_text: &str, style: Option<&str>) -> String {
    match style {
        Some(s) => format!(r#"<c r="{coord}" s="{s}"><v>{value_text}</v></c>"#),
        None => format!(r#"<c r="{coord}"><v>{value_text}</v></c>"#),
    }
}

/// Find every `<c .../>` or `<c ...>...</c>` element in `xml` as `(start, end, coord)`.
fn scan_cells(xml: &str) -> Result<Vec<(usize, usize, String)>, Error> {
    let bytes = xml.as_bytes();
    let mut result = Vec::new();
    let mut i = 0;
    while i < bytes.len() {
        let Some(rel) = xml[i..].find("<c") else {
            break;
        };
        let start = i + rel;
        let next = bytes.get(start + 2).copied().unwrap_or(0);
        if !matches!(next, b' ' | b'\t' | b'\r' | b'\n' | b'>' | b'/') {
            i = start + 2;
            continue;
        }
        let Some(tag_end_rel) = xml[start..].find('>') else {
            return Err("unclosed <c> tag".into());
        };
        let open_end = start + tag_end_rel + 1;
        let open_tag = &xml[start..open_end];
        let full_end = if open_tag.ends_with("/>") {
            open_end
        } else {
            let Some(close_rel) = xml[open_end..].find("</c>") else {
                return Err("missing </c> closing tag".into());
            };
            open_end + close_rel + 4
        };
        if let Some(coord) = extract_attr(open_tag, "r") {
            result.push((start, full_end, coord.to_string()));
        }
        i = full_end;
    }
    Ok(result)
}

fn patch_sheet_xml_bytes(
    data: &[u8],
    changes: &BTreeMap<String, String>,
) -> Result<Option<Vec<u8>>, Error> {
    let text = std::str::from_utf8(data)?;
    let cells = scan_cells(text)?;

    // Check if any replaced cell is a shared formula master; let Python handle Translator if so.
    for &(start, end, ref coord) in &cells {
        if changes.contains_key(coord) {
            let cell_xml = &text[start..end];
            if cell_xml.contains("<f") && cell_xml.contains(r#"t="shared""#) {
                // Only masters have a formula body (`>...</f>` with non-empty text).
                if let Some(f_start) = cell_xml.find("<f") {
                    if let Some(f_gt) = cell_xml[f_start..].find('>') {
                        let f_open = &cell_xml[f_start..f_start + f_gt + 1];
                        if !f_open.ends_with("/>") {
                            return Ok(None);
                        }
                    }
                }
            }
        }
    }

    let mut replaced: HashSet<String> = HashSet::with_capacity(changes.len());
    let mut out = String::with_capacity(text.len() + changes.len() * 24);
    let mut cursor = 0_usize;
    for &(start, end, ref coord) in &cells {
        if let Some(val_text) = changes.get(coord) {
            if replaced.insert(coord.clone()) {
                out.push_str(&text[cursor..start]);
                let open_end = start + text[start..end].find('>').unwrap() + 1;
                let style = extract_attr(&text[start..open_end], "s");
                out.push_str(&format_numeric_cell(coord, val_text, style));
                cursor = end;
            }
        }
    }
    out.push_str(&text[cursor..]);

    // Insert any omitted blank cells in column order within their existing <row r="N"> element.
    if replaced.len() < changes.len() {
        let mut missing_by_row: BTreeMap<u32, Vec<(u32, String, String)>> = BTreeMap::new();
        for (coord, val_text) in changes {
            if !replaced.contains(coord) {
                let (row, col) = parse_coord_bytes(coord.as_bytes())?;
                missing_by_row
                    .entry(row)
                    .or_default()
                    .push((col, coord.clone(), val_text.clone()));
            }
        }
        for inserts in missing_by_row.values_mut() {
            inserts.sort_by_key(|(col, _, _)| *col);
        }

        let mut working = out;
        for (row_num, inserts) in missing_by_row {
            let row_needle = format!(r#"r="{row_num}""#);
            let mut found_row = None;
            let mut search_pos = 0;
            while let Some(rel) = working[search_pos..].find("<row") {
                let r_start = search_pos + rel;
                let next = working.as_bytes().get(r_start + 4).copied().unwrap_or(0);
                if !matches!(next, b' ' | b'\t' | b'\r' | b'\n' | b'>' | b'/') {
                    search_pos = r_start + 4;
                    continue;
                }
                let gt_rel = working[r_start..].find('>').ok_or("unclosed <row>")?;
                let open_end = r_start + gt_rel + 1;
                let open_tag = &working[r_start..open_end];
                if extract_attr(open_tag, "r") == Some(&row_num.to_string()) {
                    if open_tag.ends_with("/>") {
                        found_row = Some((r_start, open_end, true));
                    } else {
                        let close_rel = working[open_end..]
                            .find("</row>")
                            .ok_or("missing </row>")?;
                        found_row = Some((r_start, open_end + close_rel + 6, false));
                    }
                    break;
                }
                search_pos = open_end;
            }
            let _ = row_needle;
            let (r_start, r_end, self_closing) =
                found_row.ok_or_else(|| format!("模板缺少目标行 {row_num}，停止写入。"))?;
            let (open_tag_str, inner_content) = if self_closing {
                let mut opened = working[r_start..r_end - 2].to_string();
                opened.push('>');
                (opened, String::new())
            } else {
                let open_end = r_start + working[r_start..r_end].find('>').unwrap() + 1;
                (
                    working[r_start..open_end].to_string(),
                    working[open_end..r_end - 6].to_string(),
                )
            };
            let existing = scan_cells(&inner_content)?;
            let mut new_inner = String::with_capacity(inner_content.len() + inserts.len() * 32);
            let mut cur = 0_usize;
            let mut ins_idx = 0_usize;
            for (c_start, _c_end, c_coord) in &existing {
                let (_, c_col) = parse_coord_bytes(c_coord.as_bytes())?;
                while ins_idx < inserts.len() && inserts[ins_idx].0 < c_col {
                    new_inner.push_str(&inner_content[cur..*c_start]);
                    cur = *c_start;
                    new_inner.push_str(&format_numeric_cell(
                        &inserts[ins_idx].1,
                        &inserts[ins_idx].2,
                        None,
                    ));
                    ins_idx += 1;
                }
            }
            new_inner.push_str(&inner_content[cur..]);
            while ins_idx < inserts.len() {
                new_inner.push_str(&format_numeric_cell(
                    &inserts[ins_idx].1,
                    &inserts[ins_idx].2,
                    None,
                ));
                ins_idx += 1;
            }
            let mut rebuilt = String::with_capacity(working.len() + new_inner.len());
            rebuilt.push_str(&working[..r_start]);
            rebuilt.push_str(&open_tag_str);
            rebuilt.push_str(&new_inner);
            rebuilt.push_str("</row>");
            rebuilt.push_str(&working[r_end..]);
            working = rebuilt;
        }
        out = working;
    }

    // Strict invariant check: removing target cells from original and patched XML must match byte-for-byte.
    let strip_targets = |src: &str| -> Result<String, Error> {
        let mut res = String::with_capacity(src.len());
        let mut pos = 0;
        for (start, end, coord) in scan_cells(src)? {
            if changes.contains_key(&coord) {
                res.push_str(&src[pos..start]);
                pos = end;
            }
        }
        res.push_str(&src[pos..]);
        Ok(res)
    };
    if strip_targets(text)? != strip_targets(&out)? {
        return Err("工作表非目标单元格或公式发生变化，停止写入。".into());
    }
    Ok(Some(out.into_bytes()))
}

fn patch_workbook_recalc(data: &[u8]) -> Result<Vec<u8>, Error> {
    let text = std::str::from_utf8(data)?;
    if let Some(start) = text.find("<calcPr") {
        if let Some(end_rel) = text[start..].find("/>") {
            let end = start + end_rel + 2;
            let mut tag = text[start..end].to_string();
            for key in ["fullCalcOnLoad", "forceFullCalc", "calcOnSave"] {
                let prefix = format!(" {key}=\"");
                while let Some(pos) = tag.find(&prefix) {
                    let after = pos + prefix.len();
                    if let Some(close) = tag[after..].find('"') {
                        tag.replace_range(pos..after + close + 1, "");
                    } else {
                        break;
                    }
                }
                let insert_at = tag.len() - 2;
                tag.insert_str(insert_at, &format!(r#" {key}="1""#));
            }
            let mut out = String::with_capacity(text.len() + 64);
            out.push_str(&text[..start]);
            out.push_str(&tag);
            out.push_str(&text[end..]);
            return Ok(out.into_bytes());
        }
    }
    Ok(text
        .replace(
            "</workbook>",
            r#"<calcPr fullCalcOnLoad="1" forceFullCalc="1" calcOnSave="1"/></workbook>"#,
        )
        .into_bytes())
}

pub fn patch(path: &str, payload: Value) -> Result<Value, Error> {
    let spec: PatchPayload = serde_json::from_value(payload)?;
    let mut archive = ZipArchive::new(File::open(path)?)?;

    // First prepare all patched parts in memory (so shared-formula bail leaves no half-written file).
    let mut patched_parts: HashMap<String, Vec<u8>> = HashMap::new();
    for (part_name, changes) in &spec.part_changes {
        let mut raw = Vec::new();
        archive.by_name(part_name)?.read_to_end(&mut raw)?;
        match patch_sheet_xml_bytes(&raw, changes)? {
            Some(bytes) => {
                patched_parts.insert(part_name.clone(), bytes);
            }
            None => {
                return Ok(json!({"protocol": 1, "patched": false, "reason": "shared_formula_master"}));
            }
        }
    }
    if spec.recalculate {
        let mut raw = Vec::new();
        archive.by_name("xl/workbook.xml")?.read_to_end(&mut raw)?;
        patched_parts.insert("xl/workbook.xml".to_string(), patch_workbook_recalc(&raw)?);
    }

    let out_file = File::create(&spec.output_path)?;
    let mut writer = ZipWriter::new(BufWriter::with_capacity(256 * 1024, out_file));
    if !archive.comment().is_empty() {
        writer.set_raw_comment(archive.comment().to_vec().into_boxed_slice())?;
    }
    for i in 0..archive.len() {
        let entry = archive.by_index_raw(i)?;
        let name = entry.name().to_string();
        if let Some(new_bytes) = patched_parts.get(&name) {
            let method = entry.compression();
            drop(entry);
            let options = SimpleFileOptions::default().compression_method(
                if method == CompressionMethod::Stored {
                    CompressionMethod::Stored
                } else {
                    CompressionMethod::Deflated
                },
            );
            writer.start_file(&name, options)?;
            writer.write_all(new_bytes)?;
        } else {
            writer.raw_copy_file(entry)?;
        }
    }
    writer.finish()?.flush()?;
    Ok(json!({"protocol": 1, "patched": true}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sparse_patch_preserves_adjacent_self_closing_cells_and_inserts_omitted() {
        let xml = br#"<worksheet><sheetData><row r="4"><c r="K4" s="41"/><c r="L4" s="42"/><c r="O4" s="39"><f>M4-K4</f><v>0</v></c></row></sheetData></worksheet>"#;
        let changes = BTreeMap::from([
            ("K4".to_string(), "10".to_string()),
            ("M4".to_string(), "12.5".to_string()),
        ]);
        let patched = patch_sheet_xml_bytes(xml, &changes).unwrap().unwrap();
        let text = String::from_utf8(patched).unwrap();
        assert!(text.contains(r#"<c r="K4" s="41"><v>10</v></c>"#));
        assert!(text.contains(r#"<c r="L4" s="42"/>"#));
        assert!(text.contains(r#"<c r="M4"><v>12.5</v></c><c r="O4" s="39"><f>M4-K4</f><v>0</v></c>"#));
    }

    #[test]
    fn sparse_patch_defers_when_target_is_shared_formula_master() {
        let xml = br#"<worksheet><row r="4"><c r="M4" s="1"><f t="shared" ref="M4:O4" si="2">T4</f><v>1</v></c></row></worksheet>"#;
        let changes = BTreeMap::from([("M4".to_string(), "300".to_string())]);
        assert!(patch_sheet_xml_bytes(xml, &changes).unwrap().is_none());
    }

    #[test]
    fn recalc_updates_existing_or_inserts_calcpr() {
        let with_pr = br#"<workbook><calcPr calcId="1" fullCalcOnLoad="0"/></workbook>"#;
        let out = String::from_utf8(patch_workbook_recalc(with_pr).unwrap()).unwrap();
        assert!(out.contains(r#"fullCalcOnLoad="1""#));
        assert!(out.contains(r#"forceFullCalc="1""#));
        assert!(out.contains(r#"calcOnSave="1""#));
        let without_pr = br#"<workbook></workbook>"#;
        let out2 = String::from_utf8(patch_workbook_recalc(without_pr).unwrap()).unwrap();
        assert!(out2.contains(r#"<calcPr fullCalcOnLoad="1" forceFullCalc="1" calcOnSave="1"/>"#));
    }
}
