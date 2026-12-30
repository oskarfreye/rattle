#!/bin/bash
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
#
# rattle.sh PACKAGE [CRATE...]: builds the crates of stack/ with the Rattle compiler, and runs their tests.
#
# test.sh does the same with rustc. This one is for the compiler that Rattle is: the stack is plain Rust that
# Rattle takes as it is (a .rs file is in the Rust dialect), so what rustc builds and Rattle refuses, or
# builds and runs differently, is a fault in one of them, and this finds it.
#
# PACKAGE is a folder with rattle (the compiler) and std/ (the standard library, built: core.rti,
# core.rtc, core.rtg and core.rts for each of its seven crates), as the unofficial packages of the compiler
# ship them. Nothing is proved: every build is --unproved, so run this in a sandbox and trust no result as a
# theorem. No Bazel and no network; Python 3.11 or newer writes each crate's test harness. A program that calls C (`runtime` does, on Linux) needs a C compiler, `cc`. STACK_OUT names the folder for the outputs (default: a new one).
# STACK_JOBS (a positive integer, default 4) is how many crates run their tests side by side, STACK_TEST_TIMEOUT (default 60)
# the seconds that one test may take.
#
# On a Mac it makes and runs programs for Apple silicon. It needs a newer bash than macOS has, and `timeout`: run it as
# `$(brew --prefix)/bin/bash stack/rattle.sh PACKAGE` after `brew install bash coreutils`. std/ needs no core.rts there.
#
# For each crate, in the order of test.sh: its library, then its tests, then each test in a process of its
# own (by the harness of `cargo rattle test`, so that a test can start itself again), and the programs
# (src/main.rs) of the crates that have one. notes is also started and asked for /health.
# HTTP tests also read the proved texts outside src/. See http/test_root.rs.
#
# What does not pass yet is listed below, each with its reason. The list has to stay true in both directions:
# a crate or a test that fails and is not listed is an error, and one that is listed and passes is an error,
# so whoever fixes it also deletes its line. The exit status is 0 only when both hold.
set -uo pipefail
cd "$(dirname "$0")"

# With macOS's bash 3.2 it would end with exit status 0 and no test run.
if [ $((BASH_VERSINFO[0] * 100 + BASH_VERSINFO[1])) -lt 404 ] || ! command -v timeout > /dev/null; then
  echo "rattle.sh: needs bash 4.4 or newer, and timeout (on a Mac: brew install bash coreutils)" >&2
  exit 2
fi

# ---- what does not pass yet: "crate|reason" or "crate::path::of::the_test|reason" ----------------------

# Left out, and not in the lists below: a test or module under `#[cfg(panic = "unwind")]` is in the build with rustc
# and not in the build with Rattle, whose `panic` is "abort". The script does not check this list; whoever makes one
# of them work under Rattle deletes its attribute and its line here.
#   ui: tests::html::translated_html_compiles_and_renders_back_to_the_same_page,
#       tests::markup::a_misspelled_name_is_a_compile_error_at_the_markup,
#       tests::props::a_missing_required_prop_is_a_compile_error_and_a_missing_optional_one_is_not
#       (they run rustc with std::process::Command, which Rattle's std does not have)
#   ui-state: tests::components (6 tests) and, in tests::devtools, a_component_logs_once_to_every_sink_in_order and
#       the_inspector_shows_the_live_tree_and_the_signals (they pass function items to Scope::child or Tree::render,
#       and a function item is not Any under Rattle, which Tree asks for with TypeId::of::<F>())
#   ws: tests::handshake::every_example_of_the_readme_checks_the_origin_before_it_takes_the_socket (it reads the
#       README, which is outside src/)
#   bindgen: tests::a_program_calls_c_through_the_written_module (runs rustc)
#   cbindgen: tests::a_c_program_calls_the_crate_through_the_header (runs rustc)
#   image: memory_tests (1 test; it has a #[global_allocator], and under Rattle the program that runs the tests sets one)
#   rpc: tests::a_client_build_holds_no_server_body (runs rustc) and
#       form::tests::a_form_with_a_file_reaches_the_function_the_same_with_or_without_a_script (runs node),
#       both with std::process::Command
#   server: tests::h2::memory, and rpc: tests::memory (they count memory with a #[global_allocator], and under Rattle
#       the program that runs the tests sets one)

