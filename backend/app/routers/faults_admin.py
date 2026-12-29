"""장애 주입 관리 API. 관리자 화면용(/api/admin/faults, admin JWT)과 테스트용(/api/qa/faults, QA 토큰)이 같은 동작."""
from collections import Counter
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import faults
from ..db import get_db
from ..models import User
from ..payments.gateway import all_gateways
from ..security import require_admin
from ..security_events import record
from ..services.orders import integrity_report
from ..services.payments import reconcile, toss_reconcile_targets


class FaultIn(BaseModel):
    enabled: bool
    params: dict[str, Any] = {}


def _record_issues(issues: list[dict]) -> None:
    """규칙마다 1건. 같은 문제가 남아 있으면 검사할 때마다 다시 남는다(새로 생긴 건수가 아니라 검사 결과)."""
    for rule, count in Counter(i["rule"] for i in issues).items():
        record("integrity.violation", "integrity", rule_id="integrity." + rule.lower(), detection="detected",
               severity="high", context={"issue_count": count})


def build(prefix: str, dependency) -> APIRouter:
    r = APIRouter(prefix=prefix, tags=["faults"], dependencies=[Depends(dependency)])

    @r.get("/faults")
    def list_faults():
        return faults.list_all()

    @r.put("/faults/{key}")
    def set_fault(key: str, body: FaultIn, actor: User | None = Depends(dependency)):
        return faults.set_fault(key, body.enabled, body.params, actor.id if actor else None)

    @r.post("/faults/reset")
    def reset_faults(actor: User | None = Depends(dependency)):
        faults.reset_all(actor.id if actor else None)
        return faults.list_all()

    @r.get("/integrity")
    def integrity(db: Session = Depends(get_db)):
        report = integrity_report(db)
        _record_issues(report["issues"])
        return report

    @r.post("/jobs/reconcile")
    def run_reconcile(db: Session = Depends(get_db)):
        fixed = []
        for pg in all_gateways():
            targets = toss_reconcile_targets(db) if pg.provider == "TOSS" else None
            fixed += reconcile(db, pg, targets)
        return {"fixed": fixed}

    return r


admin_router = build("/api/admin", require_admin)
