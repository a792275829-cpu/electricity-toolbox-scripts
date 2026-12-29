//! Single-pass sparse XML patcher for 现货价格更新 (date extension + 24-hour price write).
use crate::cells::coordinate;
use crate::frame::column as col_letter;
use quick_xml::{events::Event, Reader, XmlVersion};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, HashMap},
    fmt::Write as FmtWrite,
    fs::File,
    io::{BufWriter, Read, Write},
};
use zip::{write::SimpleFileOptions, CompressionMethod, ZipArchive, ZipWriter};

type Error = Box<dyn std::error::Error>;

#[derive(Deserialize)]
struct SheetPatch {
    #[serde(default)]
    date_extensions: Vec<(u32, f64)>,
    #[serde(default)]
    row_values: Vec<(u32, Vec<f64>)>,
}

#[derive(Deserialize)]
struct SpotPatchPayload {
    output_path: String,
    sheets: BTreeMap<String, SheetPatch>,
}

/// Format f64 identically to Python `format(float(v), ".15g")`.
pub(crate) fn format_15g(value: f64) -> String {
    if value == 0.0 {
        return if value.is_sign_negative() {
            "-0".to_string()
        } else {
            "0".to_string()
        };
    }
    let abs = value.abs();
    if abs < 1e14 && value.fract() == 0.0 {
        let mut s = String::with_capacity(24);
        if value.is_sign_negative() {
            s.push('-');
        }
        let _ = write!(s, "{}", abs as u64);
        return s;
    }
    let mut scratch = String::with_capacity(32);
    let _ = write!(scratch, "{:.14e}", abs);
    let (mantissa, exponent) = scratch.split_once('e').unwrap();
    let exp: i32 = exponent.parse().unwrap();
    let mantissa = mantissa.trim_end_matches('0').trim_end_matches('.');
    let mut out = String::with_capacity(32);
    if value.is_sign_negative() {
        out.push('-');
    }
    if !(-4..15).contains(&exp) {
        out.push_str(mantissa);
        out.push('e');
        out.push(if exp < 0 { '-' } else { '+' });
        let abs_exp = exp.unsigned_abs();
        if abs_exp < 10 {
            out.push('0');
        }
        let _ = write!(out, "{abs_exp}");
        return out;
    }
    let digits: String = mantissa.chars().filter(|&c| c != '.').collect();
    if exp < 0 {
        out.push_str("0.");
        for _ in 0..((-exp - 1) as usize) {
            out.push('0');
        }
        out.push_str(&digits);
        return out;
    }
    let point = (exp as usize) + 1;
    if point >= digits.len() {
        out.push_str(&digits);
        for _ in 0..(point - digits.len()) {
            out.push('0');
        }
        return out;
    }
    out.push_str(&digits[..point]);
    out.push('.');
    out.push_str(&digits[point..]);
    out
}

fn read_zip_string(zip: &mut ZipArchive<File>, path: &str) -> Result<String, Error> {
    let mut text = String::new();
    zip.by_name(path)?.read_to_string(&mut text)?;
    Ok(text)
}

fn resolve_sheet_paths(zip: &mut ZipArchive<File>) -> Result<HashMap<String, String>, Error> {
    let wb_xml = read_zip_string(zip, "xl/workbook.xml")?;
    let rels_xml = read_zip_string(zip, "xl/_rels/workbook.xml.rels")?;

    let mut rels = HashMap::new();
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

    let mut result = HashMap::new();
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
                    if let Some(target) = rels.get(&r) {
                        let clean = target.trim_start_matches('/');
                        let path = if clean.starts_with("xl/") {
                            clean.to_string()
                        } else {
                            format!("xl/{clean}")
                        };
                        result.insert(n, path);
                    }
                }
            }
            Event::Eof => break,
            _ => (),
        }
    }
    Ok(result)
}

/// Extract attribute value from an XML start tag slice (e.g. `<c r="A1" s="5">`).
pub(crate) fn attr_value<'a>(tag: &'a str, name: &str) -> Option<&'a str> {
    let bytes = tag.as_bytes();
    let nbytes = name.as_bytes();
    let mut i = 0;
    while i + nbytes.len() + 2 < bytes.len() {
        let prev_ws = i == 0 || bytes[i - 1].is_ascii_whitespace();
        if prev_ws
            && &bytes[i..i + nbytes.len()] == nbytes
            && bytes[i + nbytes.len()] == b'='
            && (bytes[i + nbytes.len() + 1] == b'"' || bytes[i + nbytes.len() + 1] == b'\'')
        {
            let quote = bytes[i + nbytes.len() + 1];
            let start = i + nbytes.len() + 2;
            if let Some(rel_end) = bytes[start..].iter().position(|&b| b == quote) {
                return Some(&tag[start..start + rel_end]);
            }
        }
        i += 1;
    }
    None
}

