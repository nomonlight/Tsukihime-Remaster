## 自动测试插件。只在测试时由 tools/autotest.py 拷成 game/zz_autotest.rpy，测试完删掉，不要留在游戏里。
## 读环境变量 TKHM_PLAN 指向的路线文件：开局全局变量、依次要选的选项。
## 跳过所有台词和停顿，按路线自动选选项，把经过的流程块（fNN）和场景（sNN）写进日志，
## 并检查每句台词的配音文件是否存在。走到 endofplay 或出错就退出。
## 模式（路线文件的 mode）：
##   trace   只记轨迹（默认）
##   shots   另外在每个场景第一次显示背景、第一次出现立绘时，真的显示这句台词并截图，存到 shots_dir
##   images  不玩剧情，把 OLD2IMG 里的每张图真的显示一次，检查都能加载和渲染

init 999 python:
    import os, json, re
    _plan = json.load(open(os.environ["TKHM_PLAN"], encoding="utf-8"))
    _log = open(_plan["log"], "w", encoding="utf-8")

    def _w(*a):
        _log.write("\t".join(str(x) for x in a) + "\n")
        _log.flush()

    persistent.gv = {int(k): v for k, v in _plan["init_gv"].items()}
    persistent.demo_inited = True
    _preferences.transitions = 0
    _choices = list(_plan["choices"])
    _mode = _plan.get("mode", "trace")
    _orig_pause = renpy.pause
    _real_narrator = store.narrator
    _cur = {"scene": None, "node": None, "part": 1, "spoken": False, "a": True, "b": True}
    _TACHI_TAGS = {v.split()[0] for k, v in OLD2IMG.items() if "/tachi/" in k}

    def _shot(kind, what):
        path = os.path.join(_plan["shots_dir"], "%s_%s.png" % (_cur["node"], kind))
        if os.path.exists(path):
            return
        _real_narrator(what, interact=False)
        _orig_pause(0.2)
        renpy.screenshot(path)
        nvl_clear()
        _w("shot", path)

    def _label_cb(name, abnormal):
        if re.match(r"(f\w+|s\d\w*)$", name):
            _w("label", name)
        if re.match(r"s\d\w*$", name):
            _cur.update(scene=name, node=name, part=1, spoken=False, a=False, b=False)
        if name in ("phase_left", "phase_right"):
            _cur["phase"] = name
            if _mode == "shots" and _cur["scene"] and _cur["spoken"]:
                _cur["part"] += 1
                _cur.update(node="%s_part%d" % (_cur["scene"], _cur["part"]), a=False, b=False)
        if name == "route_unavailable":
            _w("route_unavailable", store.unavailable_from)
        if name == "endofplay":
            _w("end", json.dumps(persistent.gv))
            _log.close()
            os._exit(0)
    config.label_callback = _label_cb

    def _exc(short, full, traceback_fn):
        _w("exception", short.replace("\n", " | "))
        _log.close()
        os._exit(1)
    config.exception_handler = _exc

    class _SilentSay(object):
        """代替旁白：不显示、不等点击，只检查配音文件。"""
        def __call__(self, what, *args, **kwargs):
            v = getattr(store._voice, "play", None)
            if v:
                if not renpy.loadable(v):
                    _w("missing_voice", v)
                store._voice.play = None
            _w("say", len(what))
            if _mode == "shots" and _cur["scene"]:
                _cur["spoken"] = True
                if not _cur["a"]:
                    _cur["a"] = True
                    _shot("a_bg", what)
                elif not _cur["b"] and set(renpy.get_showing_tags("master")) & _TACHI_TAGS:
                    _cur["b"] = True
                    _shot("b_tachi", what)

        def empty_window(self, *args, **kwargs):
            pass
    store.narrator = _SilentSay()
    store.centered = _SilentSay()

    def _auto_menu(items, *args, **kwargs):
        labels = [(l, v) for l, v in items if v is not None]
        want = _choices.pop(0) if _choices else None
        for l, v in labels:
            if want is not None and l == want:
                _w("choice", l)
                return getattr(v, "value", v)
        _w("exception", "选项不匹配：想选 %r，实际有 %r" % (want, [l for l, v in labels]))
        _log.close()
        os._exit(1)
    store.menu = _auto_menu
    store.nvl_menu = _auto_menu

    def _fake_pause(*a, **k):
        # 章节标题（phase_left / phase_right）里等点击的那一下：截图模式下真的停一下并截图
        if _mode == "shots" and _cur.get("phase"):
            _cur["phase"] = None
            path = os.path.join(_plan["shots_dir"], "%s_phase.png" % _cur["scene"])
            if not os.path.exists(path):
                _orig_pause(0.3)
                renpy.screenshot(path)
                _w("shot", path)
        return True
    renpy.pause = _fake_pause

label main_menu:
    if _mode == "images":
        python:
            for _name in sorted(set(OLD2IMG.values())):
                renpy.scene()
                renpy.show(_name)
                _orig_pause(0.01)
                _w("image_ok", _name)
            _w("end", "{}")
            _log.close()
            os._exit(0)
    return
