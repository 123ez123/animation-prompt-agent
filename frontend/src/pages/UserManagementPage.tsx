import { useState } from "react";
import { EditOutlined } from "@ant-design/icons";
import { App, Button, Form, Input, Modal, Select, Space, Switch, Table, Tag } from "antd";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { createUser, listUsers, updateUser, type AuthUser } from "../api/client";

const roles = [
  { value: "director", label: "导演" },
  { value: "producer", label: "制作" },
  { value: "artist", label: "美术" },
  { value: "asset_artist", label: "资产美术" },
  { value: "viewer", label: "只读" },
];

export default function UserManagementPage() {
  const navigate = useNavigate();
  const { message } = App.useApp();
  const client = useQueryClient();
  const users = useQuery({ queryKey: ["users"], queryFn: listUsers });
  const [editing, setEditing] = useState<AuthUser | null>(null);
  const [open, setOpen] = useState(false);
  const [togglingId, setTogglingId] = useState<string | null>(null);
  const [form] = Form.useForm();

  const save = useMutation({
    mutationFn: async (values: any) => editing
      ? updateUser(editing.id, values)
      : createUser(values),
    onSuccess: () => {
      message.success("已保存");
      setOpen(false);
      client.invalidateQueries({ queryKey: ["users"] });
    },
    onError: (error: any) => message.error(error?.response?.data?.detail || "保存失败"),
  });

  const toggleUser = async (user: AuthUser, active: boolean) => {
    setTogglingId(user.id);
    try {
      await updateUser(user.id, { active });
      message.success(active ? "账号已启用" : "账号已停用");
      await client.invalidateQueries({ queryKey: ["users"] });
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "状态修改失败");
    } finally {
      setTogglingId(null);
    }
  };

  const openCreate = () => {
    setEditing(null);
    form.resetFields();
    form.setFieldsValue({ role: "producer" });
    setOpen(true);
  };

  const openEdit = (user: AuthUser) => {
    setEditing(user);
    form.setFieldsValue({ ...user, password: "" });
    setOpen(true);
  };

  return (
    <div className="page-enter workspace-page">
      <Space wrap className="user-management-header">
        <h2 style={{ margin: 0 }}>用户管理</h2>
        <Space><Button onClick={() => navigate(-1)}>返回</Button><Button type="primary" onClick={openCreate}>新增用户</Button></Space>
      </Space>
      <Table
        rowKey="id"
        loading={users.isLoading}
        dataSource={users.data}
        pagination={false}
        scroll={{ x: 620 }}
        columns={[
          { title: "姓名", dataIndex: "name" },
          { title: "账号", dataIndex: "username" },
          {
            title: "角色",
            dataIndex: "role",
            render: (value) => <Tag>{value === "admin" ? "管理员" : roles.find((item) => item.value === value)?.label || value}</Tag>,
          },
          {
            title: "状态",
            dataIndex: "active",
            render: (active, user: AuthUser) => (
              <Space size={8}>
                <Switch
                  className="user-active-switch"
                  size="small"
                  checked={active}
                  checkedChildren="启用"
                  unCheckedChildren="停用"
                  loading={togglingId === user.id}
                  disabled={user.role === "admin" || (togglingId !== null && togglingId !== user.id)}
                  onChange={(checked) => void toggleUser(user, checked)}
                />
                {user.role === "admin" && <Tag color="gold">受保护</Tag>}
              </Space>
            ),
          },
          {
            title: "操作",
            render: (_, user: AuthUser) => (
              <Button
                type="primary"
                ghost
                size="small"
                icon={<EditOutlined />}
                onClick={() => openEdit(user)}
              >
                编辑
              </Button>
            ),
          },
        ]}
      />
      <Modal
        title={editing ? "编辑用户" : "新增用户"}
        open={open}
        onCancel={() => setOpen(false)}
        onOk={() => form.submit()}
        confirmLoading={save.isPending}
      >
        <Form form={form} layout="vertical" onFinish={(values) => save.mutate(values)}>
          <Form.Item name="name" label="姓名" rules={[{ required: true, max: 80 }]}><Input maxLength={80} /></Form.Item>
          {!editing && <Form.Item name="username" label="账号" rules={[{ required: true, min: 2, max: 64 }]}><Input maxLength={64} autoComplete="username" /></Form.Item>}
          <Form.Item name="password" label={editing ? "重置密码（留空不修改）" : "密码"} rules={editing ? [{ max: 128 }] : [{ required: true, min: 8, max: 128 }]}><Input.Password maxLength={128} autoComplete="new-password" /></Form.Item>
          <Form.Item name="role" label="角色"><Select options={editing?.role === "admin" ? [{ value: "admin", label: "管理员" }] : roles} /></Form.Item>
          {editing && editing.role !== "admin" && <Form.Item name="active" label="启用账号" valuePropName="checked"><Switch /></Form.Item>}
        </Form>
      </Modal>
    </div>
  );
}
