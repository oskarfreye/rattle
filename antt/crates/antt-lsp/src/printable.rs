// SPDX-License-Identifier: Apache-2.0

//! Text from a file, or a file's name, on its way to a terminal or a log: a control character in it could move the cursor,
//! write over what was said, or end a line.

use std::borrow::Cow;

/// Whether `c` is not written as it is: a control character, or one that turns the order in which text is drawn.
fn acts(c: char) -> bool {
    c != '\t'
        && (c.is_control()
            || matches!(c, '\u{61c}' | '\u{200e}' | '\u{200f}' | '\u{2028}'..='\u{202e}' | '\u{2066}'..='\u{2069}'))
}

fn escaped(text: &str, picked: impl Fn(char) -> bool) -> Cow<'_, str> {
    if !text.contains(&picked) {
        return Cow::Borrowed(text);
    }
    let piece = |c: char| match picked(c) {
        true => format!("\\u{{{:x}}}", u32::from(c)),
        false => c.to_string(),
    };
    Cow::Owned(text.chars().map(piece).collect())
}

/// `text` as one line.
pub(crate) fn line(text: &str) -> Cow<'_, str> {
    escaped(text, acts)
}

/// `text` as the lines that it has: only the line ends stay.
pub(crate) fn lines(text: &str) -> Cow<'_, str> {
    escaped(text, |c| c != '\n' && acts(c))
}

#[cfg(test)]
mod tests {
    #[test]
    fn what_acts_on_a_terminal_is_written_as_an_escape() {
        let said = "`-- \u{1b}[2J\u{9b}x\u{202e}\r`\n\té";
        assert_eq!(
            super::lines(said),
            "`-- \\u{1b}[2J\\u{9b}x\\u{202e}\\u{d}`\n\té"
        );
        assert_eq!(super::line("a\nb"), "a\\u{a}b");
    }
}
