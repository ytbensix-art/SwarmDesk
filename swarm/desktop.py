"""Non-visual accessibility controls. Screens are returned only to the human viewer."""

import json
import os
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
op, args, path = json.load(sys.stdin)
if op == "screenshot":
    from PIL import ImageGrab

    ImageGrab.grab(all_screens=True).save(path)
    print("PNG")
elif os.name == "nt":
    from pywinauto import Desktop, keyboard, mouse

    desk = Desktop(backend="uia")
    if op == "windows":
        for w in desk.windows():
            if w.window_text():
                print(w.handle, w.window_text())
    elif op in ("tree", "focus", "invoke"):
        w = desk.window(title=args["title"]).wrapper_object()
        if op == "focus":
            w.set_focus()
        else:
            matched = []
            for el in w.descendants():
                info = el.element_info
                if op == "tree":
                    print(
                        info.control_type,
                        info.automation_id,
                        info.name if info.control_type != "Edit" else "[Edit]",
                        el.rectangle(),
                    )
                elif info.name == args["name"] and (
                    not args.get("id") or info.automation_id == args["id"]
                ):
                    matched.append(el)
            if op == "invoke":
                if len(matched) != 1:
                    raise ValueError(f"Expected one control, found {len(matched)}")
                matched[0].invoke()
    elif op == "keys":
        keyboard.send_keys(args["keys"], pause=0.03)
    elif op == "type":
        # Escape pywinauto's shortcut syntax, keeping Unicode code points.
        keyboard.send_keys(
            "".join("{" + c + "}" if c in "^%+~{}()" else c for c in args["text"]),
            with_spaces=True,
            with_newlines=True,
        )
    elif op == "scroll":
        mouse.scroll(wheel_dist=int(args["amount"]))
    else:
        getattr(mouse, op)(coords=(int(args["x"]), int(args["y"])))
    if op not in ("tree", "windows"):
        print("OK")
else:
    if op in ("tree", "invoke", "windows", "focus"):
        import pyatspi

        windows = [w for app in pyatspi.Registry.getDesktop(0) for w in app if w]
        if op == "windows":
            for w in windows:
                print(w.name)
        else:
            w = next(w for w in windows if w.name == args["title"])

            def visit(x):
                yield x
                for child in x:
                    if child:
                        yield from visit(child)

            if op == "focus":
                w.queryComponent().grabFocus()
            elif op == "tree":
                for x in visit(w):
                    print(x.getRoleName(), x.name)
            else:
                (el,) = [x for x in visit(w) if x.name == args["name"]]
                if not el.queryAction().doAction(0):
                    raise RuntimeError("Action failed")
    else:
        commands = {
            "type": ["type", "--", args.get("text")],
            "keys": ["key", "--", args.get("keys")],
            "scroll": [
                "click",
                "--repeat",
                str(abs(int(args.get("amount", 0)))),
                "4" if args.get("amount", 0) > 0 else "5",
            ],
        }
        subprocess.run(
            [
                "xdotool",
                *commands.get(
                    op,
                    ["mousemove", str(args.get("x")), str(args.get("y"))]
                    + (["click", "1"] if op == "click" else []),
                ),
            ],
            check=True,
        )
