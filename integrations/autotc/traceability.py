"""요구사항 추적 + AutoTC 연동 (7단계).

    python integrations/autotc/traceability.py matrix                 # docs/TRACEABILITY.md (요구사항 ↔ 자동 테스트)
    python integrations/autotc/traceability.py spec --prefix ORD STK CPN PAY   # AutoTC 입력 기획서
    python integrations/autotc/traceability.py compare <AutoTC 결과 JSON>      # AutoTC TC ↔ Lab 요구사항 ID ↔ 기존 테스트

- 요구사항: docs/01_REQUIREMENTS.md 표의 `| ID | 내용 | 상태 |` 행
- API 테스트: pytest 수집 결과의 `req` 마커 (모듈·클래스·함수 마커 모두 — 정규식으로 소스를 긁지 않는다)
- E2E 테스트: Playwright 테스트 제목 앞의 ID (`PAY-01/PAY-04 ...`, `PROD-02/03/04 ...` 축약 포함)
- AutoTC는 LLM이 요구사항을 REQ-N으로 다시 번호 매긴다. 원래 ID를 되찾는 순서:
  ① REQ 원문에 `[PAY-02]` 같은 표기가 남아 있으면 그것 ② 없으면 기획서에 넣은 요구사항 중 글자 2-gram Dice 1순위 — 점수가 낮거나 2순위와 차이가 작으면 '매핑 불확실'
  → 추정을 사실처럼 쓰지 않기 위해 매핑 근거(method, score)를 표에 그대로 남긴다.
"""
import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REQ_DOC = ROOT / "docs" / "01_REQUIREMENTS.md"
E2E_DIR = ROOT / "tests" / "e2e" / "specs"
OUT_MATRIX = ROOT / "docs" / "TRACEABILITY.md"
OUT_SPEC = Path(__file__).resolve().parent / "spec_commerce_qa_lab.md"

ROW = re.compile(r"^\|\s*([A-Z]+-\d{2})\s*\|\s*(.+?)\s*\|\s*(.*?)\s*\|\s*$")
E2E_TITLE = re.compile(r"""test\(\s*["'`]([A-Z]+-\d{2}(?:/(?:[A-Z]+-)?\d{2})*)\s+([^"'`]*)""")
ID_IN_TEXT = re.compile(r"\b([A-Z]{2,5}-\d{2})\b")
# 매핑 '확실' 기준: 1순위 Dice >= SIM_MIN 이고 2순위의 SIM_MARGIN배 이상.
# 근거: SPEC-CQL-01 실행(2026-12-06) 10건을 원문과 사람이 대조 — 후보를 입력 18개로 좁히면 1순위는 10/10 정답,
# 다만 점수 0.17~0.20인 3건은 LLM이 크게 바꿔 쓴 문장이라 '불확실'로 남겨 사람 확인을 받는다. 표본 10건 기준이라 재조정 대상.
SIM_MIN = 0.30
SIM_MARGIN = 1.5


def load_requirements() -> dict[str, dict]:
    reqs, section = {}, ""
    for line in REQ_DOC.read_text(encoding="utf-8").splitlines():
        if line.startswith("### ") or line.startswith("## "):
            section = line.lstrip("# ").strip()
        m = ROW.match(line)
        if m:
            rid, text, status = m.groups()
            reqs[rid] = {"id": rid, "text": text, "status": status, "section": section}
    return reqs


def collect_api_tests() -> dict[str, list[str]]:
    """pytest 수집만 해서(실행 X) 테스트별 req 마커를 모은다. 서버가 꺼져 있어도 된다."""
    import pytest

    found: dict[str, list[str]] = defaultdict(list)

    class Collector:
        def pytest_collection_modifyitems(self, items):
            for item in items:
                base = item.nodeid.split("[")[0]  # parametrize 케이스는 테스트 1개로 센다
                for m in item.iter_markers("req"):
                    for rid in m.args:
                        if base not in found[rid]:
                            found[rid].append(base)

    code = pytest.main(["--collect-only", "-q", "-p", "no:cacheprovider", str(ROOT / "tests" / "api")],
                       plugins=[Collector()])
    if code not in (0, 5):
        sys.exit(f"pytest 수집 실패 (exit {code})")
    return found


