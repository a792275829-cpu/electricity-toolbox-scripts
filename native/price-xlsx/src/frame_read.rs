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

    fn push_str(&mut self, data_row: usize, text: &str) -> bool {
        if text.is_empty() {
            return true;
        }
        if has_openpyxl_escape(text) {
            return false;
        }
        match self {
            ColData::Empty => {
                let mut codes = vec![-1_i32; data_row];
                let mut index = HashMap::new();
                let owned = text.to_string();
                index.insert(owned.clone(), 0);
                codes.push(0);
                *self = ColData::Str {
                    vocab: vec![owned],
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
                let code = if let Some(&existing) = index.get(text) {
                    existing
                } else {
                    let next = match i32::try_from(vocab.len()) {
                        Ok(n) => n,
                        Err(_) => return false,
                    };
                    let owned = text.to_string();
                    index.insert(owned.clone(), next);
                    vocab.push(owned);
                    next
                };
                codes.push(code);
                true
            }
            ColData::Numeric { .. } => false,
        }
    }
}

const POW10_F64: [f64; 16] = [
    1e0, 1e1, 1e2, 1e3, 1e4, 1e5, 1e6, 1e7, 1e8, 1e9, 1e10, 1e11, 1e12, 1e13, 1e14, 1e15,
];

/// Exact IEEE-754 fast parser for plain decimal numbers (`<= 15` digits, `<= 15` fractional digits).
/// Falls back to `str::parse::<f64>()` for scientific notation, long mantissas, or edge inputs.
#[inline]
fn parse_fast_f64(bytes: &[u8]) -> Option<f64> {
    let mut start = 0;
    let mut end = bytes.len();
    while start < end && bytes[start].is_ascii_whitespace() {
        start += 1;
    }
    while end > start && bytes[end - 1].is_ascii_whitespace() {
        end -= 1;
    }
    let b = &bytes[start..end];
    if b.is_empty() {
        return None;
    }
    let mut i = 0;
    let neg = if b[0] == b'-' {
        i = 1;
        true
    } else if b[0] == b'+' {
        i = 1;
        false
    } else {
        false
    };
    if i >= b.len() {
        return None;
    }
    let mut mantissa: u64 = 0;
    let mut digits = 0_usize;
    let mut seen_dot = false;
    let mut frac_digits = 0_usize;
    let mut simple = true;
    while i < b.len() {
        let ch = b[i];
        if ch.is_ascii_digit() {
            if digits >= 15 {
                simple = false;
                break;
            }
            mantissa = mantissa * 10 + (ch - b'0') as u64;
            if mantissa > 0 || seen_dot {
                digits += 1;
            }
            if seen_dot {
                frac_digits += 1;
            }
        } else if ch == b'.' && !seen_dot {
            seen_dot = true;
        } else {
            simple = false;
            break;
        }
        i += 1;
    }
    if simple && frac_digits < POW10_F64.len() && mantissa < (1_u64 << 53) {
        let v = if frac_digits == 0 {
            mantissa as f64
        } else {
            (mantissa as f64) / POW10_F64[frac_digits]
        };
        return Some(if neg { -v } else { v });
    }
    std::str::from_utf8(b).ok()?.parse::<f64>().ok()
}

#[inline]
fn parse_u32_ascii(bytes: &[u8]) -> Option<u32> {
    if bytes.is_empty() {
        return None;
    }
    let mut n = 0_u32;
    for &b in bytes {
        if !b.is_ascii_digit() {
            return None;
        }
        n = n.checked_mul(10)?.checked_add((b - b'0') as u32)?;
    }
    Some(n)
}

