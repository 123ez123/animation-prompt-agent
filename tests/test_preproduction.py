from __future__ import annotations

import copy
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from PIL import Image


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from project_cli import preproduction_errors  # noqa: E402
from export_preproduction_package import export_package  # noqa: E402
from preproduction_common import compose_director_description, parse_director_description  # noqa: E402
from render_preproduction_editor import render  # noqa: E402


class PreproductionValidationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.project = Path(self.temp.name) / "project"
        self.episode_path = self.project / "episodes" / "EP001" / "episode.json"
        source = "01 屋内 内 日\n人物：女孩、奶奶\n△女孩把热汤放到桌上。\n女孩：奶奶，慢慢喝。\n"
        script = self.episode_path.parent / "script" / "original.txt"
        script.parent.mkdir(parents=True)
        script.write_text(source, encoding="utf-8")
        overview = (
            "本集以女孩把一碗热汤送到奶奶面前为核心，用克制的家庭表演呈现照顾关系从习惯动作变成被彼此看见的情感。"
            "人物动作保持真实重量：女孩端碗时肩肘紧张，放稳后才松气；奶奶先看汤再看孩子，让感谢落在眼神而非台词。"
            "空间始终守住桌面、门口与窗户三点轴线，镜头从稳定中景建立距离，只在两人视线相遇时轻微靠近。"
            "午后暖光从窗侧进入，汤汽作为前景层次，不做喧宾夺主的奇观。声音以瓷碗落桌、呼吸和室内底噪为主，音乐延后进入。"
            "节奏先紧后松，结尾停在奶奶握住女孩手腕的安静反应，让观众带着被照顾也被理解的余温离开。"
        )
        self.data = {
            "project": {"name": "热汤", "visual_style": "3D 动画"},
            "episode": {"episode_id": "EP001", "target_model": "Seedance 2.0", "director_overview": overview},
            "workflow": {"phase": "preproduction_edit", "pending_question": None},
            "analysis": {
                "estimated_total_duration_sec": 12,
                "duration_method": "对白按轻声关怀语气实读约 1.8 秒，叠加端碗、落桌、抬眼和反应停顿，并为建立镜头和动作落点保留余量。",
                "animatic_validation_items": ["复核落碗声后奶奶抬眼的 1.2 秒反应是否足够可读"],
            },
            "assets": [
                {"id": "C01", "type": "character", "name": "女孩", "status": "none", "path": ""},
                {"id": "C02", "type": "character", "name": "奶奶", "status": "none", "path": ""},
                {"id": "L01", "type": "location", "name": "屋内", "status": "none", "path": ""},
                {"id": "P01", "type": "prop", "name": "热汤", "status": "none", "path": ""},
            ],
            "segments": [{
                "segment_id": "EP001-S001", "order": 1, "duration": 12, "scene": "01 屋内 内 日",
                "original_script_text": source, "beat_goal": "女孩的照顾被奶奶看见，两人的关系由忙碌转为安静连接。",
                "starting_state": "女孩端着热汤进屋，奶奶坐在桌边尚未注意她。",
                "ending_beat": "奶奶抬眼握住女孩手腕，女孩肩膀放松。",
                "timing_breakdown": {"dialogue_sec": 1.8, "pause_reaction_sec": 2.2, "action_sec": 5.0, "camera_transition_sec": 2.0, "safety_buffer_sec": 1.0},
                "timing_method": "轻声对白实读 1.8 秒；端碗、减速、落桌、手部余势和两人视线反应按可见动作顺序估算。",
                "timing_confidence": "high",
                "director_fields": {
                    "emotion_intent": "温情由小心试探转为被接住的安心。",
                    "spatial_relationship": "女孩从门口进入前景桌边，奶奶坐在对面；两人的手在桌面中央相遇。",
                    "camera_must_show": "中景守住门口与桌面，必须拍到奶奶握住女孩手腕的双人近景。",
                    "performance_scale": "克制；女孩先护碗收紧身体，被握住后才放松肩膀。",
                },
                "director_description": (
                    "情绪：温情由小心试探转为被接住的安心。\n"
                    "空间：女孩从门口进入前景桌边，奶奶坐在对面；两人的手在桌面中央相遇。\n"
                    "镜头：中景守住门口与桌面，必须拍到奶奶握住女孩手腕的双人近景。\n"
                    "表演：克制；女孩先护碗收紧身体，被握住后才放松肩膀。"
                ),
                "asset_ids": ["C01", "C02", "L01", "P01"], "forced_split": False, "split_reason": "",
            }],
        }

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_valid_first_stage_passes(self) -> None:
        self.assertEqual(preproduction_errors(self.data, self.episode_path), [])
        page = render(self.data)
        self.assertIn("一字不删的剧本原文", page)
        self.assertIn("严格校验", page)
        self.assertEqual(page.count("data-asset-name data-asset="), len(self.data["assets"]))
        self.assertIn("保存修改", page)
        self.assertEqual(page.count("data-director-description data-segment="), 1)
        self.assertNotIn("data-director-field=", page)
        self.assertIn('id="export"', page)
        self.assertIn("导出审核包（HTML + 图片）", page)
        self.assertIn("/api/export", page)
        self.assertNotIn("锛", page)

    def test_saved_human_edits_are_colored_without_extra_ui(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["episode"]["director_overview_edited"] = True
        changed["segments"][0]["director_edited_fields"] = ["camera_must_show"]
        page = render(changed)
        self.assertIn('class="overview saved-edited"', page)
        self.assertIn('class="director-combined saved-edited" data-director-description', page)
        self.assertIn("pending-edit", page)
        self.assertNotIn("提交审核修改", page)

    def test_saved_asset_name_edit_is_colored(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["assets"][0]["name_edited"] = True
        page = render(changed)
        self.assertIn('class="asset-name saved-edited"', page)

    def test_combined_director_box_round_trips_four_fields(self) -> None:
        fields = self.data["segments"][0]["director_fields"]
        self.assertEqual(parse_director_description(compose_director_description(fields)), fields)

    def test_combined_director_box_requires_all_headings(self) -> None:
        with self.assertRaisesRegex(ValueError, "四个标题"):
            parse_director_description("情绪：紧张\n空间：门口\n镜头：近景")

    def test_original_text_change_is_rejected(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["segments"][0]["original_script_text"] = changed["segments"][0]["original_script_text"].replace("慢慢喝", "快喝")
        errors = preproduction_errors(changed, self.episode_path)
        self.assertTrue(any("不完全一致" in item for item in errors))

    def test_missing_director_structure_is_rejected(self) -> None:
        changed = copy.deepcopy(self.data)
        del changed["segments"][0]["director_fields"]["spatial_relationship"]
        errors = preproduction_errors(changed, self.episode_path)
        self.assertTrue(any("spatial_relationship" in item for item in errors))

    def test_beat_goal_cannot_use_boilerplate(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["segments"][0]["beat_goal"] = "本段主要表现女孩端着热汤进屋。"
        errors = preproduction_errors(changed, self.episode_path)
        self.assertTrue(any("模板套话" in item for item in errors))

    def test_export_embeds_preview_and_keeps_original_asset(self) -> None:
        asset_path = self.project / "assets" / "characters" / "C01-女孩.png"
        asset_path.parent.mkdir(parents=True)
        Image.new("RGB", (32, 24), "red").save(asset_path)
        self.data["assets"][0].update({
            "status": "ready",
            "path": "assets/characters/C01-女孩.png",
        })
        self.episode_path.write_text(__import__("json").dumps(self.data, ensure_ascii=False), encoding="utf-8")

        output = export_package(self.episode_path)
        with zipfile.ZipFile(output) as archive:
            viewer = archive.read("index.html").decode("utf-8")
            self.assertIn("data:image/webp;base64,", viewer)
            self.assertIn("assets/characters/C01-女孩.png", archive.namelist())


if __name__ == "__main__":
    unittest.main()
