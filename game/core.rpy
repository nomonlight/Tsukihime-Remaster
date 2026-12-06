## 《月姬》Ren'Py 版的手写核心：变量、转场、滤镜、章节标题、结束和未收录线路的处理、开局状态。
## 剧情本身（流程、场景、片尾）在 gen/ 下，由 tools/convert/convert.py 从老版中文剧本生成，不要手改。
## 素材、配音版权归 TYPE-MOON 和声优所有，仅供个人学习。


## ---------- 文字：全屏 NVL，和老版一样不显示说话人 ----------

define narrator = nvl_narrator
define menu = nvl_menu


## ---------- 变量 ----------
## 老版用 NScripter 的数字变量 %N。N >= 200 是全局变量（跨周目保存：通关标记、已读标记），
## 放在 persistent.gv；其余是本周目变量（好感度、剧情标记），放在 nv，随存档保存。
## 字符串变量 $name 放在 sv_str（只有章节标题用到）。

default nv = {}
default sv_str = {}
default unavailable_from = None
default story_loop_migrated = False

init python:
    if persistent.gv is None:
        persistent.gv = {}

    def gv(n):
        return (persistent.gv if n >= 200 else store.nv).get(n, 0)

    def sv(n, value):
        (persistent.gv if n >= 200 else store.nv)[n] = value

    def gs(name):
        return store.sv_str.get(name, "")

    def ss(name, value):
        store.sv_str[name] = value

    # 老版剧情音效共用一个声道，后来的音效会顶掉前一个。沿用旧声道名以兼容存档。
    renpy.music.register_channel("loopse", "sfx", loop=True)

    from functools import lru_cache as _lru_cache

    @_lru_cache(maxsize=1)
    def _story_loop_states():
        """按编译后的剧情推导每条语句执行前的循环音效。分支汇合后可能有多种答案。"""
        from builtins import dict, set
        from collections import deque
        from renpy import ast

        script = renpy.game.script
        pending = deque([(script.lookup("start"), (), None)])
        visited = set()
        states = dict()
        ambiguous = object()
        while pending:
            node, returns, loop = pending.pop()
            key = (node, returns, loop)
            if node is None or key in visited:
                continue
            visited.add(key)
            # None 表示安静，多个分支给出不同答案时不改存档。
            if states.setdefault(node.name, loop) != loop:
                states[node.name] = ambiguous

            if isinstance(node, ast.Call):
                if node.expression or node.next in returns:
                    return {}  # 动态调用或递归：无法完整推导时保留存档。
                pending.append((script.lookup(node.label), returns + (node.next,), loop))
            elif isinstance(node, ast.Return):
                if returns:
                    pending.append((returns[-1], returns[:-1], loop))
            elif isinstance(node, ast.Jump):
                if node.expression:
                    return {}
                pending.append((script.lookup(node.target), returns, loop))
            elif isinstance(node, ast.Menu):
                pending.extend((block[0], returns, loop) for _, _, block in node.items if block)
            else:
                if isinstance(node, ast.If):
                    pending.extend((block[0], returns, loop) for _, block in node.entries if block)
                elif isinstance(node, ast.UserStatement):
                    cue = node.line.split()
                    if cue[:2] == ["stop", "loopse"]:
                        loop = None
                    elif cue[:2] == ["play", "loopse"]:
                        if len(cue) != 4 or cue[3] not in ("loop", "noloop"):
                            return {}  # 转换器只生成带显式循环方式的音效。
                        loop = getattr(audio, cue[2], ambiguous) if cue[3] == "loop" else None
                pending.append((node.next, returns, loop))
        return {name: loop for name, loop in states.items() if loop is not ambiguous}

    def restore_story_loop():
        if store.story_loop_migrated:
            return
        saved = renpy.music.get_loop("loopse")
        if not saved:
            store.story_loop_migrated = True
            return
        # _after_load 的返回位置是即将恢复的语句。相同循环保持播放进度。
        stack = renpy.get_return_stack()
        if not stack:
            return
        states = _story_loop_states()
        if stack[-1] not in states:
            return
        expected = states[stack[-1]]
        if expected is None:
            renpy.music.stop(channel="loopse", fadeout=0)
        elif saved != [expected]:
            renpy.music.play(expected, channel="loopse", loop=True, fadeout=0)
        store.story_loop_migrated = True

    config.after_load_callbacks.append(restore_story_loop)


## ---------- 开局状态：近月线（爱尔奎特、希耶尔）已通关 ----------
## 老版的远野家线路要先通关任意一条线（%cleared）；琥珀线还要先通关翡翠线（%clear_hisui，玩到翡翠线结局时自动记上）。

init python:
    CLEAR_FLAGS = {210: 1, 211: 1, 215: 2, 216: 1, 217: 1, 218: 1, 219: 1}  # clear_ark, clear_ciel, cleared, ark/ciel 的 true/good

    def demo_init():
        if not persistent.demo_inited:
            for n, v in CLEAR_FLAGS.items():
                persistent.gv[n] = max(persistent.gv.get(n, 0), v)
            persistent.demo_inited = True

label start:
    $ story_loop_migrated = True  # 新游戏的音效已共用声道，读档时无需迁移。
    # 标题曲和剧情配乐同一个 music 声道，序章开头没有配乐，不停掉的话标题曲会一直响。原作 NEW GAME 时 1.11 秒淡出
    stop music fadeout 1.11
    $ demo_init()
    jump f20


