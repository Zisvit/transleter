use anyhow::{anyhow, Context, Result};
use std::collections::HashMap;
use std::process::Command;

pub struct Translator {
    pub src: String,
    pub dest: String,
    cache: HashMap<String, String>,
    pub mode: String,
}

impl Translator {
    pub fn new(src: String, dest: String) -> Self {
        let online = check_internet();
        let mode = if online { "online".to_string() } else { "offline-unavailable".to_string() };
        Self { src, dest, cache: HashMap::new(), mode }
    }

    pub fn translate_batch(&mut self, texts: &[String]) -> Vec<String> {
        let mut out = Vec::with_capacity(texts.len());
        let mut to_translate: Vec<(usize, String)> = Vec::new();
        out.resize(texts.len(), String::new());
        for (i, t) in texts.iter().enumerate() {
            let key = t.trim().to_lowercase();
            if let Some(v) = self.cache.get(&key) {
                out[i] = v.clone();
            } else {
                to_translate.push((i, t.clone()));
            }
        }
        if to_translate.is_empty() { return out; }

        // Try batch via separator
        let sep = "\n\u{200B}\n";
        let joined = to_translate.iter().map(|(_,t)| t.as_str()).collect::<Vec<_>>().join(sep);
        if let Ok(translated) = translate_google(&joined, &self.src, &self.dest) {
            let parts: Vec<String> = translated.split(sep).map(|s| s.trim().to_string()).collect();
            if parts.len() == to_translate.len() {
                for ((i, orig), tr) in to_translate.iter().zip(parts.into_iter()) {
                    self.cache.insert(orig.trim().to_lowercase(), tr.clone());
                    out[*i] = tr;
                }
                self.mode = "online".into();
                return out;
            }
        }
        // Fallback: one by one
        for (i, orig) in to_translate {
            let tr = translate_google(&orig, &self.src, &self.dest).unwrap_or_else(|_| "[ERR]".into());
            self.cache.insert(orig.trim().to_lowercase(), tr.clone());
            out[i] = tr;
        }
        out
    }
}

fn check_internet() -> bool {
    Command::new("curl")
        .args(["-s", "-m", "3", "-o", "/dev/null", "https://www.google.com"])
        .status().map(|s| s.success()).unwrap_or(false)
}

fn translate_google(text: &str, src: &str, dest: &str) -> Result<String> {
    if text.trim().is_empty() { return Ok(String::new()); }
    let url = format!(
        "https://translate.googleapis.com/translate_a/single?client=gtx&sl={}&tl={}&dt=t&q={}",
        urlenc(src), urlenc(dest), urlenc(text)
    );
    let out = Command::new("curl")
        .args(["-s", "-m", "10", "--get", &url])
        .output()
        .context("failed to run curl for translation")?;
    if !out.status.success() {
        return Err(anyhow!("curl translate failed: {}", out.status));
    }
    let body = String::from_utf8_lossy(&out.stdout).to_string();
    parse_google_response(&body).ok_or_else(|| anyhow!("failed to parse translation response"))
}

fn parse_google_response(body: &str) -> Option<String> {
    // Response is nested arrays: [[["translated","orig",null,null,...],...],null,"en",...]
    let v: serde_json::Value = serde_json::from_str(body).ok()?;
    let arr = v.get(0)?.as_array()?;
    let mut out = String::new();
    for item in arr {
        if let Some(s) = item.get(0).and_then(|x| x.as_str()) {
            out.push_str(s);
        }
    }
    if out.is_empty() { None } else { Some(out) }
}

fn urlenc(s: &str) -> String {
    let mut o = String::with_capacity(s.len());
    for b in s.bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => o.push(b as char),
            b' ' => o.push_str("%20"),
            _ => o.push_str(&format!("%{:02X}", b)),
        }
    }
    o
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn urlenc_basic() {
        assert_eq!(urlenc("hello world"), "hello%20world");
        assert_eq!(urlenc("a+b"), "a%2Bb");
    }
    #[test]
    fn parse_google() {
        let body = r#"[[["привет мир","hello world",null,null,10]],null,"en"]"#;
        assert_eq!(parse_google_response(body).as_deref(), Some("привет мир"));
    }
}
