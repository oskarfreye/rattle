//! A local component registry: a directory of `.rs` files, one per component.
//!
//! The registry never uses a network. `list` names the components in a
//! directory, and `install` copies one into a project's `components` directory
//! without replacing an existing file.

use std::fs::{self, File};
#[cfg(not(windows))]
use std::fs::OpenOptions;
use std::io::{self, Read, Write};
use std::path::{Component, Path, PathBuf};

/// Lists the component names in `registry`, sorted by name.
///
/// A component is a regular `<name>.rs` file. Other files and directories are
/// ignored.
pub fn list(registry: &Path) -> io::Result<Vec<String>> {
    let mut names = Vec::new();
    for entry in fs::read_dir(registry).map_err(|error| at(registry, error))? {
        let entry = entry.map_err(|error| at(registry, error))?;
        let path = entry.path();
        let is_rust = match path.extension() {
            Some(extension) => extension == "rs",
            None => false,
        };
        if !path.is_file() || !is_rust {
            continue;
        }
        let Some(name) = path.file_stem().and_then(|name| name.to_str()) else {
            continue;
        };
        if valid_name(name) {
            names.push(name.to_string());
        }
    }
    names.sort();
    Ok(names)
}

/// Copies `name` from `registry` to `PROJECT/components/name.rs`.
///
/// The source is read before anything is written. Canonical paths keep the
/// source inside the registry and the destination inside the project, even
/// when a folder is a link, also when one becomes a link while this runs (on
/// Windows see [`pinned`] for what is left). An existing destination is refused, so installing
/// a component cannot overwrite local work.
pub fn install(registry: &Path, name: &str, project: &Path) -> io::Result<PathBuf> {
    if !valid_name(name) {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            format!("invalid component name {name:?}"),
        ));
    }

    let registry_root = canonical_path(registry)?;
    let source = registry_root.join(format!("{name}.rs"));
    let source = canonical_path(&source)?;
    contain(&source, &registry_root)?;
    let mut bytes = Vec::new();
    open_inside(&source, &registry_root)?.read_to_end(&mut bytes).map_err(|error| at(&source, error))?;

    fs::create_dir_all(project).map_err(|error| at(project, error))?;
    let project_root = canonical_path(project)?;
    let components = project.join("components");
    let components_root = match fs::symlink_metadata(&components) {
        Ok(_) => canonical_path(&components)?,
        Err(error) if error.kind() == io::ErrorKind::NotFound => {
            fs::create_dir_all(&components).map_err(|error| at(&components, error))?;
            canonical_path(&components)?
        }
        Err(error) => return Err(at(&components, error)),
    };
    contain(&components_root, &project_root)?;

    let file_name = format!("{name}.rs");
    let requested_destination = components.join(&file_name);
    let destination = match fs::canonicalize(&requested_destination) {
        Ok(path) => {
            contain(&path, &project_root)?;
            path
        }
        Err(error) if error.kind() == io::ErrorKind::NotFound => {
            // The parent is canonical and the final name is one Normal component.
            let path = components_root.join(&file_name);
            contain(&path, &project_root)?;
            path
        }
        Err(error) => return Err(at(&requested_destination, error)),
    };
    let mut file = create_inside(&destination, &project_root)?;
    file.write_all(&bytes).map_err(|error| at(&destination, error))?;
    Ok(requested_destination)
}

/// Opens `source`, a canonical path in `root`, and then asks what was opened:
/// who can write the tree can put a link there, or a linked folder above it,
/// between the check of the path and the open. Unix sees a link at the end of
/// the path; macOS opens none at all, and Linux, which can name what a handle
/// holds, sees one above it too.
#[cfg(not(windows))]
pub(crate) fn open_inside(source: &Path, root: &Path) -> io::Result<File> {
    let mut read = OpenOptions::new();
    read.read(true);
    #[cfg(unix)]
    no_links(&mut read);
    let file = read.open(source).map_err(|error| at(source, error))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        let held = file.metadata().map_err(|error| at(source, error))?;
        let named = fs::symlink_metadata(source).map_err(|error| at(source, error))?;
        if (held.dev(), held.ino()) != (named.dev(), named.ino()) {
            return Err(io::Error::new(
                io::ErrorKind::PermissionDenied,
                format!("{} is a link to what may be outside {}", source.display(), root.display()),
            ));
        }
    }
    #[cfg(target_os = "linux")]
    contain(&held_path(&file)?, root)?;
    #[cfg(not(unix))]
    let _ = root;
    Ok(file)
}

