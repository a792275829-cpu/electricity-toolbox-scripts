//! RGB quote chart recognition. Keep geometry fitting and capacity calibration
//! in the parser. Do all per-pixel work on the original, unscaled image.
use crate::compute::unmix_pixels;
use base64::{engine::general_purpose::STANDARD, Engine};
use serde::Deserialize;
use serde_json::{json, Value};
use std::ops::Range;

type Error = Box<dyn std::error::Error>;
type Color = [f64; 3];
type Palette = [Option<Color>; 3];

struct Image {
    width: usize,
    rgb: Vec<u8>,
}

impl Image {
    fn decode(p: &Value) -> Result<Self, Error> {
        let width = p["width"].as_u64().ok_or("missing width")? as usize;
        let height = p["height"].as_u64().ok_or("missing height")? as usize;
        let rgb = STANDARD.decode(p["pixels"].as_str().ok_or("missing pixels")?)?;
        if rgb.is_empty()
            || width.checked_mul(height).and_then(|n| n.checked_mul(3)) != Some(rgb.len())
        {
            return Err("invalid chart dimensions".into());
        }
        Ok(Self { width, rgb })
    }

    fn rows(&self) -> impl Iterator<Item = &[u8]> {
        self.rgb.chunks_exact(self.width * 3)
    }
}

fn flags(rgb: &[u8; 3]) -> u8 {
    let (r, g, b) = (rgb[0] as i32, rgb[1] as i32, rgb[2] as i32);
    let (hi, lo) = (r.max(g).max(b), r.min(g).min(b));
    let range = hi - lo;
    // Integer thresholds are equivalent to strict saturation comparisons
    // with a positive epsilon in the denominator.
    let blue = range * 10 > hi && b > g + 8 && b > r + 18 && b > 75;
    let red = range * 20 > hi && r > b + 8 && r > g + 4 && r > 90;
    let green = range * 10 > hi && g > b + 10 && g > r + 6 && g > 85;
    let gray = (r - g).abs() < 12 && (g - b).abs() < 12 && (90..=190).contains(&r);
    let grid = range < 18 && lo > 145 && hi < 245;
    let dark = hi < 185 && range < 35;
    blue as u8
        | (red as u8) << 1
        | (green as u8) << 2
        | (gray as u8) << 3
        | (grid as u8) << 4
        | (dark as u8) << 5
}

pub fn scan(p: &Value) -> Result<Value, Error> {
    let image = Image::decode(p)?;
    let masks = image
        .rgb
        .as_chunks::<3>()
        .0
        .iter()
        .map(flags)
        .collect::<Vec<_>>();
    Ok(json!({"protocol":1, "masks":STANDARD.encode(masks)}))
}

// For RGB samples the exact median only needs 256 bins per channel.
fn median<'a>(pixels: impl Iterator<Item = &'a [u8; 3]>) -> Option<Color> {
    let mut bins = [[0usize; 256]; 3];
    let mut n = 0;
    for pixel in pixels {
        n += 1;
        for (channel, &value) in bins.iter_mut().zip(pixel) {
            channel[value as usize] += 1;
        }
    }
    if n == 0 {
        return None;
    }
    Some(bins.map(|counts| {
        let mut total = 0;
        let mut lower = None;
        for (v, count) in counts.iter().enumerate() {
            total += count;
            if total > (n - 1) / 2 && lower.is_none() {
                lower = Some(v);
            }
            if total > n / 2 {
                return (lower.unwrap() + v) as f64 / 2.0;
            }
        }
        unreachable!()
    }))
}

fn color(samples: &[&[u8; 3]]) -> Option<Color> {
    let mut bins = [0usize; 4096];
    for p in samples {
        let key = ((p[0] >> 4) as usize) * 256 + ((p[1] >> 4) as usize) * 16 + (p[2] >> 4) as usize;
        bins[key] += 1;
    }
    // First most frequent bin in lexicographic RGB order wins.
    let key = (0..4096).rev().max_by_key(|&i| bins[i]).unwrap();
    let center = [key >> 8, (key >> 4) & 15, key & 15].map(|v| v as f64 * 16.0 + 7.5);
    median(
        samples
            .iter()
            .copied()
            .filter(|p| (0..3).all(|c| (p[c] as f64 - center[c]).abs() < 24.0)),
    )
}

