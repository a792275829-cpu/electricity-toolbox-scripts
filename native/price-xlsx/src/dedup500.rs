//! Single-pass streaming XML filter for 500kV node price deduplication.
//! Skips float parsing and JSON transport for non-matching rows; Decimal averaging stays in Python.
use quick_xml::{escape::resolve_xml_entity, events::Event, Reader, XmlVersion};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, HashMap},
    fs::File,
    io::{BufReader, Read},
};
use zip::ZipArchive;

type Error = Box<dyn std::error::Error>;

#[derive(Deserialize)]
struct FilterPayload {
    /// When Some, match topology nodes (longest-first ordered); when None, keep 500kV nodes only.
    #[serde(default)]
    topology_nodes: Option<Vec<String>>,
}

/// Match `(?<!\d)(\d+)\s*[_-]?\s*k\s*v` (case-insensitive) and return the final match's integer.
pub(crate) fn price_node_voltage(name: &str) -> Option<u32> {
    let bytes = name.as_bytes();
    let len = bytes.len();
    let mut i = 0;
    let mut last: Option<u32> = None;
    while i < len {
        if bytes[i].is_ascii_digit() {
            let prev_digit = i > 0 && bytes[i - 1].is_ascii_digit();
            if !prev_digit {
                let d_start = i;
                while i < len && bytes[i].is_ascii_digit() {
                    i += 1;
                }
                let d_end = i;
                let mut j = d_end;
                while j < len && bytes[j].is_ascii_whitespace() {
                    j += 1;
                }
                if j < len && (bytes[j] == b'_' || bytes[j] == b'-') {
                    j += 1;
                }
                while j < len && bytes[j].is_ascii_whitespace() {
                    j += 1;
                }
                if j < len && (bytes[j] == b'k' || bytes[j] == b'K') {
                    j += 1;
                    while j < len && bytes[j].is_ascii_whitespace() {
                        j += 1;
                    }
                    if j < len && (bytes[j] == b'v' || bytes[j] == b'V') {
                        if let Ok(val) = name[d_start..d_end].parse::<u32>() {
                            last = Some(val);
                        }
                        i = j + 1;
                        continue;
                    }
                }
                continue;
            }
        }
        i += 1;
    }
    last
}

fn find_kv_prefix_ci(s: &str, digits: &str) -> Option<usize> {
    let bytes = s.as_bytes();
    let db = digits.as_bytes();
    let len = bytes.len();
    let mut i = 0;
    while i + db.len() + 2 <= len {
        if &bytes[i..i + db.len()] == db {
            let mut j = i + db.len();
            while j < len && bytes[j].is_ascii_whitespace() {
                j += 1;
            }
            if j + 1 < len
                && (bytes[j] == b'k' || bytes[j] == b'K')
                && (bytes[j + 1] == b'v' || bytes[j + 1] == b'V')
            {
                return Some(i);
            }
        }
        i += 1;
    }
    None
}

/// Exact match for `toolbox_shared.section_schema.normalize_price_node_name`.
pub(crate) fn normalize_price_node_name(name: &str) -> String {
    let mut text = name.trim().to_string();
    if let Some(rest) = text.strip_prefix("其他") {
        text = rest.to_string();
    }
    text = text
        .replace("开关站", "")
        .replace("换流站", "")
        .replace("站", "")
        .replace("变", "");
    // Remove "(500kV)" case-insensitively
    while let Some(pos) = text.to_ascii_lowercase().find("(500kv)") {
        text.replace_range(pos..pos + 7, "");
    }
    // Remove `500\s*kV.*$` (case-insensitive)
    if let Some(pos) = find_kv_prefix_ci(&text, "500") {
        text.truncate(pos);
    }
    // Remove `220\s*kV.*$` (case-insensitive)
    if let Some(pos) = find_kv_prefix_ci(&text, "220") {
        text.truncate(pos);
    }
    // Remove `#.*$`
    if let Some(pos) = text.find('#') {
        text.truncate(pos);
    }
    // Remove `\d+母$`
    if let Some(before_mu) = text.strip_suffix('母') {
        let trimmed = before_mu.trim_end_matches(|c: char| c.is_ascii_digit());
        if trimmed.len() < before_mu.len() {
            text = trimmed.to_string();
        }
    }
    text.trim().to_string()
}