/// Find `<sheetData...>` inner byte range `(content_start, content_end)` or empty `<sheetData/>`.
pub(crate) fn find_sheet_data_span(xml: &str) -> Result<(usize, usize, bool), Error> {
    let start_tag = xml
        .find("<sheetData")
        .ok_or("工作表 XML 缺少 sheetData。")?;
    let tag_end = xml[start_tag..]
        .find('>')
        .ok_or("工作表 XML 缺少 sheetData 结束标记。")?
        + start_tag;
    if xml.as_bytes()[tag_end - 1] == b'/' {
        return Ok((start_tag, tag_end + 1, true));
    }
    let close_pos = xml[tag_end + 1..]
        .find("</sheetData>")
        .ok_or("工作表 XML 缺少 sheetData 结束标记。")?
        + tag_end
        + 1;
    Ok((tag_end + 1, close_pos, false))
}

/// Iterate `<row ...>...</row>` or `<row .../>` elements inside `sheetData` content.
pub(crate) fn parse_rows(sheet_data: &str) -> Result<Vec<(u32, String)>, Error> {
    let mut rows = Vec::new();
    let bytes = sheet_data.as_bytes();
    let mut pos = 0;
    while pos < bytes.len() {
        let Some(rel) = sheet_data[pos..].find("<row") else {
            break;
        };
        let row_start = pos + rel;
        let after = row_start + 4;
        if after < bytes.len()
            && !bytes[after].is_ascii_whitespace()
            && bytes[after] != b'>'
            && bytes[after] != b'/'
        {
            pos = after;
            continue;
        }
        let open_end = sheet_data[row_start..]
            .find('>')
            .ok_or("工作表 XML row 标签未闭合。")?
            + row_start;
        let open_tag = &sheet_data[row_start..=open_end];
        let row_end = if bytes[open_end - 1] == b'/' {
            open_end + 1
        } else {
            let close_rel = sheet_data[open_end + 1..]
                .find("</row>")
                .ok_or("工作表 XML row 缺少结束标记。")?;
            open_end + 1 + close_rel + 6
        };
        let r_str = attr_value(open_tag, "r").ok_or("工作表 XML row 缺少 r 属性。")?;
        let r_num: u32 = r_str.parse()?;
        rows.push((r_num, sheet_data[row_start..row_end].to_string()));
        pos = row_end;
    }
    Ok(rows)
}

/// Scan `<c ...>...</c>` or `<c .../>` inside a single row XML, returning `(start, end, ref_str, style_opt)`.
pub(crate) fn scan_row_cells(row_xml: &str) -> Vec<(usize, usize, String, Option<String>)> {
    let mut cells = Vec::new();
    let bytes = row_xml.as_bytes();
    let mut pos = 0;
    while pos < bytes.len() {
        let Some(rel) = row_xml[pos..].find("<c") else {
            break;
        };
        let c_start = pos + rel;
        let after = c_start + 2;
        if after < bytes.len()
            && !bytes[after].is_ascii_whitespace()
            && bytes[after] != b'>'
            && bytes[after] != b'/'
        {
            pos = after;
            continue;
        }
        let Some(open_rel) = row_xml[c_start..].find('>') else {
            break;
        };
        let open_end = c_start + open_rel;
        let open_tag = &row_xml[c_start..=open_end];
        let c_end = if bytes[open_end - 1] == b'/' {
            open_end + 1
        } else {
            let Some(close_rel) = row_xml[open_end + 1..].find("</c>") else {
                break;
            };
            open_end + 1 + close_rel + 4
        };
        if let Some(r) = attr_value(open_tag, "r") {
            let s = attr_value(open_tag, "s").map(|v| v.to_string());
            cells.push((c_start, c_end, r.to_string(), s));
        }
        pos = c_end;
    }
    cells
}

fn col_from_cell_ref(cell_ref: &str) -> Option<u32> {
    let mut col = 0_u32;
    for b in cell_ref.bytes() {
        if b.is_ascii_uppercase() {
            col = col * 26 + (b - b'A' + 1) as u32;
        } else if b.is_ascii_digit() {
            break;
        } else {
            return None;
        }
    }
    (col > 0).then_some(col)
}

