//! Single-pass value/number-format XML reader; full layout and template editing stay in Python.
use calamine::Data;
use quick_xml::{escape::resolve_xml_entity, events::Event, Reader, XmlVersion};
use serde_json::{json, Number, Value};
use std::{
    collections::BTreeMap,
    fs::File,
    io::{BufReader, Read},
    sync::atomic::{AtomicUsize, Ordering},
};
use zip::ZipArchive;

type Error = Box<dyn std::error::Error>;
type Attrs = BTreeMap<String, String>;

fn xml(zip: &mut ZipArchive<File>, path: &str) -> Result<String, Error> {
    let mut text = String::new();
    zip.by_name(path)?.read_to_string(&mut text)?;
    Ok(text)
}

fn tags(text: &str, mut visit: impl FnMut(&str, Attrs) -> Result<(), Error>) -> Result<(), Error> {
    let mut reader = Reader::from_str(text);
    reader.config_mut().expand_empty_elements = true;
    loop {
        match reader.read_event()? {
            Event::Start(e) => {
                let name = String::from_utf8(e.local_name().as_ref().to_vec())?;
                let mut attrs = Attrs::new();
                for attr in e.attributes() {
                    let attr = attr?;
                    attrs.insert(
                        String::from_utf8(attr.key.as_ref().to_vec())?,
                        attr.decoded_and_normalized_value(
                            XmlVersion::Implicit1_0,
                            reader.decoder(),
                        )?
                        .into_owned(),
                    );
                }
                visit(&name, attrs)?;
            }
            Event::End(e) => visit(
                &format!("/{}", std::str::from_utf8(e.local_name().as_ref())?),
                Attrs::new(),
            )?,
            Event::Eof => break,
            Event::Text(e) => {
                visit(
                    "#text",
                    BTreeMap::from([("value".to_string(), e.decode()?.into_owned())]),
                )?;
            }
            _ => (),
        }
    }
    Ok(())
}

pub(crate) fn coordinate(text: &str) -> Result<(u32, u32), Error> {
    coordinate_bytes(text.as_bytes())
}

