// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

//! `ui-pwa`: an installable web app, with its manifest and a service worker
//! that keeps it working offline.
//!
//! Owns: the web app manifest, the service worker's text, the version that
//! names its cache, and writing both into a site's folder. Never absorbs:
//! the pages themselves (`ui-server`), registering the worker in the page
//! and offering updates (`pwa.js` beside this crate), or serving files.
//!
//! The properties it keeps, tested in `tests.rs`:
//! - the version is a digest of every listed file's name and bytes, so a
//!   change to any one of them gives a new worker, which the browser installs
//!   beside the old one and `pwa.js` offers as an update;
//! - the worker caches every listed file when it installs, answers them from
//!   that cache, also a page asked for by its folder (`/` is `index.html`) or
//!   with a query, falls back to the shell page for a navigation it cannot
//!   fetch, and on activation deletes only the caches of its own older
//!   versions;
//! - a listed path that could reach outside the site's folder, by its name or
//!   through a link, or that would need escaping in a URL, is refused, and
//!   nothing is written;
//! - each file is written beside its place and then moved there, so a host
//!   never serves half a worker.

use std::fs;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};

use json::Value;

/// The worker's file name in the site's folder. Its folder is its scope.
pub const WORKER: &str = "sw.js";
/// The manifest's file name in the site's folder.
pub const MANIFEST: &str = "manifest.webmanifest";
/// Every cache the worker makes starts with this and the folder it serves
/// (its scope), so it deletes no other: caches belong to the whole origin.
pub const CACHE_PREFIX: &str = "ui-pwa-";

/// How the installed app is shown.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Display {
    /// A window of its own, without the browser's address bar.
    Standalone,
    /// The whole screen.
    Fullscreen,
    /// A window of its own with a few browser controls.
    MinimalUi,
    /// An ordinary browser tab.
    Browser,
}

impl Display {
    fn name(self) -> &'static str {
        match self {
            Display::Standalone => "standalone",
            Display::Fullscreen => "fullscreen",
            Display::MinimalUi => "minimal-ui",
            Display::Browser => "browser",
        }
    }
}

/// An icon the system shows for the installed app.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Icon {
    /// Its URL, relative to the manifest.
    pub src: String,
    /// Such as "192x192", or "any" for a vector image.
    pub sizes: String,
    /// Its media type, such as "image/png".
    pub kind: String,
}

/// The web app manifest: what the system needs to install the app.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Manifest {
    pub name: String,
    pub short_name: Option<String>,
    /// The page the installed app opens, relative to the manifest.
    pub start_url: String,
    /// The links that stay inside the app, relative to the manifest.
    pub scope: String,
    pub display: Display,
    pub theme_color: Option<String>,
    pub background_color: Option<String>,
    pub icons: Vec<Icon>,
}

impl Manifest {
    /// A standalone app named `name` that opens `./` and keeps every link
    /// under the manifest's folder.
    pub fn new(name: &str) -> Self {
        Manifest {
            name: name.to_owned(),
            short_name: None,
            start_url: "./".to_owned(),
            scope: "./".to_owned(),
            display: Display::Standalone,
            theme_color: None,
            background_color: None,
            icons: Vec::new(),
        }
    }

    /// The manifest as JSON. A field left as `None` is left out.
    pub fn to_json(&self) -> String {
        let text = |s: &str| Value::String(s.to_owned());
        let mut entries = vec![("name".to_owned(), text(&self.name))];
        if let Some(short) = &self.short_name {
            entries.push(("short_name".to_owned(), text(short)));
        }
        entries.push(("start_url".to_owned(), text(&self.start_url)));
        entries.push(("scope".to_owned(), text(&self.scope)));
        entries.push(("display".to_owned(), text(self.display.name())));
        if let Some(color) = &self.theme_color {
            entries.push(("theme_color".to_owned(), text(color)));
        }
        if let Some(color) = &self.background_color {
            entries.push(("background_color".to_owned(), text(color)));
        }
        if !self.icons.is_empty() {
            let icons = self
                .icons
                .iter()
                .map(|icon| {
                    Value::Object(vec![
                        ("src".to_owned(), text(&icon.src)),
                        ("sizes".to_owned(), text(&icon.sizes)),
                        ("type".to_owned(), text(&icon.kind)),
                    ])
                })
                .collect();
            entries.push(("icons".to_owned(), Value::Array(icons)));
        }
        json::encode(&Value::Object(entries))
    }
}