def _expand(ids: str) -> list[str]:
    """'PROD-02/03/04' → PROD-02, PROD-03, PROD-04 / 'PAY-01/PAY-04' → PAY-01, PAY-04"""
    out, prefix = [], ""
    for part in ids.split("/"):
        if "-" in part:
            prefix = part.split("-")[0]
            out.append(part)
        else:
            out.append(f"{prefix}-{part}")
    return out


def collect_e2e_tests() -> dict[str, list[str]]:
    found: dict[str, list[str]] = defaultdict(list)
    for spec in sorted(E2E_DIR.glob("*.spec.ts")):
        for m in E2E_TITLE.finditer(spec.read_text(encoding="utf-8")):
            for rid in _expand(m.group(1)):
                found[rid].append(f"{spec.name} › {m.group(1)} {m.group(2).strip()}")
    return found


def cmd_matrix(_args) -> None:
    reqs = load_requirements()
    api, e2e = collect_api_tests(), collect_e2e_tests()
    unknown = sorted((set(api) | set(e2e)) - set(reqs))
    implemented = [r for r in reqs.values() if "✅" in r["status"] or "원칙" in r["status"]]
    no_test = [r for r in implemented if not api.get(r["id"]) and not e2e.get(r["id"])]
    api_count = len({t for ts in api.values() for t in ts})
    lines = [
        "# 요구사항 추적표 (자동 생성)",
        "",
        "> `python integrations/autotc/traceability.py matrix` 로 다시 만든다. 손으로 고치지 말 것.",
        "> API = pytest `req` 마커(수집 기준, parametrize는 1개로 셈), E2E = Playwright 제목 앞 ID. "
        "테스트가 요구사항을 **충분히** 검증하는지는 이 표가 말해 주지 않는다 — 연결 여부만 보여 준다.",
        "",
        f"- 요구사항 {len(reqs)}개 (구현·원칙 {len(implemented)}개) · ID가 붙은 API 테스트 함수 {api_count}개",
        f"- **연결된 테스트가 없는 구현 요구사항: {len(no_test)}개** " + (", ".join(r["id"] for r in no_test) or "없음"),
        f"- 문서에 없는 ID를 단 테스트: {', '.join(unknown) or '없음'}",
        "",
        "| ID | 요구사항 (앞부분) | 상태 | API | E2E |",
        "|---|---|---|---:|---:|",
    ]
    for r in reqs.values():
        text = r["text"].replace("|", "\\|")
        text = text if len(text) <= 60 else text[:60] + "…"
        a, e = len(api.get(r["id"], [])), len(e2e.get(r["id"], []))
        mark = " ⚠️" if r in no_test else ""
        lines.append(f"| {r['id']}{mark} | {text} | {r['status']} | {a} | {e} |")
    lines += ["", "## 요구사항별 테스트 목록", ""]
    for r in reqs.values():
        tests = api.get(r["id"], []) + e2e.get(r["id"], [])
        if tests:
            lines.append(f"<details><summary>{r['id']} ({len(tests)})</summary>\n")
            lines += [f"- `{t}`" for t in tests]
            lines.append("\n</details>")
    OUT_MATRIX.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{OUT_MATRIX.relative_to(ROOT)}: 요구사항 {len(reqs)}, 테스트 없는 구현 요구사항 {len(no_test)}, 모르는 ID {len(unknown)}")


