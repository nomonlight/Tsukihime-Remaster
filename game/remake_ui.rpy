## 新月姬（Tsukihime -A piece of blue glass moon-）的标题画面和系统菜单。
## 素材来自 TsukiREbuild/web/assets（标题、菜单切图，中文版菜单按钮，系统音效，标题曲和标题视频）。
## 坐标照搬 TsukiREbuild/web/app/js 里的 ui.js、uifx.js：原作界面按 640×448 的虚拟画面排版，
## 换到 1920×1080 是 x × 3、y × 1080 / 448。时间按原作的 60 帧 / 秒换成秒。

define RUI = "remake_ui/"

init python:
    def remake_cell(sheet, x, y, w, h):
        return Crop((x, y, w, h), RUI + sheet)

    # 按钮只在 (x, y, w, h) 这块区域里响应鼠标：原作的按钮切图比点击区域大，上下相邻的按钮会叠在一起
    def remake_hitbox(W, H, x, y, w, h):
        return Composite((W, H), (x, y), Solid("#fff", xysize=(w, h)))

    # 系统菜单左上角的章节名：老版的章节标题图（$phasetitle_a）是横条的就用它，整屏的（翡翠线、琥珀线大多是）
    # 就用日期条（$phasetitle_b）。裁掉四周的透明空白，缩到栏里（最高 56、最宽 640）。
    _remake_chapter_cache = {}

    def remake_chapter_strip(path):
        if path in _remake_chapter_cache:
            return _remake_chapter_cache[path]
        res = None
        name = OLD2IMG.get(path) if path.startswith("image/word/") else None
        d = renpy.get_registered_image(name) if name else None
        fn = getattr(getattr(d, "child", None), "filename", None) if isinstance(d, renpy.display.transform.Transform) else None
        if fn:
            r = im.Image(fn).load().get_bounding_rect(min_alpha=48)  # 忽略边上很淡的半透明像素
            if r.w and r.h:
                res = Transform(Crop((r.x, r.y, r.w, r.h), fn), zoom=min(56.0 / r.h, 640.0 / r.w))
        _remake_chapter_cache[path] = res
        return res

    def remake_chapter():
        return remake_chapter_strip(gs("phasetitle_a")) or remake_chapter_strip(gs("phasetitle_b"))

    # 标题选项的竖直位置（uifx.js TITLE_MENU）：原作只有 4 行、5 行两种，3 行按同样的间隔往下推
    def remake_title_row_y(count, k):
        top = {5: 298.6667, 4: 312.3556, 3: 326.0444}[count]
        return int(round((top + 23.2296 * k) * 1080 / 448))


## ---------- 标题画面 ----------
## 近月线（爱尔奎特、希耶尔）都已通关，对应原作标题的最后一档：第 4 种背景和 72 号曲（uifx.js titleVariant / titleMusic）。
## 背景视频的开头 8 秒只播一次，之后从 8 秒处循环（TITLE_MOVIE_LOOP）；视频出来之前先显示同一帧的静图。

image remake_title_movie = Movie(play=RUI + "title/titlebg4_intro.webm", loop=RUI + "title/titlebg4_loop.webm",
    start_image=RUI + "title/title_bg4.webp", size=(1920, 1080))

define config.main_menu_music = RUI + "title/title_bgm.ogg"

# 开场黑幕：每帧淡 0.012，83 帧散完
transform remake_title_black:
    alpha 1.0
    linear 1.383 alpha 0.0

# 标题字分三段（ui.js titleLogoLayer）：黑幕淡到一半（约 0.7 秒）后开始出现，用 2 秒升满；
# 第 k 段的透明度是进度的 k+1 次方，所以上面先亮，下面后亮
transform remake_logo0:
    alpha 0.0
    pause 0.7
    linear 2.0 alpha 1.0

transform remake_logo1:
    alpha 0.0
    pause 0.7
    easeout_quad 2.0 alpha 1.0

transform remake_logo2:
    alpha 0.0
    pause 0.7
    easeout_cubic 2.0 alpha 1.0

