import { useEffect, useState } from "react";
import { api, ApiError, STATUS_LABEL, won, type Order } from "./api";

const CANCELLABLE = new Set(["PENDING_PAYMENT", "PAYMENT_FAILED"]);

export default function OrdersPage({ onNotice }: { onNotice: (m: string) => void }) {
  const [orders, setOrders] = useState<Order[] | null>(null);

  const load = () => api.orders().then(setOrders).catch(() => onNotice("주문내역을 불러오지 못했습니다"));
  useEffect(() => {
    load();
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

  if (!orders) return <p>불러오는 중…</p>;
  if (orders.length === 0) return <p data-testid="orders-empty">주문내역이 없습니다</p>;

  return (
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
            <p className="muted">결제 기한 {new Date(o.expires_at).toLocaleTimeString("ko-KR")} (결제는 3단계에서 추가)</p>
          )}
          {CANCELLABLE.has(o.status) && (
            <button data-testid="order-cancel" onClick={() => cancel(o.order_no)}>주문 취소</button>
          )}
        </li>
      ))}
    </ul>
  );
}
