//! `http3`: HTTP/3 for the Rattle back end.
//!
//! QUIC version 1 packets and loss recovery (`quic`, RFCs 9000, 9001 and
//! 9002), a server connection through the first ClientHello (`conn`) and
//! what HTTP/3 puts on streams. That includes frames and stream types
//! (`frame`), `settings`, compressed fields (`qpack`, RFC 9204) and the
//! rules on requests and responses (`message`, RFC 9114). Completing the
//! handshake and carrying streams on the connection are still to come.
//!
//! All of it is pure: no sockets, no clocks, no threads and no `unsafe`. Like
//! the rest of `stack/`, these files use Rattle's Rust dialect (`.rs`), so
//! `rustc` builds them today; contracts come when moved to `.rt`.

pub mod conn;
pub mod error;
pub mod frame;
pub mod message;
pub mod qpack;
pub mod quic;
pub mod settings;

#[cfg(test)]
mod rfc9001_vectors;
#[cfg(test)]
mod tests;
