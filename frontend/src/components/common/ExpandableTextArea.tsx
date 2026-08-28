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
  containerClassName?: string;
}

export default function ExpandableTextArea({
  expandTitle = "放大编辑",
  modalRows = { minRows: 18, maxRows: 30 },
  monospace = false,
  style,
  value,
  onChange,
  onCommit,
  containerClassName,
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

  return (
    <>
      <div className={containerClassName} style={{ position: "relative" }}>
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
          aria-label={expandTitle}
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
        className="expandable-editor-modal"
        title={expandTitle}
        open={open}
        onCancel={() => setOpen(false)}
        footer={null}
        width="calc(100vw - 48px)"
        centered
        destroyOnClose
        styles={{
          content: { height: "calc(100vh - 48px)", display: "flex", flexDirection: "column" },
          body: { flex: 1, minHeight: 0, display: "flex", padding: 16 },
        }}
      >
        <TextArea
          value={draft}
          onChange={(e) => {
            const nextValue = e.target.value;
            setDraft(nextValue);
            // 放大编辑与原输入框实时同步，关闭即可，不再额外要求“写回”。
            onChange?.({ target: { value: nextValue } } as any);
            onCommit?.(nextValue);
          }}
          readOnly={readOnly}
          autoSize={false}
          style={{
            flex: 1,
            height: "100%",
            minHeight: 0,
            resize: "none",
            fontSize: monospace ? 12 : 13,
            fontFamily: monospace ? "monospace" : undefined,
            lineHeight: 1.7,
          }}
        />
      </Modal>
    </>
  );
}
