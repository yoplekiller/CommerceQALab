import { useState, type FormEvent } from "react";
import { api, ApiError, setToken, type User } from "./api";

export default function LoginPage({ onLogin }: { onLogin: (u: User) => void }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError("");
    try {
      if (mode === "register") await api.register(email, password);
      const { access_token } = await api.login(email, password);
      setToken(access_token);
      onLogin(await api.me());
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "요청에 실패했습니다");
    }
  };

  return (
    <form className="card login" onSubmit={submit}>
      <h1>Commerce QA Lab</h1>
      <h2>{mode === "login" ? "로그인" : "회원가입"}</h2>
      <label>이메일<input data-testid="email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required /></label>
      <label>비밀번호<input data-testid="password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} required /></label>
      {mode === "register" && <p className="muted">8~64자, 영문과 숫자를 각각 1자 이상</p>}
      {error && <p data-testid="login-error" className="error">{error}</p>}
      <button data-testid="submit" type="submit" className="primary">{mode === "login" ? "로그인" : "가입하고 로그인"}</button>
      <button type="button" data-testid="toggle-mode" className="link" onClick={() => setMode(mode === "login" ? "register" : "login")}>
        {mode === "login" ? "회원가입" : "로그인으로"}
      </button>
    </form>
  );
}
