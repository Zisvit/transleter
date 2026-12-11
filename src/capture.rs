use anyhow::{anyhow, Context, Result};
use image::DynamicImage;
use std::path::{Path, PathBuf};
use std::process::Command;
use tempfile::TempDir;

#[derive(Debug, Clone)]
pub enum CaptureMethod {
    Grim,
    Spectacle,
    Scrot,
    Import,
    GnomeScreenshot,
}

impl CaptureMethod {
    pub fn as_str(&self) -> &'static str {
        match self {
            CaptureMethod::Grim => "grim",
            CaptureMethod::Spectacle => "spectacle",
            CaptureMethod::Scrot => "scrot",
            CaptureMethod::Import => "import",
            CaptureMethod::GnomeScreenshot => "gnome-screenshot",
        }
    }
}

pub struct ScreenCapture {
    _tmp: TempDir,
    path: PathBuf,
    pub method: CaptureMethod,
    pub session_type: String,
}

impl ScreenCapture {
    pub fn new() -> Result<Self> {
        let tmp = tempfile::tempdir().context("create temp dir for capture")?;
        let path = tmp.path().join("screen.png");
        let session_type = std::env::var("XDG_SESSION_TYPE").unwrap_or_else(|_| "x11".into());
        let method = detect_method(&session_type, &path);
        Ok(Self { _tmp: tmp, path, method, session_type })
    }

    pub fn grab(&self) -> Result<DynamicImage> {
        let status = match self.method {
            CaptureMethod::Grim => Command::new("grim").arg(&self.path).status(),
            CaptureMethod::Spectacle => Command::new("spectacle")
                .args(["--background", "--nonotify", "--fullscreen", "-o"]) 
                .arg(&self.path).status(),
            CaptureMethod::Scrot => Command::new("scrot").arg("-o").arg(&self.path).status(),
            CaptureMethod::Import => Command::new("import").args(["-window", "root"]).arg(&self.path).status(),
            CaptureMethod::GnomeScreenshot => Command::new("gnome-screenshot").args(["-f"]).arg(&self.path).status(),
        };
        let status = status.with_context(|| format!("failed to run {}", self.method.as_str()))?;
        if !status.success() {
            return Err(anyhow!("{} exited with {}", self.method.as_str(), status));
        }
        let img = image::open(&self.path).with_context(|| format!("failed to open captured image {}", self.path.display()))?;
        Ok(img)
    }
}

fn can_run(cmd: &str, args: &[&str], out: &Path) -> bool {
    Command::new(cmd).args(args).arg(out).status().map(|s| s.success()).unwrap_or(false)
}

fn detect_method(session_type: &str, probe_path: &Path) -> CaptureMethod {
    if session_type == "wayland" {
        if Command::new("grim").arg("--version").output().is_ok() { return CaptureMethod::Grim; }
        if Command::new("spectacle").arg("--version").output().is_ok() { return CaptureMethod::Spectacle; }
        if Command::new("gnome-screenshot").arg("--version").output().is_ok() { return CaptureMethod::GnomeScreenshot; }
    }
    // X11 / fallback
    if can_run("scrot", &["-o"], probe_path) { return CaptureMethod::Scrot; }
    if Command::new("import").arg("-version").output().is_ok() { return CaptureMethod::Import; }
    if Command::new("spectacle").arg("--version").output().is_ok() { return CaptureMethod::Spectacle; }
    if Command::new("grim").arg("--version").output().is_ok() { return CaptureMethod::Grim; }
    CaptureMethod::Scrot
}
