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
  cancelOrder: (orderNo: string) => request<Order>(`/orders/${orderNo}/cancel`, { method: "POST" }),
};

export const won = (n: number) => `${n.toLocaleString("ko-KR")}원`;

export const STATUS_LABEL: Record<string, string> = {
  PENDING_PAYMENT: "결제 대기", PAYMENT_FAILED: "결제 실패", PAID: "결제 완료",
  PARTIALLY_CANCELLED: "부분 취소", PREPARING: "출고 준비", SHIPPED: "배송 중",
  DELIVERED: "배송 완료", CANCELLED: "취소됨",
};