fn numeric_cell_xml(cell_ref: &str, value: f64, style: Option<&str>) -> String {
    let formatted = format_15g(value);
    match style {
        Some(s) => format!("<c r=\"{cell_ref}\" s=\"{s}\"><v>{formatted}</v></c>"),
        None => format!("<c r=\"{cell_ref}\"><v>{formatted}</v></c>"),
    }
}

fn nearest_prior_style(
    col_styles: &[BTreeMap<u32, String>; 26],
    col: usize,
    row_number: u32,
) -> Option<String> {
    if col == 0 || col > 25 {
        return None;
    }
    col_styles[col]
        .range(..row_number)
        .next_back()
        .map(|(_, s)| s.clone())
}

fn check_merge_conflicts(xml: &str, dates: &[(u32, f64)]) -> Result<(), Error> {
    if dates.is_empty() {
        return Ok(());
    }
    let mut pos = 0;
    while let Some(rel) = xml[pos..].find("<mergeCell") {
        let start = pos + rel;
        let after = start + 10;
        if after < xml.len() && !xml.as_bytes()[after].is_ascii_whitespace() {
            pos = after;
            continue;
        }
        let Some(end_rel) = xml[start..].find('>') else {
            break;
        };
        let tag = &xml[start..=start + end_rel];
        if let Some(ref_str) = attr_value(tag, "ref") {
            let (first, last) = ref_str.split_once(':').unwrap_or((ref_str, ref_str));
            let (min_row, min_col) = coordinate(first)?;
            let (max_row, _) = coordinate(last)?;
            if min_col <= 25 && dates.iter().any(|&(r, _)| r >= min_row && r <= max_row) {
                return Err(format!("接续日期区域包含合并单元格 {ref_str}，停止写入。").into());
            }
        }
        pos = start + end_rel + 1;
    }
    Ok(())
}

fn update_dimension(xml: &str, min_max_col: u32, min_max_row: u32) -> Result<String, Error> {
    let Some(pos) = xml.find("<dimension") else {
        return Ok(xml.to_string());
    };
    let Some(end_rel) = xml[pos..].find('>') else {
        return Ok(xml.to_string());
    };
    let tag = &xml[pos..=pos + end_rel];
    let Some(ref_str) = attr_value(tag, "ref") else {
        return Ok(xml.to_string());
    };
    let (first, last) = ref_str.split_once(':').unwrap_or((ref_str, ref_str));
    let (min_row, min_col) = coordinate(first)?;
    let (max_row, max_col) = coordinate(last)?;
    let new_max_col = max_col.max(min_max_col);
    let new_max_row = max_row.max(min_max_row);
    let new_ref = format!(
        "{}{}:{}{}",
        col_letter(min_col as usize),
        min_row,
        col_letter(new_max_col as usize),
        new_max_row
    );
    let needle = format!("ref=\"{ref_str}\"");
    let Some(rpos) = tag.find(&needle) else {
        return Ok(xml.to_string());
    };
    let abs_start = pos + rpos + 5;
    let abs_end = abs_start + ref_str.len();
    let mut out = String::with_capacity(xml.len() + 16);
    out.push_str(&xml[..abs_start]);
    out.push_str(&new_ref);
    out.push_str(&xml[abs_end..]);
    Ok(out)
}

fn replace_row_r_attr(open_tag: &str, new_row: u32) -> String {
    let bytes = open_tag.as_bytes();
    let mut i = 0;
    while i + 4 < bytes.len() {
        let prev_ws = i == 0 || bytes[i - 1].is_ascii_whitespace();
        if prev_ws && bytes[i] == b'r' && bytes[i + 1] == b'=' && bytes[i + 2] == b'"' {
            if let Some(rel_end) = bytes[i + 3..].iter().position(|&b| b == b'"') {
                let mut out = String::with_capacity(open_tag.len() + 8);
                out.push_str(&open_tag[..i + 3]);
                let _ = write!(out, "{new_row}");
                out.push_str(&open_tag[i + 3 + rel_end..]);
                return out;
            }
        }
        i += 1;
    }
    open_tag.to_string()
}

fn ensure_spans_1_25(open_tag: &str) -> String {
    if let Some(pos) = open_tag.find("spans=\"") {
        let start = pos + 7;
        if let Some(rel_end) = open_tag[start..].find('"') {
            let mut out = String::with_capacity(open_tag.len() + 8);
            out.push_str(&open_tag[..start]);
            out.push_str("1:25");
            out.push_str(&open_tag[start + rel_end..]);
            return out;
        }
    }
    let mut out = String::with_capacity(open_tag.len() + 16);
    out.push_str(&open_tag[..open_tag.len() - 1]);
    out.push_str(" spans=\"1:25\">");
    out
}

