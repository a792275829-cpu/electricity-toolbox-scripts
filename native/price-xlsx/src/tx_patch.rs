//! Single-pass sparse XML patcher for 交易系统信息更新 (10-row group append/update).
use crate::cells::coordinate;
use crate::frame::column as col_letter;
use crate::spot_patch::{attr_value, find_sheet_data_span, format_15g, parse_rows, scan_row_cells};
use quick_xml::{events::Event, Reader, XmlVersion};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, HashMap, HashSet},
    fmt::Write as FmtWrite,
    fs::File,
    io::{BufWriter, Read, Write},
};
use zip::{write::SimpleFileOptions, CompressionMethod, ZipArchive, ZipWriter};

type Error = Box<dyn std::error::Error>;

#[derive(Deserialize)]
struct RowValues {
    #[serde(default)]
    date_values: Vec<(String, f64)>,
    #[serde(default)]
    numeric_values: Vec<(String, f64)>,
}

#[derive(Deserialize)]
struct GroupSpec {
    target_start: u32,
    rows: Vec<RowValues>,
}

#[derive(Deserialize)]
struct TxPatchPayload {
    output_path: String,
    sheet_name: String,
    template_start: u32,
    groups: Vec<GroupSpec>,
    #[serde(default)]
    preserved_cells: HashSet<String>,
}

fn read_zip_string(zip: &mut ZipArchive<File>, path: &str) -> Result<String, Error> {
    let mut text = String::new();
    zip.by_name(path)?.read_to_string(&mut text)?;
    Ok(text)
}

fn resolve_sheet_path(zip: &mut ZipArchive<File>, sheet_name: &str) -> Result<String, Error> {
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
                if name.as_deref() == Some(sheet_name) {
                    if let Some(r) = rid {
                        if let Some(target) = rels.get(&r) {
                            let clean = target.trim_start_matches('/');
                            return Ok(if clean.starts_with("xl/") {
                                clean.to_string()
                            } else {
                                format!("xl/{clean}")
                            });
                        }
                    }
                }
            }
            Event::Eof => break,
            _ => (),
        }
    }
    Err(format!("XLSX 包内未找到工作表：{sheet_name}").into())
}

fn col_index(col_str: &str) -> u32 {
    let mut n = 0_u32;
    for b in col_str.bytes() {
        if b.is_ascii_uppercase() {
            n = n * 26 + (b - b'A' + 1) as u32;
        }
    }
    n
}

fn col_str_of(cell_ref: &str) -> &str {
    let end = cell_ref
        .bytes()
        .position(|b| !b.is_ascii_uppercase())
        .unwrap_or(cell_ref.len());
    &cell_ref[..end]
}

