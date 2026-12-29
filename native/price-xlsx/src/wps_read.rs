//! Fast sheet-name listing and single-pass streaming range + formula-cache reader for WPS.
use crate::cells::coordinate;
use quick_xml::{
    escape::resolve_xml_entity,
    events::Event,
    Reader, XmlVersion,
};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, HashMap},
    fs::File,
    io::{BufReader, Read},
};
use zip::ZipArchive;

type Error = Box<dyn std::error::Error>;
type Bounds = (u32, u32, u32, u32); // (min_col, min_row, max_col, max_row)

#[derive(Deserialize)]
struct RangeRequest {
    sheet: String,
    bounds: Bounds,
}

#[derive(Deserialize)]
struct ReadRangesPayload {
    requests: Vec<RangeRequest>,
}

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

fn has_openpyxl_escape(text: &str) -> bool {
    let bytes = text.as_bytes();
    if bytes.len() < 7 {
        return false;
    }
    for i in 0..=bytes.len() - 7 {
        if bytes[i] == b'_'
            && bytes[i + 1] == b'x'
            && bytes[i + 6] == b'_'
            && bytes[i + 2..i + 6].iter().all(|b| b.is_ascii_hexdigit())
        {
            return true;
        }
    }
    false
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

fn formula_bounds(reference: &str) -> Result<Bounds, Error> {
    let (first, last) = reference.split_once(':').unwrap_or((reference, reference));
    let (top, left) = coordinate(first)?;
    let (bottom, right) = coordinate(last)?;
    Ok((left, top, right, bottom))
}

fn read_workbook_meta(
    zip: &mut ZipArchive<File>,
) -> Result<(bool, Vec<(String, String)>, BTreeMap<String, (String, String)>), Error> {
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
                                    XmlVersion::Implicit1_0,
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
                                        XmlVersion::Implicit1_0,
                                        reader.decoder(),
                                    )?
                                    .into_owned(),
                                );
                            } else if key.ends_with(b":id") {
                                rid = Some(
                                    attr.decoded_and_normalized_value(
                                        XmlVersion::Implicit1_0,
                                        reader.decoder(),
                                    )?
                                    .into_owned(),
                                );
                            }
                        }
                        if let (Some(n), Some(r)) = (name, rid) {
                            sheets.push((n, r));
                        }
                    }
                    _ => (),
                },
                Event::Eof => break,
                _ => (),
            }
        }
    }

    let mut rels = BTreeMap::new();
    if let Ok(rels_xml) = read_zip_string(zip, "xl/_rels/workbook.xml.rels") {
        let mut reader = Reader::from_str(&rels_xml);
        reader.config_mut().expand_empty_elements = true;
        loop {
            match reader.read_event()? {
                Event::Start(e) if e.local_name().as_ref() == b"Relationship" => {
                    let mut id = None;
                    let mut target = None;
                    let mut kind = String::new();
                    for attr in e.attributes() {
                        let attr = attr?;
                        match attr.key.as_ref() {
                            b"Id" => {
                                id = Some(
                                    attr.decoded_and_normalized_value(
                                        XmlVersion::Implicit1_0,
                                        reader.decoder(),
                                    )?
                                    .into_owned(),
                                );
                            }
                            b"Target" => {
                                target = Some(
                                    attr.decoded_and_normalized_value(
                                        XmlVersion::Implicit1_0,
                                        reader.decoder(),
                                    )?
                                    .into_owned(),
                                );
                            }
                            b"Type" => {
                                kind = attr
                                    .decoded_and_normalized_value(
                                        XmlVersion::Implicit1_0,
                                        reader.decoder(),
                                    )?
                                    .into_owned();
                            }
                            _ => (),
                        }
                    }
                    if let (Some(i), Some(t)) = (id, target) {
                        rels.insert(i, (t, kind));
                    }
                }
                Event::Eof => break,
                _ => (),
            }
        }
    }
    Ok((epoch1904, sheets, rels))
}

