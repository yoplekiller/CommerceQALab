export type Product = { id: number; name: string; category: string; price: number; stock: number };
export type ProductPage = { items: Product[]; page: number; size: number; total: number };
export type CartItem = {
  id: number; product_id: number; name: string; unit_price: number;
  quantity: number; stock: number; subtotal: number;
};
export type Cart = { items: CartItem[]; total_quantity: number; total_amount: number };
export type User = { id: number; email: string; role: string };
export type OrderItem = { product_id: number; product_name: string; unit_price: number; quantity: number };
export type Order = {
  order_no: string; status: string; items_amount: number; discount_amount: number; total_amount: number;
  coupon_code: string | null; expires_at: string; created_at: string; items: OrderItem[];
};
export type Payment = {
  payment_key: string; status: string; amount: number; cancelled_amount: number; balance: number;
  method: string | null; failure_code: string | null;
  cancels: { amount: number; reason: string; created_at: string }[];
};
export type OrderDetail = Order & { payments: Payment[] };
export type Fault = {
  key: string; category: string; description: string; enabled: boolean;
  params: Record<string, string | number | boolean>;
};
export type Integrity = { ok: boolean; issues: Record<string, unknown>[] };
export type PaymentConfig = { default_provider: string; toss: { enabled: boolean; client_key: string | null } };
export type CouponQuote = { code: string; name: string; items_amount: number; discount_amount: number; total_amount: number };

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) {
    super(message);
  }
}

// 1단계: 토큰을 localStorage에 둔다. XSS 시 탈취 위험이 있어 6단계에서 httpOnly 쿠키 전환을 검토한다.
const TOKEN_KEY = "cqa_token";
export const getToken = () => localStorage.getItem(TOKEN_KEY);
export const setToken = (t: string | null) =>
  t ? localStorage.setItem(TOKEN_KEY, t) : localStorage.removeItem(TOKEN_KEY);

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(`/api${path}`, { ...init, headers: { ...headers, ...(init.headers as object) } });
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    if (res.status === 401) setToken(null);
    throw new ApiError(res.status, body?.code ?? "UNKNOWN", body?.message ?? res.statusText);
  }
  return body as T;
}

export const api = {
  login: (email: string, password: string) =>
    request<{ access_token: string }>("/auth/login", { method: "POST", body: JSON.stringify({ email, password }) }),
  register: (email: string, password: string) =>
    request<User>("/auth/register", { method: "POST", body: JSON.stringify({ email, password }) }),
  logout: () => request<null>("/auth/logout", { method: "POST" }),
  me: () => request<User>("/auth/me"),
  products: (params: Record<string, string>) =>
    request<ProductPage>(`/products?${new URLSearchParams(params)}`),
  categories: () => request<string[]>("/products/categories"),
  cart: () => request<Cart>("/cart"),
  addToCart: (product_id: number, quantity = 1) =>
    request<Cart>("/cart/items", { method: "POST", body: JSON.stringify({ product_id, quantity }) }),
  updateCartItem: (id: number, quantity: number) =>
    request<Cart>(`/cart/items/${id}`, { method: "PATCH", body: JSON.stringify({ quantity }) }),
  removeCartItem: (id: number) => request<Cart>(`/cart/items/${id}`, { method: "DELETE" }),
  validateCoupon: (code: string) =>
    request<CouponQuote>("/coupons/validate", { method: "POST", body: JSON.stringify({ code }) }),
  createOrder: (coupon_code?: string) =>
    request<Order>("/orders", { method: "POST", body: JSON.stringify(coupon_code ? { coupon_code } : {}) }),
  orders: () => request<Order[]>("/orders"),
  orderDetail: (orderNo: string) => request<OrderDetail>(`/orders/${orderNo}`),
  // [Mock PG] 결제창 인증 흉내 → 실제 PG라면 브라우저가 PG 결제창에서 받는 값
  mockCheckout: (order_no: string, amount: number, scenario: string) =>
    request<{ payment_key: string; order_no: string; amount: number }>("/mock-pg/checkout", {
      method: "POST", body: JSON.stringify({ order_no, amount, scenario }),
    }),
  confirmPayment: (payment_key: string, order_no: string, amount: number, idempotencyKey: string) =>
    request<Payment>("/payments/confirm", {
      method: "POST", body: JSON.stringify({ payment_key, order_no, amount }),
      headers: { "Idempotency-Key": idempotencyKey },
    }),
  paymentConfig: () => request<PaymentConfig>("/payments/config"),
  cancelPayment: (payment_key: string, reason: string, cancel_amount?: number) =>
    request<Payment>(`/payments/${payment_key}/cancel`, {
      method: "POST", body: JSON.stringify(cancel_amount ? { reason, cancel_amount } : { reason }),
    }),
  faults: () => request<Fault[]>("/admin/faults"),
  setFault: (key: string, enabled: boolean, params: Fault["params"]) =>
    request<Fault>(`/admin/faults/${key}`, { method: "PUT", body: JSON.stringify({ enabled, params }) }),
  resetFaults: () => request<Fault[]>("/admin/faults/reset", { method: "POST" }),
  integrity: () => request<Integrity>("/admin/integrity"),
  reconcile: () => request<{ fixed: Record<string, string>[] }>("/admin/jobs/reconcile", { method: "POST" }),
  cancelOrder: (orderNo: string) => request<Order>(`/orders/${orderNo}/cancel`, { method: "POST" }),
  // 외부 결제창(토스)을 열기 직전: 결제 기한을 늘린다 (카드사 앱 인증이 5분을 넘길 수 있음, ORD-05)
  openPaymentWindow: (orderNo: string) => request<Order>(`/orders/${orderNo}/payment-window`, { method: "POST" }),
};

export const won = (n: number) => `${n.toLocaleString("ko-KR")}원`;

export const STATUS_LABEL: Record<string, string> = {
  PENDING_PAYMENT: "결제 대기", PAYMENT_FAILED: "결제 실패", PAID: "결제 완료",
  PARTIALLY_CANCELLED: "부분 취소", PREPARING: "출고 준비", SHIPPED: "배송 중",
  DELIVERED: "배송 완료", CANCELLED: "취소됨",
};