fn patch_worksheet(xml_bytes: &[u8], spec: &SheetPatch) -> Result<Vec<u8>, Error> {
    let xml = std::str::from_utf8(xml_bytes)?;
    let mut sorted_dates = spec.date_extensions.clone();
    sorted_dates.sort_by_key(|&(r, _)| r);
    let mut sorted_values = spec.row_values.clone();
    sorted_values.sort_by_key(|(r, _)| *r);

    check_merge_conflicts(xml, &sorted_dates)?;

    let (sd_start, sd_end, is_empty_sd) = find_sheet_data_span(xml)?;
    let raw_rows = if is_empty_sd {
        Vec::new()
    } else {
        parse_rows(&xml[sd_start..sd_end])?
    };

    let mut row_map: BTreeMap<u32, String> = BTreeMap::new();
    let mut col_styles: [BTreeMap<u32, String>; 26] = std::array::from_fn(|_| BTreeMap::new());

    for (r_num, row_xml) in raw_rows {
        for (_, _, cell_ref, style_opt) in scan_row_cells(&row_xml) {
            if let Some(style) = style_opt {
                if let Some(col) = col_from_cell_ref(&cell_ref) {
                    if (1..=25).contains(&col) {
                        col_styles[col as usize].insert(r_num, style);
                    }
                }
            }
        }
        row_map.insert(r_num, row_xml);
    }

    // 1. Extend sheet dates (exact parity with extend_sheet_dates)
    if !sorted_dates.is_empty() {
        let first_row = sorted_dates[0].0;
        let template_row_num = first_row
            .checked_sub(1)
            .ok_or("无效的接续起始行。")?;
        let template_xml = row_map
            .get(&template_row_num)
            .ok_or_else(|| format!("工作表 XML 未找到接续模板第 {template_row_num} 行。"))?;
        let open_end = template_xml
            .find('>')
            .ok_or("模板行 XML 畸形。")?;
        let template_opening = format!(
            "{}>",
            template_xml[..open_end].trim_end_matches('/')
        );

        for &(row, serial) in &sorted_dates {
            let mut row_xml = match row_map.get(&row) {
                Some(existing) => {
                    if existing.ends_with("/>") {
                        format!("{}></row>", &existing[..existing.len() - 2])
                    } else {
                        existing.clone()
                    }
                }
                None => format!("{}</row>", replace_row_r_attr(&template_opening, row)),
            };

            let cell_ref_a = format!("A{row}");
            let cells = scan_row_cells(&row_xml);
            let existing_a = cells.iter().find(|(_, _, r, _)| r == &cell_ref_a).cloned();
            let style_a = existing_a
                .as_ref()
                .and_then(|(_, _, _, s)| s.clone())
                .or_else(|| nearest_prior_style(&col_styles, 1, row));
            let replacement_a = numeric_cell_xml(&cell_ref_a, serial, style_a.as_deref());
            if let Some(s) = &style_a {
                col_styles[1].insert(row, s.clone());
            }
            if let Some((start, end, _, _)) = existing_a {
                row_xml.replace_range(start..end, &replacement_a);
            } else {
                let end_opening = row_xml.find('>').unwrap() + 1;
                row_xml.insert_str(end_opening, &replacement_a);
            }

            // Fill styled blanks for B..Y if not already present
            let existing_refs: std::collections::HashSet<String> = scan_row_cells(&row_xml)
                .into_iter()
                .map(|(_, _, r, _)| r)
                .collect();
            let mut additions = String::new();
            for col in 2..=25_usize {
                let c_name = (b'A' + (col - 1) as u8) as char;
                let reference = format!("{c_name}{row}");
                if !existing_refs.contains(&reference) {
                    if let Some(style) = nearest_prior_style(&col_styles, col, row) {
                        let _ = write!(additions, "<c r=\"{reference}\" s=\"{style}\"/>");
                        col_styles[col].insert(row, style);
                    }
                }
            }
            if !additions.is_empty() {
                if let Some(close_pos) = row_xml.rfind("</row>") {
                    row_xml.insert_str(close_pos, &additions);
                }
            }
            row_map.insert(row, row_xml);
        }
    }

    // 2. Patch 24-hour price values (exact parity with patch_sheet_xml)
    for (row_number, values) in &sorted_values {
        let row_xml = row_map
            .get(row_number)
            .ok_or_else(|| format!("工作表 XML 未找到第 {row_number} 行。"))?
            .clone();
        let expanded = if row_xml.ends_with("/>") {
            format!("{}></row>", &row_xml[..row_xml.len() - 2])
        } else {
            row_xml
        };
        let open_end = expanded.find('>').ok_or("行 XML 畸形。")?;
        let close_start = expanded.rfind("</row>").ok_or("行 XML 缺少结束标记。")?;
        let opening = ensure_spans_1_25(&expanded[..=open_end]);
        let mut content = expanded[open_end + 1..close_start].to_string();

        for (offset, &val) in values.iter().enumerate() {
            let col = offset + 2; // B=2 .. Y=25
            let c_name = (b'A' + (col - 1) as u8) as char;
            let cell_ref = format!("{c_name}{row_number}");
            let cells = scan_row_cells(&content);
            if let Some((start, end, _, style_opt)) =
                cells.into_iter().find(|(_, _, r, _)| r == &cell_ref)
            {
                let replacement = numeric_cell_xml(&cell_ref, val, style_opt.as_deref());
                content.replace_range(start..end, &replacement);
            } else {
                let style_opt = nearest_prior_style(&col_styles, col, *row_number);
                if let Some(s) = &style_opt {
                    col_styles[col].insert(*row_number, s.clone());
                }
                content.push_str(&numeric_cell_xml(&cell_ref, val, style_opt.as_deref()));
            }
        }

        let mut rebuilt = String::with_capacity(opening.len() + content.len() + 6);
        rebuilt.push_str(&opening);
        rebuilt.push_str(&content);
        rebuilt.push_str("</row>");
        row_map.insert(*row_number, rebuilt);
    }

    // Reassemble XML
    let mut new_xml = String::with_capacity(xml.len() + 4096);
    if is_empty_sd {
        new_xml.push_str(&xml[..sd_start]);
        new_xml.push_str("<sheetData>");
        for row_xml in row_map.values() {
            new_xml.push_str(row_xml);
        }
        new_xml.push_str("</sheetData>");
        new_xml.push_str(&xml[sd_end..]);
    } else {
        new_xml.push_str(&xml[..sd_start]);
        for row_xml in row_map.values() {
            new_xml.push_str(row_xml);
        }
        new_xml.push_str(&xml[sd_end..]);
    }

    if let Some(&(max_ext_row, _)) = sorted_dates.last() {
        new_xml = update_dimension(&new_xml, 25, max_ext_row)?;
    }

    Ok(new_xml.into_bytes())
}

