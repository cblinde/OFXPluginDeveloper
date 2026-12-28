# SPDX-License-Identifier: BSD-3-Clause
"""The host-dump probe through a Fusion comp, instead of the Color page.

Row 56 closed on a refusal: `TimelineItem.AddEffect("ofx", id)` refused
`Open FX/Host Dump` on a timeline item in every descriptor configuration, so
21.2.1.7 was measured at describe and never at createInstance or render. The
Fusion page is a different door into the same application: Fusion's manual says
all compositions in Fusion Studio and in the Fusion page of DaVinci Resolve
support third-party Open FX plugins, and the Fusion page lists them in the
Effects Library's Open FX category. A Fusion tool is added with
`comp.AddTool(<RegID>)` (Fusion's own `FusionToolReference.md`), and an OFX
RegID carries the `ofx.` prefix, which the 2026-11-26 attempt did not try: it
spelled the identifier without the prefix and with a capital `OFX`.

So this harness builds the same one-clip timeline `poc.py` builds, adds a Fusion
comp to the item (`item.AddFusionComp()`), asks what Fusion registered, tries
the plugin's RegID in each spelling on every comp Fusion offers, wires the node
in front of MediaOut when one lands, renders one frame through the normal job,
and writes down exactly what the host answered. The probe itself is unchanged:
it appends its load / describe / describeInContext / createInstance / render
record to `$OFX_HOST_DUMP`, so a session that reaches it through Fusion is
visible in the same dump shape as the Color-page sessions.

Fusion scripting calls can be deferred while a save transaction is in progress
(`DaVinciResolveScript` CHANGELOG, 21.2). In the first session here a second
`comp.GetToolList()` raised `TypeError: 'NoneType' object is not callable`, so
every call below goes through `call()` and records a missing attribute, a
non-callable or an exception instead of ending the session on one.

The provider bundle is moved out of the host's OFX directory for the session and
restored afterwards, like the `onnx-and-tensorrt.md` §3 workaround: `ONNXLoader.ofx.bundle` is the
one plugin that changes the host's startup, and a Fusion session is a host
session like any other.

Nothing here reads a licence, a key or a user path: the paths written are this
repository's own and the host's own executable, and the dump's session header
carries the host's pid and the dump file's own path.

The 2026-12-04 sessions answered one way in every shape tried: the page loaded
and described the probe, `AddTool` made the host reach `describeInContext` in the
Filter context and in a General context without the parameter, and `AddTool`
still returned no tool - after which the composition's tool list stopped
answering. No comp-placed frame was rendered. The evidence is
`evidence/2026-12-04-windows/host-dump-fusion-filter.log` and
`host-dump-fusion-noparam.log` with their `resolve-fusion-*.log` sessions; use a
fresh `--dump` path per session, because a dump is append-mode and a reused path
mixes two runs' sessions.
"""

import argparse
import json
import os
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

import decode
import poc
import resolve_api

HERE = Path(__file__).resolve().parent
PROVIDER = Path("C:/Program Files/Common Files/OFX/Plugins/ONNXLoader.ofx.bundle")
DEFAULT_OFX_DIR = Path("C:/Program Files/Common Files/OFX/Plugins")
# Fusion spells an OFX plugin RegID with the `ofx.` prefix, lowercase, and the
# plugin's own identifier after it. The identifier-only spellings are kept
# because the 2026-11-26 attempt used them and a host that changed its rule
# should say so.
SPELLINGS = (
    "ofx.com.ofxplugindeveloper.hostdump",
    "ofx.Com.OfxPluginDeveloper.HostDump",
    "com.ofxplugindeveloper.hostdump",
    "ofx.hostdump",
    "ofx.HostDump",
    "HostDump",
)


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def short(value, limit=300):
    return str(value)[:limit]


