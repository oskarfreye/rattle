// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

//! Reading a crate from the disk and writing its pages. Every decision is
//! made by `source` and `page`; this module only finds the files and
//! writes the output.

use std::collections::HashSet;
use std::fs::{self, OpenOptions};
use std::io::{self, Write};
use std::path::{Component, Path, PathBuf};

use crate::links::Links;
use crate::page;
use crate::search;
use crate::source::{self, Module};

/// The most modules one crate may have.
pub const MAX_MODULES: usize = 2000;

/// The largest source file read.
pub const MAX_FILE: u64 = 8 << 20;

/// The most that all source files of a crate may hold together. Each module is kept until the pages are
/// written, and links can give one large file any number of names.
pub const MAX_CRATE: u64 = 64 << 20;

/// A crate's name from its folder: the folder's name with `-` as `_`.
pub fn crate_name(dir: &Path) -> Result<String, String> {
    let name = dir
        .canonicalize()
        .map_err(|e| format!("{}: {e}", dir.display()))?
        .file_name()
        .map(|n| n.to_string_lossy().replace('-', "_"))
        .unwrap_or_default();
    if valid_ident(&name) { Ok(name) } else { Err(format!("{}: the folder's name is not a crate name", dir.display())) }
}

fn valid_ident(name: &str) -> bool {
    let mut chars = name.chars();
    chars.next().is_some_and(|c| c.is_ascii_alphabetic() || c == '_') && chars.all(|c| c.is_ascii_alphanumeric() || c == '_')
}

fn read(path: &Path) -> Result<String, String> {
    let size = fs::metadata(path).map_err(|e| format!("{}: {e}", path.display()))?.len();
    if size > MAX_FILE {
        return Err(format!("{}: larger than {MAX_FILE} bytes", path.display()));
    }
    fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))
}

/// The file of module `name` declared in `parent` (a file under `src`):
/// `NAME.rs` or `NAME/mod.rs` in the parent's own folder, which for
/// `lib.rs`, `main.rs` and `mod.rs` is the folder they are in, and for
/// `a.rs` is `a/`. Exactly one of the two must be there.
pub fn module_file(parent: &Path, name: &str) -> Result<PathBuf, String> {
    let folder = match parent.file_name().and_then(|n| n.to_str()) {
        Some("lib.rs" | "main.rs" | "mod.rs") => parent.parent().unwrap_or(Path::new(".")).to_path_buf(),
        _ => parent.with_extension(""),
    };
    let flat = folder.join(format!("{name}.rs"));
    let nested = folder.join(name).join("mod.rs");
    match (flat.is_file(), nested.is_file()) {
        (true, false) => Ok(flat),
        (false, true) => Ok(nested),
        (true, true) => Err(format!("module {name}: both {} and {} are there", flat.display(), nested.display())),
        (false, false) => Err(format!("module {name}: neither {} nor {} is there", flat.display(), nested.display())),
    }
}

/// Reads the crate in `dir` (`src/lib.rs`, else `src/main.rs`) and every
/// public module it reaches, each as its path and what it says.
pub fn read_crate(dir: &Path) -> Result<Vec<(Vec<String>, Module)>, String> {
    let src = dir.join("src");
    let root = [src.join("lib.rs"), src.join("main.rs")]
        .into_iter()
        .find(|p| p.is_file())
        .ok_or_else(|| format!("{}: no src/lib.rs or src/main.rs", dir.display()))?;
    let mut out = Vec::new();
    let mut todo = vec![(Vec::new(), root)];
    let mut declared = HashSet::new();
    let mut read_so_far = 0;
    while let Some((path, file)) = todo.pop() {
        if out.len() >= MAX_MODULES {
            return Err(format!("{}: more than {MAX_MODULES} modules", dir.display()));
        }
        let text = read(&file)?;
        read_so_far += text.len() as u64;
        if read_so_far > MAX_CRATE {
            return Err(format!("{}: more than {MAX_CRATE} bytes of source", dir.display()));
        }
        let module = source::parse(&text);
        for name in module.mods.iter().rev() {
            if !valid_ident(name) {
                return Err(format!("{}: module name {name} is not an identifier", file.display()));
            }
            let mut child = path.clone();
            child.push(name.clone());
            // `#[cfg]` can give a module twice, and it has one page.
            if !declared.insert(child.clone()) {
                continue;
            }
            todo.push((child, module_file(&file, name)?));
        }
        out.push((path, module));
    }
    Ok(out)
}

