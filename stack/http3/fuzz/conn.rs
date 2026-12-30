// Copyright 2026 Rattle Foundation contributors
// SPDX-License-Identifier: Apache-2.0

//! A libFuzzer target for one server connection (`http3::conn`). See `run.sh`.
//! The input is a list of packets: a head of 5 bytes, then a payload. They are
//! sealed with the client's Initial keys, which anyone who sends the first packet
//! has, so that the fuzzer gets past the tag.

#![no_main]

use http3::conn::ServerConnection;
use http3::quic::Side;
use http3::quic::frame::{self, Frame};
use http3::quic::header::{self, Header, Kind, Packet};
use http3::quic::protect;

const ORIGINAL: &[u8] = b"original";
const LOCAL: &[u8] = b"server";
/// The source ID that the ClientHello of RFC 9001 Appendix A.2 names.
const PEER: &[u8] = &[0x83, 0x94, 0xc8, 0xf0, 0x3e, 0x51, 0x57, 0x08];

#[unsafe(no_mangle)]
pub extern "C" fn LLVMFuzzerTestOneInput(data: *const u8, size: usize) -> i32 {
    // SAFETY: libFuzzer gives `size` readable bytes at `data`, or a size of 0.
    let mut input = if size == 0 { &[][..] } else { unsafe { std::slice::from_raw_parts(data, size) } };
    let (client, server) = protect::initial_keys(ORIGINAL);
    let mut c = ServerConnection::new(ORIGINAL, LOCAL, 1000).unwrap();
    let (mut now, mut number, mut sent) = (0, 0u64, 0u64);
    let (mut received, mut sent_bytes) = (0, 0);
    let (mut handed, mut datagram) = (false, Vec::new());
    while let [flags, step, late, high, low, rest @ ..] = input {
        let (payload, next) = rest.split_at(rest.len().min(((*high as usize) << 8 | *low as usize) % 1500));
        input = next;
        // Bits 0 and 1: the length of the number. 2: to our ID. 3: an older number.
        // 4: another source ID. 5: a wrong tag. 6: a Handshake packet. 7: another packet follows in this datagram.
        number = if flags & 8 == 0 { number + *step as u64 } else { number.saturating_sub(*step as u64) };
        let number_len = (flags & 3) as usize + 1;
        let dcid = if flags & 4 == 0 { ORIGINAL } else { LOCAL }.to_vec();
        let scid = if flags & 16 == 0 { PEER } else { LOCAL }.to_vec();
        let header = if flags & 64 == 0 {
            Header::Initial { dcid, scid, token: Vec::new() }
        } else {
            Header::Handshake { dcid, scid }
        };
        if let Ok(mut packet) = client.seal(&header, number, number_len, payload) {
            if flags & 32 != 0 {
                *packet.last_mut().unwrap() ^= 1;
            }
            datagram.extend(packet);
        }
        if flags & 128 != 0 && !input.is_empty() {
            continue;
        }
        if datagram.len() < 1200 {
            datagram.resize(1200, 0);
        }
        now += *late as u64 / 16;
        let was_over = c.end().is_some();
        let output = c.receive(&datagram, now);
        received += datagram.len();
        datagram.clear();
        assert!(!was_over || output.datagram.is_none() && output.hello.is_none());
        if let Some(hello) = output.hello {
            assert!(!handed && c.end().is_none() && output.datagram.is_some());
            assert!(hello.message.as_bytes().len() <= 16 * 1024);
            handed = true;
        }
        if let Some(reply) = output.datagram {
            sent += 1;
            sent_bytes += reply.len();
            assert!(sent_bytes <= 3 * received);
            let (Packet::Protected(h), len) = header::read(&reply, 0).unwrap() else { panic!("not an Initial") };
            assert!(len == reply.len() && h.kind == Kind::Initial);
            let unmasked = server.unmask(&reply, h.number_at).unwrap();
            let opened = server.open(&reply, &unmasked, sent.checked_sub(2)).unwrap();
            assert_eq!(opened.number, sent - 1);
            let frames = frame::decode_all(&opened.payload, Kind::Initial, Side::Server).unwrap();
            match &frames[..] {
                [Frame::Ack { ranges, .. }] => assert!(ranges.len() <= 64 && c.end().is_none()),
                [Frame::Close { .. }] => assert!(c.end().is_some()),
                other => panic!("{other:?}"),
            }
        }
        assert_eq!(c.timer().is_some(), c.end().is_none());
    }
    0
}
