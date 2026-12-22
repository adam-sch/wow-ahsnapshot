"""Tests for the update channel: `push` publishing <shared folder>/dist, and the Windows
uploader (tools/windows/ahs-upload.ps1) installing the addon and updating itself from it.

    python tests/dist_test.py

The uploader part runs only where Windows PowerShell (also from WSL) or pwsh is available;
otherwise it is reported as skipped.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analyzer"))
from ahsnap import serve, sync  # noqa: E402

SCRIPT = ROOT / "tools" / "windows" / "ahs-upload.ps1"
TOC = b"## Interface: 16001\n## Title: AHSnapshot\n## Version: 1.2.0\n\nAHSnapshot.lua\n"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_source(root: Path, lua: bytes = b"-- addon v1\n", toc: bytes = TOC, script: bytes | None = None) -> Path:
    """A checkout-shaped folder: addon/AHSnapshot/* and tools/windows/ahs-upload.ps1."""
    addon = root / sync.ADDON_SRC
    addon.mkdir(parents=True, exist_ok=True)
    (addon / "AHSnapshot.lua").write_bytes(lua)
    (addon / "AHSnapshot.toc").write_bytes(toc)
    tools = root / "tools" / "windows"
    tools.mkdir(parents=True, exist_ok=True)
    (tools / sync.UPLOADER).write_bytes(script if script is not None else SCRIPT.read_bytes())
    return root


def stamps(folder: Path) -> dict[str, int]:
    return {p.relative_to(folder).as_posix(): p.stat().st_mtime_ns for p in folder.rglob("*") if p.is_file()}


def python_checks(tmp: Path, checks: list) -> None:
    src = make_source(tmp / "src")
    share = tmp / "share"
    share.mkdir()
    dist = share / sync.DIST_DIR

    r = sync.publish_dist(share, root=src, use_git=False, machine="HUB")
    m = json.loads((dist / sync.MANIFEST).read_text(encoding="ascii"))
    checks.append(("first publish writes the addon, the uploader and the manifest",
                   r.manifest_written and sorted(r.written) == ["AHSnapshot/AHSnapshot.lua", "AHSnapshot/AHSnapshot.toc",
                                                                "ahs-upload.ps1"]))
    checks.append(("manifest names the addon version, interface and files",
                   m["format"] == 1 and m["addon"]["folder"] == "AHSnapshot" and m["addon"]["version"] == "1.2.0"
                   and m["addon"]["interface"] == "16001"
                   and [f["path"] for f in m["addon"]["files"]] == ["AHSnapshot.lua", "AHSnapshot.toc"]
                   and m["uploader"]["path"] == "ahs-upload.ps1" and m["host"] == "HUB"))
    checks.append(("manifest hashes and sizes match the published files and the source",
                   all(f["sha256"] == sha((dist / "AHSnapshot" / f["path"]).read_bytes())
                       == sha((src / sync.ADDON_SRC / f["path"]).read_bytes())
                       and f["size"] == (dist / "AHSnapshot" / f["path"]).stat().st_size for f in m["addon"]["files"])
                   and m["uploader"]["sha256"] == sha((dist / "ahs-upload.ps1").read_bytes()) == sha(SCRIPT.read_bytes())))
    checks.append(("no temporary files left behind", not list(dist.rglob("*.tmp"))))

    before = stamps(dist)
    r = sync.publish_dist(share, root=src, use_git=False, machine="HUB")
    checks.append(("publishing unchanged files writes nothing (not even the manifest)",
                   not r.written and not r.manifest_written and stamps(dist) == before))

    # every write goes through a temporary name, and the manifest is renamed last
    (src / sync.ADDON_SRC / "AHSnapshot.lua").write_bytes(b"-- addon v2\n")
    renames = []
    real_replace = os.replace

    def spy(a, b):
        renames.append((Path(a).name, Path(b).name))
        real_replace(a, b)
    sync.os.replace = spy
    try:
        r = sync.publish_dist(share, root=src, use_git=False, machine="HUB")
    finally:
        sync.os.replace = real_replace
    m2 = json.loads((dist / sync.MANIFEST).read_text(encoding="ascii"))
    checks.append(("a changed file is rewritten alone, then the manifest",
                   r.written == ["AHSnapshot/AHSnapshot.lua"] and r.manifest_written
                   and [b for _, b in renames] == ["AHSnapshot.lua", "manifest.json"]
                   and all(a == b + ".HUB.tmp" for a, b in renames)))
    checks.append(("manifest hash follows the change",
                   m2["addon"]["files"][0]["sha256"] == sha(b"-- addon v2\n")
                   and m2["addon"]["files"][1]["sha256"] == m["addon"]["files"][1]["sha256"]))

    (src / sync.ADDON_SRC / "Extra.lua").write_bytes(b"-- extra\n")
    sync.publish_dist(share, root=src, use_git=False, machine="HUB")
    (src / sync.ADDON_SRC / "Extra.lua").unlink()
    r = sync.publish_dist(share, root=src, use_git=False, machine="HUB")
    checks.append(("a file dropped from the addon is removed from dist",
                   r.removed == ["AHSnapshot/Extra.lua"] and not (dist / "AHSnapshot" / "Extra.lua").exists()))

    # an older checkout (e.g. a gaming PC that runs push) never downgrades the shared folder
    newer = json.loads((dist / sync.MANIFEST).read_text())
    newer["addon"]["version"] = "1.10.0"
    (dist / sync.MANIFEST).write_text(json.dumps(newer))
    before = stamps(dist)
    r = sync.publish_dist(share, root=src, use_git=False, machine="OLD-PC")
    checks.append(("an older checkout does not overwrite a newer published addon",
                   r.skipped and "newer" in r.skipped and stamps(dist) == before))

    (dist / sync.MANIFEST).write_text("{ not json")
    r = sync.publish_dist(share, root=src, use_git=False, machine="HUB")
    checks.append(("a corrupt manifest is replaced", r.manifest_written
                   and sync.read_manifest(dist / sync.MANIFEST)["addon"]["version"] == "1.2.0"))

    # in a git checkout, only committed content is published
    repo = make_source(tmp / "repo")
    git = ["git", "-C", str(repo), "-c", "user.name=test", "-c", "user.email=test@example.invalid",
           "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(git + ["add", "-A"], check=True)
    subprocess.run(git + ["commit", "-qm", "test"], check=True)
    (repo / sync.ADDON_SRC / "AHSnapshot.lua").write_bytes(b"-- work in progress\n")
    share_git = tmp / "share-git"
    share_git.mkdir()
    r = sync.publish_dist(share_git, root=repo, machine="HUB")
    mg = sync.read_manifest(share_git / sync.DIST_DIR / sync.MANIFEST)
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    checks.append(("in a git checkout, uncommitted edits are not published",
                   (share_git / sync.DIST_DIR / "AHSnapshot" / "AHSnapshot.lua").read_bytes() == b"-- addon v1\n"
                   and mg["source"]["commit"] == head and r.source.startswith("commit ")))

    # `push` publishes dist; --no-dist leaves it alone (uses this repo's own checkout)
    share_cli = tmp / "share-cli"
    share_cli.mkdir()
    db = tmp / "empty.sqlite"
    cmd = [sys.executable, str(ROOT / "analyzer" / "ahs.py"), "push", "--to", str(share_cli), "--from-db", "--db", str(db)]
    # a stand-in game install, so the test never touches a real one on this PC
    game = tmp / "game"
    local = game / "_forever_" / "Interface" / "AddOns" / sync.ADDON_FOLDER
    local.mkdir(parents=True)
    (local / "AHSnapshot.toc").write_bytes(TOC.replace(b"1.2.0", b"0.0.1"))
    env = {**os.environ, "WOW_DIR": str(game)}
    subprocess.run(cmd + ["--no-dist"], check=True, capture_output=True, env=env)
    no_dist = not (share_cli / sync.DIST_DIR).exists() and b"0.0.1" in (local / "AHSnapshot.toc").read_bytes()
    out = subprocess.run(cmd, check=True, capture_output=True, text=True, env=env).stdout
    checks.append(("push publishes dist and updates the local addon (--no-dist skips both)",
                   no_dist and "published addon" in out and "addon updated 0.0.1 ->" in out
                   and (local / "AHSnapshot.lua").is_file()
                   and sync.read_manifest(share_cli / sync.DIST_DIR / sync.MANIFEST) is not None))
    checks.append(("uploader script is ASCII (Windows PowerShell 5.1 reads files without a BOM as ANSI)",
                   SCRIPT.read_bytes().isascii()))


# --------------------------------------------------------------------------- uploader

def find_powershell() -> tuple[list[str], callable, Path] | None:
    """(command, local path -> path PowerShell understands, temp folder both can use) or None."""
    win = shutil.which("powershell.exe") or "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
    if os.name == "nt" or (shutil.which("wslpath") and os.path.exists(win)):
        cmd = [win if os.name != "nt" else "powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass"]
        if os.name == "nt":
            return cmd, str, Path(tempfile.gettempdir())
        try:
            temp = subprocess.run(cmd + ["-Command", "[IO.Path]::GetTempPath()"], capture_output=True, text=True,
                                  timeout=60).stdout.strip()
            local = subprocess.run(["wslpath", "-u", temp], capture_output=True, text=True).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return None
        if not local or not Path(local).is_dir():
            return None

        def to_win(p: Path) -> str:
            return subprocess.run(["wslpath", "-w", str(p)], capture_output=True, text=True).stdout.strip()
        return cmd, to_win, Path(local)
    if shutil.which("pwsh"):
        return ["pwsh", "-NoProfile", "-NonInteractive"], str, Path(tempfile.gettempdir())
    return None


def uploader_checks(ps, checks: list) -> None:
    cmd, conv, temp = ps
    tmp = Path(tempfile.mkdtemp(prefix="ahs-dist-ps-", dir=temp))
    try:
        src = make_source(tmp / "src", lua=b"-- addon new\n")
        share = tmp / "share"
        share.mkdir()
        sync.publish_dist(share, root=src, use_git=False, machine="HUB")
        dist = share / sync.DIST_DIR
        wow = tmp / "wow"
        game = wow / "_forever_"
        installed = game / "Interface" / "AddOns" / "AHSnapshot"
        installed.mkdir(parents=True)
        (installed / "AHSnapshot.lua").write_bytes(b"-- addon old\n")
        (installed / "AHSnapshot.toc").write_bytes(TOC.replace(b"1.2.0", b"1.1.0"))
        other = game / "Interface" / "AddOns" / "OtherAddon"
        other.mkdir(parents=True)
        (other / "Other.lua").write_bytes(b"-- someone else's addon\n")
        sv = game / "WTF" / "Account" / "ACCT" / "SavedVariables"
        sv.mkdir(parents=True)
        (sv / "AHSnapshot.lua").write_bytes(b"AHSnapshotDB = {}\n")
        home = tmp / "home"
        home.mkdir()
        me = home / "ahs-upload.ps1"
        old_script = SCRIPT.read_bytes() + b"\r\n# older copy\r\n"
        me.write_bytes(old_script)

        def run(*extra, wow_dir=wow):
            r = subprocess.run(cmd + ["-File", conv(me), "-ShareDir", conv(share), "-WowDir", conv(wow_dir),
                                      "-InstallPath", conv(me), *extra], capture_output=True, text=True, timeout=120)
            return r.returncode, r.stdout + r.stderr

        def run_env():
            r = subprocess.run(cmd + ["-Command", "$env:COMPUTERNAME + '|' + $env:USERNAME"],
                               capture_output=True, text=True, timeout=60)
            return tuple(r.stdout.strip().split("|"))

        def addon_is(lua: bytes) -> bool:
            return (installed / "AHSnapshot.lua").read_bytes() == lua \
                and (installed / "AHSnapshot.toc").read_bytes() == TOC

        code, out = run()
        computer, user = run_env()
        checks.append(("uploader still copies the game file to raw/",
                       code == 0 and len(list((share / "raw").glob("*_ACCT.lua"))) == 1))
        checks.append(("uploader installs the changed addon files", addon_is(b"-- addon new\n")
                       and "updated    addon 1.2.0" in out))
        checks.append(("other addons are left alone", (other / "Other.lua").read_bytes() == b"-- someone else's addon\n"))
        checks.append(("uploader replaces itself and keeps a .bak",
                       me.read_bytes() == SCRIPT.read_bytes() and (home / "ahs-upload.ps1.bak").read_bytes() == old_script))
        checks.append(("no staging files left behind",
                       not list(wow.rglob("*.ahs-update.tmp")) and not (home / "ahs-upload.new.ps1").exists()))

        status_file = share / "status" / f"{computer}_{user}.json"
        st = json.loads(status_file.read_text(encoding="utf-8-sig"))
        checks.append(("status file records the run: PC, user, PowerShell, copies, update, hashes",
                       st["computer"] == computer and st["user"] == user and st["powershell"][:1] in "57"
                       and st["data"] == {"found": 1, "copied": 1} and "addon 1.2.0" in st["last_update"]["action"]
                       and st["script"]["matches_dist"] is True and st["script"]["installed"] is True
                       and [a["version"] for a in st["addon"]] == ["1.2.0"] and st["addon"][0]["matches_dist"] is True
                       and st["last_error"] is None and not list((share / "status").glob("*.tmp"))))
        rep = sync.read_pc_status(share)
        checks.append(("hub reads the PC's status as up to date",
                       [(p.computer, p.up_to_date, p.addon_version) for p in rep.pcs] == [(computer, True, "1.2.0")]))

        code, out = run("-SelfTest")
        checks.append(("-SelfTest exits 0 without copying or writing status",
                       code == 0 and "self-test ok" in out and "copied" not in out
                       and json.loads(status_file.read_text(encoding="utf-8-sig"))["last_run"] == st["last_run"]))

        before = stamps(wow)
        code, out = run()
        checks.append(("second run changes nothing", code == 0 and "updated" not in out and stamps(wow) == before))

        # -Watch: a save is sent within seconds, the hub is told, and its answer brings the new prices
        code, _ = run("-Watch", "-WatchSeconds", "1")
        checks.append(("-Watch does a full run first and can be limited in time", code == 0))
        told, answer = [], [200]

        def hub_import():
            told.append(next((share / "raw").glob("*_ACCT.lua")).read_bytes())
            sync.publish_dist(share, root=make_source(tmp / "src", lua=b"-- new prices %d\n" % len(told)), use_git=False, machine="HUB", notify=url)
            return answer[0] == 200, "imported"
        serve.Handler.importer = staticmethod(hub_import)
        server = serve.make_server(share, 0, "127.0.0.1")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}/import"
        sync.publish_dist(share, root=tmp / "src", use_git=False, machine="HUB", notify=url)
        watcher = subprocess.Popen(cmd + ["-File", conv(me), "-ShareDir", conv(share), "-WowDir", conv(wow), "-InstallPath", conv(me),
                                          "-Watch", "-WatchSeconds", "240"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

        def within(seconds, test) -> float | None:
            began = time.time()
            while time.time() - began < seconds:
                if test():
                    return time.time() - began
                time.sleep(0.5)
            return None

        def raw_now() -> bytes:
            try:
                return next((share / "raw").glob("*_ACCT.lua")).read_bytes()
            except (OSError, StopIteration):
                return b""

        def save(data: bytes) -> None:           # by Windows, like the game: a file changed from WSL gives no signal there
            target = conv(sv / "AHSnapshot.lua")
            subprocess.run(cmd + ["-Command", f"[IO.File]::WriteAllText('{target}', '{data.decode()}')"], capture_output=True, timeout=60)
        try:
            time.sleep(12)
            idle = list(told)
            save(b"AHSnapshotDB = { saved = 1 }")
            took = within(40, lambda: told and told[-1] == b"AHSnapshotDB = { saved = 1 }")
            checks.append((f"-Watch sends a save and tells the hub ({took:.0f} s)" if took else "-Watch sends a save and tells the hub",
                           took is not None and not idle))
            checks.append(("the hub's new prices are installed as soon as it has answered",
                           within(20, lambda: addon_is(b"-- new prices 1\n")) is not None))
            answer[0] = 500
            save(b"AHSnapshotDB = { saved = 2 }")
            within(40, lambda: len(told) == 2)
            within(20, lambda: json.loads(status_file.read_text(encoding="utf-8-sig"))["errors"])
            st = json.loads(status_file.read_text(encoding="utf-8-sig"))
            checks.append(("a hub that fails is noted, and the file is there for its next import",
                           "analysis PC not told" in str(st["errors"]) and st["data"]["copied"] == 1))
            answer[0] = 200
            save(b"AHSnapshotDB = { saved = 25 }")
            checks.append(("the next call goes through", within(40, lambda: len(told) >= 3) is not None
                           and within(20, lambda: not json.loads(status_file.read_text(encoding="utf-8-sig"))["errors"]) is not None))
            # a second user of the same PC watches the same game folder
            other_me = home / "other" / "ahs-upload.ps1"
            other_me.parent.mkdir()
            other_me.write_bytes(SCRIPT.read_bytes())
            # its own name for the staging file, as another Windows user has
            second = subprocess.Popen(cmd + ["-Command", f"$env:USERNAME='second'; & '{conv(other_me)}' -ShareDir '{conv(share)}' -WowDir '{conv(wow)}' "
                                             f"-InstallPath '{conv(other_me)}' -Watch -WatchSeconds 45"],
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            time.sleep(12)
            clean = True
            for n in range(5):
                want = b"AHSnapshotDB = { both = %d, pad = 7 }" % n
                save(want)
                clean &= within(20, lambda: raw_now() == want) is not None
                time.sleep(3)
                for f in (share / "status").glob("*.json"):
                    clean &= not json.loads(f.read_text(encoding="utf-8-sig"))["errors"]
            out2 = second.communicate(timeout=90)[0]
            checks.append(("two users of one PC see the same save: one sends it, the other steps aside, no error",
                           clean and "Cannot create" not in out2 and not list((share / "raw").glob("*.tmp"))))
            newer = SCRIPT.read_bytes() + b"\r\n# newer\r\n"
            sync.publish_dist(share, root=make_source(tmp / "src", lua=b"-- addon new\n", script=newer), use_git=False, machine="HUB")
            save(b"AHSnapshotDB = { saved = 3 }")
            try:
                ended = watcher.wait(60) == 0
            except subprocess.TimeoutExpired:
                ended = False
            checks.append(("-Watch ends once its script has been updated, so the task starts the new one",
                           ended and me.read_bytes() == newer))
        finally:
            if watcher.poll() is None:
                watcher.kill()
            watcher.communicate()
            server.shutdown()
        make_source(tmp / "src", lua=b"-- addon new\n")
        sync.publish_dist(share, root=tmp / "src", use_git=False, machine="HUB")
        run()                                    # the script goes back to the repo's
        (installed / "AHSnapshot.lua").write_bytes(b"-- addon old\n")
        run()

        # publish in progress: a file that does not match the manifest is not installed
        (dist / "AHSnapshot" / "AHSnapshot.lua").write_bytes(b"-- half published\n")
        (installed / "AHSnapshot.lua").write_bytes(b"-- addon old\n")
        code, out = run()
        checks.append(("file not matching the manifest is not installed",
                       code == 0 and addon_is(b"-- addon old\n") and "does not match the manifest" in out))

        good = (dist / sync.MANIFEST).read_text()
        (dist / sync.MANIFEST).write_text("{ not json")
        code, out = run()
        checks.append(("corrupt manifest: nothing updated, upload still works",
                       code == 0 and addon_is(b"-- addon old\n") and "not valid JSON" in out))
        st = json.loads(status_file.read_text(encoding="utf-8-sig"))
        checks.append(("status keeps the last error and the last update",
                       "not valid JSON" in st["last_error"]["message"] and "addon 1.2.0" in st["last_update"]["action"]
                       and "not valid JSON" in (sync.read_pc_status(share).pcs[0].last_error or "")))

        evil = json.loads(good)
        evil["addon"]["files"][0]["path"] = "../OtherAddon/Other.lua"
        (dist / sync.MANIFEST).write_text(json.dumps(evil))
        code, out = run()
        checks.append(("manifest paths outside the addon folder are refused",
                       code == 0 and "not a valid manifest" in out
                       and (other / "Other.lua").read_bytes() == b"-- someone else's addon\n"))

        # a broken script is never installed; a script without the task's parameters neither
        for bad, why in ((b"param([string]$ShareDir, $WowDir)\r\nfunction {\r\n", "does not parse"),
                         (b"param([string]$Share)\r\nWrite-Output hi\r\n", "no -ShareDir parameter"),
                         (b"param([string]$ShareDir, [string[]]$WowDir, [string]$InstallPath, [switch]$SelfTest)\r\n"
                          b"throw 'broken at run time'\r\n", "self-test failed")):
            make_source(tmp / "src", lua=b"-- addon new\n", script=bad)
            sync.publish_dist(share, root=tmp / "src", use_git=False, machine="HUB")
            code, out = run()
            checks.append((f"published script that {why.replace('no ', 'has no ')} is refused",
                           code == 0 and why in out and me.read_bytes() == SCRIPT.read_bytes()))

        # a PC that has never had the addon gets it in _forever_\Interface\AddOns
        make_source(tmp / "src", lua=b"-- addon new\n")
        sync.publish_dist(share, root=tmp / "src", use_git=False, machine="HUB")
        wow2 = tmp / "wow2"
        (wow2 / "_forever_" / "Interface" / "AddOns").mkdir(parents=True)
        fresh = wow2 / "_forever_" / "Interface" / "AddOns" / "AHSnapshot" / "AHSnapshot.lua"
        code, out = run("-NoUpdate", wow_dir=wow2)
        no_update = code == 0 and not fresh.exists()
        code, out = run(wow_dir=wow2)
        checks.append(("-NoUpdate installs nothing; otherwise a fresh PC gets the addon",
                       no_update and code == 0 and fresh.read_bytes() == b"-- addon new\n"))

        # the status file cannot be written (a file where its folder should be): the run goes on
        shutil.rmtree(share / "status")
        (share / "status").write_text("in the way")
        code, out = run()
        checks.append(("a status file that can't be written never stops the run",
                       code == 0 and "status     not written" in out and (share / "raw").is_dir()))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def serve_checks(checks: list) -> None:
    """The hub's web server: the dashboard, and one call that nothing but the uploader can make."""
    import urllib.error
    import urllib.request
    tmp = Path(tempfile.mkdtemp(prefix="ahs-serve-"))
    (tmp / "plan.html").write_text("the plan")
    calls = []
    serve.Handler.importer = staticmethod(lambda: (calls.append(1), (True, "")[0:2])[1])
    server = serve.make_server(tmp, 0, "127.0.0.1")
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def ask(path, method="GET", **headers):
        req = urllib.request.Request(f"http://127.0.0.1:{server.server_port}{path}", method=method, data=b"" if method == "POST" else None,
                                     headers={k.replace("_", "-"): v for k, v in headers.items()})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode()
    try:
        checks.append(("hub server: the dashboard is served", ask("/plan.html") == (200, "the plan")))
        checks.append(("hub server: a web page cannot start an import, nor can another address", ask("/import", "POST")[0] == 403
                       and ask("/other", "POST", X_AHSnapshot="1")[0] == 404 and ask("/import")[0] == 404 and not calls))
        checks.append(("hub server: the uploader can, and hears when nothing was new",
                       ask("/import", "POST", X_AHSnapshot="1") == (200, '{"imported": false}') and len(calls) == 1))
        serve.Handler.importer = staticmethod(lambda: (False, "broken"))
        checks.append(("hub server: a failed import is said to have failed", ask("/import", "POST", X_AHSnapshot="1")[0] == 500))
    finally:
        serve.Handler.importer = staticmethod(serve.run_import)
        server.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


def status_checks(checks: list) -> None:
    """The hub's view of the status files the uploaders write."""
    tmp = Path(tempfile.mkdtemp(prefix="ahs-status-"))
    try:
        share = tmp / "share"
        share.mkdir()
        sync.publish_dist(share, root=make_source(tmp / "src"), use_git=False, machine="HUB")
        m = sync.read_manifest(share / sync.DIST_DIR / sync.MANIFEST)
        (share / "status").mkdir()
        (share / "raw").mkdir()
        for name in ("PC-A_ACCT.lua", "PC-B_ACCT.lua", "PC-D_OTHER.lua"):
            (share / "raw" / name).write_text("AHSnapshotDB = {}")

        def status(computer, user, addon_ok=True, script_ok=True, published=m["published"], error=None, addon=True):
            data = {"format": 1, "computer": computer, "user": user, "last_run": "2026-12-21T10:00:00Z",
                    "powershell": "5.1.26100", "updates": True,
                    "script": {"sha256": "0" * 64, "matches_dist": script_ok, "installed": True},
                    "addon": [{"dir": "x", "version": "1.2.0", "matches_dist": addon_ok}] if addon else [],
                    "dist": {"published": published, "addon_version": "1.2.0"},
                    "data": {"found": 1, "copied": 1}, "errors": [], "last_update": None,
                    "last_error": {"time": "2026-12-21T09:00:00Z", "message": error} if error else None}
            # Windows PowerShell may write a byte order mark; the reader must accept it
            (share / "status" / f"{computer}_{user}.json").write_text(json.dumps(data), encoding="utf-8-sig")
        status("PC-A", "alice")
        status("PC-A", "bob", addon_ok=False, script_ok=False, error="addon not updated: Access is denied")
        status("PC-B", "carol", published="2020-01-01T00:00:00Z")
        status("PC-C", "dave", addon=False)
        (share / "status" / "PC-E_eve.json").write_text("{ broken")
        r = sync.read_pc_status(share)
        got = {(p.computer, p.user): (p.up_to_date, p.behind) for p in r.pcs}
        checks.append(("status reader: up to date, behind (addon, uploader), stale dist, addon missing",
                       got == {("PC-A", "alice"): (True, []), ("PC-A", "bob"): (False, ["addon", "uploader"]),
                               ("PC-B", "carol"): (False, ["has not checked the latest dist"]),
                               ("PC-C", "dave"): (False, ["addon not installed"])}
                       and r.dist_version == "1.2.0"))
        bob = next(p for p in r.pcs if p.user == "bob")
        checks.append(("status reader: last error and its time, corrupt file reported",
                       bob.last_error == "addon not updated: Access is denied" and bob.last_error_time.hour == 9
                       and len(r.errors) == 1 and r.errors[0].startswith("PC-E_eve.json")))
        checks.append(("status reader: PCs uploading without a status need the setup line",
                       r.no_status == ["PC-D"]))
        out = subprocess.run([sys.executable, str(ROOT / "analyzer" / "ahs.py"), "status", "--from", str(share),
                              "--db", str(tmp / "x.sqlite")], capture_output=True, text=True).stdout
        checks.append(("ahs.py status lists each PC and user", "alice" in out and "no: addon, uploader" in out
                       and "Access is denied" in out and "PC-D" in out and "addon 1.2.0" in out))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def plan_data_checks(checks: list) -> None:
    """The addon's buy list is published with it and survives a publish without new data."""
    tmp = Path(tempfile.mkdtemp(prefix="ahs-plan-"))
    try:
        src = make_source(tmp / "src")
        (src / sync.ADDON_SRC / "PlanData.lua").write_bytes(b"AHSnapshotPlanData = nil\n")
        share = tmp / "share"
        share.mkdir()
        file = share / sync.DIST_DIR / sync.PLAN_DATA
        sync.publish_dist(share, root=src, use_git=False, machine="HUB")
        plain = file.read_bytes()
        r = sync.publish_dist(share, root=src, use_git=False, machine="HUB", plan_data=b"-- list 1\n")
        listed = {f["path"]: f["sha256"] for f in sync.read_manifest(share / sync.DIST_DIR / sync.MANIFEST)["addon"]["files"]}
        checks.append(("a new buy list replaces only its file, with its hash in the manifest",
                       plain == b"AHSnapshotPlanData = nil\n" and r.written == [sync.PLAN_DATA]
                       and listed["PlanData.lua"] == sha(b"-- list 1\n")))
        r = sync.publish_dist(share, root=src, use_git=False, machine="HUB")
        checks.append(("publishing the addon again keeps the buy list", not r.written and file.read_bytes() == b"-- list 1\n"))
        game = tmp / "WoW" / "_forever_" / "Interface" / "AddOns" / sync.ADDON_FOLDER
        game.mkdir(parents=True)
        (game / "AHSnapshot.toc").write_bytes(TOC)
        sync.install_local_addon(src, use_git=False, roots=[str(tmp / "WoW")], machine="HUB", plan_data=b"-- list 1\n")
        checks.append(("the hub's own game gets it too", (game / "PlanData.lua").read_bytes() == b"-- list 1\n"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def local_install_checks(checks: list) -> None:
    """push also updates the addon in the hub PC's own game install."""
    tmp = Path(tempfile.mkdtemp(prefix="ahs-local-"))
    try:
        src = make_source(tmp / "src")
        game = tmp / "WoW"
        forever = game / "_forever_" / "Interface" / "AddOns" / sync.ADDON_FOLDER
        forever.mkdir(parents=True)
        (forever / "AHSnapshot.toc").write_bytes(TOC.replace(b"1.2.0", b"0.4.0"))
        (forever / "AHSnapshot.lua").write_bytes(b"-- old\n")
        (game / "_classic_" / "Interface" / "AddOns").mkdir(parents=True)   # addon not installed there
        r = sync.install_local_addon(src, use_git=False, roots=[str(game)], machine="HUB")
        checks.append(("local install: older addon updated, flavors without it left alone",
                       len(r) == 1 and r[0].installed == "0.4.0" and r[0].version == "1.2.0"
                       and sorted(r[0].written) == ["AHSnapshot.lua", "AHSnapshot.toc"]
                       and (forever / "AHSnapshot.lua").read_bytes() == b"-- addon v1\n"
                       and not (game / "_classic_" / "Interface" / "AddOns" / sync.ADDON_FOLDER).exists()))
        before = stamps(forever)
        r = sync.install_local_addon(src, use_git=False, roots=[str(game)], machine="HUB")
        checks.append(("local install: nothing rewritten when up to date",
                       r[0].written == [] and r[0].skipped is None and stamps(forever) == before))
        (forever / "AHSnapshot.toc").write_bytes(TOC.replace(b"1.2.0", b"2.0.0"))
        r = sync.install_local_addon(src, use_git=False, roots=[str(game)], machine="HUB")
        checks.append(("local install: a newer installed addon is never downgraded",
                       r[0].skipped and "newer" in r[0].skipped and r[0].written == []
                       and b"2.0.0" in (forever / "AHSnapshot.toc").read_bytes()))
        checks.append(("local install: no game on this PC means nothing to do",
                       sync.install_local_addon(src, use_git=False, roots=[str(tmp / "none")]) == []))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    checks: list = []
    tmp = Path(tempfile.mkdtemp(prefix="ahs-dist-"))
    try:
        python_checks(tmp, checks)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    ps = find_powershell()
    if ps:
        uploader_checks(ps, checks)
    serve_checks(checks)
    status_checks(checks)
    local_install_checks(checks)
    plan_data_checks(checks)
    for name, ok in checks:
        print(f"  [{'ok' if ok else 'FAIL'}] {name}")
    if not ps:
        print("  [skipped] uploader update checks: no Windows PowerShell or pwsh on this machine")
    if not all(ok for _, ok in checks):
        raise SystemExit("dist test failed")


if __name__ == "__main__":
    main()
