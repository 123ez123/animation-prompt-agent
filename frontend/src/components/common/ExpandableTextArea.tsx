import { type ComponentProps, type CSSProperties, useEffect, useState } from "react";
import { Button, Input, Modal } from "antd";
import { ArrowsAltOutlined } from "@ant-design/icons";

const TextArea = Input.TextArea;

type TextAreaProps = ComponentProps<typeof TextArea>;

interface ExpandableTextAreaProps extends TextAreaProps {
  expandTitle?: string;
  modalRows?: { minRows: number; maxRows: number };
  monospace?: boolean;
  onCommit?: (value: string) => void;
}

export default function ExpandableTextArea({
  expandTitle = "放大编辑",
  modalRows = { minRows: 18, maxRows: 30 },
  monospace = false,
  style,
  value,
  onChange,
  onCommit,
  readOnly,
  ...rest
}: ExpandableTextAreaProps) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(String(value ?? ""));

  useEffect(() => {
    if (!open) setDraft(String(value ?? ""));
  }, [value, open]);

  const inputStyle: CSSProperties = {
    paddingRight: 38,
    fontFamily: monospace ? "monospace" : undefined,
    lineHeight: 1.65,
    ...(style as CSSProperties),
  };

  const commit = () => {
    if (readOnly) {
      setOpen(false);
      return;
    }
    // 兼容 antd Form 和普通受控输入：用同样的 onChange 形状把大框内容写回去。
    onChange?.({ target: { value: draft } } as any);
    onCommit?.(draft);
    setOpen(false);
  };

  return (
    <>
      <div style={{ position: "relative" }}>
        <TextArea
          {...rest}
          value={value}
          onChange={onChange}
          readOnly={readOnly}
          style={inputStyle}
        />
        <Button
          size="small"
          type="text"
          icon={<ArrowsAltOutlined />}
          title={expandTitle}
          onClick={() => {
            setDraft(String(value ?? ""));
            setOpen(true);
          }}
          style={{
            position: "absolute",
            top: 6,
            right: 6,
            color: "#8bb4f8",
            background: "rgba(15,19,27,0.78)",
            borderRadius: 6,
          }}
        />
      </div>

      <Modal
        title={expandTitle}
        open={open}
        onCancel={() => setOpen(false)}
        onOk={commit}
        okText={readOnly ? "关闭" : "写回"}
        cancelText="取消"
        width="min(980px, 92vw)"
        destroyOnClose
      >
        <TextArea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          readOnly={readOnly}
          autoSize={modalRows}
          style={{
            fontSize: monospace ? 12 : 13,
            fontFamily: monospace ? "monospace" : undefined,
            lineHeight: 1.7,
          }}
        />
      </Modal>
    </>
  );
}