def cmd_spec(args) -> None:
    """AutoTC `--spec-file` 입력용 기획서. 원래 ID를 [ID]로 문장 앞에 남겨 LLM이 보존하면 정확히 되찾을 수 있게 한다."""
    reqs = [r for r in load_requirements().values() if any(r["id"].startswith(p + "-") for p in args.prefix)]
    if not reqs:
        sys.exit("선택된 요구사항이 없습니다 (--prefix 확인)")
    lines = ["# Commerce QA Lab 기획서 (요구사항 발췌)", "",
             "개인용 커머스 QA 플랫폼. 회원이 장바구니로 주문하고 Mock PG로 결제·취소한다. 금액은 원화 정수.", ""]
    section = None
    for r in reqs:
        if r["section"] != section:
            section = r["section"]
            lines += ["", f"## {section}"]
        text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", r["text"]).replace("**", "").replace("`", "")
        lines.append(f"- [{r['id']}] {text}")
    OUT_SPEC.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{OUT_SPEC.relative_to(ROOT)}: 요구사항 {len(reqs)}개 ({', '.join(args.prefix)})")


def _bigrams(text: str) -> set[str]:
    t = re.sub(r"[\s*`()\[\],.·—\-]", "", text.lower())
    return {t[i:i + 2] for i in range(len(t) - 1)}


def _dice(a: str, b: str) -> float:
    A, B = _bigrams(a), _bigrams(b)
    return 2 * len(A & B) / (len(A) + len(B)) if A and B else 0.0


def map_autotc_requirement(text: str, candidates: dict[str, str]) -> dict:
    """AutoTC가 바꿔 쓴 요구사항 → 입력 기획서의 원래 ID.

    candidates = 기획서에 넣은 요구사항만(ID → 기획서 문장). 전체 요구사항 문서와 비교하면 넣지도 않은 CART 등이 걸린다.
    SequenceMatcher는 어순이 바뀐 한국어 문장에 약해서(REQ-4 Idempotency 0.33) 글자 2-gram Dice를 쓴다.
    """
    ids = sorted({i for i in ID_IN_TEXT.findall(text) if i in candidates})
    if ids:
        return {"ids": ids, "method": "id", "score": 1.0, "second": None, "sure": True}
    ranked = sorted(((_dice(text, t), rid) for rid, t in candidates.items()), reverse=True)
    if not ranked:
        return {"ids": [], "method": "similarity", "score": 0.0, "second": None, "sure": False}
    (s1, best), s2 = ranked[0], (ranked[1][0] if len(ranked) > 1 else 0.0)
    sure = s1 >= SIM_MIN and s1 >= SIM_MARGIN * s2
    return {"ids": [best], "method": "dice", "score": round(s1, 2), "second": round(s2, 2), "sure": sure}


def load_spec_candidates() -> dict[str, str]:
    if not OUT_SPEC.exists():
        sys.exit(f"{OUT_SPEC.relative_to(ROOT)} 없음 — 먼저 `spec` 으로 AutoTC 입력 기획서를 만드세요")
    return dict(re.findall(r"^- \[([A-Z]+-\d{2})\] (.+)$", OUT_SPEC.read_text(encoding="utf-8"), re.M))