/// Why nothing was written.
#[derive(Debug, PartialEq, Eq)]
pub enum PwaError {
    /// No file was listed: a worker with nothing to cache keeps nothing offline.
    NoFiles,
    /// The shell page is not one of the listed files.
    ShellNotListed { shell: String },
    /// A path that is empty, absolute, climbs with `..`, or holds a character
    /// other than a letter, a digit or one of `-._~/`.
    BadPath { path: String },
    /// The same path listed twice.
    Twice { path: String },
    /// A listed file could not be read.
    Read { path: String, error: String },
    /// A file could not be written.
    Write { path: PathBuf, error: String },
}

/// Whether `path` names a file inside the site's folder that needs no
/// escaping in a URL.
pub fn plain_path(path: &str) -> bool {
    let safe = |c: char| c.is_ascii_alphanumeric() || matches!(c, '-' | '.' | '_' | '~' | '/');
    !path.is_empty()
        && path.chars().all(safe)
        && !path.starts_with('/')
        && path.split('/').all(|part| !part.is_empty() && part != "." && part != "..")
}

/// The version of a set of files: the first 16 hex digits of the SHA-256 of
/// each file's name and bytes in order, each preceded by its length, so no
/// two different sets read the same.
pub fn version(files: &[(String, Vec<u8>)]) -> String {
    let mut all = Vec::new();
    for (path, bytes) in files {
        all.extend_from_slice(&(path.len() as u64).to_le_bytes());
        all.extend_from_slice(path.as_bytes());
        all.extend_from_slice(&(bytes.len() as u64).to_le_bytes());
        all.extend_from_slice(bytes);
    }
    crypto::sha256(&all)[..8].iter().map(|b| format!("{b:02x}")).collect()
}

/// The worker's text for `version`, caching `files` (paths relative to the
/// worker) and answering a navigation it cannot fetch with `shell`. A
/// navigation to a folder gets the `index.html` of that folder, if it is one
/// of `files`, and a query in its address changes nothing.
pub fn worker(version: &str, files: &[String], shell: &str) -> String {
    let quoted = |s: &str| json::encode(&Value::String(s.to_owned()));
    let list = json::encode(&Value::Array(files.iter().map(|f| Value::String(format!("./{f}"))).collect()));
    format!(
        "// Written by ui-pwa. Do not edit: it is written again with each version.\n\
const OWN = {prefix} + self.registration.scope + \" \";\n\
const CACHE = OWN + {version};\n\
const FILES = {list};\n\
const SHELL = {shell};\n\
// The file of a page: `/docs/` is `/docs/index.html`, as a host reads it, and a query names no other file.\n\
const page = (url) => url.replace(/[?#].*/, \"\").replace(/\\/$/, \"/index.html\");\n\
// Some hosts send `/index.html` on to `/`, and a browser refuses such an answer for a page: a copy has no redirect.\n\
const plain = (kept) => kept?.redirected ? new Response(kept.body, kept) : kept;\n\
// A host may say `Vary: Origin`: a page and its script send other headers than the install did, for the same file.\n\
const ANY = {{ ignoreVary: true }};\n\
self.addEventListener(\"install\", (event) => {{\n\
  event.waitUntil(caches.open(CACHE).then((cache) =>\n\
    cache.addAll(FILES.map((file) => new Request(file, {{ cache: \"reload\" }})))));\n\
}});\n\
self.addEventListener(\"activate\", (event) => {{\n\
  event.waitUntil(caches.keys().then((keys) => Promise.all(keys\n\
    .filter((key) => key.startsWith(OWN) && key !== CACHE)\n\
    .map((key) => caches.delete(key)))).then(() => self.clients.claim()));\n\
}});\n\
self.addEventListener(\"message\", (event) => {{\n\
  if (event.data === \"ui-pwa:apply\") self.skipWaiting();\n\
}});\n\
self.addEventListener(\"fetch\", (event) => {{\n\
  const request = event.request;\n\
  if (request.method !== \"GET\" || new URL(request.url).origin !== self.location.origin) return;\n\
  event.respondWith(caches.open(CACHE).then(async (cache) => {{\n\
    const kept = await cache.match(request.mode === \"navigate\" ? page(request.url) : request, ANY);\n\
    if (kept) return request.mode === \"navigate\" ? plain(kept) : kept;\n\
    try {{\n\
      return await fetch(request);\n\
    }} catch (error) {{\n\
      const shell = request.mode === \"navigate\" && plain(await cache.match(SHELL, ANY));\n\
      if (shell) return shell;\n\
      throw error;\n\
    }}\n\
  }}));\n\
}});\n",
        version = quoted(version),
        shell = quoted(&format!("./{shell}")),
        prefix = quoted(CACHE_PREFIX),
    )
}