/// Shift relative A1 row references in an Excel formula by `row_shift` (same column).
/// Returns `None` if the formula uses unsupported constructs so caller can fall back to Python.
fn translate_formula_rows(formula: &str, row_shift: i64) -> Option<String> {
    let bytes = formula.as_bytes();
    let mut out = String::with_capacity(formula.len() + 16);
    let mut i = 0;
    while i < bytes.len() {
        let b = bytes[i];
        // Preserve string literals "..."
        if b == b'"' {
            out.push('"');
            i += 1;
            while i < bytes.len() {
                let c = bytes[i];
                out.push(c as char);
                i += 1;
                if c == b'"' {
                    if i < bytes.len() && bytes[i] == b'"' {
                        out.push('"');
                        i += 1;
                    } else {
                        break;
                    }
                }
            }
            continue;
        }
        // Preserve quoted sheet names '...'
        if b == b'\'' {
            out.push('\'');
            i += 1;
            while i < bytes.len() {
                let c = bytes[i];
                out.push(c as char);
                i += 1;
                if c == b'\'' {
                    if i < bytes.len() && bytes[i] == b'\'' {
                        out.push('\'');
                        i += 1;
                    } else {
                        break;
                    }
                }
            }
            continue;
        }
        // Bail on structured table refs or array formulas
        if b == b'[' || b == b'{' {
            return None;
        }
        // Try matching A1 cell reference: [$]?[A-Z]{1,3}[$]?[1-9][0-9]*
        let prev_ok = i == 0
            || !(bytes[i - 1].is_ascii_alphanumeric()
                || bytes[i - 1] == b'_'
                || bytes[i - 1] == b'.');
        if prev_ok && (b == b'$' || b.is_ascii_uppercase()) {
            let mut j = i;
            let col_abs = if j < bytes.len() && bytes[j] == b'$' {
                j += 1;
                true
            } else {
                false
            };
            let col_start = j;
            while j < bytes.len() && bytes[j].is_ascii_uppercase() && j - col_start < 4 {
                j += 1;
            }
            let col_len = j - col_start;
            if (1..=3).contains(&col_len) {
                let row_abs = if j < bytes.len() && bytes[j] == b'$' {
                    j += 1;
                    true
                } else {
                    false
                };
                let row_start = j;
                if j < bytes.len() && (b'1'..=b'9').contains(&bytes[j]) {
                    while j < bytes.len() && bytes[j].is_ascii_digit() {
                        j += 1;
                    }
                    let next_ok = j == bytes.len()
                        || !(bytes[j].is_ascii_alphanumeric()
                            || bytes[j] == b'_'
                            || bytes[j] == b'('
                            || bytes[j] == b'!');
                    if next_ok {
                        let col_slice = &formula[col_start..col_start + col_len];
                        let col_n = col_index(col_slice);
                        let row_n: i64 = formula[row_start..j].parse().ok()?;
                        if col_n >= 1 && col_n <= 16_384 && (1..=1_048_576).contains(&row_n) {
                            if col_abs {
                                out.push('$');
                            }
                            out.push_str(col_slice);
                            if row_abs {
                                out.push('$');
                                let _ = write!(out, "{row_n}");
                            } else {
                                let shifted = row_n + row_shift;
                                if !(1..=1_048_576).contains(&shifted) {
                                    return None;
                                }
                                let _ = write!(out, "{shifted}");
                            }
                            i = j;
                            continue;
                        }
                    }
                }
            }
        }
        let ch = formula[i..].chars().next()?;
        out.push(ch);
        i += ch.len_utf8();
    }
    Some(out)
}

fn unescape_basic_xml(text: &str) -> Option<String> {
    if !text.contains('&') {
        return Some(text.to_string());
    }
    let mut out = String::with_capacity(text.len());
    let mut rest = text;
    while let Some(pos) = rest.find('&') {
        out.push_str(&rest[..pos]);
        rest = &rest[pos + 1..];
        let semi = rest.find(';')?;
        let ent = &rest[..semi];
        match ent {
            "amp" => out.push('&'),
            "lt" => out.push('<'),
            "gt" => out.push('>'),
            "quot" => out.push('"'),
            "apos" => out.push('\''),
            _ => return None,
        }
        rest = &rest[semi + 1..];
    }
    out.push_str(rest);
    Some(out)
}

fn escape_xml_text(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for c in text.chars() {
        match c {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            _ => out.push(c),
        }
    }
    out
}

fn remove_attr(tag: &str, attr_name: &str) -> String {
    let bytes = tag.as_bytes();
    let nbytes = attr_name.as_bytes();
    let mut i = 0;
    while i + nbytes.len() + 2 < bytes.len() {
        if bytes[i].is_ascii_whitespace() {
            let ws_start = i;
            let mut j = i;
            while j < bytes.len() && bytes[j].is_ascii_whitespace() {
                j += 1;
            }
            if j + nbytes.len() + 2 <= bytes.len()
                && &bytes[j..j + nbytes.len()] == nbytes
                && bytes[j + nbytes.len()] == b'='
                && (bytes[j + nbytes.len() + 1] == b'"' || bytes[j + nbytes.len() + 1] == b'\'')
            {
                let quote = bytes[j + nbytes.len() + 1];
                let val_start = j + nbytes.len() + 2;
                if let Some(rel_end) = bytes[val_start..].iter().position(|&b| b == quote) {
                    let end = val_start + rel_end + 1;
                    let mut out = String::with_capacity(tag.len());
                    out.push_str(&tag[..ws_start]);
                    out.push_str(&tag[end..]);
                    return out;
                }
            }
        }
        i += 1;
    }
    tag.to_string()
}

