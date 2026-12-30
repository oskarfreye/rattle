//! A live OpenSSL client against `ServerConnection`: `openssl s_client` connects over TCP on the loopback
//! address, the whole handshake runs, one line goes to the server and comes back, and the client ends the
//! connection with a `close_notify`. Nothing in this crate made the client's bytes.
//!
//! The key and the certificate are made by `openssl` for each run and are thrown away with it. Where `openssl`
//! is not installed the test prints why and passes: a skip, not a check.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::mpsc;
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant};

use crate::server::{ServerHello, ServerKeyShare};
use crate::connection::{EcdsaP256, Limits, ServerConfig, ServerConnection, Status, SystemRandom};

const LIMIT: Duration = Duration::from_secs(30);

fn openssl(args: &[&str]) -> Option<Vec<u8>> {
    let out = Command::new("openssl").args(args).output().ok()?;
    out.status.success().then_some(out.stdout)
}

/// A folder of the test's own for the key and the certificate, removed when dropped.
pub(crate) struct Folder(pub(crate) PathBuf);

impl Folder {
    /// A new folder in the temporary directory, which other users of the machine can write to as well.
    /// Its name has a random part, and an entry that is there already is an error, never used: a link
    /// planted under the name would otherwise choose the file that the key is written to.
    pub(crate) fn new(label: &str) -> Folder {
        let random = std::hash::BuildHasher::hash_one(&std::collections::hash_map::RandomState::new(), label);
        let path = std::env::temp_dir().join(format!("{label}-{}-{random:016x}", std::process::id()));
        Folder::create(path).expect("a new folder for the test")
    }

    /// `path` as a new folder, for this user alone; an error if anything has the name.
    fn create(path: PathBuf) -> std::io::Result<Folder> {
        #[cfg_attr(not(unix), allow(unused_mut))]
        let mut builder = std::fs::DirBuilder::new();
        #[cfg(unix)]
        std::os::unix::fs::DirBuilderExt::mode(&mut builder, 0o700);
        builder.create(&path)?;
        Ok(Folder(path))
    }
}

#[test]
fn a_test_folder_is_new_and_never_one_that_is_there() {
    let first = Folder::new("rattle-tls-folder");
    let second = Folder::new("rattle-tls-folder");
    assert_ne!(first.0, second.0);
    assert!(Folder::create(first.0.clone()).is_err(), "a folder that is there was taken over");
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        assert_eq!(std::fs::metadata(&first.0).unwrap().permissions().mode() & 0o777, 0o700);
        let link = first.0.join("link");
        std::os::unix::fs::symlink(&second.0, &link).unwrap();
        assert!(Folder::create(link).is_err(), "a link to a folder was taken over");
    }
}

impl Drop for Folder {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

/// Writes `bytes` to the client and keeps a copy. It gives up at `until`: a peer that stops reading
/// would otherwise hold a blocked write, and with it the test, for ever. For that the stream has to
/// have a write timeout.
fn send(stream: &mut TcpStream, sent: &mut Vec<u8>, bytes: Vec<u8>, until: Instant) {
    sent.extend_from_slice(&bytes);
    let mut rest = &bytes[..];
    while !rest.is_empty() && Instant::now() < until {
        match stream.write(rest) {
            Ok(0) => break,
            Ok(n) => rest = &rest[n..],
            Err(e) if matches!(e.kind(), std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut) => {}
            Err(e) if e.kind() == std::io::ErrorKind::Interrupted => {}
            Err(_) => break,
        }
    }
}

#[test]
fn a_peer_that_stops_reading_does_not_hold_the_write_past_its_end() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let peer = TcpStream::connect(listener.local_addr().unwrap()).unwrap();
    let (mut stream, _) = listener.accept().unwrap();
    stream.set_write_timeout(Some(Duration::from_millis(50))).unwrap();
    let (done, heard) = mpsc::channel();
    thread::spawn(move || {
        // More than the two socket buffers take.
        let bytes = vec![0; 64 << 20];
        send(&mut stream, &mut Vec::new(), bytes, Instant::now() + Duration::from_millis(500));
        done.send(()).ok();
    });
    assert!(heard.recv_timeout(Duration::from_secs(10)).is_ok(), "the write did not give up");
    drop(peer);
}