/// Write `manifest.webmanifest` and `sw.js` into `dir` for the listed
/// files (paths relative to `dir`), with `shell` the page a navigation gets
/// when the network is gone. Returns the two files written.
pub fn write(dir: &Path, manifest: &Manifest, shell: &str, files: &[&str]) -> Result<Vec<PathBuf>, PwaError> {
    if files.is_empty() {
        return Err(PwaError::NoFiles);
    }
    let mut read: Vec<(String, Vec<u8>)> = Vec::new();
    for &path in files {
        if !plain_path(path) || path == WORKER {
            return Err(PwaError::BadPath { path: path.to_owned() });
        }
        if read.iter().any(|(seen, _)| seen == path) {
            return Err(PwaError::Twice { path: path.to_owned() });
        }
        let bytes = read_inside(dir, path)?;
        read.push((path.to_owned(), bytes));
    }
    if !files.contains(&shell) {
        return Err(PwaError::ShellNotListed { shell: shell.to_owned() });
    }
    let manifest_text = manifest.to_json();
    // The manifest is cached too, and its bytes are part of the version.
    let mut versioned = read.clone();
    versioned.push((MANIFEST.to_owned(), manifest_text.clone().into_bytes()));
    let mut cached: Vec<String> = files.iter().map(|f| (*f).to_owned()).collect();
    if !files.contains(&MANIFEST) {
        cached.push(MANIFEST.to_owned());
    }
    let worker_text = worker(&version(&versioned), &cached, shell);
    let mut written = Vec::new();
    for (name, text) in [(MANIFEST, manifest_text), (WORKER, worker_text)] {
        let path = dir.join(name);
        put(&path, text.as_bytes())?;
        written.push(path);
    }
    Ok(written)
}

/// The bytes of the listed file `path` in the site's folder `dir`. A link in the
/// site may lead to another of its files, never out of it: the worker's version,
/// and with it what a visitor can learn, is made from these bytes.
fn read_inside(dir: &Path, path: &str) -> Result<Vec<u8>, PwaError> {
    let error = |e: std::io::Error| PwaError::Read { path: path.to_owned(), error: e.to_string() };
    let root = fs::canonicalize(dir).map_err(error)?;
    let real = fs::canonicalize(root.join(path)).map_err(error)?;
    if !real.starts_with(&root) {
        return Err(PwaError::BadPath { path: path.to_owned() });
    }
    #[cfg(windows)]
    let _held = pinned::hold(real.parent().unwrap_or(&root)).map_err(error)?;
    #[cfg(windows)]
    let mut file = pinned::open_here(&real).map_err(error)?;
    #[cfg(not(windows))]
    let mut open = fs::OpenOptions::new();
    #[cfg(not(windows))]
    open.read(true);
    // macOS: no link anywhere in the path, which is canonical and so has none (`O_NOFOLLOW_ANY`).
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        if cfg!(target_os = "macos") {
            open.custom_flags(0x2000_0000);
        }
    }
    #[cfg(not(windows))]
    let mut file = open.open(&real).map_err(error)?;
    // Who can write the folder can put a link there between the check and the
    // open: macOS refuses that above, and Linux, which can name what was opened, looks at it.
    #[cfg(target_os = "linux")]
    {
        use std::os::fd::AsRawFd;
        let held = fs::read_link(format!("/proc/self/fd/{}", file.as_raw_fd())).map_err(error)?;
        if !held.starts_with(&root) {
            return Err(PwaError::BadPath { path: path.to_owned() });
        }
    }
    let mut bytes = Vec::new();
    file.read_to_end(&mut bytes).map_err(error)?;
    Ok(bytes)
}