## ---------- 转场 ----------
## 老版的转场时长：快 0.4 秒、中 0.8 秒、慢 1.5 秒。百叶窗（shutter）和幕布（cartain）用 rules/ 下的遮罩图做 ImageDissolve，
## 遮罩图由 tools/convert/convert.py 生成，白色先变。

init python:
    _DUR = {"fst": 0.4, "mid": 0.8, "slw": 1.5}
    _PUSH = {"l": "pushright", "r": "pushleft", "t": "pushdown", "b": "pushup"}
    for _speed, _t in _DUR.items():
        setattr(store, "tr_crossfade_" + _speed, Dissolve(_t))
        for _d in "lrtb":
            setattr(store, "tr_%sshutter_%s" % (_d, _speed), ImageDissolve("rules/shutter_%s.png" % _d, _t, ramplen=64))
            setattr(store, "tr_%scartain_%s" % (_d, _speed), ImageDissolve("rules/curtain_%s.png" % _d, _t, ramplen=128))
            setattr(store, "tr_%sscroll_%s" % (_d, _speed), PushMove(_t, _PUSH[_d]))


## ---------- 立绘位置、单色滤镜 ----------

## 老版 ld l / ld r 把立绘中心放在画面 1/4、3/4 处。重制版立绘比老版宽，放在两侧时可能超出屏幕（例如叉腰的知得留老师），
## 超出时往里挪到刚好贴边。TACHI_GEOM（images_auto.rpy）记着每张立绘缩放后的宽度和头部中心位置。

init python:
    def slot(side, name):
        x = {"l": 0.25, "c": 0.5, "r": 0.75}[side] * config.screen_width
        w, xa = TACHI_GEOM.get(name, (0, 0.5))
        left, right = x - xa * w, x + (1 - xa) * w
        if w < config.screen_width:
            if right > config.screen_width:
                x -= right - config.screen_width
            elif left < 0:
                x -= left
        return Transform(xpos=int(x))

# 老版 monocro #rrggbb：整个画面变成单色再染色（回忆是蓝色，杀意是红色）
transform mono(c):
    matrixcolor SaturationMatrix(0.0) * TintMatrix(c)


## ---------- 章节标题（老版 *left_phase / *right_phase） ----------
## 场景里先 mov $phasebg（背景）、$phasetitle_a（章节名）、$phasetitle_b（第几天），再 gosub。
## 老版坐标是 640×480，这里按 4:3 画面居中放大 2.25 倍：x = 240 + x × 2.25，y = y × 2.25。

init python:
    def _phase_img(key):
        path = gs(key)
        if not path or path.startswith("image/bg/"):  # 序章把纯黑背景当章节名，等于不显示
            return None
        return OLD2IMG.get(path)

transform phase_pos(x, y):
    xanchor 0.0 yanchor 0.0 xpos int(240 + x * 2.25) ypos int(y * 2.25)

label phase_right:
    $ quick_menu = False  # 底部按钮会压住日期字，章节标题期间先藏起来
    $ renpy.scene()
    $ renpy.show(OLD2IMG.get(gs("phasebg"), "black"))
    with tr_rcartain_fst
    if _phase_img("phasetitle_a"):
        $ renpy.show(_phase_img("phasetitle_a"), at_list=[phase_pos(320, 392)], tag="phase_a")
        with tr_lcartain_fst
    if _phase_img("phasetitle_b"):
        $ renpy.show(_phase_img("phasetitle_b"), at_list=[phase_pos(320, 440)], tag="phase_b")
        with Dissolve(0.26)
    pause
    scene black
    with tr_crossfade_fst
    $ quick_menu = True
    return

label phase_left:
    $ quick_menu = False
    $ renpy.scene()
    $ renpy.show(OLD2IMG.get(gs("phasebg"), "black"))
    with tr_lcartain_fst
    if _phase_img("phasetitle_a"):
        $ renpy.show(_phase_img("phasetitle_a"), at_list=[phase_pos(0, 392)], tag="phase_a")
        with tr_rcartain_fst
    if _phase_img("phasetitle_b"):
        $ renpy.show(_phase_img("phasetitle_b"), at_list=[phase_pos(0, 48)], tag="phase_b")
        with Dissolve(0.26)
    pause
    scene black
    with tr_crossfade_fst
    $ quick_menu = True
    return


## ---------- 结束、回标题、未收录的线路 ----------

# 老版 *endofplay：清空本周目变量，回到标题。全局变量（通关、已读）保留。
label endofplay:
    $ nv.clear()
    $ sv_str.clear()
    stop music fadeout 1.0
    stop sound
    stop loopse
    nvl clear
    scene black
    with tr_crossfade_mid
    $ renpy.full_restart()

label title_return:
    jump endofplay

init python:
    UNAVAILABLE_ROUTE = {"f47": "爱尔奎特线 / 希耶尔线（近月）", "f47a": "爱尔奎特线 / 希耶尔线（近月）"}

label route_unavailable:
    nvl clear
    scene black
    with tr_crossfade_mid
    stop music fadeout 1.0
    $ _route = UNAVAILABLE_ROUTE.get(unavailable_from, "其他线路")
    centered "{size=+4}这个选择会进入「[_route]」{/size}\n\n本作目前收录秋叶线、翡翠线和琥珀线。\n（跳转目标：老版剧本 *[unavailable_from]）"
    jump endofplay