fn is_time_header(s: &str) -> bool {
    let b = s.as_bytes();
    b.len() == 5
        && b[0].is_ascii_digit()
        && b[1].is_ascii_digit()
        && b[2] == b':'
        && b[3].is_ascii_digit()
        && b[4].is_ascii_digit()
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

fn read_zip_string(zip: &mut ZipArchive<File>, path: &str) -> Result<String, Error> {
    let mut text = String::new();
    zip.by_name(path)?.read_to_string(&mut text)?;
    Ok(text)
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
            Event::Text(e) if in_t => current.push_str(&e.decode()?),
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
            Event::CData(e) if in_t => current.push_str(&String::from_utf8_lossy(e.as_ref())),
            Event::Eof => break,
            _ => (),
        }
        buf.clear();
    }
    Ok(strings)
}

fn read_styles_date_flags(zip: &mut ZipArchive<File>) -> Result<Vec<bool>, Error> {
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
    Ok(format_ids
        .iter()
        .map(|&id| {
            if id >= 164 {
                custom_formats
                    .get(&id.to_string())
                    .is_some_and(|f| f.to_ascii_lowercase().contains(['y', 'm', 'd', 'h', 's']))
            } else {
                matches!(id, 14..=36 | 45..=47 | 50..=58)
            }
        })
        .collect())
}

struct TopologyMatcher {
    ordered: Vec<String>,
    exact: HashMap<String, String>,
    cache: HashMap<String, Option<String>>,
}

impl TopologyMatcher {
    fn new(nodes: Vec<String>) -> Self {
        let mut ordered = nodes;
        ordered.sort_by(|a, b| {
            b.chars()
                .count()
                .cmp(&a.chars().count())
                .then_with(|| a.cmp(b))
        });
        let mut exact = HashMap::new();
        for node in &ordered {
            exact
                .entry(normalize_price_node_name(node))
                .or_insert_with(|| node.clone());
        }
        Self {
            ordered,
            exact,
            cache: HashMap::new(),
        }
    }