/// Windows has no open that refuses a link anywhere in a path. So the folder is held by a handle that
/// does not share deletion, which keeps it and each folder above it from being renamed or removed, and
/// then the path, a canonical one, is looked at again. An empty folder can still be made a junction
/// while it is held, so a file is looked at once more after it is opened: a folder with a file in it
/// cannot be made one.
#[cfg(windows)]
pub(crate) mod pinned {
    use std::fs::{self, File, OpenOptions};
    use std::io;
    use std::os::windows::fs::{MetadataExt, OpenOptionsExt};
    use std::path::Path;

    const SHARE_READ: u32 = 1;
    const SHARE_WRITE: u32 = 2;
    const OPEN_A_FOLDER: u32 = 0x0200_0000; // FILE_FLAG_BACKUP_SEMANTICS
    const OPEN_A_LINK_ITSELF: u32 = 0x0020_0000; // FILE_FLAG_OPEN_REPARSE_POINT
    const IS_A_LINK: u32 = 0x400; // FILE_ATTRIBUTE_REPARSE_POINT

    /// Holds the folder of the canonical path `folder` for as long as the handle lives.
    pub(crate) fn hold(folder: &Path) -> io::Result<File> {
        let held = OpenOptions::new()
            .read(true)
            .share_mode(SHARE_READ | SHARE_WRITE)
            .custom_flags(OPEN_A_FOLDER)
            .open(folder)?;
        there(folder)?;
        Ok(held)
    }

    /// Refuses a path that was canonical and no longer is.
    fn there(path: &Path) -> io::Result<()> {
        if fs::canonicalize(path)? == path {
            Ok(())
        } else {
            Err(refused())
        }
    }

    fn refused() -> io::Error {
        io::Error::new(io::ErrorKind::PermissionDenied, "a link leads elsewhere, perhaps outside")
    }

    /// Opens the file `source` for reading, in a held folder. A link there is refused.
    pub(crate) fn open_here(source: &Path) -> io::Result<File> {
        let file = OpenOptions::new()
            .read(true)
            .share_mode(SHARE_READ | SHARE_WRITE)
            .custom_flags(OPEN_A_LINK_ITSELF)
            .open(source)?;
        if file.metadata()?.file_attributes() & IS_A_LINK != 0 {
            return Err(refused());
        }
        there(source)?;
        Ok(file)
    }
}

/// Write `bytes` to a new file at `path`. What an earlier run left there goes first. A link there goes
/// itself and is not followed, and `create_new` opens nothing that is there.
fn write_new(path: &Path, bytes: &[u8]) -> std::io::Result<()> {
    match fs::remove_file(path) {
        Err(e) if e.kind() != std::io::ErrorKind::NotFound => return Err(e),
        _ => {}
    }
    fs::OpenOptions::new().write(true).create_new(true).open(path)?.write_all(bytes)
}

/// Write `bytes` beside `path` and move them into place.
fn put(path: &Path, bytes: &[u8]) -> Result<(), PwaError> {
    let error = |e: std::io::Error| PwaError::Write { path: path.to_path_buf(), error: e.to_string() };
    let mut beside = path.as_os_str().to_owned();
    beside.push(".partial");
    let beside = PathBuf::from(beside);
    write_new(&beside, bytes).map_err(error)?;
    fs::rename(&beside, path).map_err(|e| {
        let _ = fs::remove_file(&beside);
        error(e)
    })
}

#[cfg(test)]
mod tests;
