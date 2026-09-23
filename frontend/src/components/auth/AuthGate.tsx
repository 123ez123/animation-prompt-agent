import { useEffect, useState } from "react";
import { Spin } from "antd";
import { getMe, type AuthUser } from "../../api/client";
import LoginPage from "../../pages/LoginPage";

export default function AuthGate({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<AuthUser | null | undefined>(undefined);
  useEffect(() => {
    const expireSession = () => setUser(null);
    window.addEventListener("auth-session-expired", expireSession);
    getMe().then(setUser).catch(() => setUser(null));
    return () => window.removeEventListener("auth-session-expired", expireSession);
  }, []);
  if (user === undefined) return <div style={{ minHeight: "100vh", display: "grid", placeItems: "center" }}><Spin size="large" /></div>;
  if (!user) return <LoginPage onLogin={setUser} />;
  return <>{children}</>;
}