pub fn patch(path: &str, payload: Value) -> Result<Value, Error> {
    let req: SpotPatchPayload = serde_json::from_value(payload)?;
    let mut archive = ZipArchive::new(File::open(path)?)?;
    let sheet_paths = resolve_sheet_paths(&mut archive)?;

    let mut part_specs: HashMap<String, &SheetPatch> = HashMap::new();
    for (sheet_name, spec) in &req.sheets {
        let part = sheet_paths
            .get(sheet_name)
            .ok_or_else(|| format!("XLSX 包内未找到工作表：{sheet_name}"))?;
        part_specs.insert(part.clone(), spec);
    }

    let out_file = File::create(&req.output_path)?;
    let mut writer = ZipWriter::new(BufWriter::with_capacity(256 * 1024, out_file));
    let mut changed_parts: Vec<String> = Vec::new();

    for i in 0..archive.len() {
        let name = {
            let entry = archive.by_index_raw(i)?;
            entry.name().to_string()
        };
        if let Some(spec) = part_specs.get(&name) {
            let mut raw = Vec::new();
            archive.by_index(i)?.read_to_end(&mut raw)?;
            let patched = patch_worksheet(&raw, spec)?;
            let options = SimpleFileOptions::default()
                .compression_method(CompressionMethod::Deflated);
            writer.start_file(&name, options)?;
            writer.write_all(&patched)?;
            changed_parts.push(name);
        } else {
            let entry = archive.by_index_raw(i)?;
            writer.raw_copy_file(entry)?;
        }
    }
    writer.finish()?.flush()?;
    Ok(json!({"protocol": 1, "written": true, "changed_parts": changed_parts}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn format_15g_matches_python() {
        for (v, expected) in [
            (0.0, "0"),
            (-0.0, "-0"),
            (1.0, "1"),
            (46285.0, "46285"),
            (312.45, "312.45"),
            (0.0001, "0.0001"),
            (0.00001, "1e-05"),
            (-123.456789012345, "-123.456789012345"),
            (1e15, "1e+15"),
            (1e14, "100000000000000"),
        ] {
            assert_eq!(format_15g(v), expected, "value={v}");
        }
    }
}
