// SPDX-License-Identifier: Apache-2.0

//! Reading a file that the caller was given by name. A name may lead to what has no end (a link to a device, or to a file that the
//! system makes up as it is read), and what is read stands in memory before any limit of the run is looked at.

use std::io::Read;
use std::path::Path;

/// The longest source or checked file that is read, in bytes.
pub const MOST_BYTES: u64 = 1 << 30;

/// The text of the file at `path`, as [`std::fs::read_to_string`] gives it, if it has at most `most` bytes.
pub fn text_of_at_most(path: impl AsRef<Path>, most: u64) -> std::io::Result<String> {
    // (held to the bound before it is taken as text: one that was cut off within a character is too long, and not ill-formed)
    String::from_utf8(bytes_of_at_most(path.as_ref(), most)?).map_err(|_| {
        std::io::Error::new(
            std::io::ErrorKind::InvalidData,
            "stream did not contain valid UTF-8",
        )
    })
}

/// [`text_of_at_most`] of [`MOST_BYTES`].
pub fn text(path: impl AsRef<Path>) -> std::io::Result<String> {
    text_of_at_most(path, MOST_BYTES)
}

/// The bytes of the file at `path`, as [`std::fs::read`] gives them, if there are at most [`MOST_BYTES`].
pub fn bytes(path: impl AsRef<Path>) -> std::io::Result<Vec<u8>> {
    bytes_of_at_most(path.as_ref(), MOST_BYTES)
}

fn bytes_of_at_most(path: &Path, most: u64) -> std::io::Result<Vec<u8>> {
    let mut file = std::fs::File::open(path)?;
    // (room for what the file says it has, so that the text is not moved as it grows)
    let said = file.metadata().map_or(0, |it| it.len().min(most));
    let mut bytes = Vec::new();
    bytes.try_reserve_exact(said as usize)?;
    (&mut file).take(most + 1).read_to_end(&mut bytes)?;
    held(bytes.len() as u64, most)?;
    Ok(bytes)
}

fn held(read: u64, most: u64) -> std::io::Result<()> {
    match read <= most {
        true => Ok(()),
        false => Err(std::io::Error::other(format!(
            "it has more than {most} bytes, and is not read"
        ))),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_file_is_read_up_to_the_bound_and_not_beyond() {
        let at = std::env::temp_dir().join(format!("antt-input-{}", std::process::id()));
        std::fs::write(&at, "abcdé").expect("written");
        assert_eq!(text_of_at_most(&at, 6).expect("read"), "abcdé");
        // (5 and 4 cut the last character)
        for most in [5, 4, 0] {
            let refused = text_of_at_most(&at, most)
                .expect_err("too long")
                .to_string();
            assert!(refused.contains("more than"), "{refused}");
        }
        std::fs::remove_file(&at).expect("removed");
    }

    /// The device has no end: the read stops at the bound.
    #[cfg(target_os = "linux")]
    #[test]
    fn what_has_no_end_is_refused() {
        let refused = text_of_at_most("/dev/zero", 1 << 16).expect_err("no end");
        assert!(refused.to_string().contains("more than"), "{refused}");
    }
}