# The library does not build. Its dependents are not built either, and are not listed.
KNOWN_LIBRARY=(
  "lsp|Rattle's std has no std::os::unix::process::CommandExt"
)

# The library builds, but its tests do not.
KNOWN_TESTS_DO_NOT_BUILD=(
  "ui_state|Rattle asks for a sized type in Mapped<User, str> in tests/mapped.rs"
  "foreign|it has no tests, and Rattle's test-list refuses that"
)

# The test builds and runs, and fails.
KNOWN_TEST_FAILS=(
  "runtime::tests::executor::a_panic_fails_only_its_task|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "runtime::tests::executor::block_on_inside_block_on_is_refused|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "client::pool::tests::a_poisoned_idle_lock_is_recovered|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "server::tests::head_errors_send_no_body|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "server::tests::h2::the_server_answers_errors_as_over_http_1|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "server::tests::asynch::a_streamed_response_gets_the_answer_of_the_thread_mode|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "server::tests::asynch::a_head_request_gets_no_body_after_a_failure_past_the_head|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "server::tests::asynch::a_panicking_handler_gets_500_and_the_server_keeps_serving|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "server::tests::asynch::a_101_hands_the_socket_over_and_a_switch_that_cannot_be_served_is_refused|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "server::tests::asynch::two_thousand_idle_connections_and_active_requests_are_served_by_a_fixed_number_of_threads|a Rattle thread's name does not reach the system, and the test counts threads by it"
  "server::tests::transport::a_connection_that_fails_to_set_up_is_closed_unanswered_counted_and_leaves_its_place|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "jobs::tests::a_queue_retries_failures_with_doubling_waits_and_shuts_down_gracefully|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "log::tests::a_writer_that_panics_is_a_lost_line_and_the_sink_goes_on|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "log::tests::a_5xx_is_an_error_line_and_a_panic_is_500_and_goes_on_to_the_server|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "middleware::tests::layers_see_a_404_and_a_405_and_a_panic_skips_them|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "server::tests::a_panicking_handler_gets_500|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "server::tests::the_server_answers_over_a_real_socket_and_survives_a_panic|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "server::tests::a_panicking_handler_closes_the_connection|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "server::tests::a_streamed_body_that_fails_is_cut_with_no_end_and_the_connection_closes|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "server::tests::a_failure_in_the_first_piece_gives_a_clean_500_not_a_cut_200|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "server::tests::switch::a_101_hands_the_socket_over_with_the_bytes_read_past_the_request|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "ui_live::tests::a_handler_that_panics_ends_only_its_session|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "ui_live::tests::a_state_that_panics_while_it_is_dropped_ends_no_other_connection|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "metrics::tests::a_check_that_panics_fails_alone_and_runs_again_next_time|a panic aborts the process under Rattle, so catch_unwind catches nothing"
  "metrics::tests::requests_are_counted_and_timed_by_method_route_pattern_and_status|a panic aborts the process under Rattle, so catch_unwind catches nothing"
)
# ---------------------------------------------------------------------------------------------------------

# folder:crate_name:dependencies (comma separated crate names), in build order: the list of test.sh
CRATES=()
while IFS=: read -r folder name deps; do CRATES+=("$folder:$name:$deps"); done < <(sed -n '/^CRATES=(/,/^)/p' test.sh | grep '"' | tr -d ' "')
# crypto calls foreign on Windows alone. On a Mac foreign holds the calls to AppKit and WebKit, which Rattle does not
# build yet (they need statics in `extern` blocks), so there crypto and the crates that use it are built without it.
if [ "$(uname -s)" = Darwin ]; then
  for i in "${!CRATES[@]}"; do
    [ "${CRATES[i]}" != crypto:crypto:foreign ] || CRATES[i]=crypto:crypto:
  done
fi

