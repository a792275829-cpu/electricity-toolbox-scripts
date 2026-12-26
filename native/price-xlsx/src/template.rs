//! Read formula-mode templates once. Keep raw numeric text (including long
//! integers) and defer uncommon XML cells to openpyxl's worksheet parser.
use crate::cells::coordinate;
use quick_xml::{escape::unescape, events::Event, Reader};
use serde_json::{json, Value};
use std::borrow::Cow;
use std::{fs::File, io::Read};
use zip::ZipArchive;

type Error = Box<dyn std::error::Error>;
const MAIN: &[u8] = b"http://schemas.openxmlformats.org/spreadsheetml/2006/main";

fn plain<'a>(body: &'a str, start: &str, end: &str) -> Option<&'a str> {
    let text = body.strip_prefix(start)?.strip_suffix(end)?;
    (!text.contains(['<', '\r'])).then_some(text)
}

fn scan(xml: &str, columns: (u32, u32)) -> Result<Value, Error> {
    let mut reader = Reader::from_str(xml);
    reader.config_mut().expand_empty_elements = true;
    let mut rows = Vec::new();
    let mut cells = Vec::new();
    let mut row = 0;
    let mut column = 0;
    let mut depth = 0;
    let mut data = false;
    let mut found = false;
    loop {
        let start = reader.buffer_position() as usize;
        match reader.read_event()? {
            Event::Start(tag) => {
                depth += 1;
                let name = tag.name();
                if depth < 4
                    && (data || name.as_ref() == b"sheetData")
                    && tag
                        .try_get_attribute("xmlns")?
                        .is_some_and(|a| a.value.as_ref() != MAIN)
                {
                    return Err("unexpected template namespace".into());
                }
                if depth == 1 {
                    if name.as_ref() != b"worksheet"
                        || tag
                            .try_get_attribute("xmlns")?
                            .is_none_or(|a| a.value.as_ref() != MAIN)
                    {
                        return Err("unsupported worksheet namespace".into());
                    }
                } else if depth == 2 && name.as_ref() == b"sheetData" {
                    data = true;
                    found = true;
                } else if data && depth == 3 && name.as_ref() == b"row" {
                    let attr = tag.try_get_attribute("r")?.ok_or("missing row number")?;
                    let number = std::str::from_utf8(&attr.value)?.parse::<u32>()?;
                    if number <= row || number > 1_048_576 {
                        return Err("invalid template row order".into());
                    }
                    row = number;
                    column = 0;
                } else if data && depth == 4 && name.as_ref() == b"c" {
                    let mut pos = None;
                    let mut style = 0_u32;
                    let mut kind = "n";
                    for attr in tag.attributes() {
                        let attr = attr?;
                        let value = std::str::from_utf8(&attr.value)?;
                        match attr.key.as_ref() {
                            b"xmlns" if value.as_bytes() != MAIN => {
                                return Err("unexpected cell namespace".into())
                            }
                            b"r" => pos = Some(coordinate(value)?),
                            b"s" => style = value.parse()?,
                            b"t" => {
                                kind = match value {
                                    "n" => "n",
                                    "s" => "s",
                                    "inlineStr" => "inlineStr",
                                    _ => "xml",
                                }
                            }
                            _ => (),
                        }
                    }
                    let (r, c) = pos.ok_or("missing cell coordinate")?;
                    if r != row || c <= column {
                        return Err("invalid template cell order".into());
                    }
                    column = c;
                    let span = reader.read_to_end(name)?;
                    depth -= 1;
                    let body = &xml[span.start as usize..span.end as usize];
                    // A shared formula master may live outside the requested columns.
                    if !(columns.0..=columns.1).contains(&c) && !body.contains("<f") {
                        continue;
                    }
                    let (kind, raw) = if body.is_empty() {
                        ("blank", Cow::Borrowed(""))
                    } else if let Some(value) =
                        plain(body, "<v>", "</v>").filter(|_| matches!(kind, "n" | "s"))
                    {
                        (kind, unescape(value)?)
                    } else if let Some(value) =
                        plain(body, "<is><t>", "</t></is>").filter(|_| kind == "inlineStr")
                    {
                        ("text", unescape(value)?)
                    } else {
                        // Preserve shared formula masters and rich strings verbatim.
                        (
                            "xml",
                            Cow::Borrowed(&xml[start..reader.buffer_position() as usize]),
                        )
                    };
                    // Flat records avoid a separate allocation for every cell on both sides.
                    cells.extend([
                        Value::from(c),
                        Value::from(style),
                        Value::from(kind),
                        Value::String(raw.into_owned()),
                    ]);
                } else if data {
                    return Err("unsupported sheetData structure".into());
                }
            }
            Event::End(_) => {
                if data && depth == 3 {
                    rows.push(Value::Array(vec![
                        Value::from(row),
                        Value::Array(std::mem::take(&mut cells)),
                    ]));
                } else if depth == 2 {
                    data = false;
                }
                depth -= 1;
            }
            Event::Eof => break,
            _ => (),
        }
    }
    if !found || depth != 0 {
        return Err("incomplete template".into());
    }
    Ok(Value::Array(rows))
}

pub fn read(path: &str, parts: &[String], payload: Value) -> Result<Value, Error> {
    let columns: (u32, u32) = serde_json::from_value(payload)?;
    if columns.0 == 0 || columns.1 > 16_384 || columns.0 > columns.1 {
        return Err("invalid template columns".into());
    }
    let mut zip = ZipArchive::new(File::open(path)?)?;
    let mut sheets = Vec::new();
    for part in parts {
        let mut xml = String::new();
        zip.by_name(part)?.read_to_string(&mut xml)?;
        sheets.push(scan(&xml, columns)?);
    }
    let mut result = json!({"protocol":1});
    result["sheets"] = Value::Array(sheets);
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn worksheet(data: &str) -> String {
        format!(
            r#"<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>{data}</sheetData></worksheet>"#
        )
    }

    #[test]
    fn keeps_blank_style_raw_numbers_entities_and_formula_body() {
        let xml = worksheet(
            r#"<row r="2"><c r="A2" s="3"/><c r="D2"><v>9007199254740993</v></c><c r="E2" t="inlineStr"><is><t>&#32479;&#35843;&amp;</t></is></c><c r="F2"><f>1+1</f><v>2</v></c></row><row r="5"/>"#,
        );
        assert_eq!(
            scan(&xml, (1, 6)).unwrap(),
            json!([
                [
                    2,
                    [
                        1,
                        3,
                        "blank",
                        "",
                        4,
                        0,
                        "n",
                        "9007199254740993",
                        5,
                        0,
                        "text",
                        "统调&",
                        6,
                        0,
                        "xml",
                        r#"<c r="F2"><f>1+1</f><v>2</v></c>"#
                    ]
                ],
                [5, []]
            ])
        );
    }

    #[test]
    fn refuses_ambiguous_coordinates() {
        for body in [
            r#"<row r="2"><c r="B1"/></row>"#,
            r#"<row r="2"><c r="A2"/><c r="A2"/></row>"#,
            r#"<row r="4"/><row r="1"/>"#,
            r#"<row><c/></row>"#,
        ] {
            assert!(scan(&worksheet(body), (1, 6)).is_err());
        }
    }
}
