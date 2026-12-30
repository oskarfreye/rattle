//! Server side of the Initial packet number space, through the first ClientHello.
//! The caller supplies datagrams from one address and monotone times in microseconds.
//! There is no address validation, TLS flight, key change or application data yet.

use crate::quic::error::{Discard, ErrorCode, TransportError};
use crate::quic::frame::{self, Frame};
use crate::quic::header::{self, Header, Kind, Packet, TAG_LEN};
use crate::quic::params::{self, Params};
use crate::quic::protect::{self, Keys, OpenError};
use crate::quic::{MAX_CONNECTION_ID, Side};
use std::collections::BTreeSet;
use tls::AlertDescription;
use tls::handshake::{HEADER_LEN, Message, MessageReader};

#[cfg(test)]
mod tests;

// One ClientHello, including its header. At most one fragment of this size goes to TLS.
const MAX_CRYPTO: usize = 16 * 1024;
const QUIC_TRANSPORT_PARAMETERS: u16 = 0x39;
// Initial packets use AES-128-GCM. RFC 9001 section 6.6 counts seals per key and
// failed authentications over the whole connection, even across a key change.
const MAX_SEALED: u64 = 1 << 23;
const MAX_FAILED: u64 = 1 << 52;

/// Input for TLS, handed on once, without a TLS record header.
#[derive(Debug)]
pub struct Hello {
    pub message: Message,
    /// Only the client's Finished can confirm these. No code here installs them.
    pub unconfirmed_params: Params,
}

#[derive(Debug, Default)]
pub struct Output {
    /// An Initial containing an ACK or a transport close, if one is due.
    pub datagram: Option<Vec<u8>>,
    pub hello: Option<Hello>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum End {
    Timeout,
    Peer(ErrorCode),
    Local(TransportError),
}

/// A single QUIC v1 Initial exchange on an unvalidated path. The caller routes
/// one peer address here and keeps the returned ClientHello for the TLS handshake.
pub struct ServerConnection {
    original: Vec<u8>,
    local: Vec<u8>,
    peer: Option<Vec<u8>>,
    client: Keys,
    server: Keys,
    received: BTreeSet<u64>,
    sent: u64,
    failed: u64,
    credit: u64,
    crypto: Crypto,
    deadline: u64,
    end: Option<End>,
}

fn error(code: ErrorCode, frame_type: u64) -> TransportError {
    TransportError { code, frame_type }
}

impl ServerConnection {
    /// No Retry. The client chose the original destination ID. The caller supplies
    /// the server's source ID and an absolute deadline for the Initial exchange.
    pub fn new(original: &[u8], local: &[u8], deadline: u64) -> Option<Self> {
        if !(8..=MAX_CONNECTION_ID).contains(&original.len()) || local.len() > MAX_CONNECTION_ID {
            return None;
        }
        let (client, server) = protect::initial_keys(original);
        Some(Self {
            original: original.to_vec(),
            local: local.to_vec(),
            peer: None,
            client,
            server,
            received: BTreeSet::new(),
            sent: 0,
            failed: 0,
            credit: 0,
            crypto: Crypto::new(),
            deadline,
            end: None,
        })
    }

    /// The next time to call on_timeout. None once this connection has ended.
    pub fn timer(&self) -> Option<u64> {
        self.end.is_none().then_some(self.deadline)
    }

    pub fn end(&self) -> Option<End> {
        self.end
    }

    pub fn on_timeout(&mut self, now: u64) {
        if self.end.is_none() && now >= self.deadline {
            self.end = Some(End::Timeout);
        }
    }