if [ $# -lt 1 ] || [ ! -x "$1/rattle" ] || [ ! -f "$1/std/std.rti" ]; then
  echo "usage: rattle.sh PACKAGE [CRATE...]   (PACKAGE holds rattle and std/)" >&2
  exit 2
fi
package=$(cd "$1" && pwd)
shift
for crate in "$@"; do
  for spec in "${CRATES[@]}"; do
    [[ ${spec%%:*} == "$crate" ]] && continue 2
  done
  printf 'rattle.sh: unknown crate %q\n' "$crate" >&2
  exit 2
done
want=" $* "

jobs_limit=${STACK_JOBS:-4}
if ! [ "$jobs_limit" -gt 0 ] 2>/dev/null; then
  echo "rattle.sh: STACK_JOBS must be a positive integer" >&2
  exit 2
fi

rattle=$package/rattle
std=$package/std
libraries=core,os,access,heap,global,alloc,std
<<<<<<< HEAD
harness_source=$(cd ../rattle/bazel/harness && pwd)
out=${STACK_OUT:-$(mktemp -d)}
mkdir -p "$out" && out=$(cd "$out" && pwd -P) || exit 2
mkdir -p "$out"/{lib,tests,run,log,harness,programs}
cp "$harness_source/plain.rt" "$harness_source/protocol.rt" "$out/harness/"
||||||| 12ee6de17
harness_source=$(cd ../rattle/bazel/harness && pwd)
out=$(realpath -m "${STACK_OUT:-$(mktemp -d)}")
mkdir -p "$out"/{lib,tests,run,log,harness,programs}
cp "$harness_source/plain.rt" "$harness_source/protocol.rt" "$out/harness/"
=======
out=${STACK_OUT:-$(mktemp -d "${TMPDIR:-/tmp}/stack.XXXXXXXX")} || exit 2
mkdir -p -- "$out" || exit 2
resolved=$(realpath -- "$out") || exit 2
# Command substitution strips trailing newlines, which can name a different directory.
if ! [ "$out" -ef "$resolved" ]; then
  echo "rattle.sh: could not resolve the output directory" >&2
  exit 2
fi
out=$resolved
mkdir -p "$out"/{lib,tests,run,log,harness,programs} || exit 2
>>>>>>> f15bb4b430c8
here=$(pwd)

declare -A folder_of deps_of
for spec in "${CRATES[@]}"; do
  IFS=: read -r folder name deps <<< "$spec"
  folder_of[$name]=$folder
  deps_of[$name]=$deps
done

# On a Mac: the steps that read source take the target from #717 on, and an older compiler refuses it there. `object`
# and `link` make x86-64 alone, so `build` makes each program from the interfaces and bodies.
target=() mac=
if [ "$(uname -s)" = Darwin ]; then
  mac=yes
  if "$rattle" --print cfg --target arm64-macos > /dev/null 2>&1; then target=(--target arm64-macos); fi
fi
declare -A std_deps=([core]= [os]=,core [global]=,core [access]=,core,os [alloc]=,core,global [heap]=,core,os,access,alloc
  [std]=,core,os,access,heap,global,alloc)

# The interface options for a crate: the standard library's, and each direct dependency's from $2.
interfaces() {
  local name=$1 where=$2 dep
  for dep in core alloc std; do printf '%s\n' --interface "$std/$dep.rti" --codegen-interface "$std/$dep.rtc"; done
  for dep in ${deps_of[$name]//,/ }; do printf '%s\n' --interface "$where/$dep.rti" --codegen-interface "$where/$dep.rtc"; done
}

# The crates below one, in build order, without it.
below_seen=
below_walk() {
  local dep
  for dep in ${deps_of[$1]//,/ }; do below_walk "$dep"; done
  [[ " $below_seen " == *" $1 "* ]] || below_seen+=" $1"
}
below() { below_seen=; below_walk "$1"; local c; for c in $below_seen; do [ "$c" = "$1" ] || echo "$c"; done; }

# build_crate NAME ROOT WHERE [--tests]: interface, bodies and object of one crate into WHERE
build_crate() {
  local name=$1 root=$2 where=$3 tests=${4:-} dep
  local common=("${target[@]}" --library-crates "$libraries" --crate-name "$name" ${tests:+$tests})
  local opts=(); mapfile -t opts < <(interfaces "$name" "$out/lib")
  local exports=() lib; for lib in ${libraries//,/ }; do exports+=("$std/$lib.rtg"); done
  for dep in $(below "$name"); do exports+=("$out/lib/$dep.rtg"); done
  mkdir -p "$where"
  "$rattle" interface "${common[@]}" --output "$where/$name.rti" --codegen-output "$where/$name.rtc" "${opts[@]}" "$root" &&
  "$rattle" bodies "${common[@]}" --output "$where/$name.rtb" --export-output "$where/$name.rtg" "${opts[@]}" "$root" || return
  [ -z "$mac" ] || return 0
  "$rattle" object "${common[@]}" --output "$where/$name.rto" "$where/$name.rtb" "${exports[@]}" &&
  ln -sfn "$name.rto" "$where/$name.rts"
}

# link_program NAME ROOT DIRECT_DEPENDENCIES TESTS_CRATE_DIR: a program (or harness) crate NAME, linked to every crate below
link_program() {
  local name=$1 root=$2 direct=$3 tested=${4:-} dep lib
  local common=("${target[@]}" --library-crates "$libraries" --crate-name "$name") opts=() exports=() objects=() crates=() seen=
  for lib in core alloc std; do opts+=(--interface "$std/$lib.rti" --codegen-interface "$std/$lib.rtc"); done
  for lib in ${libraries//,/ }; do exports+=("$std/$lib.rtg"); objects+=("$std/$lib.rts"); done
  for lib in core os global access alloc heap std; do crates+=("$lib=$std/$lib.rti${std_deps[$lib]}"); done
  for dep in $direct; do
    local where=$out/lib; [ "$dep" = "$tested" ] && where=$out/tests
    opts+=(--interface "$where/$dep.rti" --codegen-interface "$where/$dep.rtc")
    for lib in $(below "$dep") "$dep"; do
      [[ " $seen " == *" $lib "* ]] && continue
      seen+=" $lib"
      where=$out/lib; [ "$lib" = "$tested" ] && where=$out/tests
      exports+=("$where/$lib.rtg"); objects+=("$where/$lib.rts")
      crates+=("$lib=$where/$lib.rti,core,alloc,std${deps_of[$lib]:+,${deps_of[$lib]}}")
    done
  done
  "$rattle" interface "${common[@]}" --output "$out/programs/$name.rti" --codegen-output "$out/programs/$name.rtc" "${opts[@]}" "$root" &&
  "$rattle" bodies "${common[@]}" --output "$out/programs/$name.rtb" --export-output "$out/programs/$name.rtg" "${opts[@]}" "$root" || return
  if [ -n "$mac" ]; then
    "$rattle" build --unproved --target arm64-macos --library-crates "$libraries" --crate-name "$name" \
      --output "$out/programs/$name" "${crates[@]}" "$name=$out/programs/$name.rti,core,alloc,std$(printf ',%s' $direct)"
    return
  fi
  "$rattle" object "${common[@]}" --output "$out/programs/$name.rto" "$out/programs/$name.rtb" "${exports[@]}" &&
  link_objects "$name" "${objects[@]}" "$out/programs/$name.rto"
}

# link_objects NAME OBJECTS...: the program. One that calls C (runtime's epoll) is refused without an image, so
# for that one the C compiler first links an image with libc, as rattle/compiler/backend/abi/ffi/README.md says.
link_objects() {
  local name=$1 said; shift
  local link=("$rattle" link --unproved --library-crates "$libraries" --crate-name "$name" --output "$out/programs/$name")
  said=$("${link[@]}" "$@" 2>&1) && return 0
  case $said in
    *'needs an `--image`'*) ;;
    *) printf '%s\n' "$said"; return 1 ;;
  esac
  "$rattle" imports --crate-name "$name" --output "$out/programs/$name.imports.o" "$@" &&
  cc "$out/programs/$name.imports.o" -o "$out/programs/$name.image" &&
  "${link[@]}" --image "$out/programs/$name.image" "$@"
}

first_error() { grep -m1 '^error' "$1" | cut -c1-200; }
selected() { [ -z "${want// /}" ] || [[ $want == *" $1 "* ]]; }

# ---- the libraries, in order ------------------------------------------------------------------------------
echo "== libraries"
for spec in "${CRATES[@]}"; do
  IFS=: read -r folder name deps <<< "$spec"
  blocked=
  for dep in ${deps//,/ }; do
    [ "$(cat "$out/log/$dep.lib" 2>/dev/null)" = ok ] || blocked=$dep
  done
  if [ -n "$blocked" ]; then
    echo "blocked:$blocked" > "$out/log/$name.lib" || exit 2
    echo "  $folder: not built, since $blocked did not build"
    continue
  fi
  if build_crate "$name" "$here/$folder/src/lib.rs" "$out/lib" > "$out/log/$name.lib.log" 2>&1; then
    echo ok > "$out/log/$name.lib" || exit 2
    echo "  $folder: ok"
  else
    echo failed > "$out/log/$name.lib" || exit 2
    echo "  $folder: FAILED: $(first_error "$out/log/$name.lib.log")"
  fi
done

# Rattle's `include_str!` reads nothing outside the folder of the crate's root, and the tests of these crates read
# files beside src/ (tls: the proved texts of crypto/tls). Their tests are built from a copy, whose root is lib.rs
# with a `#[path]` for each module, one folder above the crate: from there, what they read is inside.
copied_test_root() {
  local folder=$1 root=$out/roots/$1/test_root.rs
  mkdir -p "$out/roots/$folder/$folder"
  cp -R "$here/$folder/." "$out/roots/$folder/$folder/"
  if [ "$folder" = tls ]; then
    mkdir -p "$out/roots/tls/crypto"
    cp -R "$here/crypto/tls" "$out/roots/tls/crypto/"
  elif [ "$folder" = ui-web ]; then
    # lib.rs reads ui.js beside itself. Its tests read hydrate.js one folder above src/.
    cp "$here/ui-web/src/ui.js" "$out/roots/ui-web/"
  fi
  awk -v dir="$folder/src" '/^(pub(\(crate\))? )?mod [a-z0-9_]+;/ { name = $NF; sub(";", "", name)
    printf "#[path = \"%s/%s.rs\"]\n", dir, name } { print }' "$here/$folder/src/lib.rs" > "$root"
  echo "$root"
}

# ---- one crate's tests: build with --tests, list, build the harness, run each test -----------------------
run_crate() {
  local folder=$1 name=$2 deps=$3 id test expected text status reason passed=0 failed=0
  local log=$out/log/$name root=$here/$folder/src/lib.rs
  [ "$folder" != http ] || root=$here/http/test_root.rs
  case $folder in crypto|tls|deploy|ui-web) root=$(copied_test_root "$folder") ;; esac
  [ "$(cat "$out/log/$name.lib")" = ok ] || { echo "no library" > "$log.tests"; return; }
  if ! build_crate "$name" "$root" "$out/tests" --tests > "$log.tests.log" 2>&1; then
    echo "failed to build" > "$log.tests"; first_error "$log.tests.log" >> "$log.tests"; return
  fi
  local opts=(); mapfile -t opts < <(interfaces "$name" "$out/lib")
  if ! "$rattle" test-list "${target[@]}" --library-crates "$libraries" --crate-name "$name" --tests --output "$log.list" "${opts[@]}" "$root" > "$log.list.log" 2>&1; then
    echo "failed to list" > "$log.tests"; first_error "$log.list.log" >> "$log.tests"; return
  fi
  # The harness of `cargo rattle test`, which also reads the arguments that a test starting itself gives.
  if ! python3 -c 'import importlib.machinery as m, sys
rattle = m.SourceFileLoader("cargo_rattle", "cargo-rattle/cargo-rattle").load_module()
tests = rattle.parse_test_list(open(sys.argv[1], encoding="utf-8").read())
open(sys.argv[2], "w", encoding="utf-8", newline="\n").write(rattle._harness_text(False, tests))' \
      "$log.list" "$out/harness/$name.rt" 2> "$log.harness.log" ||
    ! link_program "${name}_tests" "$out/harness/$name.rt" "$name" "$name" > "$log.harness.log" 2>&1; then
    echo "failed to link the harness" > "$log.tests"; first_error "$log.harness.log" >> "$log.tests"; return
  fi
  : > "$log.results"
  while read -r id test expected text; do
    if [ "$expected" = ignored ]; then echo "ignored $test" >> "$log.results"; continue; fi
    status=0
    { timeout "${STACK_TEST_TIMEOUT:-60}" "$out/programs/${name}_tests" "$id" < /dev/null > "$log.$id.out" 2>&1; } 2> /dev/null || status=$?
    reason=
    case $status in
      50) ;;
      132) reason=panicked ;;
      133) reason="ran out of room" ;;
      124) reason="timed out" ;;
      51) reason="returned an error" ;;
      *) reason="status $status" ;;
    esac
    # #[should_panic]: a panic passes, and with a text, the text has to be in the message (the text is in hexadecimal)
    if [ "$expected" = panics ]; then
      if [ $status = 132 ] && grep -qF -- "$(printf "$(sed 's/../\\x&/g' <<< "$text")")" "$log.$id.out"; then reason=; else reason=${reason:-"did not panic"}; fi
    fi
    if [ -z "$reason" ]; then echo "ok $test" >> "$log.results"; else echo "FAILED $test: $reason" >> "$log.results"; fi
  done < "$log.list"
  echo ran > "$log.tests"
}

