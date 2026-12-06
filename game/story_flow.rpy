## 场景和连线来自 tools/convert/build_story_flow.py。快照仍由玩家实际游玩时生成。
default story_flow_position = None
default story_flow_scene = None
default persistent.story_flow_parts = set()
default persistent.story_flow_edges = set()

init python:
    import json as _story_flow_json

    with renpy.open_file("story_chart/chart.json") as chart_file:
        STORY_FLOW_DATA = _story_flow_json.load(chart_file)
    STORY_FLOW_NODES = STORY_FLOW_DATA["nodes"]
    STORY_FLOW_CARD_W, STORY_FLOW_CARD_H = STORY_FLOW_DATA.get("card_size", (102, 59))
    STORY_FLOW_LEGACY = {
        data["legacy"]: node for node, data in STORY_FLOW_NODES.items() if "legacy" in data
    }
    STORY_FLOW_PHASES = {
        (data["scene"], *data["phase"]): node
        for node, data in STORY_FLOW_NODES.items() if "phase" in data
    }
    STORY_FLOW_LINKS = {(src, dst) for src, dst, _ in STORY_FLOW_DATA["links"]}
    STORY_FLOW_LANES = {
        "common": ("共通剧情", "#a8bfda"),
        "akiha": ("秋叶线", "#e6a4b2"),
        "hisui": ("翡翠线", "#a2e2cb"),
        "kohaku": ("琥珀线", "#f0b99f"),
    }

    def story_flow_current():
        position = getattr(store, "story_flow_position", None)
        return STORY_FLOW_LEGACY.get(position, position)

    def story_flow_slot(node):
        return "_story-flow-" + node

    def story_flow_saved_slot(node):
        slot = story_flow_slot(node)
        if renpy.can_load(slot):
            return slot
        legacy = STORY_FLOW_NODES[node].get("legacy")
        if legacy and renpy.can_load(story_flow_slot(legacy)):
            return story_flow_slot(legacy)
        return None

    def story_flow_reached(node):
        if node == story_flow_current():
            return True
        if "phase" in STORY_FLOW_NODES[node]:
            return node in persistent.story_flow_parts or story_flow_saved_slot(node) is not None
        return renpy.seen_label(node) or story_flow_saved_slot(node) is not None

    def story_flow_visit(label, abnormal):
        if label not in STORY_FLOW_NODES and label not in ("phase_left", "phase_right"):
            return
        if renpy.context_nesting_level() != 0 or _in_replay:
            return
        node = label if label in STORY_FLOW_NODES else None
        current = story_flow_current()
        if node:
            store.story_flow_scene = label
        elif label in ("phase_left", "phase_right") and current in STORY_FLOW_NODES:
            scene = story_flow_scene or STORY_FLOW_NODES[current]["scene"]
            node = STORY_FLOW_PHASES.get((scene, gs("phasetitle_a"), gs("phasetitle_b")))
        if node:
            if (current, node) in STORY_FLOW_LINKS:
                persistent.story_flow_edges.add((current, node))
            if "phase" in STORY_FLOW_NODES[node]:
                persistent.story_flow_parts.add(node)
            store.story_flow_position = node

    def story_flow_can_capture(node):
        return (node in STORY_FLOW_NODES and not main_menu and not _in_replay
            and renpy.context_nesting_level() == 0 and config.save
            and renpy.current_interact_type() in ("nvl", "say", "menu")
            and (renpy.get_statement_name() or "").startswith(("say", "menu"))
            and renpy.get_ongoing_transition() is None
            and not story_flow_saved_slot(node))

    def story_flow_capture(node):
        if node != story_flow_current() or not story_flow_can_capture(node):
            return

        greedy_rollback = getattr(store, "_greedy_rollback", True)
        try:
            # 跳转落在这句台词或选项，保留当前场景的调用栈和分支变量。
            store._greedy_rollback = False
            renpy.take_screenshot()
            renpy.save(story_flow_slot(node), extra_info=STORY_FLOW_NODES[node]["title"])
        except OSError as error:
            renpy.log("流程图节点 %s 未能保存：%s" % (node, error))
        finally:
            store._greedy_rollback = greedy_rollback
            renpy.game.interface.lose_screenshot()

    def story_flow_preview(node):
        slot = story_flow_saved_slot(node)
        thumbnail = renpy.slot_screenshot(slot) if slot else None
        if thumbnail:
            return thumbnail
        spec = STORY_FLOW_NODES[node].get("preview")
        if spec:
            name, x, y, width, height = spec
            return Crop((x, y, width, height), "story_chart/" + name)
        return None

    def story_flow_focus_y(node):
        return max(0, STORY_FLOW_NODES[node]["y"] - 320)

    config.label_callbacks.append(story_flow_visit)
    config.overlay_screens.append("story_flow_checkpoint")

screen story_flow_checkpoint():
    $ node = story_flow_current()
    if story_flow_can_capture(node):
        timer 0.15 action Function(story_flow_capture, node, _update_screens=False)