fn remove_tag_element(body: &str, tag_name: &str) -> String {
    let open_prefix = format!("<{tag_name}");
    let close_tag = format!("</{tag_name}>");
    let mut pos = 0;
    while let Some(rel) = body[pos..].find(&open_prefix) {
        let start = pos + rel;
        let after = start + open_prefix.len();
        if after < body.len()
            && !body.as_bytes()[after].is_ascii_whitespace()
            && body.as_bytes()[after] != b'>'
            && body.as_bytes()[after] != b'/'
        {
            pos = after;
            continue;
        }
        let Some(gt_rel) = body[start..].find('>') else {
            break;
        };
        let gt = start + gt_rel;
        let end = if body.as_bytes()[gt - 1] == b'/' {
            gt + 1
        } else if let Some(c_rel) = body[gt + 1..].find(&close_tag) {
            gt + 1 + c_rel + close_tag.len()
        } else {
            break;
        };
        let mut out = String::with_capacity(body.len());
        out.push_str(&body[..start]);
        out.push_str(&body[end..]);
        return out;
    }
    body.to_string()
}

fn cell_is_occupied(cell_xml: &str) -> bool {
    if cell_xml.contains("<f") && (cell_xml.contains("<f>") || cell_xml.contains("<f ") || cell_xml.contains("<f/")) {
        return true;
    }
    if cell_xml.contains("<is") && (cell_xml.contains("<is>") || cell_xml.contains("<is ")) {
        return true;
    }
    if let Some(v_pos) = cell_xml.find("<v") {
        let after = v_pos + 2;
        if after < cell_xml.len()
            && (cell_xml.as_bytes()[after] == b'>' || cell_xml.as_bytes()[after].is_ascii_whitespace())
        {
            if let Some(gt_rel) = cell_xml[v_pos..].find('>') {
                let gt = v_pos + gt_rel;
                if cell_xml.as_bytes()[gt - 1] != b'/' {
                    if let Some(close_rel) = cell_xml[gt + 1..].find("</v>") {
                        if close_rel > 0 {
                            return true;
                        }
                    }
                }
            }
        }
    }
    false
}

fn renumber_row(
    template_xml: &str,
    source_row: u32,
    target_row: u32,
    appended_formulas: &mut BTreeMap<String, String>,
) -> Result<Option<String>, Error> {
    let open_end = template_xml.find('>').ok_or("模板行 XML 畸形。")?;
    let row_open = &template_xml[..=open_end];
    let r_old = format!("r=\"{source_row}\"");
    let r_new = format!("r=\"{target_row}\"");
    let new_row_open = row_open.replacen(&r_old, &r_new, 1);

    let cells = scan_row_cells(template_xml);
    let mut out = String::with_capacity(template_xml.len() + 64);
    out.push_str(&new_row_open);
    let mut cursor = open_end + 1;
    let row_shift = target_row as i64 - source_row as i64;
    let source_suffix = source_row.to_string();

    for (c_start, c_end, cell_ref, _) in cells {
        if c_start < cursor {
            continue;
        }
        out.push_str(&template_xml[cursor..c_start]);
        let cell_xml = &template_xml[c_start..c_end];
        let col_part = col_str_of(&cell_ref);
        let row_part = &cell_ref[col_part.len()..];
        if row_part == source_suffix {
            let source_coord = &cell_ref;
            let target_coord = format!("{col_part}{target_row}");
            let c_gt = cell_xml.find('>').ok_or("单元格 XML 畸形。")?;
            let mut c_open = cell_xml[..c_gt].to_string();
            let mut c_body = cell_xml[c_gt + 1..].to_string();

            // Check for <f ...>
            if let Some(f_pos) = c_body.find("<f") {
                let after = f_pos + 2;
                if after < c_body.len()
                    && (c_body.as_bytes()[after] == b'>'
                        || c_body.as_bytes()[after].is_ascii_whitespace()
                        || c_body.as_bytes()[after] == b'/')
                {
                    let f_gt = c_body[f_pos..].find('>').ok_or("公式标签畸形。")? + f_pos;
                    let f_open = &c_body[f_pos..=f_gt];
                    if c_body.as_bytes()[f_gt - 1] == b'/' {
                        return Err(format!("模板 {source_coord} 含共享或特殊公式，停止接续。").into());
                    }
                    if let Some(t_val) = attr_value(f_open, "t") {
                        if t_val != "normal" {
                            return Err(format!("模板 {source_coord} 含共享或特殊公式，停止接续。").into());
                        }
                    }
                    let f_close = c_body[f_gt + 1..]
                        .find("</f>")
                        .ok_or("公式缺少结束标记。")?
                        + f_gt
                        + 1;
                    let raw_formula = &c_body[f_gt + 1..f_close];
                    if raw_formula.is_empty() {
                        return Err(format!("模板 {source_coord} 含共享或特殊公式，停止接续。").into());
                    }
                    let Some(unescaped) = unescape_basic_xml(raw_formula) else {
                        return Ok(None); // fallback to Python
                    };
                    let Some(translated) = translate_formula_rows(&unescaped, row_shift) else {
                        return Ok(None); // fallback to Python
                    };
                    let f_open_no_gt = &c_body[f_pos..f_gt];
                    let replacement_f =
                        format!("{f_open_no_gt}>{}</f>", escape_xml_text(&translated));
                    let mut new_body = String::with_capacity(c_body.len() + 16);
                    new_body.push_str(&c_body[..f_pos]);
                    new_body.push_str(&replacement_f);
                    new_body.push_str(&c_body[f_close + 4..]);
                    c_body = remove_tag_element(&new_body, "v");
                    c_open = remove_attr(&c_open, "t");
                    appended_formulas.insert(target_coord.clone(), format!("={translated}"));
                }
            }

            let old_r_attr = format!("r=\"{source_coord}\"");
            let new_r_attr = format!("r=\"{target_coord}\"");
            c_open = c_open.replacen(&old_r_attr, &new_r_attr, 1);
            out.push_str(&c_open);
            out.push('>');
            out.push_str(&c_body);
        } else {
            out.push_str(cell_xml);
        }
        cursor = c_end;
    }
    out.push_str(&template_xml[cursor..]);
    Ok(Some(out))
}