# 标题字下方的光（titlemenu_lumi）：叠加混合，跟着第三段一起出来，然后在 0 和 1 之间来回，单程 2 秒
transform remake_lumi:
    blend "add"
    alpha 0.0
    pause 2.7
    block:
        linear 2.0 alpha 1.0
        linear 2.0 alpha 0.0
        repeat

# 选项：跟着标题字第三段一起出来，越往下的行越晚（uifx.js titleRowAlpha）
transform remake_title_row(k, n):
    alpha 0.0
    pause 0.7 + 0.35 * (k + 1) / n
    easeout_cubic 2.0 alpha 1.0

screen main_menu():

    tag menu

    default newest = renpy.newest_slot(r"[^_]")

    add "remake_title_movie"

    add remake_cell("title/title_titlelog.webp", 0, 0, 560, 285) pos (680, 72) at remake_logo0
    add remake_cell("title/title_titlelog.webp", 0, 285, 560, 285) pos (680, 357) at remake_logo1
    add remake_cell("title/title_titlelog.webp", 0, 570, 560, 78) pos (680, 642) at remake_logo2
    add RUI + "title/titlemenu_lumi.webp" pos (720, 552) at remake_lumi
    add RUI + "title/titlemenu__c_type-moon.webp" pos (868, 1000)

    # 原作的选项：有存档时第一行是 CONTINUE（读最新的存档），然后 NEW GAME、LOAD GAME、CONFIG。
    # GALLERY 这个 Demo 没有，不放。titlemenu 切图每格 296×72：普通态 x 24，高亮 x 336，按下 x 648。
    $ rows = ([(376, Continue(confirm=False))] if newest else []) + [
        (24, Start()), (112, ShowMenu("load")), (200, ShowMenu("preferences"))]
    for k, (cy, act) in enumerate(rows):
        imagebutton:
            pos (816, remake_title_row_y(len(rows), k))
            idle remake_cell("title/titlemenu.webp", 24, cy, 296, 72)
            hover remake_cell("title/titlemenu.webp", 336, cy, 296, 72)
            # 点击区域：原作的 (0, 4)-(98, 25)，单位是 640×448 画面的
            focus_mask remake_hitbox(296, 72, 0, 10, 294, 50)
            hover_sound RUI + "sys/move.ogg"
            activate_sound RUI + ("sys/newgame.ogg" if cy == 24 else "sys/decide.ogg")
            action act
            at remake_title_row(k, len(rows))

    add Solid("#000") at remake_title_black


## ---------- 系统菜单（游戏中按右键 / Esc） ----------
## 原作：游戏画面模糊，上面盖一层半透明的星空（menuBG01）和上下合拢的光带，顶部是章节栏，
## 左边是一列按钮：保存、读取、设置、流程图、标题。子页面开在按钮列右边。
## 背景、章节栏、按钮列放在 remake_system 这个屏幕里，进菜单时显示一次，切换子页面时不重新播放动画。

# 进入游戏菜单时 Ren'Py 会调用这个标签（00gamemenu.rpy _enter_game_menu）。从标题进的读取、设置不经过这里。
label enter_game_menu:
    if not main_menu:
        $ renpy.show_layer_at([remake_menu_blur], layer="master")
        $ renpy.show_screen("remake_system")
    return

# 模糊只在菜单这一层里生效，关掉菜单就回到原来的画面
transform remake_menu_blur:
    blur 0.0
    linear 0.3 blur 16.0

# 前景（章节栏、按钮列）：每帧 1/18，0.3 秒出来（uifx.js MENU_FADE.open）
transform remake_menu_fg:
    alpha 0.0
    linear 0.3 alpha 1.0

# 光带（uifx.js MENU_BANDS）：60 帧里从屏幕边缘滑到位，减速曲线 1 - (1 - t)²，透明度同步升到各自的值
transform remake_band(cx, w, h, off, a, top):
    xpos int(cx - w / 2) alpha 0.0
    ypos int((0 if top else 1080) - h / 2)
    easein_quad 1.0 ypos int(((off) if top else (1080 - off)) - h / 2) alpha a / 255.0

