// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

//! Where output goes. A project that somebody else made can hold a link in the
//! place of an output folder or of a file in it, and a write through it would
//! change the file that it leads to, which can be any file of yours. So a
//! command that writes for a project looks at the way first (`no_link`), and
//! writes each file under a name that it makes new (`write`).

use std::fs::{self, File, OpenOptions};
use std::io::{self, Write};
use std::path::{Component, Path, PathBuf};

/// How many names `write` tries for its new file.
const TRIES: u32 = 1000;

/// Refuses a link on the way to the folder `out`, as far as that way lies in
/// the folder `project` or in the current one. A way outside both is the
/// choice of whoever named it.
pub fn no_link(project: &Path, out: &Path) -> io::Result<()> {
    let project = if project.as_os_str().is_empty() { Path::new(".") } else { project };
    let bases = [fs::canonicalize(project)?, fs::canonicalize(std::env::current_dir()?)?];
    // One part after the other, as the system goes it: a link is followed, and `..` leaves the folder that
    // was reached. So a way that comes into a base by `..`, or by another name, is looked at there too.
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
        if is_link(&at) && bases.iter().any(|base| at != *base && at.starts_with(base)) {
            return Err(refused(&at));
        }
        // A part that is not there yet stays as it is named.
        if let Ok(real) = fs::canonicalize(&at) {
            at = real;
        }
    }
    Ok(())
}

/// On Windows this is true for a junction too.
fn is_link(path: &Path) -> bool {
    fs::symlink_metadata(path).is_ok_and(|about| about.file_type().is_symlink())
}

fn refused(at: &Path) -> io::Error {
    let why = format!("{} is a link, and writing there would change what it leads to: remove the link, or name that folder itself", at.display());
    io::Error::new(io::ErrorKind::InvalidInput, why)
}

/// Refuses a link among the parts of `rest`, a path below the folder `base`.
fn plain_folders(base: &Path, rest: &Path) -> io::Result<()> {
    let mut at = base.to_path_buf();
    for part in rest.components() {
        at.push(part);
        if is_link(&at) {
            return Err(refused(&at));
        }
    }
    Ok(())
}

/// Writes `bytes` to `name`, a path below the folder `out`, and makes the
/// folders between, none of which may be a link. The file is written beside
/// its place and then moved there: nobody sees half of it, and a link in its
/// place is replaced, never followed.
pub fn write(out: &Path, name: &Path, bytes: &[u8]) -> io::Result<()> {
    let folder = name.parent().unwrap_or(Path::new(""));
    plain_folders(out, folder)?;
    fs::create_dir_all(out.join(folder))?;
    let path = out.join(name);
    let (beside, mut file) = new_beside(&path)?;
    let written = file.write_all(bytes);
    drop(file);
    written.and_then(|()| fs::rename(&beside, &path)).inspect_err(|_| {
        let _ = fs::remove_file(&beside);
    })
}

/// A new file beside `path`. `create_new` opens nothing that is there already, and no link.
fn new_beside(path: &Path) -> io::Result<(PathBuf, File)> {
    for number in 0..TRIES {
        let mut beside = path.as_os_str().to_owned();
        beside.push(format!(".{}-{number}.partial", std::process::id()));
        match OpenOptions::new().write(true).create_new(true).open(&beside) {
            Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {}
            made => return made.map(|file| (PathBuf::from(beside), file)),
        }
    }
    Err(io::Error::new(io::ErrorKind::AlreadyExists, format!("{}: no free name beside it", path.display())))
}