fn interior(strength: &[usize], center: f64, radius: f64) -> Range<usize> {
    let left = ((center - radius).round_ties_even() as usize).min(strength.len());
    let right = ((center + radius + 1.0).round_ties_even() as usize).min(strength.len());
    if left >= right {
        return left..left;
    }
    let threshold = (*strength[left..right].iter().max().unwrap())
        .div_ceil(2)
        .max(1);
    let mut best = f64::INFINITY;
    let middle = center.round_ties_even() as usize;
    let mut span = left.max(middle.saturating_sub(2))..right.min(middle.saturating_add(3));
    let mut i = left;
    while i < right {
        if strength[i] < threshold {
            i += 1;
            continue;
        }
        let start = i;
        while i < right && strength[i] >= threshold {
            i += 1;
        }
        let distance = ((start + i - 1) as f64 / 2.0 - center).abs();
        if i - start >= 3 && distance < best {
            best = distance;
            let trim = (i - start) / 5;
            span = start + trim..i - trim;
        }
    }
    span
}

fn sum(c: Color) -> f64 {
    c[0] + c[1] + c[2]
}

fn chroma(rgb: Color, bg: Color) -> (Color, f64) {
    let delta: Color = std::array::from_fn(|i| rgb[i] - bg[i]);
    let mean = sum(delta) / 3.0;
    let vector = delta.map(|v| v - mean);
    (vector, sum(vector.map(|v| v * v)).sqrt())
}

// Least-squares fits can invent a second colour to explain JPEG noise.
// Require hue evidence or a genuine boundary between two stack colours.
fn supported(rgb: &[Color], bg: &[Color], palette: Palette, profile: &[Color]) -> Palette {
    let mut keep = [false; 3];
    for ((&pixel, &base), &weights) in rgb.iter().zip(bg).zip(profile) {
        let total = sum(weights);
        if total <= 0.08 || sum(base) / 3.0 < 245.0 {
            continue;
        }
        let (hue, length) = chroma(pixel, base);
        let mut predicted = base;
        let mut best = -1.0f64;
        for (i, source) in palette.iter().enumerate() {
            let Some(color) = source else { continue };
            let (direction, norm) = chroma(*color, base);
            let cosine =
                sum(std::array::from_fn(|j| hue[j] * direction[j])) / (length * norm).max(1.0);
            best = best.max(cosine);
            keep[i] |= (cosine > 0.94 && length > 1.5 && norm > 20.0)
                || (norm < 20.0 && length < 12.0 && weights[i] > 0.08);
            for j in 0..3 {
                predicted[j] += weights[i] * (color[j] - base[j]);
            }
        }
        if best < 0.9 || (total < 0.95 && (0..3).all(|j| (pixel[j] - predicted[j]).abs() < 2.0)) {
            for i in 0..3 {
                keep[i] |= weights[i] / total >= 0.2;
            }
        }
    }
    std::array::from_fn(|i| palette[i].filter(|_| keep[i]))
}

fn measure(mut rows: Vec<Color>, bg: &[Color], max_gap: usize) -> Color {
    let mut start = None;
    let mut previous = None;
    for i in 0..rows.len() {
        if sum(rows[i]) <= 0.08 {
            continue;
        }
        let before = previous.unwrap_or(i);
        let distance = i - before;
        if start.is_none() || distance > max_gap + 1 {
            start = Some(i);
        } else if distance > 1 && bg[before + 1..i].iter().any(|&v| sum(v) / 3.0 < 245.0) {
            let origin = rows[before];
            let step: Color = std::array::from_fn(|c| (rows[i][c] - origin[c]) / distance as f64);
            for j in 1..distance {
                rows[before + j] = std::array::from_fn(|c| origin[c] + step[c] * j as f64);
            }
        }
        previous = Some(i);
    }
    // Only the final connected run can reach the baseline.
    let mut counts = [0.0; 3];
    if let (Some(first), Some(last)) = (start, previous) {
        if rows.len() - 1 - last <= max_gap {
            for row in &rows[first.saturating_sub(1)..(last + 2).min(rows.len())] {
                for i in 0..3 {
                    counts[i] += row[i];
                }
            }
        }
    }
    counts
}

#[derive(Deserialize)]
struct Geometry {
    left: usize,
    right: usize,
    first: f64,
    spacing: f64,
    radius: usize,
    count: usize,
    max_gap: usize,
    gray: bool,
}

