// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

//! The folders that a run writes into. A file under an output tree is never written or removed
//! through a symbolic link, which would reach a file outside the tree; and the default work
//! directory, which stands in a temporary folder that other users may share, is used only if it
//! is this user's and nobody else can write into it.

use std::fs;
use std::io;
use std::path::Path;

fn refused(what: String) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidInput, what)
}

/// Refuses `path` if it, the folder `root`, or a folder between the two is a symbolic link.
/// (`root` is taken as the caller spells it: what leads to it is not looked at.)
pub fn refuse_links(root: &Path, path: &Path) -> io::Result<()> {
    let below = path.strip_prefix(root).map_err(|_| {
        refused(format!(
            "{} is not under {}",
            path.display(),
            root.display()
        ))
    })?;
    let mut at = root.to_path_buf();
    let mut rest = below.components();
    loop {
        match fs::symlink_metadata(&at) {
            Ok(m) if m.file_type().is_symlink() => {
                return Err(refused(format!(
                    "{} is a symbolic link: agda2antt writes and removes nothing through one",
                    at.display()
                )));
            }
            Ok(_) => {}
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(()),
            Err(e) => return Err(e),
        }
        match rest.next() {
            Some(c) => at.push(c),
            None => return Ok(()),
        }
    }
}

/// Refuses a tree with a symbolic link anywhere in it, or that is one: asked before the first
/// file of a run is written or removed, so that a link does not stop a run half way. A tree that
/// is not there yet has none.
pub fn refuse_tree(root: &Path) -> io::Result<()> {
    refuse_links(root, root)?;
    if !root.is_dir() {
        return Ok(());
    }
    let mut folders = vec![root.to_path_buf()];
    while let Some(folder) = folders.pop() {
        for entry in fs::read_dir(folder)? {
            let entry = entry?;
            refuse_links(root, &entry.path())?;
            if entry.file_type()?.is_dir() {
                folders.push(entry.path());
            }
        }
    }
    Ok(())
}

/// Writes the file `path` of the tree `root`, with the folders that lead to it.
pub fn write(root: &Path, path: &Path, contents: impl AsRef<[u8]>) -> io::Result<()> {
    refuse_links(root, path)?;
    if let Some(dir) = path.parent() {
        fs::create_dir_all(dir)?;
    }
    fs::write(path, contents)
}

/// Makes `dir` for this user alone, or takes the one that is there if it is this user's and no
/// other user can write into it. (On Windows the temporary folder is each user's own.)
pub fn private_dir(dir: &Path) -> io::Result<()> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::{DirBuilderExt, MetadataExt};
        match fs::DirBuilder::new().mode(0o700).create(dir) {
            Err(e) if e.kind() != io::ErrorKind::AlreadyExists => return Err(e),
            _ => {}
        }
        let not_ours = || {
            refused(format!(
                "{} is not a folder of this user's alone: remove it, or name a work directory with --work",
                dir.display()
            ))
        };
        let m = fs::symlink_metadata(dir)?;
        if !m.is_dir() || m.mode() & 0o022 != 0 {
            return Err(not_ours());
        }
        // whose a file is that this run makes: the only way to this user's number without libc
        let probe = dir.join(format!(".owner-{}", std::process::id()));
        let made = fs::File::options()
            .write(true)
            .create_new(true)
            .open(&probe)
            .map_err(|_| not_ours())?;
        let ours = made.metadata()?.uid() == m.uid();
        fs::remove_file(&probe)?;
        if !ours {
            return Err(not_ours());
        }
    }
    #[cfg(not(unix))]
    fs::create_dir_all(dir)?;
    Ok(())
}

/// A new empty folder under the temporary one, for a test: it did not exist before, so nothing
/// in it was put there by someone else.
#[cfg(test)]
pub fn fresh_dir(name: &str) -> std::path::PathBuf {
    #[cfg_attr(not(unix), allow(unused_mut))]
    let mut builder = fs::DirBuilder::new();
    #[cfg(unix)]
    std::os::unix::fs::DirBuilderExt::mode(&mut builder, 0o700);
    for n in 0..1024 {
        let dir = std::env::temp_dir().join(format!("{name}-{}-{n}", std::process::id()));
        match builder.create(&dir) {
            Ok(()) => return dir,
            Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {}
            Err(e) => panic!("{}: {e}", dir.display()),
        }
    }
    panic!("no free folder for {name}");
}

#[cfg(all(test, unix))]
mod tests {
    use super::*;
    use std::os::unix::fs::{PermissionsExt, symlink};

    #[test]
    fn nothing_is_written_through_a_link() {
        let dir = fresh_dir("agda2antt-files");
        let (tree, outside) = (dir.join("src"), dir.join("outside"));
        fs::create_dir_all(&tree).unwrap();
        fs::create_dir_all(&outside).unwrap();
        fs::write(outside.join("A.antt"), "mine\n").unwrap();
        symlink(&outside, tree.join("Dir")).unwrap();
        symlink(outside.join("A.antt"), tree.join("A.antt")).unwrap();
        symlink(outside.join("missing"), tree.join("B.antt")).unwrap();
        for at in ["Dir/A.antt", "Dir/new/C.antt", "A.antt", "B.antt"] {
            assert!(write(&tree, &tree.join(at), "theirs\n").is_err(), "{at}");
        }
        symlink(&tree, dir.join("linked")).unwrap();
        assert!(write(&dir.join("linked"), &dir.join("linked/D.antt"), "").is_err());
        assert!(refuse_tree(&tree).is_err());
        write(&tree, &tree.join("E/F.antt"), "here\n").unwrap();
        assert_eq!(
            fs::read_to_string(outside.join("A.antt")).unwrap(),
            "mine\n"
        );
        assert!(!outside.join("missing").exists() && !outside.join("new").exists());
        let _ = fs::remove_dir_all(&dir);
    }

    /// The names of fresh_dir can be guessed: what already stands at one is passed over.
    #[test]
    fn a_test_s_folder_is_a_new_one() {
        let outside = fresh_dir("agda2antt-fresh-outside");
        let first = fresh_dir("agda2antt-fresh");
        let tried = first.clone();
        let name =
            |n: usize| tried.with_file_name(format!("agda2antt-fresh-{}-{n}", std::process::id()));
        assert_eq!(first, name(0));
        symlink(&outside, name(1)).unwrap();
        fs::write(name(2), "").unwrap();
        let next = fresh_dir("agda2antt-fresh");
        assert_eq!(next, name(3));
        assert!(fs::read_dir(&next).unwrap().next().is_none());
        for dir in [outside, first, next] {
            let _ = fs::remove_dir_all(dir);
        }
        let _ = fs::remove_file(name(1));
        let _ = fs::remove_file(name(2));
    }

    #[test]
    fn a_work_directory_that_others_can_write_is_refused() {
        let dir = fresh_dir("agda2antt-private");
        private_dir(&dir.join("new")).unwrap();
        private_dir(&dir.join("new")).unwrap();
        let mode = fs::metadata(dir.join("new")).unwrap().permissions().mode();
        assert_eq!(mode & 0o777, 0o700);
        fs::set_permissions(dir.join("new"), fs::Permissions::from_mode(0o777)).unwrap();
        assert!(private_dir(&dir.join("new")).is_err());
        symlink(&dir, dir.join("link")).unwrap();
        assert!(private_dir(&dir.join("link")).is_err());
        let _ = fs::remove_dir_all(&dir);
    }
}
