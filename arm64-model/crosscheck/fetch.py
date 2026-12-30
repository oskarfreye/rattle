# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
# Runs in a container WITH network: fetches Lean 4.36.0 and DeepMind's repo (pinned commit) into /v (volume w25-arm64cmp).
import urllib.request, zipfile, tarfile, os, sys, hashlib
V="/v"
SHA="af5086ea93b3b41e989462d01991333ff78d5553"
def get(url, dst):
    print("get", url, flush=True)
    urllib.request.urlretrieve(url, dst)
    print(os.path.getsize(dst), flush=True)
if not os.path.isdir(V+"/lean-4.36.0-linux"):
  get("https://github.com/leanprover/lean4/releases/download/v4.36.0/lean-4.36.0-linux.zip", V+"/lean.zip")
  with zipfile.ZipFile(V+"/lean.zip") as z:
    for i in z.infolist():
        p=z.extract(i, V)
        mode=i.external_attr>>16
        if mode: os.chmod(p, mode)
  os.remove(V+"/lean.zip")
get("https://codeload.github.com/google-deepmind/code-verification/tar.gz/"+SHA, V+"/dm.tgz")
want=("arm64-semantics/","LICENSE","README.md")
skip=("arm64-semantics/CaseStudies","arm64-semantics/third_party","arm64-semantics/Arm64/Testing/Fixtures")
with tarfile.open(V+"/dm.tgz") as t:
    for m in t:
        rel=m.name.split("/",1)[1] if "/" in m.name else ""
        if rel.startswith(want) and not rel.startswith(skip) and m.isfile():
            m.name="dm/"+rel
            t.extract(m, V)
os.remove(V+"/dm.tgz")
print(os.listdir(V)); print(os.listdir(V+"/dm/arm64-semantics"))
