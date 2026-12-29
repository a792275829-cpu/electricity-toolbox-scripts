//! Project a saved worksheet to its requested rows. Decoding cells, styles,
//! cached results and shared formulas stays with the independent openpyxl reader.
use serde::Deserialize;
use serde_json::{json, Value};
use std::{fs::File, io::Read};
use zip::ZipArchive;

type Error = Box<dyn std::error::Error>;

#[derive(Deserialize)]
struct Selection {
    part: String,
    rows: Vec<u32>,
}

#[inline]
fn is_xml_space(b: u8) -> bool {
    matches!(b, b' ' | b'\t' | b'\r' | b'\n')
}

#[inline]
fn local_name(name: &[u8]) -> &[u8] {
    match name.iter().rposition(|&b| b == b':') {
        Some(pos) => &name[pos + 1..],
        None => name,
    }
}

#[inline]
fn find_byte(haystack: &[u8], needle: u8, start: usize) -> Option<usize> {
    haystack[start..]
        .iter()
        .position(|&b| b == needle)
        .map(|off| start + off)
}

#[inline]
fn find_subslice(haystack: &[u8], needle: &[u8], start: usize) -> Option<usize> {
    if needle.is_empty() || start + needle.len() > haystack.len() {
        return None;
    }
    let first = needle[0];
    let mut pos = start;
    let limit = haystack.len() - needle.len();
    while pos <= limit {
        let Some(off) = haystack[pos..=limit].iter().position(|&b| b == first) else {
            return None;
        };
        let idx = pos + off;
        if &haystack[idx..idx + needle.len()] == needle {
            return Some(idx);
        }
        pos = idx + 1;
    }
    None
}

/// Scan from the index right after `<` to the index right after the matching `>`,
/// respecting single- and double-quoted attribute values.
fn scan_tag_end(bytes: &[u8], mut pos: usize) -> Result<usize, Error> {
    let len = bytes.len();
    while pos < len {
        match bytes[pos] {
            b'"' | b'\'' => {
                let quote = bytes[pos];
                pos += 1;
                pos = find_byte(bytes, quote, pos).ok_or("unterminated XML attribute quote")? + 1;
            }
            b'>' => return Ok(pos + 1),
            _ => pos += 1,
        }
    }
    Err("incomplete snapshot worksheet".into())
}

/// Parse an attribute's raw value bytes from a start tag's attribute region.
fn find_attr_value<'a>(attrs: &'a [u8], target: &[u8]) -> Result<Option<&'a [u8]>, Error> {
    let mut pos = 0;
    let len = attrs.len();
    while pos < len {
        while pos < len && is_xml_space(attrs[pos]) {
            pos += 1;
        }
        if pos >= len || attrs[pos] == b'/' || attrs[pos] == b'>' {
            break;
        }
        let name_start = pos;
        while pos < len
            && !is_xml_space(attrs[pos])
            && attrs[pos] != b'='
            && attrs[pos] != b'/'
            && attrs[pos] != b'>'
        {
            pos += 1;
        }
        let name = &attrs[name_start..pos];
        while pos < len && is_xml_space(attrs[pos]) {
            pos += 1;
        }
        if pos >= len || attrs[pos] != b'=' {
            return Err("malformed XML attribute".into());
        }
        pos += 1;
        while pos < len && is_xml_space(attrs[pos]) {
            pos += 1;
        }
        if pos >= len || (attrs[pos] != b'"' && attrs[pos] != b'\'') {
            return Err("malformed XML attribute value".into());
        }
        let quote = attrs[pos];
        pos += 1;
        let val_start = pos;
        let val_end = find_byte(attrs, quote, pos).ok_or("unterminated XML attribute quote")?;
        if name == target {
            return Ok(Some(&attrs[val_start..val_end]));
        }
        pos = val_end + 1;
    }
    Ok(None)
}

#[inline]
fn parse_tag_name(bytes: &[u8], start: usize) -> (&[u8], usize) {
    let mut end = start;
    while end < bytes.len()
        && !is_xml_space(bytes[end])
        && bytes[end] != b'>'
        && bytes[end] != b'/'
    {
        end += 1;
    }
    (&bytes[start..end], end)
}

