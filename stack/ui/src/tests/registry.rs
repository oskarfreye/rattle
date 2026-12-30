//! The local component registry and its fixture.

use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use crate::registry::{install, list};

const CARD: &str = include_str!("fixtures/registry/card.rs");

/// A fresh empty folder under the system's temporary folder.
fn folder(name: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("ui-registry-{}-{name}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    fs::create_dir_all(&dir).unwrap();
    dir
}

fn fixture(registry: &Path) {
    fs::create_dir_all(registry).unwrap();
    fs::write(registry.join("card.rs"), CARD).unwrap();
}

/// Makes a folder link without requiring Windows' symbolic-link privilege.
#[cfg(panic = "unwind")]
fn make_folder_link(target: &Path, link: &Path) {
    #[cfg(unix)]
    std::os::unix::fs::symlink(target, link).unwrap();
    #[cfg(windows)]
    {
        let made = std::process::Command::new("cmd")
            .arg("/C")
            .arg("mklink")
            .arg("/J")
            .arg(link)
            .arg(target)
            .output()
            .unwrap();
        assert!(
            made.status.success(),
            "mklink /J failed: {}{}",
            String::from_utf8_lossy(&made.stdout),
            String::from_utf8_lossy(&made.stderr)
        );
    }
}

#[test]
fn a_local_registry_installs_a_fixture_without_overwriting() {
    let work = folder("install");
    let registry = work.join("registry");
    let project = work.join("project");
    fixture(&registry);
    fs::create_dir(&project).unwrap();

    assert_eq!(list(&registry).unwrap(), vec!["card".to_string()]);
    let destination = install(&registry, "card", &project).unwrap();
    assert_eq!(destination, project.join("components/card.rs"));
    assert_eq!(fs::read_to_string(&destination).unwrap(), CARD);

    let error = install(&registry, "card", &project).unwrap_err();
    assert_eq!(error.kind(), io::ErrorKind::AlreadyExists);
    assert_eq!(fs::read_to_string(&destination).unwrap(), CARD);
    fs::remove_dir_all(&work).unwrap();
}

#[test]
fn a_local_registry_lists_only_components_and_rejects_bad_names() {
    let work = folder("list");
    let registry = work.join("registry");
    let project = work.join("project");
    fixture(&registry);
    fs::write(registry.join("zeta.rs"), CARD).unwrap();
    fs::write(registry.join("alpha.rs"), CARD).unwrap();
    fs::write(registry.join("notes.txt"), "not a component").unwrap();
    fs::create_dir(registry.join("directory.rs")).unwrap();
    fs::create_dir(&project).unwrap();

    assert_eq!(list(&registry).unwrap(), vec!["alpha".to_string(), "card".to_string(), "zeta".to_string()]);
    for bad in ["", ".", "..", "../card", "card/other", "card\\other", "C:", "C:foo"] {
        let error = install(&registry, bad, &project).unwrap_err();
        assert_eq!(error.kind(), io::ErrorKind::InvalidInput, "{bad:?}");
    }
    assert!(install(&registry, "missing", &project).is_err());
    assert!(!project.join("components").exists(), "a refused install wrote something");
    fs::remove_dir_all(&work).unwrap();
}

#[test]
#[cfg(panic = "unwind")]
fn a_source_link_outside_the_registry_is_refused() {
    let work = folder("source-link");
    let registry = work.join("registry");
    let project = work.join("project");
    let outside = work.join("outside");
    fs::create_dir_all(&registry).unwrap();
    fs::create_dir(&project).unwrap();
    fs::create_dir(&outside).unwrap();
    fs::write(outside.join("card.rs"), CARD).unwrap();
    #[cfg(unix)]
    std::os::unix::fs::symlink(outside.join("card.rs"), registry.join("card.rs")).unwrap();
    #[cfg(windows)]
    make_folder_link(&outside, &registry.join("card.rs"));

    let error = install(&registry, "card", &project).unwrap_err();
    assert_eq!(error.kind(), io::ErrorKind::PermissionDenied);
    assert!(error.to_string().contains("outside"), "{error}");
    assert!(!project.join("components").exists());
    let _ = fs::remove_dir_all(&work);
}

#[test]
#[cfg(panic = "unwind")]
fn a_components_link_outside_the_project_is_refused() {
    let work = folder("components-link");
    let registry = work.join("registry");
    let project = work.join("project");
    let outside = work.join("outside");
    fixture(&registry);
    fs::create_dir(&project).unwrap();
    fs::create_dir(&outside).unwrap();
    make_folder_link(&outside, &project.join("components"));

    let error = install(&registry, "card", &project).unwrap_err();
    assert_eq!(error.kind(), io::ErrorKind::PermissionDenied);
    assert!(error.to_string().contains("outside"), "{error}");
    assert!(!outside.join("card.rs").exists());
    let _ = fs::remove_dir_all(&work);
}

#[test]
#[cfg(panic = "unwind")]
fn a_destination_link_outside_the_project_is_refused() {
    let work = folder("destination-link");
    let registry = work.join("registry");
    let project = work.join("project");
    let outside = work.join("outside");
    fixture(&registry);
    let components = project.join("components");
    fs::create_dir_all(&components).unwrap();
    fs::create_dir(&outside).unwrap();
    make_folder_link(&outside, &components.join("card.rs"));

    let error = install(&registry, "card", &project).unwrap_err();
    assert_eq!(error.kind(), io::ErrorKind::PermissionDenied);
    assert!(error.to_string().contains("outside"), "{error}");
    assert!(!outside.join("card.rs").exists());
    let _ = fs::remove_dir_all(&work);
}

#[test]
#[cfg(panic = "unwind")]
fn an_installed_fixture_compiles_and_renders() {
    let dir = std::env::current_exe().unwrap().parent().unwrap().to_path_buf();
    let rlib = dir.join("libui.rlib");
    assert!(rlib.exists(), "no {}: run through stack/test.sh", rlib.display());
    let work = folder("compile");
    let registry = work.join("registry");
    let project = work.join("project");
    fixture(&registry);
    fs::create_dir(&project).unwrap();
    install(&registry, "card", &project).unwrap();
    let program = "#[path = \"components/card.rs\"]\nmod card;\n\nfn main() {\n    let page = card::card(\"Hello\").unwrap();\n    println!(\"{}\", ui::render::render_to_string(&page));\n}\n";
    let source = project.join("main.rs");
    fs::write(&source, program).unwrap();
    let built = std::process::Command::new("rustc")
        .args(["--edition", "2024", "-D", "warnings", "-L"])
        .arg(&dir)
        .arg("--extern")
        .arg(format!("ui={}", rlib.display()))
        .arg(&source)
        .arg("-o")
        .arg(work.join("check"))
        .output()
        .unwrap();
    assert!(built.status.success(), "{}", String::from_utf8_lossy(&built.stderr));
    let ran = std::process::Command::new(work.join("check")).output().unwrap();
    assert!(ran.status.success());
    assert_eq!(String::from_utf8(ran.stdout).unwrap(), "<section class=\"card\">Hello</section>\n");
    fs::remove_dir_all(&work).unwrap();
}

// What another writer can leave between the check of a path and its use:
// a link where the checked file or folder was.
#[test]
#[cfg(all(unix, panic = "unwind"))]
fn a_link_put_in_place_after_the_check_is_seen_at_the_open() {
    use crate::registry::{create_inside, open_inside};
    let work = folder("swapped");
    let registry = work.join("registry");
    let project = work.join("project");
    let outside = work.join("outside");
    fixture(&registry);
    fs::create_dir(&project).unwrap();
    fs::create_dir(&outside).unwrap();
    fs::write(outside.join("card.rs"), "secret").unwrap();
    let root = fs::canonicalize(&registry).unwrap();
    assert!(open_inside(&root.join("card.rs"), &root).is_ok());

    std::os::unix::fs::symlink(outside.join("card.rs"), root.join("swapped.rs")).unwrap();
    let error = open_inside(&root.join("swapped.rs"), &root).unwrap_err();
    // (macOS itself refuses a link anywhere in the path, with ELOOP)
    let refused = if cfg!(target_os = "macos") {
        io::Error::from_raw_os_error(62).kind()
    } else {
        io::ErrorKind::PermissionDenied
    };
    assert_eq!(error.kind(), refused, "{error}");

    if cfg!(any(target_os = "linux", target_os = "macos")) {
        std::os::unix::fs::symlink(&outside, root.join("sub")).unwrap();
        let error = open_inside(&root.join("sub/card.rs"), &root).unwrap_err();
        assert_eq!(error.kind(), refused, "{error}");

        let root = fs::canonicalize(&project).unwrap();
        std::os::unix::fs::symlink(&outside, root.join("components")).unwrap();
        let error = create_inside(&root.join("components/new.rs"), &root).unwrap_err();
        assert_eq!(error.kind(), refused, "{error}");
        assert!(!outside.join("new.rs").exists());
    }
    fs::remove_dir_all(&work).unwrap();
}

// Rattle's std can't start a program: see html.rs.
#[test]
#[cfg(all(unix, panic = "unwind"))]
fn the_program_keeps_each_name_on_its_line() {
    use std::process::Command;
    // This file is ui/src/tests/registry.rs.
    let folder_of_ui = std::path::Path::new(file!()).ancestors().nth(3).unwrap();
    let rlib = std::env::current_exe().unwrap().with_file_name("libui.rlib");
    assert!(rlib.exists(), "no {}: run through stack/test.sh", rlib.display());
    let work = folder("names");
    let program = work.join("ui");
    let built = Command::new("rustc")
        .args(["--edition", "2024", "--crate-name", "ui", "-o"])
        .arg(&program)
        .arg("--extern")
        .arg(format!("ui={}", rlib.display()))
        .arg(folder_of_ui.join("src/main.rs"))
        .output()
        .unwrap();
    assert!(built.status.success(), "{}", String::from_utf8_lossy(&built.stderr));
    let registry = work.join("registry");
    fixture(&registry);
    fs::write(registry.join("a\nb.rs"), CARD).unwrap();
    let run = |args: &[&str]| {
        let ran = Command::new(&program).args(args).current_dir(&work).output().unwrap();
        String::from_utf8(ran.stdout).unwrap() + &String::from_utf8(ran.stderr).unwrap()
    };
    assert_eq!(run(&["component-registry", "list", "registry"]), "a\\u{a}b\ncard\n");
    assert_eq!(run(&["component-registry", "add", "registry", "a\nb", "out\n"]), "out\\u{a}/components/a\\u{a}b.rs\n");
    for args in [&["lint", "no\nfile"][..], &["component-registry", "list", "no\nfolder"]] {
        let said = run(args);
        assert_eq!(said.matches('\n').count(), 1, "{said:?}");
    }
    fs::remove_dir_all(&work).unwrap();
}

// Windows: a folder that is held stays, and so does each above it.
#[test]
#[cfg(all(windows, panic = "unwind"))]
fn a_held_folder_and_those_above_it_stay_where_they_are() {
    use crate::registry::pinned::hold;
    let work = folder("held");
    fs::create_dir_all(work.join("a/b/c")).unwrap();
    let root = fs::canonicalize(&work).unwrap();
    let inner = root.join("a").join("b").join("c");
    let held = hold(&inner).unwrap();
    for at in inner.ancestors().take(3) {
        assert!(fs::rename(at, at.with_extension("moved")).is_err(), "renamed {}", at.display());
    }
    assert!(fs::remove_dir(&inner).is_err(), "removed");
    drop(held);
    fs::rename(&inner, inner.with_extension("moved")).unwrap();
    fs::remove_dir_all(&work).unwrap();
}

// Windows: a junction put where a checked folder or file was, as another writer can.
#[test]
#[cfg(all(windows, panic = "unwind"))]
fn a_junction_put_in_place_after_the_check_is_seen_at_the_open() {
    use crate::registry::{create_inside, open_inside, pinned::create_here};
    let work = folder("junctions");
    let registry = work.join("registry");
    let project = work.join("project");
    let outside = work.join("outside");
    fixture(&registry);
    fs::create_dir(&project).unwrap();
    fs::create_dir(&outside).unwrap();
    fs::write(outside.join("card.rs"), "secret").unwrap();
    let root = fs::canonicalize(&registry).unwrap();
    assert!(open_inside(&root.join("card.rs"), &root).is_ok());

    make_folder_link(&outside, &registry.join("sub"));
    make_folder_link(&outside, &registry.join("linked.rs"));
    for path in [root.join("sub").join("card.rs"), root.join("linked.rs")] {
        let error = open_inside(&path, &root).unwrap_err();
        assert_eq!(error.kind(), io::ErrorKind::PermissionDenied, "{error}");
    }

    let root = fs::canonicalize(&project).unwrap();
    make_folder_link(&outside, &project.join("components"));
    let new = root.join("components").join("new.rs");
    let error = create_inside(&new, &root).unwrap_err();
    assert_eq!(error.kind(), io::ErrorKind::PermissionDenied, "{error}");
    assert!(!outside.join("new.rs").exists());
    // The look after the file is made, for a folder that became a junction while it was held.
    let error = create_here(&new).unwrap_err();
    assert_eq!(error.kind(), io::ErrorKind::PermissionDenied, "{error}");
    assert!(!outside.join("new.rs").exists(), "left behind");
    let _ = fs::remove_dir_all(&work);
}