fn replace_or_insert_numeric(
    row_xml: &str,
    coord: &str,
    value: f64,
    template_row_xml: &str,
    source_coord: &str,
) -> String {
    let cells = scan_row_cells(row_xml);
    let formatted = format_15g(value);
    if let Some((start, end, _, style_opt)) = cells.iter().find(|(_, _, r, _)| r == coord) {
        let replacement = match style_opt {
            Some(s) => format!("<c r=\"{coord}\" s=\"{s}\"><v>{formatted}</v></c>"),
            None => format!("<c r=\"{coord}\"><v>{formatted}</v></c>"),
        };
        let mut out = String::with_capacity(row_xml.len() + 32);
        out.push_str(&row_xml[..*start]);
        out.push_str(&replacement);
        out.push_str(&row_xml[*end..]);
        return out;
    }

    // Inherit style from template row's corresponding cell and insert in column order.
    let template_style = scan_row_cells(template_row_xml)
        .into_iter()
        .find(|(_, _, r, _)| r == source_coord)
        .and_then(|(_, _, _, s)| s);
    let cell_xml = match template_style {
        Some(s) => format!("<c r=\"{coord}\" s=\"{s}\"><v>{formatted}</v></c>"),
        None => format!("<c r=\"{coord}\"><v>{formatted}</v></c>"),
    };
    let target_col = col_index(col_str_of(coord));
    let insert_pos = cells
        .iter()
        .find(|(_, _, r, _)| col_index(col_str_of(r)) > target_col)
        .map(|(start, _, _, _)| *start)
        .unwrap_or_else(|| row_xml.rfind("</row>").unwrap_or(row_xml.len()));
    let mut out = String::with_capacity(row_xml.len() + cell_xml.len());
    out.push_str(&row_xml[..insert_pos]);
    out.push_str(&cell_xml);
    out.push_str(&row_xml[insert_pos..]);
    out
}

#[derive(Clone, Copy, PartialEq, Eq)]
struct MergeArea {
    min_col: u32,
    min_row: u32,
    max_col: u32,
    max_row: u32,
}

impl MergeArea {
    fn parse(s: &str) -> Result<Self, Error> {
        let (first, last) = s.split_once(':').unwrap_or((s, s));
        let (min_row, min_col) = coordinate(first)?;
        let (max_row, max_col) = coordinate(last)?;
        Ok(Self {
            min_col,
            min_row,
            max_col,
            max_row,
        })
    }

    fn shifted(&self, row_shift: i64) -> Result<Self, Error> {
        let min_row = u32::try_from(self.min_row as i64 + row_shift)?;
        let max_row = u32::try_from(self.max_row as i64 + row_shift)?;
        Ok(Self {
            min_col: self.min_col,
            min_row,
            max_col: self.max_col,
            max_row,
        })
    }