/// What the server saw of one connection.
struct Seen {
    status: Status,
    echoed: Vec<u8>,
    clean_end: bool,
    /// Whether a HelloRetryRequest was among the bytes that the server wrote.
    retried: bool,
    /// The group of the key share in the ServerHello.
    group: Option<u16>,
}

/// The group of the first `ServerHello` in `records` that is not a HelloRetryRequest (both are in the clear).
pub(crate) fn server_group(mut records: &[u8]) -> Option<u16> {
    while records.len() >= 5 {
        let end = 5 + usize::from(records[3]) * 256 + usize::from(records[4]);
        let record = records.get(..end)?;
        if record[0] == 22 {
            if let Ok(hello) = ServerHello::parse_message(&record[5..]) {
                if let Some(ServerKeyShare::Entry(entry)) = hello.key_share {
                    return Some(entry.group);
                }
            }
        }
        records = &records[end..];
    }
    None
}

/// Whether the OpenSSL that calls itself `version` ("OpenSSL 3.5.10 ...") has X25519MLKEM768: 3.5 was the first.
pub(crate) fn has_hybrid(version: &str) -> bool {
    let mut numbers = version.trim_start_matches("OpenSSL ").split('.').map(|n| n.parse::<u32>().unwrap_or(0));
    (numbers.next().unwrap_or(0), numbers.next().unwrap_or(0)) >= (3, 5)
}

#[test]
fn openssl_has_the_hybrid_from_3_5_on() {
    for (version, has) in [("OpenSSL 3.0.22 25 Aug 2026", false), ("OpenSSL 3.4.9 1 Jan 2026", false)] {
        assert_eq!(has_hybrid(version), has, "{version}");
    }
    for (version, has) in [("OpenSSL 3.5.0 8 Apr 2025", true), ("OpenSSL 3.10.1 1 Jan 2027", true)] {
        assert_eq!(has_hybrid(version), has, "{version}");
    }
}

/// The first client. An `openssl` that ends at once (an option it does not know) never connects, and a plain
/// `accept` would wait for it for ever.
fn accept(listener: &TcpListener) -> TcpStream {
    listener.set_nonblocking(true).unwrap();
    let started = Instant::now();
    while started.elapsed() < LIMIT {
        match listener.accept() {
            Ok((stream, _)) => {
                stream.set_nonblocking(false).unwrap();
                return stream;
            }
            Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => thread::sleep(Duration::from_millis(5)),
            Err(e) => panic!("{e}"),
        }
    }
    panic!("no client connected in time");
}

fn serve(listener: TcpListener, config: Arc<ServerConfig>) -> Seen {
    let mut stream = accept(&listener);
    stream.set_read_timeout(Some(Duration::from_millis(50))).unwrap();
    stream.set_write_timeout(Some(Duration::from_millis(50))).unwrap();
    let mut conn = ServerConnection::new(config, Box::new(SystemRandom));
    let started = Instant::now();
    let mut status = conn.status();
    let mut echoed = Vec::new();
    let mut sent = Vec::new();
    let mut buf = [0u8; 4096];
    let mut input_end = false;
    while started.elapsed() < LIMIT {
        match stream.read(&mut buf) {
            Ok(0) => input_end = true,
            Ok(n) => {
                let mut at = 0;
                while at < n {
                    match conn.receive(&buf[at..n]) {
                        Ok(taken) => at += taken,
                        Err(_) => break,
                    }
                    let data = conn.read(1 << 16);
                    echoed.extend_from_slice(&data);
                    conn.write(&data).ok();
                    send(&mut stream, &mut sent, conn.output(), started + LIMIT);
                    if at < n && matches!(conn.status(), Status::Failed(_)) {
                        break;
                    }
                }
            }
            Err(e) if matches!(e.kind(), std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut) => {}
            Err(_) => input_end = true,
        }
        if matches!(conn.status(), Status::Connected { .. }) {
            status = conn.status();
        }
        send(&mut stream, &mut sent, conn.output(), started + LIMIT);
        match conn.status() {
            Status::Closing => {
                conn.close();
                send(&mut stream, &mut sent, conn.output(), started + LIMIT);
                break;
            }
            Status::Failed(_) => break,
            _ => {}
        }
        if input_end {
            break;
        }
    }
    let clean_end = conn.end_of_input().is_ok();
    let retried = sent.windows(32).any(|w| w == crate::server::HELLO_RETRY_REQUEST_RANDOM);
    let group = server_group(&sent);
    Seen { status, echoed, clean_end, retried, group }
}