fn parse_u32_ascii(bytes: &[u8]) -> Result<u32, Error> {
    if bytes.is_empty() {
        return Err("invalid row number".into());
    }
    let mut val = 0_u32;
    for &b in bytes {
        if !b.is_ascii_digit() {
            return Err("invalid row number".into());
        }
        val = val
            .checked_mul(10)
            .and_then(|v| v.checked_add((b - b'0') as u32))
            .ok_or("row number overflow")?;
    }
    Ok(val)
}

fn is_self_closing(bytes: &[u8], tag_end: usize) -> bool {
    tag_end >= 2 && bytes[tag_end - 2] == b'/'
}

/// Scan inside a `<row ...>` element to its matching `</row>` while checking
/// whether any `<f ... t="shared" ...>` element occurs at formula depth.
fn scan_row_body(
    bytes: &[u8],
    mut pos: usize,
    row_tag_name: &[u8],
    check_shared: bool,
) -> Result<(usize, bool), Error> {
    let mut has_shared = false;
    let mut rel_depth = 0_u32; // 0 inside <row>, 1 inside <c>, 2 inside <f>
    while let Some(lt) = find_byte(bytes, b'<', pos) {
        if lt + 1 >= bytes.len() {
            return Err("incomplete snapshot worksheet".into());
        }
        match bytes[lt + 1] {
            b'/' => {
                let (name, name_end) = parse_tag_name(bytes, lt + 2);
                let end = scan_tag_end(bytes, name_end)?;
                if rel_depth == 0 {
                    if name != row_tag_name {
                        return Err("mismatched closing tag inside row".into());
                    }
                    return Ok((end, has_shared));
                }
                rel_depth -= 1;
                pos = end;
            }
            b'!' => {
                if bytes[lt..].starts_with(b"<!--") {
                    pos = find_subslice(bytes, b"-->", lt + 4)
                        .ok_or("unterminated XML comment")?
                        + 3;
                } else if bytes[lt..].starts_with(b"<![CDATA[") {
                    pos = find_subslice(bytes, b"]]>", lt + 9)
                        .ok_or("unterminated CDATA section")?
                        + 3;
                } else {
                    pos = scan_tag_end(bytes, lt + 2)?;
                }
            }
            b'?' => {
                pos = find_subslice(bytes, b"?>", lt + 2)
                    .ok_or("unterminated processing instruction")?
                    + 2;
            }
            _ => {
                let (name, name_end) = parse_tag_name(bytes, lt + 1);
                let end = scan_tag_end(bytes, name_end)?;
                let self_closing = is_self_closing(bytes, end);
                if check_shared && !has_shared && rel_depth == 1 && local_name(name) == b"f" {
                    let attr_end = if self_closing { end - 2 } else { end - 1 };
                    if find_attr_value(&bytes[name_end..attr_end], b"t")? == Some(b"shared") {
                        has_shared = true;
                    }
                }
                if !self_closing {
                    rel_depth += 1;
                }
                pos = end;
            }
        }
    }
    Err("incomplete snapshot worksheet".into())
}

/// Single-pass fast scanner for `<row>...</row>` body: finds `</rname>` in one
/// scan while bailing to `scan_row_body` on comments/CDATA, nested `<row`, or
/// formula `<f` elements (when `!requested`).
#[inline]
fn fast_scan_row_end(
    bytes: &[u8],
    mut pos: usize,
    rname: &[u8],
    check_shared: bool,
) -> Option<(usize, bool)> {
    let rlen = rname.len();
    while let Some(lt) = find_byte(bytes, b'<', pos) {
        let next = *bytes.get(lt + 1)?;
        match next {
            b'/' => {
                if bytes.get(lt + 2..lt + 2 + rlen) == Some(rname)
                    && bytes.get(lt + 2 + rlen) == Some(&b'>')
                {
                    return Some((lt + 3 + rlen, false));
                }
                pos = lt + 2;
            }
            b'c' | b'v' | b't' | b'i' | b'r' if next != b'r' => {
                pos = lt + 2;
            }
            b'!' => return None,
            b'f' if check_shared => return None,
            _ => {
                // Check for nested `<row` or namespaced `<x:f` when checking shared formulas.
                if bytes.get(lt + 1..lt + 1 + rlen) == Some(rname) {
                    return None;
                }
                if check_shared && bytes.get(lt + 1..).is_some_and(|s| {
                    let mut i = 0;
                    while i < s.len() && !is_xml_space(s[i]) && s[i] != b'>' && s[i] != b'/' {
                        i += 1;
                    }
                    local_name(&s[..i]) == b"f"
                }) {
                    return None;
                }
                pos = lt + 2;
            }
        }
    }
    None
}