#[inline]
fn find_subslice(haystack: &[u8], needle: &[u8]) -> Option<usize> {
    if needle.is_empty() || needle.len() > haystack.len() {
        return None;
    }
    let first = needle[0];
    let limit = haystack.len() - needle.len();
    let mut i = 0;
    while i <= limit {
        if let Some(rel) = haystack[i..=limit].iter().position(|&b| b == first) {
            let pos = i + rel;
            if &haystack[pos..pos + needle.len()] == needle {
                return Some(pos);
            }
            i = pos + 1;
        } else {
            break;
        }
    }
    None
}

fn decode_xml_text_bytes(bytes: &[u8]) -> Option<std::borrow::Cow<'_, str>> {
    if !bytes.contains(&b'&') {
        return std::str::from_utf8(bytes).ok().map(std::borrow::Cow::Borrowed);
    }
    let s = std::str::from_utf8(bytes).ok()?;
    let mut out = String::with_capacity(s.len());
    let mut rest = s;
    while let Some(pos) = rest.find('&') {
        out.push_str(&rest[..pos]);
        rest = &rest[pos + 1..];
        let semi = rest.find(';')?;
        let ent = &rest[..semi];
        if let Some(hex) = ent.strip_prefix("#x").or_else(|| ent.strip_prefix("#X")) {
            let code = u32::from_str_radix(hex, 16).ok()?;
            out.push(char::from_u32(code)?);
        } else if let Some(dec) = ent.strip_prefix('#') {
            let code = dec.parse::<u32>().ok()?;
            out.push(char::from_u32(code)?);
        } else {
            match ent {
                "amp" => out.push('&'),
                "lt" => out.push('<'),
                "gt" => out.push('>'),
                "quot" => out.push('"'),
                "apos" => out.push('\''),
                _ => return None,
            }
        }
        rest = &rest[semi + 1..];
    }
    out.push_str(rest);
    Some(std::borrow::Cow::Owned(out))
}

enum FastScanOutcome {
    Done {
        headers: Vec<Option<String>>,
        columns: Vec<ColData>,
        max_data_row: usize,
    },
    Bail(String),
    FallbackXml,
}