    fn overlaps(&self, other: &Self) -> bool {
        !(self.max_col < other.min_col
            || other.max_col < self.min_col
            || self.max_row < other.min_row
            || other.max_row < self.min_row)
    }

    fn format_ref(&self) -> String {
        if self.min_col == self.max_col && self.min_row == self.max_row {
            format!("{}{}", col_letter(self.min_col as usize), self.min_row)
        } else {
            format!(
                "{}{}:{}{}",
                col_letter(self.min_col as usize),
                self.min_row,
                col_letter(self.max_col as usize),
                self.max_row
            )
        }
    }
}

fn patch_merge_cells(
    xml: &str,
    template_start: u32,
    group_height: u32,
    new_starts: &[u32],
) -> Result<String, Error> {
    if new_starts.is_empty() {
        return Ok(xml.to_string());
    }
    let Some(m_start) = xml.find("<mergeCells") else {
        return Ok(xml.to_string());
    };
    let Some(m_gt_rel) = xml[m_start..].find('>') else {
        return Ok(xml.to_string());
    };
    let m_gt = m_start + m_gt_rel;
    if xml.as_bytes()[m_gt - 1] == b'/' {
        return Ok(xml.to_string());
    }
    let Some(m_close_rel) = xml[m_gt + 1..].find("</mergeCells>") else {
        return Ok(xml.to_string());
    };
    let m_close = m_gt + 1 + m_close_rel;
    let inner = &xml[m_gt + 1..m_close];

    let mut ranges: Vec<MergeArea> = Vec::new();
    let mut pos = 0;
    while let Some(rel) = inner[pos..].find("<mergeCell") {
        let s = pos + rel;
        let Some(gt_rel) = inner[s..].find('>') else {
            break;
        };
        let tag = &inner[s..=s + gt_rel];
        if let Some(r) = attr_value(tag, "ref") {
            ranges.push(MergeArea::parse(r)?);
        }
        pos = s + gt_rel + 1;
    }

    let templates: Vec<MergeArea> = ranges
        .iter()
        .copied()
        .filter(|a| a.min_row >= template_start && a.max_row < template_start + group_height)
        .collect();

    let mut additions = String::new();
    for &start in new_starts {
        let shift = start as i64 - template_start as i64;
        for area in &templates {
            let translated = area.shifted(shift)?;
            if ranges.contains(&translated) {
                continue;
            }
            if ranges.iter().any(|other| translated.overlaps(other)) {
                return Err(format!("接续日期组与合并单元格冲突：{}", translated.format_ref()).into());
            }
            let _ = write!(additions, "<mergeCell ref=\"{}\"/>", translated.format_ref());
            ranges.push(translated);
        }
    }

    if additions.is_empty() {
        return Ok(xml.to_string());
    }
    let open_clean = remove_attr(&xml[m_start..m_gt], "count");
    let mut out = String::with_capacity(xml.len() + additions.len() + 32);
    out.push_str(&xml[..m_start]);
    let _ = write!(
        out,
        "{open_clean} count=\"{}\">{inner}{additions}</mergeCells>",
        ranges.len()
    );
    out.push_str(&xml[m_close + "</mergeCells>".len()..]);
    Ok(out)
}

fn update_dimension_max_row(xml: &str, last_row: u32) -> Result<String, Error> {
    let dim_pos = xml
        .find("<dimension")
        .ok_or("工作表 XML 缺少 dimension。")?;
    let dim_end = xml[dim_pos..]
        .find('>')
        .ok_or("工作表 XML 缺少 dimension。")?
        + dim_pos;
    let tag = &xml[dim_pos..=dim_end];
    let old_ref = attr_value(tag, "ref").ok_or("工作表 XML 缺少 dimension。")?;
    let (_, last) = old_ref.split_once(':').unwrap_or((old_ref, old_ref));
    let (old_max_row, _) = coordinate(last)?;
    let new_max = last_row.max(old_max_row);
    let prefix_end = old_ref
        .bytes()
        .rposition(|b| !b.is_ascii_digit())
        .map(|i| i + 1)
        .unwrap_or(0);
    let new_ref = format!("{}{}", &old_ref[..prefix_end], new_max);

    let needle = format!("ref=\"{old_ref}\"");
    let rel = tag.find(&needle).ok_or("工作表 XML 缺少 dimension。")?;
    let abs_start = dim_pos + rel + 5;
    let abs_end = abs_start + old_ref.len();
    let mut out = String::with_capacity(xml.len() + 16);
    out.push_str(&xml[..abs_start]);
    out.push_str(&new_ref);
    out.push_str(&xml[abs_end..]);
    Ok(out)
}

