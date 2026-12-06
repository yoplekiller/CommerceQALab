import { useEffect, useState } from "react";
import { api, getToken, setToken, type User } from "./api";
import LoginPage from "./LoginPage";
import ProductsPage from "./ProductsPage";
import CartPage from "./CartPage";
import OrdersPage from "./OrdersPage";
import AdminPage from "./AdminPage";
import { clearTossReturn, confirmTossReturn, readTossReturn } from "./tossPay";

type View = "products" | "cart" | "orders" | "admin";

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [checking, setChecking] = useState(!!getToken());
  const [view, setView] = useState<View>("products");
  const [notice, setNotice] = useState("");
  const [ordersKey, setOrdersKey] = useState(0);

  useEffect(() => {
    if (!getToken()) return;
    api.me().then(setUser).catch(() => setToken(null)).finally(() => setChecking(false));
  }, []);

  const logout = async () => {
    await api.logout().catch(() => undefined); // 서버에서 토큰 폐기 (AUTH-06). 실패해도 로컬 토큰은 지운다
    setToken(null);
    setUser(null);
    setView("products");
  };

  // 토스 결제창에서 돌아옴(?toss=success|fail) → 로그인 확인 뒤 서버 승인 → 주문내역으로
  useEffect(() => {
    if (!user) return;
    const r = readTossReturn();
    if (!r) return;
    setView("orders");
    if (r.kind === "fail") {
      clearTossReturn();
      setNotice(`토스 결제 실패: ${r.message} (${r.code})`);
      return;
    }
    setNotice("토스 결제 승인 중…");
    confirmTossReturn(r)
      .then(() => setNotice(`주문 ${r.orderId} 토스 결제가 완료되었습니다`))
      .catch((err: Error) => setNotice(`토스 결제 승인 실패: ${err.message}`))
      .finally(() => {
        clearTossReturn();
        setOrdersKey((k) => k + 1); // 주문내역 새로고침
      });
  }, [user]);

  if (checking) return <p className="container">불러오는 중…</p>;
  if (!user) return <LoginPage onLogin={setUser} />;

  return (
    <div className="container">
      <header className="header">
        <strong>Commerce QA Lab</strong>
        <nav>
          <button data-testid="nav-products" className={view === "products" ? "active" : ""} onClick={() => setView("products")}>상품</button>
          <button data-testid="nav-cart" className={view === "cart" ? "active" : ""} onClick={() => setView("cart")}>장바구니</button>
          <button data-testid="nav-orders" className={view === "orders" ? "active" : ""} onClick={() => setView("orders")}>주문내역</button>
          {user.role === "admin" && (
            <button data-testid="nav-admin" className={view === "admin" ? "active" : ""} onClick={() => setView("admin")}>QA 관리자</button>
          )}
        </nav>
        <span data-testid="user-email" className="muted">{user.email}</span>
        <button data-testid="logout" onClick={logout}>로그아웃</button>
      </header>
      {notice && <div data-testid="notice" className="notice" onClick={() => setNotice("")}>{notice}</div>}
      {view === "products" && <ProductsPage onNotice={setNotice} />}
      {view === "cart" && <CartPage onNotice={setNotice} onOrdered={() => setView("orders")} />}
      {view === "orders" && <OrdersPage key={ordersKey} onNotice={setNotice} />}
      {view === "admin" && user.role === "admin" && <AdminPage onNotice={setNotice} />}
    </div>
  );
}