    fn match_node(&mut self, raw_name: &str) -> Option<String> {
        let raw = raw_name.trim();
        if let Some(cached) = self.cache.get(raw) {
            return cached.clone();
        }
        let result = if !matches!(price_node_voltage(raw), None | Some(500)) {
            None
        } else {
            let norm = normalize_price_node_name(raw);
            if let Some(hit) = self.exact.get(&norm) {
                Some(hit.clone())
            } else {
                self.ordered
                    .iter()
                    .find(|node| raw.contains(node.as_str()))
                    .cloned()
            }
        };
        self.cache.insert(raw.to_string(), result.clone());
        result
    }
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

fn decode_cell_value(
    kind: CellKind,
    text: &str,
    has_text: bool,
    style: usize,
    date_flags: &[bool],
    shared_strings: &[String],
) -> Result<Option<Value>, Error> {
    match kind {
        CellKind::IsoDate | CellKind::Error => Ok(None), // bail
        CellKind::Number => {
            if !has_text {
                return Ok(Some(Value::Null));
            }
            if date_flags.get(style).copied().unwrap_or(false) {
                return Ok(None); // bail on date cell
            }
            let t = text.trim();
            if t.is_empty() {
                return Ok(Some(Value::Null));
            }
            if !t.contains(['.', 'e', 'E']) {
                if let Ok(iv) = t.parse::<i64>() {
                    if iv.unsigned_abs() <= (1_u64 << 53) {
                        return Ok(Some(json!(iv)));
                    }
                    return Ok(None);
                }
            }
            match t.parse::<f64>() {
                Ok(fv) if fv.is_finite() && fv.abs() <= (1_u64 << 53) as f64 => {
                    Ok(Some(json!(fv)))
                }
                _ => Ok(None),
            }
        }
        CellKind::SharedString => {
            if !has_text {
                return Ok(Some(Value::Null));
            }
            let idx: usize = text.trim().parse()?;
            let s = shared_strings
                .get(idx)
                .ok_or("shared string out of bounds")?;
            if has_openpyxl_escape(s) {
                return Ok(None);
            }
            Ok(Some(Value::String(s.clone())))
        }
        CellKind::InlineString | CellKind::FormulaString => {
            if has_openpyxl_escape(text) {
                return Ok(None);
            }
            Ok(Some(Value::String(text.to_string())))
        }
        CellKind::Bool => {
            if !has_text {
                return Ok(Some(Value::Null));
            }
            let t = text.trim();
            Ok(Some(Value::Bool(t == "1" || t.eq_ignore_ascii_case("true"))))
        }
    }
}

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

fn fast_scan_sheet(
    ws_bytes: &[u8],
    date_flags: &[bool],
    shared_strings: &[String],
    matcher: &mut Option<TopologyMatcher>,
) -> Option<Result<(bool, Vec<String>, Vec<Value>, usize), Error>> {
    // Only use fast scanner for standard un-namespaced sheetData without comments/CDATA.
    let sd_open = find_subslice(ws_bytes, b"<sheetData")?;
    let sd_gt = sd_open + ws_bytes[sd_open..].iter().position(|&b| b == b'>')?;
    if ws_bytes[sd_gt - 1] == b'/' {
        return Some(Ok((false, Vec::new(), Vec::new(), 0)));
    }
    let sd_close = sd_gt + 1 + find_subslice(&ws_bytes[sd_gt + 1..], b"</sheetData>")?;
    let body = &ws_bytes[sd_gt + 1..sd_close];
    if find_subslice(body, b"<!--").is_some()
        || find_subslice(body, b"<![CDATA[").is_some()
        || find_subslice(body, b"<rPh").is_some()
    {
        return None;
    }

    let mut pos = 0_usize;
    let mut current_row: u32 = 0;
    let mut header_parsed = false;
    let mut node_col: u32 = 0;
    let mut data_item_col: u32 = 0;
    let mut time_cols: Vec<u32> = Vec::new();
    let mut time_col_to_slot: HashMap<u32, usize> = HashMap::new();
    let mut time_headers: Vec<String> = Vec::new();
    let mut node_before_times = false;

    let mut matched_rows: Vec<Value> = Vec::new();
    let mut sheet_removed: usize = 0;

    while pos < body.len() {
        while pos < body.len() && body[pos].is_ascii_whitespace() {
            pos += 1;
        }
        if pos >= body.len() {
            break;
        }
        if !body[pos..].starts_with(b"<row") {
            return None;
        }
        let open_gt = pos + body[pos..].iter().position(|&b| b == b'>')?;
        let self_closing = body[open_gt - 1] == b'/';
        let (row_body, next_pos) = if self_closing {
            (&body[0..0], open_gt + 1)
        } else {
            let end_rel = find_subslice(&body[open_gt + 1..], b"</row>")?;
            (&body[open_gt + 1..open_gt + 1 + end_rel], open_gt + 1 + end_rel + 6)
        };

        // Parse optional row `r="..."`
        let row_open = &body[pos + 4..open_gt];
        let mut explicit_row = None;
        let mut a = 0;
        while a + 3 < row_open.len() {
            if row_open[a].is_ascii_whitespace()
                && row_open[a + 1] == b'r'
                && row_open[a + 2] == b'='
                && row_open[a + 3] == b'"'
            {
                let vs = a + 4;
                let ve = vs + row_open[vs..].iter().position(|&b| b == b'"')?;
                explicit_row = std::str::from_utf8(&row_open[vs..ve]).ok()?.parse::<u32>().ok();
                break;
            }
            a += 1;
        }
        let next_row = explicit_row.unwrap_or(current_row + 1);
        if next_row <= current_row {
            return None;
        }
        if current_row == 0 && next_row > 1 {
            return Some(Ok((false, Vec::new(), Vec::new(), 0)));
        }
        current_row = next_row;
        pos = next_pos;

        // Parse cells inside `row_body`
        let mut cpos = 0_usize;
        let mut current_col: u32 = 0;

        if !header_parsed {
            let mut header_cells: BTreeMap<u32, String> = BTreeMap::new();
            while cpos < row_body.len() {
                while cpos < row_body.len() && row_body[cpos].is_ascii_whitespace() {
                    cpos += 1;
                }
                if cpos >= row_body.len() {
                    break;
                }
                if !row_body[cpos..].starts_with(b"<c") {
                    return None;
                }
                let c_gt = cpos + row_body[cpos..].iter().position(|&b| b == b'>')?;
                let c_self = row_body[c_gt - 1] == b'/';
                let (c_body, c_next) = if c_self {
                    (&row_body[0..0], c_gt + 1)
                } else {
                    let end_rel = find_subslice(&row_body[c_gt + 1..], b"</c>")?;
                    (&row_body[c_gt + 1..c_gt + 1 + end_rel], c_gt + 1 + end_rel + 4)
                };
                let (col, kind, style, text, has_text) = parse_fast_cell(
                    &row_body[cpos + 2..c_gt],
                    c_body,
                    current_row,
                    current_col,
                )?;
                current_col = col;
                cpos = c_next;
                let val = match decode_cell_value(kind, &text, has_text, style, date_flags, shared_strings) {
                    Ok(Some(v)) => v,
                    Ok(None) => return None,
                    Err(e) => return Some(Err(e)),
                };
                let s = match &val {
                    Value::Null => String::new(),
                    Value::String(s) => s.trim().to_string(),
                    other => other.to_string(),
                };
                header_cells.insert(col, s);
            }
            header_parsed = true;
            let mut found_node = None;
            let mut found_item = None;
            for (&col, text) in &header_cells {
                if found_node.is_none() && text == "节点名称" {
                    found_node = Some(col);
                }
                if found_item.is_none() && text == "数据项" {
                    found_item = Some(col);
                }
                if is_time_header(text) {
                    time_col_to_slot.insert(col, time_cols.len());
                    time_cols.push(col);
                    time_headers.push(text.clone());
                }
            }
            if let (Some(nc), Some(dc)) = (found_node, found_item) {
                if time_cols.is_empty() {
                    return Some(Ok((false, Vec::new(), Vec::new(), 0)));
                }
                node_col = nc;
                data_item_col = dc;
                node_before_times = time_cols.iter().all(|&tc| nc < tc);
            } else {
                return Some(Ok((false, Vec::new(), Vec::new(), 0)));
            }
            continue;
        }

        // Data row: fast-skip entire rest of row as soon as `node_col` fails to match!
        let mut row_has_non_empty = false;
        let mut row_node_seen = false;
        let mut row_matched = false;
        let mut row_node_val = Value::Null;
        let mut row_data_item_val = Value::Null;
        let mut row_topo_node: Option<String> = None;
        let mut row_voltage: Option<u32> = None;
        let mut row_prices: Vec<Value> = Vec::new();
        let mut deferred_cells: Vec<(u32, Value)> = Vec::new();

        while cpos < row_body.len() {
            while cpos < row_body.len() && row_body[cpos].is_ascii_whitespace() {
                cpos += 1;
            }
            if cpos >= row_body.len() {
                break;
            }
            if !row_body[cpos..].starts_with(b"<c") {
                return None;
            }
            let c_gt = cpos + row_body[cpos..].iter().position(|&b| b == b'>')?;
            let c_self = row_body[c_gt - 1] == b'/';
            let (c_body, c_next) = if c_self {
                (&row_body[0..0], c_gt + 1)
            } else {
                let end_rel = find_subslice(&row_body[c_gt + 1..], b"</c>")?;
                (&row_body[c_gt + 1..c_gt + 1 + end_rel], c_gt + 1 + end_rel + 4)
            };
            let (col, kind, style, text, has_text) = parse_fast_cell(
                &row_body[cpos + 2..c_gt],
                c_body,
                current_row,
                current_col,
            )?;
            current_col = col;
            cpos = c_next;

            let is_relevant = col == node_col
                || col == data_item_col
                || time_col_to_slot.contains_key(&col);
            if !is_relevant {
                if !row_has_non_empty && has_text {
                    row_has_non_empty = true;
                }
                continue;
            }

            let val = match decode_cell_value(kind, &text, has_text, style, date_flags, shared_strings) {
                Ok(Some(v)) => v,
                Ok(None) => return None,
                Err(e) => return Some(Err(e)),
            };
            let cell_non_empty = match &val {
                Value::Null => false,
                Value::String(s) => !s.trim().is_empty(),
                _ => true,
            };
            if cell_non_empty {
                row_has_non_empty = true;
            }

            if col == node_col {
                row_node_seen = true;
                let name_text = match &val {
                    Value::Null => String::new(),
                    Value::String(s) => s.clone(),
                    other => other.to_string(),
                };
                row_voltage = price_node_voltage(&name_text);
                if let Some(ref mut m) = matcher {
                    row_topo_node = m.match_node(&name_text);
                    row_matched = row_topo_node.is_some();
                } else {
                    row_matched = row_voltage == Some(500);
                }
                row_node_val = val;
                if node_before_times && !row_matched && row_has_non_empty {
                    // Instant skip of all 96 remaining price cells in this non-matching row!
                    break;
                }
                if node_before_times && row_matched {
                    row_prices = vec![Value::Null; time_cols.len()];
                }
            } else if col == data_item_col {
                row_data_item_val = val;
            } else if let Some(&slot) = time_col_to_slot.get(&col) {
                if node_before_times {
                    if row_matched {
                        row_prices[slot] = val;
                    }
                } else {
                    deferred_cells.push((col, val));
                }
            }
            if node_before_times && row_node_seen && !row_matched && row_has_non_empty {
                break;
            }
        }

        if !row_has_non_empty {
            continue;
        }
        if row_matched {
            if !node_before_times {
                row_prices = vec![Value::Null; time_cols.len()];
                for (c, v) in deferred_cells {
                    if let Some(&slot) = time_col_to_slot.get(&c) {
                        row_prices[slot] = v;
                    }
                }
            }
            matched_rows.push(json!({
                "node": row_node_val,
                "data_item": row_data_item_val,
                "topology_node": row_topo_node,
                "is_500kv": row_voltage == Some(500),
                "prices": row_prices,
            }));
        } else {
            sheet_removed += 1;
        }
    }

    Some(Ok((header_parsed, time_headers, matched_rows, sheet_removed)))
}

fn parse_fast_cell(
    c_attrs: &[u8],
    c_body: &[u8],
    current_row: u32,
    current_col: u32,
) -> Option<(u32, CellKind, usize, String, bool)> {
    let mut explicit_coord = None;
    let mut kind = CellKind::Number;
    let mut style: usize = 0;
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
            return None;
        }
        let quote = c_attrs[a];
        if quote != b'"' && quote != b'\'' {
            return None;
        }
        a += 1;
        let vs = a;
        let ve = vs + c_attrs[vs..].iter().position(|&b| b == quote)?;
        let val = &c_attrs[vs..ve];
        a = ve + 1;
        match key {
            b"r" => explicit_coord = parse_coord_bytes(val).ok(),
            b"t" => {
                kind = match val {
                    b"n" => CellKind::Number,
                    b"s" => CellKind::SharedString,
                    b"inlineStr" => CellKind::InlineString,
                    b"str" => CellKind::FormulaString,
                    b"b" => CellKind::Bool,
                    b"e" => CellKind::Error,
                    b"d" => CellKind::IsoDate,
                    _ => return None,
                };
            }
            b"s" => {
                style = std::str::from_utf8(val).ok()?.parse::<usize>().ok()?;
            }
            _ => (),
        }
    }
    let (r, c) = explicit_coord.unwrap_or((current_row, current_col + 1));
    if r != current_row {
        return None;
    }
    if c_body.is_empty() {
        return Some((c, kind, style, String::new(), false));
    }
    if c_body.starts_with(b"<v>") && c_body.ends_with(b"</v>") {
        let inner = &c_body[3..c_body.len() - 4];
        if inner.contains(&b'&') || inner.contains(&b'<') {
            return None;
        }
        let s = std::str::from_utf8(inner).ok()?.to_string();
        let has_t = !s.is_empty();
        return Some((c, kind, style, s, has_t));
    }
    if kind == CellKind::InlineString {
        let t_pos = find_subslice(c_body, b"<t")?;
        let t_gt = t_pos + c_body[t_pos..].iter().position(|&b| b == b'>')?;
        if c_body[t_gt - 1] == b'/' {
            return Some((c, kind, style, String::new(), false));
        }
        let t_end = t_gt + 1 + find_subslice(&c_body[t_gt + 1..], b"</t>")?;
        let inner = &c_body[t_gt + 1..t_end];
        if inner.contains(&b'&') || inner.contains(&b'<') {
            return None;
        }
        let s = std::str::from_utf8(inner).ok()?.to_string();
        let has_t = !s.is_empty();
        return Some((c, kind, style, s, has_t));
    }
    if let Some(v_pos) = find_subslice(c_body, b"<v>") {
        let v_end = v_pos + 3 + find_subslice(&c_body[v_pos + 3..], b"</v>")?;
        let inner = &c_body[v_pos + 3..v_end];
        if inner.contains(&b'&') || inner.contains(&b'<') {
            return None;
        }
        let s = std::str::from_utf8(inner).ok()?.to_string();
        let has_t = !s.is_empty();
        return Some((c, kind, style, s, has_t));
    }
    if find_subslice(c_body, b"<v").is_none() && find_subslice(c_body, b"<is").is_none() {
        return Some((c, kind, style, String::new(), false));
    }
    None
}