enum PatchOutcome {
    Patched {
        bytes: Vec<u8>,
        first_row: u32,
        last_row: u32,
        appended_formulas: BTreeMap<String, String>,
    },
    Fallback,
}

fn patch_sheet(xml_bytes: &[u8], req: &TxPatchPayload) -> Result<PatchOutcome, Error> {
    let xml = std::str::from_utf8(xml_bytes)?;
    let (sd_start, sd_end, is_empty_sd) = find_sheet_data_span(xml)?;
    let raw_rows = if is_empty_sd {
        Vec::new()
    } else {
        parse_rows(&xml[sd_start..sd_end])?
    };

    let mut existing: BTreeMap<u32, String> = BTreeMap::new();
    for (r_num, row_xml) in raw_rows {
        if existing.insert(r_num, row_xml).is_some() {
            return Err("工作表 XML 行号重复，停止写入。".into());
        }
    }

    if req.groups.is_empty() {
        return Err("没有待写入的交易信息日期组。".into());
    }
    let group_height = req.groups[0].rows.len() as u32;
    let first_row = req
        .groups
        .iter()
        .map(|g| g.target_start)
        .min()
        .unwrap();
    let last_row = req
        .groups
        .iter()
        .map(|g| g.target_start + g.rows.len() as u32 - 1)
        .max()
        .unwrap();

    // Snapshot original template rows once (so overwriting doesn't mutate template)
    let mut template_rows: Vec<String> = Vec::with_capacity(group_height as usize);
    for offset in 0..group_height {
        let src_row = req.template_start + offset;
        let row_xml = existing
            .get(&src_row)
            .ok_or_else(|| format!("工作表 XML 未找到模板第 {src_row} 行。"))?
            .clone();
        template_rows.push(row_xml);
    }

    let mut appended_formulas: BTreeMap<String, String> = BTreeMap::new();
    let mut new_starts: Vec<u32> = Vec::new();

    for group in &req.groups {
        for (offset_idx, row_vals) in group.rows.iter().enumerate() {
            let offset = offset_idx as u32;
            let row = group.target_start + offset;
            let source_row = req.template_start + offset;
            let template_xml = &template_rows[offset_idx];
            let original = existing.get(&row).cloned();

            let dated_group = if let Some(ref orig_xml) = original {
                let cells = scan_row_cells(orig_xml);
                let mut occupied: Vec<String> = Vec::new();
                for (cs, ce, cref, _) in &cells {
                    if cell_is_occupied(&orig_xml[*cs..*ce]) {
                        occupied.push(cref.clone());
                    }
                }
                let d_ref = format!("D{row}");
                let has_d = occupied.iter().any(|r| r == &d_ref);
                if !occupied.is_empty() && !has_d {
                    return Err(format!("第 {row} 行已有其他内容，停止接续，未覆盖原数据。").into());
                }
                has_d
            } else {
                false
            };

            if offset == 0 && !dated_group {
                new_starts.push(group.target_start);
            }

            let mut row_xml = if dated_group {
                original.unwrap()
            } else {
                let Some(renumbered) =
                    renumber_row(template_xml, source_row, row, &mut appended_formulas)?
                else {
                    return Ok(PatchOutcome::Fallback);
                };
                let mut built = renumbered;
                if let Some(orig_xml) = original {
                    for (bs, be, bref, bstyle) in scan_row_cells(&orig_xml) {
                        let cur_cells = scan_row_cells(&built);
                        if let Some((ts, te, _, _)) = cur_cells.into_iter().find(|(_, _, r, _)| r == &bref)
                        {
                            if let Some(style) = bstyle {
                                let target_cell = &built[ts..te];
                                let gt = target_cell.find('>').unwrap_or(target_cell.len());
                                let cleaned_open = remove_attr(&target_cell[..gt], "s");
                                let new_open = cleaned_open.replacen("<c ", &format!("<c s=\"{style}\" "), 1);
                                let mut replaced = String::with_capacity(target_cell.len() + 16);
                                replaced.push_str(&new_open);
                                replaced.push_str(&target_cell[gt..]);
                                built.replace_range(ts..te, &replaced);
                            }
                        } else if let Some(close_pos) = built.rfind("</row>") {
                            built.insert_str(close_pos, &orig_xml[bs..be]);
                        }
                    }
                }
                built
            };

            if row_xml.ends_with("/>") {
                row_xml = format!("{}></row>", &row_xml[..row_xml.len() - 2]);
            }

            let iter_values = if offset == 0 && !dated_group {
                row_vals
                    .date_values
                    .iter()
                    .chain(row_vals.numeric_values.iter())
            } else {
                [].iter().chain(row_vals.numeric_values.iter())
            };

            for (col_name, val) in iter_values {
                let coord = format!("{col_name}{row}");
                if req.preserved_cells.contains(&coord) {
                    continue;
                }
                appended_formulas.remove(&coord);
                let src_coord = format!("{col_name}{source_row}");
                row_xml =
                    replace_or_insert_numeric(&row_xml, &coord, *val, template_xml, &src_coord);
            }

            existing.insert(row, row_xml);
        }
    }

    let mut new_xml = String::with_capacity(xml.len() + req.groups.len() * 8192);
    if is_empty_sd {
        new_xml.push_str(&xml[..sd_start]);
        new_xml.push_str("<sheetData>");
        for row_xml in existing.values() {
            new_xml.push_str(row_xml);
        }
        new_xml.push_str("</sheetData>");
        new_xml.push_str(&xml[sd_end..]);
    } else {
        new_xml.push_str(&xml[..sd_start]);
        for row_xml in existing.values() {
            new_xml.push_str(row_xml);
        }
        new_xml.push_str(&xml[sd_end..]);
    }

    new_xml = patch_merge_cells(&new_xml, req.template_start, group_height, &new_starts)?;
    new_xml = update_dimension_max_row(&new_xml, last_row)?;

    Ok(PatchOutcome::Patched {
        bytes: new_xml.into_bytes(),
        first_row,
        last_row,
        appended_formulas,
    })
}