fn project(bytes: &[u8], rows: &[u32]) -> Result<String, Error> {
    if rows.is_empty()
        || rows[0] == 0
        || rows.last().unwrap() > &1_048_576
        || rows.windows(2).any(|r| r[0] >= r[1])
    {
        return Err("invalid snapshot rows".into());
    }
    let mut out = Vec::with_capacity(64 * 1024);
    let mut pos = 0;
    let mut depth = 0_u32;
    let mut found_sheet_data = false;
    let mut seen_root = false;

    while let Some(lt) = find_byte(bytes, b'<', pos) {
        if lt + 1 >= bytes.len() {
            return Err("incomplete snapshot worksheet".into());
        }
        match bytes[lt + 1] {
            b'?' => {
                let end = find_subslice(bytes, b"?>", lt + 2)
                    .ok_or("unterminated processing instruction")?
                    + 2;
                out.extend_from_slice(&bytes[pos..end]);
                pos = end;
            }
            b'!' => {
                let end = if bytes[lt..].starts_with(b"<!--") {
                    find_subslice(bytes, b"-->", lt + 4).ok_or("unterminated XML comment")? + 3
                } else if bytes[lt..].starts_with(b"<![CDATA[") {
                    find_subslice(bytes, b"]]>", lt + 9).ok_or("unterminated CDATA section")? + 3
                } else {
                    scan_tag_end(bytes, lt + 2)?
                };
                out.extend_from_slice(&bytes[pos..end]);
                pos = end;
            }
            b'/' => {
                let (_, name_end) = parse_tag_name(bytes, lt + 2);
                let end = scan_tag_end(bytes, name_end)?;
                if depth == 0 {
                    return Err("incomplete snapshot worksheet".into());
                }
                depth -= 1;
                out.extend_from_slice(&bytes[pos..end]);
                pos = end;
            }
            _ => {
                let (name, name_end) = parse_tag_name(bytes, lt + 1);
                let end = scan_tag_end(bytes, name_end)?;
                let self_closing = is_self_closing(bytes, end);
                let lname = local_name(name);

                if depth == 0 {
                    if seen_root || lname != b"worksheet" {
                        return Err("expected worksheet".into());
                    }
                    seen_root = true;
                }

                if depth == 1 && lname == b"sheetData" {
                    if found_sheet_data {
                        return Err("duplicate sheetData".into());
                    }
                    found_sheet_data = true;
                    out.extend_from_slice(&bytes[pos..end]);
                    pos = end;
                    if self_closing {
                        continue;
                    }
                    // Scan <row> children of <sheetData> directly at raw byte level.
                    let sheet_data_name = name;
                    let mut last_row = 0_u32;
                    loop {
                        while pos < bytes.len() && is_xml_space(bytes[pos]) {
                            pos += 1;
                        }
                        if pos >= bytes.len() || bytes[pos] != b'<' {
                            return Err("incomplete snapshot worksheet".into());
                        }
                        if pos + 1 >= bytes.len() {
                            return Err("incomplete snapshot worksheet".into());
                        }
                        if bytes[pos + 1] == b'/' {
                            let (close_name, close_name_end) = parse_tag_name(bytes, pos + 2);
                            let close_end = scan_tag_end(bytes, close_name_end)?;
                            if close_name != sheet_data_name {
                                return Err("mismatched closing tag for sheetData".into());
                            }
                            out.extend_from_slice(&bytes[pos..close_end]);
                            pos = close_end;
                            break;
                        }
                        if bytes[pos + 1] == b'!' && bytes[pos..].starts_with(b"<!--") {
                            let cend = find_subslice(bytes, b"-->", pos + 4)
                                .ok_or("unterminated XML comment")?
                                + 3;
                            pos = cend;
                            continue;
                        }
                        let row_start = pos;
                        let (rname, rname_end) = parse_tag_name(bytes, pos + 1);
                        if local_name(rname) != b"row" {
                            return Err("unexpected sheetData child".into());
                        }
                        let rtag_end = scan_tag_end(bytes, rname_end)?;
                        let rself = is_self_closing(bytes, rtag_end);
                        let rattr_end = if rself { rtag_end - 2 } else { rtag_end - 1 };
                        let r_val = find_attr_value(&bytes[rname_end..rattr_end], b"r")?
                            .ok_or("missing snapshot row number")?;
                        let row_num = parse_u32_ascii(r_val)?;
                        if row_num == 0 || row_num <= last_row || row_num > 1_048_576 {
                            return Err("invalid worksheet row order".into());
                        }
                        last_row = row_num;
                        let requested = rows.binary_search(&row_num).is_ok();
                        let (row_end, has_shared) = if rself {
                            (rtag_end, false)
                        } else {
                            match fast_scan_row_end(bytes, rtag_end, rname, !requested) {
                                Some(res) => res,
                                None => scan_row_body(bytes, rtag_end, rname, !requested)?,
                            }
                        };
                        if requested || has_shared {
                            out.extend_from_slice(&bytes[row_start..row_end]);
                        }
                        pos = row_end;
                    }
                    continue;
                }

                out.extend_from_slice(&bytes[pos..end]);
                pos = end;
                if !self_closing {
                    depth += 1;
                }
            }
        }
    }
    if pos < bytes.len() {
        out.extend_from_slice(&bytes[pos..]);
    }
    if !seen_root || !found_sheet_data || depth != 0 {
        return Err("incomplete snapshot worksheet".into());
    }
    Ok(String::from_utf8(out)?)
}

