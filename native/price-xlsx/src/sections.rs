//! Analyse matched nodes in topology order. Return positional rows so the
//! workbook's column order does not depend on JSON object key ordering.
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashMap, HashSet};

#[derive(Deserialize)]
struct Input {
    times: Vec<String>,
    edges: Vec<(String, String, String)>,
    prices: HashMap<String, Vec<Option<f64>>>,
    threshold: f64,
    minimum: usize,
}

struct Hit<'a> {
    index: usize,
    low: &'a str,
    high: &'a str,
    gap: f64,
    values: [f64; 5],
}

#[derive(Default)]
struct Group {
    edges: HashSet<String>,
    intervals: usize,
    maximum: f64,
}

fn windows(hits: &[Hit], times: &[String]) -> String {
    let mut ranges = Vec::new();
    let mut start = hits[0].index;
    for (i, hit) in hits.iter().enumerate() {
        if hits
            .get(i + 1)
            .is_some_and(|next| next.index == hit.index + 1)
        {
            continue;
        }
        ranges.push(if hit.index == start {
            times[start].clone()
        } else {
            format!("{}-{}", times[start], times[hit.index])
        });
        if let Some(next) = hits.get(i + 1) {
            start = next.index;
        }
    }
    ranges.join("; ")
}

pub fn analyze(payload: Value) -> Result<Value, Box<dyn std::error::Error>> {
    let Input {
        times,
        edges,
        prices,
        threshold,
        minimum,
    } = serde_json::from_value(payload)?;
    if minimum == 0 || threshold < 0.0 || prices.values().any(|p| p.len() != times.len()) {
        return Err("invalid section input".into());
    }
    // A repeated header refers to its final position in the source price map.
    let positions: HashMap<_, _> = times.iter().enumerate().map(|(i, t)| (t, i)).collect();
    let mut intervals = Vec::new();
    let mut summaries = BTreeMap::new();
    let mut groups: BTreeMap<&str, Group> = BTreeMap::new();
    for (group, a, b) in &edges {
        let (Some(left), Some(right)) = (prices.get(a), prices.get(b)) else {
            continue;
        };
        let mut hits = Vec::new();
        for i in 1..times.len() {
            let (Some(pa), Some(pb), Some(last_a), Some(last_b)) =
                (left[i], right[i], left[i - 1], right[i - 1])
            else {
                continue;
            };
            let (da, db, diff) = (pa - last_a, pb - last_b, pb - pa);
            if da * db >= 0.0 || diff.abs() <= threshold {
                continue;
            }
            if !da.is_finite() || !db.is_finite() || !diff.is_finite() {
                return Err("section price overflow".into());
            }
            let (low, high) = if diff > 0.0 { (a, b) } else { (b, a) };
            hits.push(Hit {
                index: positions[&times[i]],
                low,
                high,
                gap: diff.abs(),
                values: [pa, pb, da, db, diff],
            });
        }
        if hits.len() < minimum {
            continue;
        }
        hits.sort_by_key(|hit| hit.index);
        let edge = format!("{a}-{b}");
        let mut peak = &hits[0];
        let mut counts = BTreeMap::new();
        for hit in &hits {
            if hit.gap > peak.gap {
                peak = hit;
            }
            let direction = format!("{}->{}", hit.low, hit.high);
            *counts.entry(direction.clone()).or_insert(0usize) += 1;
            let [pa, pb, da, db, diff] = hit.values;
            intervals.push(json!([
                group,
                edge,
                a,
                b,
                times[hit.index],
                pa,
                pb,
                da,
                db,
                diff,
                hit.gap,
                hit.low,
                hit.high,
                direction
            ]));
        }
        // BTreeMap iteration breaks count ties in favour of the last direction.
        let main = counts.iter().max_by_key(|(_, n)| *n).unwrap().0;
        let directions = counts
            .iter()
            .map(|(d, n)| format!("{d}:{n}"))
            .collect::<Vec<_>>()
            .join("; ");
        summaries.insert(
            edge.clone(),
            json!([
                group,
                edge,
                hits.len(),
                windows(&hits, &times),
                format!("{:.2}", peak.gap),
                times[peak.index],
                peak.low,
                peak.high,
                main,
                directions
            ]),
        );
        let area = groups.entry(group).or_default();
        area.edges.insert(edge);
        area.intervals += hits.len();
        area.maximum = area.maximum.max(peak.gap);
    }
    let mut areas = Vec::new();
    for (name, area) in groups {
        let maximum = format!("{:.2}", area.maximum);
        areas.push((
            maximum.parse::<f64>()?,
            json!([name, area.edges.len(), area.intervals, maximum]),
        ));
    }
    // Stable sort after rounding, preserving alphabetical order for ties.
    areas.sort_by(|a, b| b.0.total_cmp(&a.0));
    Ok(json!({"protocol":1,"intervals":intervals,
              "edges":summaries.into_values().collect::<Vec<_>>(),
              "groups":areas.into_iter().map(|(_,row)| row).collect::<Vec<_>>() }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strict_threshold_missing_points_and_tied_peaks() {
        let mut request = json!({
            "times":["a","b","c","d","e","f","g","h","i"],
            "edges":[["组","A","B"],["组","A","C"]],
            "prices":{"A":[0,40,-50,50,null,0,50,50,-50],"B":[0,-40,50,-50,0,0,-50,-50,50]},
            "minimum":4,"threshold":80
        });
        let result = analyze(request.clone()).unwrap();
        assert_eq!(
            result["edges"][0],
            json!([
                "组",
                "A-B",
                4,
                "c-d; g; i",
                "100.00",
                "c",
                "A",
                "B",
                "B->A",
                "A->B:2; B->A:2"
            ])
        );
        assert_eq!(result["groups"], json!([["组", 1, 4, "100.00"]]));
        request["minimum"] = json!(5);
        assert_eq!(analyze(request.clone()).unwrap()["intervals"], json!([]));
        request["prices"]["A"] = json!([0]);
        assert!(analyze(request).is_err());
    }
}
