rename_process("zip")
be.api.setvar("return", "1")
vr("opts", be.api.xarg())
vr("o", vr("opts")["o"])
vr("w", vr("opts")["w"])
vr("hw", vr("opts")["hw"])
# every option takes at most one value: -l/-t/-x/-c swallow the archive,
# operands come from w
vr("arch", None)
if vr("o").get("l") is not None:
    vr("arch", vr("o")["l"])
elif vr("o").get("t") is not None:
    vr("arch", vr("o")["t"])
elif vr("o").get("x") is not None:
    vr("arch", vr("o")["x"])
elif len(vr("hw")) and vr("o").get("c") is not None:
    vr("arch", vr("hw")[0])
elif len(vr("hw")) and vr("o").get("h") is None and not vr("w"):
    vr("arch", vr("hw")[0])
vr("do_help", "h" in vr("o") and vr("arch") is None)
vr("do_create", "c" in vr("o") and not vr("do_help"))
vr("do_extract", "x" in vr("o") and not vr("do_help"))
if vr("do_help") or (vr("arch") is None and not vr("do_create")):
    vr("hf", be.api.fs.open("/usr/share/help/zip.txt", "r"))
    if vr("hf") is not None:
        with vr("hf") as f:
            if f is None:
                term.write("Help file missing")
            else:
                for line in f:
                    term.write(line.rstrip("\n"))
    else:
        term.write("Help file missing")
    be.api.setvar("return", "0")
elif vr("do_create"):
    import ziputils

    if vr("arch") is None:
        term.write("No archive given, try: zip -h")
    elif not vr("w"):
        term.write("No files given, try: zip -h")
    else:
        # kernel API first: relative paths always go through the fs wrapper
        # (a raw relative open would hit the real FS root); an absolute raw
        # open only succeeds on foreign mounts, the root fs is read-only
        vr("zf", None)
        vr("zw", None)
        vr("sync", False)
        if vr("arch").startswith("/"):
            try:
                vr("zf", open(vr("arch"), "wb"))
            except OSError:
                pass
            if vr("zf") is not None:
                vr(
                    "zw",
                    ziputils.ZipWriter(vr("zf"), use_deflate=not ("s" in vr("o"))),
                )
                vr("sync", True)
        if vr("zw") is None:
            vr("fh", be.api.fs.open(vr("arch"), "wb"))
            if vr("fh") is not None:
                with vr("fh") as f:
                    if f is not None:
                        vr(
                            "zw",
                            ziputils.ZipWriter(f, use_deflate=not ("s" in vr("o"))),
                        )
        if vr("zw") is None:
            term.write("Could not open " + vr("arch") + " for writing")
        else:
            for word in vr("w"):
                try:
                    vr("zw").add(word, resolver=be.api.fs.resolve)
                except OSError:
                    term.write("Could not read " + word)
                    be.api.setvar("return", "1")
            vr("zw").close()
            if vr("sync"):
                vr("zf").close()
                import os

                os.sync()
            be.api.setvar("return", "0")
elif vr("do_extract"):
    import ziputils

    if vr("arch") is None:
        term.write("No archive given, try: zip -h")
    elif len(vr("w")) < 1:
        term.write("Missing entry name, try: zip -h")
    else:
        vr("raw", vr("w")[0])
        vr("dest", vr("w")[1] if len(vr("w")) > 1 else vr("w")[0])
        vr("segs", vr("dest").rstrip("/").split("/")[:-1])
        if len(vr("segs")):
            vr("mkp", "/".join(vr("segs")))
            vr("have", False)
            if vr("dest").startswith("/"):
                import os as _os

                try:
                    _os.stat(vr("mkp"))
                    vr("have", True)
                except OSError:
                    pass
                if not vr("have"):
                    try:
                        _os.mkdir(vr("mkp"))
                    except OSError:
                        pass
            elif be.api.fs.isdir(vr("mkp")) != 2:
                vr("have", True)
            if not vr("have"):
                be.api.setvar("argj", "mkdir " + vr("mkp"))
                be.api.subscript("/bin/mkdir.py")
                be.api.setvar("out", None)
        try:
            vr("zr", ziputils.ZipReader(vr("arch"), be.api.fs.resolve))
            vr("ok", False)
            # kernel API first: a raw dest open only succeeds on foreign
            # mounts; the root fs needs the fs wrapper's remount
            vr("df", None)
            if vr("dest").startswith("/"):
                try:
                    vr("df", open(vr("dest"), "wb"))
                except OSError:
                    pass
            if vr("df") is not None:
                with vr("df") as f:
                    for chunk in vr("zr").stream(vr("raw")):
                        f.write(chunk)
                    f.flush()
                import os

                os.sync()
                vr("ok", True)
            else:
                vr("fh", be.api.fs.open(vr("dest"), "wb"))
                if vr("fh") is not None:
                    with vr("fh") as f:
                        if f is None:
                            term.write("Could not write " + vr("dest"))
                        else:
                            for chunk in vr("zr").stream(vr("raw")):
                                f.write(chunk)
                            vr("ok", True)
                else:
                    term.write("Could not write " + vr("dest"))
            if vr("ok"):
                be.api.setvar("return", "0")
        except (OSError, ValueError, KeyError) as err:
            term.write(str(err))
            err = None
elif vr("arch") is not None:
    import ziputils

    try:
        vr("zr", ziputils.ZipReader(vr("arch"), be.api.fs.resolve))
        if "t" in vr("o"):
            vr("zr").test()
            term.write("Archive is OK")
        else:
            for entry in vr("zr").infolist():
                vr("line", entry.name + " " + str(entry.uncompress_size))
                if entry.is_dir:
                    vrp("line", " [dir]")
                term.write(vr("line"))
        be.api.setvar("return", "0")
    except (OSError, ValueError, KeyError) as err:
        term.write(str(err))
        err = None
else:
    term.write("No archive given, try: zip -h")
