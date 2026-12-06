// 토스페이먼츠 결제창(SDK v2, API 개별 연동 키 test_ck_) — 4단계 Sandbox.
// 테스트 키라 승인은 가상이고 돈은 빠져나가지 않는다.
// 흐름: 결제창 → successUrl(?toss=success&paymentKey&orderId&amount) → 서버 승인 API(금액은 서버가 다시 검증)
import { api, type Order, type Payment } from "./api";

const SDK_URL = "https://js.tosspayments.com/v2/standard";

type TossPaymentsFn = ((clientKey: string) => {
  payment: (o: { customerKey: string }) => {
    requestPayment: (req: Record<string, unknown>) => Promise<void>;
  };
}) & { ANONYMOUS: string };

declare global {
  interface Window {
    TossPayments?: TossPaymentsFn;
  }
}

let sdkPromise: Promise<TossPaymentsFn> | null = null;

function loadSdk(): Promise<TossPaymentsFn> {
  if (window.TossPayments) return Promise.resolve(window.TossPayments);
  sdkPromise ??= new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = SDK_URL;
    s.onload = () => (window.TossPayments ? resolve(window.TossPayments) : reject(new Error("토스 SDK를 불러오지 못했습니다")));
    s.onerror = () => {
      sdkPromise = null;
      reject(new Error("토스 SDK를 불러오지 못했습니다 (네트워크·CSP 확인)"));
    };
    document.head.appendChild(s);
  });
  return sdkPromise;
}

const returnUrl = (result: "success" | "fail") => `${window.location.origin}/?toss=${result}`;

export async function requestTossPayment(clientKey: string, o: Order): Promise<void> {
  const TossPayments = await loadSdk();
  const first = o.items[0]?.product_name ?? "주문";
  const orderName = o.items.length > 1 ? `${first} 외 ${o.items.length - 1}건` : first;
  await TossPayments(clientKey)
    .payment({ customerKey: TossPayments.ANONYMOUS }) // 비회원 결제(빌링·브랜드페이 안 씀)
    .requestPayment({
      method: "CARD",
      // 금액은 서버가 내려준 주문 금액. 결제창 금액을 바꿔도 승인 때 서버가 막는다(PAY-02)
      amount: { currency: "KRW", value: o.total_amount },
      orderId: o.order_no,
      orderName: orderName.slice(0, 100),
      successUrl: returnUrl("success"),
      failUrl: returnUrl("fail"),
    });
}

export type TossReturn =
  | { kind: "success"; paymentKey: string; orderId: string; amount: number }
  | { kind: "fail"; code: string; message: string }
  | null;

export function readTossReturn(search = window.location.search): TossReturn {
  const q = new URLSearchParams(search);
  const kind = q.get("toss");
  if (kind === "success") {
    const paymentKey = q.get("paymentKey"), orderId = q.get("orderId"), amount = Number(q.get("amount"));
    if (paymentKey && orderId && Number.isFinite(amount)) return { kind, paymentKey, orderId, amount };
    return { kind: "fail", code: "BAD_RETURN", message: "결제 결과 값이 올바르지 않습니다" };
  }
  if (kind === "fail") return { kind, code: q.get("code") ?? "UNKNOWN", message: q.get("message") ?? "결제가 취소되었습니다" };
  return null;
}

export function clearTossReturn() {
  window.history.replaceState(null, "", window.location.pathname);
}

const confirming = new Map<string, Promise<Payment>>();

// 새로고침·StrictMode 두 번 실행에도 승인 1번: 같은 paymentKey = 같은 Idempotency-Key (서버가 첫 응답을 돌려줌)
export function confirmTossReturn(r: { paymentKey: string; orderId: string; amount: number }): Promise<Payment> {
  let p = confirming.get(r.paymentKey);
  if (!p) {
    p = api.confirmPayment(r.paymentKey, r.orderId, r.amount, `toss-${r.paymentKey}`.slice(0, 100));
    confirming.set(r.paymentKey, p);
  }
  return p;
}