pub fn patch(path: &str, payload: Value) -> Result<Value, Error> {
    let req: TxPatchPayload = serde_json::from_value(payload)?;
    let mut archive = ZipArchive::new(File::open(path)?)?;
    let sheet_part = resolve_sheet_path(&mut archive, &req.sheet_name)?;

    let mut raw = Vec::new();
    archive.by_name(&sheet_part)?.read_to_end(&mut raw)?;

    let (patched_bytes, first_row, last_row, appended_formulas) = match patch_sheet(&raw, &req)? {
        PatchOutcome::Fallback => {
            return Ok(json!({"protocol": 1, "fallback": true}));
        }
        PatchOutcome::Patched {
            bytes,
            first_row,
            last_row,
            appended_formulas,
        } => (bytes, first_row, last_row, appended_formulas),
    };

    let out_file = File::create(&req.output_path)?;
    let mut writer = ZipWriter::new(BufWriter::with_capacity(256 * 1024, out_file));
    for i in 0..archive.len() {
        let name = {
            let entry = archive.by_index_raw(i)?;
            entry.name().to_string()
        };
        if name == sheet_part {
            let options = SimpleFileOptions::default()
                .compression_method(CompressionMethod::Deflated);
            writer.start_file(&name, options)?;
            writer.write_all(&patched_bytes)?;
        } else {
            let entry = archive.by_index_raw(i)?;
            writer.raw_copy_file(entry)?;
        }
    }
    writer.finish()?.flush()?;
    Ok(json!({
        "protocol": 1,
        "written": true,
        "sheet_part": sheet_part,
        "first_row": first_row,
        "last_row": last_row,
        "appended_formulas": appended_formulas,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn translates_relative_and_absolute_formula_rows() {
        assert_eq!(
            translate_formula_rows("P5518-P5508", 10).as_deref(),
            Some("P5528-P5518")
        );
        assert_eq!(
            translate_formula_rows("SUM(E$5518:$H5518)+C5518+1", 10).as_deref(),
            Some("SUM(E$5518:$H5528)+C5528+1")
        );
        assert_eq!(
            translate_formula_rows("IF(A1>0,\"P5518\",'Sheet2'!B10)", 5).as_deref(),
            Some("IF(A6>0,\"P5518\",'Sheet2'!B15)")
        );
    }
}