pub fn read(path: &str, payload: Value) -> Result<Value, Error> {
    let selections: Vec<Selection> = serde_json::from_value(payload)?;
    let mut zip = ZipArchive::new(File::open(path)?)?;
    let mut sheets = Vec::new();
    for selection in selections {
        let mut entry = zip.by_name(&selection.part)?;
        let cap = usize::try_from(entry.size()).unwrap_or(0).min(512 * 1024 * 1024);
        let mut raw = Vec::with_capacity(cap);
        entry.read_to_end(&mut raw)?;
        sheets.push((selection.part, project(&raw, &selection.rows)?));
    }
    Ok(json!({"protocol":1, "sheets":sheets}))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn skips_unrequested_rows_but_preserves_shared_masters_and_entities() {
        let xml = r#"<worksheet><sheetData><row r="1"><c><f t="shared" si="0">B1</f></c></row><row r="3"><c><v>999</v></c></row><row r="9"><c><v>&amp;&#65;</v></c></row></sheetData></worksheet>"#;
        let result = project(xml.as_bytes(), &[2, 9]).unwrap();
        assert_eq!(
            result,
            xml.replace(r#"<row r="3"><c><v>999</v></c></row>"#, "")
        );
    }

    #[test]
    fn handles_self_closing_and_namespaced_rows() {
        let xml = r#"<?xml version="1.0"?><x:worksheet xmlns:x="urn:x"><x:sheetData><x:row r="1"/><x:row r="2"><x:c r="A2"><x:f t='shared' si='1'>1+1</x:f></x:c></x:row><x:row r="4"><x:c r="A4"><x:v>7</x:v></x:c></x:row></x:sheetData></x:worksheet>"#;
        let result = project(xml.as_bytes(), &[4]).unwrap();
        assert_eq!(
            result,
            r#"<?xml version="1.0"?><x:worksheet xmlns:x="urn:x"><x:sheetData><x:row r="2"><x:c r="A2"><x:f t='shared' si='1'>1+1</x:f></x:c></x:row><x:row r="4"><x:c r="A4"><x:v>7</x:v></x:c></x:row></x:sheetData></x:worksheet>"#
        );
    }

    #[test]
    fn rejects_bad_order_and_truncated_input() {
        for xml in [
            r#"<worksheet><sheetData><row r="2"/><row r="1"/></sheetData></worksheet>"#,
            r#"<worksheet><sheetData><row r="1">"#,
            r#"<worksheet><sheetData><row/></sheetData></worksheet>"#,
            r#"<worksheet><sheetData><bad/></sheetData></worksheet>"#,
            r#"<worksheet><sheetData/><sheetData/></worksheet>"#,
            r#"<other><sheetData/></other>"#,
        ] {
            assert!(project(xml.as_bytes(), &[1]).is_err(), "expected error for {xml}");
        }
    }
}
