// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

use super::*;

/// A fresh empty folder under the system's temporary folder.
fn folder(name: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("ui-pwa-{}-{name}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    fs::create_dir_all(&dir).unwrap();
    dir
}

fn files(list: &[(&str, &str)]) -> Vec<(String, Vec<u8>)> {
    list.iter().map(|(p, b)| ((*p).to_owned(), b.as_bytes().to_vec())).collect()
}

#[test]
fn the_manifest_names_the_app_and_leaves_out_what_is_unset() {
    let manifest = Manifest::new("Notes");
    assert_eq!(
        manifest.to_json(),
        r#"{"name":"Notes","start_url":"./","scope":"./","display":"standalone"}"#
    );
}

#[test]
fn the_manifest_carries_colors_icons_and_escapes_text() {
    let mut manifest = Manifest::new("Say \"hi\"");
    manifest.short_name = Some("Hi".into());
    manifest.display = Display::MinimalUi;
    manifest.theme_color = Some("#123456".into());
    manifest.background_color = Some("#ffffff".into());
    manifest.icons.push(Icon { src: "icon.png".into(), sizes: "192x192".into(), kind: "image/png".into() });
    let text = manifest.to_json();
    let value = json::decode(&text).unwrap();
    assert_eq!(value.get("name").and_then(Value::as_str), Some("Say \"hi\""));
    assert_eq!(value.get("short_name").and_then(Value::as_str), Some("Hi"));
    assert_eq!(value.get("display").and_then(Value::as_str), Some("minimal-ui"));
    assert_eq!(value.get("theme_color").and_then(Value::as_str), Some("#123456"));
    assert_eq!(value.get("background_color").and_then(Value::as_str), Some("#ffffff"));
    assert!(text.contains(r#""icons":[{"src":"icon.png","sizes":"192x192","type":"image/png"}]"#), "{text}");
}

#[test]
fn the_version_is_stable_and_changes_with_any_byte_or_name() {
    let a = files(&[("index.html", "<p>1</p>"), ("app.js", "x")]);
    assert_eq!(version(&a), version(&a.clone()));
    assert_eq!(version(&a).len(), 16);
    assert_ne!(version(&a), version(&files(&[("index.html", "<p>2</p>"), ("app.js", "x")])));
    assert_ne!(version(&a), version(&files(&[("index.html", "<p>1</p>"), ("app2.js", "x")])));
}

#[test]
fn the_version_tells_apart_files_that_concatenate_alike() {
    // Without the lengths both would hash "ab" + "c".
    let one = files(&[("a", "bc")]);
    let two = files(&[("ab", "c")]);
    assert_ne!(version(&one), version(&two));
    let three = files(&[("a", "b"), ("c", "")]);
    let four = files(&[("a", "bc"), ("", "")]);
    assert_ne!(version(&three), version(&four));
    // Without the bytes' length, one file's bytes could hold the next file.
    let mut held = b"b".to_vec();
    held.extend_from_slice(&1u64.to_le_bytes());
    held.extend_from_slice(b"c");
    let split = vec![("a".to_owned(), b"b".to_vec()), ("c".to_owned(), Vec::new())];
    assert_ne!(version(&split), version(&[("a".to_owned(), held)]));
    // Without the path's length, a path could hold the next length.
    let mut long = 90u64.to_le_bytes().to_vec();
    long.extend_from_slice(&[0; 90]);
    let shifted = vec![("ab\0\0\0\0\0\0\0".to_owned(), vec![0; 90])];
    assert_ne!(version(&[("a".to_owned(), long)]), version(&shifted));
}

#[test]
fn a_path_outside_the_folder_or_needing_escape_is_refused() {
    for bad in ["", "/etc/passwd", "../up.html", "a/../../b", "a//b", "./a", "a\\b", "a?b", "a#b", "a b", "a%20b", "é.js", "a/"] {
        assert!(!plain_path(bad), "{bad:?} was let through");
    }
    for good in ["index.html", "js/app.js", "a-b_c.d~e", "img/icons/192.png"] {
        assert!(plain_path(good), "{good:?} was refused");
    }
}

#[test]
fn write_puts_a_manifest_and_a_worker_that_caches_every_file() {
    let dir = folder("write");
    fs::write(dir.join("index.html"), "<p>hi</p>").unwrap();
    fs::create_dir_all(dir.join("js")).unwrap();
    fs::write(dir.join("js/app.js"), "go()").unwrap();
    let written = write(&dir, &Manifest::new("Hi"), "index.html", &["index.html", "js/app.js"]).unwrap();
    assert_eq!(written, vec![dir.join(MANIFEST), dir.join(WORKER)]);
    assert_eq!(fs::read_to_string(dir.join(MANIFEST)).unwrap(), Manifest::new("Hi").to_json());
    let sw = fs::read_to_string(dir.join(WORKER)).unwrap();
    assert!(sw.contains(r#"const FILES = ["./index.html","./js/app.js","./manifest.webmanifest"];"#), "{sw}");
    assert!(sw.contains(r#"const SHELL = "./index.html";"#), "{sw}");
    let before = sw.clone();
    // No file is left beside its place.
    assert!(!dir.join("sw.js.partial").exists() && !dir.join("manifest.webmanifest.partial").exists());
    // A changed file gives a new cache name; the same files give the same one.
    write(&dir, &Manifest::new("Hi"), "index.html", &["index.html", "js/app.js"]).unwrap();
    assert_eq!(fs::read_to_string(dir.join(WORKER)).unwrap(), before);
    fs::write(dir.join("js/app.js"), "go(2)").unwrap();
    write(&dir, &Manifest::new("Hi"), "index.html", &["index.html", "js/app.js"]).unwrap();
    let after = fs::read_to_string(dir.join(WORKER)).unwrap();
    assert_ne!(cache_name(&after), cache_name(&before));
    // So does a changed manifest, since it is cached too.
    write(&dir, &Manifest::new("Hello"), "index.html", &["index.html", "js/app.js"]).unwrap();
    assert_ne!(cache_name(&fs::read_to_string(dir.join(WORKER)).unwrap()), cache_name(&after));
    fs::remove_dir_all(&dir).unwrap();
}

fn cache_name(worker: &str) -> &str {
    let start = worker.find("const CACHE = OWN + \"").unwrap() + "const CACHE = OWN + \"".len();
    let rest = &worker[start..];
    &rest[..rest.find('"').unwrap()]
}

#[test]
fn write_refuses_and_writes_nothing_when_a_listing_is_wrong() {
    let dir = folder("refuse");
    fs::write(dir.join("index.html"), "<p>hi</p>").unwrap();
    let m = Manifest::new("Hi");
    assert_eq!(write(&dir, &m, "index.html", &[]), Err(PwaError::NoFiles));
    assert_eq!(write(&dir, &m, "index.html", &["/index.html"]), Err(PwaError::BadPath { path: "/index.html".into() }));
    assert_eq!(write(&dir, &m, "sw.js", &["index.html", "sw.js"]), Err(PwaError::BadPath { path: "sw.js".into() }));
    assert_eq!(write(&dir, &m, "index.html", &["index.html", "index.html"]), Err(PwaError::Twice { path: "index.html".into() }));
    assert_eq!(write(&dir, &m, "home.html", &["index.html"]), Err(PwaError::ShellNotListed { shell: "home.html".into() }));
    assert!(matches!(write(&dir, &m, "index.html", &["index.html", "gone.js"]), Err(PwaError::Read { path, .. }) if path == "gone.js"));
    assert!(!dir.join(WORKER).exists() && !dir.join(MANIFEST).exists());
    fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn the_worker_deletes_only_its_own_older_caches_and_keeps_other_origins_out() {
    let sw = worker("0123456789abcdef", &["index.html".into()], "index.html");
    // Caches belong to the origin: the name says whose it is, up to a space, which no scope holds.
    assert!(sw.contains(r#"const OWN = "ui-pwa-" + self.registration.scope + " ";"#), "{sw}");
    assert!(sw.contains(r#"const CACHE = OWN + "0123456789abcdef";"#), "{sw}");
    assert!(sw.contains("key.startsWith(OWN) && key !== CACHE"), "{sw}");
    assert!(sw.contains(r#"request.method !== "GET" || new URL(request.url).origin !== self.location.origin"#), "{sw}");
    assert!(sw.contains(r#"event.data === "ui-pwa:apply""#), "{sw}");
    assert!(sw.contains(r#"cache: "reload""#), "{sw}");
}

/// A worker of the site `https://a.test/app/` in Node: its cache holds what it
/// asked for when it installed, under the whole address, as a browser's does.
const PAGE: &str = r#"
const base = "https://a.test/app/sw.js";
const kept = new Map();
// A host that sends `moved.html` on to `/app/moved`: the cache keeps what it answered there.
const answered = (url) => url.endsWith("/moved.html") ? { redirected: true, status: 200, body: "copy of " + url } : "kept " + url;
const key = (it) => new URL(typeof it === "string" ? it : it.url, base).href;
const cache = {
  addAll: async (all) => { for (const one of all) kept.set(key(one), answered(key(one))); },
  // The host says `Vary: Origin`, and no request here is like the one of the install.
  match: async (it, how) => how?.ignoreVary ? kept.get(key(it)) : undefined,
};
globalThis.caches = { open: async () => cache };
globalThis.Request = class { constructor(url) { this.url = new URL(url, base).href; } };
globalThis.fetch = async (request) => { if (offline) throw new Error("offline"); return "fetched " + request.url; };
let offline = false;
const heard = {};
globalThis.self = {
  registration: { scope: "https://a.test/app/" },
  location: { origin: "https://a.test" },
  addEventListener: (type, listener) => { heard[type] = listener; },
};
const ask = async (url, mode = "navigate") => {
  let answer = "left alone";
  heard.fetch({ request: { url, mode, method: "GET" }, respondWith: (it) => { answer = it; } });
  answer = await answer;
  console.log(answer instanceof Response && !answer.redirected ? await answer.text() : answer);
};
"#;

/// Runs the worker in Node.
#[test]
fn a_page_asked_for_by_its_folder_or_with_a_query_is_the_kept_one() {
    let files = ["index.html", "docs/index.html", "about.html", "app.js", "moved.html"].map(String::from);
    let program = format!(
        "{PAGE}{}\n(async () => {{\n\
         await new Promise((done) => heard.install({{ waitUntil: (it) => it.then(done) }}));\n\
         await ask(\"https://a.test/app/\");\n\
         await ask(\"https://a.test/app/?from=mail\");\n\
         await ask(\"https://a.test/app/docs/\");\n\
         await ask(\"https://a.test/app/about.html?a=/\");\n\
         await ask(\"https://a.test/app/moved.html\");\n\
         await ask(\"https://a.test/app/blog/\");\n\
         await ask(\"https://a.test//[/\");\n\
         await ask(\"https://a.test/app/app.js\", \"cors\");\n\
         await ask(\"https://a.test/app/app.js?v=2\", \"cors\");\n\
         await ask(\"https://a.test/app/docs/\", \"cors\");\n\
         await ask(\"https://b.test/app/\");\n\
         offline = true;\n\
         await ask(\"https://a.test/app/docs/\");\n\
         await ask(\"https://a.test/app/blog/\");\n\
         await ask(\"https://a.test//[/\");\n\
         }})();\n",
        worker("1", &files, "moved.html")
    );
    let dir = folder("node");
    fs::write(dir.join("worker.js"), program).unwrap();
    let run = std::process::Command::new("node").arg(dir.join("worker.js")).output().expect("node runs (the stack tests need Node.js)");
    assert!(run.status.success(), "{}", String::from_utf8_lossy(&run.stderr));
    let answers = String::from_utf8(run.stdout).unwrap();
    let want = [
        "kept https://a.test/app/index.html",
        "kept https://a.test/app/index.html",
        "kept https://a.test/app/docs/index.html",
        "kept https://a.test/app/about.html",
        // A browser takes no redirected answer for a page, so this one is a copy.
        "copy of https://a.test/app/moved.html",
        // Not one of the files: the server knows.
        "fetched https://a.test/app/blog/",
        // Read without its host, this path would name another one, which is no address.
        "fetched https://a.test//[/",
        // What a page loads is asked for as it is written: a query may be there to pass a cache by.
        "kept https://a.test/app/app.js",
        "fetched https://a.test/app/app.js?v=2",
        "fetched https://a.test/app/docs/",
        "left alone",
        "kept https://a.test/app/docs/index.html",
        "copy of https://a.test/app/moved.html",
        "copy of https://a.test/app/moved.html",
    ];
    assert_eq!(answers.lines().collect::<Vec<_>>(), want);
    fs::remove_dir_all(&dir).unwrap();
}

#[cfg(unix)]
#[test]
fn a_link_where_a_file_is_made_is_replaced_and_not_followed() {
    let dir = folder("links");
    fs::write(dir.join("index.html"), "<p>hi</p>").unwrap();
    fs::write(dir.join("mine"), "mine").unwrap();
    for name in [WORKER, MANIFEST] {
        std::os::unix::fs::symlink(dir.join("mine"), dir.join(format!("{name}.partial"))).unwrap();
        write(&dir, &Manifest::new("Hi"), "index.html", &["index.html"]).unwrap();
        assert_eq!(fs::read_to_string(dir.join("mine")).unwrap(), "mine", "written through {name}.partial");
        assert!(fs::symlink_metadata(dir.join(name)).unwrap().is_file(), "{name} is a link");
    }
    fs::remove_dir_all(&dir).unwrap();
}

#[cfg(unix)]
#[test]
fn a_link_that_leads_out_of_the_site_is_refused() {
    let dir = folder("out-link");
    let outside = folder("out-link-target");
    fs::write(dir.join("index.html"), "<p>hi</p>").unwrap();
    fs::write(outside.join("secret.txt"), "secret").unwrap();
    std::os::unix::fs::symlink(outside.join("secret.txt"), dir.join("file.js")).unwrap();
    std::os::unix::fs::symlink(&outside, dir.join("sub")).unwrap();
    for path in ["file.js", "sub/secret.txt"] {
        let got = write(&dir, &Manifest::new("Hi"), "index.html", &["index.html", path]);
        assert!(matches!(&got, Err(PwaError::BadPath { path: p }) if p == path), "{got:?}");
        assert!(!dir.join(WORKER).exists() && !dir.join(MANIFEST).exists());
    }
    // A link to a file of the site itself is read as the file.
    std::os::unix::fs::symlink(dir.join("index.html"), dir.join("copy.html")).unwrap();
    write(&dir, &Manifest::new("Hi"), "index.html", &["index.html", "copy.html"]).unwrap();
    fs::remove_dir_all(&dir).unwrap();
    fs::remove_dir_all(&outside).unwrap();
}

/// A folder link that needs no privilege on Windows.
#[cfg(windows)]
fn junction(target: &Path, link: &Path) {
    let made = std::process::Command::new("cmd").arg("/C").arg("mklink").arg("/J").arg(link).arg(target).output().unwrap();
    assert!(made.status.success(), "mklink /J failed: {}", String::from_utf8_lossy(&made.stderr));
}

#[cfg(windows)]
#[test]
fn a_junction_that_leads_out_of_the_site_is_refused() {
    let dir = folder("junction");
    let outside = folder("junction-target");
    fs::write(dir.join("index.html"), "<p>hi</p>").unwrap();
    fs::write(outside.join("secret.txt"), "secret").unwrap();
    junction(&outside, &dir.join("sub"));
    let got = write(&dir, &Manifest::new("Hi"), "index.html", &["index.html", "sub/secret.txt"]);
    assert!(matches!(&got, Err(PwaError::BadPath { path: p }) if p == "sub/secret.txt"), "{got:?}");
    assert!(!dir.join(WORKER).exists() && !dir.join(MANIFEST).exists());
    // Past the first check, as after a junction was put there: the open refuses it.
    let root = fs::canonicalize(&dir).unwrap();
    assert!(pinned::hold(&root.join("sub")).is_err());
    assert!(pinned::open_here(&root.join("sub").join("secret.txt")).is_err());
    let _ = fs::remove_dir_all(&dir);
    let _ = fs::remove_dir_all(&outside);
}

#[cfg(windows)]
#[test]
fn a_held_folder_and_the_one_above_it_stay_where_they_are() {
    let dir = folder("held");
    fs::create_dir_all(dir.join("a/b")).unwrap();
    let root = fs::canonicalize(&dir).unwrap();
    let inner = root.join("a").join("b");
    let held = pinned::hold(&inner).unwrap();
    for at in inner.ancestors().take(2) {
        assert!(fs::rename(at, at.with_extension("moved")).is_err(), "renamed {}", at.display());
    }
    drop(held);
    fs::rename(&inner, inner.with_extension("moved")).unwrap();
    fs::remove_dir_all(&dir).unwrap();
}
