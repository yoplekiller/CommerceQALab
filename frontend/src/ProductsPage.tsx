import { useEffect, useState, type FormEvent } from "react";
import { api, ApiError, won, type ProductPage } from "./api";

const SORTS = [
  ["newest", "최신순"],
  ["price_asc", "낮은 가격순"],
  ["price_desc", "높은 가격순"],
  ["name", "이름순"],
] as const;

export default function ProductsPage({ onNotice }: { onNotice: (m: string) => void }) {
  const [categories, setCategories] = useState<string[]>([]);
  const [form, setForm] = useState({ q: "", category: "", min_price: "", max_price: "", in_stock: false, sort: "newest" });
  const [page, setPage] = useState(1);
  const [data, setData] = useState<ProductPage | null>(null);
  const [error, setError] = useState("");

  const load = async (p = page) => {
    const params: Record<string, string> = { page: String(p), size: "12", sort: form.sort };
    if (form.q) params.q = form.q;
    if (form.category) params.category = form.category;
    if (form.min_price) params.min_price = form.min_price;
    if (form.max_price) params.max_price = form.max_price;
    if (form.in_stock) params.in_stock = "true";
    try {
      setError("");
      setData(await api.products(params));
      setPage(p);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "상품을 불러오지 못했습니다");
    }
  };

  useEffect(() => {
    api.categories().then(setCategories).catch(() => {});
    load(1);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const search = (e: FormEvent) => {
    e.preventDefault();
    load(1);
  };

  const add = async (id: number, name: string) => {
    try {
      await api.addToCart(id, 1);
      onNotice(`'${name}'을(를) 장바구니에 담았습니다`);
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : "담기에 실패했습니다");
    }
  };

  const set = (k: keyof typeof form, v: string | boolean) => setForm({ ...form, [k]: v });
  const lastPage = data ? Math.max(1, Math.ceil(data.total / data.size)) : 1;

  return (
    <section>
      <form className="filters" onSubmit={search}>
        <input data-testid="search-q" placeholder="상품명 검색" value={form.q} onChange={(e) => set("q", e.target.value)} />
        <select data-testid="filter-category" value={form.category} onChange={(e) => set("category", e.target.value)}>
          <option value="">전체 카테고리</option>
          {categories.map((c) => <option key={c}>{c}</option>)}
        </select>
        <input data-testid="filter-min" type="number" min={0} placeholder="최소가" value={form.min_price} onChange={(e) => set("min_price", e.target.value)} />
        <input data-testid="filter-max" type="number" min={0} placeholder="최대가" value={form.max_price} onChange={(e) => set("max_price", e.target.value)} />
        <label className="inline"><input data-testid="filter-in-stock" type="checkbox" checked={form.in_stock} onChange={(e) => set("in_stock", e.target.checked)} />재고 있음</label>
        <select data-testid="sort" value={form.sort} onChange={(e) => set("sort", e.target.value)}>
          {SORTS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
        <button data-testid="search-submit" type="submit" className="primary">검색</button>
      </form>

      {error && <p data-testid="products-error" className="error">{error}</p>}
      {data && <p data-testid="product-total" className="muted">총 {data.total}개</p>}
      {data?.items.length === 0 && <p data-testid="empty-result">검색 결과가 없습니다</p>}

      <ul className="grid" data-testid="product-list">
        {data?.items.map((p) => (
          <li key={p.id} className="card" data-testid="product-card">
            <span className="muted">{p.category}</span>
            <h3 data-testid="product-name">{p.name}</h3>
            <p data-testid="product-price">{won(p.price)}</p>
            <p className="muted">재고 {p.stock}</p>
            <button data-testid="add-to-cart" disabled={p.stock === 0} onClick={() => add(p.id, p.name)}>
              {p.stock === 0 ? "품절" : "담기"}
            </button>
          </li>
        ))}
      </ul>

      <div className="pager">
        <button data-testid="prev-page" disabled={page <= 1} onClick={() => load(page - 1)}>이전</button>
        <span data-testid="page-info">{page} / {lastPage}</span>
        <button data-testid="next-page" disabled={page >= lastPage} onClick={() => load(page + 1)}>다음</button>
      </div>
    </section>
  );
}
