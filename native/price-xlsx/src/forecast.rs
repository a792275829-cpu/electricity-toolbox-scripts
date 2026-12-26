//! Daily coverage, target availability and calendar features for Guangdong prices.
use base64::{engine::general_purpose::STANDARD, Engine};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashMap, HashSet};

type Error = Box<dyn std::error::Error>;

#[derive(Default)]
struct Day {
    rows: usize,
    present: usize,
    quarters: u128,
}

fn aggregate(records: &[u8], count: usize) -> Result<Vec<Day>, Error> {
    // Each row carries a dense day index, a quarter (96 means nonstandard
    // or unused), and a caller-defined presence bit. Never round slot labels.
    let (records, remainder) = records.as_chunks::<6>();
    if !remainder.is_empty() || count > records.len() {
        return Err("invalid forecast record shape".into());
    }
    let mut days: Vec<_> = (0..count).map(|_| Day::default()).collect();
    for record in records {
        let index = u32::from_le_bytes(record[..4].try_into()?) as usize;
        let day = days.get_mut(index).ok_or("invalid forecast day")?;
        let (quarter, present) = (record[4], record[5]);
        if quarter > 96 || present > 1 {
            return Err("invalid forecast row".into());
        }
        day.rows += 1;
        day.present += usize::from(present);
        if quarter < 96 {
            day.quarters |= 1u128 << quarter;
        }
    }
    Ok(days)
}

pub fn days(payload: &Value) -> Result<Value, Error> {
    let bytes = STANDARD.decode(payload["records"].as_str().ok_or("missing records")?)?;
    let count: usize = serde_json::from_value(payload["count"].clone())?;
    let stats: Vec<_> = aggregate(&bytes, count)?
        .into_iter()
        .map(|d| (d.rows, d.present, d.quarters.count_ones()))
        .collect();
    Ok(json!({"protocol":1, "stats":stats}))
}

#[derive(Deserialize)]
struct Increment {
    days: Vec<String>,
    curves: Vec<Vec<(String, String, i64)>>,
}

// Each load curve is ranked independently. Price records carry only the date
// and a constant version, so equal keys select the last record in input order.
pub fn increment(payload: Value) -> Result<Value, Error> {
    let input: Increment = serde_json::from_value(payload)?;
    let days: HashMap<_, _> = input
        .days
        .iter()
        .enumerate()
        .map(|(index, day)| (day.as_str(), index))
        .collect();
    let mut plans = Vec::new();
    for curve in input.curves {
        let mut chosen = BTreeMap::<usize, usize>::new();
        let mut aligned = true;
        for (index, key) in curve.iter().enumerate() {
            let Some(&day) = key.0.get(..10).and_then(|d| days.get(d)) else {
                // Preserve pandas' date coercion and out-of-range errors for this curve.
                aligned = false;
                break;
            };
            if chosen.get(&day).is_none_or(|&old| key >= &curve[old]) {
                chosen.insert(day, index);
            }
        }
        plans.push(aligned.then(|| chosen.into_iter().collect::<Vec<_>>()));
    }
    Ok(json!({"protocol":1, "plans":plans}))
}

#[derive(Deserialize)]
struct Calendar {
    days: Vec<i32>,
    periods: Vec<(i32, i32, i32)>,
    adjusted: HashSet<i32>,
}

impl Calendar {
    fn workday(&self, day: i32) -> bool {
        self.adjusted.contains(&day)
            || ((day + 3).rem_euclid(7) < 5
                && !self
                    .periods
                    .iter()
                    .any(|&(_, start, end)| (start..=end).contains(&day)))
    }

    fn features(&self, day: i32) -> [i32; 10] {
        let working = self.workday(day);
        let mut row = [
            i32::from(working),
            i32::from(self.adjusted.contains(&day)),
            0,
            0,
            0,
            0,
            0,
            0,
            29,
            29,
        ];
        for &(kind, start, end) in &self.periods {
            if day < start {
                row[8] = row[8].min(start - day);
            } else if day <= end {
                row[2..7].copy_from_slice(&[
                    kind,
                    end - start + 1,
                    day - start + 1,
                    end - day,
                    i32::from(day == end),
                ]);
            } else {
                row[9] = row[9].min(day - end);
                if day - end <= 10 && working {
                    let count = (end + 1..=day).filter(|&d| self.workday(d)).count();
                    if count <= 5 {
                        row[7] = count as i32;
                    }
                }
            }
        }
        row
    }
}

pub fn calendar(payload: Value) -> Result<Value, Error> {
    let calendar: Calendar = serde_json::from_value(payload)?;
    // Local civil dates are encoded as days since 1970-01-01.
    let valid = |day: i32| (-1_000_000..=3_000_000).contains(&day);
    if calendar.days.iter().any(|&day| !valid(day))
        || calendar
            .periods
            .iter()
            .any(|&(_, start, end)| !valid(start) || !valid(end) || start > end)
    {
        return Err("invalid calendar range".into());
    }
    let rows: Vec<_> = calendar
        .days
        .iter()
        .map(|&d| calendar.features(d))
        .collect();
    Ok(json!({"protocol":1, "rows":rows}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn increment_orders_versions_and_preserves_last_tie() {
        let plans = increment(json!({"days":["2026-01-01","2026-01-02"], "curves":[
            [["2026-01-02","v1",10],["2026-01-01","v2",1],["2026-01-02","v1",2],
             ["2026-01-01","v1",9],["2026-01-01","v2",1]],
            [["2026-01-01","",0],["2026-01-01","",0]], [["bad","",0]], []
        ]}))
        .unwrap();
        assert_eq!(
            plans["plans"],
            json!([[[0, 4], [1, 0]], [[0, 1]], null, []])
        );
    }

    #[test]
    fn repeated_and_unknown_quarters_do_not_fill_gaps() {
        let mut records = Vec::new();
        for slot in 0..96 {
            records.extend([0, 0, 0, 0, slot, 1]);
            records.extend([
                1,
                0,
                0,
                0,
                if slot == 95 { 0 } else { slot },
                u8::from(slot != 40),
            ]);
        }
        records.extend([1, 0, 0, 0, 96, 1]);
        let days = aggregate(&records, 2).unwrap();
        assert_eq!(days[0].quarters.count_ones(), 96);
        assert_eq!(days[1].quarters.count_ones(), 95);
        assert_eq!((days[1].rows, days[1].present), (97, 96));
        assert!(aggregate(&records, 1).is_err());
        assert!(aggregate(&records[1..], 2).is_err());
        assert!(aggregate(&[0, 0, 0, 0, 97, 1], 1).is_err());
    }

    #[test]
    fn recovery_counts_intervening_workdays_including_weekend_adjustments() {
        let calendar = Calendar {
            days: vec![],
            periods: vec![(3, -3, 1)],
            adjusted: HashSet::from([2]),
        };
        assert_eq!(calendar.features(1), [0, 0, 3, 5, 5, 0, 1, 0, 29, 29]);
        assert_eq!(calendar.features(2), [1, 1, 0, 0, 0, 0, 0, 1, 29, 1]);
        assert_eq!(calendar.features(4)[7], 2);
        assert_eq!(calendar.features(8)[7], 0);
        assert_eq!(calendar.features(-40)[8], 29);
    }
}
