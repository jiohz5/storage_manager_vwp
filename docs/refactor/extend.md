# 확장 갈래 (`claude/rf-extend`)

`claude/rf-engine` 위에 쌓았다. 기본 동작은 그대로고, 쓸 수 있는 자리만 넓힌다.

## 더한 것

- **폴더 이름 규칙을 설정으로**: `run_dir_marks` (기본 `_run_`) · `run_stage_dirs` · `run_backup_dir`. 전에는 코드에 박혀 있어 run 이름이
  다른 파트는 run 폴더별 · 과제 생성 · 백업 대조를 하나도 못 썼다.
- **`smvwp_cli.py export`**: 창이 읽는 결과 일곱 가지를 CSV · JSON 으로. 저장소에 새로 묻지 않고, 보기 전용인 사람도 쓴다.
  있는 파일은 덮어쓰지 않는다. 계정을 더한 줄은 없다.

## 위험

- 낮다. 설정을 안 고치면 전과 같다.
- 규칙은 프로세스마다 하나다 (`workflow.use`). 새 프로세스를 띄우는 길을 더하면 거기서도 불러야 한다 - 지금 있는 셋은 시험이 지킨다.

## 확인

- `test_structure_rules` (갈래 · 대조 프로세스에 규칙이 닿는지까지), `test_export`.