    /// Process one UDP payload, including any coalesced Initial packets. Hand a
    /// ClientHello to the caller only if the entire datagram leaves us open.
    pub fn receive(&mut self, datagram: &[u8], now: u64) -> Output {
        self.on_timeout(now);
        // RFC 9000 section 14.1: the minimum is on the datagram, not each packet.
        if self.end.is_some() || !(1200..=65_527).contains(&datagram.len()) {
            return Output::default();
        }
        let (frame, hello) = match self.process(datagram) {
            Ok((false, _)) => return Output::default(),
            Ok((true, hello)) => (self.ack(), hello),
            Err(e) => {
                self.end = Some(End::Local(e));
                if e.code == ErrorCode::AEAD_LIMIT_REACHED {
                    return Output::default();
                }
                (Frame::Close { code: e.code, frame_type: e.frame_type, reason: Vec::new() }, None)
            }
        };
        match self.send(frame) {
            Ok(datagram) => Output { datagram, hello },
            Err(e) => {
                self.end = Some(End::Local(e));
                Output::default()
            }
        }
    }

    fn process(&mut self, datagram: &[u8]) -> Result<(bool, Option<Hello>), TransportError> {
        let mut counted = false;
        let mut ack = false;
        for (packet, range) in header::split(datagram, self.local.len()) {
            let Packet::Protected(h) = packet else { continue };
            if h.kind != Kind::Initial
                || (h.dcid != self.original && (self.sent == 0 || h.dcid != self.local))
                || self.peer.as_ref().is_some_and(|peer| *peer != h.scid)
            {
                continue;
            }
            // Count an attributed datagram once, including any coalesced packets (section 8.1).
            if !counted {
                self.credit = self.credit.saturating_add(3 * datagram.len() as u64);
                counted = true;
            }
            let bytes = &datagram[range];
            let Ok(unmasked) = self.client.unmask(bytes, h.number_at) else { continue };
            let opened = match self.client.open(bytes, &unmasked, self.received.last().copied()) {
                Err(OpenError::Discard(why)) => {
                    if why == Discard::Forged {
                        self.failed += 1;
                        if self.failed > MAX_FAILED {
                            return Err(error(ErrorCode::AEAD_LIMIT_REACHED, 0));
                        }
                    }
                    continue;
                }
                Err(OpenError::Close(e)) => Err(e),
                Ok(opened) => Ok(opened),
            };
            // Only a packet that opened can choose the destination of a reply.
            self.peer.get_or_insert(h.scid);
            let opened = opened?;
            // Forget the lowest numbers first and never accept one again below the window.
            if !self.received.insert(opened.number) {
                continue;
            }
            if self.received.len() > 64 && self.received.pop_first() == Some(opened.number) {
                continue;
            }
            for frame in frame::decode_all(&opened.payload, Kind::Initial, Side::Client)? {
                ack |= frame.is_ack_eliciting();
                match frame {
                    Frame::Crypto { offset, data } => self.crypto.insert(offset, &data)?,
                    Frame::Ack { ref ranges, .. } => {
                        // Only ACKs have gone out. No data waits for recovery.
                        if ranges.iter().any(|&(_, high)| high >= self.sent) {
                            return Err(error(ErrorCode::PROTOCOL_VIOLATION, frame.kind()));
                        }
                    }
                    Frame::Close { code, .. } => {
                        self.end = Some(End::Peer(code));
                        return Ok((false, None));
                    }
                    _ => {}
                }
            }
        }
        if !ack {
            return Ok((false, None));
        }
        let peer = self.peer.as_deref().ok_or(error(ErrorCode::INTERNAL_ERROR, 0))?;
        Ok((true, self.crypto.read(peer)?))
    }

    fn ack(&self) -> Frame {
        // At most 64 ranges fit easily in one packet. Initial ACKs go out immediately.
        let mut ranges: Vec<(u64, u64)> = Vec::new();
        for &number in self.received.iter().rev() {
            if let Some((low, _)) = ranges.last_mut() {
                if number + 1 == *low {
                    *low = number;
                    continue;
                }
            }
            ranges.push((number, number));
        }
        Frame::Ack { ranges, delay: 0, ecn: None }
    }

