// Copyright 2026 The Rattle contributors
// SPDX-License-Identifier: Apache-2.0

//! `r#try!` as a crate of an older edition writes it: an error goes out through `From`.

struct Wide(u32);

impl From<u8> for Wide {
    fn from(code: u8) -> Wide {
        Wide(code as u32 + 1000)
    }
}

fn digit(c: u8) -> Result<u8, u8> {
    if c >= b'0' && c <= b'9' { Ok(c - b'0') } else { Err(c) }
}

fn number(text: &[u8]) -> Result<u32, Wide> {
    let mut value = 0;
    for &c in text {
        value = value * 10 + r#try!(digit(c),) as u32;
    }
    Ok(value)
}

fn main() {
    for text in [&b"407"[..], b"4x7"] {
        match number(text) {
            Ok(value) => println!("{value}"),
            Err(error) => println!("error {}", error.0),
        }
    }
}