define REMAKE_BANDS = [
    ("menuBG04_0", 960, 1920, 396, 198, 64, False), ("menuBG04_1", 960, 1920, 321, 160.5, 96, False),
    ("menuBG04_2", 960, 1920, 255, 127.5, 160, False), ("menuBG04_3", 960, 1920, 165, 82.5, 224, False),
    ("menuBG05_0", 960, 1920, 311, 155.25, 64, True), ("menuBG05_1", 849.75, 1700, 236, 117.75, 96, True),
    ("menuBG05_2", 960, 1920, 170, 84.75, 128, True), ("menuBG05_3", 829.5, 1497, 80, 39.75, 160, True),
]

# 光标（ui.js column）：行下面的线从中间往两边拉开，10 帧；光点从 0 升到 1 用 1 秒，然后在 1 和 0.5 之间来回，单程 1 秒
transform remake_cursor_line:
    blend "add"
    xanchor 0.5 xpos 198
    alpha 0.0 xzoom 0.0
    linear 0.167 alpha 1.0 xzoom 1.0

transform remake_cursor_light:
    blend "add"
    alpha 0.0
    linear 1.0 alpha 1.0
    block:
        linear 1.0 alpha 0.5
        linear 1.0 alpha 1.0
        repeat

screen remake_menu_bg():
    # 星空底图约三分之一不透明，下面的画面透得出来
    add RUI + "menu/menuBG01_upscale.webp" at remake_menu_fg
    for name, cx, w, h, off, a, top in REMAKE_BANDS:
        add RUI + "menu/%s_upscale.webp" % name at remake_band(cx, w, h, off, a, top)

screen remake_system():

    zorder -1

    # 当前开着的画面：它在按钮列里的那个按钮保持点亮
    $ active = next((name for name in ("save", "load", "preferences", "story_flow") if renpy.get_screen(name)), None)
    default row = 0

    use remake_menu_bg

    fixed at remake_menu_fg:
        # 顶部章节栏：底图、右边的场景栏、下划线，左上角是当前章节的标题图（老版的章节标题，缩小放进栏里）
        add RUI + "menu/system_titlebg.webp" pos (0, 0)
        add RUI + "menu/system_scenebg.webp" pos (752, 0)
        add RUI + "menu/underline.webp" pos (0, 72)
        $ chapter = remake_chapter()
        if chapter:
            add chapter xpos 24 yanchor 0.5 ypos 38

        add RUI + "menu/menu_window.webp" pos (56, 2)

        # 按钮：menu_btn 每格 224×88，普通态 x 24，高亮 x 264，「开着」x 504；第 r 行在 y 24 + 104r。
        # 放在 (80, 105 + 75r)，点击区域 222×70。
        for r, (key, act) in enumerate([("save", ShowMenu("save")), ("load", ShowMenu("load")),
                ("preferences", ShowMenu("preferences")), ("story_flow", ShowMenu("story_flow")), ("title", MainMenu())]):
            $ cy = 24 + 104 * r
            imagebutton:
                pos (80, 105 + 75 * r)
                idle remake_cell("menu/menu_btn_zh.webp", 504 if active == key else 24, cy, 224, 88)
                hover remake_cell("menu/menu_btn_zh.webp", 504 if active == key else 264, cy, 224, 88)
                focus_mask remake_hitbox(224, 88, 0, 0, 222, 70)
                alt ("流程图" if key == "story_flow" else None)
                hover_sound RUI + "sys/move.ogg"
                hovered SetScreenVariable("row", r)
                activate_sound RUI + "sys/decide.ogg"
                action act

        # 光标画在按钮上面，叠加混合。换行时整组重新出现，动画从头播
        for r in range(5):
            if r == row:
                fixed:
                    add remake_cell("menu/systemcursor_light.webp", 0, 0, 528, 240) pos (0, 32 + 75 * r) at remake_cursor_light
                    add remake_cell("menu/systemcursor_line.webp", 16, 8, 328, 24) ypos 136 + 75 * r at remake_cursor_line

# 右键打开的就是这个：只有背景和按钮列，再按右键回到游戏
screen system_menu():
    tag menu

define _game_menu_screen = "system_menu"