    fn send(&mut self, frame: Frame) -> Result<Option<Vec<u8>>, TransportError> {
        if self.sent >= MAX_SEALED {
            return Err(error(ErrorCode::AEAD_LIMIT_REACHED, 0));
        }
        let internal = error(ErrorCode::INTERNAL_ERROR, 0);
        let mut payload = Vec::new();
        frame.encode(&mut payload).map_err(|_| internal)?;
        let header =
            Header::Initial { dcid: self.peer.clone().ok_or(internal)?, scid: self.local.clone(), token: Vec::new() };
        // Include the header and tag in the budget. Do not seal until the packet can go.
        let sealed_len = payload.len() + TAG_LEN;
        let plain = header.write(self.sent, 4, sealed_len).map_err(|_| internal)?;
        let size = (plain.len() + sealed_len) as u64;
        if size > self.credit {
            return Ok(None);
        }
        let packet = self.server.seal_after(plain, self.sent, 4, &payload).map_err(|_| internal)?;
        self.credit -= size;
        self.sent += 1;
        Ok(Some(packet))
    }
}

/// Initial CRYPTO offsets start at zero. Retain the bytes even after delivery so
/// overlapping retransmissions can be checked without feeding them to TLS twice.
struct Crypto {
    bytes: Vec<Option<u8>>,
    read: usize,
    reader: MessageReader,
    delivered: bool,
}

impl Crypto {
    fn new() -> Self {
        Self { bytes: Vec::new(), read: 0, reader: MessageReader::new(MAX_CRYPTO - HEADER_LEN), delivered: false }
    }

    fn insert(&mut self, offset: u64, data: &[u8]) -> Result<(), TransportError> {
        if data.is_empty() {
            return Ok(());
        }
        // The frame reader bounds the offset to 62 bits and data to one datagram.
        let end = offset + data.len() as u64;
        if end > MAX_CRYPTO as u64 {
            return Err(error(ErrorCode::CRYPTO_BUFFER_EXCEEDED, 6));
        }
        if self.delivered && end > self.read as u64 {
            return Err(error(ErrorCode::PROTOCOL_VIOLATION, 6));
        }
        if self.bytes.len() < end as usize {
            self.bytes.resize(end as usize, None);
        }
        for (slot, &byte) in self.bytes[offset as usize..].iter_mut().zip(data) {
            if slot.is_some_and(|old| old != byte) {
                return Err(error(ErrorCode::PROTOCOL_VIOLATION, 6));
            }
            *slot = Some(byte);
        }
        Ok(())
    }

    fn read(&mut self, peer: &[u8]) -> Result<Option<Hello>, TransportError> {
        let mut ready = Vec::new();
        while let Some(&Some(byte)) = self.bytes.get(self.read) {
            ready.push(byte);
            self.read += 1;
        }
        if ready.is_empty() {
            return Ok(None);
        }
        let alert = |why: AlertDescription| error(ErrorCode::from_alert(why.to_u8()), 0);
        let tls_error = |e: tls::Error| alert(e.alert());
        self.reader.feed(&ready).map_err(tls_error)?;
        let Some(message) = self.reader.next_message().map_err(tls_error)? else { return Ok(None) };
        // No HelloRetryRequest yet. Neither a partial next message nor bytes beyond
        // a gap may be carried into the next encryption level (RFC 9001 section 4.1.3).
        if !self.reader.at_boundary() || self.read != self.bytes.len() {
            return Err(error(ErrorCode::PROTOCOL_VIOLATION, 6));
        }
        let hello = tls::client_hello::ClientHello::parse_message(message.as_bytes()).map_err(tls_error)?;
        if !hello.offers_tls13() {
            return Err(alert(AlertDescription::ProtocolVersion));
        }
        // QUIC has no middlebox compatibility mode (RFC 9001 section 8.4).
        if !hello.legacy_session_id.is_empty() {
            return Err(error(ErrorCode::PROTOCOL_VIOLATION, 6));
        }
        let raw = hello
            .extensions
            .and_then(|ext| ext.get(QUIC_TRANSPORT_PARAMETERS))
            .ok_or_else(|| alert(AlertDescription::MissingExtension))?;
        let params = params::decode(raw, Side::Client)?;
        if params.initial_source_connection_id.as_deref() != Some(peer) {
            return Err(error(ErrorCode::TRANSPORT_PARAMETER_ERROR, 0));
        }
        self.delivered = true;
        Ok(Some(Hello { message, unconfirmed_params: params }))
    }
}