/// Zero-allocation streaming byte scanner for standard openpyxl/Excel sheetData XML.
/// Returns `FallbackXml` on any unusual XML construct so the general `quick_xml` reader takes over.
fn scan_sheet_fast(
    mut ws_file: impl Read,
    format_ids_len: usize,
    shared_strings: &[String],
) -> Result<FastScanOutcome, Error> {
    let mut buf: Vec<u8> = Vec::with_capacity(512 * 1024);
    let mut tmp = vec![0_u8; 256 * 1024];
    let mut eof = false;

    // Fill buffer until we find `<sheetData`
    let mut in_sheet_data = false;
    let mut headers: Vec<Option<String>> = Vec::new();
    let mut columns: Vec<ColData> = Vec::new();
    let mut max_data_row: usize = 0;
    let mut current_row: u32 = 0;
    let mut saw_end_sheet_data = false;

    loop {
        if !eof && buf.len() < 128 * 1024 {
            let n = ws_file.read(&mut tmp)?;
            if n == 0 {
                eof = true;
            } else {
                buf.extend_from_slice(&tmp[..n]);
            }
        }

        if !in_sheet_data {
            if let Some(pos) = find_subslice(&buf, b"<sheetData") {
                if let Some(gt) = buf[pos..].iter().position(|&b| b == b'>') {
                    let after_open = pos + gt + 1;
                    if buf[pos + gt - 1] == b'/' {
                        // Empty <sheetData/>
                        buf.drain(..after_open);
                        break;
                    }
                    buf.drain(..after_open);
                    in_sheet_data = true;
                } else if eof {
                    return Ok(FastScanOutcome::FallbackXml);
                } else {
                    continue;
                }
            } else if eof {
                return Ok(FastScanOutcome::FallbackXml);
            } else {
                // Keep last 16 bytes in case `<sheetData` straddles boundary
                if buf.len() > 16 {
                    let drop_len = buf.len() - 16;
                    buf.drain(..drop_len);
                }
                continue;
            }
        }

        // Process complete rows inside `buf`
        let mut cursor = 0_usize;
        while cursor < buf.len() {
            // Skip whitespace
            while cursor < buf.len() && buf[cursor].is_ascii_whitespace() {
                cursor += 1;
            }
            if cursor >= buf.len() {
                break;
            }
            if buf[cursor] != b'<' {
                return Ok(FastScanOutcome::FallbackXml);
            }
            // Need enough bytes to inspect tag start
            if buf.len() - cursor < 16 && !eof {
                break;
            }
            if buf[cursor..].starts_with(b"</sheetData>") {
                cursor += b"</sheetData>".len();
                saw_end_sheet_data = true;
                break;
            }
            if !buf[cursor..].starts_with(b"<row") {
                return Ok(FastScanOutcome::FallbackXml);
            }
            let after_row_kw = cursor + 4;
            if after_row_kw >= buf.len() {
                if eof {
                    return Ok(FastScanOutcome::FallbackXml);
                }
                break;
            }
            if !matches!(buf[after_row_kw], b' ' | b'\t' | b'\r' | b'\n' | b'>' | b'/') {
                return Ok(FastScanOutcome::FallbackXml);
            }
            let Some(open_gt_rel) = buf[cursor..].iter().position(|&b| b == b'>') else {
                if eof {
                    return Ok(FastScanOutcome::FallbackXml);
                }
                break;
            };
            let open_gt = cursor + open_gt_rel;
            let self_closing_row = buf[open_gt - 1] == b'/';
            let (row_body_start, row_body_end, next_cursor) = if self_closing_row {
                (open_gt + 1, open_gt + 1, open_gt + 1)
            } else {
                let Some(close_rel) = find_subslice(&buf[open_gt + 1..], b"</row>") else {
                    if eof {
                        return Ok(FastScanOutcome::FallbackXml);
                    }
                    break;
                };
                let body_end = open_gt + 1 + close_rel;
                (open_gt + 1, body_end, body_end + 6)
            };

            // Parse optional row `r="..."`
            let row_open = &buf[cursor + 4..open_gt];
            let mut explicit_row = None;
            {
                let mut a = 0;
                while a + 3 < row_open.len() {
                    if row_open[a].is_ascii_whitespace()
                        && row_open[a + 1] == b'r'
                        && row_open[a + 2] == b'='
                        && row_open[a + 3] == b'"'
                    {
                        let vs = a + 4;
                        if let Some(ve_rel) = row_open[vs..].iter().position(|&b| b == b'"') {
                            explicit_row = parse_u32_ascii(&row_open[vs..vs + ve_rel]);
                            break;
                        }
                    }
                    a += 1;
                }
            }
            let next_row = explicit_row.unwrap_or(current_row + 1);
            if next_row <= current_row || next_row > 1_048_576 {
                return Ok(FastScanOutcome::Bail("non-monotonic row order".into()));
            }
            current_row = next_row;
            let mut current_col: u32 = 0;

            // Scan cells in `&buf[row_body_start..row_body_end]`
            let row_body = &buf[row_body_start..row_body_end];
            let mut p = 0_usize;
            while p < row_body.len() {
                while p < row_body.len() && row_body[p].is_ascii_whitespace() {
                    p += 1;
                }
                if p >= row_body.len() {
                    break;
                }
                if !row_body[p..].starts_with(b"<c")
                    || p + 2 >= row_body.len()
                    || !matches!(row_body[p + 2], b' ' | b'\t' | b'\r' | b'\n' | b'>' | b'/')
                {
                    return Ok(FastScanOutcome::FallbackXml);
                }
                let Some(c_gt_rel) = row_body[p..].iter().position(|&b| b == b'>') else {
                    return Ok(FastScanOutcome::FallbackXml);
                };
                let c_gt = p + c_gt_rel;
                let c_self_closing = row_body[c_gt - 1] == b'/';
                let (c_body, c_next) = if c_self_closing {
                    (&row_body[0..0], c_gt + 1)
                } else {
                    let Some(c_close_rel) = find_subslice(&row_body[c_gt + 1..], b"</c>") else {
                        return Ok(FastScanOutcome::FallbackXml);
                    };
                    (
                        &row_body[c_gt + 1..c_gt + 1 + c_close_rel],
                        c_gt + 1 + c_close_rel + 4,
                    )
                };

                // Parse `<c` attributes: `r`, `s`, `t`
                let c_attrs = &row_body[p + 2..c_gt];
                let mut explicit_coord = None;
                let mut cell_type = CellType::Number;
                let mut cell_style: usize = 0;
                let mut a = 0;
                while a < c_attrs.len() {
                    while a < c_attrs.len() && c_attrs[a].is_ascii_whitespace() {
                        a += 1;
                    }
                    if a >= c_attrs.len() || c_attrs[a] == b'/' {
                        break;
                    }
                    let ks = a;
                    while a < c_attrs.len() && c_attrs[a] != b'=' && !c_attrs[a].is_ascii_whitespace() {
                        a += 1;
                    }
                    let key = &c_attrs[ks..a];
                    while a < c_attrs.len() && (c_attrs[a].is_ascii_whitespace() || c_attrs[a] == b'=') {
                        a += 1;
                    }
                    if a >= c_attrs.len() {
                        return Ok(FastScanOutcome::FallbackXml);
                    }
                    let quote = c_attrs[a];
                    if quote != b'"' && quote != b'\'' {
                        return Ok(FastScanOutcome::FallbackXml);
                    }
                    a += 1;
                    let vs = a;
                    let Some(ve_rel) = c_attrs[vs..].iter().position(|&b| b == quote) else {
                        return Ok(FastScanOutcome::FallbackXml);
                    };
                    let val = &c_attrs[vs..vs + ve_rel];
                    a = vs + ve_rel + 1;
                    match key {
                        b"r" => explicit_coord = Some(parse_coord_bytes(val)?),
                        b"t" => {
                            cell_type = match val {
                                b"n" => CellType::Number,
                                b"s" => CellType::SharedString,
                                b"inlineStr" => CellType::InlineString,
                                b"str" => CellType::FormulaString,
                                b"b" => CellType::Bool,
                                b"e" => CellType::Error,
                                b"d" => CellType::IsoDate,
                                _ => return Ok(FastScanOutcome::Bail("unknown cell type".into())),
                            };
                        }
                        b"s" => {
                            let Some(st) = parse_u32_ascii(val) else {
                                return Ok(FastScanOutcome::FallbackXml);
                            };
                            cell_style = st as usize;
                            if cell_style >= format_ids_len {
                                return Err("invalid Excel style index".into());
                            }
                        }
                        _ => (),
                    }
                }

                let (r, c) = explicit_coord.unwrap_or((current_row, current_col + 1));
                if r != current_row {
                    return Ok(FastScanOutcome::Bail("cell row mismatch".into()));
                }
                current_col = c;
                let col_idx = (c - 1) as usize;

                if !c_body.is_empty() {
                    // Extract inner text bytes for `<v>...</v>` or `<is><t...>...</t></is>`
                    let text_bytes: Option<&[u8]> = if c_body.starts_with(b"<v>") && c_body.ends_with(b"</v>") {
                        let inner = &c_body[3..c_body.len() - 4];
                        if inner.contains(&b'&') || inner.contains(&b'<') {
                            return Ok(FastScanOutcome::FallbackXml);
                        }
                        Some(inner)
                    } else if cell_type == CellType::InlineString {
                        if find_subslice(c_body, b"<rPh").is_some()
                            || find_subslice(c_body, b"<![CDATA[").is_some()
                        {
                            return Ok(FastScanOutcome::FallbackXml);
                        }
                        // Fast path: single `<is><t ...>TEXT</t></is>` with no entities
                        if let Some(t_pos) = find_subslice(c_body, b"<t") {
                            let after_t = t_pos + 2;
                            if after_t < c_body.len()
                                && matches!(c_body[after_t], b'>' | b' ' | b'\t' | b'/')
                            {
                                let Some(t_gt_rel) = c_body[t_pos..].iter().position(|&b| b == b'>') else {
                                    return Ok(FastScanOutcome::FallbackXml);
                                };
                                let t_gt = t_pos + t_gt_rel;
                                if c_body[t_gt - 1] == b'/' {
                                    Some(b"")
                                } else if let Some(t_end_rel) = find_subslice(&c_body[t_gt + 1..], b"</t>") {
                                    let inner = &c_body[t_gt + 1..t_gt + 1 + t_end_rel];
                                    let rest = &c_body[t_gt + 1 + t_end_rel + 4..];
                                    if inner.contains(&b'<')
                                        || find_subslice(rest, b"<t").is_some()
                                    {
                                        return Ok(FastScanOutcome::FallbackXml);
                                    }
                                    Some(inner)
                                } else {
                                    return Ok(FastScanOutcome::FallbackXml);
                                }
                            } else {
                                return Ok(FastScanOutcome::FallbackXml);
                            }
                        } else {
                            None
                        }
                    } else if let Some(v_pos) = find_subslice(c_body, b"<v>") {
                        let Some(v_end_rel) = find_subslice(&c_body[v_pos + 3..], b"</v>") else {
                            return Ok(FastScanOutcome::FallbackXml);
                        };
                        let inner = &c_body[v_pos + 3..v_pos + 3 + v_end_rel];
                        if inner.contains(&b'&') || inner.contains(&b'<') {
                            return Ok(FastScanOutcome::FallbackXml);
                        }
                        Some(inner)
                    } else if c_body == b"<v/>" || c_body == b"<v></v>" {
                        None
                    } else {
                        // Might have `<f>` with empty `<v>` or non-standard tag
                        if find_subslice(c_body, b"<v").is_none() && find_subslice(c_body, b"<is").is_none() {
                            None
                        } else {
                            return Ok(FastScanOutcome::FallbackXml);
                        }
                    };

                    if current_row == 1 {
                        if col_idx >= headers.len() {
                            headers.resize(col_idx + 1, None);
                            columns.resize_with(col_idx + 1, || ColData::Empty);
                        }
                        let Some(tb) = text_bytes else {
                            return Ok(FastScanOutcome::Bail("non-string header cell".into()));
                        };
                        let header_text = match cell_type {
                            CellType::SharedString => {
                                let idx = std::str::from_utf8(tb)?.trim().parse::<usize>()?;
                                shared_strings
                                    .get(idx)
                                    .ok_or("shared string out of bounds")?
                                    .clone()
                            }
                            CellType::InlineString | CellType::FormulaString => {
                                let Some(decoded) = decode_xml_text_bytes(tb) else {
                                    return Ok(FastScanOutcome::FallbackXml);
                                };
                                decoded.into_owned()
                            }
                            _ => return Ok(FastScanOutcome::Bail("non-string header cell".into())),
                        };
                        if header_text.is_empty() || has_openpyxl_escape(&header_text) {
                            return Ok(FastScanOutcome::Bail("empty or escaped header cell".into()));
                        }
                        headers[col_idx] = Some(header_text);
                    } else {
                        if headers.is_empty() {
                            return Ok(FastScanOutcome::Bail("missing row 1 header".into()));
                        }
                        if col_idx >= headers.len() {
                            if text_bytes.is_some_and(|tb| !tb.is_empty()) {
                                return Ok(FastScanOutcome::Bail("data cell past header width".into()));
                            }
                        } else if let Some(tb) = text_bytes {
                            if !tb.is_empty() {
                                let data_row = (current_row - 2) as usize;
                                let ok = match cell_type {
                                    CellType::Number => {
                                        if let Some(v) = parse_fast_f64(tb) {
                                            max_data_row = max_data_row.max(data_row + 1);
                                            columns[col_idx].push_number(data_row, v, cell_style)
                                        } else if tb.iter().all(|b| b.is_ascii_whitespace()) {
                                            true
                                        } else {
                                            false
                                        }
                                    }
                                    CellType::SharedString => {
                                        let idx = std::str::from_utf8(tb)?.trim().parse::<usize>()?;
                                        let s = shared_strings
                                            .get(idx)
                                            .ok_or("shared string out of bounds")?;
                                        if !s.is_empty() {
                                            max_data_row = max_data_row.max(data_row + 1);
                                        }
                                        columns[col_idx].push_str(data_row, s)
                                    }
                                    CellType::InlineString | CellType::FormulaString => {
                                        let Some(decoded) = decode_xml_text_bytes(tb) else {
                                            return Ok(FastScanOutcome::FallbackXml);
                                        };
                                        if !decoded.is_empty() {
                                            max_data_row = max_data_row.max(data_row + 1);
                                        }
                                        columns[col_idx].push_str(data_row, &decoded)
                                    }
                                    CellType::Bool | CellType::Error | CellType::IsoDate => false,
                                };
                                if !ok {
                                    return Ok(FastScanOutcome::Bail(
                                        "unsupported cell type or mixed column".into(),
                                    ));
                                }
                            }
                        }
                    }
                } else if current_row == 1 {
                    return Ok(FastScanOutcome::Bail("non-string header cell".into()));
                }

                p = c_next;
            }

            cursor = next_cursor;
        }

        if cursor > 0 {
            buf.drain(..cursor);
        }
        if saw_end_sheet_data {
            break;
        }
        if eof {
            return Ok(FastScanOutcome::FallbackXml);
        }
    }

    // Check remaining trailing XML after `</sheetData>` for `<mergeCell`
    let mut tail = buf;
    ws_file.read_to_end(&mut tail)?;
    if find_subslice(&tail, b"<mergeCell").is_some() {
        return Ok(FastScanOutcome::Bail("merged cells present".into()));
    }

    Ok(FastScanOutcome::Done {
        headers,
        columns,
        max_data_row,
    })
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

    let (mut headers, mut columns, max_data_row) = {
        let fast_result = {
            let ws_file = zip.by_name(&ws_path)?;
            scan_sheet_fast(ws_file, format_ids.len(), &shared_strings)?
        };
        match fast_result {
            FastScanOutcome::Done {
                headers,
                columns,
                max_data_row,
            } => (headers, columns, max_data_row),
            FastScanOutcome::Bail(reason) => return Ok(bail(&reason)),
            FastScanOutcome::FallbackXml => {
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
                                                    .ok_or("shared string out of bounds")?;
                                                if !s.is_empty() {
                                                    max_data_row = max_data_row.max(data_row + 1);
                                                }
                                                columns[col_idx].push_str(data_row, s)
                                            }
                                            CellType::InlineString | CellType::FormulaString => {
                                                if !text_buf.is_empty() {
                                                    max_data_row = max_data_row.max(data_row + 1);
                                                }
                                                columns[col_idx].push_str(data_row, &text_buf)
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
                (headers, columns, max_data_row)
            }
        }
    };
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

    let mut chunk_buf: Vec<u8> = Vec::with_capacity(64 * 1024);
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
                for block in values.chunks(8192) {
                    chunk_buf.clear();
                    for v in block {
                        chunk_buf.extend_from_slice(&v.to_le_bytes());
                    }
                    f64_file.write_all(&chunk_buf)?;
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
                for block in codes.chunks(16384) {
                    chunk_buf.clear();
                    for c in block {
                        chunk_buf.extend_from_slice(&c.to_le_bytes());
                    }
                    i32_file.write_all(&chunk_buf)?;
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
