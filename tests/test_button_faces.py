"""단추 질감 - 모든 '하는 일이 있는' 단추가 올라온 면 (2026-12-05).

사용자: '홈 새로고침 단추처럼 앱 전체 단추를 입체로'. 주요 단추(새로고침)와 보통 단추는 위가
밝고 아래가 어두운 면 · 위 테두리 밝음 · 아래 테두리 어두움이었는데, 하는 일로 색을 입힌 단추
(창을 연다 `open` · 서버에 일을 시킨다 `run` · 되돌리기 어렵다 `danger`)는 한 색 납작한 면이었다 -
'진행 상황 보기', '지금 상세 스캔 실행' 이 새로고침 옆에서 종이처럼 보였다. 누르면 가라앉는
것(테두리 밝고 어두운 쪽이 뒤바뀜)도 그 셋에는 없었다.
"""

from __future__ import annotations

import unittest

from smvwp.gui import theme

RAISED = ('QPushButton[role="open"] {', 'QPushButton[role="run"] {', "QPushButton#danger {")
PRESSED = ('QPushButton[role="open"]:pressed', 'QPushButton[role="run"]:pressed', "QPushButton#danger:pressed")


def _rule(qss: str, selector: str) -> str:
    start = qss.index(selector)
    return qss[start:qss.index("}", start + len(selector))]


class ButtonFaceTests(unittest.TestCase):
    def tearDown(self):
        theme.use(theme.LIGHT)

    def each_mode(self):
        for mode in (theme.LIGHT, theme.DARK):
            theme.use(mode)
            yield mode, theme.stylesheet()

    def test_role_buttons_are_raised_like_the_primary(self):
        for mode, qss in self.each_mode():
            for selector in RAISED:
                rule = _rule(qss, selector)
                with self.subTest(mode=mode, selector=selector):
                    self.assertIn("qlineargradient", rule)
                    self.assertIn("border-top-color", rule)
                    self.assertIn("border-bottom-color", rule)

    def test_role_buttons_sink_when_pressed(self):
        for mode, qss in self.each_mode():
            for selector in PRESSED:
                with self.subTest(mode=mode, selector=selector):
                    rule = _rule(qss, selector)
                    self.assertIn("border-top-color", rule)

    def test_the_face_is_lighter_on_top(self):
        """위가 밝고 아래가 어둡다 - 두 화면 모두 (어두운 화면에서 흰색을 섞으면 뜬다)."""

        for mode, qss in self.each_mode():
            for selector in RAISED:
                rule = _rule(qss, selector)
                gradient = rule[rule.index("qlineargradient"):]
                colours = [part.split()[1].rstrip(")") for part in gradient.split("stop:")[1:]]
                with self.subTest(mode=mode, selector=selector):
                    self.assertGreater(theme._luminance(colours[0]), theme._luminance(colours[-1]))

    def test_the_face_keeps_the_button_colour(self):
        """면 위·아래가 바탕과 같은 색조 - 가장 센 채널이 그대로다.

        어두운 화면의 테두리 밝은 색(`EDGE_LIGHT`, 남색) 쪽으로 섞은 초안에서 빨간 '지우기'
        위가 보랏빛(`#352f4e`)이 됐다."""

        def strongest(colour):
            channels = [int(colour[index:index + 2], 16) for index in (1, 3, 5)]
            return channels.index(max(channels))

        for tokens in (theme.LIGHT_TOKENS, theme.DARK_TOKENS):
            faces = theme.raised_colors(tokens)
            for name, base_key, _border_key in theme.RAISED_ROLES:
                base = tokens[base_key]
                for colour in faces[name][:2]:
                    with self.subTest(base=base, colour=colour):
                        self.assertEqual(strongest(colour), strongest(base))

    def test_mixing_stays_a_colour(self):
        self.assertEqual(theme._mix("#000000", "#ffffff", 0.5), "#808080")
        self.assertEqual(theme._mix("#123456", "#ffffff", 0), "#123456")


if __name__ == "__main__":
    unittest.main()
