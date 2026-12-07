"""모든 테스트 공용 설정.

PySide6 창을 화면에 띄우지 않도록 Qt를 offscreen 플랫폼으로 고정한다. pytest는 테스트 모듈보다 이 파일을
먼저 읽으므로, 어떤 테스트 파일을 단독으로 실행해도 QApplication이 만들어지기 전에 적용된다.
(이미 QT_QPA_PLATFORM을 지정한 환경이면 그 값을 존중한다.)
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
