use anyhow::{Context, Result};
use regex::Regex;
use std::path::Path;
use std::process::Command;

#[derive(Debug, Clone, serde::Serialize)]
pub struct TextBlock {
    pub text: String,
    pub x1: i32,
    pub y1: i32,
    pub x2: i32,
    pub y2: i32,
    pub conf: f32,
}

impl TextBlock {
    pub fn height(&self) -> i32 { (self.y2 - self.y1).max(1) }
}

pub fn extract_words(image_path: &Path, lang: &str) -> Result<Vec<TextBlock>> {
    let mut words = Vec::new();
    let mut seen = std::collections::HashSet::new();
    for psm in ["6", "3"] {
        let out = Command::new("tesseract")
            .arg(image_path)
            .arg("stdout")
            .arg("-l").arg(lang)
            .arg("--psm").arg(psm)
            .arg("tsv")
            .output()
            .context("failed to run tesseract")?;
        if !out.status.success() {
            // tesseract may fail for some psm/lang; keep going
            continue;
        }
        let text = String::from_utf8_lossy(&out.stdout);
        parse_tsv(&text, &mut words, &mut seen);
    }
    Ok(words)
}

fn parse_tsv(tsv: &str, words: &mut Vec<TextBlock>, seen: &mut std::collections::HashSet<(i32,i32,String)>) {
    let mut lines = tsv.lines();
    let header = match lines.next() { Some(h) => h, None => return };
    let cols: Vec<&str> = header.split('\t').collect();
    let idx = |name: &str| cols.iter().position(|c| *c == name);
    let (ileft,itop,iw,ih,iconf,itext) = match (idx("left"),idx("top"),idx("width"),idx("height"),idx("conf"),idx("text")) {
        (Some(a),Some(b),Some(c),Some(d),Some(e),Some(f)) => (a,b,c,d,e,f),
        _ => return,
    };
    for line in lines {
        let parts: Vec<&str> = line.split('\t').collect();
        if parts.len() <= itext { continue; }
        let text = parts[itext].trim();
        if text.is_empty() { continue; }
        let conf: f32 = parts.get(iconf).and_then(|v| v.parse().ok()).unwrap_or(-1.0);
        if conf < 10.0 { continue; }
        let left: i32 = parts.get(ileft).and_then(|v| v.parse().ok()).unwrap_or(0);
        let top: i32 = parts.get(itop).and_then(|v| v.parse().ok()).unwrap_or(0);
        let width: i32 = parts.get(iw).and_then(|v| v.parse().ok()).unwrap_or(0);
        let height: i32 = parts.get(ih).and_then(|v| v.parse().ok()).unwrap_or(0);
        if width < 5 || height < 8 { continue; }
        let key = (left/10, top/10, text.to_lowercase());
        if !seen.insert(key) { continue; }
        words.push(TextBlock { text: text.to_string(), x1:left, y1:top, x2:left+width, y2:top+height, conf });
    }
}

pub fn group_words_to_lines(mut words: Vec<TextBlock>) -> Vec<TextBlock> {
    if words.is_empty() { return vec![]; }
    words.sort_by_key(|w| (w.y1, w.x1));
    let mut lines: Vec<Vec<TextBlock>> = vec![vec![words.remove(0)]];
    for w in words {
        let prev = lines.last().unwrap().last().unwrap();
        let prev_cy = (prev.y1 + prev.y2) as f32 / 2.0;
        let cur_cy = (w.y1 + w.y2) as f32 / 2.0;
        let prev_h = (prev.y2 - prev.y1) as f32;
        if (cur_cy - prev_cy).abs() < prev_h * 0.6 {
            lines.last_mut().unwrap().push(w);
        } else {
            lines.push(vec![w]);
        }
    }
    lines.into_iter().map(|mut lw| {
        lw.sort_by_key(|w| w.x1);
        let x1 = lw.iter().map(|w| w.x1).min().unwrap_or(0);
        let y1 = lw.iter().map(|w| w.y1).min().unwrap_or(0);
        let x2 = lw.iter().map(|w| w.x2).max().unwrap_or(0);
        let y2 = lw.iter().map(|w| w.y2).max().unwrap_or(0);
        let text = lw.iter().map(|w| w.text.as_str()).collect::<Vec<_>>().join(" ");
        let conf = lw.iter().map(|w| w.conf).sum::<f32>() / (lw.len() as f32);
        TextBlock { text, x1, y1, x2, y2, conf }
    }).collect()
}

pub fn is_translatable(text: &str) -> bool {
    let re = Regex::new(r"[A-Za-z]{2,}").unwrap();
    re.is_match(text)
}
