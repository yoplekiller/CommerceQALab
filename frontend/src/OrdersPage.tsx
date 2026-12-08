import { useEffect, useState } from "react";
import { api, ApiError, STATUS_LABEL, won, type Order, type OrderDetail, type PaymentConfig } from "./api";
import { requestTossPayment } from "./tossPay";

const CANCELLABLE = new Set(["PENDING_PAYMENT", "PAYMENT_FAILED"]);
const PAYABLE = CANCELLABLE;
const REFUNDABLE = new Set(["PAID", "PARTIALLY_CANCELLED"]);
const SCENARIOS = [
  ["SUCCESS", "정상 승인"],
  ["REJECT_CARD_PAYMENT", "카드 거절"],
  ["INSUFFICIENT_BALANCE", "잔액 부족"],
] as const;

export default function OrdersPage({ onNotice }: { onNotice: (m: string) => void }) {
  const [orders, setOrders] = useState<Order[] | null>(null);
  const [scenario, setScenario] = useState<string>("SUCCESS");
  const [busy, setBusy] = useState<string | null>(null);
  const [details, setDetails] = useState<Record<string, OrderDetail>>({});
  const [payConfig, setPayConfig] = useState<PaymentConfig | null>(null);

  const toggleDetail = async (orderNo: string) => {
    if (details[orderNo]) {
      const { [orderNo]: _, ...rest } = details;
      return setDetails(rest);
    }
    try {
      const d = await api.orderDetail(orderNo);
      setDetails((prev) => ({ ...prev, [orderNo]: d }));
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : "상세를 불러오지 못했습니다");
    }
  };

  const load = () => api.orders().then(setOrders).catch(() => onNotice("주문내역을 불러오지 못했습니다"));
  useEffect(() => {
    load();
    api.paymentConfig().then(setPayConfig).catch(() => setPayConfig(null)); // 실패하면 Mock 결제만
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const cancel = async (orderNo: string) => {
    try {
      await api.cancelOrder(orderNo);
      onNotice(`주문 ${orderNo}을(를) 취소했습니다`);
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : "취소에 실패했습니다");
    }
    load(); // 실패해도 최신 상태로 (예: 그사이 결제 만료로 이미 취소됨)
  };

  const pay = async (o: Order) => {
    setBusy(o.order_no);
    try {
      // 금액은 화면 값이 아니라 서버가 내려준 주문 금액. 서버가 다시 한 번 검증한다(PAY-02).
      const auth = await api.mockCheckout(o.order_no, o.total_amount, scenario);
      // 한 번의 '결제하기' 클릭 = 하나의 Idempotency-Key → 네트워크 재시도해도 결제 1건
      await api.confirmPayment(auth.payment_key, auth.order_no, auth.amount, crypto.randomUUID());
      onNotice(`주문 ${o.order_no} 결제가 완료되었습니다`);
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : "결제에 실패했습니다");
    }
    setBusy(null);
    load();
  };

  // 토스 Sandbox 결제창으로 이동한다. 결과는 successUrl로 돌아와 App이 승인한다(tossPay.ts).
  const payToss = async (o: Order) => {
    const key = payConfig?.toss.client_key;
    if (!key) return;
    setBusy(o.order_no);
    try {
      // 결제창을 열기 전에 기한부터 늘린다. 만료·결제된 주문이면 여기서 409 → 결제창을 열지 않음
      const extended = await api.openPaymentWindow(o.order_no);
      await requestTossPayment(key, extended);
    } catch (err) {
      if (err instanceof ApiError) {
        onNotice(err.message);
        setBusy(null);
        load();
        return;
      }
      // 구매자가 결제창을 닫으면 SDK가 오류(USER_CANCEL 등)를 던진다
      onNotice(err instanceof Error ? `토스 결제창: ${err.message}` : "토스 결제창을 열지 못했습니다");
      setBusy(null);
      // 기한은 이미 서버에서 늘어났다 → 목록을 다시 불러와야 화면 기한도 맞는다 (12-08 브라우저 확인에서 발견)
      load();
    }
  };

  const refund = async (o: Order) => {
    setBusy(o.order_no);
    try {
      const detail = await api.orderDetail(o.order_no);
      const payment = detail.payments.find((p) => p.status === "DONE" || p.status === "PARTIAL_CANCELED");
      if (!payment) throw new Error("취소할 결제가 없습니다");
      await api.cancelPayment(payment.payment_key, "고객 요청");
      onNotice(`주문 ${o.order_no} 결제를 취소했습니다`);
    } catch (err) {
      onNotice(err instanceof Error ? err.message : "결제 취소에 실패했습니다");
    }
    setBusy(null);
    load();
  };

  if (!orders) return <p>불러오는 중…</p>;
  if (orders.length === 0) return <p data-testid="orders-empty">주문내역이 없습니다</p>;

  return (
    <>
    <label className="inline muted">
      Mock PG 시나리오 ("결제하기" 버튼)
      <select data-testid="pg-scenario" value={scenario} onChange={(e) => setScenario(e.target.value)}>
        {SCENARIOS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
      </select>
    </label>
    <ul className="orders">
      {orders.map((o) => (
        <li key={o.order_no} className="card" data-testid="order-row">
          <div className="order-head">
            <strong data-testid="order-no">{o.order_no}</strong>
            <span data-testid="order-status" className={`badge ${o.status}`}>{STATUS_LABEL[o.status] ?? o.status}</span>
          </div>
          <p className="muted">{o.items.map((i) => `${i.product_name} × ${i.quantity}`).join(", ")}</p>
          <p>
            상품 {won(o.items_amount)}
            {o.discount_amount > 0 && <> · 할인 -{won(o.discount_amount)} ({o.coupon_code})</>}
            {" · "}결제금액 <strong data-testid="order-total">{won(o.total_amount)}</strong>
          </p>
          {o.status === "PENDING_PAYMENT" && (
            <p className="muted" data-testid="order-expires">결제 기한 {new Date(o.expires_at).toLocaleTimeString("ko-KR")}</p>
          )}
          <div className="actions">
            {PAYABLE.has(o.status) && (
              <button data-testid="order-pay" className="primary" disabled={busy === o.order_no} onClick={() => pay(o)}>결제하기</button>
            )}
            {PAYABLE.has(o.status) && payConfig?.toss.enabled && (
              <button data-testid="order-pay-toss" disabled={busy === o.order_no} onClick={() => payToss(o)}>토스 결제(Sandbox)</button>
            )}
            {CANCELLABLE.has(o.status) && (
              <button data-testid="order-cancel" onClick={() => cancel(o.order_no)}>주문 취소</button>
            )}
            {REFUNDABLE.has(o.status) && (
              <button data-testid="order-refund" disabled={busy === o.order_no} onClick={() => refund(o)}>결제 취소(환불)</button>
            )}
            <button data-testid="order-detail-toggle" onClick={() => toggleDetail(o.order_no)}>
              {details[o.order_no] ? "상세 닫기" : "결제 상세"}
            </button>
          </div>
          {details[o.order_no] && (
            <div data-testid="order-detail" className="muted">
              {details[o.order_no].payments.length === 0 && <p>결제 내역 없음</p>}
              {details[o.order_no].payments.map((p) => (
                <div key={p.payment_key}>
                  <p>결제 {won(p.amount)} · {p.status} · 잔액 {won(p.balance)}</p>
                  <ul>
                    {/* 사유는 사용자 입력 — React가 텍스트로 이스케이프한다 (SEC-02: raw HTML 삽입 금지) */}
                    {p.cancels.map((c, i) => (
                      <li key={i} data-testid="refund-history">환불 {won(c.amount)} · <span data-testid="refund-reason">{c.reason}</span></li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          )}
        </li>
      ))}
    </ul>
    </>
  );
}
