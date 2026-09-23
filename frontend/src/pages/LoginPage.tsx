import { useState } from "react";
import { Alert, Button, Card, Form, Input, Typography } from "antd";
import { login, type AuthUser } from "../api/client";

export default function LoginPage({ onLogin }: { onLogin: (user: AuthUser) => void }) {
  const [loading, setLoading] = useState(false); const [error, setError] = useState("");
  const submit = async (values: { username: string; password: string }) => {
    setLoading(true); setError("");
    try { onLogin((await login(values)).user); } catch (e: any) { setError(e?.response?.data?.detail || "登录失败，请检查账号和密码"); } finally { setLoading(false); }
  };
  return <div style={{ minHeight: "100vh", display: "grid", placeItems: "center", background: "#0b0e14", padding: 20 }}>
    <Card style={{ width: 380 }}><Typography.Title level={3}>动画制作平台</Typography.Title><Typography.Paragraph type="secondary">请使用管理员创建的账号登录。</Typography.Paragraph>{error && <Alert type="error" message={error} showIcon style={{ marginBottom: 16 }} />}<Form layout="vertical" onFinish={submit}><Form.Item name="username" label="账号" rules={[{ required: true, max: 64 }]}><Input autoFocus maxLength={64} autoComplete="username" /></Form.Item><Form.Item name="password" label="密码" rules={[{ required: true, max: 128 }]}><Input.Password maxLength={128} autoComplete="current-password" /></Form.Item><Button type="primary" htmlType="submit" block loading={loading}>登录</Button></Form></Card>
  </div>;
}