fn read_styles(zip: &mut ZipArchive<File>) -> Result<(Vec<u32>, BTreeMap<String, String>), Error> {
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
                                            XmlVersion::Implicit1_0,
                                            reader.decoder(),
                                        )?
                                        .into_owned(),
                                    );
                                }
                                b"formatCode" => {
                                    code = Some(
                                        attr.decoded_and_normalized_value(
                                            XmlVersion::Implicit1_0,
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
    Ok((format_ids, custom_formats))
}

fn read_shared_strings(zip: &mut ZipArchive<File>) -> Result<Vec<String>, Error> {
    let file = match zip.by_name("xl/sharedStrings.xml") {
        Ok(f) => f,
        Err(_) => return Ok(Vec::new()),
    };
    let mut reader = Reader::from_reader(BufReader::with_capacity(128 * 1024, file));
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
            Event::Text(e) if in_t => {
                current.push_str(&e.decode()?);
            }
            Event::GeneralRef(e) if in_t => {
                if let Some(ch) = e.resolve_char_ref()? {
                    current.push(ch);
                } else {
                    let name = e.decode()?;
                    if let Some(resolved) = resolve_xml_entity(&name) {
                        current.push_str(resolved);
                    } else {
                        return Err(format!("unknown XML entity &{name};").into());
                    }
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

pub fn sheets(path: &str) -> Result<Value, Error> {
    let mut zip = ZipArchive::new(File::open(path)?)?;
    let (_, sheet_entries, rels) = read_workbook_meta(&mut zip)?;
    let mut names = Vec::with_capacity(sheet_entries.len());
    for (name, rid) in sheet_entries {
        if let Some((target, kind)) = rels.get(&rid) {
            if kind.contains("chartsheet") {
                continue;
            }
            let part = resolve_sheet_path(target)?;
            if zip.index_for_name(&part).is_none() {
                continue;
            }
        }
        names.push(name);
    }
    Ok(json!({"protocol": 1, "sheets": names}))
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum CellKind {
    Number,
    SharedString,
    InlineString,
    FormulaString,
    Bool,
    Error,
    IsoDate,
}

fn may_be_date_format(fid: u32, custom_formats: &BTreeMap<String, String>) -> bool {
    if matches!(fid, 14..=22 | 45..=47) {
        return true;
    }
    if fid >= 164 {
        return custom_formats
            .get(&fid.to_string())
            .is_some_and(|fmt| {
                let first = fmt.split(';').next().unwrap_or(fmt);
                first.bytes().any(|b| matches!(b, b'd' | b'm' | b'h' | b'y' | b's' | b'D' | b'M' | b'H' | b'Y' | b'S'))
            });
    }
    false
}

pub fn read_ranges(path: &str, payload: Value) -> Result<Value, Error> {
    let req: ReadRangesPayload = serde_json::from_value(payload)?;
    if req.requests.is_empty() {
        return Ok(json!({
            "protocol": 1,
            "fast": true,
            "epoch1904": false,
            "custom_formats": {},
            "results": []
        }));
    }

    let mut zip = ZipArchive::new(File::open(path)?)?;
    let (epoch1904, sheet_entries, rels) = read_workbook_meta(&mut zip)?;

    let mut sheet_parts: HashMap<String, String> = HashMap::new();
    for (name, rid) in &sheet_entries {
        if let Some((target, kind)) = rels.get(rid) {
            if !kind.contains("chartsheet") {
                let part = resolve_sheet_path(target)?;
                if zip.index_for_name(&part).is_some() {
                    sheet_parts.insert(name.clone(), part);
                }
            }
        }
    }

    let mut grouped: Vec<(String, Vec<(usize, Bounds)>)> = Vec::new();
    let mut group_idx: HashMap<String, usize> = HashMap::new();
    for (idx, item) in req.requests.iter().enumerate() {
        if !sheet_parts.contains_key(&item.sheet) {
            return Ok(json!({"protocol": 1, "missing_sheet": item.sheet}));
        }
        let pos = match group_idx.get(&item.sheet) {
            Some(&p) => p,
            None => {
                let p = grouped.len();
                group_idx.insert(item.sheet.clone(), p);
                grouped.push((item.sheet.clone(), Vec::new()));
                p
            }
        };
        grouped[pos].1.push((idx, item.bounds));
    }

    let (format_ids, custom_formats) = read_styles(&mut zip)?;
    let mut shared_strings: Option<Vec<String>> = None;

    let mut results: Vec<Vec<Vec<Value>>> = req
        .requests
        .iter()
        .map(|item| {
            let (min_col, min_row, max_col, max_row) = item.bounds;
            let nrows = (max_row - min_row + 1) as usize;
            let ncols = (max_col - min_col + 1) as usize;
            vec![vec![Value::String(String::new()); ncols]; nrows]
        })
        .collect();

    for (sheet_name, regions) in &grouped {
        let part = &sheet_parts[sheet_name];
        let max_needed_row = regions.iter().map(|(_, b)| b.3).max().unwrap_or(0);
        let bounds_only: Vec<Bounds> = regions.iter().map(|(_, b)| *b).collect();

        // Pre-scan only if we need shared strings? No: check if sheet has t="s" on the fly,
        // and because ZipArchive borrows mutably, check if shared_strings is needed by peeking
        // or loading shared_strings lazily only when zip has xl/sharedStrings.xml!
        // Since xl/sharedStrings.xml is absent on 24MB inlineStr masters, checking index_for_name
        // costs 0ms and avoids loading when absent!
        if shared_strings.is_none() && zip.index_for_name("xl/sharedStrings.xml").is_some() {
            shared_strings = Some(read_shared_strings(&mut zip)?);
        }

        let ws_file = zip.by_name(part)?;
        let mut reader = Reader::from_reader(BufReader::with_capacity(128 * 1024, ws_file));
        reader.config_mut().expand_empty_elements = true;

        let mut buf = Vec::with_capacity(4096);
        let mut in_sheet_data = false;
        let mut current_row: u32 = 0;
        let mut current_col: u32 = 0;
        let mut in_cell = false;
        let mut cell_row: u32 = 0;
        let mut cell_col: u32 = 0;
        let mut cell_ref = String::new();
        let mut cell_kind = CellKind::Number;
        let mut cell_style: usize = 0;
        let mut cell_has_formula = false;
        let mut formula_matches_region = false;
        let mut has_v_elem = false;
        let mut has_v_text = false;
        let mut in_v = false;
        let mut in_is = false;
        let mut in_t = false;
        let mut is_rph_depth: u32 = 0;
        let mut text_buf = String::new();

        loop {
            match reader.read_event_into(&mut buf)? {
                Event::Start(e) => match e.local_name().as_ref() {
                    b"sheetData" => in_sheet_data = true,
                    b"row" if in_sheet_data => {
                        let mut explicit_row = None;
                        for attr in e.attributes() {
                            let attr = attr?;
                            if attr.key.as_ref() == b"r" {
                                explicit_row =
                                    Some(std::str::from_utf8(&attr.value)?.parse::<u32>()?);
                            }
                        }
                        let next_row = explicit_row.unwrap_or(current_row + 1);
                        if next_row <= current_row || next_row > 1_048_576 {
                            return Ok(json!({"protocol": 1, "fast": false, "reason": "non-monotonic row"}));
                        }
                        if next_row > max_needed_row {
                            break;
                        }
                        current_row = next_row;
                        current_col = 0;
                    }
                    b"c" if in_sheet_data => {
                        in_cell = true;
                        cell_ref.clear();
                        cell_kind = CellKind::Number;
                        cell_style = 0;
                        cell_has_formula = false;
                        formula_matches_region = false;
                        has_v_elem = false;
                        has_v_text = false;
                        in_v = false;
                        in_is = false;
                        in_t = false;
                        is_rph_depth = 0;
                        text_buf.clear();
                        let mut explicit_coord = None;
                        for attr in e.attributes() {
                            let attr = attr?;
                            match attr.key.as_ref() {
                                b"r" => {
                                    let s = std::str::from_utf8(&attr.value)?;
                                    cell_ref.push_str(s);
                                    explicit_coord = Some(parse_coord_bytes(&attr.value)?);
                                }
                                b"t" => {
                                    cell_kind = match attr.value.as_ref() {
                                        b"n" => CellKind::Number,
                                        b"s" => CellKind::SharedString,
                                        b"inlineStr" => CellKind::InlineString,
                                        b"str" => CellKind::FormulaString,
                                        b"b" => CellKind::Bool,
                                        b"e" => CellKind::Error,
                                        b"d" => CellKind::IsoDate,
                                        _ => {
                                            return Ok(json!({"protocol": 1, "fast": false, "reason": "unknown cell type"}));
                                        }
                                    };
                                }
                                b"s" => {
                                    cell_style =
                                        std::str::from_utf8(&attr.value)?.parse::<usize>()?;
                                }
                                _ => (),
                            }
                        }
                        let (r, c) = explicit_coord.unwrap_or((current_row, current_col + 1));
                        if r != current_row {
                            return Ok(json!({"protocol": 1, "fast": false, "reason": "cell row mismatch"}));
                        }
                        cell_row = r;
                        cell_col = c;
                        current_col = c;
                    }
                    b"f" if in_cell && !cell_has_formula => {
                        cell_has_formula = true;
                        let mut ref_attr: Option<String> = None;
                        for attr in e.attributes() {
                            let attr = attr?;
                            if attr.key.as_ref() == b"ref" {
                                ref_attr = Some(
                                    attr.decoded_and_normalized_value(
                                        XmlVersion::Implicit1_0,
                                        reader.decoder(),
                                    )?
                                    .into_owned(),
                                );
                            }
                        }
                        let ref_str = ref_attr.as_deref().unwrap_or(&cell_ref);
                        if ref_str.is_empty() {
                            return Ok(json!({"protocol": 1, "fast": false, "reason": "formula missing coord"}));
                        }
                        let (left, top, right, bottom) = formula_bounds(ref_str)?;
                        formula_matches_region = bounds_only.iter().any(|&(mc, mr, xc, xr)| {
                            left <= xc && mc <= right && top <= xr && mr <= bottom
                        });
                    }
                    b"v" if in_cell => {
                        in_v = true;
                        has_v_elem = true;
                    }
                    b"is" if in_cell => in_is = true,
                    b"rPh" if in_is => is_rph_depth += 1,
                    b"t" if in_is && is_rph_depth == 0 => in_t = true,
                    _ => (),
                },
                Event::End(e) => match e.local_name().as_ref() {
                    b"sheetData" => {
                        break;
                    }
                    b"v" if in_cell => in_v = false,
                    b"is" if in_cell => {
                        in_is = false;
                        is_rph_depth = 0;
                    }
                    b"rPh" if in_is => is_rph_depth = is_rph_depth.saturating_sub(1),
                    b"t" if in_is && is_rph_depth == 0 => in_t = false,
                    b"c" if in_cell => {
                        in_cell = false;
                        if formula_matches_region {
                            let cache_ok =
                                has_v_elem && (has_v_text || cell_kind == CellKind::FormulaString);
                            if !cache_ok {
                                return Ok(json!({
                                    "protocol": 1,
                                    "missing_formula_cache": {
                                        "sheet": sheet_name,
                                        "cell": cell_ref,
                                    }
                                }));
                            }
                        }
                        // Check if cell falls in any requested region.
                        let mut targets: Vec<(usize, usize, usize)> = Vec::new();
                        for &(req_idx, (min_col, min_row, max_col, max_row)) in regions {
                            if cell_row >= min_row
                                && cell_row <= max_row
                                && cell_col >= min_col
                                && cell_col <= max_col
                            {
                                targets.push((
                                    req_idx,
                                    (cell_row - min_row) as usize,
                                    (cell_col - min_col) as usize,
                                ));
                            }
                        }
                        if targets.is_empty() {
                            continue;
                        }
                        let val: Value = match cell_kind {
                            CellKind::IsoDate => {
                                return Ok(json!({"protocol": 1, "fast": false, "reason": "iso date"}));
                            }
                            CellKind::Number => {
                                if !has_v_text {
                                    Value::String(String::new())
                                } else {
                                    let trimmed = text_buf.trim();
                                    let fid = format_ids.get(cell_style).copied().unwrap_or(0);
                                    if may_be_date_format(fid, &custom_formats) {
                                        let num: f64 = match trimmed.parse::<f64>() {
                                            Ok(n) if n.is_finite() => n,
                                            _ => {
                                                return Ok(json!({"protocol": 1, "fast": false, "reason": "non-finite date"}));
                                            }
                                        };
                                        let is_int = !trimmed.contains(['.', 'e', 'E'])
                                            && trimmed.parse::<i64>().is_ok();
                                        json!({"__excel_date": num, "num_fmt_id": fid, "is_int": is_int})
                                    } else if !trimmed.contains(['.', 'e', 'E']) {
                                        if let Ok(iv) = trimmed.parse::<i64>() {
                                            json!(iv)
                                        } else {
                                            match trimmed.parse::<f64>() {
                                                Ok(fv) if fv.is_finite() => json!(fv),
                                                _ => return Ok(json!({"protocol": 1, "fast": false, "reason": "bad number"})),
                                            }
                                        }
                                    } else {
                                        match trimmed.parse::<f64>() {
                                            Ok(fv) if fv.is_finite() => json!(fv),
                                            _ => return Ok(json!({"protocol": 1, "fast": false, "reason": "bad float"})),
                                        }
                                    }
                                }
                            }
                            CellKind::SharedString => {
                                if !has_v_text {
                                    Value::String(String::new())
                                } else {
                                    let idx: usize = text_buf.trim().parse()?;
                                    let text = shared_strings
                                        .as_ref()
                                        .and_then(|s| s.get(idx))
                                        .ok_or("shared string out of bounds")?;
                                    if has_openpyxl_escape(text) {
                                        return Ok(json!({"protocol": 1, "fast": false, "reason": "escaped string"}));
                                    }
                                    Value::String(text.clone())
                                }
                            }
                            CellKind::InlineString | CellKind::FormulaString => {
                                if has_openpyxl_escape(&text_buf) {
                                    return Ok(json!({"protocol": 1, "fast": false, "reason": "escaped inline string"}));
                                }
                                Value::String(text_buf.clone())
                            }
                            CellKind::Bool => {
                                if !has_v_text {
                                    Value::String(String::new())
                                } else {
                                    let trimmed = text_buf.trim();
                                    Value::Bool(trimmed == "1" || trimmed.eq_ignore_ascii_case("true"))
                                }
                            }
                            CellKind::Error => {
                                if !has_v_text {
                                    Value::String(String::new())
                                } else {
                                    Value::String(text_buf.clone())
                                }
                            }
                        };
                        for (req_idx, r, c) in targets {
                            results[req_idx][r][c] = val.clone();
                        }
                    }
                    _ => (),
                },
                Event::Text(e) if in_v || in_t => {
                    let s = e.decode()?;
                    if in_v && !s.is_empty() {
                        has_v_text = true;
                    }
                    text_buf.push_str(&s);
                }
                Event::GeneralRef(e) if in_v || in_t => {
                    if let Some(ch) = e.resolve_char_ref()? {
                        if in_v {
                            has_v_text = true;
                        }
                        text_buf.push(ch);
                    } else {
                        let name = e.decode()?;
                        if let Some(resolved) = resolve_xml_entity(&name) {
                            if in_v {
                                has_v_text = true;
                            }
                            text_buf.push_str(resolved);
                        } else {
                            return Ok(json!({"protocol": 1, "fast": false, "reason": "unknown entity"}));
                        }
                    }
                }
                Event::CData(e) if in_v || in_t => {
                    let s = String::from_utf8_lossy(e.as_ref());
                    if in_v && !s.is_empty() {
                        has_v_text = true;
                    }
                    text_buf.push_str(&s);
                }
                Event::Eof => break,
                _ => (),
            }
            buf.clear();
        }
        // Match openpyxl ReadOnlyWorksheet.iter_rows: stop at the last XML row present in sheetData.
        for &(req_idx, (_, min_row, _, max_row)) in regions {
            let kept = if current_row < min_row {
                0
            } else {
                (max_row.min(current_row) - min_row + 1) as usize
            };
            results[req_idx].truncate(kept);
        }
    }

    Ok(json!({
        "protocol": 1,
        "fast": true,
        "epoch1904": epoch1904,
        "custom_formats": custom_formats,
        "results": results,
    }))
}
