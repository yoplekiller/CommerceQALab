import { useEffect, useState } from "react";
import { api, ApiError, won, type Cart, type CouponQuote } from "./api";

type Props = { onNotice: (m: string) => void; onOrdered: () => void };

export default function CartPage({ onNotice, onOrdered }: Props) {
  const [cart, setCart] = useState<Cart | null>(null);
  const [code, setCode] = useState("");
  const [quote, setQuote] = useState<CouponQuote | null>(null);
  const [couponError, setCouponError] = useState("");
  const [ordering, setOrdering] = useState(false);

  useEffect(() => {
    api.cart().then(setCart).catch(() => onNotice("장바구니를 불러오지 못했습니다"));
  }, [onNotice]);

  const run = async (fn: () => Promise<Cart>) => {
    try {
      setCart(await fn());
      setQuote(null); // 장바구니가 바뀌면 할인액을 다시 계산해야 한다
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : "요청에 실패했습니다");
    }
  };

  const applyCoupon = async () => {
    try {
      setCouponError("");
      setQuote(await api.validateCoupon(code));
    } catch (err) {
      setQuote(null);
      setCouponError(err instanceof ApiError ? err.message : "쿠폰을 확인하지 못했습니다");
    }
  };

  const placeOrder = async () => {
    setOrdering(true); // 연타로 인한 중복 주문 방지 (서버도 사용자 단위 잠금으로 막는다)
    try {
      const order = await api.createOrder(quote ? quote.code : undefined);
      onNotice(`주문 ${order.order_no}이(가) 생성되었습니다. 5분 안에 결제해 주세요.`);
      onOrdered();
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : "주문에 실패했습니다");
      setOrdering(false);
    }
  };

  if (!cart) return <p>불러오는 중…</p>;
  if (cart.items.length === 0) return <p data-testid="cart-empty">장바구니가 비어 있습니다</p>;

  return (
    <section>
      <table className="cart">
        <thead>
          <tr><th>상품</th><th>단가</th><th>수량</th><th>소계</th><th /></tr>
        </thead>
        <tbody>
          {cart.items.map((i) => (
            <tr key={i.id} data-testid="cart-row">
              <td data-testid="cart-name">{i.name}</td>
              <td>{won(i.unit_price)}</td>
              <td>
                <button data-testid="qty-dec" disabled={i.quantity <= 1} onClick={() => run(() => api.updateCartItem(i.id, i.quantity - 1))}>-</button>
                <span data-testid="cart-qty" className="qty">{i.quantity}</span>
                <button data-testid="qty-inc" onClick={() => run(() => api.updateCartItem(i.id, i.quantity + 1))}>+</button>
              </td>
              <td data-testid="cart-subtotal">{won(i.subtotal)}</td>
              <td><button data-testid="cart-remove" onClick={() => run(() => api.removeCartItem(i.id))}>삭제</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="total">
        총 <span data-testid="cart-total-qty">{cart.total_quantity}</span>개 ·{" "}
        <strong data-testid="cart-total">{won(cart.total_amount)}</strong>
      </p>
      <div className="checkout">
        <input data-testid="coupon-code" placeholder="쿠폰 코드" value={code}
          onChange={(e) => { setCode(e.target.value); setQuote(null); setCouponError(""); }} />
        <button data-testid="coupon-apply" disabled={!code} onClick={applyCoupon}>적용</button>
        {quote && <span data-testid="coupon-discount">-{won(quote.discount_amount)} ({quote.name})</span>}
        {couponError && <span data-testid="coupon-error" className="error">{couponError}</span>}
      </div>
      <p className="total">결제 예정 <strong data-testid="pay-amount">{won(quote ? quote.total_amount : cart.total_amount)}</strong></p>
      <button data-testid="place-order" className="primary" disabled={ordering} onClick={placeOrder}>주문하기</button>
    </section>
  );
}