def call(scope, obj, method, *args):
    """Call one Fusion method; a missing attribute is an answer, not a crash.

    Returns `(value, note)`. `value` is None when the call did not happen, and
    `note` says whether it was called, the attribute was missing or None, or the
    host raised while answering.
    """
    try:
        function = getattr(obj, method)
    except Exception as error:                          # noqa: BLE001
        return None, f"{scope}.{method}: {type(error).__name__}: {error}"
    if function is None:
        return None, f"{scope}.{method}: attribute is None"
    if not callable(function):
        return None, f"{scope}.{method}: {type(function).__name__}, not callable"
    try:
        return function(*args), f"{scope}.{method}: called"
    except Exception as error:                          # noqa: BLE001
        return None, f"{scope}.{method}: {type(error).__name__}: {error}"


def methods_of(obj):
    try:
        return sorted(name for name in dir(obj) if not name.startswith("_"))
    except Exception as error:                          # noqa: BLE001
        return [f"<{type(error).__name__}: {error}>"]


def tool_names(comp, report, scope):
    """The tool names a comp holds, or the host's own answer."""
    tools, note = call(scope, comp, "GetToolList")
    report.setdefault("tool-list", []).append({"scope": scope, "note": note})
    if tools is None:
        return None, note
    try:
        return sorted(str(key) for key in tools.keys()), note
    except Exception:                                   # noqa: BLE001
        pass
    try:
        return sorted(str(tool) for tool in tools), note
    except Exception as error:                          # noqa: BLE001
        return None, f"{note}; iterating tools: {type(error).__name__}: {error}"


def describe_tools(comp, report, scope):
    """Name and RegID of every tool the comp holds, as the tool itself says."""
    names, note = tool_names(comp, report, scope)
    if not names:
        return [], note
    described = []
    for name in names:
        tool, find_note = call(scope, comp, "FindTool", name)
        entry = {"name": name, "find": find_note}
        if tool is not None:
            attrs, attrs_note = call(scope, tool, "GetAttrs")
            entry["attrs"] = attrs_note
            if isinstance(attrs, dict):
                entry["regid"] = attrs.get("TOOLS_RegID")
                entry["label"] = attrs.get("TOOLS_Name")
        described.append(entry)
    return described, note


def move_provider(plugin_dir):
    """Move the provider bundle out of the scan path, and say where it went."""
    source = Path(plugin_dir) / PROVIDER.name
    if not source.exists():
        return None
    target = source.with_name(source.name + ".moved-fusion")
    if target.exists():
        raise RuntimeError(f"both {source.name} and {target.name} exist in {plugin_dir}")
    source.rename(target)
    return source, target


def restore_provider(moved):
    if moved is None:
        return
    source, target = moved
    if target.exists() and not source.exists():
        target.rename(source)


def build_timeline(project, source, name):
    """The one-clip timeline `poc.build_timeline` builds, without AddEffect."""
    pool = project.GetMediaPool()                         # RUN
    imported = pool.ImportMedia([str(Path(source).resolve())])   # RUN
    if not imported:
        raise RuntimeError(f"ImportMedia accepted no clip from {source}")
    timeline = pool.CreateTimelineFromClips(               # RUN
        name, [{"mediaPoolItem": imported[0]}])
    if not timeline:
        raise RuntimeError("CreateTimelineFromClips returned nothing")
    items = timeline.GetItemListInTrack("video", 1)        # RUN
    if not items:
        raise RuntimeError("the new timeline has no video item")
    return timeline, items[0]


def find_tool_by_regid(comp, reg_id, report, scope):
    """The tool whose TOOLS_RegID is `reg_id`, from the comp's own tool list."""
    names, note = tool_names(comp, report, scope)
    for name in names or []:
        tool, _ = call(scope, comp, "FindTool", name)
        if tool is None:
            continue
        attrs, _ = call(scope, tool, "GetAttrs")
        if isinstance(attrs, dict) and attrs.get("TOOLS_RegID") == reg_id:
            return tool
    return None