/// Creates the new file `destination`, whose folder was found to be in `root`.
/// On Linux the folder is opened first, looked at through that handle, and the
/// file is made through it too, so a link put in the folder's place afterwards
/// changes nothing. macOS refuses a link in the path as it opens.
#[cfg(not(windows))]
pub(crate) fn create_inside(destination: &Path, root: &Path) -> io::Result<File> {
    let mut create = OpenOptions::new();
    create.write(true).create_new(true);
    #[cfg(unix)]
    no_links(&mut create);
    #[cfg(target_os = "linux")]
    if let (Some(folder), Some(name)) = (destination.parent(), destination.file_name()) {
        use std::os::fd::AsRawFd;
        let held = File::open(folder).map_err(|error| at(folder, error))?;
        contain(&held_path(&held)?, root)?;
        let through = PathBuf::from(format!("/proc/self/fd/{}", held.as_raw_fd())).join(name);
        return create.open(through).map_err(|error| at(destination, error));
    }
    #[cfg(not(target_os = "linux"))]
    let _ = root;
    create.open(destination).map_err(|error| at(destination, error))
}

/// [`open_inside`] on Windows: see [`pinned`].
#[cfg(windows)]
pub(crate) fn open_inside(source: &Path, root: &Path) -> io::Result<File> {
    let folder = source.parent().unwrap_or(root);
    contain(folder, root)?;
    let _held = pinned::hold(folder).map_err(|error| at(folder, error))?;
    pinned::open_here(source).map_err(|error| at(source, error))
}

/// [`create_inside`] on Windows: see [`pinned`].
#[cfg(windows)]
pub(crate) fn create_inside(destination: &Path, root: &Path) -> io::Result<File> {
    let folder = destination.parent().unwrap_or(root);
    contain(folder, root)?;
    let _held = pinned::hold(folder).map_err(|error| at(folder, error))?;
    pinned::create_here(destination).map_err(|error| at(destination, error))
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

    /// Makes the new file `destination` in a held folder. What landed elsewhere is taken away, unwritten.
    pub(crate) fn create_here(destination: &Path) -> io::Result<File> {
        let file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .share_mode(SHARE_READ)
            .custom_flags(OPEN_A_LINK_ITSELF)
            .open(destination)?;
        if let Err(error) = there(destination) {
            drop(file);
            let _ = fs::remove_file(destination);
            return Err(error);
        }
        Ok(file)
    }
}

/// On macOS the open itself refuses a link anywhere in the path, which is a
/// canonical one and so has none (`O_NOFOLLOW_ANY`, since macOS 11).
#[cfg(unix)]
fn no_links(options: &mut OpenOptions) {
    use std::os::unix::fs::OpenOptionsExt;
    if cfg!(target_os = "macos") {
        options.custom_flags(0x2000_0000);
    }
}

/// Where the file that `file` holds is now.
#[cfg(target_os = "linux")]
fn held_path(file: &File) -> io::Result<PathBuf> {
    use std::os::fd::AsRawFd;
    let link = PathBuf::from(format!("/proc/self/fd/{}", file.as_raw_fd()));
    fs::read_link(&link).map_err(|error| at(&link, error))
}

/// Canonicalizes a path and keeps its path in any error.
fn canonical_path(path: &Path) -> io::Result<PathBuf> {
    fs::canonicalize(path).map_err(|error| at(path, error))
}

/// Refuses a canonical path outside its canonical root.
fn contain(path: &Path, root: &Path) -> io::Result<()> {
    if path.starts_with(root) {
        Ok(())
    } else {
        Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            format!("{} is outside {}", path.display(), root.display()),
        ))
    }
}

/// A component name is one normal file name, not a path or a Windows prefix.
fn valid_name(name: &str) -> bool {
    if name.is_empty()
        || name == "."
        || name == ".."
        || name.contains(':')
        || name.contains('/')
        || name.contains('\\')
    {
        return false;
    }
    let mut components = Path::new(name).components();
    matches!(components.next(), Some(Component::Normal(_))) && components.next().is_none()
}

/// Keeps the path in an I/O error, so the CLI can tell what was refused.
fn at(path: &Path, error: io::Error) -> io::Error {
    io::Error::new(error.kind(), format!("{}: {error}", path.display()))
}