pub fn bars(p: &Value) -> Result<Value, Error> {
    let image = Image::decode(p)?;
    let g: Geometry = serde_json::from_value(p["geometry"].clone())?;
    if g.left >= g.right
        || g.right > image.width
        || g.count > image.width
        || g.spacing <= 0.0
        || g.max_gap == usize::MAX
    {
        return Err("invalid plot geometry".into());
    }
    let mut bg = Vec::new();
    let mut strength = vec![0usize; image.width];
    let mut ink = Vec::with_capacity(image.rgb.len() / 3);
    for row in image.rows() {
        let base = median(row[g.left * 3..g.right * 3].as_chunks::<3>().0.iter()).unwrap();
        bg.push(base);
        for (x, pixel) in row.as_chunks::<3>().0.iter().enumerate() {
            let contrast = (0..3)
                .map(|i| (pixel[i] as f64 - base[i]).abs())
                .fold(0.0, f64::max);
            let mask = flags(pixel) & if g.gray { 15 } else { 7 };
            if mask != 0 && contrast > 25.0 {
                strength[x] += 1;
            }
            ink.push(if contrast > 35.0 { mask } else { 0 });
        }
    }
    let spans: Vec<_> = (0..g.count)
        .map(|i| interior(&strength, g.first + i as f64 * g.spacing, g.radius as f64))
        .collect();
    let mut samples = [Vec::new(), Vec::new(), Vec::new()];
    for (row, mask) in image.rows().zip(ink.chunks_exact(image.width)) {
        for span in &spans {
            for x in span.clone() {
                for (i, flag) in [1, 2, 12].into_iter().enumerate() {
                    if mask[x] & flag != 0 {
                        samples[i].push(&row.as_chunks::<3>().0[x]);
                    }
                }
            }
        }
    }
    let palette = samples.map(|pixels| color(&pixels));
    let mut counts = Vec::new();
    for span in spans {
        if span.is_empty() {
            counts.push([0.0; 3]);
            continue;
        }
        let mut pixels = Vec::with_capacity(bg.len() * span.len() * 3);
        let mut rgb = Vec::with_capacity(bg.len());
        for row in image.rows() {
            let stripe = &row[span.start * 3..span.end * 3];
            pixels.extend(stripe.iter().copied().map(f64::from));
            rgb.push(median(stripe.as_chunks::<3>().0.iter()).unwrap());
        }
        let profile = |colors| {
            let values = unmix_pixels(&pixels, bg.as_flattened(), span.len(), colors, true);
            values.as_chunks::<3>().0.to_vec()
        };
        let mut rows = profile(palette);
        let filtered = supported(&rgb, &bg, palette, &rows);
        if filtered != palette {
            rows = profile(filtered);
        }
        counts.push(measure(rows, &bg, g.max_gap));
    }
    Ok(json!({"protocol":1, "counts": counts}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn grid_repairs_do_not_attach_detached_speckles() {
        let mut bg = [[255.0; 3]; 10];
        bg[7] = [210.0; 3];
        let mut rows = vec![[0.0; 3]; 10];
        rows[0] = [0.0, 1.0, 0.0];
        rows[6] = [0.25, 0.0, 0.0];
        rows[8] = [0.75, 0.0, 0.0];
        assert_eq!(measure(rows.clone(), &bg, 3), [1.5, 0.0, 0.0]);
        bg[7] = [255.0; 3];
        assert_eq!(measure(rows, &bg, 3), [1.0, 0.0, 0.0]);
    }

    #[test]
    fn median_and_dominant_bin_are_deterministic() {
        let pixels = [[210, 110, 40], [90, 100, 145]];
        assert_eq!(median(pixels.iter()), Some([150., 105., 92.5]));
        assert_eq!(color(&[&pixels[0], &pixels[1]]), Some([90., 100., 145.]));
        assert_eq!(color(&[]), None);
    }

    #[test]
    fn invalid_frames_and_plot_bounds_are_rejected() {
        assert!(scan(&json!({"pixels":"", "width":0, "height":1})).is_err());
        assert!(bars(&json!({"pixels":"AAAA", "width":1, "height":1,
            "geometry":{"left":0,"right":2,"spacing":10,"first":1,"radius":1,
            "count":1,"max_gap":3,"gray":false}}))
        .is_err());
    }
}