pub fn filter_workbook(path: &str, payload: Value) -> Result<Value, Error> {
    let req: FilterPayload = serde_json::from_value(payload)?;
    let mut matcher = req.topology_nodes.map(TopologyMatcher::new);

    let mut zip = ZipArchive::new(File::open(path)?)?;
    let wb_xml = read_zip_string(&mut zip, "xl/workbook.xml")?;
    let rels_xml = read_zip_string(&mut zip, "xl/_rels/workbook.xml.rels")?;

    let mut rels = HashMap::new();
    {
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

    let mut sheet_entries = Vec::new();
    {
        let mut reader = Reader::from_str(&wb_xml);
        reader.config_mut().expand_empty_elements = true;
        loop {
            match reader.read_event()? {
                Event::Start(e) if e.local_name().as_ref() == b"sheet" => {
                    let mut name = None;
                    let mut rid = None;
                    for attr in e.attributes() {
                        let attr = attr?;
                        let k = attr.key.as_ref();
                        if k == b"name" {
                            name = Some(
                                attr.decoded_and_normalized_value(
                                    XmlVersion::Implicit1_0,
                                    reader.decoder(),
                                )?
                                .into_owned(),
                            );
                        } else if k.ends_with(b":id") {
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
                        if let Some((target, kind)) = rels.get(&r) {
                            if !kind.contains("chartsheet") {
                                let part = resolve_sheet_path(target)?;
                                if zip.index_for_name(&part).is_some() {
                                    sheet_entries.push((n, part));
                                }
                            }
                        }
                    }
                }
                Event::Eof => break,
                _ => (),
            }
        }
    }

    let date_flags = read_styles_date_flags(&mut zip)?;
    let shared_strings = read_shared_strings(&mut zip)?;

    let mut out_sheets = Vec::new();
    let mut total_removed: usize = 0;

    for (sheet_name, part) in sheet_entries {
        let mut raw_ws = Vec::new();
        zip.by_name(&part)?.read_to_end(&mut raw_ws)?;
        if let Some(fast_res) = fast_scan_sheet(&raw_ws, &date_flags, &shared_strings, &mut matcher) {
            let (has_header, time_headers, matched_rows, sheet_removed) = fast_res?;
            if has_header {
                total_removed += sheet_removed;
                out_sheets.push(json!({
                    "title": sheet_name,
                    "time_headers": time_headers,
                    "rows": matched_rows,
                }));
            }
            continue;
        }
        let mut reader = Reader::from_reader(raw_ws.as_slice());
        reader.config_mut().expand_empty_elements = true;

        let mut buf = Vec::with_capacity(4096);
        let mut in_sheet_data = false;
        let mut current_row: u32 = 0;
        let mut current_col: u32 = 0;

        let mut header_row_cells: BTreeMap<u32, String> = BTreeMap::new();
        let mut header_parsed = false;
        let mut node_col: u32 = 0;
        let mut data_item_col: u32 = 0;
        let mut time_cols: Vec<u32> = Vec::new();
        let mut time_col_to_slot: HashMap<u32, usize> = HashMap::new();
        let mut time_headers: Vec<String> = Vec::new();
        let mut skip_sheet = false;

        // Per-row state (for rows >= 2)
        let mut row_has_non_empty = false;
        let mut row_node_seen = false;
        let mut row_matched = false;
        let mut row_node_val = Value::Null;
        let mut row_data_item_val = Value::Null;
        let mut row_topo_node: Option<String> = None;
        let mut row_voltage: Option<u32> = None;
        let mut row_prices: Vec<Value> = Vec::new();
        // If node_col comes AFTER some time columns (rare), buffer cells until row ends
        let mut node_before_times = false;
        let mut deferred_cells: Vec<(u32, Value)> = Vec::new();

        // Cell state
        let mut in_cell = false;
        let mut cell_col: u32 = 0;
        let mut cell_kind = CellKind::Number;
        let mut cell_style: usize = 0;
        let mut in_v = false;
        let mut in_is = false;
        let mut in_t = false;
        let mut is_rph_depth: u32 = 0;
        let mut has_v_text = false;
        let mut text_buf = String::new();

        let mut matched_rows: Vec<Value> = Vec::new();
        let mut sheet_removed: usize = 0;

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
                        if next_row <= current_row {
                            return Ok(json!({"protocol": 1, "fast": false}));
                        }
                        if current_row == 0 && next_row > 1 {
                            // Row 1 is empty -> no header on row 1, skip sheet (matches calamine/Python)
                            skip_sheet = true;
                            break;
                        }
                        current_row = next_row;
                        current_col = 0;
                        if header_parsed {
                            row_has_non_empty = false;
                            row_node_seen = false;
                            row_matched = false;
                            row_node_val = Value::Null;
                            row_data_item_val = Value::Null;
                            row_topo_node = None;
                            row_voltage = None;
                            if node_before_times {
                                row_prices.clear();
                            } else {
                                deferred_cells.clear();
                            }
                        }
                    }
                    b"c" if in_sheet_data => {
                        in_cell = true;
                        cell_kind = CellKind::Number;
                        cell_style = 0;
                        in_v = false;
                        in_is = false;
                        in_t = false;
                        is_rph_depth = 0;
                        has_v_text = false;
                        text_buf.clear();
                        let mut explicit_coord = None;
                        for attr in e.attributes() {
                            let attr = attr?;
                            match attr.key.as_ref() {
                                b"r" => explicit_coord = Some(parse_coord_bytes(&attr.value)?),
                                b"t" => {
                                    cell_kind = match attr.value.as_ref() {
                                        b"n" => CellKind::Number,
                                        b"s" => CellKind::SharedString,
                                        b"inlineStr" => CellKind::InlineString,
                                        b"str" => CellKind::FormulaString,
                                        b"b" => CellKind::Bool,
                                        b"e" => CellKind::Error,
                                        b"d" => CellKind::IsoDate,
                                        _ => return Ok(json!({"protocol": 1, "fast": false})),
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
                            return Ok(json!({"protocol": 1, "fast": false}));
                        }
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
                        if current_row == 1 {
                            let Some(val) = decode_cell_value(
                                cell_kind,
                                &text_buf,
                                has_v_text,
                                cell_style,
                                &date_flags,
                                &shared_strings,
                            )?
                            else {
                                return Ok(json!({"protocol": 1, "fast": false}));
                            };
                            let s = match &val {
                                Value::Null => String::new(),
                                Value::String(s) => s.trim().to_string(),
                                other => other.to_string(),
                            };
                            header_row_cells.insert(cell_col, s);
                        } else if header_parsed {
                            // Fast skip for non-matched rows when node_col already checked!
                            if node_before_times && row_node_seen && !row_matched {
                                if !row_has_non_empty {
                                    // Check if cell is non-empty without parsing floats
                                    let non_empty = match cell_kind {
                                        CellKind::SharedString => {
                                            has_v_text
                                                && text_buf
                                                    .trim()
                                                    .parse::<usize>()
                                                    .ok()
                                                    .and_then(|i| shared_strings.get(i))
                                                    .is_some_and(|s| !s.trim().is_empty())
                                        }
                                        CellKind::InlineString | CellKind::FormulaString => {
                                            !text_buf.trim().is_empty()
                                        }
                                        _ => has_v_text && !text_buf.trim().is_empty(),
                                    };
                                    if non_empty {
                                        row_has_non_empty = true;
                                    }
                                }
                                continue;
                            }

                            let is_relevant = cell_col == node_col
                                || cell_col == data_item_col
                                || time_col_to_slot.contains_key(&cell_col);
                            if !is_relevant {
                                if !row_has_non_empty {
                                    let non_empty = match cell_kind {
                                        CellKind::SharedString => {
                                            has_v_text
                                                && text_buf
                                                    .trim()
                                                    .parse::<usize>()
                                                    .ok()
                                                    .and_then(|i| shared_strings.get(i))
                                                    .is_some_and(|s| !s.trim().is_empty())
                                        }
                                        CellKind::InlineString | CellKind::FormulaString => {
                                            !text_buf.trim().is_empty()
                                        }
                                        _ => has_v_text && !text_buf.trim().is_empty(),
                                    };
                                    if non_empty {
                                        row_has_non_empty = true;
                                    }
                                }
                                continue;
                            }

                            let Some(val) = decode_cell_value(
                                cell_kind,
                                &text_buf,
                                has_v_text,
                                cell_style,
                                &date_flags,
                                &shared_strings,
                            )?
                            else {
                                return Ok(json!({"protocol": 1, "fast": false}));
                            };
                            let cell_non_empty = match &val {
                                Value::Null => false,
                                Value::String(s) => !s.trim().is_empty(),
                                _ => true,
                            };
                            if cell_non_empty {
                                row_has_non_empty = true;
                            }

                            if cell_col == node_col {
                                row_node_seen = true;
                                let name_text = match &val {
                                    Value::Null => String::new(),
                                    Value::String(s) => s.clone(),
                                    other => other.to_string(),
                                };
                                row_voltage = price_node_voltage(&name_text);
                                if let Some(ref mut m) = matcher {
                                    row_topo_node = m.match_node(&name_text);
                                    row_matched = row_topo_node.is_some();
                                } else {
                                    row_matched = row_voltage == Some(500);
                                }
                                row_node_val = val;
                                if node_before_times && row_matched {
                                    row_prices = vec![Value::Null; time_cols.len()];
                                }
                            } else if cell_col == data_item_col {
                                row_data_item_val = val;
                            } else if let Some(&slot) = time_col_to_slot.get(&cell_col) {
                                if node_before_times {
                                    if row_matched {
                                        row_prices[slot] = val;
                                    }
                                } else {
                                    deferred_cells.push((cell_col, val));
                                }
                            }
                        }
                    }
                    b"row" if in_sheet_data => {
                        if current_row == 1 {
                            header_parsed = true;
                            let mut found_node = None;
                            let mut found_item = None;
                            for (&col, text) in &header_row_cells {
                                if found_node.is_none() && text == "节点名称" {
                                    found_node = Some(col);
                                }
                                if found_item.is_none() && text == "数据项" {
                                    found_item = Some(col);
                                }
                                if is_time_header(text) {
                                    time_col_to_slot.insert(col, time_cols.len());
                                    time_cols.push(col);
                                    time_headers.push(text.clone());
                                }
                            }
                            if let (Some(nc), Some(dc)) = (found_node, found_item) {
                                if time_cols.is_empty() {
                                    skip_sheet = true;
                                    break;
                                }
                                node_col = nc;
                                data_item_col = dc;
                                node_before_times = time_cols.iter().all(|&tc| nc < tc);
                            } else {
                                skip_sheet = true;
                                break;
                            }
                        } else if header_parsed {
                            if !row_has_non_empty {
                                continue;
                            }
                            if row_matched {
                                if !node_before_times {
                                    row_prices = vec![Value::Null; time_cols.len()];
                                    for (c, v) in deferred_cells.drain(..) {
                                        if let Some(&slot) = time_col_to_slot.get(&c) {
                                            row_prices[slot] = v;
                                        }
                                    }
                                }
                                matched_rows.push(json!({
                                    "node": row_node_val,
                                    "data_item": row_data_item_val,
                                    "topology_node": row_topo_node,
                                    "is_500kv": row_voltage == Some(500),
                                    "prices": std::mem::take(&mut row_prices),
                                }));
                            } else {
                                sheet_removed += 1;
                            }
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
                            return Ok(json!({"protocol": 1, "fast": false}));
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

        if !skip_sheet && header_parsed {
            total_removed += sheet_removed;
            out_sheets.push(json!({
                "title": sheet_name,
                "time_headers": time_headers,
                "rows": matched_rows,
            }));
        }
    }

    Ok(json!({
        "protocol": 1,
        "fast": true,
        "removed_rows": total_removed,
        "sheets": out_sheets,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn voltage_and_name_normalization_match_python() {
        assert_eq!(price_node_voltage("其他凤城站500kV"), Some(500));
        assert_eq!(price_node_voltage("某500kV变220kV侧"), Some(220));
        assert_eq!(price_node_voltage("其他500_kV母线"), Some(500));
        assert_eq!(price_node_voltage("凤城"), None);
        assert_eq!(normalize_price_node_name("其他凤城站500kV#1母"), "凤城");
        assert_eq!(normalize_price_node_name("顺德开关站(500kV)1母"), "顺德");
        assert_eq!(normalize_price_node_name("穗东换流站500 kV2母"), "穗东");
        assert_eq!(normalize_price_node_name("水乡变220kV"), "水乡");
    }
}
