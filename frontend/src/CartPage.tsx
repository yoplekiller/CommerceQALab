import { useEffect, useState } from "react";
import { api, ApiError, won, type Cart } from "./api";

export default function CartPage({ onNotice }: { onNotice: (m: string) => void }) {
  const [cart, setCart] = useState<Cart | null>(null);

  useEffect(() => {
    api.cart().then(setCart).catch(() => onNotice("장바구니를 불러오지 못했습니다"));
  }, [onNotice]);

  const run = async (fn: () => Promise<Cart>) => {
    try {
      setCart(await fn());
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : "요청에 실패했습니다");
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
      <p className="muted">주문·결제는 2~3단계에서 추가됩니다.</p>
    </section>
  );
}