echo "== tests"
for spec in "${CRATES[@]}"; do
  IFS=: read -r folder name deps <<< "$spec"
  selected "$folder" || continue
  run_crate "$folder" "$name" "$deps" &
  # a few at a time
  while [ "$(jobs -rp | wc -l)" -ge "$jobs_limit" ]; do wait -n; done
done
wait

# ---- programs ---------------------------------------------------------------------------------------------
echo "== programs"
for spec in "${CRATES[@]}"; do
  IFS=: read -r folder name deps <<< "$spec"
  selected "$folder" || continue
  [ -f "$folder/src/main.rs" ] || continue
  [ "$(cat "$out/log/$name.lib")" = ok ] || continue
  direct="$name ${deps//,/ }"
  if link_program "${name}_main" "$here/$folder/src/main.rs" "$direct" > "$out/log/$name.main.log" 2>&1; then
    echo ok > "$out/log/$name.main"; echo "  $folder: built"
  else
    echo failed > "$out/log/$name.main"; echo "  $folder: FAILED: $(first_error "$out/log/$name.main.log")"
  fi
done

# notes: start it and ask for /health
if [ "$(cat "$out/log/notes.main" 2>/dev/null)" = ok ]; then
  port=$((20000 + RANDOM % 20000))
  NOTES_DB="$out/run/notes.db" "$out/programs/notes_main" "127.0.0.1:$port" > "$out/log/notes.run" 2>&1 &
  server=$!
  answer=
  for _ in $(seq 1 50); do
    if exec 3<> "/dev/tcp/127.0.0.1/$port" 2> /dev/null; then
      printf 'GET /health HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n' >&3
      answer=$(timeout 5 cat <&3); exec 3>&-
      break
    fi
    sleep 0.1
  done
  kill "$server" 2> /dev/null; wait "$server" 2> /dev/null
  if [[ $answer == "HTTP/1.1 200 OK"* && $answer == *$'\r\n\r\nok' ]]; then echo "  notes: answers GET /health"; echo ok > "$out/log/notes.smoke"
  else echo "  notes: FAILED to answer GET /health: ${answer:0:80}"; echo failed > "$out/log/notes.smoke"; fi
