"""장애 주입 관리 API. 관리자 화면용(/api/admin/faults, admin JWT)과 테스트용(/api/qa/faults, QA 토큰)이 같은 동작."""
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import faults
from ..db import get_db
from ..payments.gateway import all_gateways
from ..security import require_admin
from ..services.orders import integrity_report
from ..services.payments import reconcile, toss_reconcile_targets


class FaultIn(BaseModel):
    enabled: bool
    params: dict[str, Any] = {}


def build(prefix: str, dependency) -> APIRouter:
    r = APIRouter(prefix=prefix, tags=["faults"], dependencies=[Depends(dependency)])

    @r.get("/faults")
    def list_faults():
        return faults.list_all()

    @r.put("/faults/{key}")
    def set_fault(key: str, body: FaultIn):
        return faults.set_fault(key, body.enabled, body.params)

    @r.post("/faults/reset")
    def reset_faults():
        faults.reset_all()
        return faults.list_all()

    @r.get("/integrity")
    def integrity(db: Session = Depends(get_db)):
        return integrity_report(db)

    @r.post("/jobs/reconcile")
    def run_reconcile(db: Session = Depends(get_db)):
        fixed = []
        for pg in all_gateways():
            targets = toss_reconcile_targets(db) if pg.provider == "TOSS" else None
            fixed += reconcile(db, pg, targets)
        return {"fixed": fixed}

    return r


admin_router = build("/api/admin", require_admin)
