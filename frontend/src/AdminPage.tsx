import { useEffect, useState } from "react";
import { api, ApiError, type Fault, type Integrity } from "./api";

type Params = Fault["params"];

function ParamInput({ name, value, onChange }: { name: string; value: Params[string]; onChange: (v: Params[string]) => void }) {
  const id = `param-${name}`;
  if (typeof value === "boolean")
    return <label className="inline"><input data-testid={id} type="checkbox" checked={value} onChange={(e) => onChange(e.target.checked)} />{name}</label>;
  if (typeof value === "number")
    return <label className="inline">{name}<input data-testid={id} type="number" step="any" value={value} onChange={(e) => onChange(Number(e.target.value))} /></label>;
  return <label className="inline">{name}<input data-testid={id} value={value} onChange={(e) => onChange(e.target.value)} /></label>;
}

function FaultRow({ fault, onSaved, onNotice }: { fault: Fault; onSaved: () => void; onNotice: (m: string) => void }) {
  const [params, setParams] = useState<Params>(fault.params);
  useEffect(() => setParams(fault.params), [fault]);

  const save = async (enabled: boolean) => {
    try {
      await api.setFault(fault.key, enabled, params);
      onNotice(`${fault.key} ${enabled ? "활성화" : "비활성화"}`);
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : "저장 실패");
    }
    onSaved();
  };

  return (
    <li className={`card fault ${fault.enabled ? "on" : ""}`} data-testid="fault-row" data-key={fault.key}>
      <div className="order-head">
        <span><strong>{fault.key}</strong> <span className="muted">[{fault.category}] {fault.description}</span></span>
        <span data-testid="fault-state" className={`badge ${fault.enabled ? "CANCELLED" : ""}`}>{fault.enabled ? "켜짐" : "꺼짐"}</span>
      </div>
      {Object.keys(params).length > 0 && (
        <div className="filters">
          {Object.entries(params).map(([k, v]) => (
            <ParamInput key={k} name={k} value={v} onChange={(nv) => setParams({ ...params, [k]: nv })} />
          ))}
        </div>
      )}
      <div className="actions">
        <button data-testid="fault-enable" className="primary" onClick={() => save(true)}>{fault.enabled ? "설정 적용" : "켜기"}</button>
        {fault.enabled && <button data-testid="fault-disable" onClick={() => save(false)}>끄기</button>}
      </div>
    </li>
  );
}

export default function AdminPage({ onNotice }: { onNotice: (m: string) => void }) {
  const [faults, setFaults] = useState<Fault[]>([]);
  const [integrity, setIntegrity] = useState<Integrity | null>(null);

  const load = () => api.faults().then(setFaults).catch(() => onNotice("장애 목록을 불러오지 못했습니다"));
  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const resetAll = async () => {
    setFaults(await api.resetFaults());
    onNotice("모든 장애를 해제했습니다");
  };
  const check = async () => setIntegrity(await api.integrity());
  const reconcile = async () => {
    const { fixed } = await api.reconcile();
    onNotice(`대사 완료: ${fixed.length}건 복구`);
    check();
  };

  const active = faults.filter((f) => f.enabled).length;
  return (
    <section>
      <div className="order-head">
        <h2>장애 주입 <span data-testid="active-count" className="muted">활성 {active}개</span></h2>
        <button data-testid="faults-reset" onClick={resetAll}>모두 해제</button>
      </div>
      <p className="muted">로컬·테스트 환경 전용입니다. 운영(APP_ENV=production)에서는 어떤 장애도 동작하지 않습니다.</p>
      <ul className="orders">
        {faults.map((f) => <FaultRow key={f.key} fault={f} onSaved={load} onNotice={onNotice} />)}
      </ul>

      <h2>정합성</h2>
      <div className="actions">
        <button data-testid="integrity-check" onClick={check}>정합성 검사</button>
        <button data-testid="reconcile" onClick={reconcile}>대사 실행 (PG ↔ 주문)</button>
      </div>
      {integrity && (
        <div data-testid="integrity-result" className="card">
          {integrity.ok ? <strong>✅ 불일치 없음</strong> : <strong className="error">❌ 불일치 {integrity.issues.length}건</strong>}
          {!integrity.ok && <pre className="issues">{JSON.stringify(integrity.issues, null, 2)}</pre>}
        </div>
      )}
    </section>
  );
}