const X25519: u16 = 0x001d;
const HYBRID: u16 = 0x11ec;
const CHACHA: &str = "TLS_CHACHA20_POLY1305_SHA256";
const AES: &str = "TLS_AES_128_GCM_SHA256";

fn client(port: u16, groups: &str, suite: &str) -> Child {
    Command::new("openssl")
        .args(["s_client", "-connect", &format!("127.0.0.1:{port}"), "-tls1_3"])
        .args(["-ciphersuites", suite, "-groups", groups])
        .args(["-alpn", "h2,http/1.1", "-servername", "localhost", "-msg"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .expect("openssl starts")
}

#[test]
fn openssl_s_client_completes_the_handshake_and_gets_its_line_back() {
    live("X25519", false, X25519, CHACHA);
}

#[test]
fn openssl_s_client_that_offers_aes_128_gcm_alone_completes_the_handshake_and_gets_its_line_back() {
    live("X25519", false, X25519, AES);
}

#[test]
fn openssl_s_client_with_aes_128_gcm_alone_answers_the_hello_retry_request() {
    live("P-256:X25519", true, X25519, AES);
}

/// With `-groups P-256:X25519` OpenSSL sends a share for P-256 only, so the server has to ask for X25519: a real
/// client that is made to answer a HelloRetryRequest (section 4.2.4), with the transcript of section 4.4.1.
#[test]
fn openssl_s_client_that_sends_a_p256_share_first_answers_the_hello_retry_request() {
    live("P-256:X25519", true, X25519, CHACHA);
}

#[test]
fn openssl_s_client_with_the_hybrid_alone_completes_the_handshake_in_x25519mlkem768() {
    live("X25519MLKEM768", false, HYBRID, CHACHA);
    live("X25519MLKEM768", false, HYBRID, AES);
}

/// With `-groups X25519:X25519MLKEM768` OpenSSL lists both and sends a share for X25519 only: the server asks for the
/// hybrid one instead of taking the share that is there.
#[test]
fn openssl_s_client_that_sends_only_an_x25519_share_is_asked_for_the_hybrid_one() {
    live("X25519:X25519MLKEM768", true, HYBRID, CHACHA);
    live("P-256:X25519MLKEM768", true, HYBRID, AES);
}

fn live(groups: &str, retry: bool, group: u16, suite: &str) {
    // Only OpenSSL 3: other programs called `openssl` (LibreSSL on macOS) take other options.
    let found = openssl(&["version"]).map(|v| String::from_utf8_lossy(&v).trim().to_string());
    match found.as_deref() {
        None => {
            println!("skipped: no `openssl` program on the path, so no live client to test against");
            return;
        }
        Some(version) if !version.starts_with("OpenSSL 3") => {
            println!(
                "skipped: `openssl version` says {version:?}, and the options of this test are those of OpenSSL 3"
            );
            return;
        }
        Some(version) if group == HYBRID && !has_hybrid(version) => {
            println!("skipped: `openssl version` says {version:?}, and X25519MLKEM768 came with OpenSSL 3.5");
            return;
        }
        Some(_) => {}
    }
    let folder = Folder::new(&format!("rattle-tls-live-{}-{suite}", groups.replace(':', "-")));
    let key_path = folder.0.join("key.der");
    let cert_path = folder.0.join("cert.der");
    let (key_arg, cert_arg) = (key_path.to_str().unwrap(), cert_path.to_str().unwrap());
    let Some(key) = openssl(&["ecparam", "-name", "prime256v1", "-genkey", "-noout", "-outform", "DER"]) else {
        println!("skipped: this `openssl` cannot make a P-256 key");
        return;
    };
    std::fs::write(&key_path, &key).unwrap();
    let made = openssl(&[
        "req",
        "-new",
        "-x509",
        "-key",
        key_arg,
        "-keyform",
        "DER",
        "-subj",
        "/CN=localhost",
        "-days",
        "1",
        "-outform",
        "DER",
        "-out",
        cert_arg,
    ]);
    assert!(made.is_some(), "openssl made no certificate");
    // SEC1 ECPrivateKey: SEQUENCE { version 1, OCTET STRING (32 bytes of scalar), ... }.
    assert_eq!(key[..7], [0x30, 0x77, 0x02, 0x01, 0x01, 0x04, 0x20], "an unexpected key encoding");
    let scalar: [u8; 32] = key[7..39].try_into().unwrap();
    let signing = crypto::p256::SigningKey::from_bytes(&scalar).expect("a usable key");
    let config = Arc::new(ServerConfig {
        chain: vec![std::fs::read(&cert_path).unwrap()],
        alpn: vec![b"h2".to_vec()],
        signer: Box::new(EcdsaP256(signing)),
        limits: Limits::default(),
    });

    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let server = thread::spawn(move || serve(listener, config));
    let mut child = client(port, groups, suite);
    let mut stdin = child.stdin.take().unwrap();
    let (lines, heard) = mpsc::channel();
    let stdout = child.stdout.take().unwrap();
    thread::spawn(move || {
        for line in BufReader::new(stdout).lines().map_while(Result::ok) {
            if lines.send(line).is_err() {
                break;
            }
        }
    });
    let started = Instant::now();
    let mut transcript = Vec::new();
    // A line goes in, the echo of it comes out. `k` asks OpenSSL for a KeyUpdate that wants no answer, `K` for one
    // that wants one; each is a line of its own, and the next line goes in once OpenSSL says that it has sent the
    // update, under the new keys. Not after a fixed time: `s_client` takes all that waits in its input as one, so a
    // command and the line after it that wait there together are one command, and the line is lost (on Windows,
    // where it looks at its input once a second, 300 ms were not enough).
    let mut all_echoed = true;
    for (command, line) in [(None, "hello rattle"), (Some("k"), "second line"), (Some("K"), "third line")] {
        if let Some(command) = command {
            stdin.write_all(format!("{command}\n").as_bytes()).unwrap();
            stdin.flush().unwrap();
            while started.elapsed() < LIMIT {
                match heard.recv_timeout(Duration::from_millis(200)) {
                    Ok(heard_line) => {
                        let sent = heard_line.starts_with(">>>") && heard_line.contains("KeyUpdate");
                        transcript.push(heard_line);
                        if sent {
                            break;
                        }
                    }
                    Err(mpsc::RecvTimeoutError::Timeout) => {}
                    Err(mpsc::RecvTimeoutError::Disconnected) => break,
                }
            }
        }
        stdin.write_all(format!("{line}\n").as_bytes()).unwrap();
        stdin.flush().unwrap();
        let mut echoed = false;
        while started.elapsed() < LIMIT && !echoed {
            match heard.recv_timeout(Duration::from_millis(200)) {
                Ok(heard_line) => {
                    echoed = heard_line.trim_end() == line;
                    transcript.push(heard_line);
                }
                Err(mpsc::RecvTimeoutError::Timeout) => {}
                Err(mpsc::RecvTimeoutError::Disconnected) => break,
            }
        }
        all_echoed &= echoed;
        if !echoed {
            break;
        }
    }
    drop(stdin);
    let seen = server.join().expect("the server thread ends");
    let _ = child.kill();
    let _ = child.wait();
    let shown = transcript.join("\n");
    assert!(all_echoed, "a line did not come back; openssl said:\n{shown}");
    assert!(shown.contains(suite), "{shown}");
    assert_eq!(seen.echoed, b"hello rattle\nsecond line\nthird line\n");
    // OpenSSL sent two KeyUpdate messages and got one back, for the one that asked (`-msg` shows them).
    let updates =
        |direction: &str| transcript.iter().filter(|l| l.starts_with(direction) && l.contains("KeyUpdate")).count();
    assert_eq!((updates(">>>"), updates("<<<")), (2, 1), "{shown}");
    assert_eq!(seen.status, Status::Connected { alpn: Some(b"h2".to_vec()), server_name: Some("localhost".into()) });
    assert!(seen.clean_end, "the client's close_notify did not come");
    assert_eq!(seen.retried, retry, "a HelloRetryRequest was {}expected", if retry { "" } else { "not " });
    assert_eq!(seen.group, Some(group), "the key exchange:\n{shown}");
}
