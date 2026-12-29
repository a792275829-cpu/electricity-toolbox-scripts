//! Single-pass streaming XLSX reader emitting compact binary columns for large frames.
use quick_xml::{escape::resolve_xml_entity, events::Event, Reader};
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, HashMap},
    fs::File,
    io::{BufReader, BufWriter, Read, Write},
    path::Path,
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

fn read_workbook_and_styles(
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

#[derive(Clone, Copy, PartialEq, Eq)]
enum CellType {
    Number,
    SharedString,
    InlineString,
    FormulaString,
    Bool,
    Error,
    IsoDate,
}

enum ColData {
    Empty,
    Numeric {
        values: Vec<f64>,
        has_empty: bool,
        all_int: bool,
        style_ids: Vec<usize>,
    },
    Str {
        vocab: Vec<String>,
        index: HashMap<String, i32>,
        codes: Vec<i32>,
    },
}

impl ColData {
    fn push_number(&mut self, data_row: usize, value: f64, style: usize) -> bool {
        if !value.is_finite() || value.abs() >= (1_u64 << 53) as f64 {
            return false;
        }
        let is_int = value.fract() == 0.0;
        match self {
            ColData::Empty => {
                let mut values = vec![f64::NAN; data_row];
                let has_empty = data_row > 0;
                values.push(value);
                *self = ColData::Numeric {
                    values,
                    has_empty,
                    all_int: is_int,
                    style_ids: vec![style],
                };
                true
            }
            ColData::Numeric {
                values,
                has_empty,
                all_int,
                style_ids,
            } => {
                if data_row < values.len() {
                    return false;
                }
                if data_row > values.len() {
                    values.resize(data_row, f64::NAN);
                    *has_empty = true;
                }
                values.push(value);
                if !is_int {
                    *all_int = false;
                }
                if !style_ids.contains(&style) {
                    style_ids.push(style);
                }
                true
            }
            ColData::Str { .. } => false,
        }
    }

    fn push_str(&mut self, data_row: usize, text: String) -> bool {
        if text.is_empty() {
            return true;
        }
        if has_openpyxl_escape(&text) {
            return false;
        }
        match self {
            ColData::Empty => {
                let mut codes = vec![-1_i32; data_row];
                let mut index = HashMap::new();
                index.insert(text.clone(), 0);
                codes.push(0);
                *self = ColData::Str {
                    vocab: vec![text],
                    index,
                    codes,
                };
                true
            }
            ColData::Str {
                vocab,
                index,
                codes,
            } => {
                if data_row < codes.len() {
                    return false;
                }
                if data_row > codes.len() {
                    codes.resize(data_row, -1);
                }
                let code = if let Some(&existing) = index.get(&text) {
                    existing
                } else {
                    let next = match i32::try_from(vocab.len()) {
                        Ok(n) => n,
                        Err(_) => return false,
                    };
                    index.insert(text.clone(), next);
                    vocab.push(text);
                    next
                };
                codes.push(code);
                true
            }
            ColData::Numeric { .. } => false,
        }
    }
}

fn bail(reason: &str) -> Value {
    json!({"protocol": 1, "fast": false, "reason": reason})
}

pub fn read_binary(path: &str, selected: &[String], payload: &Value) -> Result<Value, Error> {
    let output_dir = payload["output_dir"]
        .as_str()
        .ok_or("missing output_dir")?;
    let mut zip = ZipArchive::new(File::open(path)?)?;
    let (epoch1904, sheets, rels, format_ids, custom_formats) =
        read_workbook_and_styles(&mut zip)?;
    if format_ids
        .iter()
        .any(|fid| *fid >= 164 && !custom_formats.contains_key(&fid.to_string()))
    {
        return Err("missing custom Excel number format".into());
    }
    let preferred = selected
        .iter()
        .find(|name| sheets.iter().any(|(n, _)| n == *name))
        .cloned()
        .or_else(|| sheets.first().map(|(n, _)| n.clone()))
        .ok_or("workbook has no sheets")?;
    let (_, rid) = sheets
        .iter()
        .find(|(n, _)| n == &preferred)
        .ok_or("selected sheet not found")?;
    let target = rels.get(rid).ok_or("missing worksheet relationship")?;
    let ws_path = resolve_sheet_path(target)?;
    let shared_strings = read_shared_strings(&mut zip)?;

    let ws_file = zip.by_name(&ws_path)?;
    let mut reader = Reader::from_reader(BufReader::with_capacity(256 * 1024, ws_file));
    reader.config_mut().expand_empty_elements = true;

    let mut headers: Vec<Option<String>> = Vec::new();
    let mut columns: Vec<ColData> = Vec::new();
    let mut max_data_row: usize = 0;

    let mut buf = Vec::with_capacity(4096);
    let mut in_sheet_data = false;
    let mut current_row: u32 = 0;
    let mut current_col: u32 = 0;
    let mut in_cell = false;
    let mut cell_row: u32 = 0;
    let mut cell_col: u32 = 0;
    let mut cell_type = CellType::Number;
    let mut cell_style: usize = 0;
    let mut in_v = false;
    let mut in_is = false;
    let mut in_t = false;
    let mut is_rph_depth: u32 = 0;
    let mut text_buf = String::new();
    let mut has_value_text = false;
    let mut has_merges = false;

    loop {
        match reader.read_event_into(&mut buf)? {
            Event::Start(e) => match e.local_name().as_ref() {
                b"sheetData" => in_sheet_data = true,
                b"mergeCell" => {
                    has_merges = true;
                }
                b"row" if in_sheet_data => {
                    let mut explicit_row = None;
                    for attr in e.attributes() {
                        let attr = attr?;
                        if attr.key.as_ref() == b"r" {
                            explicit_row = Some(std::str::from_utf8(&attr.value)?.parse::<u32>()?);
                        }
                    }
                    let next_row = explicit_row.unwrap_or(current_row + 1);
                    if next_row <= current_row || next_row > 1_048_576 {
                        return Ok(bail("non-monotonic row order"));
                    }
                    current_row = next_row;
                    current_col = 0;
                }
                b"c" if in_sheet_data => {
                    in_cell = true;
                    cell_type = CellType::Number;
                    cell_style = 0;
                    text_buf.clear();
                    has_value_text = false;
                    let mut explicit_coord = None;
                    for attr in e.attributes() {
                        let attr = attr?;
                        match attr.key.as_ref() {
                            b"r" => explicit_coord = Some(parse_coord_bytes(&attr.value)?),
                            b"t" => {
                                cell_type = match attr.value.as_ref() {
                                    b"n" => CellType::Number,
                                    b"s" => CellType::SharedString,
                                    b"inlineStr" => CellType::InlineString,
                                    b"str" => CellType::FormulaString,
                                    b"b" => CellType::Bool,
                                    b"e" => CellType::Error,
                                    b"d" => CellType::IsoDate,
                                    _ => return Ok(bail("unknown cell type")),
                                };
                            }
                            b"s" => {
                                cell_style = std::str::from_utf8(&attr.value)?.parse::<usize>()?;
                                if cell_style >= format_ids.len() {
                                    return Err("invalid Excel style index".into());
                                }
                            }
                            _ => (),
                        }
                    }
                    let (r, c) = explicit_coord.unwrap_or((current_row, current_col + 1));
                    if r != current_row {
                        return Ok(bail("cell row mismatch"));
                    }
                    cell_row = r;
                    cell_col = c;
                    current_col = c;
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
                    let col_idx = (cell_col - 1) as usize;
                    if cell_row == 1 {
                        if col_idx >= headers.len() {
                            headers.resize(col_idx + 1, None);
                            columns.resize_with(col_idx + 1, || ColData::Empty);
                        }
                        let header_text = match cell_type {
                            CellType::SharedString if has_value_text => {
                                let idx = text_buf.trim().parse::<usize>()?;
                                shared_strings
                                    .get(idx)
                                    .ok_or("shared string out of bounds")?
                                    .clone()
                            }
                            CellType::InlineString | CellType::FormulaString if has_value_text => {
                                text_buf.clone()
                            }
                            _ => return Ok(bail("non-string header cell")),
                        };
                        if header_text.is_empty() || has_openpyxl_escape(&header_text) {
                            return Ok(bail("empty or escaped header cell"));
                        }
                        headers[col_idx] = Some(header_text);
                    } else {
                        if headers.is_empty() {
                            return Ok(bail("missing row 1 header"));
                        }
                        if col_idx >= headers.len() {
                            if has_value_text {
                                return Ok(bail("data cell past header width"));
                            }
                        } else if has_value_text {
                            let data_row = (cell_row - 2) as usize;
                            let ok = match cell_type {
                                CellType::Number => {
                                    let trimmed = text_buf.trim();
                                    if trimmed.is_empty() {
                                        true
                                    } else {
                                        match trimmed.parse::<f64>() {
                                            Ok(v) => {
                                                max_data_row = max_data_row.max(data_row + 1);
                                                columns[col_idx]
                                                    .push_number(data_row, v, cell_style)
                                            }
                                            Err(_) => false,
                                        }
                                    }
                                }
                                CellType::SharedString => {
                                    let idx = text_buf.trim().parse::<usize>()?;
                                    let s = shared_strings
                                        .get(idx)
                                        .ok_or("shared string out of bounds")?
                                        .clone();
                                    if !s.is_empty() {
                                        max_data_row = max_data_row.max(data_row + 1);
                                    }
                                    columns[col_idx].push_str(data_row, s)
                                }
                                CellType::InlineString | CellType::FormulaString => {
                                    let s = std::mem::take(&mut text_buf);
                                    if !s.is_empty() {
                                        max_data_row = max_data_row.max(data_row + 1);
                                    }
                                    columns[col_idx].push_str(data_row, s)
                                }
                                CellType::Bool | CellType::Error | CellType::IsoDate => false,
                            };
                            if !ok {
                                return Ok(bail("unsupported cell type or mixed column"));
                            }
                        }
                    }
                }
                _ => (),
            },
            Event::Text(e) if in_v || in_t => {
                has_value_text = true;
                text_buf.push_str(&e.decode()?);
            }
            Event::GeneralRef(e) if in_v || in_t => {
                has_value_text = true;
                if let Some(ch) = e.resolve_char_ref()? {
                    text_buf.push(ch);
                } else {
                    let name = e.decode()?;
                    if let Some(resolved) = resolve_xml_entity(&name) {
                        text_buf.push_str(resolved);
                    } else {
                        return Err(format!("unknown XML entity &{name};").into());
                    }
                }
            }
            Event::CData(e) if in_v || in_t => {
                has_value_text = true;
                text_buf.push_str(&String::from_utf8_lossy(e.as_ref()));
            }
            Event::Eof => break,
            _ => (),
        }
        buf.clear();
    }

    if has_merges {
        return Ok(bail("merged cells present"));
    }
    // Trim trailing empty header slots, require all remaining headers to be present and unique.
    while headers.last().is_some_and(Option::is_none) {
        headers.pop();
        columns.pop();
    }
    if headers.is_empty() || headers.iter().any(Option::is_none) {
        return Ok(bail("empty header cells"));
    }
    let header_names: Vec<String> = headers.into_iter().map(Option::unwrap).collect();
    {
        let mut seen = HashMap::with_capacity(header_names.len());
        for name in &header_names {
            if seen.insert(name.as_str(), ()).is_some() {
                return Ok(bail("duplicate header names"));
            }
        }
    }
    let nrows = max_data_row;

    let out_dir = Path::new(output_dir);
    let f64_path = out_dir.join("columns.f64");
    let i32_path = out_dir.join("strings.i32");
    let mut f64_file = BufWriter::with_capacity(256 * 1024, File::create(&f64_path)?);
    let mut i32_file = BufWriter::with_capacity(256 * 1024, File::create(&i32_path)?);
    let mut f64_offset: usize = 0;
    let mut i32_offset: usize = 0;

    let mut col_meta = Vec::with_capacity(columns.len());
    for col in columns {
        match col {
            ColData::Empty => {
                col_meta.push(json!({"kind": "empty"}));
            }
            ColData::Numeric {
                mut values,
                mut has_empty,
                all_int,
                style_ids,
            } => {
                if values.len() < nrows {
                    values.resize(nrows, f64::NAN);
                    has_empty = true;
                }
                for v in &values {
                    f64_file.write_all(&v.to_le_bytes())?;
                }
                col_meta.push(json!({
                    "kind": "numeric",
                    "offset": f64_offset,
                    "has_empty": has_empty,
                    "all_int": all_int,
                    "style_ids": style_ids,
                }));
                f64_offset += nrows;
            }
            ColData::Str {
                vocab,
                mut codes,
                ..
            } => {
                if codes.len() < nrows {
                    codes.resize(nrows, -1);
                }
                for c in &codes {
                    i32_file.write_all(&c.to_le_bytes())?;
                }
                col_meta.push(json!({
                    "kind": "string",
                    "offset": i32_offset,
                    "vocab": vocab,
                }));
                i32_offset += nrows;
            }
        }
    }
    f64_file.flush()?;
    i32_file.flush()?;

    Ok(json!({
        "protocol": 1,
        "fast": true,
        "sheet": preferred,
        "epoch1904": epoch1904,
        "format_ids": format_ids,
        "custom_formats": custom_formats,
        "nrows": nrows,
        "headers": header_names,
        "columns": col_meta,
        "f64_path": f64_path.to_string_lossy(),
        "i32_path": i32_path.to_string_lossy(),
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_coordinates_and_escape_detection() {
        assert_eq!(parse_coord_bytes(b"A1").unwrap(), (1, 1));
        assert_eq!(parse_coord_bytes(b"BC97440").unwrap(), (97440, 55));
        assert!(parse_coord_bytes(b"A0").is_err());
        assert!(has_openpyxl_escape("abc_x000D_def"));
        assert!(!has_openpyxl_escape("00:15"));
        assert!(!has_openpyxl_escape("_x123_"));
    }
}