def set_input(tool, name, value):
    """Link one Fusion tool input, returning what the host did or said."""
    try:
        tool.SetInput(name, value)
        return "SetInput"
    except Exception as error:                          # noqa: BLE001
        first = f"{type(error).__name__}: {error}"
    try:
        setattr(tool, name, value)
        return f"attribute {name}"
    except Exception as error:                          # noqa: BLE001
        return f"{first}; attribute: {type(error).__name__}: {error}"


def dump_actions(path):
    """Count the actions in the dump, and the identity of its sessions."""
    if not path.exists():
        return {"exists": False}
    text = path.read_text(encoding="utf-8", errors="replace")
    actions = {}
    sessions = []
    current = None
    for line in text.splitlines():
        fields = line.split("\t")
        if len(fields) < 3:
            continue
        scope, key, value = fields[0], fields[1], fields[2]
        if scope == "#" and key == "session":
            current = {"session": value, "actions": []}
            sessions.append(current)
        elif current is not None:
            if scope == "#" and key == "action":
                actions[value] = actions.get(value, 0) + 1
                current["actions"].append(value)
            elif scope == "host-prop" and key in ("OfxPropName", "OfxPropVersion",
                                                  "OfxPropAPIVersion"):
                current[key] = value
    return {"exists": True, "actions": actions, "sessions": sessions,
            "bytes": path.stat().st_size}


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="try the host-dump probe through a Fusion comp")
    parser.add_argument("--bundle", required=True, help="the HostDump .ofx.bundle")
    parser.add_argument("--ofx-dir", default=str(DEFAULT_OFX_DIR),
                        help="where the host scans for plug-ins")
    parser.add_argument("--resolve", help="path to Resolve.exe (default: $RESOLVE_EXE)")
    parser.add_argument("--source", required=True, help="the still to build from")
    parser.add_argument("--out", default=str(HERE.parents[1] / "build/resolve/frames-fusion"),
                        help="render target directory")
    parser.add_argument("--dump", required=True, help="where the probe writes its dump")
    parser.add_argument("--registry", help="where to write the tool IDs Fusion lists")
    parser.add_argument("--tool-id", help="the one RegID to try first, for a session "
                                          "whose only job is one AddTool call")
    parser.add_argument("--registry-only", action="store_true",
                        help="write the tool IDs Fusion lists, then quit")
    parser.add_argument("--truncate", action="store_true",
                        help="delete the dump path first; default is to append, "
                             "so use a fresh path per session")
    parser.add_argument("--timeline-name", default="fusion-dump")
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--gui", action="store_true",
                        help="start the host with its UI instead of -nogui")
    parser.add_argument("--keep", action="store_true",
                        help="leave the probe bundle installed")
    args = parser.parse_args(argv)
    if not args.resolve:
        args.resolve = os.environ.get("RESOLVE_EXE")

    dump = Path(args.dump)
    dump.parent.mkdir(parents=True, exist_ok=True)
    if args.truncate and dump.exists():
        dump.unlink()                    # a previous session must not answer this one
    out = Path(args.out)
    started = time.monotonic()
    report = {"started": stamp(), "spellings": [], "sources": [], "result": "fail"}
    process = None
    resolve = None
    manager = None
    project = None
    installed = None
    moved = None

    def line(name, value):
        report[name] = value
        print(f"  {name:<22} {short(value)}", flush=True)

    try:
        moved = move_provider(args.ofx_dir)
        line("provider-moved", str(moved[1]) if moved else "no provider bundle")

        installed = poc.install(args.bundle, args.ofx_dir)   # RUN
        line("install", str(installed))

        environment = dict(os.environ, OFX_HOST_DUMP=str(dump.resolve()))
        process = resolve_api.launch(args.resolve, nogui=not args.gui,
                                      environment=environment)
        line("launch", f"pid {process.pid}")

        resolve = resolve_api.connect(timeout=args.timeout, executable=args.resolve,
                                       process=process, require_project=False)
        line("connect", f"{resolve.GetProductName()} {resolve.GetVersionString()} "
                         f"in {time.monotonic() - started:.1f}s")

        manager, project = resolve_api.new_project(resolve, args.timeline_name)
        source_width, source_height = decode.image_size(args.source)
        resolve_api.set_timeline_size(project, source_width, source_height)
        timeline, item = build_timeline(project, args.source, args.timeline_name)
        line("build", f"{project.GetName()}: {timeline.GetName()} on {item.GetName()}")

        opened = resolve.OpenPage("fusion")                 # RUN
        line("open-page", f"{opened} ({resolve.GetCurrentPage()})")

        fusion = resolve.Fusion()                           # RUN
        line("fusion-object", repr(fusion))
        line("fusion-methods", str(methods_of(fusion)))

        registered, registry_note = call("fusion", fusion, "GetRegList")
        line("registered-note", registry_note)
        # GetRegList answers a table keyed by an index, with the tool IDs as its
        # values: iterating it directly yields the keys 1..n, not an ID, which
        # is what the first run wrote (and why it matched nothing).
        # Each entry GetRegList answers is a registry object, not an ID; its
        # GetID() is the tool ID AddTool takes. The repr of an entry is
        # `Registry (0x...) [App: ...]`, which names no tool at all - that is
        # why the first two files this harness wrote matched nothing.
        entries = []
        if registered is not None:
            try:
                for entry in registered.values():
                    ident, note = call("registry", entry, "GetID")
                    entries.append(str(ident) if ident is not None else f"<{note}>")
            except Exception as error:                  # noqa: BLE001
                line("registered-iter", f"{type(error).__name__}: {error}")
        matches = [entry for entry in entries
                   if any(word in entry.lower() for word in
                          ("hostdump", "host", "dump", "ofx", "openfx"))]
        line("registered", f"{len(entries)} ids, matches {matches[:10]}")
        if args.registry and entries:
            Path(args.registry).parent.mkdir(parents=True, exist_ok=True)
            Path(args.registry).write_text("\n".join(entries) + "\n", encoding="utf-8")
            line("registry-file", f"{args.registry} ({len(entries)} entries)")
        if args.registry_only:
            report["result"] = "registry-only"
            return 0

        candidates = []
        answer, note = call("item", item, "AddFusionComp")
        report["sources"].append({"source": "item.AddFusionComp()", "note": note,
                                    "answer": repr(answer)})
        line("add-fusion-comp", f"{note}: {short(answer, 120)}")
        if answer is not None:
            candidates.append(("AddFusionComp", answer))
        answer, note = call("item", item, "GetFusionCompByIndex", 1)
        report["sources"].append({"source": "item.GetFusionCompByIndex(1)", "note": note,
                                    "answer": repr(answer)})
        line("comp-by-index", f"{note}: {short(answer, 120)}")
        if answer is not None:
            candidates.append(("GetFusionCompByIndex(1)", answer))
        answer, note = call("fusion", fusion, "GetCurrentComp")
        report["sources"].append({"source": "fusion.GetCurrentComp()", "note": note,
                                    "answer": repr(answer)})
        line("current-comp", f"{note}: {short(answer, 120)}")
        if answer is not None:
            candidates.append(("GetCurrentComp()", answer))
        count, count_note = call("item", item, "GetFusionCompCount")
        line("comp-count", f"{count} ({count_note})")

        # The registry's own values are the first candidates: a host that
        # registers the plugin under a spelling this file did not guess still
        # gets its own ID tried before the guesses below.
        spellings = ((args.tool_id,) if args.tool_id else ()) + tuple(matches[:5]) + SPELLINGS
        report["candidates"] = list(spellings)
        added = None
        for source, comp in candidates:
            line(f"{source}-methods", str(methods_of(comp)))
            described, tools_note = describe_tools(comp, report, source)
            line(f"{source}-tools", f"{tools_note}; {described}")
            for spelling in spellings:
                before, before_note = tool_names(comp, report, source)
                if before is None:
                    line("add-tool-stop", f"{source}: the comp stopped answering "
                                          f"its tool list ({before_note})")
                    break
                tool, add_note = call(source, comp, "AddTool", spelling)
                after, after_note = tool_names(comp, report, source)
                # A comp whose GetToolList stops answering is not a comp that
                # grew: the first run counted None as "before != after" and
                # treated a refused AddTool as an added node.
                grew = (before is not None and after is not None
                        and before != after)
                entry = {"source": source, "id": spelling,
                          "before": before, "before-note": before_note,
                          "add": add_note, "tool": repr(tool),
                          "after": after, "after-note": after_note,
                          "grew": grew}
                report["spellings"].append(entry)
                line("add-tool", f"{source} {spelling}: {add_note} -> {short(tool, 80)}; "
                                  f"tools {after}")
                if tool is not None or grew:
                    added = (source, comp, spelling, tool)
                    break
            if added is not None:
                break

        if added is not None:
            source, comp, spelling, tool = added
            report["added"] = {"source": source, "id": spelling, "tool": repr(tool)}
            source_tool = find_tool_by_regid(comp, "MediaIn", report, source)
            output_tool = find_tool_by_regid(comp, "MediaOut", report, source)
            if tool is not None and source_tool is not None:
                for name in ("Input", "Source"):
                    answer = set_input(tool, name, source_tool)
                    line("wire-source", f"{source} {name}: {answer}")
                    if answer.startswith(("SetInput", "attribute")):
                        break
            if tool is not None and output_tool is not None:
                answer = set_input(output_tool, "Input", tool)
                line("wire-output", f"{source} Input: {answer}")
        else:
            line("add-tool", "no source and spelling added a tool")

        # The render runs whatever the comp holds: a render without the node in
        # the chain is still the host's answer about whether Fusion renders an
        # item whose comp was built here, and the dump says why no render line
        # appears.
        started = time.monotonic()
        resolve_api.set_png_output(project, out, "fusion-dump", mark=1,
                                    size=(source_width, source_height))
        rendered = resolve_api.render_one_frame(project, out, "fusion-dump",
                                                 args.timeout, process=process)
        line("render", f"{Path(rendered['file']).name} in "
                        f"{time.monotonic() - started:.1f}s")
        image = decode.read_image(rendered["file"])
        line("frame", f"{image.width}x{image.height} via {image.decoder}")

        answer = dump_actions(dump)
        report["dump"] = answer
        line("dump-actions", json.dumps(answer["actions"]))
        if answer.get("exists"):
            for session in answer["sessions"]:
                header = session.get("OfxPropName", "unidentified host")
                line("dump-session", f"{session['session']}: {header} "
                                      f"actions {session.get('actions')}")
        report["result"] = "pass" if added is not None else "no-tool"
    except Exception as error:                          # noqa: BLE001
        report["error"] = f"{type(error).__name__}: {error}"
        line("error", report["error"])
        report["result"] = "fail"
    finally:
        if manager is not None and project is not None:
            try:
                poc.call_with_deadline(
                    lambda: resolve_api.close_project(manager, project, args.timeline_name),
                    20, "closing the project")
            except Exception as error:                  # noqa: BLE001
                report["close_error"] = f"{type(error).__name__}: {error}"
        try:
            if resolve is not None:
                poc.call_with_deadline(lambda: resolve_api.quit_resolve(resolve, process),
                                       45, "quitting the host")
                line("quit", "API quit, then the recorded PID")
        except Exception as error:                      # noqa: BLE001
            report["quit_error"] = f"{type(error).__name__}: {error}"
        try:
            restore_provider(moved)
            line("provider-restored", str(moved[0]) if moved else "nothing to restore")
        except Exception as error:                      # noqa: BLE001
            report["provider_error"] = f"{type(error).__name__}: {error}"
        if installed is not None and not args.keep:
            shutil.rmtree(installed, ignore_errors=True)

    report["seconds"] = round(time.monotonic() - started, 1)
    path = HERE / "reports" / f"fusion-dump-{report['started'].replace(':', '-')}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"report: {path}")
    print(f"result: {report['result']}")
    return 0 if report["result"] in ("pass", "registry-only") else 1


if __name__ == "__main__":
    raise SystemExit(main())