/// Writes the pages of the crate in `dir` and its search box to `out`, and
/// returns their file names. Every module is read and every page made before the first is
/// written, so a crate that can't be read leaves `out` as it was. `out`
/// may not be inside the crate's `src`, nor behind a link that came with the crate.
pub fn generate(dir: &Path, out: &Path) -> Result<Vec<String>, String> {
    let krate = crate_name(dir)?;
    let src = dir.join("src").canonicalize().map_err(|e| format!("{}: {e}", dir.join("src").display()))?;
    // Where the pages will really go, without links and `..`: what is checked and what is written is that place.
    let to = resolve(dir, out).map_err(|e| format!("{}: {e}", out.display()))?;
    if to.starts_with(&src) {
        return Err(format!("{}: the pages may not go inside the crate's src", out.display()));
    }
    let modules = read_crate(dir)?;
    let links = Links::new(&krate, &modules);
    let mut pages: Vec<(String, String)> =
        modules.iter().map(|(path, module)| (page::file_name(&krate, path), page::render(&krate, path, module, &links))).collect();
    pages.push((search::INDEX_FILE.to_string(), search::index(&krate, &modules)));
    pages.push((search::SCRIPT_FILE.to_string(), search::SCRIPT.to_string()));
    fs::create_dir_all(&to).map_err(|e| format!("{}: {e}", out.display()))?;
    for (name, text) in &pages {
        write(&to.join(name), text).map_err(|e| format!("{}: {e}", out.join(name).display()))?;
    }
    Ok(pages.into_iter().map(|(name, _)| name).collect())
}

/// Where `out` leads, one part after the other, as the system goes it: a link is followed, and `..` leaves
/// the folder that was reached. A link on a way that lies in the crate's folder `dir` or in the current one
/// is refused: the pages would be written where it leads. A way outside both is the choice of whoever named
/// it. (`stack/assets` has the same in `place`; this crate uses no other.)
fn resolve(dir: &Path, out: &Path) -> io::Result<PathBuf> {
    let bases = [fs::canonicalize(dir)?, fs::canonicalize(std::env::current_dir()?)?];
    let mut at = PathBuf::new();
    for part in std::path::absolute(out)?.components() {
        match part {
            // A drive's letter alone names the current folder there.
            Component::Prefix(_) => {
                at.push(part);
                continue;
            }
            Component::CurDir => continue,
            Component::ParentDir => {
                at.pop();
                continue;
            }
            _ => at.push(part),
        }
        // On Windows this is true for a junction too.
        let is_link = fs::symlink_metadata(&at).is_ok_and(|about| about.file_type().is_symlink());
        if is_link && bases.iter().any(|base| at != *base && at.starts_with(base)) {
            let why = format!("{} is a link, and writing there would change what it leads to: remove the link, or name that folder itself", at.display());
            return Err(io::Error::new(io::ErrorKind::InvalidInput, why));
        }
        // A part that is not there yet stays as it is named.
        if let Ok(real) = fs::canonicalize(&at) {
            at = real;
        }
    }
    Ok(at)
}

/// Writes `text` beside `path`, into a file that it makes new, and moves it there: a link in the place of
/// either is never followed.
fn write(path: &Path, text: &str) -> io::Result<()> {
    for number in 0..1000 {
        let mut beside = path.as_os_str().to_owned();
        beside.push(format!(".{}-{number}.partial", std::process::id()));
        let beside = PathBuf::from(beside);
        let mut file = match OpenOptions::new().write(true).create_new(true).open(&beside) {
            Err(e) if e.kind() == io::ErrorKind::AlreadyExists => continue,
            made => made?,
        };
        let written = file.write_all(text.as_bytes());
        drop(file);
        return written.and_then(|()| fs::rename(&beside, path)).inspect_err(|_| {
            let _ = fs::remove_file(&beside);
        });
    }
    Err(io::Error::new(io::ErrorKind::AlreadyExists, "no free name beside it"))
}