screen story_flow():
    tag menu

    $ current = story_flow_current()
    default selected = current if current in STORY_FLOW_NODES else "s20"
    default scroll = ui.adjustment()
    default initial_scroll = story_flow_focus_y(selected)

    key "game_menu" action ShowMenu("system_menu")
    text "流程图" style "remake_scene_name"

    fixed:
        pos (386, 108)
        xysize (1490, 920)
        add Solid("#101724")
        add Solid("#263d50") xysize (1490, 2)

        text "剧情流程图" style "story_flow_heading" size 36 pos (30, 20)
        text "滚动浏览章节，点缩略图查看场景。" style "story_flow_note" size 21 pos (31, 72)

        hbox:
            pos (812, 73)
            spacing 25
            for group in ("akiha", "hisui", "kohaku"):
                $ name, accent = STORY_FLOW_LANES[group]
                text name style "story_flow_note" size 18 color accent

        hbox:
            pos (1180, 24)
            spacing 10
            if current in STORY_FLOW_NODES:
                textbutton "当前位置":
                    style "story_flow_button"
                    xysize (134, 43)
                    action [SetScreenVariable("selected", current), Function(scroll.change, story_flow_focus_y(current))]
            textbutton "返回菜单":
                style "story_flow_button"
                xysize (134, 43)
                action ShowMenu("system_menu")

        viewport:
            id "scene_map"
            pos (28, 118)
            xysize (1030, 768)
            yadjustment scroll
            yinitial initial_scroll
            scrollbars "vertical"
            mousewheel True
            draggable True
            pagekeys True

            fixed:
                xysize (1004, STORY_FLOW_DATA["height"])
                add Solid("#0d1420")

                add Solid("#121f2e") xysize (114, STORY_FLOW_DATA["height"])
                for y, chapter in STORY_FLOW_DATA["chapters"]:
                    add Solid("#2b4a60") pos (0, y) xysize (1004, 2)
                    text chapter style "story_flow_chapter" pos (18, y + 8)

                for src, dst, segments in STORY_FLOW_DATA["links"]:
                    for x, y, w, h in segments:
                        add Solid("#334b60") pos (x, y) xysize (w, h)

                for src, dst, segments in STORY_FLOW_DATA["links"]:
                    if (src, dst) in persistent.story_flow_edges:
                        for x, y, w, h in segments:
                            add Solid("#699d9f") pos (x, y) xysize (w, h)

                for node, data in STORY_FLOW_NODES.items():
                    use story_flow_card(node, data, selected, current)

        use story_flow_detail(selected, current)

screen story_flow_card(node, data, selected, current):
    $ reached = story_flow_reached(node)
    $ thumb = story_flow_preview(node) if reached else None
    $ accent = STORY_FLOW_LANES[data["lane"]][1]
    $ border = "#aefff1" if node == current else "#ffe1a7" if selected == node else accent if reached else "#294258"

    button:
        id ("flow-card-" + node)
        style "empty"
        pos (data["x"], data["y"])
        xysize (STORY_FLOW_CARD_W, STORY_FLOW_CARD_H)
        background Solid(border)
        hover_background Solid("#ffe1a7")
        selected_background Solid("#ffe1a7")
        alt (data["title"] if reached else "未到达")
        action SetScreenVariable("selected", node)

        fixed:
            pos (2, 2)
            xysize (STORY_FLOW_CARD_W - 4, STORY_FLOW_CARD_H - 4)
            add Solid("#172b3a" if reached else "#101e2b")
            if thumb:
                add thumb xysize (STORY_FLOW_CARD_W - 4, STORY_FLOW_CARD_H - 4)
            else:
                text ("选择" if reached and node.startswith("f") else "未到达" if not reached else "剧情") style "story_flow_note" size 14 align (0.5, 0.5)
            if node == current:
                add Solid("#aefff1") pos (0, STORY_FLOW_CARD_H - 8) xysize (STORY_FLOW_CARD_W - 4, 4)

screen story_flow_detail(node, current):
    $ data = STORY_FLOW_NODES[node]
    $ reached = story_flow_reached(node)
    $ slot = story_flow_saved_slot(node)
    $ thumbnail = story_flow_preview(node) if reached else None
    $ lane, accent = STORY_FLOW_LANES[data["lane"]]

    fixed:
        pos (1080, 118)
        xysize (382, 768)
        add Solid("#192536")
        add Solid(accent if reached else "#395169") xysize (382, 3)

        vbox:
            pos (18, 18)
            xsize 346
            spacing 14

            if reached:
                $ details = [lane, data["day"]]
                if node == current:
                    $ details.append("当前场景")
                text "  /  ".join(details) style "story_flow_note" size 18 color accent
            else:
                text "尚未到达" style "story_flow_note" size 18

            frame:
                style "empty"
                background Solid("#101a28")
                xysize (346, 195)
                if thumbnail:
                    add thumbnail xysize (346, 195)
                else:
                    text "暂无缩略图" style "story_flow_note" align (0.5, 0.5)

            if reached:
                text data["title"] style "story_flow_heading" size 28
                if data["excerpt"]:
                    text data["excerpt"] style "story_flow_note" size 22 substitute False
            else:
                text "游玩到这里后可查看场景。" style "story_flow_note"

        if slot:
            textbutton "跳转到这里":
                style "story_flow_button"
                pos (18, 692)
                xysize (346, 54)
                action Confirm(
                    "跳转到「%s」？这会恢复记录该节点时的剧情和选择。请先保存想保留的当前进度。" % data["title"],
                    FileLoad(slot, confirm=False, slot=True))
        elif reached:
            text "再次到达后可跳转" style "story_flow_note" pos (18, 706)

style story_flow_heading is gui_text:
    size 28
    bold True
    color "#eef5fb"

style story_flow_chapter is story_flow_heading:
    size 20
    color "#c8deed"

style story_flow_note is gui_text:
    size 21
    color "#c4d4e4"

style story_flow_button is empty:
    background Solid("#253c51")
    hover_background Solid("#3b566e")

style story_flow_button_text is story_flow_note:
    align (0.5, 0.5)
    color "#eff6fb"