fi

# ---- the verdict ------------------------------------------------------------------------------------------
echo "== results"
problems=0
problem() { echo "ERROR: $*"; problems=$((problems + 1)); }
listed() { local entry; for entry in "${@:2}"; do [ "${entry%%|*}" = "$1" ] && { echo "${entry#*|}"; return 0; }; done; return 1; }

printf '%-14s %-9s %-26s %s\n' crate library tests "passed/failed"
for spec in "${CRATES[@]}"; do
  IFS=: read -r folder name deps <<< "$spec"
  selected "$folder" || continue
  IFS= read -r lib < "$out/log/$name.lib" || exit 2
  tests=$(head -1 "$out/log/$name.tests" 2> /dev/null || echo "-")
  counts=-
  if reason=$(listed "$name" "${KNOWN_LIBRARY[@]}"); then
    [ "$lib" = failed ] || problem "$name: listed in KNOWN_LIBRARY, but its library is $lib: delete the line if it builds ($reason)"
  else
    # In a run of every crate, one that is blocked by another is no news: the one below is judged on its own. A run of
    # named crates judges those alone, so there it is an error: nothing of the crate was tested.
    [ "$lib" = failed ] && problem "$name: the library does not build and is not listed: $(first_error "$out/log/$name.lib.log")"
    [[ -n ${want// /} && $lib == blocked:* ]] && problem "$name: not built, since ${lib#blocked:} did not build, so no test of it ran"
  fi
  # The one below is not judged when it was not asked for. Without this, `rattle.sh PACKAGE guide` passed with
  # nothing of the guide built.
  below_failed=$name
  below_status=$lib
  while [[ $below_status == blocked:* ]]; do
    below_failed=${below_status#blocked:}
    IFS= read -r below_status < "$out/log/$below_failed.lib" || exit 2
  done
  if [ "$below_failed" != "$name" ] && ! selected "${folder_of[$below_failed]}" && ! listed "$below_failed" "${KNOWN_LIBRARY[@]}" > /dev/null; then
    problem "$name: not built, since ${folder_of[$below_failed]} does not build: $(first_error "$out/log/$below_failed.lib.log")"
  fi
  if [ "$lib" = ok ]; then
    if reason=$(listed "$name" "${KNOWN_TESTS_DO_NOT_BUILD[@]}"); then
      [ "$tests" = ran ] && problem "$name: the tests build and run now: delete it from KNOWN_TESTS_DO_NOT_BUILD ($reason)"
    else
      [ "$tests" = ran ] || problem "$name: the tests did not run and the crate is not listed: $(sed -n 2p "$out/log/$name.tests" 2> /dev/null)"
    fi
  fi
  if [ "$tests" = ran ]; then
    p=$(grep -c '^ok ' "$out/log/$name.results"); f=$(grep -c '^FAILED ' "$out/log/$name.results"); counts="$p/$f"
    while read -r line; do
      test=${line#FAILED }; test=${test%%: *}
      listed "$test" "${KNOWN_TEST_FAILS[@]}" > /dev/null || problem "$test fails and is not listed (see $out/log/$name.results)"
    done < <(grep '^FAILED ' "$out/log/$name.results")
    for entry in "${KNOWN_TEST_FAILS[@]}"; do
      test=${entry%%|*}
      [[ $test == "$name"::* ]] || continue
      if grep -qF "ok $test" "$out/log/$name.results"; then problem "$test passes now: delete it from KNOWN_TEST_FAILS"
      elif ! grep -qF "FAILED $test: " "$out/log/$name.results"; then problem "$test is listed but is not one of the crate's tests"; fi
    done
  fi
  printf '%-14s %-9s %-26s %s\n' "$folder" "${lib/blocked:/blocked by }" "${tests:0:26}" "$counts"
done
for spec in "${CRATES[@]}"; do
  IFS=: read -r folder name deps <<< "$spec"
  selected "$folder" || continue
  [ -f "$out/log/$name.main" ] && [ "$(cat "$out/log/$name.main")" != ok ] && problem "$name: the program does not build"
done
[ -f "$out/log/notes.smoke" ] && [ "$(cat "$out/log/notes.smoke")" != ok ] && problem "notes does not answer GET /health"
if [ $problems -ne 0 ]; then echo "rattle.sh: $problems problem(s); outputs are in $out"; exit 1; fi
echo "rattle.sh: everything is as listed (outputs: $out)"