fn coordinate_bytes(bytes: &[u8]) -> Result<(u32, u32), Error> {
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

fn format_coord(row: u32, col: u32) -> String {
    let mut letters = Vec::with_capacity(4);
    let mut c = col;
    while c > 0 {
        let rem = ((c - 1) % 26) as u8;
        letters.push((b'A' + rem) as char);
        c = (c - 1) / 26;
    }
    letters.reverse();
    let mut out: String = letters.into_iter().collect();
    out.push_str(&row.to_string());
    out
}

fn sheet_path(target: &str) -> Result<String, Error> {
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

pub(crate) fn scalar(cell: &Data) -> Result<Value, Error> {
    match cell {
        Data::Int(value) => Ok(json!(value)),
        Data::Float(value) if value.is_finite() => Ok(json!(value)),
        Data::Float(_) => Ok(Value::Null), // raw numeric metadata overrides non-finite XML values
        Data::DateTime(value) => Ok(json!({"excel_date": value.as_f64()})),
        Data::DateTimeIso(value) | Data::DurationIso(value) => Ok(json!({"iso_date": value})),
        Data::Error(value) => Ok(json!({"error": value.to_string()})),
        _ => super::cell_value(cell).map_err(Into::into),
    }
}

fn read_shared_strings(zip: &mut ZipArchive<File>, part: &str) -> Result<Vec<String>, Error> {
    let file = match zip.by_name(part) {
        Ok(f) => f,
        Err(_) => return Ok(Vec::new()),
    };
    let mut reader = Reader::from_reader(BufReader::with_capacity(128 * 1024, file));
    reader.config_mut().expand_empty_elements = true;
    let mut buf = Vec::with_capacity(4096);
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
                    let text = if current.contains("x005F_") {
                        let replaced = current.replace("x005F_", "");
                        current.clear();
                        replaced
                    } else {
                        std::mem::take(&mut current)
                    };
                    strings.push(text);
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

impl CellKind {
    fn from_bytes(b: &[u8]) -> Option<Self> {
        match b {
            b"n" => Some(Self::Number),
            b"s" => Some(Self::SharedString),
            b"inlineStr" => Some(Self::InlineString),
            b"str" => Some(Self::FormulaString),
            b"b" => Some(Self::Bool),
            b"e" => Some(Self::Error),
            b"d" => Some(Self::IsoDate),
            _ => None,
        }
    }
}

fn parse_numeric_value(raw: &str, compact: bool) -> Result<(Option<Value>, bool), Error> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Ok((None, false));
    }
    let has_float_marker = trimmed
        .as_bytes()
        .iter()
        .any(|&b| b == b'.' || b == b'e' || b == b'E');
    if !has_float_marker {
        if let Ok(i) = trimmed.parse::<i64>() {
            return Ok((Some(Value::from(i)), false));
        }
        // Integer outside i64 range or non-numeric token like NaN/inf.
        if trimmed.parse::<f64>().is_ok() {
            return Ok((None, true));
        }
        return Err(format!("invalid numeric cell value: {trimmed}").into());
    }
    let v = trimmed.parse::<f64>()?;
    if !v.is_finite() {
        return Ok((None, true));
    }
    if compact && v.fract() == 0.0 && v.abs() < (1_u64 << 53) as f64 {
        return Ok((Some(Value::from(v as i64)), false));
    }
    match Number::from_f64(v) {
        Some(n) => Ok((Some(Value::Number(n)), false)),
        None => Ok((None, true)),
    }
}

pub fn read(path: &str, selected: &[String]) -> Result<Value, Error> {
    read_impl(path, selected, false)
}

pub fn frame(path: &str, selected: &[String]) -> Result<Value, Error> {
    read_impl(path, selected, true)
}

pub fn read_many(paths: &[String], selected: &[String]) -> Value {
    if paths.len() <= 1 {
        let books: Vec<Value> = paths
            .iter()
            .map(|path| {
                read(path, selected).unwrap_or_else(|e| json!({"error": e.to_string()}))
            })
            .collect();
        return json!({"protocol": 1, "books": books});
    }
    let workers = std::thread::available_parallelism()
        .map_or(4, |n| n.get())
        .min(6)
        .min(paths.len());
    let next = AtomicUsize::new(0);
    let slots: Vec<std::sync::Mutex<Option<Value>>> =
        (0..paths.len()).map(|_| std::sync::Mutex::new(None)).collect();
    std::thread::scope(|scope| {
        for _ in 0..workers {
            scope.spawn(|| loop {
                let idx = next.fetch_add(1, Ordering::Relaxed);
                if idx >= paths.len() {
                    break;
                }
                let result = read(&paths[idx], selected)
                    .unwrap_or_else(|e| json!({"error": e.to_string()}));
                *slots[idx].lock().unwrap() = Some(result);
            });
        }
    });
    let books: Vec<Value> = slots
        .into_iter()
        .map(|slot| slot.into_inner().unwrap().unwrap())
        .collect();
    json!({"protocol": 1, "books": books})
}

fn read_impl(path: &str, selected: &[String], compact: bool) -> Result<Value, Error> {
    let mut zip = ZipArchive::new(File::open(path)?)?;
    let workbook = xml(&mut zip, "xl/workbook.xml")?;
    let mut epoch1904 = false;
    let mut names = Vec::new();
    tags(&workbook, |name, a| {
        if name == "workbookPr" {
            epoch1904 = matches!(a.get("date1904").map(String::as_str), Some("1" | "true"));
        }
        if name == "sheet" {
            let id = a
                .iter()
                .find(|(key, _)| key.ends_with(":id"))
                .ok_or("missing sheet relationship")?
                .1;
            names.push((
                a.get("name").ok_or("missing sheet name")?.clone(),
                id.clone(),
            ));
        }
        Ok(())
    })?;
    let mut rels = BTreeMap::new();
    let mut styles_part = "xl/styles.xml".to_string();
    let mut shared_strings_part = "xl/sharedStrings.xml".to_string();
    tags(&xml(&mut zip, "xl/_rels/workbook.xml.rels")?, |name, a| {
        if name == "Relationship" {
            if let (Some(id), Some(target)) = (a.get("Id"), a.get("Target")) {
                if let Some(kind) = a.get("Type") {
                    if kind.ends_with("/styles") {
                        styles_part = sheet_path(target)?;
                    } else if kind.ends_with("/sharedStrings") {
                        shared_strings_part = sheet_path(target)?;
                    }
                }
                rels.insert(id.clone(), target.clone());
            }
        }
        Ok(())
    })?;
    let mut format_ids = Vec::new();
    let mut custom_formats = BTreeMap::new();
    if let Ok(styles_xml) = xml(&mut zip, &styles_part) {
        let mut cell_xfs = false;
        tags(&styles_xml, |name, a| {
            if name == "numFmt" {
                custom_formats.insert(
                    a.get("numFmtId").ok_or("missing format id")?.clone(),
                    a.get("formatCode").ok_or("missing format code")?.clone(),
                );
            }
            if name == "cellXfs" {
                cell_xfs = true;
            }
            if name == "/cellXfs" {
                cell_xfs = false;
            }
            if cell_xfs && name == "xf" {
                format_ids.push(
                    a.get("numFmtId")
                        .map(|s| s.parse::<u32>())
                        .transpose()?
                        .unwrap_or(0),
                );
            }
            Ok(())
        })?;
    }
    if format_ids.is_empty() {
        format_ids.push(0);
    }
    let potential_dates: Vec<bool> = format_ids
        .iter()
        .map(|id| {
            if *id >= 164 {
                custom_formats
                    .get(&id.to_string())
                    .is_some_and(|fmt| fmt.to_ascii_lowercase().contains(['y', 'm', 'd', 'h', 's']))
            } else {
                matches!(*id, 14..=36 | 45..=47 | 50..=58)
            }
        })
        .collect();
    if compact {
        let preferred = selected
            .iter()
            .find(|name| names.iter().any(|(n, _)| n == *name))
            .cloned()
            .or_else(|| names.first().map(|(n, _)| n.clone()));
        names.retain(|(name, _)| Some(name) == preferred.as_ref());
    } else if !selected.is_empty() {
        names.retain(|(name, _)| selected.contains(name));
    }

    let mut shared_strings: Option<Vec<String>> = None;
    let has_shared_strings = zip.index_for_name(&shared_strings_part).is_some();

    let mut sheets = Vec::with_capacity(names.len());
    for (name, id) in names {
        let part = sheet_path(rels.get(&id).ok_or("missing worksheet relationship")?)?;
        if shared_strings.is_none() && has_shared_strings {
            shared_strings = Some(read_shared_strings(&mut zip, &shared_strings_part)?);
        }

        let ws_file = zip.by_name(&part)?;
        let mut parser = Reader::from_reader(BufReader::with_capacity(128 * 1024, ws_file));
        parser.config_mut().expand_empty_elements = true;

        let mut styles = BTreeMap::<String, usize>::new();
        let mut types = BTreeMap::<String, String>::new();
        let mut merges = Vec::new();
        let mut raw_numbers = BTreeMap::<String, String>::new();
        let mut object_cells = Vec::<(u32, u32)>::new();
        let mut sparse_cells = Vec::<(u32, u32, Value)>::new();
        let mut sparse_styles = Vec::<(u32, u32, i32)>::new();
        let mut special_rows = Vec::<u32>::new();
        let mut last_special_row = 0_u32;
        let mut max_style = 0_usize;

        let (mut actual_row, mut actual_col, mut declared_row, mut declared_col) =
            (0_u32, 0_u32, 0_u32, 0_u32);
        let (mut min_r, mut max_r, mut min_c, mut max_c) = (u32::MAX, 0_u32, u32::MAX, 0_u32);
        let (mut s_min_r, mut s_max_r, mut s_min_c, mut s_max_c) =
            (u32::MAX, 0_u32, u32::MAX, 0_u32);

        let mut buf = Vec::with_capacity(4096);
        let mut cur_row = 0_u32;
        let mut cur_col = 0_u32;

        let mut in_cell = false;
        let mut cell_row = 0_u32;
        let mut cell_col = 0_u32;
        let mut cell_kind = CellKind::Number;
        let mut cell_raw_type: Option<String> = None;

        let mut in_v = false;
        let mut has_v = false;
        let mut in_is = false;
        let mut saw_is = false;
        let mut in_t = false;
        let mut rph_depth = 0_u32;
        let mut text_buf = String::new();

        loop {
            match parser.read_event_into(&mut buf)? {
                Event::Start(element) => match element.local_name().as_ref() {
                    b"c" => {
                        let mut explicit_rc: Option<(u32, u32)> = None;
                        let mut kind = CellKind::Number;
                        let mut raw_type: Option<String> = None;
                        let mut style = 0_usize;
                        for attr in element.attributes() {
                            let attr = attr?;
                            match attr.key.as_ref() {
                                b"r" => {
                                    explicit_rc = Some(coordinate_bytes(&attr.value)?);
                                }
                                b"t" => {
                                    kind = CellKind::from_bytes(&attr.value)
                                        .ok_or("unsupported cell type")?;
                                    if !compact && attr.value.as_ref() != b"n" {
                                        raw_type = Some(
                                            std::str::from_utf8(&attr.value)?.to_string(),
                                        );
                                    }
                                }
                                b"s" => {
                                    style = std::str::from_utf8(&attr.value)?.parse::<usize>()?;
                                }
                                _ => (),
                            }
                        }
                        let (row, col) = if let Some((r, c)) = explicit_rc {
                            cur_col = c;
                            (r, c)
                        } else {
                            cur_col += 1;
                            (cur_row.max(1), cur_col)
                        };
                        actual_row = actual_row.max(row);
                        actual_col = actual_col.max(col);
                        max_style = max_style.max(style);
                        let is_pot_date = potential_dates.get(style).copied().unwrap_or(true);
                        if compact {
                            if is_pot_date {
                                styles.insert(format_coord(row, col), style);
                            }
                        } else {
                            let r0 = row - 1;
                            let c0 = col - 1;
                            s_min_r = s_min_r.min(r0);
                            s_max_r = s_max_r.max(r0);
                            s_min_c = s_min_c.min(c0);
                            s_max_c = s_max_c.max(c0);
                            sparse_styles.push((r0, c0, style as i32));
                            if is_pot_date && row != last_special_row {
                                special_rows.push(row);
                                last_special_row = row;
                            }
                        }
                        in_cell = true;
                        cell_row = row;
                        cell_col = col;
                        cell_kind = kind;
                        cell_raw_type = raw_type;
                        in_v = false;
                        has_v = false;
                        in_is = false;
                        saw_is = false;
                        in_t = false;
                        rph_depth = 0;
                        text_buf.clear();
                    }
                    b"v" if in_cell && cell_kind != CellKind::InlineString => {
                        in_v = true;
                        has_v = true;
                        text_buf.clear();
                    }
                    b"is" if in_cell && cell_kind == CellKind::InlineString => {
                        in_is = true;
                        saw_is = true;
                        text_buf.clear();
                    }
                    b"rPh" if in_is => {
                        rph_depth += 1;
                    }
                    b"t" if in_is && rph_depth == 0 => {
                        in_t = true;
                    }
                    b"row" => {
                        let mut explicit_row = None;
                        for attr in element.attributes() {
                            let attr = attr?;
                            if attr.key.as_ref() == b"r" {
                                let value = attr.decoded_and_normalized_value(
                                    XmlVersion::Implicit1_0,
                                    parser.decoder(),
                                )?;
                                explicit_row = Some(value.parse::<u32>()?);
                            }
                        }
                        cur_row = explicit_row.unwrap_or(cur_row + 1);
                        cur_col = 0;
                        actual_row = actual_row.max(cur_row);
                    }
                    b"dimension" | b"mergeCell" => {
                        let is_dim = element.local_name().as_ref() == b"dimension";
                        let mut found = false;
                        for attr in element.attributes() {
                            let attr = attr?;
                            if attr.key.as_ref() == b"ref" {
                                found = true;
                                let value = attr.decoded_and_normalized_value(
                                    XmlVersion::Implicit1_0,
                                    parser.decoder(),
                                )?;
                                if is_dim {
                                    (declared_row, declared_col) =
                                        coordinate(value.rsplit(':').next().unwrap())?;
                                } else {
                                    merges.push(value.into_owned());
                                }
                            }
                        }
                        if !found {
                            return Err("missing worksheet reference".into());
                        }
                    }
                    _ => (),
                },
                Event::Text(event)
                    if in_v || (in_is && in_t && rph_depth == 0) =>
                {
                    text_buf.push_str(&event.decode()?);
                }
                Event::GeneralRef(event)
                    if in_v || (in_is && in_t && rph_depth == 0) =>
                {
                    if let Some(ch) = event.resolve_char_ref()? {
                        text_buf.push(ch);
                    } else {
                        let entity = event.decode()?;
                        if let Some(resolved) = resolve_xml_entity(&entity) {
                            text_buf.push_str(resolved);
                        } else {
                            return Err(format!("unknown XML entity &{entity};").into());
                        }
                    }
                }
                Event::CData(event)
                    if in_v || (in_is && in_t && rph_depth == 0) =>
                {
                    text_buf.push_str(&String::from_utf8_lossy(event.as_ref()));
                }
                Event::End(element) => match element.local_name().as_ref() {
                    b"v" => in_v = false,
                    b"t" if in_is && rph_depth == 0 => in_t = false,
                    b"rPh" if in_is => rph_depth = rph_depth.saturating_sub(1),
                    b"is" => in_is = false,
                    b"c" if in_cell => {
                        in_cell = false;
                        let value: Option<Value> = match cell_kind {
                            CellKind::Number => {
                                if has_v && !text_buf.is_empty() {
                                    let (val, need_raw) = parse_numeric_value(&text_buf, compact)?;
                                    if need_raw {
                                        raw_numbers.insert(
                                            format_coord(cell_row, cell_col),
                                            std::mem::take(&mut text_buf),
                                        );
                                        if !compact && cell_row != last_special_row {
                                            special_rows.push(cell_row);
                                            last_special_row = cell_row;
                                        }
                                    }
                                    val
                                } else {
                                    None
                                }
                            }
                            CellKind::SharedString => {
                                if has_v && !text_buf.is_empty() {
                                    let idx = text_buf.trim().parse::<usize>()?;
                                    let s = shared_strings
                                        .as_ref()
                                        .and_then(|table| table.get(idx))
                                        .ok_or("shared string index out of bounds")?;
                                    Some(Value::String(s.clone()))
                                } else {
                                    None
                                }
                            }
                            CellKind::InlineString => {
                                if saw_is {
                                    Some(Value::String(std::mem::take(&mut text_buf)))
                                } else {
                                    None
                                }
                            }
                            CellKind::FormulaString => {
                                if has_v && !text_buf.is_empty() {
                                    Some(Value::String(std::mem::take(&mut text_buf)))
                                } else {
                                    None
                                }
                            }
                            CellKind::Bool => {
                                if has_v && !text_buf.is_empty() {
                                    let trimmed = text_buf.trim();
                                    let b = match trimmed {
                                        "1" | "true" | "TRUE" => true,
                                        "0" | "false" | "FALSE" => false,
                                        other => other.parse::<i64>()? != 0,
                                    };
                                    Some(Value::Bool(b))
                                } else {
                                    None
                                }
                            }
                            CellKind::Error => {
                                if has_v && !text_buf.is_empty() {
                                    Some(json!({"error": std::mem::take(&mut text_buf)}))
                                } else {
                                    None
                                }
                            }
                            CellKind::IsoDate => {
                                if has_v && !text_buf.is_empty() {
                                    Some(json!({"iso_date": std::mem::take(&mut text_buf)}))
                                } else {
                                    None
                                }
                            }
                        };
                        if let Some(val) = value {
                            if val.is_object() {
                                if compact {
                                    object_cells.push((cell_row, cell_col));
                                } else if cell_row != last_special_row {
                                    special_rows.push(cell_row);
                                    last_special_row = cell_row;
                                }
                            }
                            let r0 = cell_row - 1;
                            let c0 = cell_col - 1;
                            min_r = min_r.min(r0);
                            max_r = max_r.max(r0);
                            min_c = min_c.min(c0);
                            max_c = max_c.max(c0);
                            sparse_cells.push((r0, c0, val));
                        } else if !compact {
                            if let Some(rt) = cell_raw_type.take() {
                                types.insert(format_coord(cell_row, cell_col), rt);
                            }
                        }
                    }
                    _ => (),
                },
                Event::Eof => break,
                _ => (),
            }
            buf.clear();
        }

        let (row_offset, col_offset, rows) = if sparse_cells.is_empty() {
            (0_u32, 0_u32, Vec::new())
        } else {
            let nrows = (max_r - min_r + 1) as usize;
            let ncols = (max_c - min_c + 1) as usize;
            if nrows.checked_mul(ncols).is_none_or(|n| n > 50_000_000) {
                return Err("worksheet grid too large for dense materialization".into());
            }
            let mut grid: Vec<Vec<Value>> = (0..nrows)
                .map(|_| {
                    if compact {
                        vec![Value::String(String::new()); ncols]
                    } else {
                        vec![Value::Null; ncols]
                    }
                })
                .collect();
            for (r0, c0, val) in sparse_cells {
                grid[(r0 - min_r) as usize][(c0 - min_c) as usize] = val;
            }
            (min_r, min_c, grid)
        };

        let (style_row_offset, style_col_offset, style_grid) = if compact {
            (0_u32, 0_u32, None)
        } else if sparse_styles.is_empty() {
            (0_u32, 0_u32, Some(Vec::new()))
        } else {
            let snrows = (s_max_r - s_min_r + 1) as usize;
            let sncols = (s_max_c - s_min_c + 1) as usize;
            if snrows.checked_mul(sncols).is_some_and(|n| n <= 50_000_000) {
                let mut sgrid = vec![vec![-1_i32; sncols]; snrows];
                for (r0, c0, st) in sparse_styles {
                    sgrid[(r0 - s_min_r) as usize][(c0 - s_min_c) as usize] = st;
                }
                (s_min_r, s_min_c, Some(sgrid))
            } else {
                for (r0, c0, st) in sparse_styles {
                    styles.insert(format_coord(r0 + 1, c0 + 1), st as usize);
                }
                (0_u32, 0_u32, None)
            }
        };

        let mut sheet = json!({
            "name": name,
            "row_offset": row_offset,
            "col_offset": col_offset,
            "styles": styles,
            "types": types,
            "merges": merges,
            "raw_numbers": raw_numbers,
            "prepared_frame": compact,
            "object_cells": object_cells,
            "max_row": if declared_row == 0 { actual_row } else { declared_row },
            "max_column": if declared_col == 0 { actual_col } else { declared_col },
            "actual_max_row": actual_row,
            "actual_max_column": actual_col,
        });
        if let Some(sgrid) = style_grid {
            sheet["style_row_offset"] = json!(style_row_offset);
            sheet["style_col_offset"] = json!(style_col_offset);
            sheet["max_style"] = json!(max_style);
            sheet["special_rows"] = json!(special_rows);
            sheet["style_grid"] = Value::Array(
                sgrid
                    .into_iter()
                    .map(|row| Value::Array(row.into_iter().map(Value::from).collect()))
                    .collect(),
            );
        }
        sheet["rows"] = Value::Array(rows.into_iter().map(Value::Array).collect());
        sheets.push(sheet);
    }

    let mut result = json!({
        "protocol": 1,
        "epoch1904": epoch1904,
        "format_ids": format_ids,
        "custom_formats": custom_formats,
        "potential_dates": potential_dates,
    });
    result["sheets"] = Value::Array(sheets);
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn numeric_parsing_preserves_int_vs_float_and_large_ints() {
        assert_eq!(
            parse_numeric_value("42", false).unwrap(),
            (Some(json!(42)), false)
        );
        assert_eq!(
            parse_numeric_value("9007199254740993", false).unwrap(),
            (Some(json!(9007199254740993_i64)), false)
        );
        let (v, raw) = parse_numeric_value("1.0", false).unwrap();
        assert!(!raw);
        assert!(v.unwrap().is_f64());
        let (v_compact, raw_compact) = parse_numeric_value("1.0", true).unwrap();
        assert!(!raw_compact);
        assert_eq!(v_compact.unwrap().as_i64(), Some(1));
        assert_eq!(
            parse_numeric_value("NaN", false).unwrap(),
            (None, true)
        );
    }

    #[test]
    fn format_coord_roundtrips_with_coordinate() {
        for (r, c, expected) in [
            (1, 1, "A1"),
            (10, 26, "Z10"),
            (2, 27, "AA2"),
            (500, 703, "AAA500"),
        ] {
            let text = format_coord(r, c);
            assert_eq!(text, expected);
            assert_eq!(coordinate(&text).unwrap(), (r, c));
        }
    }
}
