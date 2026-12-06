/**
 * DefectLens 입력 묶음 만들기 (7단계 연동). DefectLens 코드는 건드리지 않고, DefectLens가 이미 받는 형태로만 만든다.
 *   - expected.png / actual.png : 같은 화면 크기의 정상·장애 스크린샷 → DefectLens "정상·비정상 비교"
 *   - ticket.txt                : 제목/환경/재현 절차/기대 결과/실제 결과 헤더 → DefectLens "본문에서 칸 채우기"(parseTicket)
 *   - meta.json                 : 장애 설정, 요구사항 ID, 무시 영역 후보(주문번호·시각처럼 매번 바뀌는 칸)
 * 출력: <repo>/exports/defectlens/<caseId>/ (gitignore, 실행할 때마다 덮어씀)
 */
import { execSync } from "node:child_process";
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";
import type { Locator, Page } from "@playwright/test";

export const EXPORT_ROOT = path.resolve(__dirname, "../../../exports/defectlens");

export interface Region { x: number; y: number; width: number; height: number; reason: string }

export interface Evidence {
  caseId: string;
  title: string;
  requirementIds: string[];
  fault: { key: string; params: Record<string, unknown> };
  steps: string[];
  expected: string;
  actual: string;
  expectedPng: Buffer;
  actualPng: Buffer;
  ignoreRegions: Region[];
  page: Page;
}

/** 스크린샷 두 장을 같은 조건으로 찍는다 (애니메이션·커서 끔, 뷰포트 크기 고정). */
export const shot = (page: Page) => page.screenshot({ animations: "disabled", caret: "hide" });

/** 매번 값이 바뀌는 칸의 위치를 모은다 → DefectLens에서 무시 영역으로 지정할 후보. */
export async function regionsOf(locator: Locator, reason: string): Promise<Region[]> {
  const out: Region[] = [];
  for (const el of await locator.all()) {
    const b = await el.boundingBox();
    if (b) out.push({ x: Math.floor(b.x), y: Math.floor(b.y), width: Math.ceil(b.width), height: Math.ceil(b.height), reason });
  }
  return out;
}

function gitSha(): string {
  try {
    return execSync("git rev-parse --short HEAD", { cwd: __dirname }).toString().trim();
  } catch {
    return "unknown";
  }
}

export function ticketText(e: Pick<Evidence, "title" | "steps" | "expected" | "actual" | "fault" | "requirementIds">,
                           env: string): string {
  return [
    `제목: ${e.title}`,
    "",
    "환경:",
    env,
    `장애 주입: ${e.fault.key} ${JSON.stringify(e.fault.params)}`,
    `요구사항: ${e.requirementIds.join(", ")}`,
    "",
    "재현 절차:",
    ...e.steps.map((s, i) => `${i + 1}. ${s}`),
    "",
    "기대 결과:",
    e.expected,
    "",
    "실제 결과:",
    e.actual,
    "",
    "첨부:",
    "expected.png (장애 끔), actual.png (장애 켬)",
    "",
  ].join("\n");
}

export function writeEvidence(e: Evidence): string {
  const dir = path.join(EXPORT_ROOT, e.caseId);
  rmSync(dir, { recursive: true, force: true });
  mkdirSync(dir, { recursive: true });
  const vp = e.page.viewportSize();
  const env = `Commerce QA Lab (local) ${gitSha()} / Chromium ${vp?.width}x${vp?.height} / ${e.page.url()}`;
  writeFileSync(path.join(dir, "expected.png"), e.expectedPng);
  writeFileSync(path.join(dir, "actual.png"), e.actualPng);
  writeFileSync(path.join(dir, "ticket.txt"), ticketText(e, env), "utf8");
  const meta = {
    schema: "commerce-qa-lab/defectlens-evidence@1",
    case_id: e.caseId,
    title: e.title,
    requirement_ids: e.requirementIds,
    fault: e.fault,
    viewport: vp,
    app_commit: gitSha(),
    captured_at: new Date().toISOString(),
    files: { expected: "expected.png", actual: "actual.png", ticket: "ticket.txt" },
    ignore_regions: e.ignoreRegions,
  };
  writeFileSync(path.join(dir, "meta.json"), JSON.stringify(meta, null, 2) + "\n", "utf8");
  return dir;
}