def cmd_compare(args) -> None:
    data = json.loads(Path(args.result).read_text(encoding="utf-8"))
    result = data[0] if isinstance(data, list) else data
    reqs, api, e2e = load_requirements(), collect_api_tests(), collect_e2e_tests()
    candidates = load_spec_candidates()
    selected = set(candidates)

    req_map = {}
    for r in result.get("requirements", []):
        if r.get("status") != "OK":
            continue
        req_map[r["requirement_id"]] = {**map_autotc_requirement(r["original_text"], candidates),
                                        "text": r["original_text"]}

    tcs_by_lab: dict[str, list[str]] = defaultdict(list)
    unmapped_tcs = []
    for tc in result.get("test_cases", []):
        lab_ids = sorted({i for ref in tc.get("requirement_refs", []) for i in req_map.get(ref, {}).get("ids", [])
                          if req_map[ref]["sure"]})
        if not lab_ids:
            unmapped_tcs.append(tc)
        for i in lab_ids:
            tcs_by_lab[i].append(tc["tc_id"])

    lines = [
        f"# AutoTC 결과 ↔ Commerce QA Lab 요구사항 비교 ({Path(args.result).name})",
        "",
        "> `traceability.py compare` 로 생성. AutoTC(LLM)가 매긴 REQ-N을 원래 ID로 되돌린 근거(method·score)를 함께 적는다.",
        "> 이 표는 **연결 관계**만 보여 준다. AutoTC TC가 맞는 내용인지는 사람이 채점해야 한다 (AutoTC 데모 채점 방식과 같음).",
        "",
        f"- AutoTC 요구사항 {len(req_map)}개 → 원래 ID 매핑 확실 {sum(m['sure'] for m in req_map.values())}개 / 불확실 {sum(not m['sure'] for m in req_map.values())}개",
        f"- AutoTC TC {len(result.get('test_cases', []))}개 중 Lab 요구사항에 연결 못 한 TC {len(unmapped_tcs)}개",
        f"- 입력 요구사항 {len(selected)}개 중 AutoTC TC가 하나도 없는 것: "
        + (", ".join(sorted(i for i in selected if not tcs_by_lab.get(i))) or "없음"),
        "",
        "## 1. AutoTC REQ-N → 원래 ID",
        "",
        f"매핑 기준: 기획서에 넣은 {len(selected)}개만 후보, 글자 2-gram Dice. 1순위 ≥ {SIM_MIN} 이고 2순위의 {SIM_MARGIN}배 이상이면 확실.",
        "",
        "| AutoTC | 원래 ID | 근거 | 1순위 | 2순위 | AutoTC가 쓴 요구사항 (앞부분) |",
        "|---|---|---|---:|---:|---|",
    ]
    for rid, m in req_map.items():
        t = m["text"].replace("|", "\\|")
        t = t if len(t) <= 70 else t[:70] + "…"
        ids = ", ".join(m["ids"]) + ("" if m["sure"] else " (불확실)")
        second = "" if m["second"] is None else m["second"]
        lines.append(f"| {rid} | {ids} | {m['method']} | {m['score']} | {second} | {t} |")
    lines += ["", "## 2. Lab 요구사항별: AutoTC TC 수 vs 이미 있는 자동 테스트", "",
              "| ID | AutoTC TC | API 테스트 | E2E | 해석 |", "|---|---:|---:|---:|---|"]
    for rid in sorted(selected):
        n_tc, n_api, n_e2e = len(tcs_by_lab.get(rid, [])), len(api.get(rid, [])), len(e2e.get(rid, []))
        if n_tc and (n_api or n_e2e):
            note = "둘 다 있음 → AutoTC TC 중 자동 테스트에 없는 관점이 있는지 비교 대상"
        elif n_tc:
            note = "AutoTC만 있음 → 자동화 후보 또는 수동 TC"
        elif n_api or n_e2e:
            note = "자동 테스트만 있음 → AutoTC가 놓친 요구사항"
        else:
            note = "둘 다 없음"
        lines.append(f"| {rid} | {n_tc} | {n_api} | {n_e2e} | {note} |")
    if unmapped_tcs:
        lines += ["", "## 3. Lab 요구사항에 연결 못 한 AutoTC TC (창작 의심 또는 매핑 실패 — 사람 확인)", ""]
        for tc in unmapped_tcs:
            guess = sorted({i for ref in tc.get("requirement_refs", []) for i in req_map.get(ref, {}).get("ids", [])})
            hint = f" (후보: {', '.join(guess)} — 불확실 매핑)" if guess else ""
            lines.append(f"- {tc['tc_id']} refs={tc.get('requirement_refs')}{hint} : {tc.get('테스트시나리오', '')}")
    out = Path(args.out) if args.out else ROOT / "docs" / "autotc" / f"compare_{Path(args.result).stem}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{out.relative_to(ROOT)}: AutoTC 요구사항 {len(req_map)}, TC {len(result.get('test_cases', []))}, 연결 못 한 TC {len(unmapped_tcs)}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("matrix").set_defaults(fn=cmd_matrix)
    s = sub.add_parser("spec")
    s.add_argument("--prefix", nargs="+", default=["ORD", "STK", "CPN", "PAY"])
    s.set_defaults(fn=cmd_spec)
    c = sub.add_parser("compare")
    c.add_argument("result")
    c.add_argument("--out")
    c.set_defaults(fn=cmd_compare)
    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
